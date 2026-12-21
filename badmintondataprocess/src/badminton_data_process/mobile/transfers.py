"""Durable out-of-order uploads. Only verified, normalized media enter the analysis API."""

import hashlib
import json
import logging
import os
import shutil
from pathlib import Path
from time import monotonic, sleep, time
from typing import Literal

from fastapi import Depends, Header, Request
from fastapi import Path as PathParam
from fastapi.responses import FileResponse
from filelock import FileLock
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import edge, identity, media, schemas
from .store import Problem, dump, missing, uid

LOG = logging.getLogger("bba.upload")
CHUNK = 1024**2
MAX_SIZE = 10 * 1024**3
TTL = 48 * 3600
SHA = r"^[a-f0-9]{64}$"


class StartTransfer(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    file_name: str = Field(min_length=1, max_length=200, pattern=r"^[^/\\\x00-\x1f]+$")
    size_bytes: int = Field(strict=True, gt=0, le=MAX_SIZE)
    sha256: str = Field(pattern=SHA)


class Transfer(BaseModel):
    transfer_id: str
    file_name: str
    size_bytes: int
    sha256: str
    chunk_bytes: int
    parts: int
    received: list[int]
    received_bytes: int
    state: Literal["receiving", "queued", "processing", "ready", "failed"]
    expires_at: int | None
    error_code: str | None
    verified_sha256: str | None
    upload: schemas.Upload | None
    edge_permit: str | None = Field(default=None, repr=False)
    parallelism: int = 3


class Receipt(BaseModel):
    index: int
    sha256: str
    duplicate: bool


def lookup(db, key, owner):
    row = db.execute(
        "SELECT * FROM transfers WHERE id=? AND owner=?", (key, owner)
    ).fetchone()
    if not row:
        raise missing()
    if row["state"] in ("receiving", "failed") and row["updated"] + TTL <= time():
        raise Problem(410, "TRANSFER_EXPIRED", "分片会话已过期，请重新创建。")
    return row


def count(row):
    return (row["size"] - 1) // row["chunk"] + 1


def status(db, row):
    parts = count(row)
    seen = [
        r[0]
        for r in db.execute(
            "SELECT part FROM transfer_parts WHERE transfer=? ORDER BY part",
            (row["id"],),
        )
    ]
    size = len(seen) * row["chunk"]
    if seen and seen[-1] == parts - 1:
        size -= parts * row["chunk"] - row["size"]
    upload = None
    if row["upload"]:
        upload = json.loads(
            db.execute(
                "SELECT info FROM uploads WHERE id=? AND owner=?",
                (row["upload"], row["owner"]),
            ).fetchone()[0]
        )
    ticket = edge.permit(row["id"], 7200) if row["state"] == "receiving" else None
    return Transfer(
        edge_permit=ticket,
        parallelism=12 if ticket else 3,
        transfer_id=row["id"],
        file_name=row["name"],
        size_bytes=row["size"],
        sha256=row["sha"],
        chunk_bytes=row["chunk"],
        parts=parts,
        received=seen,
        received_bytes=size,
        state=row["state"],
        expires_at=row["updated"] + TTL
        if row["state"] in ("receiving", "failed")
        else None,
        error_code=row["error"],
        verified_sha256=row["sha"] if upload else None,
        upload=upload,
    )


def cleanup(store):
    with store.connect(True) as db:
        for row in db.execute(
            "SELECT id FROM transfers WHERE state IN ('receiving','failed') AND updated<=?",
            (int(time()) - TTL,),
        ).fetchall():
            discard(store, db, row["id"])


def discard(store, db, key):
    directory = store.folder(key)
    if directory.exists():
        shutil.rmtree(directory)
    db.execute("DELETE FROM transfers WHERE id=?", (key,))


def start(store, user, data):
    if Path(data.file_name).suffix.lower() not in media.FORMATS:
        raise Problem(415, "UNSUPPORTED_MEDIA", "请上传 MP4、MOV、MKV 或 AVI。")
    now = int(time())
    with store.connect(True) as db:
        existing = db.execute(
            "SELECT * FROM transfers WHERE owner=? AND sha=? AND size=?",
            (user, data.sha256, data.size_bytes),
        ).fetchone()
        if existing:
            if (
                existing["state"] in ("receiving", "failed")
                and existing["updated"] + TTL <= now
            ):
                discard(store, db, existing["id"])
            else:
                return status(db, existing)
        stale = db.execute(
            "SELECT id FROM transfers WHERE owner=? AND state IN ('receiving','failed') AND updated<=?",
            (user, now - TTL),
        ).fetchall()
        for row in stale:
            discard(store, db, row["id"])
        if (
            db.execute(
                "SELECT count(*) FROM transfers WHERE owner=? AND state!='ready'",
                (user,),
            ).fetchone()[0]
            >= 4
        ):
            raise Problem(429, "TRANSFER_LIMIT", "请先完成或取消已有上传。")
        reserved = db.execute(
            "SELECT coalesce(sum(size),0) FROM transfers WHERE state!='ready'"
        ).fetchone()[0]
        if (
            3 * (reserved + data.size_bytes) + 1024**3
            > shutil.disk_usage(store.home).free
        ):
            raise Problem(507, "CAPACITY", "服务器暂时没有足够空间。", True)
        key = uid("u")
        db.execute(
            "INSERT INTO transfers(id,owner,name,size,sha,chunk,created,updated) VALUES(?,?,?,?,?,?,?,?)",
            (key, user, data.file_name, data.size_bytes, data.sha256, CHUNK, now, now),
        )
        return status(db, lookup(db, key, user))


def part_size(row, index):
    if not 0 <= index < count(row):
        raise Problem(422, "INVALID_PART", "分片序号越界。")
    return min(row["chunk"], row["size"] - index * row["chunk"])


def persist(store, user, key, index, sha, body):
    if hashlib.sha256(body).hexdigest() != sha:
        raise Problem(422, "PART_HASH", "分片校验失败，请重新读取文件。")
    with store.connect(True) as db:
        row = lookup(db, key, user)
        if len(body) != part_size(row, index):
            raise Problem(422, "PART_LENGTH", "分片长度错误。")
        existing = db.execute(
            "SELECT sha FROM transfer_parts WHERE transfer=? AND part=?", (key, index)
        ).fetchone()
        if existing:
            if existing[0] != sha:
                raise Problem(409, "PART_CONFLICT", "该分片已保存且内容不同。")
            return Receipt(index=index, sha256=sha, duplicate=True)
        if row["state"] != "receiving":
            raise Problem(409, "TRANSFER_LOCKED", "当前状态不允许新增分片。")
        folder = store.folder(key) / "parts"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        # The transaction serializes cancel/parallel writes. No socket reads inside the lock.
        tmp = folder / "writing"
        try:
            with tmp.open("wb") as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(folder / str(index))
        except OSError as exc:
            raise Problem(
                507, "WRITE_FAILED", "分片未写入，请稍后重试。", True
            ) from exc
        db.execute("INSERT INTO transfer_parts VALUES(?,?,?)", (key, index, sha))
        db.execute("UPDATE transfers SET updated=? WHERE id=?", (int(time()), key))
    return Receipt(index=index, sha256=sha, duplicate=False)


def complete(store, user, key):
    with store.connect(True) as db:
        row = lookup(db, key, user)
        if (
            row["state"] == "receiving"
            or row["state"] == "failed"
            and row["error"] == "PROCESSING_FAILED"
        ):
            if db.execute(
                "SELECT count(*) FROM transfer_parts WHERE transfer=?", (key,)
            ).fetchone()[0] != count(row):
                raise Problem(409, "MISSING_PARTS", "请查询进度，补齐缺失分片。")
            db.execute(
                "UPDATE transfers SET state='queued',updated=?,error=NULL,attempts=0 WHERE id=?",
                (int(time()), key),
            )
        return status(db, lookup(db, key, user))


def mount(api, store, owner):
    auth = Depends(owner)

    assets = Path(__file__).parent

    @api.get("/upload", include_in_schema=False)
    def upload_page():
        return FileResponse(
            assets / "upload.html",
            media_type="text/html",
            headers={
                "Content-Security-Policy": (
                    "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; "
                    "style-src 'unsafe-inline'; connect-src 'self'; img-src blob:; media-src blob:; "
                    "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
                ),
                "Referrer-Policy": "no-referrer",
            },
        )

    @api.get("/transfer-assets/upload.js", include_in_schema=False)
    def upload_script():
        return FileResponse(assets / "upload.js", media_type="application/javascript")

    @api.get("/transfer-assets/sha256.js", include_in_schema=False)
    def digest_script():
        # Vendored hash-wasm 4.13.0, MIT. Keep the license with the distribution.
        return FileResponse(
            assets / "hash-wasm.sha256.min.js", media_type="application/javascript"
        )

    @api.get("/transfers", response_model=list[Transfer])
    def pending_transfers(user=auth):
        with store.connect() as db:
            db.execute("BEGIN")
            rows = db.execute(
                """SELECT * FROM transfers WHERE owner=? AND state!='ready'
                AND (state IN ('queued','processing') OR updated>?) ORDER BY updated DESC""",
                (user, int(time()) - TTL),
            ).fetchall()
            return [status(db, row) for row in rows]

    @api.post("/transfers", response_model=Transfer)
    def begin_transfer(body: StartTransfer, user=auth):
        return start(store, user, body)

    @api.get("/transfers/{key}", response_model=Transfer)
    def transfer_status(key: str, user=auth):
        with store.connect() as db:
            db.execute("BEGIN")
            return status(db, lookup(db, key, user))

    @api.put(
        "/transfers/{key}/parts/{index}",
        response_model=Receipt,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/octet-stream": {
                        "schema": {"type": "string", "format": "binary"}
                    }
                },
            }
        },
    )
    async def upload_part(
        key: str,
        request: Request,
        index: int = PathParam(ge=0),
        x_part_sha256: str = Header(pattern=SHA),
        user=auth,
    ):
        def expected_length():
            with store.connect() as db:
                return part_size(lookup(db, key, user), index)

        size = await run_in_threadpool(expected_length)
        if (
            request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "application/octet-stream"
        ):
            raise Problem(415, "BINARY_REQUIRED", "分片应为 application/octet-stream。")
        if int(request.headers["content-length"]) != size:
            raise Problem(422, "PART_LENGTH", "分片长度错误。")
        raw = await request.body()
        return await run_in_threadpool(
            persist, store, user, key, index, x_part_sha256, raw
        )

    @api.post("/transfers/{key}/complete", response_model=Transfer, status_code=202)
    def finish_transfer(key: str, user=auth):
        return complete(store, user, key)

    @api.delete("/transfers/{key}", status_code=204)
    def cancel_transfer(key: str, user=auth):
        with store.connect(True) as db:
            row = lookup(db, key, user)
            if row["state"] in ("processing", "ready"):
                raise Problem(
                    409, "TRANSFER_LOCKED", "处理中请等待，完成后请通过上传管理删除。"
                )
            discard(store, db, key)


def assemble(store, row):
    started = monotonic()
    key = row["id"]
    folder = store.folder(key)
    # The worker lock makes this upload exclusive. A killed encoder can leave a large scratch folder.
    for scratch in folder.glob("prepare-*"):
        if scratch.is_dir() and not scratch.is_symlink():
            shutil.rmtree(scratch)
    raw = folder / "upload.bin"
    parts = folder / "parts"
    with store.connect() as db:
        hashes = dict(
            db.execute("SELECT part,sha FROM transfer_parts WHERE transfer=?", (key,))
        )
    checksum = hashlib.sha256()
    with raw.open("wb") as out:
        for index in range(count(row)):
            part = parts / str(index)
            buf = part.read_bytes() if part.exists() else b""
            if len(buf) != part_size(row, index) or hashlib.sha256(
                buf
            ).hexdigest() != hashes.get(index):
                with store.connect(True) as db:
                    db.execute(
                        "DELETE FROM transfer_parts WHERE transfer=? AND part=?",
                        (key, index),
                    )
                    db.execute(
                        "UPDATE transfers SET state='receiving',updated=?,error='PART_DAMAGED' WHERE id=?",
                        (int(time()), key),
                    )
                return
            checksum.update(buf)
            out.write(buf)
    if raw.stat().st_size != row["size"] or checksum.hexdigest() != row["sha"]:
        raise Problem(422, "FILE_HASH", "整文件校验失败。")
    video = folder / "source.mp4"
    video.unlink(missing_ok=True)
    info = media.normalize(raw, video, media.FORMATS[Path(row["name"]).suffix.lower()])
    if row["sha"] in identity.CLIPS:
        info["known_clip"] = row["sha"]
    media_id = uid("m")
    info.update(
        preparation_ms=round((monotonic() - started) * 1000),
        upload_id=key,
        file_name=row["name"],
        media_url="/api/v1/media/" + media_id,
        retention_days=store.retention_days,
    )
    with store.connect(True) as db:
        db.execute(
            "INSERT INTO uploads VALUES(?,?,?,?,?)",
            (key, row["owner"], int(time()), dump(info), media_id),
        )
        store.register_media(db, row["owner"], key, video, key=media_id)
        db.execute(
            "UPDATE transfers SET upload=?,state='ready',updated=?,error=NULL WHERE id=?",
            (key, int(time()), key),
        )
    shutil.rmtree(parts, ignore_errors=True)


def process_next(store):
    with store.connect(True) as db:
        row = db.execute(
            "SELECT * FROM transfers WHERE state='queued' ORDER BY updated LIMIT 1"
        ).fetchone()
        if not row:
            return False
        db.execute(
            "UPDATE transfers SET state='processing',attempts=attempts+1,updated=? WHERE id=?",
            (int(time()), row["id"]),
        )
    try:
        assemble(store, row)
    except Exception as exc:
        LOG.exception("Transfer processing failed: %s", row["id"])
        reason = exc.code if isinstance(exc, Problem) else "PROCESSING_FAILED"
        state = (
            "queued"
            if reason == "PROCESSING_FAILED" and row["attempts"] < 2
            else "failed"
        )
        with store.connect(True) as db:
            db.execute(
                "UPDATE transfers SET state=?,error=?,updated=? WHERE id=? AND state='processing'",
                (state, reason, int(time()), row["id"]),
            )
    finally:
        (store.folder(row["id"]) / "upload.bin").unlink(missing_ok=True)
    return True


def recover(store):
    with store.connect(True) as db:
        db.execute("UPDATE transfers SET state='queued' WHERE state='processing'")


def work(store):
    with FileLock(str(store.home / "transfer.lock"), timeout=0):
        recover(store)
        sweep = 0
        while True:
            if time() >= sweep:
                cleanup(store)
                sweep = time() + 3600
            if not process_next(store):
                sleep(0.5)
