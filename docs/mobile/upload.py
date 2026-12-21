"""BBA resumable video upload. Requires Python 3.10+ and requests."""

import argparse
import hashlib
import random
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from getpass import getpass
from pathlib import Path

import requests


def checksum(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


class Rejected(RuntimeError):
    def __init__(self, status, error):
        self.status = status
        self.code = error.get("code")
        super().__init__(f"HTTP {status} {self.code or ''} {error.get('message', '')}")


class Client:
    def __init__(self, base, token="", retry=None):
        if not base.startswith("https://"):
            raise ValueError("HTTPS required")
        self.base = base.rstrip("/")
        self.token = token
        self.local = threading.local()
        self.retry = retry
        self.stopped = threading.Event()
        self.standard_slots = threading.BoundedSemaphore(3)
        self.edge_disabled = threading.Event()
        self.edge_lock = threading.Lock()
        self.edge_failures = 0

    def call(self, method, path, tries=8, **kwargs):
        if not hasattr(self.local, "s"):
            self.local.s = requests.Session()
            self.local.s.trust_env = False
            self.local.s.proxies.update(requests.utils.get_environ_proxies(self.base))
        headers = kwargs.pop("headers", {})
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        for i in range(tries):
            delay = 0
            if method == "PUT" and self.stopped.is_set():
                raise RuntimeError("Paused")
            try:
                r = self.local.s.request(
                    method,
                    self.base + path,
                    headers=headers,
                    timeout=(15, 70 if path.startswith("/fast-parts/") else 165),
                    allow_redirects=False,
                    **kwargs,
                )
                if r.status_code == 204:
                    return None
                if r.status_code in (200, 201, 202):
                    return r.json()
                reason = str(r.status_code)
                try:
                    error = r.json().get("error", {})
                except ValueError:
                    error = {}
                if (
                    r.status_code not in (408, 425, 429, 500, 502, 503, 504)
                    or error.get("retryable") is False
                ):
                    raise Rejected(r.status_code, error)
                if r.headers.get("Retry-After", "").isdigit():
                    delay = int(r.headers["Retry-After"])
            except (
                requests.ConnectionError,
                requests.Timeout,
                requests.exceptions.ChunkedEncodingError,
                requests.exceptions.JSONDecodeError,
            ) as exc:
                reason = type(exc).__name__
                self.local.s.close()
            if i + 1 < tries:
                if self.retry:
                    self.retry(reason)
                self.stopped.wait(max(delay, random.uniform(0.25, min(30, 2**i))))
        raise RuntimeError(
            f"{method} {path} failed: {reason}. Rerun with the same file to resume."
        )

    def start(self, path):
        data = {
            "file_name": path.name,
            "size_bytes": path.stat().st_size,
            "sha256": checksum(path),
        }
        state = self.call("POST", "/transfers", json=data)
        if (
            state["sha256"] != data["sha256"]
            or state["size_bytes"] != data["size_bytes"]
        ):
            raise RuntimeError("Server returned a different file")
        return state

    def send(self, path, state, i):
        size = state["chunk_bytes"]
        with path.open("rb") as f:
            f.seek(i * size)
            data = f.read(size)
        if len(data) != min(size, state["size_bytes"] - i * size):
            raise RuntimeError("File length changed")
        sha = hashlib.sha256(data).hexdigest()
        headers = {"Content-Type": "application/octet-stream", "X-Part-SHA256": sha}
        key = state["transfer_id"]
        r = None
        if state.get("edge_permit") and not self.edge_disabled.is_set():
            try:
                r = self.call(
                    "PUT",
                    f"/fast-parts/{key}/{i}",
                    data=data,
                    tries=2,
                    headers={**headers, "X-BBA-Permit": state["edge_permit"]},
                )
                with self.edge_lock:
                    self.edge_failures = 0
            except Rejected as exc:
                if exc.status not in (403, 404, 405):
                    raise
                self.edge_disabled.set()
            except RuntimeError:
                if self.stopped.is_set():
                    raise
                with self.edge_lock:
                    self.edge_failures += 1
                    if self.edge_failures >= 3:
                        self.edge_disabled.set()
        if r is None:
            if state.get("edge_permit") and self.retry:
                self.retry("standard fallback")
            with self.standard_slots:
                r = self.call(
                    "PUT", f"/transfers/{key}/parts/{i}", data=data, headers=headers
                )
        if r["index"] != i or r["sha256"] != sha:
            raise RuntimeError("Invalid receipt")
        return r

    def send_missing(self, path, s, workers):
        received = set(s["received"])
        todo = iter(i for i in range(s["parts"]) if i not in received)
        print(f"Resuming {len(received)}/{s['parts']}", flush=True)
        self.stopped.clear()
        self.edge_disabled.clear()
        self.edge_failures = 0
        workers = min(workers, s.get("parallelism", 3) if s.get("edge_permit") else 3)
        started = time.monotonic()
        sent = 0
        with ThreadPoolExecutor(workers) as pool:
            pending = set()
            try:
                while True:
                    while len(pending) < workers:
                        index = next(todo, None)
                        if index is None:
                            break
                        pending.add(pool.submit(self.send, path, s, index))
                    if not pending:
                        return
                    done, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for task in done:
                        i = task.result()["index"]
                        received.add(i)
                        sent += min(
                            s["chunk_bytes"], s["size_bytes"] - i * s["chunk_bytes"]
                        )
                        speed = sent / 1048576 / max(time.monotonic() - started, 0.001)
                        print(
                            f"{len(received)}/{s['parts']}  {speed:.2f} MiB/s",
                            flush=True,
                        )
            except BaseException:
                self.stopped.set()
                raise

    def upload(self, path, workers=12):
        if not 1 <= workers <= 12:
            raise ValueError("Use 1 to 12 workers")
        s = self.start(path)
        sha = s["sha256"]
        endpoint = "/transfers/" + s["transfer_id"]
        print(endpoint, flush=True)
        if s["state"] == "failed" and s["error_code"] == "PROCESSING_FAILED":
            s = self.call("POST", endpoint + "/complete", json={})
        rounds = 0
        polls = 0
        last = None
        while s["state"] != "ready":
            if last != s["state"]:
                last = s["state"]
                print(last, flush=True)
            if s["state"] == "failed":
                raise RuntimeError(s["error_code"])
            if s["state"] == "receiving":
                rounds += 1
                if rounds > 3:
                    raise RuntimeError(
                        "Repeated missing parts. Check file and server storage."
                    )
                self.send_missing(path, s, workers)
                try:
                    s = self.call("POST", endpoint + "/complete", json={})
                    continue
                except Rejected as exc:
                    if exc.code != "MISSING_PARTS":
                        raise
            else:
                time.sleep(1 if polls < 5 else 5)
                polls += 1
            s = self.call("GET", endpoint)
        if s["verified_sha256"] != sha:
            raise RuntimeError("Checksum mismatch")
        print("SHA-256 verified", sha)
        return s["upload"]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("video", type=Path)
    p.add_argument("username")
    p.add_argument("--base", default="https://bba-api.reflectstars.dev/api/v1")
    p.add_argument("--workers", type=int, default=12, choices=range(1, 13))
    args = p.parse_args()
    client = Client(
        args.base, retry=lambda reason: print("Retrying", reason, flush=True)
    )
    try:
        limits = client.call("GET", "/health")
        if (
            not args.video.is_file()
            or not 0 < args.video.stat().st_size <= limits["max_resumable_bytes"]
        ):
            p.error("Check video path and size")
        client.token = client.call(
            "POST",
            "/auth/login",
            tries=1,
            json={"username": args.username, "password": getpass()},
        )["access_token"]
        print(client.upload(args.video, args.workers))
    except KeyboardInterrupt:
        raise SystemExit(
            "Paused. Rerun with the same account and file to resume."
        ) from None
    except (OSError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None
    finally:
        if client.token:
            try:
                client.call("POST", "/auth/logout", tries=1, json={})
            except RuntimeError:
                print("Logout could not be confirmed.")
