"""Supplement the Native04 review queue with audio-aligned changes in image velocity."""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import math
import json

from scripts.build_native4 import read_rows, write_rows, digest, save, pose_model
from scripts.native4_contacts import audio_map, point, evidence
from scripts.native4_package import wrists


def candidates(rows, existing, peaks):
    points = [point(row) for row in rows]
    options = []
    for peak in peaks:
        for i in range(round(peak)-2,round(peak)+3):
            if i<5 or i+5>=len(points) or abs(i-peak)>2 or any(abs(i-j)<7 for j in existing):
                continue
            p = points[i]
            if not p or p[1]<80:
                continue
            groups = [[(d,points[i+d*k]) for d in range(1,6) if points[i+d*k]] for k in (-1,1)]
            if any(len(g)<3 or g[0][0]>2 or g[-1][0]<4 for g in groups):
                continue
            velocities = []
            for group in groups:
                t,q = group[-1]
                dx,dy = (q[0]-p[0])/t,(q[1]-p[1])/t
                speed = math.hypot(dx,dy)
                errors = [math.hypot(p[0]+d*dx-x,p[1]+d*dy-y) for d,(x,y) in group]
                if not 3 <= speed < 110 or sorted(errors)[-2] > max(16,1.45*speed):
                    break
                velocities.append((dx,dy,speed))
            if len(velocities)!=2:
                continue
            (x,y,v),(u,w,s) = velocities
            delta = math.hypot(x+u,y+w)
            angle = math.degrees(math.acos(max(-1,min(1,-(x*u+y*w)/(v*s)))))
            # A smash can accelerate in nearly the same screen direction.
            if delta<13 or (angle<50 and not (s>=1.75*v and s-v>=16)):
                continue
            if y+w>0 and abs(x+u)<8 and s-v<16:
                continue
            score = min(delta/42,1.5)+min(angle/100,1)+min(max(s-v,0)/30,1)-.3*abs(i-peak)
            options.append(dict(frame=i,x=p[0],y=p[1],turn_deg=round(angle,1),
                                in_px=round(v,1),out_px=round(s,1),delta_px=round(delta,1),
                                audio_ms=round((peak-i)*1000/30),score=round(score,3)))
    keep = []
    for event in sorted(options,key=lambda e:-e["score"]):
        if all(abs(event["frame"]-r["frame"])>=7 for r in keep):
            keep.append(event)
    return sorted(keep,key=lambda e:e["frame"])


def run(base):
    out = base/"provisional"
    dest = base/"validated_experiments/recovery"
    dest.mkdir(exist_ok=True,parents=True)
    peaks = audio_map(base)
    previous = defaultdict(list)
    for e in read_rows(out/"events.csv"):
        previous[e["video_stem"]].append(int(e["candidate_frame"]))
    model = pose_model()
    results = []
    for i,r in enumerate(read_rows(base/"segments.csv"),1):
        name = Path(r["path"]).stem
        track = out/"tracks"/(name+".csv")
        target = dest/(name+".json")
        trace = dict(track=digest(track),audio=peaks[name],excluded=previous[name],version=1)
        if target.exists():
            stored = json.loads(target.read_text(encoding="utf-8"))
            if stored["trace"] != trace:
                raise ValueError(f"Stale recovery source {name}")
            found = stored["events"]
        else:
            found = candidates(read_rows(track),previous[name],peaks[name])
            evidence(base/r["path"],found,model)
            save(target,dict(trace=trace,events=found))
        for e in found:
            side,gap,reason = wrists(e)
            if not side or reason or gap>.55:
                continue
            results.append(dict(video_stem=name,rally_id=r["rally_id"],source_id=r["source_id"],
                                frame=e["frame"],side=side,wrist_ratio=round(gap,3),
                                audio_ms=e["audio_ms"],turn_deg=e["turn_deg"],in_px=e["in_px"],
                                out_px=e["out_px"],status="review"))
        if i%50==0:
            print(i,len(results),flush=True)
    if results:
        write_rows(dest.parent/"recovered_candidates.csv",results)
    print(Counter(x["source_id"] for x in results))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base",type=Path,default=Path("runs/native4_v1"))
    run(parser.parse_args().base)
