"""Local evidence queries for the next reply. Never promote a suggestion to a label."""
from collections import Counter
from html import escape

from .agent import SIDES, STROKES
from .initiative import linked, usable


def intent(question):
    if any(x in question for x in ("易混", "平抽复核", "扑球复核", "抽扑对照")):
        return "易混球复核"
    if any(x in question for x in ("放大复检", "局部复检", "遮挡复核", "轻拨复核", "低姿态复核")):
        return "局部复检"
    if any(x in question for x in ("漏拍", "漏检", "漏掉的击球")):
        return "漏拍候选"
    if any(x in question for x in ("反被动", "反而被动", "反被压制", "进攻后被动", "进攻后受压")):
        return "进攻后受压"
    if any(x in question for x in ("让对手被动", "对手受压", "让对方被动", "对方受压",
                                    "压住对手", "压住了对手", "对手被动", "对方被动")):
        return "对手受压"
    if any(x in question for x in ("球种建议", "球种提示", "球种候选", "候选球路", "疑似")):
        return "球种候选"


def hint_for(session,key,group,i,*,contrast=False):
    if session.blind or not linked(group,i):
        return None
    stroke,reply = group[i:i+2]
    if stroke.label or stroke.source == "人工纠正" or reply.source == "人工纠正":
        return None
    evidence = session.evidence.get(key,{})
    event = evidence.get(stroke.frame,{})
    hint = event.get("contrast_hint" if contrast else "stroke_hint")
    if not hint:
        return None
    if hint.get("previous_frame") is not None:
        if not linked(group,i-1):
            return None
        prior = group[i-1]
        if (prior.frame != hint["previous_frame"] or prior.source == "人工纠正"
                or not usable(prior,evidence.get(prior.frame,{}))):
            return None
    if (hint.get("top" if contrast else "suggestion") in STROKES and hint.get("side") == stroke.side
            and hint.get("reply_frame") == reply.frame and hint.get("frame") == stroke.frame
            and usable(stroke,event) and usable(reply,evidence.get(reply.frame,{}))):
        return hint


def answer(session,side,question,name):
    if side not in SIDES:
        raise ValueError("请选择场地角色。")
    if session.blind:
        return "盲标模式下不显示模型推断。", []
    query = {shot for shot in STROKES if shot in question}
    for alias,shot in (("放网","网前小球"),("挡网","挡小球"),("高远","高远球"),("抽球","平抽")):
        if alias in question:
            query.add(shot)
    cases,details = [],[]
    counts = Counter()
    eligible = 0
    for n,(key,group) in enumerate(session.groups.items()):
        estimates = session.assessments(key) if name in ("对手受压","进攻后受压") else {}
        for i,s in enumerate(group):
            event = session.evidence.get(key,{}).get(s.frame,{})
            first = f"回合 {escape(s.rally)} 第 {s.frame} 帧"
            if name in ("漏拍候选","局部复检"):
                proposal = event.get("proposal")
                if name == "局部复检" and proposal != "zoom_contact":
                    continue
                if name == "漏拍候选" and event.get("cue") == "far_existing":
                    continue
                if "遮挡复核" in question and event.get("cue") != "gap":
                    continue
                if "轻拨复核" in question and event.get("cue") != "soft_turn":
                    continue
                if "低姿态复核" in question and event.get("cue") not in ("far_existing","far_retry"):
                    continue
                unknown = ("遮挡复核" in question or "轻拨复核" in question) and not event.get("role_hint")
                if (proposal in ("audio_velocity","zoom_contact") and (event.get("role_hint") == side or unknown)
                        and s.source != "人工纠正" and not s.label):
                    cases.append((n,[s]))
                    details.append(f"- {first}　{escape(event['review_note'])}")
                continue
            if s.side != side or not linked(group,i):
                continue
            if name == "易混球复核":
                item = hint_for(session,key,group,i,contrast=True)
                if not item or (query and not query.intersection((item["top"],item["second"]))):
                    continue
                cases.append((n,group[i:i+2]))
                counts[item["top"]+" / "+item["second"]] += 1
                dt = group[i+1].seconds-s.seconds
                extra = item.get("conflict","")
                height = item.get("height")
                observed = "" if height is None else f"球点相对肩线 {height:+.2f} 倍躯干长。"
                details.append(f"- {first}　{item['top']} {item['score']:.2f}，"
                               f"{item['second']} {item['second_score']:.2f}。至对手回球 {dt:.2f} 秒。"
                               +observed+extra)
                continue
            hint = hint_for(session,key,group,i)
            shot = s.label or (hint["suggestion"] if hint else "")
            if query and shot not in query:
                continue
            if name == "球种候选":
                if not hint:
                    continue
                counts[shot] += 1
                cases.append((n,group[i:i+2]))
                details.append(f"- {first}　疑似{shot}，模型分 {hint['score']:.2f}，次选{hint['second']}。"
                               f"对手第 {group[i+1].frame} 帧回球。")
                continue
            a,b = (estimates[t.frame] for t in group[i:i+2])
            if not a.level or not b.level or a.after == "无法判断":
                continue
            if name == "对手受压":
                eligible += 1
                if not b.level.endswith("被动") or a.after != SIDES[side]+"主动":
                    continue
                window = group[i:i+2]
                clue = f"对手第 {window[1].frame} 帧{b.level}，{b.reason}"
            else:
                if not a.level.endswith("主动") or not linked(group,i+1):
                    continue
                window = group[i:i+3]
                c = estimates[window[2].frame]
                if not c.level or b.after == "无法判断":
                    continue
                eligible += 1
                if not c.level.endswith("被动") or b.after != SIDES[window[1].side]+"主动":
                    continue
                clue = (f"对手第 {window[1].frame} 帧{b.level}，"
                        f"本方第 {window[2].frame} 帧{c.level}，{c.reason}")
            cases.append((n,window))
            caption = ("疑似" if hint else "")+(shot or "球种待核")
            counts[caption] += 1
            details.append(f"- {first}　{caption}，本拍{a.level}。{clue}。")
    tips = {
        "漏拍候选": "按球路变化、声峰或遮挡线索检索。请逐帧核查是否实际触球，确认前不参与连续拍分析。",
        "局部复检": "在球点周围重新检测两侧手腕。提示侧供复核，断轨前后的实际触球位置可能与候选帧不同。",
        "易混球复核": "平抽或扑球进入前两个候选且模型分至少 0.20。复核平抽时看出球是否平快，"
                   "复核扑球时看是否在网前高点向下截击。两项分数用于选片，不计入正式统计。",
        "球种候选": "根据两人站位和拍间时间估计。模型分用于筛选复核片段，确认前不计入球种统计。",
        "对手受压": "回看对方触球点和伸展幅度。练同一准备动作下的直线和斜线变化，比较哪条线路更常让对手低点接球。",
        "进攻后受压": "从本方主动或半主动起算。对照对手出拍瞬间的回位，练下压后接随机挡网或挑后场，观察第三拍能否回到均势。"
    }
    include_unknown = name=="局部复检" and ("遮挡复核" in question or "轻拨复核" in question)
    scope = SIDES[side]+("及击球方未知" if include_unknown else "")
    lines = [f"### {scope} · {name}", tips[name]]
    if name in ("对手受压","进攻后受压"):
        lines.append(f"处境可判断的连续片段 {eligible} 组，符合条件 {len(cases)} 组。"
                     "按画面估计触球条件，疑似球种未确认，结果不代表得分。")
    else:
        lines.append(f"待复核 {len(cases)} 处。")
    if counts:
        lines.append(" · ".join(f"{k} {v}" for k,v in counts.most_common()))
    lines.extend(details[:6] or ["当前条件下暂无匹配片段。"])
    return "\n\n".join(lines),cases
