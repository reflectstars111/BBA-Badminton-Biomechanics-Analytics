"""Three-contact, singles-only retrospective tools. Never infer winners or fill broken edges."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from html import escape
import math

from . import initiative, rally_review as rr
from .agent import SIDES, STROKES
from .player_coach import ACTIVE, LOW, incoming

TOPICS = {
    "pair": ("下一拍", "情境对照", "相似对照"),
    "lost": (
        "施压后受压",
        "反被动",
        "没接上",
        "没能连续进攻",
        "没能延续",
        "丢掉优势",
        "没守住",
        "施压后丢",
    ),
    "keep": ("连续施压", "延续进攻", "维持优势"),
    "escape": ("摆脱受压", "守转攻", "摆脱后反击"),
    "create": ("创造机会", "创造主动权"),
    "overview": ("攻防转折", "主动权转折", "攻防拆解", "施压效果", "哪里出了问题"),
}
GUIDES = {
    "lost": "先看对手在低点的回球，再看本方何时启动。对照能继续主动的片段，检查回球方向和回位选择。",
    "keep": "先看对手在哪个位置被迫伸展，再看本方第三拍能否在身前出手。",
    "create": "从均势或受压起手，检查哪种线路让对手下一拍进入低点。",
    "escape": "对照受压时的挡网和挑深，回看是否赢得回位时间，以及第三拍是否重新主动。",
    "overview": "分别看起手是否从容、对方怎样接球、本方第三拍是否还有选择。",
}


def intent(query):
    if any(t in query for t in ("为什么", "为何", "怎么会", "问题在哪")) and any(
        t in query for t in ("进攻", "被动", "受压", "主动权", "接不上")
    ):
        return "lost"
    return next((k for k, words in TOPICS.items() if any(w in query for w in words)), None)


def band(level):
    if level in ACTIVE:
        return "A"
    if level in LOW:
        return "P"
    return "N" if level == "均势" else "?"


def ordinary_steps(session, key):
    """Conservative path for normal camera uploads without Native04 exchange hints."""
    group = session.groups[key]
    states = session.assessments(key)
    evidence = session.evidence.get(key, {})
    for i, hit in enumerate(group):
        if not initiative.usable(hit, evidence.get(hit.frame, {})):
            yield rr.Step(hit, "", "", "", "待核")
            continue
        yield rr.Step(
            hit,
            hit.side,
            "人工纠正" if hit.source == "人工纠正" else "原候选",
            states[hit.frame].level,
            "" if initiative.linked(group, i) else "断点",
            hit.label if hit.label in STROKES else "",
            after=session.pressure.get((*key, hit.frame), "未标注"),
        )


@dataclass
class Turn:
    n: int
    key: tuple
    name: str
    opponent: str
    window: tuple
    levels: tuple
    manual: tuple
    views: tuple
    incoming_seconds: float | None
    chain: tuple

    @property
    def code(self):
        return "".join(map(band, self.levels))

    @property
    def side(self):
        return self.window[0].side

    @property
    def frames(self):
        return tuple(s.hit.frame for s in self.window)

    @property
    def shots(self):
        return tuple(s.shot for s in self.window)

    @property
    def risk(self):
        flags = []
        if any(s.source=="新机位待核" for s in self.window):
            flags.append("新机位待核")
        elif any(s.review for s in self.window):
            flags.append("补查")
        if any(v.get("sensitive") and not m for v, m in zip(self.views, self.manual)):
            flags.append("机位敏感")
        return flags

    @property
    def intervals(self):
        a, b, c = [s.hit.seconds for s in self.window]
        if None in (a, b, c) or not all(map(math.isfinite, (a, b, c))) or not a < b < c:
            return None
        return b - a, c - b

    def replay(self):
        return self.n, [s.hit for s in self.window]


def turns(session, name=None, mapping=None):
    if session.blind:
        return []
    mapping = mapping or session.report.get("player_map")
    result = []
    for n, key in enumerate(session.keys):
        if mapping:
            near = mapping["by_stem"].get(key[0], {}).get("index")
            if near not in (0, 1):
                continue
            names = mapping["names"]
        else:
            near, names = 0, ["近端", "远端"]
        steps = (
            rr.steps(session, key)
            if session.report.get("exchange_version")
            else ordinary_steps(session, key)
        )
        for part in rr.segments(steps):
            if len(part) < 3:
                continue
            levels = tuple(incoming(part[j - 1] if j else None, s) for j, s in enumerate(part))
            manual = tuple(bool(j and part[j - 1].after not in ("", "未标注")) for j in range(len(part)))
            chain = tuple((s.hit.frame, s.side, level) for s, level in zip(part, levels))
            for i in range(len(part) - 2):
                w = tuple(part[i : i + 3])
                who = near ^ int(w[0].side == "far")
                if name is not None and names[who] != name:
                    continue
                if w[0].side != w[2].side or w[0].side == w[1].side:
                    continue

                def view(s):
                    if s.hit.source == "人工纠正":
                        return {}
                    return (
                        session.evidence.get(key, {})
                        .get(s.hit.frame, {})
                        .get("exchange", {})
                        .get("view", {})
                    )

                prior = part[i - 1].hit.seconds if i else None
                start = w[0].hit.seconds
                delta = (
                    start - prior if prior is not None and start is not None and start > prior else None
                )
                result.append(
                    Turn(
                        n,
                        key,
                        names[who],
                        names[1 - who],
                        w,
                        levels[i : i + 3],
                        manual[i : i + 3],
                        tuple(map(view, w)),
                        delta,
                        chain,
                    )
                )
    return result


def matches(code, topic):
    if "?" in code:
        return False
    return {
        "lost": code == "APP",
        "keep": code == "APA",
        "create": code[0] != "A" and code[1] == "P",
        "escape": code[0] == "P" and code[2] == "A",
        "overview": code.startswith("AP"),
    }.get(topic, False)


def breakdown(rows):
    counts = Counter(t.code for t in rows)
    complete = sum(n for code, n in counts.items() if "?" not in code)
    return dict(
        total=len(rows),
        complete=complete,
        missing=len(rows) - complete,
        pressure=sum(counts["AP" + v] for v in "ANP"),
        kept=counts["APA"],
        lost=counts["APP"],
        even=counts["APN"],
        create=sum(matches(t.code, "create") for t in rows),
        escape=sum(matches(t.code, "escape") for t in rows),
    )


@dataclass
class Pair:
    left: Turn
    right: Turn
    common: tuple
    gaps: tuple

    @property
    def caution(self):
        return bool(self.left.risk or self.right.risk)


def pairings(rows, limit=12):
    """Hold player, opponent, end and opening band fixed. Unknown strokes never count as matches."""
    suitable = [t for t in rows if "?" not in t.code and t.intervals]
    ranked = []
    for a in suitable:
        if a.code[2] != "A":
            continue
        for b in suitable:
            if b.code[2] != "P" or a.key[0] == b.key[0] or a.code[0] != b.code[0]:
                continue
            if (a.name, a.opponent, a.side) != (b.name, b.opponent, b.side):
                continue
            timing = tuple(abs(x - y) for x, y in zip(a.intervals, b.intervals))
            if max(timing) > 0.20001:
                continue
            strokes = tuple(zip(a.shots[:2], b.shots[:2]))
            if any(x and y and x != y for x, y in strokes):
                continue
            common = tuple(i for i, (x, y) in enumerate(strokes) if x and x == y)
            rank = (
                bool(a.risk or b.risk),
                -len(common),
                a.code[:2] != b.code[:2],
                len(a.risk) + len(b.risk),
                sum(timing),
                a.key,
                a.frames,
                b.key,
                b.frames,
            )
            ranked.append((rank, a, b, common, timing))
    used = set()
    results = []
    for rank, a, b, common, gaps in sorted(ranked, key=lambda r: r[0]):
        ids = {(t.key, f) for t in (a, b) for f in t.frames}
        if ids & used:
            continue
        used.update(ids)
        seed = repr((a.key, a.frames, b.key, b.frames)).encode()
        if sha256(seed).digest()[0] & 1:
            a, b = b, a
        results.append(Pair(a, b, common, gaps))
        if len(results) >= limit:
            break
    return results


def explain_pair(pair):
    a = pair.left
    common = (
        "、".join(f"第{i+1}拍均提示{a.shots[i]}" for i in pair.common)
        or "前两拍没有共同可确认的球种提示"
    )
    return (
        f"同一选手、同一端，起手处境同档。起手到对手接球相差 {pair.gaps[0]:.2f} 秒，"
        f"对手接球到本方再出手相差 {pair.gaps[1]:.2f} 秒。{common}。"
        + (
            "存在复核提示，请先核对原片。"
            if pair.caution
            else "对照用于寻找线索，不推断得分或因果。"
        )
    )


def inspect_turn(turn):
    clues = []
    if turn.intervals:
        clues.append(f"对手回应后 {turn.intervals[1]:.2f} 秒本方再触球")
    if turn.views[1].get("tilt") is not None:
        clues.append(f"第二拍对手躯干倾斜约 {turn.views[1]['tilt']:.0f}°")
    if turn.views[2].get("height") is not None:
        clues.append(f"本方再触球的相对肩高为 {turn.views[2]['height']:+.2f} 倍躯干长")
    if turn.risk:
        clues.append("需复核" + "、".join(turn.risk))
    return "，".join(clues)


def answer(session, name, topic, query=""):
    if session.blind:
        return "盲标不展示模型判断。", []
    rows = turns(session, name)
    shot = next((t for t in STROKES if t in query), None) if topic != "pair" else None
    if shot:
        rows = [t for t in rows if t.shots[0] == shot]
    stats = breakdown(rows)
    if not rows:
        return (
            "没有" + shot + "起手的连续三拍提示。"
            if shot
            else "没有符合条件的连续三拍，请先核对击球方和断拍。"
        ), []
    if topic == "pair":
        pairs = pairings(rows)
        if not pairs:
            return "没有满足同端、同起手档位、两段拍间隔差均不超过 0.20 秒的可比片段。", []
        p = pairs[0]
        return (
            f"### {escape(name)} · 下一拍\n\n{len(pairs)} 组对照，首组已选中。"
            + explain_pair(p)
            + "\n\n比较第二拍对手击球时的站位和第三拍本方接球条件。可在「下一拍」训练页先预判再揭晓。",
            [t.replay() for pair in pairs for t in (pair.left, pair.right)],
        )
    main = [t for t in rows if matches(t.code, topic)]
    main.sort(key=lambda t: bool(t.risk))
    lines = [
        f"### {escape(name)} · {TOPICS[topic][0]}" + (f" · {shot}起手候选" if shot else ""),
        f"连续三拍 {stats['total']} 组，处境齐全 {stats['complete']} 组，待核 {stats['missing']} 组。",
        f"主动起手且对方受压 {stats['pressure']} 组。第三拍仍主动 {stats['kept']} 组，均势 {stats['even']} 组，转受压 {stats['lost']} 组。",
        f"本次检索 {len(main)} 组，其中 {sum(bool(t.risk) for t in main)} 组有复核提示。"
        + GUIDES[topic],
    ]
    comparable = (
        pairings([t for t in rows if t.code in ("APA", "APP")]) if topic in ("lost", "keep") else []
    )
    if comparable:
        a, b = comparable[0].left, comparable[0].right
        if not matches(a.code, topic):
            a, b = b, a
        main = [a] + [t for t in main if t is not a]
        lines.append(
            f"**同端反例**　{escape(b.key[0])} 第 {b.frames[0]} 帧，第三拍{b.levels[2]}。"
            + explain_pair(comparable[0])
            + inspect_turn(b)
            + "。"
        )
    if main:
        replies = Counter(t.shots[1] for t in main if t.shots[1])
        if replies:
            reply, n = replies.most_common(1)[0]
            lines.append(
                f"对手回球中 {sum(replies.values())}/{len(main)} 组有球种提示，其中{reply} {n} 组。"
            )
        detail = inspect_turn(main[0])
        if detail:
            lines.append("第一段可核对的线索　" + detail + "。")
    for t in main[:3]:
        lines.append(
            f"- {escape(t.key[0])} · {SIDES[t.side]}　"
            + " → ".join(f"{f} 帧 {label}" for f, label in zip(t.frames, t.levels))
        )
    if topic in ("keep", "lost"):
        opposite = "lost" if topic == "keep" else "keep"
        examples = [t for t in rows if matches(t.code, opposite)]
        if examples:
            lines.append(
                f"可追问「{escape(name)}的{TOPICS[opposite][0]}」，另有 {len(examples)} 组相反结果可对照。"
            )
    lines.append(
        "三拍依次为本方、对手、本方。含半主动与半被动，按可判定窗口统计，可能重叠，不代表胜负。"
    )
    return "\n\n".join(lines), [t.replay() for t in main]
