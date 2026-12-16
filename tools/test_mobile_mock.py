"""Run with python tools/test_mobile_mock.py from the checkout."""
import json
import unittest
from http.client import HTTPConnection
from threading import Thread

import mobile_mock as mock


class MobileContract(unittest.TestCase):
    def setUp(self):
        self.server = mock.create_server(0, "success")
        worker = Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, status=200, payload=None, headers=None, method=None):
        conn = HTTPConnection(*self.server.server_address, timeout=3)
        try:
            method = method or ("GET" if payload is None else "POST")
            body = json.dumps(payload).encode() if payload is not None else None
            conn.request(method, mock.BASE + path, body=body, headers=headers or {})
            response = conn.getresponse()
            data = response.read()
            self.assertEqual(response.status, status)
            if response.headers.get_content_type() == "application/json":
                return json.loads(data)
            return data
        finally:
            conn.close()

    def test_mock_journey(self):
        uid = self.call("/uploads", 201, {})["upload_id"]
        preview = self.call(f"/uploads/{uid}/preview")
        request = mock.DATA["create"]
        self.assertEqual(request["preview_id"], preview["preview_id"])
        self.call("/analyses", 422, dict(request, reference_points=[0]*7))
        created = self.call("/analyses", 202, request)
        self.assertEqual(created["status"], "queued")
        task = "/analyses/" + created["analysis_id"]
        self.assertEqual(self.call(task)["status"], "running")
        self.assertTrue(self.call(task)["report_ready"])
        detail = self.call(task + "/report")
        answer = self.call(task + "/questions", payload=mock.DATA["question"])
        window, = detail["evidence"]
        self.assertEqual(answer["evidence_ids"], [window["id"]])
        start = detail["rallies"][0]["source_start_ms"]
        self.assertEqual([start + e["time_ms"] for e in window["events"]], [3000, 3600, 4400])
        self.assertFalse(self.call(task + "/questions", payload={})["evidence_ids"])

    def test_terminal_states(self):
        task = "/analyses/a_demo"
        for outcome in mock.SCENARIOS:
            self.server.scenario = outcome
            self.call("/analyses", 202, mock.DATA["create"])
            self.call(task)
            state = self.call(task)
            self.assertEqual(state["status"], outcome)
            success = outcome in ("partial", "success")
            self.assertEqual(state["report_ready"], success)
            data = self.call(task + "/report", 200 if success else 409)
            if outcome == "partial":
                self.assertIsNone(data["players"][1]["distance_m"])
                self.assertIsNone(data["initiative"]["lost"])
                self.assertFalse(data["evidence"])

    def test_only_fixture_video(self):
        url = "/media/demo.mp4"
        self.assertEqual(self.call(url, method="HEAD"), b"")
        self.assertEqual(self.call(url, 206, headers={"Range": "bytes=4-7"}), b"ftyp")
        self.assertEqual(len(self.call(url, 206, headers={"Range": "bytes=-20"})), 20)
        self.call(url, 416, headers={"Range": "bytes=9-1"})
        self.call("/media/../README.md", 404)


if __name__ == "__main__":
    unittest.main()
