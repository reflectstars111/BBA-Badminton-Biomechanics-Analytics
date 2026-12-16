"""Read-only, retrospective Native04 sequences. Never change a Stroke or official counts."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import csv
from html import escape

from .agent import SIDES, STROKES, Stroke, _patterns
from .flight import flight_break


GUIDE = {
    "连续回合":"从首拍逐拍回看。遇到同侧连拍、未明击球方或不连续的球路就分段。片段起止不等于一分的起止。",
    "补拍复核":"先看标有“补查”的位置。确认球真实触拍后，再核对前后两拍是否来自不同一侧。用逐帧复核区纠正或排除。",
    "控网抢攻":"先看网前球是否迫使对方起球，再看本方能否及时到位下压。练放网后接随机挑球或回放，比较第三拍的触球高度。",
    "防守反击":"回看本方受压时如何争取回位时间，以及第三拍出球后对方是否转入低点。练挡网或挑深后接随机回球。",
    "拉吊突击":"对照本方前两次出手是否交替调动前后场。练高远与吊球交替，等对手起球后再找下压时机。",
    "杀上网":"检查杀球落地后是否及时启动。练半场下压，对手随机挡网或挑球，按回球方向跟进。",
    "平抽相持":"回看三次连续平抽中的身前击球位置和回拍速度。",
}


def intent(query):
    for name in GUIDE:
        if name in query:
            return name
    if any(t in query for t in ("连续多拍","最长回合","连续攻防","连续片段")):
        return "连续回合"
    if any(t in query for t in ("反击机会","防反片段")):
        return "防守反击"


@dataclass
class Step:
    hit: Stroke
    side: str
    source: str
    level: str
    stop: str
    shot: str = ""
    weak: str = ""
    after: str = ""

    @property
    def label(self):
        return self.shot

    @property
    def review(self):
        return self.source not in ("原候选","人工纠正") and bool(self.side)

    def caption(self):
        who = SIDES.get(self.side,"侧别待核")
        stroke = self.shot or "球种待核"
        if self.shot and not self.hit.label:
            stroke = "疑似"+self.shot
        prefix = "补查·" if self.review else ""
        return f"{prefix}{who} {stroke}"+(" · "+self.level if self.level else "")


def new_edge(session,key,a,b):
    """Recheck raw flight after a manual insertion/removal. No skipping unresolved rows."""
    if not hasattr(session,"_flight_rows"):
        session._flight_rows = {}
    if key not in session._flight_rows:
        path = session.run/"annotations/shuttle_tracks.csv"
        if not path.is_file():
            return "缺少复查轨迹"
        with path.open(encoding="utf-8-sig",newline="") as stream:
            session._flight_rows[key] = [r for r in csv.DictReader(stream)
                                         if (r["video_stem"],r["rally_id"])==key]
    rows = session._flight_rows[key]
    lo,hi = a.hit.frame,b.hit.frame
    if hi>=len(rows) or any(int(rows[i]["frame_id"])!=i for i in range(lo,hi+1)):
        return "球路帧号不连续"
    hz=getattr(session,"report",{}).get("exchange_fps",30)
    if hz!=30:
        # The original continuity checks use 30 Hz units. Never reuse them on raw 50 Hz frame IDs.
        steps=round((hi-lo)*30/hz)
        if hz<30 or steps<1:
            return "未验证的复核时钟"
        subset=[dict(rows[lo+round(j*(hi-lo)/steps)],frame_id=j) for j in range(steps+1)]
        return flight_break(subset,0,steps)
    return flight_break(rows,lo,hi)


def steps(session,key):
    if session.blind:
        return []
    group = session.groups[key]
    evidence = session.evidence.get(key,{})
    info = [evidence.get(s.frame,{}).get("exchange",{}) for s in group]
    result = []
    for s,raw in zip(group,info):
        side = raw.get("side","")
        source = raw.get("source","")
        level = raw.get("level","")
        if s.source=="人工纠正":
            source = s.source
            side = s.side if s.label in STROKES and s.label!="发球" else ""
            level = session.assessments(key)[s.frame].level if side else ""
        if side not in SIDES or s.label in ("无法判定","发球"):
            side = level = ""
        result.append(Step(s,side,source,level,"片段结束",s.label if side else "",
                           after=session.pressure.get((*key,s.frame),"未标注")))
    for i,(a,b) in enumerate(zip(result,result[1:])):
        raw = info[i]
        if not a.side or not b.side:
            a.stop = "触球或击球方待核"
        elif a.side==b.side:
            a.stop = "连续同侧"
        elif not 7<=round((b.hit.frame-a.hit.frame)*30/getattr(session,"report",{}).get("exchange_fps",30))<=76:
            a.stop = "拍间隔异常"
        elif raw.get("next_frame")==b.hit.frame and raw.get("stop") not in ("触球或击球方待核","连续同侧"):
            a.stop = raw.get("stop","缺少球路证据")
        else:
            a.stop = new_edge(session,key,a,b)
    for i,(a,b) in enumerate(zip(result,result[1:])):
        raw = info[i]
        if (a.stop or a.hit.label or b.hit.source=="人工纠正" or raw.get("next_frame")!=b.hit.frame
                or not raw.get("side") or info[i+1].get("side")!=b.side):
            continue
        if raw.get("previous_frame") is not None:
            if (not i or result[i-1].stop or group[i-1].frame!=raw["previous_frame"]
                    or group[i-1].source=="人工纠正"):
                continue
        a.shot = raw.get("shot","")
        if not raw.get("conflict") and raw.get("score",0)>=.45:
            a.weak = raw.get("top","")
    return result


def segments(items):
    part = []
    for e in items:
        if e.side:
            part.append(e)
        if e.stop or not e.side:
            if part:
                yield part
            part = []
    if part:
        yield part


def matches(part,side,name):
    if name in ("连续回合","补拍复核"):
        if len(part)>=3 and (name=="连续回合" or any(e.review for e in part)):
            yield "连续片段",part
        return
    size = {"拉吊突击":5,"防守反击":4}.get(name,3)
    for i in range(len(part)-size+1):
        window = part[i:i+size]
        a,b,c = window[:3]
        if a.side!=side:
            continue
        if name=="防守反击":
            d = window[3]
            if (a.level.endswith("被动") and b.level and c.level.endswith("主动")
                    and d.level.endswith("被动") and c.after in ("未标注",SIDES[side]+"主动")
                    and all(s.after!="无法判断" for s in window[:3])):
                yield "受压后反压",window
            continue
        # Only the named strokes are used by _patterns. Never infer a missing middle shot.
        if all(s.shot in STROKES for s in window) and any(
                kind==name and len(seq)==size for kind,seq in _patterns(window)):
            yield "球种组合",window
        elif (name=="控网抢攻" and a.shot=="网前小球" and b.level.endswith("被动")
              and c.level.endswith("主动") and a.after in ("未标注",SIDES[side]+"主动")
              and b.after in ("未标注",SIDES[side]+"主动")):
            yield "控网后有进攻机会",window
        elif (name=="拉吊突击" and {a.shot or a.weak,c.shot or c.weak}=={"高远球","吊球"}
              and (a.shot or c.shot)):
            yield "拉吊线索待核",window


def find(session,side,name):
    results = []
    if session.blind:
        return results
    for n,key in enumerate(session.keys):
        for part in segments(steps(session,key)):
            for kind,window in matches(part,side,name):
                results.append((n,kind,window))
    return sorted(results,key=lambda r:(r[1]!="球种组合",-len(r[2]),sum(e.review for e in r[2])))


def answer(session,side,name):
    if side not in SIDES:
        raise ValueError("请选择场地角色。")
    if session.blind:
        return "盲标模式下不显示连续回合推断。",[]
    results = find(session,side,name)
    counts = Counter(kind for _,kind,_ in results)
    scope = "双方" if name in ("连续回合","补拍复核") else SIDES[side]
    lines = [f"### {scope} · {name}复盘",GUIDE[name]]
    if name in ("控网抢攻","拉吊突击","杀上网","平抽相持"):
        lines.append(f"球种组合匹配 {counts['球种组合']} 组。机会和待核线索单列。")
    if name=="拉吊突击":
        lines.append("待核线索中允许一次较低分的拉或吊提示，需检查是否真的完成拉吊和第五拍下压。")
    if name=="防守反击":
        lines.append("按本方第一拍受压、第三拍主动或半主动、对方第四拍受压筛选，不推断得分。")
    if results:
        lines.append(" · ".join(f"{k} {v} 组" for k,v in counts.items())+
                     "。补查位置和疑似球种供核对，片段可重叠，不计入正式统计。")
    for _,kind,w in results[:6]:
        f = w[0].hit
        detail = " → ".join(f"{s.hit.frame} {s.caption()}" for s in w)
        lines.append(f"- 回合 {escape(f.rally)} · {kind} · {len(w)} 拍　{detail}")
    if not results:
        lines.append("暂无符合条件的连续片段。可检索“补拍复核”，核对新增的击球证据。")
    return "\n\n".join(lines),[(i,[e.hit for e in w]) for i,_,w in results]
