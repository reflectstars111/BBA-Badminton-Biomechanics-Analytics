"""Post-match singles initiative. Coach hypotheses, never gold labels or point outcomes."""
from dataclasses import dataclass

from .agent import SIDES, _connected

LEVELS = ("被动", "半被动", "均势", "半主动", "主动")
TRANSITION = {"挑球", "挡小球", "高远球", "网前小球", "吊球"}
BLOCKED = {"possible_duplicate_contact", "smooth_arc_without_contact", "predicted_player_mismatch"}


@dataclass
class Assessment:
    level: str = ""
    reason: str = ""
    transition: bool = False
    after: str = ""
    source: str = ""
    basis: str = ""
    result: str = ""


def usable(s, event):
    if s.side not in SIDES or s.label in ("无法判定", "发球") or s.reason == "击球证据不足":
        return False
    if s.source == "人工纠正":
        return True
    if event.get("serve_hint") is True:
        return False
    return (event.get("event_eligibility") == "eligible" and event.get("player_id") == s.side
            and event.get("classification_reject_reason") not in BLOCKED)


def assess(obs, shot, zone="", rushed=False):
    """Rule thresholds are versioned engineering heuristics, not BWF limits."""
    if obs is None:
        return Assessment(reason="缺少可靠的同帧球点、手腕或躯干观测")
    high, low = obs.height >= .60, obs.height <= -.30
    wide, tilted = obs.reach >= 1.85, obs.tilt >= 32
    strained = tilted or (wide and (obs.tilt >= 22 or rushed))
    cues = [f"球点在肩{'上' if obs.height >= 0 else '下'} {abs(obs.height):.2f} 倍躯干长",
            f"躯干倾斜 {obs.tilt:.0f}°"]
    if zone:
        cues.append("脚下在"+zone)
    if wide:
        cues.append("横向伸展大")
    if rushed:
        cues.append("来球时间短且移动较多")
    if low:
        level = "被动" if strained or rushed or obs.height <= -.90 else "半被动"
    elif high:
        level = ("均势" if strained or rushed else
                 "半主动" if zone == "后场" or wide or obs.tilt >= 25 else "主动")
    elif (strained and obs.height < .20) or (rushed and obs.height < 0):
        level = "半被动"
    elif obs.height >= .20 and zone == "前场" and not wide and not rushed:
        level = "半主动"
    else:
        level = "均势"
    if (low and shot in ("杀球", "扑球")) or (zone == "后场" and shot in ("网前小球", "扑球")):
        return Assessment(reason="、".join(cues)+"。与球种冲突，请回看")
    transition = level in ("被动", "半被动") and shot in TRANSITION
    return Assessment(level, "、".join(cues), transition)


def linked(group, i):
    if i < 0 or i+1 >= len(group):
        return False
    a, b = group[i:i+2]
    return (a.side in SIDES and b.side in SIDES and b.label != "发球" and _connected(a, b)
            and a.seconds is not None and b.seconds is not None and .18 <= b.seconds-a.seconds <= 3)


def analyze(group, evidence, contacts, feet, manual, blind=False, view_model=None):
    """Return assessments indexed by frame for one rally, preserving manual overrides."""
    import math
    rows = {}
    valid = [not blind and usable(s, evidence.get(s.frame, {})) for s in group]
    for i, s in enumerate(group):
        key = (s.stem, s.rally)
        pos = (*key, s.frame, s.side)
        if not valid[i]:
            rows[s.frame] = Assessment(reason="" if blind else "发球、击球方或触球证据待核")
            continue
        foot = feet.get(pos)
        zone, rushed = "", False
        if foot:
            depth = (foot[1]-6.7) * (1 if s.side == "near" else -1)
            if 0 <= depth <= 6.7:
                zone = "前场" if depth <= 2.1 else ("后场" if depth >= 4.5 else "中场")
            if linked(group, i-1) and valid[i-1]:
                prev = group[i-1]
                start = feet.get((*key, prev.frame, s.side))
                dt = s.seconds-prev.seconds
                rushed = bool(start and dt <= .65 and math.dist(start, foot) >= 1.5)
        if view_model:
            from .view_bias import adjusted
            rows[s.frame] = adjusted(contacts.get(pos),s.side,view_model,s.label,zone,rushed)[0]
        else:
            rows[s.frame] = assess(contacts.get(pos), s.label, zone, rushed)
    for i, s in enumerate(group):
        row = rows[s.frame]
        marker = manual.get((s.stem, s.rally, s.frame))
        if marker and marker != "未标注":
            row.after, row.source = marker, "人工"
        elif valid[i] and linked(group, i) and valid[i+1]:
            reply = group[i+1]
            level = rows[reply.frame].level
            if level:
                row.after = ("均势" if level == "均势" else
                             SIDES[reply.side if level.endswith("主动") else s.side]+"主动")
                row.source = "估计"
                row.basis = f"对方第 {reply.frame} 帧{level}"
        if row.transition and i+2 < len(group) and all(valid[i:i+3]) and linked(group, i) and linked(group, i+1):
            later = group[i+2]
            level = rows[later.frame].level
            if level:
                outcome = ("转为主动" if level.endswith("主动") else
                           "回到均势" if level == "均势" else "仍受压")
                row.result = f"本方第 {later.frame} 帧{level}，{outcome}"
    return rows
