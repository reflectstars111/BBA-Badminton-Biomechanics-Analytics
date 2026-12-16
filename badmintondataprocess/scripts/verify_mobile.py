"""Exercise a private real GPU run end-to-end without existing accounts or external HTTP."""

import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from time import sleep

from fastapi.testclient import TestClient

from badminton_data_process.mobile.api import create_app
from badminton_data_process.mobile.store import Store

BASE = "/api/v1"


def main():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="bba-mobile-") as tmp:
        home = Path(tmp).resolve()
        store = Store(root, home, registration=True)
        with TestClient(create_app(store)) as client:
            accounts = []
            for username in ("player1", "player2"):
                data = dict(username=username, password=secrets.token_urlsafe(20))
                client.post(BASE + "/auth/register", json=data).raise_for_status()
                login = client.post(BASE + "/auth/login", json=data).raise_for_status().json()
                accounts.append({"Authorization": "Bearer " + login["access_token"]})
            first, other = accounts
            with (root.parent / "videos/demo.mp4").open("rb") as video:
                result = client.post(
                    BASE + "/uploads", files={"file": ("demo.mp4", video)}, headers=first
                )
            print("Upload", result.status_code, result.text, flush=True)
            upload = result.raise_for_status().json()
            path = BASE + "/uploads/" + upload["upload_id"]
            preview = client.get(path + "/preview", headers=first).raise_for_status().json()
            print("Frame", preview["frame"], preview["reference_points"], flush=True)
            body = {
                k: preview[k]
                for k in ("upload_id", "preview_id", "input_kind", "view_kind", "reference_points")
            }
            headers = {**first, "Idempotency-Key": "mobile-demo"}
            job = client.post(BASE + "/analyses", json=body, headers=headers).raise_for_status().json()
            assert client.post(BASE + "/analyses", json=body, headers=headers).json() == job
            task = BASE + "/analyses/" + job["analysis_id"]
            for url in (path + "/preview", preview["image_url"], upload["media_url"], task):
                assert client.get(url, headers=other).status_code == 404
            print("Queued", job, flush=True)
        env = dict(
            os.environ,
            BBA_PROJECT_ROOT=str(root),
            BBA_MOBILE_HOME=tmp,
            BBA_CLUSTER_MODE="0",
            BBA_SHUTTLE_BACKEND="default",
        )
        with subprocess.Popen(
            [sys.executable, "-m", "badminton_data_process.mobile", "worker", "--once"],
            env=env,
            cwd=root,
        ) as worker, TestClient(create_app(store)) as client:
            last = None
            while worker.poll() is None:
                state = client.get(task, headers=first).raise_for_status().json()
                if state["stage"] != last:
                    print("Stage", state, flush=True)
                    last = state["stage"]
                sleep(1)
            assert worker.returncode == 0
            status = client.get(task, headers=first).json()
            assert status["report_ready"], status
            raw = client.get(task + "/report", headers=first).raise_for_status()
            assert tmp not in raw.text and "run_dir" not in raw.text and "outputs/" not in raw.text
            report = raw.json()
            print(
                "Report",
                status,
                report["scope"],
                report["initiative"],
                len(report["evidence"]),
                flush=True,
            )
            assert client.get(task + "/report", headers=other).status_code == 404
            for url in (report["media_url"], report["analysis_video_url"], *report["charts"].values()):
                assert client.get(url, headers=other).status_code == 404
                assert client.head(url, headers=first).status_code == 200
                chunk = client.get(url, headers={**first, "Range": "bytes=10-29"})
                assert chunk.status_code == 206 and len(chunk.content) == 20
            question = dict(side="near", query="攻防转折")
            answer = (
                client.post(task + "/questions", headers=first, json=question).raise_for_status().json()
            )
            print("Coach", answer["sample_size"], answer["evidence_ids"], flush=True)
            assert set(answer["evidence_ids"]) <= {e["id"] for e in answer["evidence"]}
            if report["initiative_by_side"]["near"]["pressure"]:
                assert answer["evidence_ids"]
            summary = client.post(
                task + "/questions", headers=first, json=dict(side="near", query="怎么练")
            )
            assert summary.raise_for_status().json()["mode"] == "report"
            r = report["rallies"][0]
            hit = next(e for e in r["events"] if e["side"] and e["stroke"] not in (None, "发球"))
            action = dict(
                revision=1,
                rally_id=r["rally_id"],
                frame=hit["frame"],
                op="confirm",
                side=hit["side"],
                stroke=hit["stroke"],
            )
            url = task + "/review-actions"
            assert client.post(url, json=action, headers=other).status_code == 404
            revised = client.post(url, json=action, headers=first).raise_for_status().json()
            assert revised["revision"] == 2 and any(s["confirmed"] for s in revised["strokes"])
            assert client.post(url, json=action, headers=first).status_code == 409
            undone = (
                client.post(url, json=dict(op="undo", revision=2), headers=first)
                .raise_for_status()
                .json()
            )
            assert undone["revision"] == 3 and undone["strokes"] == report["strokes"]
            assert client.delete(path, headers=first).status_code == 204
            assert client.get(upload["media_url"], headers=first).status_code == 404
            print(
                "OK: restart, real report, isolation, Range, review, conflict, undo, removal", flush=True
            )


if __name__ == "__main__":
    main()
