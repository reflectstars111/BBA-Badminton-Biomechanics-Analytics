import json
import time
from pathlib import Path

import pytest
from badminton_data_process.mobile import api, practice
from badminton_data_process.mobile.practice_bank import (
    AX,
    LEI,
    MATCHES,
    NAMES,
    REVISION,
    baseline,
    classify,
    compatible,
    sha,
)
from badminton_data_process.mobile.store import Store, digest
from fastapi.testclient import TestClient


def bank(folder):
    folder.mkdir()
    sources, pair = [], []
    for i, (key, m) in enumerate(MATCHES.items()):
        r = {
            "rally_id": key + "-001",
            "game": i + 1,
            "near": AX,
            "far": LEI,
            "start_frame": 5,
            "end_frame": 80,
        }
        sources.append(
            {
                "match_id": m.id,
                "source_id": m.video,
                "day": m.day,
                "event": m.event,
                "file": key + ".mp4",
                "fps": 30,
                "identity_confirmed": True,
                "rallies": [r],
                "windows": 1,
                "excluded_indices": [],
            }
        )
        files = {}
        for part in ("preview", "replay"):
            f = folder / (key + part + ".mp4")
            f.write_bytes(part.encode() * 10)
            files[part] = {"name": f.name, "sha256": sha(f)}
        pair.append(
            dict(
                **r,
                match_id=m.id,
                source_id=m.video,
                frames=[12, 30, 50 + i],
                start=5,
                player=AX,
                opponent=LEI,
                side="near",
                code=("APA", "APP")[i],
                strokes=["杀球", "挡球", "网前球"],
                files=files,
            )
        )
    manifest = {
        "players": NAMES,
        "revision": REVISION,
        "sources": sources,
        "dataset": "test",
        "records": [],
        "pairs": [pair],
    }
    (folder / "bank.json").write_text(json.dumps(manifest))
    return manifest


def test_gates_and_metrics(tmp_path):
    folder = tmp_path / "library"
    manifest = bank(folder)
    a, b = manifest["pairs"][0]
    assert compatible(a, b)
    for update in [
        {"player": LEI},
        {"opponent": AX},
        {"side": "far"},
        {"code": "APA"},
        {"match_id": a["match_id"]},
        {"source_id": a["source_id"]},
        {"strokes": ["吊球", "挡球", "杀球"]},
        {"frames": [12, 37, 55]},
    ]:
        assert not compatible(a, dict(b, **update))
    assert compatible(a, dict(b, frames=[12, 36, 56]))
    rows = [{"player": AX, "code": c} for c in ("APA", "APP", "NPA", "PNA", "PNP")]
    rows.append({"player": LEI, "code": "APP"})
    assert [
        (r["k"], r["success"], r["total"]) for r in baseline(rows, MATCHES["0003"], AX)
    ] == [("keep", 1, 2), ("create", 1, 3), ("escape", 1, 2)]
    assert (
        classify(
            {
                "Foundational Actions Level": {"hit type": "kill"},
                "Tactical Semantics Level": {"player actions": ["passive"]},
            }
        )
        == "?"
    )
    manifest["pairs"] *= 2
    (folder / "bank.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="Repeated"):
        practice.load_bank(folder)
    (folder / a["files"]["replay"]["name"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="Invalid practice clip"):
        practice.load_bank(folder)


@pytest.mark.parametrize("choice", ["A", "UNSURE"])
def test_blind_scoring_and_isolation(tmp_path, choice):
    store = Store(Path.cwd(), tmp_path.resolve()).init()
    with store.connect(True) as db:
        for u in ("alice", "bob"):
            db.execute("INSERT INTO accounts VALUES(?,?,?,?)", (u, u, b"x", b"x"))
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (digest(u), u, int(time.time()) + 300),
            )
    path = "/api/v1/practice"
    auth = {"Authorization": "Bearer alice"}
    other = {"Authorization": "Bearer bob"}
    with TestClient(api.create_app(store)) as client:
        assert client.get(path, headers=auth).status_code == 404
    bank(store.home / "practice-v1")
    with TestClient(api.create_app(store)) as client:
        assert client.get(path).status_code == 401
        assert client.get(path + "/play").status_code == 200
        assert (
            client.get(path + "/baselines", headers=other).json()["sources"][0][
                "rallies"
            ][0]["near"]
            == AX
        )
        q = client.get(path, headers=auth).json()["questions"][0]
        assert q["result"] is None and "answer" not in json.dumps(q)
        preview = q["clips"][0]["preview_url"]
        replay = preview.replace("preview", "replay")
        vote = path + "/" + q["id"] + "/answer"

        def answer(v):
            return client.post(vote, headers=auth, json={"choice": v})

        assert client.get(replay, headers=auth).status_code == 403
        assert client.get(preview, headers=other).status_code == 404
        assert (
            client.get(preview, headers={**auth, "Range": "bytes=9999999-"}).status_code
            == 416
        )
        assert client.get(q["clips"][1]["preview_url"], headers=auth).status_code == 200
        assert answer(choice).status_code == 409
        assert (
            client.get(preview, headers={**auth, "Range": "bytes=0-2"}).status_code
            == 206
        )
        result = answer(choice).json()
        assert result["counted"] == int(choice != "UNSURE") and result[
            "skipped"
        ] == int(choice == "UNSURE")
        assert result["questions"][0]["result"]["answer"] in ("A", "B")
        assert answer(choice).json() == result
        assert answer("B").status_code == 409
        assert client.get(replay, headers=auth).status_code == 200
        assert client.get(replay, headers=other).status_code == 404
        assert client.get(path, headers=other).json()["questions"][0]["result"] is None
    with TestClient(api.create_app(store)) as client:
        assert client.get(path, headers=auth).json() == result
