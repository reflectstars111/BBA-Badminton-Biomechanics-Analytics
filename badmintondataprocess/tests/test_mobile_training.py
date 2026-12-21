import csv
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
from badminton_data_process.mobile import api, match_profile
from badminton_data_process.mobile.store import Store, digest, dump
from fastapi.testclient import TestClient


def test_visual_change_from_tracks(tmp_path):
    folder = tmp_path / "annotations"
    folder.mkdir()
    path = tmp_path / "source.mp4"
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 30, (160, 120))
    with (folder / "player_tracks.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "rally_id",
                "frame_id",
                "player_id",
                "confidence",
                "bbox_x1",
                "bbox_y1",
                "bbox_x2",
                "bbox_y2",
            ]
        )
        for i in range(3):
            frame = np.zeros((120, 160, 3), np.uint8)
            colors = [(225, 35, 25), (20, 20, 220)]
            if i == 1:
                colors.reverse()
            if i == 2:
                colors[0] = colors[1]
            frame[:, :80], frame[:, 80:] = colors
            for n in range(30):
                out.write(frame)
                for j, side in enumerate(["near", "far"]):
                    writer.writerow([str(i), n, side, 0.9, j * 80, 0, j * 80 + 80, 115])
    out.release()
    r = {
        "analysis_id": "example",
        "revision": 1,
        "scope": "dual_side",
        "rallies": [
            {
                "rally_id": str(i),
                "source_start_frame": i * 30,
                "source_end_frame": i * 30 + 30,
                "fps": 30,
            }
            for i in range(3)
        ],
    }
    features = match_profile.extract(tmp_path, path, r, {})
    profile = match_profile.resolve(r, features, 0, {}, "u")
    assert profile.unresolved_rallies == ["2"]
    assert (
        len(profile.changes) == 1 and profile.rallies[0].near == profile.rallies[1].far
    )
    assert not profile.identity_confirmed
    edit = {"players": ["甲", "乙"], "near_by_rally": {"2": 2}, "match": "same"}
    fixed = match_profile.resolve(r, features, 1, edit, "u")
    assert fixed.identity_confirmed and fixed.players[fixed.rallies[2].near] == "乙"
    assert set(fixed.players).isdisjoint(
        match_profile.resolve(r, features, 1, edit, "bob").players
    )


def create(store, key, code, source, user="alice"):
    uid = "u_" + digest(key)[:32]
    folder = store.folder(uid)
    folder.mkdir()
    out = cv2.VideoWriter(
        str(folder / "source.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 50, (160, 120)
    )
    for n in range(125):
        out.write(np.full((120, 160, 3), n, np.uint8))
    out.release()
    events = [
        {
            "frame": f,
            "time_ms": f * 20,
            "side": "far" if j == 1 else "near",
            "source": "candidate",
            "stroke": "杀球",
            "level": code[j],
            "pressure": "未标注",
        }
        for j, f in enumerate((20, 45, 70))
    ]
    r = {
        "rally_id": "001",
        "source_start_frame": 10,
        "source_end_frame": 120,
        "fps": 50,
        "events": events,
        "quality": {"grade": "good", "calibration_ok": True},
    }
    data = {
        "analysis_id": key,
        "revision": 1,
        "scope": "dual_side",
        "rallies": [r],
        "evidence": [
            {"eligibility": "experimental", "rally_id": "001", "events": events}
        ],
    }
    with store.connect(True) as db:
        db.execute("INSERT INTO uploads VALUES(?,?,?,?,?)", (uid, user, 1, "{}", key))
        db.execute(
            """INSERT INTO jobs(id,owner,upload,idem,params,status,created,updated,revision,report)
                   VALUES(?,?,?,?,'{}','success',1,1,1,?)""",
            (key, user, uid, key, dump(data)),
        )
        db.execute(
            "INSERT INTO match_profiles(job,features) VALUES(?,?)",
            (key, dump({"source": source, "pairs": {}})),
        )
    return uid


@pytest.fixture
def context(tmp_path):
    store = Store(Path.cwd(), tmp_path.resolve()).init()
    for u in ("alice", "bob"):
        with store.connect(True) as db:
            db.execute("INSERT INTO accounts VALUES(?,?,?,?)", (u, u, b"x", b"x"))
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (digest(u), u, int(time.time()) + 300),
            )
    uid = create(store, "a", ["主动", "被动", "主动"], "one")
    with TestClient(
        api.create_app(store), headers={"Authorization": "Bearer alice"}
    ) as client:
        yield client, store, uid


BASE = "/api/v1/analyses/a/training"
OTHER = {"Authorization": "Bearer bob"}


def test_user_clip_score_and_revision(context, tmp_path):
    c, store, _ = context
    assert c.get(BASE, headers=OTHER).status_code == 404
    d = c.get(BASE).json()
    assert d["windows"] == 1 and d["records"][0]["success"] == 1
    q = d["questions"][0]
    preview = q["clips"][0]["preview_url"]
    assert q["result"] is None
    replay = preview.replace("/preview", "/replay")
    vote = BASE + "/" + q["id"] + "/answer"
    assert c.get(replay).status_code == 403
    assert c.post(vote, json={"choice": "ACTIVE"}).status_code == 409
    assert c.get(preview, headers=OTHER).status_code == 404
    resp = c.get(preview)
    assert resp.status_code == 200
    p = tmp_path / "preview.mp4"
    p.write_bytes(resp.content)
    v = cv2.VideoCapture(str(p))
    assert v.get(7) == 46 and v.get(5) == 50
    v.release()
    assert c.post(vote, json={"choice": "A"}).status_code == 422
    for _ in range(2):
        result = c.post(vote, json={"choice": "ACTIVE"}).json()
        assert result["correct"] == result["counted"] == 1
    assert c.post(vote, json={"choice": "EVEN"}).status_code == 409
    assert c.get(replay, headers={"Range": "bytes=0-99"}).status_code == 206
    body = {**d["settings"], "players": ["一", "二"], "match": "首场"}
    assert c.put(BASE + "/identity", json=body, headers=OTHER).status_code == 404
    assert c.put(BASE + "/identity", json=body).json()["profile"]["identity_confirmed"]
    assert c.put(BASE + "/identity", json=body).status_code == 409
    assert c.get(replay).status_code == 404
    assert c.get(BASE).json()["counted"] == 0
    with store.connect(True) as db:
        db.execute(
            "UPDATE jobs SET revision=2,report=json_set(report,'$.revision',2,'$.rallies[0].events[0].pressure','均势')"
        )
    assert not c.get(BASE).json()["questions"]


def test_independent_pair(context):
    c, store, _ = context
    other = create(store, "b", ["主动", "被动", "被动"], "two")
    path = BASE + "?against=b"
    assert not c.get(path).json()["questions"]
    for job in ("a", "b"):
        body = {
            "players": ["A", "B"],
            "match": "same",
            "revision": 1,
            "profile_version": 0,
        }
        assert (
            c.put(
                BASE.replace("/a/", "/" + job + "/") + "/identity", json=body
            ).status_code
            == 200
        )
    assert not c.get(path).json()["questions"]
    assert (
        c.put(
            BASE + "/identity", json={**body, "profile_version": 1, "match": "other"}
        ).status_code
        == 200
    )
    d = c.get(path).json()
    q = d["questions"][0]
    assert len(q["clips"]) == 2 and len(d["records"]) == 2
    for clip in q["clips"]:
        assert c.get(clip["preview_url"]).status_code == 200
    result = c.post(
        BASE + "/" + q["id"] + "/answer?against=b", json={"choice": "UNSURE"}
    ).json()
    assert result["skipped"] == 1 and result["counted"] == 0
    with store.connect(True) as db:
        db.execute(
            "UPDATE match_profiles SET features=json_set(features,'$.source','one') WHERE job='b'"
        )
    assert not c.get(path).json()["questions"]
    store.remove("alice", other)
    assert c.get(path).status_code == 404
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM match_progress").fetchone()[0] == 0


def test_reencoded_duplicates():
    left = {"source": "x", "signature": {"ms": 12500, "hashes": ["ab" * 90] * 5}}
    right = {
        "source": "y",
        "signature": {"ms": 12510, "hashes": ["ac" + "ab" * 89] * 5},
    }
    assert match_profile.duplicate(left, right)
    right["signature"]["hashes"] = ["cd" * 90] * 5
    assert not match_profile.duplicate(left, right)
    assert (
        match_profile.align([[0, 0, 0], [80, 0, 0]], [[25, 0, 0], [35, 0, 0]]) is None
    )
