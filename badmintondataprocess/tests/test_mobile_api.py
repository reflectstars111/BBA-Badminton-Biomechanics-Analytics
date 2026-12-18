from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import secrets
from time import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from badminton_data_process.mobile import api, media, reports, worker
from badminton_data_process.mobile.store import Store, uid, digest, dump

BASE = "/api/v1"


def test_tracked_but_unresolved_contacts_are_partial():
    result = dict(scope="dual_side", analysis_video_url="/demo", initiative=reports.summary([], True))
    state, reason = reports.report_status(result)
    assert state == "partial" and reason and result["initiative"]["pressure"] is None
    result["initiative"]["eligibility"] = "experimental"
    assert reports.report_status(result) == ("success", None)


@pytest.fixture
def store(tmp_path):
    return Store(Path.cwd(), tmp_path.resolve(), max_bytes=1024**2).init()


@pytest.fixture
def client(store):
    with TestClient(api.create_app(store)) as http:
        yield http


def identify(store):
    user, token = uid("user"), secrets.token_hex(18)
    with store.connect(True) as db:
        db.execute("INSERT INTO accounts VALUES(?,?,?,?)", (user, user, b"x", b"x"))
        db.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(token), user, int(time()) + 600))
    return user, {"Authorization": "Bearer " + token}


def seed(store):
    user, headers = identify(store)
    upload, preview, key = uid("u"), uid("p"), uid("m")
    folder = store.folder(upload)
    folder.mkdir()
    video = folder / "source.mp4"
    video.write_bytes(bytes(range(50)))
    with store.connect(True) as db:
        db.execute("INSERT INTO uploads VALUES(?,?,?,?,?)", (upload, user, int(time()), "{}", key))
        store.register_media(db, user, upload, video, key=key)
        db.execute(
            "INSERT INTO previews VALUES(?,?,?,?,?,?,?)",
            (preview, user, upload, "clipped", "low", 0, "{}"),
        )
    params = dict(
        upload_id=upload,
        preview_id=preview,
        input_kind="clipped",
        view_kind="low",
        reference_points=[0.3, 0.36, 0.66, 0.36, 1.1, 1.2, -0.1, 1.2],
    )
    return headers, params, BASE + "/media/" + key


def test_session_and_revocation(store, client):
    pw = secrets.token_urlsafe(16)
    data = {"username": "Review1", "password": pw}
    assert client.post(BASE + "/auth/register", json=data).status_code == 403
    invalid = client.post(BASE + "/auth/login", json=dict(data, username="!"))
    assert invalid.status_code == 422 and pw not in invalid.text
    store.create_account("review1", pw)
    wrong = client.post(BASE + "/auth/login", json=dict(data, password=pw + "x"))
    assert (
        wrong.status_code == 401 and wrong.json()["error"]["request_id"] == wrong.headers["X-Request-ID"]
    )
    login = client.post(BASE + "/auth/login", json=data).json()
    token = login["access_token"]
    headers = {"Authorization": "Bearer " + token}
    with store.connect() as db:
        assert db.execute("SELECT hash FROM sessions").fetchone()[0] == digest(token)
    assert client.get(BASE + "/auth/me", headers=headers).json()["username"] == "review1"
    assert client.post(BASE + "/auth/logout", headers=headers).status_code == 204
    assert client.get(BASE + "/auth/me", headers=headers).status_code == 401


def test_bodyless_logout_behind_proxy(store, client):
    _, headers = identify(store)

    def without_length(path, body=b""):
        req = client.build_request("POST", BASE + path, headers=headers, content=body)
        req.headers.pop("content-length", None)
        return client.send(req).status_code

    assert without_length("/uploads") == 411
    assert without_length("/auth/login") == 411
    assert without_length("/auth/logout", b"unexpected") == 411
    assert without_length("/auth/logout") == 204
    assert client.get(BASE + "/auth/me", headers=headers).status_code == 401


def test_published_routes_and_auth_contract(client):
    spec = client.get("/openapi.json").json()
    published = Path(__file__).resolve().parents[2] / "docs/mobile/openapi.json"
    checked_in = json.loads(published.read_text(encoding="utf-8"))
    assert set(spec["paths"]) == set(checked_in["paths"])
    for path, endpoints in spec["paths"].items():
        assert set(endpoints) == set(checked_in["paths"][path])
        for route in endpoints.values():
            if path.rsplit("/", 1)[1] not in ("register", "login", "health"):
                assert route["security"] == [{"HTTPBearer": []}]
    for name in ("Report", "Event", "Upload", "Task", "Preview", "Answer", "Analysis"):

        def fields(doc):
            return set(doc["components"]["schemas"][name]["properties"])

        assert fields(checked_in) == fields(spec)


def test_seek_requires_task_ownership(client, store, monkeypatch):
    monkeypatch.setattr(media, "validate_preview", lambda *args: None)
    headers, params, _ = seed(store)
    task = client.post(BASE + "/analyses", headers={**headers, "Idempotency-Key": "seek"}, json=params).json()
    url = BASE + "/analyses/" + task["analysis_id"] + "/seek?from_track=source&time_ms=123"
    assert client.get(url, headers=headers).status_code == 409
    with store.connect(True) as db:
        db.execute("UPDATE jobs SET revision=1,report='{}' WHERE id=?", (task["analysis_id"],))
    assert client.get(url).status_code == 401
    assert client.get(url, headers=identify(store)[1]).status_code == 404
    assert client.get(url, headers=headers).json()["mapped"] is False


def test_expired_session_and_invalid_replay(client, store):
    headers, _, url = seed(store)
    with store.connect(True) as db:
        db.execute("UPDATE sessions SET expires=1")
    assert client.get(BASE + "/analyses", headers=headers).status_code == 401
    assert client.get(url, headers=headers).status_code == 401
    store.cleanup()
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0


def test_bad_uploads(store, client):
    _, headers = identify(store)
    url = BASE + "/uploads"
    assert client.post(url, files={"file": ("x.mp4", b"x")}).status_code == 401
    for name, content, code in [
        ("x.txt", b"test", 415),
        ("../x.mp4", b"garbage", 422),
        ("x.mp4", b"x" * (store.max_bytes + 1), 413),
    ]:
        r = client.post(url, files={"file": (name, content)}, headers=headers)
        assert r.status_code == code
    assert not list(store.home.glob("u_*"))


def test_private_range_media_and_retention(store, client):
    h, p, url = seed(store)
    _, other = identify(store)
    assert client.head(url).status_code == 401
    assert client.get(url, headers=other).status_code == 404
    assert client.head(url, headers=h).headers["content-length"] == "50"
    assert client.get(url, headers={**h, "Range": "bytes=-2"}).content == bytes([48, 49])
    assert client.get(url, headers={**h, "Range": "bytes=1-2,5-8"}).status_code == 416
    with store.connect(True) as db:
        db.execute("UPDATE media SET path='../mobile.sqlite3'")
        db.execute("UPDATE uploads SET created=1")
    assert client.get(url, headers=h).status_code == 404
    store.cleanup()
    assert not store.folder(p["upload_id"]).exists()
    assert client.get(url, headers=h).status_code == 404


def test_preview_ownership_binding_and_frame_boundary(store, client):
    h, p, _ = seed(store)
    _, other = identify(store)
    for user, code in ((h, 422), (other, 404)):
        r = client.post(
            BASE + "/analyses",
            headers=dict(user, **{"Idempotency-Key": "x"}),
            json=dict(p, view_kind="overhead"),
        )
        assert r.status_code == code
    assert client.post(BASE + "/analyses", headers=h, json=p).status_code == 422
    h["Idempotency-Key"] = "input"
    assert (
        client.post(BASE + "/analyses", headers=h, json=dict(p, reference_points=[0] * 7)).status_code
        == 422
    )


def test_idempotency_queue_and_restart(store, client, monkeypatch):
    h, params, _ = seed(store)
    _, other = identify(store)
    monkeypatch.setattr(media, "validate_preview", lambda *args: None)
    h["Idempotency-Key"] = "demo"
    path = BASE + "/analyses"
    with ThreadPoolExecutor(3) as pool:
        submissions = list(pool.map(lambda _: client.post(path, json=params, headers=h), range(3)))
    assert all(r.status_code == 202 for r in submissions)
    ids = {r.json()["analysis_id"] for r in submissions}
    assert len(ids) == 1
    first = ids.pop()
    detail = path + "/" + first
    assert client.post(path, json=dict(params, enable_shot_speed=False), headers=h).status_code == 409
    assert client.get(detail + "/report", headers=h).status_code == 409
    assert client.get(detail, headers=other).status_code == 404
    assert client.get(path, headers=other).json()["items"] == []
    assert client.delete(BASE + "/uploads/" + params["upload_id"], headers=h).status_code == 409
    assert worker.claim(store)["id"] == first
    assert worker.claim(store) is None
    worker.recover(store)
    assert worker.claim(store)["attempt"] == 2
    worker.recover(store)
    assert client.get(detail, headers=h).json()["status"] == "failed"
    h["Idempotency-Key"] = "retry"
    assert client.post(path, json=params, headers=h).status_code == 202
    first_page = client.get(path + "?limit=1", headers=h).json()
    assert first_page["next_cursor"] == first_page["items"][0]["analysis_id"]
    page = client.get(path, params={"cursor": first_page["next_cursor"]}, headers=h).json()
    assert page["items"][0]["analysis_id"] == first and page["next_cursor"] is None


@pytest.mark.parametrize("terminal", ["empty", "rejected", "failed"])
def test_termination_is_not_success(client, store, monkeypatch, terminal):
    headers, params, _ = seed(store)
    monkeypatch.setattr(media, "validate_preview", lambda *a: None)
    headers["Idempotency-Key"] = terminal
    url = BASE + "/analyses"
    task = client.post(url, headers=headers, json=params).json()

    def fake(request, progress):
        progress("player_tracking", 1, 2)
        run = request.runs_dir / request.run_id
        run.mkdir(parents=True)
        (run / "manifest.json").write_text(
            dump({"stages": [{"name": "player_tracking", "status": terminal}]})
        )
        raise ValueError("internal path /private/cache")

    monkeypatch.setattr(worker, "submit_web_analysis", fake)
    worker.work(store, once=True)
    response = client.get(url + "/" + task["analysis_id"], headers=headers)
    assert response.json()["status"] == terminal and not response.json()["report_ready"]
    assert "private/cache" not in response.text
