import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from badminton_data_process.mobile import api, transfers
from badminton_data_process.mobile.store import Store, digest
from fastapi.testclient import TestClient

URL = "/api/v1/transfers"
B = {"Authorization": "Bearer bob"}


def sha(buf):
    return hashlib.sha256(buf).hexdigest()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    store = Store(Path.cwd(), tmp_path.resolve(), max_bytes=5000).init()
    with store.connect(True) as db:
        for u in ("alice", "bob"):
            db.execute("INSERT INTO accounts VALUES(?,?,?,?)", (u, u, b"x", b"x"))
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (digest(u), u, int(time.time()) + 600),
            )
    buf = b"a" * transfers.CHUNK + b"tail"
    meta = {"file_name": "完整比赛.mp4", "sha256": sha(buf), "size_bytes": len(buf)}

    def normalize(src, dest, fmt):
        assert src.read_bytes() == buf
        dest.write_bytes(b"test")
        return {
            "width": 1280,
            "height": 720,
            "fps": 30,
            "frame_count": 100,
            "duration_ms": 3333,
            "preparation_method": "remux",
            "gpu_count": 0,
        }

    monkeypatch.setattr(transfers.media, "normalize", normalize)
    with TestClient(
        api.create_app(store), headers={"Authorization": "Bearer alice"}
    ) as client:
        created = client.post(URL, json=meta)
        assert created.status_code == 200, created.text
        yield client, store, meta, URL + "/" + created.json()["transfer_id"], buf


def send(client, path, i, data, headers=None):
    return client.put(
        f"{path}/parts/{i}",
        content=data,
        headers={
            "X-Part-SHA256": sha(data),
            "Content-Type": "application/octet-stream",
            **(headers or {}),
        },
    )


def test_resume_and_complete(setup):
    c, store, meta, path, buf = setup
    assert c.get(path, headers=B).status_code == 404
    assert c.delete(path, headers=B).status_code == 404
    assert c.post(path + "/complete", json={}, headers=B).status_code == 404
    assert send(c, path, 1, b"tail", B).status_code == 404
    assert send(c, path, 1, b"tail").json()["duplicate"] is False
    assert c.post(path + "/complete", json={}).status_code == 409
    with TestClient(api.create_app(store), headers=dict(c.headers)) as other:
        d = other.post(URL, json=meta).json()
        assert d["received"] == [1] and d["received_bytes"] == 4
        assert send(other, path, 1, b"tail").json()["duplicate"] is True
        assert send(other, path, 1, b"oops").status_code == 409
        assert send(other, path, 2, b"oops").status_code == 422
        assert send(other, path, 0, b"bad").status_code == 422
        assert send(other, path, 0, buf, {}).status_code == 413
        assert (
            send(other, path, 0, buf[:-4], {"X-Part-SHA256": "0" * 64}).status_code
            == 422
        )
        with ThreadPoolExecutor(3) as pool:
            assert sorted(
                pool.map(
                    lambda _: send(other, path, 0, buf[:-4]).json()["duplicate"],
                    range(3),
                )
            ) == [False, True, True]
    for _ in range(2):
        assert c.post(path + "/complete", json={}).json()["state"] == "queued"
    assert transfers.process_next(store)
    assert not transfers.process_next(store)
    d = c.post(path + "/complete", json={}).json()
    assert d["verified_sha256"] == meta["sha256"] and d["state"] == "ready"
    assert (
        d["upload"]["preparation_ms"] >= 0
        and d["upload"]["preparation_method"] == "remux"
    )
    assert c.post(URL, json=meta).json() == d
    assert c.get(d["upload"]["media_url"]).content == b"test"
    assert c.get(d["upload"]["media_url"], headers=B).status_code == 404
    assert c.delete(path).status_code == 409
    assert c.delete("/api/v1/uploads/" + d["upload"]["upload_id"]).status_code == 204
    assert c.get(path).status_code == 404


def test_cancel_expiry_and_damaged_part(setup):
    c, store, meta, path, buf = setup
    assert c.post(URL, json={**meta, "file_name": "../a.mp4"}).status_code == 422
    assert (
        c.post(URL, json={**meta, "size_bytes": transfers.MAX_SIZE + 1}).status_code
        == 422
    )
    send(c, path, 1, b"tail")
    send(c, path, 0, buf[:-4])
    key = path.split("/")[-1]
    folder = store.folder(key)
    (folder / "parts" / "1").write_bytes(b"bad!")
    c.post(path + "/complete", json={})
    transfers.process_next(store)
    assert c.get(path).json()["received"] == [0]
    assert c.delete(path).status_code == 204 and not folder.exists()
    d = c.post(URL, json=meta).json()
    with store.connect(True) as db:
        db.execute("UPDATE transfers SET updated=0")
    assert c.get(URL + "/" + d["transfer_id"]).status_code == 410
    transfers.cleanup(store)
    assert c.get(URL + "/" + d["transfer_id"]).status_code == 404


def test_wrong_whole_hash(setup):
    c, store, _meta, path, buf = setup
    send(c, path, 0, buf[:-4])
    send(c, path, 1, b"fail")
    c.post(path + "/complete", json={})
    transfers.process_next(store)
    result = c.get(path).json()
    assert result["state"] == "failed" and result["error_code"] == "FILE_HASH"
    assert result["upload"] is None and not result["verified_sha256"]


def test_pending_capacity_and_owner_isolation(setup):
    c, store, meta, path, _ = setup
    assert [x["transfer_id"] for x in c.get(URL).json()] == [path.split("/")[-1]]
    assert c.get(URL, headers=B).json() == []
    assert (
        c.post(URL, json=meta, headers=B).json()["transfer_id"] != path.split("/")[-1]
    )
    for i in range(3):
        assert c.post(URL, json={**meta, "sha256": sha(bytes([i]))}).status_code == 200
    extra = {**meta, "sha256": sha(b"five")}
    blocked = c.post(URL, json=extra)
    assert blocked.status_code == 429 and not blocked.json()["error"]["retryable"]
    # Still resumable at the cap. Expired sessions release their slots without a worker sweep.
    assert c.post(URL, json=meta).status_code == 200
    with store.connect(True) as db:
        db.execute("UPDATE transfers SET updated=0 WHERE id=?", (path.split("/")[-1],))
    assert len(c.get(URL).json()) == 3
    assert c.post(URL, json=extra).is_success
    assert c.get(path).status_code == 404


def test_worker_restart_and_retry(setup, monkeypatch):
    c, store, meta, path, buf = setup
    send(c, path, 1, b"tail")
    send(c, path, 0, buf[:-4])
    request = c.build_request("POST", path + "/complete")
    request.headers.pop("content-length", None)
    assert c.send(request).status_code == 202
    with store.connect(True) as db:
        db.execute("UPDATE transfers SET state='processing'")
    assert c.delete(path).status_code == 409
    transfers.recover(store)
    assert c.get(path).json()["state"] == "queued"

    def fail(*args):
        raise OSError("temporary failure")

    with monkeypatch.context() as m:
        m.setattr(transfers.media, "normalize", fail)
        for expected in ("queued", "queued", "failed"):
            assert transfers.process_next(store)
            assert c.get(path).json()["state"] == expected
        assert not transfers.process_next(store)
    s = c.post(path + "/complete", json={}).json()
    assert s["received"] == [0, 1] and s["state"] == "queued"
    assert transfers.process_next(store)
    assert c.get(URL).json() == []
    assert c.get(path).json()["verified_sha256"] == meta["sha256"]


def test_ui_and_length_contract(setup):
    c, _, _, path, _ = setup
    page = c.get("/api/v1/upload")
    assert (
        "上传" in page.text
        and "frame-ancestors 'none'" in page.headers["content-security-policy"]
    )
    for asset in ("sha256.js", "upload.js"):
        script = c.get("/api/v1/transfer-assets/" + asset)
        assert script.is_success and "javascript" in script.headers["content-type"]
    limits = c.get("/api/v1/health").json()
    assert limits["max_resumable_bytes"] == 10 * 1024**3
    assert limits["chunk_bytes"] == transfers.CHUNK
    assert (
        send(c, path, 1, b"tail", {"Content-Type": "multipart/form-data"}).status_code
        == 415
    )
    assert (
        send(c, path, 1, b"tail", {"Transfer-Encoding": "chunked"}).status_code == 411
    )
    assert send(c, path, 1, b"tail", {"X-Part-SHA256": "bad"}).status_code == 422


def test_optional_acceleration_and_forwarding(setup, monkeypatch):
    import asyncio
    import hmac
    import json

    import httpx
    from badminton_data_process.mobile import edge

    c, store, meta, path, _ = setup
    monkeypatch.delenv("BBA_INGRESS_SECRET", raising=False)
    row = c.post(URL, json=meta).json()
    assert row["edge_permit"] is None and row["parallelism"] == 3
    secret = "a" * 64
    monkeypatch.setenv("BBA_INGRESS_SECRET", secret)
    row = c.post(URL, json=meta).json()
    assert row["parallelism"] == 12
    key = row["transfer_id"]
    expires, signature = row["edge_permit"].split(".")
    assert int(expires) > time.time()
    assert (
        signature
        == hmac.digest(secret.encode(), f"{key}:{expires}".encode(), "sha256").hex()
    )
    assert c.get(path, headers=B).status_code == 404
    token = "example-session-" + "x" * 24
    with store.connect(True) as db:
        db.execute(
            "INSERT INTO sessions VALUES(?,?,?)",
            (digest(token), "alice", int(time.time()) + 60),
        )
    header = {
        "authorization": "Bearer " + token,
        "id": "ack",
        "key": key,
        "index": "1",
        "sha": sha(b"tail"),
    }

    async def verify():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=c.app), base_url=edge.ORIGIN
        ) as client:
            for duplicate in (False, True):
                ack = json.loads(await edge.forward(client, header, b"tail"))
                assert (
                    ack["status"] == 200
                    and json.loads(ack["body"])["duplicate"] is duplicate
                )
            with pytest.raises(ValueError):
                await edge.forward(client, {**header, "key": "../bad"}, b"tail")
            bad = json.loads(await edge.forward(client, header, b"oops"))
            assert bad["status"] == 422
            with store.connect(True) as db:
                db.execute("DELETE FROM sessions WHERE hash=?", (digest(token),))
            revoked = json.loads(await edge.forward(client, header, b"tail"))
            assert revoked["status"] == 401

    asyncio.run(verify())


def test_lossless_validation_and_lightweight_preview(setup, monkeypatch):
    import cv2
    import numpy as np

    c, store, _meta, path, buf = setup
    send(c, path, 0, buf[:-4])
    send(c, path, 1, b"tail")
    c.post(path + "/complete", json={})
    assert transfers.process_next(store)
    uid = c.get(path).json()["upload"]["upload_id"]
    ep = "/api/v1/uploads/" + uid + "/preview"
    rgb = np.full((720, 1280, 3), 120, dtype=np.uint8)
    calls = []

    def pick(src, view, frame):
        calls.append(frame)
        return None, rgb, None, None, 20 if frame is None else frame

    monkeypatch.setattr(transfers.media, "preview_with_index", pick)
    monkeypatch.setattr(transfers.media, "capture_check", lambda *_: "ok")
    a = c.get(ep + "?frame=10").json()
    b = c.get(ep + "?image_format=jpeg").json()
    raw = c.get(ep).json()
    assert a["preview_id"] != b["preview_id"] == raw["preview_id"]
    assert b["frame"] == 20
    assert c.get(ep + "?frame=20&image_format=jpeg").json() == b
    assert calls == [10, None]
    jpg = c.get(b["image_url"])
    png = c.get(raw["image_url"])
    assert jpg.headers["content-type"] == "image/jpeg"
    assert png.content.startswith(b"\x89PNG")
    assert cv2.imdecode(np.frombuffer(jpg.content, np.uint8), 1).shape == rgb.shape
    assert c.get(b["image_url"], headers=B).status_code == 404
    assert c.get(ep + "?image_format=jpeg", headers=B).status_code == 404
    assert c.get(ep + "?image_format=other").status_code == 422
