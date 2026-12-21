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
