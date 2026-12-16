"""Offline client fixture service. No video uploads, accounts, model calls or disk writes."""
import argparse
import copy
import json
import math
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "docs/mobile/fixtures.json").read_text(encoding="utf-8"))
VIDEO = ROOT / "videos/demo.mp4"
BASE = "/api/v1"
TASK = BASE + "/analyses/a_demo"
SCENARIOS = ("success", "partial", "rejected", "empty", "failed")


def report(scenario):
    data = copy.deepcopy(DATA["report"])
    if scenario == "partial":
        data.update(scope="near_only", evidence=[], coach_cards=[], strokes=[])
        data["players"][1].update(distance_m=None, avg_speed_mps=None,
                                  eligibility="not_eligible", reason="远端脚点覆盖不足")
        data["initiative"] = dict(eligibility="not_eligible", reason="缺少连续双端观测",
                                  pressure=None, kept=None, even=None, lost=None, pending=None)
    return data


def valid_points(points):
    return isinstance(points, list) and len(points) == 8 and all(
        type(x) in (int, float) and -2 <= x <= 3 and math.isfinite(x) for x in points
    )


class Handler(BaseHTTPRequestHandler):
    def reply(self, data, status=200):
        payload = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-BBA-Mock", "true")
        self.end_headers()
        self.wfile.write(payload)

    def error(self, status, code, message):
        self.reply(dict(error=dict(code=code, message=message, retryable=False,
                                   request_id="req_demo")), status)

    def video(self, head=False):
        size = VIDEO.stat().st_size
        start, end = 0, size - 1
        selection = self.headers.get("Range")
        if selection:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", selection)
            if match and match.group(1):
                start = int(match.group(1))
                end = min(int(match.group(2) or end), end)
            elif match and match.group(2):
                start = max(0, size - int(match.group(2)))
            else:
                start = size
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        self.send_response(206 if selection else 200)
        if selection:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end-start+1))
        self.send_header("Content-Type", "video/mp4")
        self.end_headers()
        if not head:
            with VIDEO.open("rb") as stream:
                stream.seek(start)
                try:
                    self.wfile.write(stream.read(end-start+1))
                except (ConnectionResetError, BrokenPipeError):
                    pass

    def do_HEAD(self):
        if urlsplit(self.path).path == BASE + "/media/demo.mp4":
            return self.video(head=True)
        self.send_error(404)

    def task(self, state):
        extra = {
            "queued": (None, None, None),
            "running": ("player_tracking", 42, None),
            "success": ("demo_rendering", 100, None),
            "partial": ("demo_rendering", 100, "部分指标缺少观测"),
            "rejected": ("court_calibration", None, "请重新确认四角"),
            "empty": ("rally_segmentation", None, "没有可用回合"),
            "failed": ("player_tracking", None, "计算任务失败"),
        }
        stage, percent, reason = extra[state]
        return dict(analysis_id="a_demo", status=state, stage=stage, progress_pct=percent,
                    eta_s=None, reason=reason, report_ready=state in ("success", "partial"))

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == BASE + "/media/demo.mp4":
            return self.video()
        if path == BASE + "/uploads/u_demo/preview":
            return self.reply(DATA["preview"])
        if path == TASK:
            self.server.polls += 1
            state = "running" if self.server.polls == 1 else self.server.scenario
            return self.reply(self.task(state))
        if path == BASE + "/analyses":
            return self.reply({"items": [self.task(self.server.scenario)], "next_cursor": None})
        if path == TASK + "/report":
            if self.server.scenario in ("success", "partial"):
                return self.reply(report(self.server.scenario))
            return self.error(409, "REPORT_UNAVAILABLE", "没有可用报告")
        self.error(404, "NOT_FOUND", "未配置该样例")

    def do_POST(self):
        path = urlsplit(self.path).path
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size < 0 or size > 8192 or self.headers.get("Transfer-Encoding"):
                return self.error(413, "MOCK_ONLY", "模拟服务不接收真实视频")
            body = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.error(400, "BAD_JSON", "请传 JSON 对象")
        if path == BASE + "/uploads":
            return self.reply(DATA["upload"], 201)
        if path == BASE + "/analyses":
            if (body.get("upload_id") != "u_demo" or body.get("preview_id") != "p_demo"
                    or body.get("view_kind") not in ("overhead", "low")
                    or body.get("input_kind") not in ("uncut", "clipped")
                    or not valid_points(body.get("reference_points"))):
                return self.error(422, "INVALID_INPUT", "核对预览、机位和八个坐标值")
            self.server.polls = 0
            return self.reply(self.task("queued"), 202)
        if path == TASK + "/questions":
            if self.server.scenario not in ("success", "partial"):
                return self.error(409, "REPORT_UNAVAILABLE", "没有可用报告")
            if body == DATA["question"] and self.server.scenario == "success":
                return self.reply(DATA["answer"])
            return self.reply(dict(answer="没有匹配的连续三拍。", sample_size=0,
                                   evidence_ids=[], mode="mock"))
        self.error(404, "NOT_FOUND", "未配置该样例")


def create_server(port, scenario):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.scenario = scenario
    server.polls = 0
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=8787, type=int)
    parser.add_argument("--scenario", choices=SCENARIOS, default="success")
    args = parser.parse_args()
    with create_server(args.port, args.scenario) as server:
        print(f"Mock only: http://127.0.0.1:{server.server_port}{BASE} ({args.scenario})", flush=True)
        server.serve_forever()
