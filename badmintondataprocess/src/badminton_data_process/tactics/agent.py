"""Post-match singles review. A pattern is a sequence of candidates, never a result."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from http.client import HTTPException
import json
import math
import os
from urllib.request import Request, urlopen

from badminton_data_process.analysis.biomechanics.bst import STROKE_GROUP_LABELS


SIDES = {"near": "近端", "far": "远端"}
STROKES = ("吊球", "高远球", "网前小球", "平抽", "挑球", "杀球", "扑球", "推球", "挡小球", "发球")
# A conservative break for missing exchanges in older event-only reports.
MAX_INTERVAL_SECONDS = 3.0


@dataclass(frozen=True)
class Stroke:
    stem: str
    rally: str
    frame: int
    seconds: float | None
    side: str
    label: str
    source: str
    next_frame: int | None = None
    reason: str = ""
    break_after: bool = False


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _reason(event, source, label):
    if source == "人工纠正" and label == "无法判定":
        return "人工标为无法判定"
    if label == "发球":
        return "非首拍发球"
    if event.get("event_eligibility", "eligible") != "eligible":
        return "击球证据不足"
    return {
        "insufficient_opponent_pose_coverage": "对手姿态覆盖不足",
        "insufficient_candidate_pose_coverage": "击球方姿态覆盖不足",
        "insufficient_shuttle_coverage": "羽毛球轨迹覆盖不足",
        "predicted_player_mismatch": "击球方判定冲突",
        "smooth_arc_without_contact": "疑似球路弧顶",
        "possible_duplicate_contact": "疑似重复击球",
        "overhead_pose_conflict": "高举拍姿态与球种冲突",
        "outgoing_flight_conflict": "出球轨迹与球种冲突",
        "low_confidence_or_unknown": "球种置信度不足或未知",
        "classifier_not_configured": "未配置球种分类器",
    }.get(event.get("classification_reject_reason"), "球种待确认")


def _sequence(report, shots):
    """Use the viewer's corrected labels and include unmatched events (e.g. final hits)."""
    rallies = defaultdict(dict)
    matched = set()
    events = report.get("biomechanics", {}).get("events", [])
    by_id = {(e["video_stem"], str(e["rally_id"]), e["event_id"]): e
             for e in events if e.get("event_id")}
    corrected = {(shot["stem"], str(shot["rally"]), shot["event_id"])
                 for shot in shots if shot.get("event_id") and shot["source"] == "人工纠正"}
    for shot in shots:
        group = shot["stem"], str(shot["rally"])
        key = (*group, shot.get("event_id"))
        event = by_id.get(key, {})
        frame = int(shot["first_frame"])
        label = shot["label"]
        source = shot["source"]
        if event:
            # A single event can fall inside two matching windows.
            if (key in matched or key in corrected) and source != "人工纠正":
                label = ""
            matched.add(key)
        if (not source or event.get("event_eligibility", "eligible") != "eligible"
                or (source != "人工纠正" and event.get("classification_reject_reason") in
                    {"smooth_arc_without_contact", "possible_duplicate_contact", "predicted_player_mismatch"})):
            label = ""
        if label in ("发短球", "发长球"):
            label = "发球"
        if label == "勾球":
            label = "网前小球"
        fps = _number(shot.get("fps"))
        rallies[group][frame] = Stroke(
            *group, frame, frame / fps if fps else _number(shot.get("seconds")), shot["player"], label,
            source, shot.get("last_frame_exclusive"), _reason(event, source, label),
            bool(shot.get("break_after") or event.get("break_after")),
        )
    for event in events:
        group = event["video_stem"], str(event["rally_id"])
        frame = int(event["candidate_frame"])
        if (*group, event.get("event_id")) in matched or frame in rallies[group]:
            continue
        label = ""
        if (event.get("event_eligibility") == "eligible"
                and event.get("classification_eligibility") == "eligible"):
            label = STROKE_GROUP_LABELS.get(event.get("stroke_class"), ("", ""))[0]
        rallies[group][frame] = Stroke(
            *group, frame, _number(event.get("candidate_timestamp")),
            event.get("player_id"), label, "模型分类", reason=_reason(event, "模型分类", label),
            break_after=bool(event.get("break_after")),
        )
    return [sorted(group.values(), key=lambda item: item.frame) for group in rallies.values()]


def _connected(previous, current):
    if previous.break_after or previous.side == current.side:
        return False
    if previous.next_frame is not None:
        return previous.next_frame == current.frame
    if previous.seconds is None or current.seconds is None:
        return False
    return 0 < current.seconds - previous.seconds <= MAX_INTERVAL_SECONDS


def _patterns(chain):
    """The initiating side plays the first and last strokes of every window."""
    if len(chain) < 3:
        return
    first, reply, last = (stroke.label for stroke in chain[-3:])
    if first == "网前小球" and ((reply == "挑球" and last == "杀球")
                             or (reply == "网前小球" and last == "扑球")):
        yield "控网抢攻", chain[-3:]
    if first == reply == last == "平抽":
        yield "平抽相持", chain[-3:]
    if first == "杀球" and reply == "挡小球" and last in {"网前小球", "扑球", "推球"}:
        yield "杀上网", chain[-3:]
    if len(chain) >= 5 and {chain[-5].label, first} == {"高远球", "吊球"}:
        if reply in {"挑球", "高远球"} and last == "杀球":
            yield "拉吊突击", chain[-5:]


def _example(window):
    return {
        "rally": window[0].rally,
        "video_stem": window[0].stem,
        "frames": [stroke.frame for stroke in window],
        "seconds": [stroke.seconds for stroke in window],
        "strokes": [stroke.label for stroke in window],
        "sources": [stroke.source for stroke in window],
    }


def analyze(report, shots):
    players = {row["player_id"]: row for row in report.get("players", [])}
    counts = defaultdict(Counter)
    pending = Counter()
    sources = defaultdict(Counter)
    patterns = defaultdict(lambda: defaultdict(list))
    replies = defaultdict(lambda: defaultdict(Counter))
    reply_examples = defaultdict(dict)
    pending_reasons = defaultdict(Counter)
    review_first = defaultdict(list)
    net_followups = defaultdict(Counter)
    examples = defaultdict(dict)
    unassigned = 0
    from .exchanges import windows
    rallies = _sequence(report, shots)
    for rally in rallies:
        chain = []
        for index, stroke in enumerate(rally):
            side = stroke.side
            if side not in SIDES:
                unassigned += 1
                chain.clear()
                continue
            if stroke.label not in STROKES or (index and stroke.label == "发球"):
                pending[side] += 1
                pending_reasons[side][stroke.reason] += 1
                if (chain and index + 1 < len(rally) and _connected(chain[-1], stroke)
                        and rally[index + 1].side == chain[-1].side
                        and rally[index + 1].label in STROKES and rally[index + 1].label != "发球"
                        and _connected(stroke, rally[index + 1]) and stroke.source != "人工纠正"
                        and stroke.reason != "击球证据不足"):
                    review_first[side].append({"rally": stroke.rally, "frame": stroke.frame,
                                               "video_stem": stroke.stem,
                                               "before": chain[-1].label, "after": rally[index + 1].label})
                chain.clear()
                continue
            counts[side][stroke.label] += 1
            sources[side][stroke.source] += 1
            examples[side].setdefault(stroke.label, _example([stroke]))
            if chain and not _connected(chain[-1], stroke):
                chain.clear()
            if chain:
                previous = chain[-1]
                replies[previous.side][previous.label][stroke.label] += 1
                key = previous.label, stroke.label
                if key not in reply_examples[previous.side]:
                    reply_examples[previous.side][key] = _example([previous, stroke])
            chain.append(stroke)
            if len(chain) >= 3 and [item.label for item in chain[-3:-1]] == ["网前小球", "挑球"]:
                net_followups[side][stroke.label] += 1
            for name, window in _patterns(chain):
                patterns[side][name].append(_example(window))

    sides = {}
    for side in SIDES:
        row = players.get(side, {})
        total = sum(counts[side].values())
        speeds = [_number(shot.get("speed_kmh")) for shot in report.get("shot_speed", {}).get("shots", [])
                  if shot.get("player_id") == side and shot.get("status") == "estimated"]
        speeds = [speed for speed in speeds if speed is not None]
        side_patterns = {}
        for name, matches in patterns[side].items():
            groups = {(item["video_stem"], item["rally"]) for item in matches}
            side_patterns[name] = {"windows": len(matches), "rallies": len(groups), "examples": matches}
        repeated = [name for name, item in side_patterns.items() if item["rallies"] >= 2]
        max_rallies = max((side_patterns[name]["rallies"] for name in repeated), default=0)
        sides[side] = {
            "average_m_s": _number(row.get("average_speed_m_s")),
            "peak_m_s": _number(row.get("maximum_speed_m_s")),
            "tracking_coverage": _number(row.get("tracking_coverage_ratio")),
            "estimated_shuttle_kmh": round(sum(speeds) / len(speeds), 1) if speeds else None,
            "speed_samples": len(speeds),
            "classified": total, "pending": pending[side], "sources": dict(sources[side]),
            "pending_reasons": dict(pending_reasons[side].most_common()),
            "review_first": review_first[side],
            "reply_examples": list(reply_examples[side].values()),
            "counts": {name: counts[side][name] if total else None for name in STROKES},
            "tendencies": [name for name in repeated if side_patterns[name]["rallies"] == max_rallies],
            "net_followups": dict(net_followups[side]),
            "replies": {label: dict(freq) for label, freq in replies[side].items()},
            "examples": examples[side], "patterns": side_patterns,
        }
    return {"qualification": "experimental", "sides": sides, "unassigned": unassigned,
            "continuity": windows(rallies)}


# Each option couples a drill with a measure that can be checked on the next video.
DRILLS = {
    "杀上网": (
        "练习杀球后跟进，搭档交替挡直线和对角。复查对手挡网后，本方下一拍能否在网前处理。",
        "搭档随机挡网或挑后场，练习杀球后分腿启动再选方向。回看启动是否早于判断来球。",
    ),
    "控网抢攻": (
        "练习放网后的出球选择，让搭档随机挑后场或回放网前。记录对方挑球后本方下一拍选择杀球的比例。",
        "搭档交替挑后场和回放，练习判断来球后再启动。回看挑球后的后撤时机和回放后的封网选择。",
    ),
    "拉吊突击": (
        "从后场高远球开始，穿插吊球调动对方，看到回球变浅再突击。复查拉吊组合后的杀球时机。",
        "搭档随机回高球或网前球，练习在突击和继续拉吊之间选择。回看杀球后下一拍的到位情况。",
    ),
    "平抽相持": (
        "练连续平抽后变线，交替选择直线与斜线。记录变线后对方改用挑球的次数。",
        "练平抽转挡网，搭档随机回抽或回放。复查变速后自己能否跟上下一拍。",
    ),
    "网前": ("练网前放、勾两种选择，搭档随机回球。比较两种处理后对方挑球的比例。",),
    "后场": ("用相同准备动作交替打高远球与吊球。回看对方启动时机，比较两种出球后的回位。",),
    "进攻": ("练杀球后接下一拍，搭档随机挡网或挑后场。记录杀球后能连续进攻的回合数。",),
    "防守": ("搭档连续下压，交替练挡网和挑后场。复查哪种回球更便于恢复站位。",),
    "发球": ("练发球接第三拍，比较不同发球后对方的回球选择，记录第三拍主动进攻的次数。",),
}


def _options(data):
    choices = []
    for name, item in sorted(data["patterns"].items(), key=lambda pair: -pair[1]["rallies"]):
        example = item["examples"][0]
        drills = DRILLS[name]
        if name == "控网抢攻" and example["strokes"][-1] == "扑球":
            drills = (drills[1], "练放网后跟进封网，搭档随机回放或勾对角。记录网前相持后接扑球的次数。")
        for drill in drills:
            choices.append((name, example, drill))
    if choices:
        return choices
    for example in data["reply_examples"]:
        stroke, response = example["strokes"]
        if (stroke, response) == ("杀球", "挡小球"):
            choices.append(("杀球后衔接", example, DRILLS["杀上网"][0]))
        elif (stroke, response) == ("网前小球", "挑球"):
            choices.append(("放网后衔接", example, DRILLS["控网抢攻"][0]))
        elif (stroke, response) == ("网前小球", "网前小球"):
            choices.append(("网前相持", example, DRILLS["控网抢攻"][1]))
        elif (stroke, response) == ("挑球", "杀球"):
            choices.append(("挑球后防守", example, DRILLS["防守"][0]))
        elif (stroke, response) == ("吊球", "挑球"):
            choices.append(("吊球后衔接", example, DRILLS["拉吊突击"][1]))
    if choices:
        return sorted(choices, key=lambda option: -_pair_count(data, option[1]))
    categories = {"网前小球": "网前", "吊球": "后场", "高远球": "后场", "平抽": "平抽相持",
                  "杀球": "进攻", "扑球": "进攻", "推球": "网前", "发球": "发球"}
    for label in sorted(data["examples"], key=lambda key: -data["counts"][key]):
        topic = categories.get(label, "防守")
        choices.append((label, data["examples"][label], DRILLS[topic][0]))
    return choices


def _pair_count(data, example):
    first, reply = example["strokes"][:2]
    return data["replies"][first][reply]


def _rationale(data, name, example):
    strokes = example["strokes"]
    if name in data["patterns"]:
        item = data["patterns"][name]
        return f"在 {item['rallies']} 个回合中找到 {item['windows']} 段{name}球路。"
    if len(strokes) == 2:
        first, reply = strokes
        total = sum(data["replies"][first].values())
        count = _pair_count(data, example)
        return (f"本方{first}后有 {total} 次可追踪的回球，其中对方{reply} {count} 次。"
                "建议回看紧接着的移动和出球选择。")
    return (f"本方已分类的 {data['classified']} 拍中有 {data['counts'][name]} 拍{name}。"
            "此处按单拍选取练习，不判断整体打法。")


def _choose_with_model(sides, options):
    """Constrain the model to decisions tied to real examples and vetted drills."""
    evidence = {}
    properties = {}
    for side in SIDES:
        choices = options.get(side, [])
        data = sides[side]
        evidence[side] = {
            "移动均速m/s": data["average_m_s"], "移动峰速m/s": data["peak_m_s"],
            "跟踪覆盖率": data["tracking_coverage"], "待确认": data["pending"],
            "分类候选": data["counts"],
            "本方出球与对手回球次数": data["replies"],
            "我方放网对方挑球后的下一拍": data["net_followups"],
            "战术涉及回合数": {key: value["rallies"] for key, value in data["patterns"].items()},
            "备选": [{"编号": i, "主题": name, "球路": example["strokes"], "练习": drill}
                   for i, (name, example, drill) in enumerate(choices)],
        }
        if choices:
            properties[side] = {"type": "integer", "enum": list(range(len(choices)))}
    prompt = ("你是羽毛球单打教练。结合双方移动速度、球种分布、对手应对和重复回合数，"
              "为每一端选一个最值得复盘的球路与训练方案编号。优先选跨回合重复且与应对方式匹配的组合。"
              "数据是候选，不能推断得分。返回各端对应的编号。")
    payload = {
        "model": os.getenv("BBA_TACTICS_MODEL", "qwen3.5:9b"),
        "messages": [{"role": "user", "content": prompt + json.dumps(evidence, ensure_ascii=False)}],
        "stream": False, "think": False, "options": {"temperature": 0, "num_predict": 80, "num_ctx": 8192},
        "format": {"type": "object", "properties": properties, "required": list(options),
                   "additionalProperties": False},
    }
    endpoint = os.getenv("BBA_COACH_OLLAMA_URL", os.getenv("BBA_QWEN_OLLAMA_URL", "http://127.0.0.1:11439")).rstrip("/")
    request = Request(endpoint + "/api/chat", data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=30) as response:
        result = json.loads(json.load(response)["message"]["content"])
    if not isinstance(result, dict) or result.keys() != options.keys():
        raise ValueError("Unexpected sides")
    for side, index in result.items():
        if type(index) is not int or not 0 <= index < len(options[side]):
            raise ValueError("Unknown training option")
    return result


def review(report, shots, *, use_model=True):
    result = analyze(report, shots)
    options = {side: choices for side, data in result["sides"].items()
               if (choices := _options(data))}
    selection = {side: 0 for side in options}
    result["selection"] = "rules" if options else "no_evidence"
    if options and use_model:
        try:
            selection = _choose_with_model(result["sides"], options)
            result["selection"] = "model"
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            result["selection"] = "fallback"
    for side, index in selection.items():
        name, example, drill = options[side][index]
        result["sides"][side]["recommendation"] = {
            "topic": name, "example": example, "drill": drill,
            "reason": _rationale(result["sides"][side], name, example),
        }
    return result
