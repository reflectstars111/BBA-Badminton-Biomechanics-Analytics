"""Native04 retrospective exchange hypotheses. Original events and eligibility stay unchanged."""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import json
import shutil

import joblib
import numpy as np
from threadpoolctl import threadpool_limits

from scripts.build_native4 import digest, read_rows, write_rows, save
from scripts.native4_context_report import vectors, contrast_reason
from scripts.native4_contacts import point
from scripts.native4_package import player_row, flight_break
from scripts.native4_strokes import transform, predict
from scripts.native4_zoom import read_json
from badminton_data_process.tactics.contact_context import estimate
from badminton_data_process.tactics.initiative import assess


def proposed(event, raw, ball):
    if not ball:
        return "", "同帧球点缺失或低分"
    if event.get("serve_hint"):
        return "", "发球边界"
    if event["event_eligibility"]=="eligible" and event["player_id"] in ("near","far"):
        return event["player_id"], "原候选"
    role = event.get("role_hint")
    if event.get("proposal")=="zoom_contact":
        if event.get("cue")=="gap":
            return "", "遮挡断轨"
        if role:
            return role,"局部复检"
    if event.get("proposal")=="audio_velocity" and role:
        return role,"音画补查"
    if (raw and "连续同侧" in raw["review_note"] and raw["point_source"]=="observed"
            and raw["role_hint"] and (raw["audio_residual_ms"] or float(raw["candidate_score"])>=.70)):
        return raw["role_hint"],"同侧冲突待核"
    return "", "触球或击球方待核"


def barrier(a,b,tracks):
    if not a["side"] or not b["side"]:
        return "触球或击球方待核"
    if a["side"]==b["side"]:
        return "连续同侧"
    if b["frame"]-a["frame"]<7:
        return "间隔过短"
    return flight_break(tracks,a["frame"],b["frame"])


def project(rows,tracks,original,players):
    # The derived rows are local inputs to the feature extractor, never report events.
    local = []
    for event in rows:
        stem,f = event["video_stem"],event["candidate_frame"]
        if (tracks[f]["video_stem"]!=stem or int(tracks[f]["frame_id"])!=f or
                int(tracks[f]["source_frame"])!=event["source_frame"]):
            raise ValueError(f"Misaligned frame {stem} {f}")
        p = point(tracks[f])
        side,source = proposed(event,original.get((stem,f)),p)
        pose = players.get((stem,str(f),side))
        obs = estimate(pose,p) if side and pose else None
        if side and source!="原候选" and obs is None:
            side,source = "","补查缺少可靠触球姿态"
        state = assess(obs,"")
        event["exchange"] = dict(frame=f,side=side,source=source,level=state.level,
                                 reason=state.reason,height=round(obs.height,3) if obs else None,
                                 stop="片段结束",next_frame=None)
    for i,event in enumerate(rows):
        a = event["exchange"]
        if i+1<len(rows):
            b = rows[i+1]["exchange"]
            a.update(stop=barrier(a,b,tracks),next_frame=b["frame"])
        local.append(dict(event,player_id=a["side"],break_after=a["stop"],
                          event_eligibility="eligible" if a["side"] else "not_eligible"))
    return local


def counts(groups, baseline):
    lengths = []
    for rows in groups:
        n = 0
        for e in rows:
            step = e["exchange"]
            valid = step["side"] and (not baseline or step["source"]=="原候选")
            if valid:
                n += 1
            if not valid or step["stop"]:
                if n:
                    lengths.append(n)
                n = 0
    return dict(longest=max(lengths,default=0),segments_ge3=sum(n>=3 for n in lengths),
                windows={str(k):sum(max(0,n-k+1) for n in lengths) for k in (2,3,5,7)})


def build(base):
    src = base/"contact_v2"
    dest = base/"rally_v3"
    dest.mkdir(exist_ok=True,parents=True)
    cfg = read_json(src/"context_metrics.json")
    if digest(src/"context.joblib")!=cfg["weights"]:
        raise ValueError("Changed local context model")
    model = joblib.load(src/"context.joblib")
    original = {(r["video_stem"],int(r["candidate_frame"])):r for r in read_rows(base/"provisional/events.csv")}
    all_groups, log, stats = [],[],{}
    for meta in read_rows(base/"sources.csv"):
        tag = meta["source_id"]
        root,work = src/tag,dest/tag
        (work/"annotations").mkdir(exist_ok=True,parents=True)
        report = read_json(root/"webui_report.json")
        report.update(run_dir=str(work.resolve()),exchange_version="native04_v3")
        players = {(r["video_stem"],r["frame_id"],r["player_id"]):r
                   for r in read_rows(root/"annotations/player_tracks.csv")}
        by = defaultdict(list)
        for event in report["biomechanics"]["events"]:
            by[event["video_stem"]].append(event)
        local = []
        for stem,rows in by.items():
            rows.sort(key=lambda r:r["candidate_frame"])
            if len(set(e["candidate_frame"] for e in rows))!=len(rows):
                raise ValueError(f"Duplicate contact {stem}")
            path = base/"provisional/tracks"/(stem+".csv")
            packet = read_json(base/"validated_experiments/recovery"/(stem+".json"))
            if packet["trace"]["track"]!=digest(path):
                raise ValueError(f"Stale evidence {stem}")
            tracks = read_rows(path)
            audio_frames = {e["candidate_frame"] for e in rows if e["proposal"]=="audio_velocity"}
            for probe in packet["events"]:
                f = probe["frame"]
                if f not in audio_frames:
                    continue
                sides = Counter(p["side"] for p in probe["players"])
                for p in probe["players"]:
                    if sides[p["side"]]==1:
                        players.setdefault((stem,str(f),p["side"]),player_row(stem,rows[0]["rally_id"],probe,p))
            local.extend(project(rows,tracks,original,players))
        scale = np.array([float(tracks[0]["width"])/800,float(tracks[0]["height"])/450])
        matrix = transform(np.asarray(json.loads(meta["corners_800x450_seed"]))*scale)
        pairs = list(vectors(local,players,matrix,float(meta["fps"])))
        names,scores,_ = predict(model,np.array([v for _,_,v,_ in pairs]))
        for (a,b,x,prev),labels,values in zip(pairs,names,scores):
            info = a["exchange"]
            if info["stop"] or info["next_frame"]!=b["candidate_frame"]:
                raise ValueError("Invalid exchange")
            label = str(labels[0])
            reason = contrast_reason(label,info["height"],x[2])
            if info["level"] in ("被动","半被动") and label in ("杀球","扑球"):
                reason = "下压球种与低点触球冲突"
            ok = values[0]>=cfg["threshold"] and values[0]-values[1]>=.15 and not reason
            info.update(previous_frame=prev,top=label,score=round(float(values[0]),5),
                        shot=label if ok else "",conflict=reason)
        for rows in by.values():
            for e in rows:
                info = e["exchange"]
                log.append(dict(stem=e["video_stem"],source_frame=e["source_frame"],
                                **{k:info.get(k) for k in ("frame","side","source","level","next_frame",
                                   "stop","previous_frame","shot","top","score","conflict")}))
        for rel in ("rallies.csv","annotations/shuttle_tracks.csv"):
            shutil.copyfile(root/rel,work/rel)
        write_rows(work/"annotations/player_tracks.csv",list(players.values()))
        save(work/"webui_report.json",report)
        stats[tag]=dict(input_sha256=digest(root/"webui_report.json"),baseline=counts(by.values(),True),
                        review=counts(by.values(),False))
        all_groups.extend(by.values())
    stats.update(baseline=counts(all_groups,True),review=counts(all_groups,False),
                 model=cfg["weights"],threshold=cfg["threshold"])
    write_rows(dest/"exchange_steps.csv",log)
    save(dest/"coverage.json",stats)
    print(stats["baseline"],stats["review"],flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base",type=Path,default=Path("runs/native4_v1"))
    with threadpool_limits(4):
        build(parser.parse_args().base)
