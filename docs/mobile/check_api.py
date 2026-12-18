"""在电脑上核验真实联调接口。Python 3.10+，无需第三方库。"""
from getpass import getpass
import json
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError

BASE = "https://bba-api.reflectstars.dev/api/v1"



class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


opener = build_opener(NoRedirect())


def fetch(path, token=None, *, method="GET", data=None, expect=200, ranged=False):
    headers = {"User-Agent": "BBA-Android-Integration/0.4.0", "Accept": "*/*"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if ranged:
        headers["Range"] = "bytes=10-29"
    if data is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(data).encode("utf-8")
    if path.startswith("/api/v1/"):
        path = path[len("/api/v1"):]
    if not path.startswith("/"):
        raise ValueError("预期相对路径")
    request = Request(BASE + path, data=data, headers=headers, method=method)
    try:
        response = opener.open(request, timeout=45)
    except HTTPError as e:
        response = e
    with response:
        if response.status != expect:
            raise RuntimeError(f"{method} {path} 收到 {response.status}，预期 {expect}，请求 ID {response.headers.get('X-Request-ID')}")
        if expect == 206:
            if len(response.read(21)) != 20 or not response.headers.get("Content-Range", "").startswith("bytes 10-29/"):
                raise RuntimeError("Range 响应不符合预期")
        elif expect == 200 and method in ("GET", "POST"):
            return json.load(response)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="验证两个账号各自的一份完成报告。")
    parser.add_argument("account_a")
    parser.add_argument("task_a")
    parser.add_argument("account_b")
    parser.add_argument("task_b")
    args = parser.parse_args()
    if args.account_a == args.account_b or args.task_a == args.task_b:
        parser.error("请提供两个不同的账号和任务")
    tasks = {args.account_a: args.task_a, args.account_b: args.task_b}
    print("健康检查", fetch("/health"))
    passwords = {name: getpass(name + " 密码（输入不回显） ") for name in tasks}
    sessions = {}
    try:
        for name, password in passwords.items():
            token = fetch("/auth/login", method="POST", data={"username": name, "password": password})["access_token"]
            sessions[name] = token
            if fetch("/auth/me", token)["username"] != name:
                raise RuntimeError("账号不一致")
            print(name, "登录成功")
        for name, task in tasks.items():
            token = sessions[name]
            other = next(v for k, v in sessions.items() if k != name)
            path = "/analyses/" + task
            state = fetch(path, token)
            if not state["report_ready"]:
                raise RuntimeError("任务还未生成报告")
            report = fetch(path + "/report", token)
            print(name, task, state["status"], report["scope"], "图表数", len(report["charts"]))
            metadata = report["chart_metadata"]
            if not metadata or {c["key"]: c["url"] for c in metadata} != report["charts"]:
                raise RuntimeError("图表映射不完整")
            print("回合质量", [(r["rally_id"], r["quality"]["grade"], r["quality"]["score"]) for r in report["rallies"]])
            timeline = report["timeline"]
            if timeline["status"] != "verified":
                raise RuntimeError(timeline["reason"])
            for seg in timeline["segments"]:
                start = seg["source_start_ms"]
                target = seg["analysis_start_ms"]
                query = path + f"/seek?from_track=source&time_ms={start}"
                if fetch(query, token)["analysis_ms"] != target:
                    raise RuntimeError("原片到成片定位错误")
                fetch(query, other, expect=404)
                reverse = path + f"/seek?from_track=analysis&time_ms={target}"
                if fetch(reverse, token)["source_ms"] != start:
                    raise RuntimeError("成片到原片定位错误")
            for before, after in zip(timeline["segments"], timeline["segments"][1:]):
                if before["source_end_ms"] < after["source_start_ms"]:
                    gap = before["source_end_ms"]
                    if fetch(path + f"/seek?from_track=source&time_ms={gap}", token)["mapped"]:
                        raise RuntimeError("被剪掉的区间不应跳转")
            print("时间轴验证通过", len(timeline["segments"]), "段")
            fetch(path, other, expect=404)
            fetch(path + "/report", other, expect=404)
            for media in (report["media_url"], report["analysis_video_url"], *list(report["charts"].values())[:1]):
                if not media:
                    raise RuntimeError("缺少视频")
                fetch(media, token, expect=206, ranged=True)
                fetch(media, other, expect=404, ranged=True)
                fetch(media, expect=401, ranged=True)
            answer = fetch(path + "/questions", token, method="POST", data={"side": "near", "query": "怎么练"})
            print("生成方式", answer["engine"], answer["model"], answer["fallback_reason"])
            if answer["engine"] == "llm" and (not answer["evidence_ids"] or not answer["model"]):
                raise RuntimeError("生成回答缺少证据或模型标识")
            print("媒体分段与跨账号隔离通过，教练回答模式", answer["mode"], "证据数", len(answer["evidence_ids"]))
    finally:
        for name, token in sessions.items():
            fetch("/auth/logout", token, method="POST", expect=204)
            fetch("/auth/me", token, expect=401)
            print(name, "已退出，旧令牌已失效")
    print("检查完成")


if __name__ == "__main__":
    main()
