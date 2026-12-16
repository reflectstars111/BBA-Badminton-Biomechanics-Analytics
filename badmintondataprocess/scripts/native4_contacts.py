"""Native04 candidate events. Read only observed shuttle points and keep all proposed labels provisional."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import json
import math

import cv2
import numpy as np

from scripts.build_native4 import read_rows, save, digest


def point(row):
    if str(row["visibility"])!="1" or int(row["is_interpolated"]) or float(row["confidence"])<.3:
        return None
    x,y=float(row["x"]),float(row["y"])
    if 0<=x<float(row["width"]) and 0<=y<float(row["height"]):
        return x,y


def velocities(pts,i,direction):
    """Local velocity and position fit on one side, relative to frame i."""
    samples=[]
    for k in range(1,7):
        j=i+direction*k
        if 0<=j<len(pts) and pts[j] is not None:
            samples.append((j-i,*pts[j]))
    if len(samples)<3 or abs(samples[0][0])>3:
        return None
    samples=samples[:4]
    t,x,y=zip(*samples)
    m=len(t)
    d=m*sum(a*a for a in t)-sum(t)**2
    def fit(vals):
        slope=(m*sum(a*b for a,b in zip(t,vals))-sum(t)*sum(vals))/d
        intercept=(sum(vals)-sum(t)*slope)/m
        return slope,intercept
    vx,x0=fit(x)
    vy,y0=fit(y)
    error=max(math.hypot(a*vx+x0-b,a*vy+y0-c) for a,b,c in samples)
    if error>14 or math.hypot(vx,vy)>140:
        return None
    return vx,vy,x0,y0,error


def proposals(rows,audio):
    pts=[point(r) for r in rows]
    candidates=[]
    for i in range(4,len(rows)-5):
        left=velocities(pts,i,-1)
        right=velocities(pts,i,1)
        if left is None or right is None:
            continue
        vx,vy,x1,y1,e1=left
        ux,uy,x2,y2,e2=right
        v,w=math.hypot(vx,vy),math.hypot(ux,uy)
        dv=math.hypot(vx-ux,vy-uy)
        gap=math.hypot(x1-x2,y1-y2)
        if w<3 or dv<6 or gap>min(70,14+.78*dv):
            continue
        serve=v<3 and w>7 and uy<0
        if not serve and (v<3 or (uy-vy>0 and abs(vx-ux)<6)):
            continue
        # A freely flying trajectory normally curves downwards. Reject smooth apices.
        angle=math.degrees(math.acos(max(-1,min(1,(vx*ux+vy*uy)/max(.01,v*w)))))
        peak=min(audio,key=lambda s:abs(s-i),default=None)
        ms=round((peak-i)*1000/30) if peak is not None and abs(peak-i)<=3.05 else None
        if not serve and (angle<26 or (angle<45 and dv<10)):
            continue
        x,y=pts[i] or ((x1+x2)/2,(y1+y2)/2)
        dist=math.hypot(x-(x1+x2)/2,y-(y1+y2)/2)
        if not (0<x<float(rows[i]["width"]) and 0<y<float(rows[i]["height"])) or dist>max(20,.55*dv):
            continue
        score=(min(1,dv/25)+min(1,angle/115)+.38*(ms is not None)
               +.45*serve - gap/(14+dv) - (e1+e2)/30 - dist/(20+dv))
        if score<.46 and not serve:
            continue
        candidates.append(dict(frame=i,x=round(x,2),y=round(y,2),
                 point_source="observed" if pts[i] else "flight_estimate",
                 turn_deg=round(angle,1),delta_px=round(dv,1),audio_ms=ms,
                 serve_motion=serve,score=round(score,3)))
    keep=[]
    for r in sorted(candidates,key=lambda a:-a["score"]):
        if all(abs(r["frame"]-s["frame"])>=7 for s in keep):
            keep.append(r)
    return sorted(keep,key=lambda a:a["frame"])


def audio_map(base):
    mapping=defaultdict(list)
    for r in read_rows(base/"audio.csv"):
        mapping[r["source_id"]+"_"+r["rally_id"]].append(float(r["clip_time_s"])*30)
    return mapping

def observations(model,image):
    """Restrict participants to the court. Keep role ambiguity explicit."""
    boxes=model.det_model(image)
    h,w=image.shape[:2]
    possible=[]
    for box in boxes:
        x1,y1,x2,y2=box
        cx=(x1+x2)/(2*w)
        if (.16<cx<.84 and .132<(y2-y1)/h<.60 and .012<(x2-x1)/w<.36 and .34<y2/h<1):
            possible.append(box)
    if not possible:
        return []
    points,scores=model.pose_model(image,bboxes=np.array(possible))
    people=[]
    for box,pts,conf in zip(possible,points,scores):
        if not np.isfinite(pts).all() or not np.isfinite(conf).all() or np.sum(conf>.37)<9:
            continue
        feet=[float(pts[i,1]) for i in [15,16] if conf[i]>.42]
        base=max(feet) if feet else float(box[3])-4
        net=431 if h==720 else round(h*.687)
        # Camera templates validated for screen-space gating only.
        if base < (268 if h==720 else 391) or abs(base-net)<7:
            continue
        side="near" if base>net else "far"
        if side=="near" and (box[3]-box[1])<h*.18:
            continue
        keypoints=[[round(float(x),2),round(float(y),2),round(float(s),3)] for (x,y),s in zip(pts,conf)]
        people.append(dict(side=side,box=[round(float(v),1) for v in box[:4]],keypoints=keypoints))
    return people


def evidence(path,events,model):
    if not events:
        return
    cap=cv2.VideoCapture(str(path),cv2.CAP_FFMPEG,[cv2.CAP_PROP_N_THREADS,2])
    i=0
    try:
        for e in events:
            while i<e["frame"]:
                if not cap.grab():
                    raise EOFError(path)
                i+=1
            ok,image=cap.read()
            if not ok:
                raise EOFError(path)
            i+=1
            e["players"]=observations(model,image)
    finally:
        cap.release()


def process(base,wait,device):
    import time
    from scripts.build_native4 import pose_model
    cv2.setNumThreads(1)
    if device=="cpu":
        from rtmlib import Body
        model=Body(device="cpu",mode="balanced")
    else:
        model=pose_model()
    out=base/"provisional"
    dest=out/"evidence"
    dest.mkdir(parents=True,exist_ok=True)
    stamp=dict(detector=digest(Path(model.det_model.onnx_model)),
               pose=digest(Path(model.pose_model.onnx_model)),version="native4_event_1",
               audio=digest(base/"audio.csv"))
    config=out/"pose.json"
    if config.exists() and json.loads(config.read_text(encoding="utf-8"))!=stamp:
        raise ValueError("Evidence configuration changed")
    save(config,stamp)
    audio=audio_map(base)
    pending={Path(r["path"]).stem:base/r["path"] for r in read_rows(base/"segments.csv")}
    start=time.monotonic()
    clips=count=0
    last=start
    while pending:
        for name in list(pending):
            target=dest/f"{name}.json"
            if target.is_file():
                del pending[name]
                continue
            track=out/"tracks"/(name+".csv")
            if not track.is_file():
                continue
            rows=read_rows(track)
            events=proposals(rows,audio[name])
            evidence(pending.pop(name),events,model)
            temp=target.with_suffix(".part")
            save(temp,dict(track_sha256=digest(track),events=events))
            temp.replace(target)
            clips+=1
            count+=len(events)
            last=time.monotonic()
            if clips%10==0 or clips==1 or not pending:
                print(clips,count,name,round(last-start,1),"seconds",flush=True)
        if not wait:
            break
        if pending:
            if time.monotonic()-last>180:
                raise TimeoutError("No new tracks")
            time.sleep(.5)



def extra_turns(rows,events,audio):
    """Recover abrupt downward-to-upward contacts even when one frame is repeated."""
    pts=list(map(point,rows))
    result=[]
    for i,p in enumerate(pts):
        if not p or i<5 or i+5>=len(pts) or p[1]<90 or any(abs(i-e["frame"])<7 for e in events):
            continue
        before=[(d,pts[i-d]) for d in range(1,6) if pts[i-d]]
        after=[(d,pts[i+d]) for d in range(1,6) if pts[i+d]]
        if min(len(before),len(after))<3 or any(q[1]>p[1]+1 for d,q in before+after if d<=2):
            continue
        if any(min(math.dist(p,q) for _,q in group)>85 for group in (before,after)):
            continue
        def vector(group):
            dt,far=group[-1]
            if dt<4 or p[1]-far[1]<22:
                return None
            dx,dy=(far[0]-p[0])/dt,(far[1]-p[1])/dt
            residual=[math.hypot(p[0]+dx*t-x,p[1]+dy*t-y) for t,(x,y) in group]
            if sorted(residual)[-2]>max(14,math.hypot(dx,dy)*1.15):
                return None
            return dx,dy
        a,b=vector(before),vector(after)
        if not a or not b:
            continue
        turn=math.degrees(math.acos(max(-1,min(1,-(a[0]*b[0]+a[1]*b[1])/(math.hypot(*a)*math.hypot(*b))))))
        if turn<55:
            continue
        diff=math.hypot(a[0]+b[0],a[1]+b[1])
        err=min((round((t-i)*1000/30) for t in audio),key=abs,default=None)
        result.append(dict(frame=i,x=p[0],y=p[1],point_source="observed",turn_deg=round(turn,1),
                 delta_px=round(diff,1),audio_ms=err if err is not None and abs(err)<=100 else None,
                 serve_motion=False,score=round(min(1,diff/30)+min(1,turn/120)-.4,3),proposal="extremum"))
    keep=[]
    for e in sorted(result,key=lambda x:(-x["score"],-x["y"])):
        if all(abs(e["frame"]-k["frame"])>=7 for k in keep):
            keep.append(e)
    return sorted(keep,key=lambda x:x["frame"])


def supplement(base):
    from scripts.build_native4 import pose_model
    model=pose_model()
    out=base/"provisional"
    dest=out/"extra"
    dest.mkdir(exist_ok=True)
    audio=audio_map(base)
    count=0
    for i,r in enumerate(read_rows(base/"segments.csv"),1):
        name=Path(r["path"]).stem
        target=dest/(name+".json")
        track=out/"tracks"/(name+".csv")
        original=out/"evidence"/(name+".json")
        packet=json.loads(original.read_text(encoding="utf-8"))
        if target.exists():
            continue
        extra=extra_turns(read_rows(track),packet["events"],audio[name])
        evidence(base/r["path"],extra,model)
        count+=len(extra)
        temp=target.with_suffix(".part")
        save(temp,dict(primary=digest(original),events=extra))
        temp.replace(target)
        if i%50==0 or i==310:
            print(i,count,flush=True)

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base",type=Path)
    parser.add_argument("--wait",action="store_true")
    parser.add_argument("--device",choices=["auto","cpu"],default="auto")
    parser.add_argument("--supplement",action="store_true")
    args=parser.parse_args()
    if args.supplement:
        supplement(args.base)
    else:
        process(args.base,args.wait,args.device)
