"""Offline Native04 contact review for low stances, soft turns and interrupted tracks."""
from collections import defaultdict, Counter
from pathlib import Path
import argparse
import json
import math

import cv2
import numpy as np

from scripts.build_native4 import digest, read_rows, save, pose_model
from scripts.native4_contacts import point, audio_map


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def probe_frames(tracks, peaks, occupied):
    """A gap triggers inspection at an observed endpoint, never a synthetic contact."""
    pts = list(map(point, tracks))
    options = []
    height = int(tracks[0]["height"])
    for i in range(5,len(pts)-6):
        p = pts[i]
        if not p or not (190 < p[0] < 1090 and .23*height < p[1] < .695*height):
            continue
        if any(abs(i-f)<7 for f in occupied):
            continue
        lag = min((t-i for t in peaks), key=abs, default=100.)
        before = [q for q in pts[i-5:i] if q]
        after = [q for q in pts[i+1:i+6] if q]
        if len(before)<3:
            continue
        incoming = p[1]-before[0][1]
        drop = incoming >= 14 and abs(lag)<=3 and (
            not any(pts[i+1:i+4]) or any(q and math.dist(q,p)>160 for q in pts[i+1:i+4]))
        turn = (len(after)>=3 and incoming>=11 and p[1]-after[-1][1]>=11
                and all(q is None or q[1]<=p[1]+1 for q in pts[i-2:i+3])
                and all(math.dist(q,p)<=110 for q in before+after))
        if not (turn or drop):
            continue
        change = incoming + (p[1]-after[-1][1] if turn else 0)
        score = min(120,change)+16*(abs(lag)<=2)-min(abs(lag),5)*3
        options.append(dict(frame=i,x=p[0],y=p[1],cue="soft_turn" if turn else "gap",
                            score=round(score,2),audio_ms=round(lag*1000/30) if abs(lag)<=3 else None))
    found = []
    for e in sorted(options,key=lambda e:-e["score"]):
        if all(abs(e["frame"]-a["frame"])>=7 for a in found):
            found.append(e)
    return sorted(found,key=lambda e:e["frame"])


def plan(base):
    old = base/"provisional"
    exp = base/"validated_experiments"
    peaks = audio_map(base)
    used = defaultdict(set)
    for row in read_rows(exp/"recovered_candidates.csv"):
        used[row["video_stem"]].add(int(row["frame"]))
    for seg in read_rows(base/"segments.csv"):
        stem = Path(seg["path"]).stem
        track = old/"tracks"/(stem+".csv")
        tracks = read_rows(track)
        regular = [e for folder in ("evidence","extra")
                   for e in read_json(old/folder/(stem+".json"))["events"]]
        pending = []
        for e in read_json(exp/"recovery"/(stem+".json"))["events"]:
            if e["frame"] not in used[stem] and not any(p["side"]=="far" for p in e["players"]):
                pending.append(dict(frame=e["frame"],x=e["x"],y=e["y"],cue="far_retry",
                                    audio_ms=e["audio_ms"]))
        occupied = used[stem] | {e["frame"] for e in regular+pending}
        pending += probe_frames(tracks,peaks[stem],occupied)
        for e in regular:
            if (e["point_source"]=="observed" and not e["serve_motion"] and
                    not any(p["side"]=="far" for p in e["players"]) and
                    e["y"]<.64*int(tracks[0]["height"]) and not any(
                        math.dist((x,y),(e["x"],e["y"]))<.5*(p["box"][3]-p["box"][1])
                        for p in e["players"] for x,y,s in p["keypoints"][9:11] if s>.4)):
                pending.append(dict(frame=e["frame"],x=e["x"],y=e["y"],cue="far_existing",
                                    audio_ms=e["audio_ms"]))
        yield seg, sorted(pending,key=lambda e:e["frame"]), digest(track)


def zoom(model,im,x):
    """Re-detect around the shuttle, keeping both players for ownership checks."""
    h,w = im.shape[:2]
    left = min(w-724,max(0,int(x)-362))
    top = 65 if h==720 else 165
    roi = im[top:h-25,left:left+724]
    boxes = []
    for box in model.det_model(roi):
        x1,y1,x2,y2 = box
        if 58<y2-y1<.57*h and 18<x2-x1<.34*w and 185<left+(x1+x2)/2<w-185:
            boxes.append(box)
    if not boxes:
        return []
    kps,scores = model.pose_model(roi,bboxes=np.array(boxes))
    people = []
    for box,kp,conf in zip(boxes,kps,scores):
        if not np.isfinite(kp).all() or not np.isfinite(conf).all() or (conf>.4).sum()<10:
            continue
        feet = [kp[j,1]+top for j in (15,16) if conf[j]>=.4]
        if not feet:
            continue
        floor = max(feet)
        net = 431 if h==720 else round(h*.687)
        if floor < (265 if h==720 else 387) or abs(floor-net)<7:
            continue
        side = "far" if floor<net else "near"
        if side=="near" and box[3]-box[1]<h*.16:
            continue
        people.append(dict(side=side,box=[round(float(v)+offset,1) for v,offset in
                                          zip(box,(left,top,left,top))],
                           keypoints=[[round(float(a)+left,2),round(float(b)+top,2),round(float(c),3)]
                                      for (a,b),c in zip(kp,conf)]))
    return people


def process(base):
    folder = base/"contact_v2"/"probes"
    folder.mkdir(parents=True,exist_ok=True)
    cv2.setNumThreads(1)
    model = pose_model()
    stamp = dict(version=1,det=digest(Path(model.det_model.onnx_model)),
                 pose=digest(Path(model.pose_model.onnx_model)))
    quality = {r["source_id"]+"_"+r["rally_id"]:r["sha256"] for r in read_rows(base/"qc.csv")}
    counts = Counter()
    for i,(seg,targets,sha) in enumerate(plan(base),1):
        path = base/seg["path"]
        filename = folder/(path.stem+".json")
        trace = dict(**stamp,clip=quality[path.stem],track=sha,targets=targets)
        if filename.exists() and read_json(filename)["trace"]==trace:
            continue
        if targets and digest(path)!=quality[path.stem]:
            raise ValueError(f"Source clip changed: {path}")
        observed = []
        if targets:
            cap = cv2.VideoCapture(str(path),cv2.CAP_FFMPEG,[cv2.CAP_PROP_N_THREADS,2])
            try:
                cursor = 0
                for e in targets:
                    while cursor<e["frame"]:
                        if not cap.grab():
                            raise EOFError(path)
                        cursor += 1
                    ok,im = cap.read()
                    if not ok or cursor!=e["frame"]:
                        raise EOFError(path)
                    cursor += 1
                    observed.append(dict(e,players=zoom(model,im,e["x"])))
                    counts[e["cue"]] += 1
            finally:
                cap.release()
        temp = filename.with_suffix(".part")
        save(temp,dict(trace=trace,events=observed))
        temp.replace(filename)
        if i%25==0 or i==1:
            print(i,dict(counts),flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base",type=Path,default=Path("runs/native4_v1"))
    process(parser.parse_args().base)
