"""Read-only, cross-end coaching queries for one singles recording."""

from collections import Counter
from dataclasses import dataclass

from . import rally_review as rr
from .agent import SIDES

TOPICS = (
    "主动后受压",
    "主动后持平或维持",
    "受压转主动",
    "受压后均势或仍受压",
    "网前后对方受压",
    "网前后对方未受压",
    "双方球种均有提示",
)
ACTIVE = {"主动", "半主动"}
LOW = {"被动", "半被动"}
KNOWN = ACTIVE | LOW | {"均势"}
METRICS = ("主动后受压", "受压转主动", "网前后对方受压")
PATTERNS = ("控网抢攻", "拉吊突击", "杀上网", "防守反击", "平抽相持")


@dataclass
class Case:
    n: int
    window: list
    kind: str
    note: str = ""

    @property
    def side(self):
        return self.window[0].side

    def replay(self):
        return self.n, [e.hit for e in self.window]


def incoming(previous, step):
    """Manual after-shot pressure takes precedence over the receiver estimate."""
    if previous is None or previous.after in ("", "未标注"):
        return step.level
    if previous.after == "均势":
        return "均势"
    if previous.after in ("近端主动", "远端主动"):
        return "主动" if previous.after == SIDES[step.side] + "主动" else "被动"
    return ""


def collect(session, name):
    result, shots, replies = [], Counter(), Counter()
    if session.blind:
        return result, shots, replies
    mapping = session.report["player_map"]
    player = mapping["names"].index(name)
    for n, key in enumerate(session.keys):
        near = mapping["by_stem"].get(key[0], {}).get("index")
        if near not in (0, 1):
            continue
        side = "near" if player == near else "far"
        for part in rr.segments(rr.steps(session, key)):
            for topic in PATTERNS:
                for note, window in rr.matches(part, side, topic):
                    result.append(Case(n, window, topic, note))
            for i, (a, b) in enumerate(zip(part, part[1:])):
                if a.side != side:
                    continue
                if a.shot:
                    shots[a.shot] += 1
                    if b.shot:
                        replies[a.shot, b.shot] += 1
                        result.append(Case(n, [a, b], TOPICS[6]))
                second = incoming(a, b)
                if a.shot == "网前小球" and second in KNOWN:
                    result.append(Case(n, [a, b], TOPICS[4 if second in LOW else 5]))
                if i + 2 >= len(part) or a.after == "无法判断":
                    continue
                c = part[i + 2]
                first = incoming(part[i - 1] if i else None, a)
                last = incoming(b, c)
                if last not in KNOWN:
                    continue
                if first in ACTIVE:
                    result.append(Case(n, [a, b, c], TOPICS[0 if last in LOW else 1]))
                elif first in LOW:
                    result.append(Case(n, [a, b, c], TOPICS[2 if last in ACTIVE else 3]))
    return result, shots, replies


def profile(session, name):
    cases, shots, replies = collect(session, name)
    counts = Counter((c.kind, c.side) for c in cases)
    stats, warnings = {}, []
    for i, title in enumerate(METRICS):
        row = {}
        for side in SIDES:
            a, b = (counts[t, side] for t in TOPICS[2 * i : 2 * i + 2])
            row[side] = (a, a + b)
        row["all"] = tuple(map(sum, zip(*row.values())))
        stats[title] = row
        (x, n), (y, m) = row["near"], row["far"]
        if min(n, m) >= 5 and abs(x / n - y / m) >= 0.30:
            warnings.append(f"{title}近端 {x}/{n}、远端 {y}/{m}。分端核对机位和局次影响。")
    evidence = Counter(c.note if c.note != "球种组合" else c.kind for c in cases if c.note)
    clues = "、".join(f"{t} {n} 组" for t, n in evidence.most_common())
    mix = "、".join(f"{t} {n} 拍" for t, n in shots.most_common(2))
    desc = "球种提示较多的是" + mix + "。" if mix else "暂无可统计的球种。"
    desc += "组合线索包括" + clues + "。" if clues else "暂缺连续战术组合。"
    top = replies.most_common(3)
    response = "、".join(f"{a} → {b} {n} 组" for (a, b), n in top)
    if top:
        response = f"共 {sum(replies.values())} 组候选。" + response + "。"
        if top[0][1] >= 3:
            (a, b), _ = top[0]
            response += f"复盘时先看本方{a}后，对方回{b}时本方是否已回位，再对照其他回球。"
    else:
        response = "暂缺双方球种均可判断的相邻拍。"
    loss, total = stats[METRICS[0]]["all"]
    gain, defend = stats[METRICS[1]]["all"]
    net, attempts = stats[METRICS[2]]["all"]
    # Prefer a concrete repeated sequence over prescribing a general drill from a rate.
    lost = Counter(c.window[0].shot for c in cases if c.kind == TOPICS[0] and c.window[0].shot)
    focus_shots = []
    if lost and lost.most_common(1)[0][1] >= 3:
        shot, count = lost.most_common(1)[0]
        opportunities = sum(c.kind in TOPICS[:2] and c.window[0].shot == shot for c in cases)
        focus, focus_shots = 0, [shot]
        plan = (
            f"疑似{shot}主动起手后，{count}/{opportunities} 组转为受压。练{shot}后接随机长短球，"
            "对手触球时做分腿垫步。每组 10 次，记录第三拍转入受压的次数。"
        )
    elif top and top[0][1] >= 3:
        (a, b), count = top[0]
        focus, focus_shots = 6, [a, b]
        alternative = "后场长球" if b in ("网前小球", "挡小球", "吊球") else "网前短球"
        plan = (
            f"先回看 {count} 组疑似{a}接对手{b}。本方练{a}，陪练在{b}和{alternative}间随机选择。"
            "每组 10 次，记录第三拍能否在身前触球，避免提前押方向。"
        )
    elif attempts >= 8 and net * 2 >= attempts:
        focus = 4
        plan = (
            f"网前球后有 {net}/{attempts} 组对方受压。练放网接随机回放或挑球，"
            "每组 10 次，记录对手下一拍低点击球的次数。"
        )
    elif defend >= 8 and defend - gain >= 3:
        focus = 3
        plan = (
            f"受压起手后有 {gain}/{defend} 组转主动。练低点挡网或挑深后回位，"
            "对手随机回两侧。每组 10 次，记录第三拍能在身前高点处理的次数。"
        )
    elif total >= 8 and loss >= 3:
        focus = 0
        plan = (
            f"主动起手后有 {loss}/{total} 组转为受压。练主动出球后接随机长短球，"
            "每组 10 次，记录第三拍转入受压的次数。"
        )
    else:
        focus = next((i for i, t in enumerate(TOPICS) if any(c.kind == t for c in cases)), None)
        plan = "先逐拍确认更多连续片段，再选择专项练习。"
    names = session.report["player_map"]["names"]
    info = dict(
        name=name,
        opp=names[1 - names.index(name)],
        stats=stats,
        shots=shots.most_common(),
        replies=response,
        insight=[desc, " ".join(warnings)],
        training=plan,
        focus=TOPICS[focus] if focus is not None else "",
        focus_shots=focus_shots,
        patterns=dict(evidence),
    )
    return info, cases


def for_drill(info, case):
    shots = info["focus_shots"]
    return case.kind == info["focus"] and [e.shot for e in case.window[: len(shots)]] == shots


def request(session, query):
    if getattr(session, "blind", False):
        return None
    names = getattr(session, "report", {}).get("player_map", {}).get("names", [])
    for i, name in enumerate(names):
        if name in query or ("首段近端", "首段远端")[i] in query:
            return name
    return None


def view_review(session, name, sensitive=False):
    mapping = session.report["player_map"]
    player = mapping["names"].index(name)
    cases = []
    lines = []
    if session.blind:
        return "盲评不展示模型结论。", []
    for n, key in enumerate(session.keys):
        near = mapping["by_stem"].get(key[0], {}).get("index")
        if near not in (0, 1):
            continue
        side = "near" if near == player else "far"
        for step in rr.steps(session, key):
            if step.side != side or step.hit.source == "人工纠正":
                continue
            exchange = session.evidence[key][step.hit.frame]["exchange"]
            v = exchange.get("view")
            if not v or not (v["sensitive"] if sensitive else v["before"] != step.level):
                continue
            cases.append((n, [step.hit]))
            if len(lines) < 5:
                lines.append(
                    f"- {key[0]} 第 {step.hit.frame} 帧 · {SIDES[side]}　"
                    f'{v["before"]} → {step.level}。{exchange["reason"]}'
                )
    title = "修正量敏感" if sensitive else "机位校正后变化"
    return (
        "\n\n".join(
            [
                f"### {name} · {title}　{len(cases)} 拍",
                "按原视频帧回看，含补查。敏感表示修正量上下浮动 25% 会改变判断。",
            ]
            + lines
        ),
        cases,
    )


def answer(session, name, query):
    if session.report.get("initiative_view_model") and any(
        t in query for t in ("机位校正", "敏感拍", "改判")
    ):
        return view_review(session, name, "敏感" in query)
    info, cases = profile(session, name)
    lines = [f"### {name} 对阵 {info['opp']} · 跨换边复盘", info["insight"][0]]
    for title, row in info["stats"].items():

        def frac(k):
            a, b = row[k]
            return f"{a}/{b}" if b else "暂无"

        lines.append(f"**{title}**　{frac('all')}（近端 {frac('near')}，远端 {frac('far')}）")
    lines.extend(
        [
            info["insight"][1],
            "**对手回球**　" + info["replies"],
            "**建议练习**　" + info["training"],
            "按连续片段估计，主动和受压含半主动和半被动。分母为可判定窗口，可能重叠。组合需回看，不代表得分。",
        ]
    )
    topic = next((t for t in (*PATTERNS, *TOPICS) if t in query), None)
    if not topic:
        if any(t in query for t in ("应对", "对手", "回球")):
            topic = TOPICS[6]
        elif "丢" in query or "失去" in query:
            topic = TOPICS[0]
        elif "夺回" in query or "反转" in query:
            topic = TOPICS[2]
    if topic:
        selected = [c for c in cases if c.kind == topic]
        lines.append(f"**{topic}**　{len(selected)} 组可回看。")
    else:
        focus = info["focus"]
        selected = sorted((c for c in cases if c.kind in TOPICS[:4]), key=lambda c: c.kind != focus)
        if "训练" in query or "练习" in query:
            selected = [c for c in cases if for_drill(info, c)]
        if not selected:
            selected = cases
    return "\n\n".join(filter(None, lines)), [c.replay() for c in selected]
