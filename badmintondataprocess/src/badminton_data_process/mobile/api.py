"""Version 1 mobile HTTP boundary. Never serve a directory or an arbitrary report."""

import json
import logging
import re
from contextlib import contextmanager
from threading import BoundedSemaphore
from time import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from . import (
    identity,
    media,
    metadata,
    practice,
    reports,
    schemas,
    training,
    transfers,
    worker,
)
from .store import Problem, Store, digest, dump, missing, owned, uid

Kind = Literal["uncut", "clipped"]
View = Literal["overhead", "low"]
Side = Literal["near", "far"]
Coord = Annotated[float, Field(strict=True, ge=-2, le=3, allow_inf_nan=False)]
bearer = HTTPBearer(auto_error=False)


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Credentials(Payload):
    username: str = Field(pattern=r"^[a-zA-Z0-9_.-]{3,48}$")
    password: SecretStr = Field(min_length=12, max_length=128)


class Analysis(Payload):
    upload_id: str
    preview_id: str
    input_kind: Kind
    view_kind: View
    reference_points: list[Coord] = Field(min_length=8, max_length=8)
    enable_shot_speed: bool = True
    net_top_points: list[Annotated[float, Field(ge=0, le=1)]] | None = Field(
        None, min_length=4, max_length=4
    )


class Question(Payload):
    side: Side
    query: str = Field(min_length=1, max_length=500)


class Action(Payload):
    revision: int = Field(ge=1)
    op: Literal["confirm", "add", "pressure", "exclude", "undo"]
    rally_id: str | None = None
    frame: int | None = Field(None, ge=0, strict=True)
    side: Side | None = None
    stroke: str | None = Field(None, max_length=16)
    pressure: Literal["未标注", "近端主动", "远端主动", "均势", "无法判断"] = "未标注"


def error(request, exc):
    headers = {"X-Request-ID": request.state.request_id, "Cache-Control": "no-store"}
    if exc.status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        dict(
            error=dict(
                code=exc.code,
                message=exc.message,
                retryable=exc.retryable,
                request_id=request.state.request_id,
            )
        ),
        status_code=exc.status,
        headers=headers,
    )


def task(store, job):
    stage, pct = job["stage"], job["progress"]
    if job["status"] == "running":
        stage, pct = worker.live(job, reports.run_path(store, job))
    return dict(
        analysis_id=job["id"],
        upload_id=job["upload"],
        status=job["status"],
        parameters=json.loads(job["params"]),
        file_name=json.loads(job["info"]).get("file_name", ""),
        stage=stage,
        progress_pct=pct,
        eta_s=job["eta"] if stage == job["stage"] and job["status"] == "running" else None,
        reason=job["reason"],
        revision=job["revision"],
        report_ready=job["revision"] > 0,
        created_at=job["created"],
        updated_at=job["updated"],
    )


@contextmanager
def slot(gate):
    if not gate.acquire(blocking=False):
        raise Problem(503, "BUSY", "服务繁忙，稍后重试。", True)
    try:
        yield
    finally:
        gate.release()


def create_app(store=None):
    store = (store or Store.env()).init()
    app = FastAPI(title="BBA Mobile", version="1.0", redoc_url=None)
    api = APIRouter(
        prefix="/api/v1",
        responses={
            code: {"model": schemas.Failure} for code in (401, 403, 404, 409, 413, 422, 429, 500)
        },
    )
    hashes, decoders = BoundedSemaphore(2), BoundedSemaphore(2)
    # Avoid loading an entire report and review history on every progress poll.
    task_select = """SELECT j.id,j.upload,j.params,j.status,j.stage,j.progress,j.eta,j.reason,
                     j.revision,j.created,j.updated,j.attempt,u.info FROM jobs j JOIN uploads u
                     ON j.upload=u.id AND j.owner=u.owner WHERE j.owner=?"""

    @app.middleware("http")
    async def limits(request: Request, call_next):
        request.state.request_id = uid("req")
        if (
            request.method == "POST"
            and (
                request.url.path == "/api/v1/auth/logout"
                or re.fullmatch(r"/api/v1/transfers/[^/]+/complete", request.url.path)
            )
            and "content-length" not in request.headers
        ):
            # A reverse proxy may omit Content-Length: 0 or reframe the empty POST.
            async for chunk in request.stream():
                if chunk:
                    return error(request, Problem(411, "LENGTH_REQUIRED", "请求需携带 Content-Length。"))
        elif request.method in ("POST", "PUT", "PATCH"):
            limit = (
                store.max_bytes + 65536 if request.url.path.rstrip("/") == "/api/v1/uploads" else 65536
            )
            if request.method == "PUT" and re.fullmatch(r"/api/v1/transfers/[^/]+/parts/[^/]+/?", request.url.path):
                limit = transfers.CHUNK
            length = request.headers.get("content-length", "")
            if not length.isdecimal() or len(length) > 18 or "transfer-encoding" in request.headers:
                return error(request, Problem(411, "LENGTH_REQUIRED", "请求需携带 Content-Length。"))
            if int(length) > limit:
                return error(request, Problem(413, "TOO_LARGE", "请求体过大。"))
        result = await call_next(request)
        result.headers["Cache-Control"] = "private, no-store"
        result.headers["X-Content-Type-Options"] = "nosniff"
        result.headers["X-Request-ID"] = request.state.request_id
        return result

    @app.exception_handler(Problem)
    async def expected(request, exc):
        return error(request, exc)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        fields = ", ".join(str(e["loc"][-1]) for e in exc.errors()[:4] if e.get("loc"))
        return error(request, Problem(422, "INVALID_INPUT", "请核对请求字段 " + fields))

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return error(request, Problem(exc.status_code, "HTTP_ERROR", "请求格式或路径无效。"))

    @app.exception_handler(ClientDisconnect)
    async def disconnected(request, exc):
        return error(request, Problem(408, "UPLOAD_INTERRUPTED", "连接中断，请重试。", True))

    @app.exception_handler(Exception)
    async def unexpected(request, exc):
        logging.getLogger("bba.mobile").exception("request %s failed", request.state.request_id)
        return error(request, Problem(500, "INTERNAL_ERROR", "服务暂时不可用。", True))

    def principal(auth: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if auth and len(auth.credentials) <= 128:
            with store.connect() as db:
                found = db.execute(
                    """SELECT owner AS user_id,username,expires AS expires_at,hash
                    FROM sessions JOIN accounts ON owner=accounts.id WHERE hash=? AND expires>?""",
                    (digest(auth.credentials), int(time())),
                ).fetchone()
            if found:
                return found
        raise Problem(401, "UNAUTHENTICATED", "请重新登录。")

    def owner(user=Depends(principal)):
        return user["user_id"]

    def finished(id: str, user=Depends(owner)):
        with store.connect() as db:
            job = owned(db, "jobs", id, user)
        if job["revision"] < 1:
            raise Problem(409, "REPORT_UNAVAILABLE", "当前任务没有可用报告。")
        return job

    @api.get("/health")
    def health():
        return {
            "status": "ok",
            "max_upload_bytes": store.max_bytes,
            "max_resumable_bytes": transfers.MAX_SIZE,
            "chunk_bytes": transfers.CHUNK,
            "retention_days": store.retention_days,
            "registration": store.registration,
        }

    @api.post("/auth/register", status_code=201, response_model=schemas.Account)
    def register(body: Credentials, request: Request):
        if not store.registration:
            raise Problem(403, "REGISTRATION_CLOSED", "请联系管理员创建账号。")
        store.throttle("reg:" + request.client.host, 5, 3600)
        with slot(hashes):
            return store.create_account(body.username.lower(), body.password.get_secret_value())

    @api.post("/auth/login", response_model=schemas.Login)
    def login(body: Credentials, request: Request):
        name = body.username.lower()
        store.throttle("login:" + request.client.host, 40, 60)
        store.throttle("user:" + digest(name), 12, 60)
        with slot(hashes):
            return store.login(name, body.password.get_secret_value())

    @api.get("/auth/me", response_model=schemas.Identity)
    def me(user=Depends(principal)):
        return {k: user[k] for k in ("user_id", "username", "expires_at")}

    @api.post("/auth/logout", status_code=204)
    def logout(user=Depends(principal)):
        with store.connect(True) as db:
            db.execute("DELETE FROM sessions WHERE hash=?", (user["hash"],))
        return Response(status_code=204)

    @api.post(
        "/uploads",
        status_code=201,
        response_model=schemas.Upload,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "multipart/form-data": {
                        "schema": {
                            "type": "object",
                            "required": ["file"],
                            "properties": {"file": {"type": "string", "format": "binary"}},
                        }
                    }
                },
            }
        },
    )
    async def upload(request: Request, user=Depends(owner)):
        with slot(decoders):
            async with request.form(max_files=1, max_fields=0) as form:
                file = form.get("file")
                if not isinstance(file, UploadFile):
                    raise Problem(422, "FILE_REQUIRED", "请提供 file 文件。")
                return await run_in_threadpool(media.ingest, store, user, file)

    @api.get("/uploads/{id}/preview", response_model=schemas.Preview)
    def preview(
        id: str,
        input_kind: Kind = "clipped",
        view_kind: View = "overhead",
        frame: int | None = Query(None, ge=0),
        image_format: Literal["png", "jpeg"] = "png",
        user=Depends(owner),
    ):
        with slot(decoders):
            return media.preview(store, user, id, input_kind, view_kind, frame, image_format)

    @api.delete("/uploads/{id}", status_code=204)
    def remove(id: str, user=Depends(owner)):
        store.remove(user, id)
        return Response(status_code=204)

    @api.post("/analyses", status_code=202, response_model=schemas.Task)
    def create(
        body: Analysis,
        idempotency_key: str = Header(pattern=r"^[A-Za-z0-9._:-]{1,128}$"),
        user=Depends(owner),
    ):
        params = dump(body.model_dump())

        def previous(db):
            row = db.execute(task_select + " AND j.idem=?", (user, idempotency_key)).fetchone()
            if row and row["params"] != params:
                raise Problem(409, "IDEMPOTENCY_CONFLICT", "输入已变化，请使用新的幂等键。")
            return row

        with store.connect() as db:
            existing = previous(db)
        if existing:
            return task(store, existing)
        media.validate_preview(store, user, body)
        with store.connect(True) as db:
            existing = previous(db)
            if existing:
                return task(store, existing)
            owned(db, "uploads", body.upload_id, user)
            if (
                db.execute(
                    "SELECT count(*) FROM jobs WHERE owner=? AND status IN ('queued','running')", (user,)
                ).fetchone()[0]
                >= 5
            ):
                raise Problem(429, "QUEUE_LIMIT", "请等待现有任务完成。", True)
            id, now = uid("a"), int(time())
            db.execute(
                "INSERT INTO jobs(id,owner,upload,idem,params,created,updated) VALUES(?,?,?,?,?,?,?)",
                (id, user, body.upload_id, idempotency_key, params, now, now),
            )
            return task(store, previous(db))

    @api.get("/analyses", response_model=schemas.History)
    def history(cursor: str | None = None, limit: int = Query(20, ge=1, le=50), user=Depends(owner)):
        with store.connect() as db:
            before = 2**63 - 1
            if cursor:
                row = db.execute(
                    "SELECT rowid FROM jobs WHERE owner=? AND id=?", (user, cursor)
                ).fetchone()
                if not row:
                    raise missing()
                before = row[0]
            rows = db.execute(
                task_select + " AND j.rowid<? ORDER BY j.rowid DESC LIMIT ?", (user, before, limit + 1)
            ).fetchall()
        return dict(
            items=[task(store, j) for j in rows[:limit]],
            next_cursor=rows[limit - 1]["id"] if len(rows) > limit else None,
        )

    @api.get("/analyses/{id}", response_model=schemas.Task)
    def detail(id: str, user=Depends(owner)):
        with store.connect() as db:
            job = db.execute(task_select + " AND j.id=?", (user, id)).fetchone()
        if not job:
            raise missing()
        return task(store, job)

    @api.get("/analyses/{id}/report", response_model=schemas.Report)
    def report(job=Depends(finished)):
        return Response(job["report"], media_type="application/json")

    @api.get("/analyses/{id}/identity", response_model=identity.IdentityMap)
    def identities(job=Depends(finished)):
        return training.read(store, job["owner"], job["id"]).profile

    @api.get("/analyses/{id}/seek", response_model=schemas.Seek)
    def seek(from_track: Literal["source", "analysis"], time_ms: int = Query(ge=0),
             job=Depends(finished)):
        return metadata.seek(json.loads(job["report"]).get("timeline"), from_track, time_ms)

    @api.post("/analyses/{id}/questions", response_model=schemas.Answer)
    def ask(body: Question, job=Depends(finished)):
        return reports.answer(store, job, body)

    @api.post("/analyses/{id}/review-actions", response_model=schemas.Report)
    def review(body: Action, job=Depends(finished)):
        with store.connect() as db:
            upload = owned(db, "uploads", job["upload"], job["owner"])
        actions, result = reports.revise(store, job, json.loads(upload["info"]), body)
        with store.connect(True) as db:
            changed = db.execute(
                """UPDATE jobs SET actions=?,report=?,status=?,reason=?,revision=revision+1,updated=?
                    WHERE id=? AND owner=? AND revision=?""",
                (
                    dump(actions),
                    schemas.Report.model_validate(result).model_dump_json(),
                    *reports.report_status(result),
                    int(time()),
                    job["id"],
                    job["owner"],
                    body.revision,
                ),
            )
            if not changed.rowcount:
                raise reports.conflict()
            db.execute("DELETE FROM match_progress WHERE job=? OR peer=?", (job["id"], job["id"]))
        return result

    @api.get(
        "/media/{id}",
        response_class=FileResponse,
        responses={
            200: {"content": {"video/mp4": {}, "image/png": {}, "image/jpeg": {}}},
            206: {"description": "Single byte range"},
            416: {"description": "Invalid byte range"},
        },
    )
    @api.head("/media/{id}", response_class=FileResponse)
    def file(id: str, request: Request, user=Depends(owner)):
        with store.connect() as db:
            row = owned(db, "media", id, user)
        folder = store.folder(row["upload"])
        path = (folder / row["path"]).resolve()
        if not path.is_relative_to(folder) or not path.is_file():
            raise missing()
        ranges = request.headers.getlist("range")
        if ranges and (
            len(ranges) != 1 or not re.fullmatch(r"bytes=(?:\d{1,18}-\d{0,18}|-\d{1,18})", ranges[0])
        ):
            return Response(status_code=416, headers={"Content-Range": f"bytes */{path.stat().st_size}"})
        return FileResponse(path, media_type=row["mime"])

    transfers.mount(api, store, owner)
    practice.mount(api, store, owner)
    training.mount(api, store, owner, lambda: slot(decoders))
    app.include_router(api)
    return app
