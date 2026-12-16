"""Evidence retrieval and per-player summaries for the post-match coach."""
from __future__ import annotations

from collections import Counter
from html import escape
import json
import math
import os
from http.client import HTTPException
from urllib.request import Request, urlopen

from .agent import DRILLS, SIDES, STROKES, _connected, _patterns

ALIASES = {"控网抢攻": "网前小球", "放网": "网前小球", "小球": "网前小球",
           "杀上网": "杀球", "下压": "杀球", "杀": "杀球", "平抽相持": "平抽",
           "抽球": "平抽", "挡网": "挡小球", "高远": "高远球", "拉吊": "吊球"}


def topic(question):
    for key in ("控网抢攻", "杀上网", "平抽相持", "拉吊突击"):
        if key in question:
            return key
    hits = [(question.find(token), -len(token), value)
            for token, value in [*((s, s) for s in STROKES), *ALIASES.items()] if token in question]
    if not hits:
        raise ValueError("请输入球种或组合，例如“放网后对手怎么回”或“杀上网”。")
    return min(hits)[-1]


def continuous(group, i, size):
    part = group[i:i+size]
    return (len(part) == size and all(s.label in STROKES and s.side in SIDES for s in part)
            and all(_connected(a, b) and b.label != "发球" for a, b in zip(part, part[1:])))


def retrieve(groups, side, query):
    if side not in SIDES:
        raise ValueError("请选择场地角色。")
    name = topic(query)
    results = []
    for n, group in enumerate(groups):
        for i, s in enumerate(group):
            if s.side != side:
                continue
            size = 1 if name in STROKES else (5 if name == "拉吊突击" else 3)
            if not continuous(group, i, size):
                continue
            if size == 1 and s.label != name:
                continue
            if size > 1 and not any(k == name and len(w) == size for k, w in _patterns(group[i:i+size])):
                continue
            length = max([size] + [j for j in (2, 3) if continuous(group, i, j)])
            results.append((n, group[i:i+length]))
    return name, results


def distribution(labels):
    return "、".join(f"{k} {v} 次" for k, v in Counter(labels).most_common()) or "暂无可核对样本"


def plan_query(query):
    """Constrain local inference to a topic and a read-only analysis tool."""
    names = [*STROKES, "控网抢攻", "拉吊突击", "杀上网", "平抽相持"]
    tools = ["回球分布", "动作对照", "连续衔接"]
    schema = dict(type="object", additionalProperties=False, required=["topic", "tool"],
                  properties={"topic": dict(type="string", enum=names), "tool": dict(type="string", enum=tools)})
    payload = dict(model=os.getenv("BBA_TACTICS_MODEL", "qwen3.5:9b"), stream=False, think=False,
                   messages=[dict(role="system", content="选择最适合回答问题的球种或组合以及查询工具。"
                                  "用户问身体动作或回位时选动作对照，问进攻延续时选连续衔接。只返回工具参数。"),
                             dict(role="user", content=query[:500])], format=schema, options={"temperature": 0})
    endpoint = os.getenv("BBA_COACH_OLLAMA_URL", os.getenv("BBA_QWEN_OLLAMA_URL", "http://127.0.0.1:11439")).rstrip("/")
    request = Request(endpoint+"/api/chat", data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=15) as response:
        result = json.loads(json.load(response)["message"]["content"])
    if (not isinstance(result, dict) or set(result) != {"topic", "tool"}
            or result["topic"] not in names or result["tool"] not in tools):
        raise ValueError("Invalid query plan")
    return result["topic"], result["tool"]


def answer(session, side, query, use_model=False):
    from . import court_knowledge, reply_review, rally_review, player_coach, turns
    player = player_coach.request(session, query)
    turn_topic = turns.intent(query)
    if turn_topic and not getattr(session,"blind",False):
        if player:
            return turns.answer(session,player,turn_topic,query)
        if getattr(session,"report",{}).get("player_map"):
            return "请使用本场选手姓名或首段近端、首段远端，例如「首段近端的攻防转折」。", []
        if turn_topic=="pair":
            return "请在生成训练页时确认首段站位和换边，避免把不同选手合并。", []
        if side not in SIDES:
            raise ValueError("请先选择场地角色。")
        return turns.answer(session,SIDES[side],turn_topic,query)
    if player:
        return player_coach.answer(session, player, query)
    if getattr(session,"report",{}).get("exchange_version"):
        topic_name = rally_review.intent(query)
        if topic_name:
            return rally_review.answer(session,side,topic_name)
    route = reply_review.intent(query)
    if route:
        return reply_review.answer(session, side, query, route)
    intent = court_knowledge.intent(query)
    if intent:
        return court_knowledge.answer(session, side, query, intent)
    mode = "按关键词检索"
    tool = "动作对照" if any(x in query for x in ("回位", "移动", "动作")) else "回球分布"
    if use_model and query.strip():
        try:
            query, tool = plan_query(query)
            mode = "本地模型选择工具"
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            mode = "已按关键词检索"
            try:
                topic(query)
            except ValueError:
                from .coach_search import semantic_topic
                try:
                    inferred = semantic_topic(query[:500])
                except (ImportError, OSError, RuntimeError, ValueError):
                    inferred = None
                if inferred:
                    query, mode = inferred, "本地语义检索，若主题有误请直接输入球种"
    name, cases = retrieve(session.groups.values(), side, query)
    if not cases:
        return f"{mode}。{SIDES[side]}暂无可核对的{name}片段。请先确认球种和击球方。", []
    replies = [w[1].label for _, w in cases if len(w) >= 2]
    full = [w for _, w in cases if len(w) >= 3]
    lines = [f"### {SIDES[side]}的{name}　{len(cases)} 处，来自 {len({n for n, _ in cases})} 个回合",
             f"{mode}。工具为{tool}。",
             f"能追踪对手回球 {len(replies)}/{len(cases)}，其中{distribution(replies)}。",
             f"能看到本方下一拍 {len(full)}/{len(cases)}，其中{distribution(w[2].label for w in full)}。"]
    if name in ("杀球", "网前小球"):
        target = "挡小球" if name == "杀球" else "挑球"
        selected = [w[2].label for w in full if w[1].label == target]
        lines.append(f"对手{target} {replies.count(target)} 次，其中 {len(selected)} 次可确认后续，"
                     f"本方处理为{distribution(selected)}。")
    if tool == "动作对照":
        for n, w in cases[:4]:
            lines.append(f"回合 {escape(w[0].rally)} 第 {w[0].frame} 帧　" +
                         context(session, session.index(n), w[0].frame))
    elif tool == "连续衔接":
        lines.append("对手回应与本方衔接　" + distribution(w[1].label+" → "+w[2].label for w in full))
    drill = {"杀球": "杀上网", "网前小球": "控网抢攻", "平抽": "平抽相持", "高远球": "后场",
             "吊球": "后场", "挡小球": "防守", "挑球": "防守", "扑球": "网前", "推球": "网前"}.get(name, name)
    if name in ("挑球", "挡小球", "高远球", "网前小球", "控网抢攻", "平抽", "平抽相持"):
        concept = ("网前" if name in ("网前小球", "控网抢攻") else
                   "相持" if name in ("平抽", "平抽相持") else "过渡")
        lines.append(court_knowledge.lesson(concept))
    else:
        lines.append("**建议练习**　" + DRILLS[drill][0])
    lines.append("下方可回看原片。未知、断拍和回合结束均不计作失误。球路组合不能证明得分或因果关系。")
    for _, w in cases[:4]:
        lines.append(f"- 回合 {escape(w[0].rally)}，第 {w[0].frame} 帧起　" + " → ".join(s.label for s in w))
    return "\n\n".join(lines), cases


def compare_pair(cases):
    """Prefer same initiating shot and reply, with contrasting third shots."""
    paired = {}
    for i, (_, w) in enumerate(cases):
        if len(w) < 3 or any(s.label not in STROKES for s in w[:3]):
            continue
        pair = (w[0].label, w[1].label)
        if pair in paired and paired[pair][1] != w[2].label:
            return paired[pair][0], i
        paired.setdefault(pair, (i, w[2].label))
    return 0, None


def context(session, key, frame):
    evidence = session.evidence.get(key, {}).get(frame, {})
    hit = next((s for s in session.groups[key] if s.frame == frame), None)
    if not hit or hit.side != evidence.get("player_id"):
        return "缺少同帧同侧动作观测"
    values = []
    for gate, field, name, unit in [
        ("footwork", "recovery_time_s", "回位", "秒"),
        ("footwork", "post_contact_displacement_m", "击球后移动", "米"),
        ("stability", "mean_knee_asymmetry_deg", "膝角差", "°"),
    ]:
        if evidence.get(gate+"_eligibility") != "eligible":
            continue
        try:
            value = float(evidence[field])
        except (TypeError, KeyError, ValueError):
            continue
        if math.isfinite(value) and value >= 0:
            values.append(f"{name} {value:.2f}{unit}")
    return "、".join(values) or "步法和稳定性数据不足，请看原片"


def movement(session, key, i):
    """Receiver displacement between contact instants, not path length or a score."""
    group = session.groups[key]
    if i + 1 >= len(group) or not _connected(group[i], group[i+1]):
        return "—"
    a, b = group[i:i+2]
    if (a.seconds is None or b.seconds is None or b.seconds <= a.seconds or
            a.side not in SIDES or b.side not in SIDES):
        return "—"
    text = f"{b.seconds-a.seconds:.2f} 秒"
    feet = session.court_positions()
    x, y = (feet.get((*key, s.frame, b.side)) for s in (a, b))
    return text + (f" / {math.dist(x,y):.2f} 米" if x and y else "")


def pressure_summary(session, key):
    from .initiative import linked
    changes, current = [], None
    rows = session.assessments(key)
    group = session.groups[key]
    labels = []
    for i, s in enumerate(group):
        row = rows[s.frame]
        state = row.after
        if state in {"近端主动", "远端主动", "均势"}:
            labels.append(f"{s.frame} 帧 {state}（{row.source}）")
            if current and current != state and linked(group, i-1):
                changes.append(str(s.frame))
            current = state
        else:
            current = None
    return ("出球后的主动权　" + "　".join(labels) + "。相邻标记变化帧　" +
            ("、".join(changes) or "暂无")) if labels else "暂无可判断的出球后主动权，可回看并人工标记。"


def pressure_chart(session, key):
    """Retrospective state after contact. Never connect across missing evidence."""
    from .initiative import linked
    rows = session.assessments(key)
    group = session.groups[key]
    levels = {"近端主动": 20, "均势": 58, "远端主动": 96}
    chart = ['<svg viewBox="0 0 760 122" role="img" aria-label="出球后的主动权变化">']
    for name, y in levels.items():
        chart.append(f'<text x="2" y="{y+4}" font-size="13" fill="currentColor">{name}</text>'
                     f'<path d="M75 {y}H745" stroke="#a1a1aa" opacity=".4"/>')
    prev = None
    for i, s in enumerate(group):
        row = rows[s.frame]
        y = levels.get(row.after)
        if y is None:
            prev = None
            continue
        x = 80+int(655*(s.frame-group[0].frame)/max(1, group[-1].frame-group[0].frame))
        if prev and linked(group, i-1):
            chart.append(f'<path d="M{prev[0]} {prev[1]}L{x} {y}" stroke="#0d9488" stroke-width="2.5"/>')
        color = "#0d9488" if row.source == "人工" else "#d97706"
        chart.append(f'<circle cx="{x}" cy="{y}" r="5" fill="{color}"><title>{s.frame} 帧 · '
                     f'{row.source} {row.after} {row.basis}</title></circle>')
        prev = x, y
    chart.append("</svg><p>"+escape(pressure_summary(session, key))+"</p>")
    return "".join(chart)


def profile(session, alias, first_side, switches, confirmed):
    alias = (alias or "").strip()
    if not confirmed or not alias or len(alias) > 40 or first_side not in SIDES:
        raise ValueError("请填写球员代号并确认首回合场地角色和换边记录。")
    try:
        turns = [int(s.strip()) for s in (switches or "").replace("，", ",").split(",") if s.strip()]
    except ValueError as exc:
        raise ValueError("换边请填回合序号，用逗号分隔。") from exc
    if turns != sorted(set(turns)) or any(t < 2 or t > len(session.keys) for t in turns):
        raise ValueError("请按从小到大的顺序填写换边后首个回合序号。")
    sides = [Counter(), Counter()]
    replies = [Counter(), Counter()]
    pending = [0, 0]
    role = first_side
    for i, group in enumerate(session.groups.values(), 1):
        if i in turns:
            role = "near" if role == "far" else "far"
        for j, s in enumerate(group):
            if s.side not in SIDES:
                continue
            k = int(s.side != role)
            if s.label not in STROKES:
                pending[k] += 1
                continue
            sides[k][s.label] += 1
            if continuous(group, j, 2):
                replies[k][s.label + " → " + group[j+1].label] += 1
    return dict(version="coach-profile-v1", alias=alias, run=session.run.name, first_side=first_side,
                switches=turns, counts=sides, replies=replies, pending=pending)


def describe_profile(current, previous_bytes):
    previous = None
    if previous_bytes:
        if len(previous_bytes) > 100000:
            raise ValueError("历史画像文件过大。")
        try:
            previous = json.loads(previous_bytes)
        except (UnicodeError, ValueError) as exc:
            raise ValueError("无法读取历史画像。") from exc
        if (not isinstance(previous, dict) or previous.get("version") != current["version"]
                or previous.get("alias") != current["alias"] or previous.get("run") == current["run"]
                or not isinstance(previous.get("counts"), list) or len(previous["counts"]) != 2
                or not all(isinstance(c, dict) and all(k in STROKES and type(v) is int and v >= 0
                          for k, v in c.items()) for c in previous["counts"])):
            raise ValueError("请选择同一球员另一次分析导出的画像。")
    lines = ["### 出球画像（按已确认的换边位置汇总）"]
    for i, title in enumerate(("本方", "对手")):
        counts = current["counts"][i]
        total = sum(counts.values())
        lines.append(f"**{title}**　已分类 {total}，待核对 {current['pending'][i]}。"
                     + distribution(counts.elements()))
        lines.append("常见出球与应对　" + ("、".join(f"{k} {n} 次" for k, n in
                     current["replies"][i].most_common(4)) or "暂无连续片段"))
    if previous:
        a, b = previous["counts"][0], current["counts"][0]
        lines.append(f"**本方出球占比变化**　上次 {sum(a.values())} 拍，本次 {sum(b.values())} 拍。")
        if a and b:
            lines.append("、".join(f"{k} {a.get(k,0)/sum(a.values()):.1%} → {b.get(k,0)/sum(b.values()):.1%}"
                                  for k in STROKES if k in a or k in b))
        lines.append("请结合对手、机位和可用样本量复查，比例变化不直接代表进步。")
    return "\n\n".join(lines)
