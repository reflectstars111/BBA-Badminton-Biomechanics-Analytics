"""Render the same tactical review in the results tab and for saved runs."""
from __future__ import annotations

import argparse
from html import escape
from pathlib import Path

from badminton_data_process.core.io import read_csv_rows, read_json
from badminton_data_process.webui.stroke_review import review_candidates
from badminton_data_process.tactics.agent import SIDES, STROKES, review
from badminton_data_process.webui.trajectory_viewer import viewer_data


def _speed(value):
    return f"{value:.2f}" if value is not None else "—"


def _share(data, label):
    count = data["counts"][label]
    if count is None:
        return "—"
    return f"{count} 拍（{count / data['classified']:.1%}）"


def _clip(example):
    rally = escape(str(example["rally"]))
    start, end = example["frames"][0], example["frames"][-1]
    time = example["seconds"][0]
    location = f"回合 {rally} · 第 {start} 帧"
    if start != end:
        location += f"至第 {end} 帧"
    if time is not None:
        location += f"（回合内 {time:.2f} 秒起）"
    sequence = " → ".join(("本方" if i % 2 == 0 else "对方") + label
                          for i, label in enumerate(example["strokes"]))
    return f"{location} · {sequence}"


def render_review(result):
    near, far = result["sides"]["near"], result["sides"]["far"]
    lines = [
        "### 双方移动与出球",
        "按球场近端、远端汇总单打表现。换边后请分段查看。移动速度单位为 m/s。",
    ]
    table = ["| 指标 | 近端 | 远端 |", "|---|---:|---:|"]
    for key, label in (("average_m_s", "平均移动速度"), ("peak_m_s", "峰值移动速度")):
        table.append(f"| {label} | {_speed(near[key])} | {_speed(far[key])} |")
    coverage = [f"{data['tracking_coverage']:.1%}" if data["tracking_coverage"] is not None
                else "—" for data in (near, far)]
    table.append(f"| 跟踪覆盖率 | {coverage[0]} | {coverage[1]} |")
    if near["speed_samples"] or far["speed_samples"]:
        speed_cells = [f"{data['estimated_shuttle_kmh']:.1f}（{data['speed_samples']} 拍）"
                       if data["speed_samples"] else "—" for data in (near, far)]
        table.append(f"| 平均离拍初速估计（km/h） | {speed_cells[0]} | {speed_cells[1]} |")
    totals = [f"{data['classified']} / {data['pending']}" if data["classified"] or data["pending"]
              else "—" for data in (near, far)]
    table.append(f"| 已分类候选 / 待核对 | {totals[0]} | {totals[1]} |")
    ratios = []
    for data in (near, far):
        total = data["classified"] + data["pending"]
        ratios.append(f"{data['classified'] / total:.1%}" if total else "—")
    table.append(f"| 球种分类覆盖率 | {ratios[0]} | {ratios[1]} |")
    if near["classified"] or far["classified"]:
        for label in STROKES:
            if label in STROKES[:4] or near["counts"][label] or far["counts"][label]:
                table.append(f"| {label} | {_share(near, label)} | {_share(far, label)} |")
    lines.append("\n".join(table))
    continuity = result.get("continuity", {})
    if continuity:
        lines.append("### 连续对拍覆盖（候选窗口可重叠）")
        for size, summary in continuity["windows"].items():
            lines.append(f"- {size} 拍窗口共 {summary['total']} 组，球种齐全 {summary['complete']} 组，"
                         f"差一拍 {summary['one_missing']} 组。")
        for item in continuity["priority"][:3]:
            lines.append(f"- 先看回合 {escape(item['rally'])} 第 {item['frame']} 帧，"
                         f"涉及 {item['triples']} 组三拍、{item['fives']} 组五拍。")
    lines.append("占比以各端已分类候选为分母。网前小球含勾球，挡小球单列。空缺用 — 表示。"
                 "球种、球速估计与战术均供复核。")
    if result["unassigned"]:
        lines.append(f"另有 {result['unassigned']} 拍待确认击球方。")
    for side, data in result["sides"].items():
        lines.append(f"### {SIDES[side]} · 战术与训练")
        if data["pending_reasons"]:
            lines.append("待核对原因包括" + "、".join(f"{reason} {count} 拍"
                         for reason, count in data["pending_reasons"].items()) + "。")
        if data["review_first"]:
            lines.append("**优先核对**　以下候选前后均有已分类的对手击球，核对后可补全连续对拍。")
            for item in data["review_first"][:3]:
                lines.append(f"- 回合 {escape(str(item['rally']))} · 第 {item['frame']} 帧 · "
                             f"对方{item['before']} → 本方待核对 → 对方{item['after']}")
        if not data["classified"]:
            lines.append("暂缺可用球种。可在「视频与核心指标」核对并补录球种。")
            continue
        lines.append("球种来源包括" + "、".join(f"{escape(key)} {count} 拍"
                     for key, count in data["sources"].items()) + "。")
        if data["replies"]:
            reply_lines = ["| 本方出球 | 可追踪的对方回球 | 回球分布 |", "|---|---:|---|"]
            for label, freq in sorted(data["replies"].items(), key=lambda pair: -sum(pair[1].values())):
                details = "、".join(f"{key} {count} 次" for key, count in
                                  sorted(freq.items(), key=lambda pair: -pair[1]))
                reply_lines.append(f"| {label} | {sum(freq.values())} 次 | {details} |")
            lines.append("\n".join(reply_lines))
        if data["tendencies"]:
            names = "、".join(data["tendencies"])
            lines.append(f"**主要战术倾向 · {names}**（按出现该组合的回合数排序）")
        followups = data["net_followups"]
        if followups:
            actions = "、".join(f"{name} {count} 次" for name, count in followups.items())
            total = sum(followups.values())
            attack = followups.get("杀球", 0)
            lines.append(f"放网后对手挑球，共有 {total} 次可核对的后续出球，其中{actions}。"
                         + (f"本方下一拍选择杀球的比例为 {attack}/{total}（{attack / total:.1%}）。"
                            if total > 1 else "本次按单个片段复盘。"))
        if not data["patterns"] and data["replies"]:
            lines.append("当前按双方出球与回球复盘，未匹配到完整战术组合。")
        for name, pattern in data["patterns"].items():
            status = "重复出现" if pattern["rallies"] >= 2 else "单回合线索"
            lines.append(f"**{name}** · {status}，涉及 {pattern['rallies']} 个回合，"
                         f"匹配 {pattern['windows']} 段连续对拍。")
            seen = set()
            for sample in pattern["examples"]:
                group = sample["video_stem"], sample["rally"]
                if group not in seen:
                    lines.append(_clip(sample))
                    seen.add(group)
                if len(seen) >= 3:
                    break
        recommendation = data["recommendation"]
        if not data["patterns"]:
            lines.append(_clip(recommendation["example"]))
        lines.append(f"**复盘依据**　{recommendation['reason']}")
        lines.append(f"**训练建议 · {recommendation['topic']}**　{recommendation['drill']}")
    mode = {"model": "AI 已根据双方数据选出复盘重点和训练方案。",
            "fallback": "未取得有效的模型选择，当前按规则推荐训练方案。",
            "rules": "按规则推荐训练方案。", "no_evidence": "等待可用的逐拍数据。"}
    lines.append(mode[result["selection"]])
    if result.get("initiative"):
        lines.append(result["initiative"])
    return "\n\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="从已生成的 webui_report.json 复盘双方技战术。")
    parser.add_argument("report", type=Path)
    parser.add_argument("--events", type=Path, help="在旧版报告中载入同次运行的击球事件 CSV")
    parser.add_argument("--offline", action="store_true", help="使用规则选取练习，跳过模型调用")
    args = parser.parse_args(argv)
    report = read_json(args.report)
    report["run_dir"] = str(args.report.resolve().parent)
    if args.events:
        if not args.events.resolve().is_relative_to(Path(report["run_dir"])):
            parser.error("事件 CSV 必须属于报告所在的运行目录。")
        events = read_csv_rows(args.events)
        if not events or not {"video_stem", "rally_id", "candidate_frame", "event_eligibility"} <= events[0].keys():
            parser.error("缺少有效的击球事件 CSV。")
        report.setdefault("biomechanics", {})["events"] = events
    shots = viewer_data(report)["shots"] if report.get("shuttle_3d", {}).get("shots") else []
    print(render_review(review(report, review_candidates(report, shots), use_model=not args.offline)))
    return 0
