"""Build an isolated review run. Never replace confirmed labels with model hints."""
import argparse
import json
import math
from collections import Counter
from pathlib import Path
import shutil

import numpy as np
from threadpoolctl import threadpool_limits

from scripts.build_native4 import digest, read_rows, write_rows, save
from scripts.native4_package import wrists, player_row
from scripts.native4_zoom import read_json, point
from badminton_data_process.tactics.contact_context import estimate
from scripts.native4_context import extend, return_position, train
from scripts.native4_strokes import ankle_proxy, features, predict, transform

REASONS = {"gap":"声峰附近球路中断或跳变，复核遮挡前后",
           "far_existing":"原候选缺少远端姿态，局部放大后检出",
           "far_retry":"声峰与球速突变吻合，局部放大后检出远端",
           "soft_turn":"球路出现短距离向上折返，复核轻拨或挡网"}


def candidate(probe):
    side,gap,reason = wrists(probe)
    if side and probe["cue"]=="soft_turn":
        # Perspective can reverse the ranking by absolute vs body-normalized distance.
        distances = [(math.hypot(x-probe["x"],y-probe["y"]),p["side"])
                     for p in probe["players"] for x,y,c in p["keypoints"][9:11] if c>=.4]
        if distances and min(distances)[1]!=side:
            return dict(proposal="zoom_contact",cue="soft_turn",role_hint="",
                        review_note="轻拨待核。球腕像素距离与按身高归一化的判断冲突，击球方未知。",
                        wrist_ratio=round(gap,3),audio_residual_ms=probe["audio_ms"])
    if probe["cue"]=="gap" and probe["audio_ms"] is not None and reason in (
            "两位球员的手腕距离接近","另一侧手腕缺失且距离偏大"):
        return dict(proposal="zoom_contact",cue="gap",role_hint="",
                    review_note=f"遮挡待核，击球方未知。{reason}，声峰相差 {probe['audio_ms']:+d} ms。"
                                "请前后逐帧核实，不按击球顺序补人。",
                    wrist_ratio=round(gap,3),audio_residual_ms=probe["audio_ms"])
    if not side or reason or gap>.55:
        return None
    if probe["cue"].startswith("far_") and side!="far":
        return None
    if probe["cue"]=="gap" and probe["audio_ms"] is None:
        return None
    who = "近端" if side=="near" else "远端"
    lag = "" if probe["audio_ms"] is None else f"，声峰相差 {probe['audio_ms']:+d} ms"
    note = f"{REASONS[probe['cue']]}。{who}待核，球腕距离为人体框高的 {gap:.2f} 倍{lag}。"
    return dict(proposal="zoom_contact",cue=probe["cue"],role_hint=side,review_note=note,
                wrist_ratio=round(gap,3),audio_residual_ms=probe["audio_ms"])


def continues(probe,tracks):
    if probe["cue"]!="gap":
        return True
    f = probe["frame"]
    distances = [math.dist((probe["x"],probe["y"]),p) for r in tracks[f+1:f+16] if (p:=point(r))]
    return len(distances)>=3 and max(distances)>=40


def contrast_reason(label,height,depth):
    if label not in ("平抽","扑球"):
        return ""
    if height is None:
        return "同帧触球高度待核"
    if label=="平抽" and not -.55<=height<=.85:
        return "触球高度与平抽提示不符，复核是否下压或起球"
    if label=="扑球" and (height<.15 or depth>.48):
        return "站位或触球高度与网前扑球提示不符"
    return ""


def in_view(person, matrix):
    """Remove sideline staff from the far crop with a padded screen-space court mask."""
    if person["side"]!="far":
        return True
    x1,_,x2,y2 = person["box"]
    x,y,w = matrix @ np.array([(x1+x2)/2,y2,1.])
    return abs(w)>1e-6 and abs(x/w)<=1.28


def merge(report,seg,probes,players,matrix):
    rows = report["biomechanics"]["events"]
    stem = Path(seg["path"]).stem
    indexed = {int(r["candidate_frame"]):r for r in rows if r["video_stem"]==stem}
    for probe in probes:
        probe = dict(probe,players=[p for p in probe["players"] if in_view(p,matrix)])
        f = probe["frame"]
        proposal = candidate(probe)
        if not proposal:
            continue
        if probe["cue"]=="far_existing":
            row = indexed[f]
            if row["event_eligibility"]=="eligible" or row.get("stroke_class") or row["player_id"]:
                continue
            row["original_note"] = row["review_note"]
            row.update(proposal)
        else:
            if any(abs(f-j)<7 for j in indexed):
                continue
            row = dict(video_stem=stem, rally_id=seg["rally_id"],source_id=seg["source_id"],
                       split=seg["split"],event_id=f"{stem}_f{f:05d}",candidate_frame=f,
                       candidate_timestamp=round(f/30,6),source_frame=int(seg["start_frame"])+f,
                       player_id="",event_eligibility="not_eligible",classification_eligibility="pending",
                       classification_reject_reason="unreviewed",stroke_class="",review_status="pending",
                       **proposal)
            rows.append(row)
            indexed[f] = row
        for p in probe["players"]:
            if sum(q["side"]==p["side"] for q in probe["players"])==1:
                key = stem,str(f),p["side"]
                if key not in players:
                    players[key] = dict(player_row(stem,seg["rally_id"],probe,p),pose_model="rtmpose_m_zoom_pseudo")
        yield dict(video_stem=stem,frame=f,**proposal)


def vectors(rows,players,matrix,fps):
    feet = {key:ankle_proxy(row) for key,row in players.items()}
    def at(e,side):
        return feet.get((e["video_stem"],str(e["candidate_frame"]),side))
    prior = None
    for i,(a,b) in enumerate(zip(rows,rows[1:])):
        if (a["video_stem"]!=b["video_stem"] or a["rally_id"]!=b["rally_id"]
                or a.get("break_after") or {a["player_id"],b["player_id"]}!={"near","far"}
                or any(r["event_eligibility"]!="eligible" or r.get("serve_hint") for r in (a,b))):
            prior = None
            continue
        start = at(a,a["player_id"])
        receive = at(b,b["player_id"])
        dt = (int(b["candidate_frame"])-int(a["candidate_frame"]))/fps
        x = features(matrix,[start,at(a,b["player_id"]),receive],dt)
        if x:
            recovery = return_position(matrix,[start,at(b,a["player_id"])])
            yield a,b,extend(x,prior,recovery),int(rows[i-1]["candidate_frame"]) if prior else None
        prior = x


def package(base,model,threshold):
    dest = base/"contact_v2"
    source = base/"validated_experiments"
    extra,items = [],[]
    segments = read_rows(base/"segments.csv")
    summary = {}
    for meta in read_rows(base/"sources.csv"):
        tag = meta["source_id"]
        root = source/tag
        work = dest/tag
        (work/"annotations").mkdir(exist_ok=True,parents=True)
        report = read_json(root/"webui_report.json")
        report.update(run_dir=str(work.resolve()),stroke_hint_version="context_v2",min_score=threshold)
        rows = report["biomechanics"]["events"]
        for row in rows:
            row.pop("stroke_hint",None)
        players = {(r["video_stem"],r["frame_id"],r["player_id"]):r
                   for r in read_rows(root/"annotations/player_tracks.csv")}
        info = read_rows(root/"annotations/shuttle_tracks.csv")[0]
        scale = np.array([float(info["width"])/800,float(info["height"])/450])
        matrix = transform(np.asarray(json.loads(meta["corners_800x450_seed"]))*scale)
        balls = {}
        for seg in segments:
            if seg["source_id"]!=tag:
                continue
            stem = Path(seg["path"]).stem
            probe = read_json(dest/"probes"/(stem+".json"))
            path = base/"provisional/tracks"/(stem+".csv")
            if probe["trace"]["track"]!=digest(path):
                raise ValueError(f"Track changed: {stem}")
            tracks = read_rows(path)
            balls.update({(stem,t["frame_id"]):point(t) for t in tracks})
            probes = [e for e in probe["events"] if continues(e,tracks)]
            extra.extend(merge(report,seg,probes,players,matrix))
        rows.sort(key=lambda e:(e["video_stem"],int(e["candidate_frame"])))
        for rel in ("rallies.csv","annotations/shuttle_tracks.csv"):
            shutil.copyfile(root/rel,work/rel)
        write_rows(work/"annotations/player_tracks.csv",list(players.values()))
        pairs = list(vectors(rows,players,matrix,float(meta["fps"])))
        if not pairs:
            raise ValueError(f"No usable pairs in {tag}")
        names,scores,_ = predict(model,np.asarray([x for a,b,x,p in pairs]))
        counts = Counter()
        for (a,b,x,p),labels,values in zip(pairs,names,scores):
            ok = values[0]>=threshold and values[0]-values[1]>=.15
            rare = any(k in {"平抽","扑球"} and v>=.20 for k,v in zip(labels,values))
            pos = a["video_stem"],str(a["candidate_frame"]),a["player_id"]
            obs = estimate(players[pos],balls.get(pos[:2])) if balls.get(pos[:2]) else None
            height = round(obs.height,3) if obs else None
            conflict = contrast_reason(labels[0],height,x[2])
            ok = ok and not conflict
            record = dict(event_id=a["event_id"],video_stem=a["video_stem"],side=a["player_id"],
                          frame=int(a["candidate_frame"]),reply_frame=int(b["candidate_frame"]),
                          previous_frame=p,top=str(labels[0]),second=str(labels[1]),
                          score=round(float(values[0]),5),second_score=round(float(values[1]),5),
                          return_observed=bool(x[37]),suggestion=str(labels[0]) if ok else "",
                          rare_review=bool(rare),height=height,conflict=conflict,status="pending")
            items.append(record)
            if a.get("stroke_class") or a["classification_eligibility"]!="pending":
                raise ValueError("Expected unconfirmed event")
            if ok:
                a["stroke_hint"] = record
                counts[record["top"]] += 1
            if rare:
                a["contrast_hint"] = record
        summary[tag] = dict(pairs=len(pairs),suggested=sum(counts.values()),classes=counts,
                            contrast=sum("contrast_hint" in e for e in rows),
                            zoom=Counter(r["cue"] for r in rows if r.get("proposal")=="zoom_contact"))
        save(work/"webui_report.json",report)
    write_rows(dest/"context_predictions.csv",items)
    write_rows(dest/"contact_candidates.csv",extra)
    save(dest/"summary.json",summary)
    print(summary,flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path("runs/low_angle_eval/public/ShuttleSet/set"))
    parser.add_argument("--base",type=Path,default=Path("runs/native4_v1"))
    args = parser.parse_args()
    dest = args.base/"contact_v2"
    with threadpool_limits(4):
        model = train(args.root,dest)
        package(args.base,model,read_json(dest/"context_metrics.json")["threshold"])
