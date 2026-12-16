"""Package Native04 suggestions for offline review, without touching the blind workspaces."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
from statistics import median

from scripts.build_native4 import digest, read_rows, write_rows, save
from scripts.native4_contacts import audio_map
from badminton_data_process.tracking.player.pose import COCO_KEYPOINT_NAMES
from badminton_data_process.tactics.contact_context import estimate
from badminton_data_process.tactics.initiative import assess
from badminton_data_process.tactics.flight import flight_break


def wrists(e):
    distances=[]
    for p in e["players"]:
        box=p["box"]
        gaps=[math.hypot(x-e["x"],y-e["y"])/(box[3]-box[1])
              for x,y,c in p["keypoints"][9:11] if c>=.40]
        if gaps:
            distances.append((min(gaps),p["side"]))
    distances.sort()
    if not distances or distances[0][0]>.63:
        return "",None,"手腕距离缺证"
    gap,side=distances[0]
    if len(distances)>1 and distances[1][0]-gap<.105:
        return "",gap,"两位球员的手腕距离接近"
    if len([p for p in e["players"] if p["side"]==side])!=1:
        return "",gap,"同侧多人"
    p=next(p for p in e["players"] if p["side"]==side)
    if e["y"]>p["box"][3]-4:
        return "",gap,"球点已到脚下，核查落地"
    if len(distances)<2 and gap>.43:
        return "",gap,"另一侧手腕缺失且距离偏大"
    return side,gap,""


def match_audio(events, audio):
    offsets=[e["audio_ms"] for e in events if e["audio_ms"] is not None and
             e["side"] and e["point_source"]=="observed" and e["turn_deg"]>=65]
    lag=0
    anchored=False
    if len(offsets)>=3:
        center=median(offsets)
        within=[v for v in offsets if abs(v-center)<=30]
        if len(within)>=3 and 2*len(within)>len(offsets):
            lag=round(median(within))
            anchored=True
    pairs=[]
    for i,e in enumerate(events):
        e.update(lag_ms=lag,lag_estimated=anchored,residual_ms=None)
        for j,t in enumerate(audio):
            error=round((t-e["frame"])*1000/30-lag)
            if abs(error)<=65:
                pairs.append((abs(error),i,j,error))
    used=set()
    for _,i,j,err in sorted(pairs):
        if j not in used and events[i]["residual_ms"] is None:
            events[i]["residual_ms"]=err
            used.add(j)


def player_row(stem, rid, e, p):
    return dict(video_stem=stem,rally_id=rid,player_id=p["side"],frame_id=e["frame"],
          timestamp=round(e["frame"]/30,6),bbox_x1=p["box"][0],bbox_y1=p["box"][1],
          bbox_x2=p["box"][2],bbox_y2=p["box"][3],pose_valid=1,is_interpolated=0,
          pose_keypoint_threshold=.4,pose_keypoints_json=json.dumps([
          dict(name=name,x=x,y=y,confidence=c) for name,(x,y,c) in zip(COCO_KEYPOINT_NAMES,p["keypoints"])],
          separators=(",",":")),ground_anchor_valid=0,pose_model="rtmpose_m_pseudo")


def qualify(events,audio,stem,rid,tracks):
    for e in events:
        side,gap,reason=wrists(e)
        e.update(side=side,gap=round(gap,3) if gap is not None else None,warning=reason)
    match_audio(events,audio)
    for i,e in enumerate(events):
        e.update(state="",basis="",suggestion="",rationale="",chain=1)
        if e["serve_motion"] and (i or e["frame"]>160):
            e["warning"]="核查静止后起球"
        if not e["side"] or e["warning"]:
            e["quality"]="review"
            continue
        # The ground bounce after a deep clear also produces an audible reversal.
        f=e["frame"]
        travel=[math.hypot(float(r["x"])-e["x"],float(r["y"])-e["y"])
                for r in tracks[f+1:f+13] if r["visibility"]=="1"]
        if len(travel)<3 or max(travel)<28:
            e.update(quality="review",warning="后续飞行距离短或缺失，核查落地")
            continue
        if e["point_source"]!="observed":
            e["quality"]="review"
            e["warning"]="折返处球点缺失，位置为拟合值"
            continue
        if e["score"]<.7 and e["residual_ms"] is None:
            e["quality"]="review"
            e["warning"]="转折证据偏弱"
            continue
        e["quality"]="multi" if e["residual_ms"] is not None else "visual"
        p=next(p for p in e["players"] if p["side"]==e["side"])
        obs=estimate(player_row(stem,rid,e,p),(e["x"],e["y"]))
        if not e["serve_motion"] and obs:
            a=assess(obs,"")
            e.update(state=a.level,basis=a.reason)
    for a,b in zip(events,events[1:]):
        a["break_after"]=flight_break(tracks,a["frame"],b["frame"])
        if a["side"] and a["side"]==b["side"] and b["frame"]-a["frame"]<=90:
            for row in (a,b):
                row["warning"]=(row["warning"]+"；" if row["warning"] else "")+"连续同侧，检查重检或漏拍"
                row.update(quality="review",state="",basis="")
    return events


def linked(a,b):
    return (a["quality"]!="review" and b["quality"]!="review" and a["side"]!=b["side"]
            and 7<=b["frame"]-a["frame"]<=76 and not b["serve_motion"] and not a.get("break_after"))


def suggest(events,tracks):
    """Coarse motion cues, separate from confirmed stroke labels. Never infer metric depth."""
    for i,e in enumerate(events):
        if e["quality"]=="review":
            continue
        if e["serve_motion"] and i==0:
            e.update(suggestion="发球",rationale="片段首个转折前球点近似静止，随后向上离拍")
            continue
        if i+1==len(events) or not linked(e,events[i+1]):
            continue
        b=events[i+1]
        elapsed=b["frame"]-e["frame"]
        p=next(p for p in e["players"] if p["side"]==e["side"])
        height=p["box"][3]-p["box"][1]
        ratio=(p["box"][3]-e["y"])/height
        flight=[float(r["y"]) for r in tracks[e["frame"]+1:b["frame"]] if r["visibility"]=="1"]
        if len(flight)<max(5,elapsed*.52):
            continue
        rise=(e["y"]-min(flight))/height
        if elapsed>=26 and rise>.93 and ratio<.75:
            e.update(suggestion="挑球",rationale="接触点较低，出球明显上升，连续到对手下一拍")
        elif elapsed>=32 and rise>.43 and ratio>1.06:
            e.update(suggestion="高远球",rationale="高点向上出球，至对方下一拍时间较长")
        elif elapsed<=20 and ratio>1.04 and rise<.17 and b["y"]-e["y"]>height*.65:
            e.update(suggestion="杀球",rationale="高点快速下压，对方在较低位置接球")
        elif elapsed<=17 and .54<ratio<1.03 and (max(flight)-min(flight))<.35*height:
            e.update(suggestion="平抽",rationale="回球间隔短，出球垂直变化小")
    for i in range(len(events)-2,-1,-1):
        if linked(events[i],events[i+1]):
            events[i]["chain"]=events[i+1]["chain"]+1

def notes(e):
    items=[e["warning"] or ("音画与手腕吻合" if e["quality"]=="multi" else "球路与手腕吻合")]
    if e["suggestion"]:
        items.append(f"核对是否{e['suggestion']}。{e['rationale']}")
    if e.get("break_after"):
        items.append(e["break_after"])
    if e["chain"]>=3:
        items.append(f"可连续复核 {e['chain']} 拍")
    return "。".join(items)


def package(base):
    base=base.resolve()
    out=base/"provisional"
    audio=audio_map(base)
    segments=read_rows(base/"segments.csv")
    all_events=[]
    summaries=[]
    viewer=[]
    groups=defaultdict(list)
    for s in segments:
        groups[s["source_id"]].append(s)
    for tag,group in groups.items():
        work=out/tag
        ann=work/"annotations"
        ann.mkdir(parents=True,exist_ok=True)
        players=[]
        events=[]
        clips=[]
        with (ann/"shuttle_tracks.csv").open("w",encoding="utf-8",newline="") as file:
            writer=None
            for r in group:
                stem=Path(r["path"]).stem
                rid=r["rally_id"]
                start=int(r["start_frame"])
                path=out/"tracks"/(stem+".csv")
                tracks=read_rows(path)
                evidence=json.loads((out/"evidence"/(stem+".json")).read_text(encoding="utf-8"))
                if evidence["track_sha256"]!=digest(path) or len(tracks)!=int(r["end_frame"])-start:
                    raise ValueError(f"Stale track {stem}")
                samples=[]
                for i,t in enumerate(tracks):
                    if (int(t["frame_id"])!=i or int(t["source_frame"])!=start+i or t["video_stem"]!=stem
                            or t["split"]!=r["split"] or t["rally_id"]!=rid or t["source_id"]!=tag):
                        raise ValueError(f"Alignment error {stem} {i}")
                    if t["visibility"]=="1":
                        x,y,c=(float(t[k]) for k in ("x","y","confidence"))
                        if not (0<=x<float(t["width"]) and 0<=y<float(t["height"]) and .19<=c<=1):
                            raise ValueError(t)
                        samples.append([x,y,c])
                    elif not (t["visibility"]=="0" and t["x"]==t["y"]==t["confidence"]==""):
                        raise ValueError("Invalid missing sample")
                    else:
                        samples.append(None)
                if not writer:
                    writer=csv.DictWriter(file,list(tracks[0]))
                    writer.writeheader()
                writer.writerows(tracks)
                extra=json.loads((out/"extra"/(stem+".json")).read_text(encoding="utf-8"))
                if extra["primary"]!=digest(out/"evidence"/(stem+".json")):
                    raise ValueError(f"Stale extra turns {stem}")
                combined=sorted(evidence["events"]+extra["events"],key=lambda e:e["frame"])
                items=qualify(combined,audio[stem],stem,rid,tracks)
                suggest(items,tracks)
                display=[]
                for e in items:
                    f=e["frame"]
                    trusted=e["quality"]!="review"
                    count=Counter(p["side"] for p in e["players"])
                    for p in e["players"]:
                        if count[p["side"]]==1:
                            players.append(player_row(stem,rid,e,p))
                    event=dict(video_stem=stem,rally_id=rid,source_id=tag,split=r["split"],
                        event_id=f"{stem}_f{f:05d}",candidate_frame=f,source_frame=start+f,
                        candidate_timestamp=round(f/30,6),player_id=e["side"] if trusted else "",
                        event_eligibility="eligible" if trusted else "not_eligible",
                        classification_eligibility="pending",classification_reject_reason="unreviewed",
                        stroke_class="",model_id="native04_flight_wrist_v1",review_note=notes(e),
                        break_after=e.get("break_after",""),serve_hint=e["serve_motion"],
                        proposal=e.get("proposal","velocity"),
                        candidate_score=e["score"],evidence_source="two_sided_flight"
                        +("|wrist_proximity" if e["side"] else "")+("|audio" if e["residual_ms"] is not None else ""))
                    events.append(event)
                    all_events.append(dict(**event,review_status="pending",role_hint=e["side"],
                        quality=e["quality"],turn_deg=e["turn_deg"],wrist_ratio=e["gap"],
                        point_source=e["point_source"],event_x=e["x"],event_y=e["y"],
                        audio_lag_ms=e["lag_ms"],lag_estimated=int(e["lag_estimated"]),
                        audio_residual_ms=e["residual_ms"],contact_estimate=e["state"],
                        estimate_basis=e["basis"],suggestion=e["suggestion"],chain=e["chain"]))
                    display.append(dict(f=f,side=e["side"] if trusted else "",q=e["quality"],note=notes(e),
                                        type=e["suggestion"],state=e["state"],basis=e["basis"],
                                        audio=e["residual_ms"],chain=e["chain"]))
                clips.append(dict(r,output_path=str(base/r["path"])))
                counts=Counter(e["quality"] for e in items)
                totals=dict(source_id=tag,split=r["split"],video_stem=stem,rally_id=rid,
                    frames=len(tracks),visible=sum(bool(x) for x in samples),events=len(items),
                    multi=counts["multi"],visual=counts["visual"],review=counts["review"],
                    triples=sum(e["chain"]>=3 for e in items),fives=sum(e["chain"]>=5 for e in items),
                    longest=max([0]+[e["chain"] for e in items if e["quality"]!="review"]),
                    shot_hints=sum(bool(e["suggestion"]) for e in items))
                summaries.append(totals)
                viewer.append(dict(name=stem,split=r["split"],start=start,video="../"+r["path"],
                                   samples=samples,events=display,n=totals["visible"],longest=totals["longest"]))
        write_rows(work/"rallies.csv",clips)
        if players:
            write_rows(ann/"player_tracks.csv",players)
        save(work/"webui_report.json",dict(native04_provisional=True,run_id=tag,
             run_dir=str(work),biomechanics=dict(events=events),players=[]))
    write_rows(out/"events.csv",all_events)
    write_rows(out/"coverage.csv",summaries)
    keys="frames visible events multi visual review triples fives shot_hints".split()
    totals={k:sum(r[k] for r in summaries) for k in keys}
    stats=dict(segments=len(segments),**totals,contact_estimates=sum(bool(e["contact_estimate"]) for e in all_events),
        provisional=True,by_source={t:{k:sum(r[k] for r in summaries if r["source_id"]==t) for k in keys}
                                    for t in groups},scripts={f:digest(Path(__file__).with_name(f)) for f in
                                    ("native4_track.py","native4_contacts.py","native4_package.py")})
    save(out/"summary.json",stats)
    template=Path(__file__).with_name("native4_review.html").read_text(encoding="utf-8")
    html=template.replace("__DATA__",json.dumps(viewer,ensure_ascii=False,separators=(",",":")).replace("</","<\\/"))
    (out/"index.html").write_text(html,encoding="utf-8")
    home=base/"index.html"
    if home.is_file():
        original=home.read_text(encoding="utf-8")
        anchor='<a href="segments.csv">'
        if 'href="provisional/index.html"' not in original and anchor in original:
            home.write_text(original.replace(anchor,'<a href="provisional/index.html">球轨迹与击球复核</a>'+anchor,1),
                            encoding="utf-8")
    print(stats)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base",type=Path)
    package(parser.parse_args().base)
