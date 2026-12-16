"""Local singles coaching references and evidence-based retrieval for the agent."""
from collections import Counter
from html import escape
from .agent import SIDES, STROKES
from .initiative import LEVELS, linked

BWF = "[世界羽联一级教练手册，第 8 单元](https://sfbadminton.tenniscity.org/wp-content/uploads/sites/29/2020/03/bwf_coach_education_coaches_manual_l1-2nd-edition-midres.pdf#page=161)"
LIFT = "[世界羽联 Shuttle Time 挑球教学](https://www.badminton.org.au/wp-content/uploads/2022/11/1.-BWF-ST-Teachers-Manual_Inclusivity_ENGLISH.pdf#page=58)"
SINGLES = "[羽毛球单打常见战术](https://tyxy.yzpc.edu.cn/2022/1213/c939a51637/page.htm)"

# Coaching interpretation and suggested drills are ours. Sources support the principles.
LESSONS = {
    "过渡": ("过渡的目标是为下一拍抢回时间。低点被迫挑球与提前到位主动挑后场要分开看。"
           "本方受压时打出挑球、挡网、高远、放网或吊球，先记为过渡候选。再看隔一拍能否回到均势。",
           "同伴随机压两侧。低点时交替练高深直线和挡网，击球后立即回位。记录完整三拍中本方恢复均势或更好的次数。", LIFT+" · "+SINGLES),
    "高点": ("越早在身体前方拿到高点，可选的下压线路通常越多。后场追球、侧倾够球和高点到位要分开看。"
           "单目画面能比较球和肩的位置，身体前后关系需要回放确认。",
           "同伴交替送深浅后场球。先移动到球后，再从相近准备动作打直线高远和吊球。复查高点且伸展适中的次数。", BWF),
    "网前": ("靠近球网时，早点迎球能保留放、推、扑的选择。网带下仍可能打进攻性挑球。"
           "判断控网效果要看对方下一次接球条件，单看是否挑球容易误判。",
           "同伴随机放网或推后场。提拍迎球，能抢高点时练推放变化，点低时练高深挑球。统计对手下拍受压的次数。", BWF+" · "+LIFT),
    "相持": ("平抽时先判断能否在身前截到球。双方都能平稳连续出球时可先按均势复盘，"
           "被追身或横向大幅够球时再检查是否丢掉主动。",
           "两人平抽，第三拍随机改追身或边线。复查接球后能继续平抽或下压的次数。", BWF),
    "后场": ("后场高点给了杀、吊、拉的选择，能否连续进攻取决于落地准备和对手回球。"
           "若追到底线才触球，先检查击球时身体是否还在后退。主动平高调动与靠高远球争取时间需要分开复盘。",
           "同伴随机送深浅球。到位时练同一准备动作拉吊变化，追球时练打深后回位。复查下一次能在肩上接球的次数。", BWF+" · "+SINGLES),
    "接杀": ("杀球来得快，低点接杀先争取下一拍。对方杀完跟网上得快时，检查挑后场有没有留下回位时间。"
           "对方停在后场时，检查挡网能否让他在低点击球。",
           "同伴半场杀球后随机跟进或留后场。练挡直线和挑深，逐次记录对方能否继续下压。", BWF+" · "+LIFT),
    "主动权": ("把本拍能做什么和出球后对手能做什么分开。先看高度、离网远近和伸展程度，"
             "再看时间压力和对方下一次触球。主动杀球也可能被对手挡网化解。",
             "同伴随机挡网或挑后场，击球后按回球方向调整启动位置。复查对方受压后本方仍能在高点接球的次数。", BWF),
}


def intent(question):
    if "接杀" in question or "防杀" in question:
        return "接杀"
    if any(t in question for t in ("后场怎么", "后场如何", "拉吊怎么", "拉吊如何", "后场选择")):
        return "后场"
    if any(t in question for t in ("过渡", "摆脱", "解围", "脱困", "由守转攻", "防转攻", "起高球")):
        return "过渡"
    if any(t in question for t in ("抢网", "网带", "网前怎么", "网前如何", "网前主动")):
        return "网前"
    if any(t in question for t in ("击球点", "高点", "低点", "拿点", "抢点", "拿球点", "舒服", "够球", "到位")):
        return "高点"
    if any(t in question for t in ("主动", "被动", "均势", "受压", "受迫", "压制", "失去优势", "攻防转换")):
        return "主动权"
    if "平抽怎么" in question or "平抽如何" in question:
        return "相持"


def lesson(name):
    concept, drill, source = LESSONS[name]
    return f"**判断依据**　{concept}\n\n**建议练习**　{drill}\n\n参考　{source}"


def overview(session):
    lines = ["### 触球处境与过渡（单目估计）"]
    for side, name in SIDES.items():
        rows = [session.assessments(k)[s.frame] for k, g in session.groups.items() for s in g if s.side == side]
        counts = Counter(a.level for a in rows if a.level)
        summary = "、".join(f"{v} {counts[v]}" for v in LEVELS if counts[v])
        lines.append(f"**{name}**　有观测 {sum(counts.values())}/{len(rows)} 拍。"+(summary+"。" if summary else "")+
                     f"过渡候选 {sum(a.transition for a in rows)} 拍，能复查本方下一拍 {sum(bool(a.result) for a in rows)} 拍。")
    lines.append("击球点相对肩部估计。倾斜与伸展提示可能受压，不能据此确定身体失衡。请在球路检索中问“哪些过渡后摆脱了被动”。")
    return "\n\n".join(lines)


def answer(session, side, question, name):
    if side not in SIDES:
        raise ValueError("请选择场地角色。")
    if session.blind:
        return "盲标模式下不显示模型推断。\n\n"+lesson(name), []
    cases, details = [], []
    total = observed = followups = improved = transitions = 0
    strokes = {x for x in STROKES if x in question}
    strokes.update(value for alias, value in (("挡网", "挡小球"), ("放网", "网前小球"), ("高远", "高远球"))
                   if alias in question)
    unsuccessful = any(t in question for t in ("没摆脱", "没能摆脱", "仍受压", "仍然被动", "过渡失败"))
    successful = not unsuccessful and any(t in question for t in ("摆脱了", "成功摆脱", "过渡成功", "恢复了均势"))
    loss = any(t in question for t in ("丢掉", "丢了", "失去", "交出", "丢失", "让出", "被压制"))
    gain = any(t in question for t in ("获得", "拿到主动", "夺回", "抢回", "转为主动", "取得", "压制对手"))
    for n, (key, group) in enumerate(session.groups.items()):
        rows = session.assessments(key)
        for i, s in enumerate(group):
            if s.side != side or (strokes and s.label not in strokes and name != "接杀"):
                continue
            if name == "接杀" and (not linked(group, i-1) or group[i-1].label != "杀球"):
                continue
            if name == "后场" and s.label not in ("高远球", "杀球", "吊球"):
                continue
            row = rows[s.frame]
            total += 1
            observed += bool(row.level)
            if name == "过渡":
                if not row.transition:
                    continue
                transitions += 1
                followups += bool(row.result)
                improved += bool(row.result and "仍受压" not in row.result)
                if unsuccessful and "仍受压" not in row.result:
                    continue
                if successful and (not row.result or "仍受压" in row.result):
                    continue
            elif name == "高点":
                obs = session.observations.get((*key, s.frame, side))
                if not row.level or not obs:
                    continue
                if "低点" in question or "够球" in question:
                    if not (obs.height <= -.30 or ("够球" in question and obs.reach >= 1.85)):
                        continue
                elif obs.height < .60:
                    continue
            elif name == "网前" and s.label not in ("网前小球", "推球", "扑球", "挑球"):
                continue
            elif name == "相持" and s.label != "平抽":
                continue
            elif name == "主动权":
                own = SIDES[side]+"主动"
                if loss or gain:
                    before = rows[group[i-1].frame].after if linked(group, i-1) else ""
                    known = {"均势", "近端主动", "远端主动"}
                    if before not in known or row.after not in known:
                        continue
                    if not ((loss and before == own and row.after != own) or
                            (gain and before != own and row.after == own)):
                        continue
                elif any(t in question for t in ("被动", "受压", "受迫")):
                    if row.level not in ("半被动", "被动"):
                        continue
                elif "均势" in question:
                    if row.level != "均势":
                        continue
                elif "主动" in question and "主动权" not in question:
                    if row.level not in ("半主动", "主动"):
                        continue
                elif not row.level and row.after in ("", "无法判断"):
                    continue
            w = [s]
            for j in (i, i+1):
                if not linked(group, j):
                    break
                w.append(group[j+1])
            cases.append((n, w))
            before = rows[group[i-1].frame].after if linked(group, i-1) else ""
            clues = [row.reason, "出球前"+before if before else "",
                     "出球后"+row.after+"（"+row.source+"）" if row.after else "",
                     row.basis, row.result or ("本方下一拍待核" if row.transition else "")]
            details.append(f"- 回合 {escape(s.rally)} 第 {s.frame} 帧　{s.label or '球种待核'} · "
                           f"{row.level or '处境待核'}。"+"。".join(filter(None, clues)))
    scope = "、".join(sorted(strokes)) or "全部候选"
    if name == "接杀":
        scope = "可追踪的接杀"
    if name == "后场":
        scope = "杀、吊、高远球种筛选结果（站位需回看）"
    lines = [f"### {SIDES[side]} · {name}复盘", f"{scope}共 {total} 拍，可估计触球处境 {observed} 拍，"
             f"缺少证据或暂不判定 {total-observed} 拍。符合检索条件 {len(cases)} 处。"]
    if name == "过渡":
        lines.append(f"共 {transitions} 处过渡候选，能复查本方下一拍 {followups} 处，恢复均势或转为主动 {improved} 处。"
                     "不完整的三拍不计成败。")
    lines.extend(details[:6] or ["暂无匹配的录像证据。可先核对击球帧、击球方和球种。"])
    lines.append(lesson(name))
    return "\n\n".join(lines), cases
