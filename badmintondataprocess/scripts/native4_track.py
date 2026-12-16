"""Offline Native04 shuttle pseudo-label generation, separate from confirmed annotations."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import time

import cv2
import numpy as np
import torch

from scripts.build_native4 import digest, read_rows, write_rows, save
from badminton_data_process.tracking.shuttle.tracknet import TrackNetDetector, HEIGHT, WIDTH, _peak_candidates
from badminton_data_process.tracking.shuttle.low_angle import associate

VERSION = "native04_tracknet_8_v1"


def identity(r):
    return r["source_id"], r["rally_id"]


def select(base):
    pose = Counter(map(identity, read_rows(base/"pose.csv")))
    quality = {identity(q):q for q in read_rows(base/"qc.csv")}
    decisions = {}
    for tag in ("v1","v2","v3","v4"):
        for d in read_rows(base/tag/"decisions.csv"):
            decisions[identity(d)] = d
    for r in read_rows(base/"segments.csv"):
        k = identity(r)
        q = quality[k]
        d = decisions[k]
        n = int(r["end_frame"])-int(r["start_frame"])
        if (d["decision"]!="review" or n<120 or n>2250 or int(q["decoded_frames"])!=n
                or float(q["peak_mae_80x45"])>10 or not pose[k]
                or int(r["start_frame"])!=int(d["start_frame"])+6
                or int(r["end_frame"])!=int(d["end_frame"])-6):
            raise ValueError(f"Not eligible for pseudo tracking: {k}")
        yield dict(r,sha256=q["sha256"],paired_frames=pose[k],
                   gate="accepted_for_tracking",reason="stable_view_bilateral_motion_pair_and_decode")


def decode(base, r):
    path=base/r["path"]
    if digest(path)!=r["sha256"]:
        raise ValueError(f"Source changed: {path}")
    cap=cv2.VideoCapture(str(path),cv2.CAP_FFMPEG,[cv2.CAP_PROP_N_THREADS,3])
    try:
        w,h=int(cap.get(3)),int(cap.get(4))
        n=int(r["end_frame"])-int(r["start_frame"])
        if cap.get(5)!=30 or w!=1280 or not 720<=h<=800:
            raise ValueError(path)
        offset=(h-720)//2
        video=np.empty((n,HEIGHT,WIDTH,3),np.uint8)
        for j in range(n):
            ok,img=cap.read()
            if not ok:
                raise EOFError(path)
            cv2.resize(img[offset:offset+720],(WIDTH,HEIGHT),dst=video[j])
        if cap.grab():
            raise ValueError("Long clip")
        return video,w,h,offset
    finally:
        cap.release()


def model_for(path,device):
    d=TrackNetDetector(path,device)
    d._ensure_model()
    if d._seq_len!=8 or d._bg_mode!="concat":
        raise ValueError("Expected 8-frame concat checkpoint")
    model=d._model.eval()
    if d.device.type=="cuda":
        model.half().to(memory_format=torch.channels_last)
    return model


@torch.inference_mode()
def detect(model,video,batch=6,stride=8):
    # Overlap is opt-in. A frame is finalized when no future window can vote for it.
    if stride not in (4,8) or not len(video):
        raise ValueError("Expected non-empty video and stride 4 or 8")
    p=next(model.parameters())
    n=len(video)
    bg=np.median(video[np.linspace(0,n-1,min(31,n),dtype=int)],axis=0).astype(np.uint8)
    starts=list(range(0,n-7,stride))
    if not starts or starts[-1]+8<n:
        starts.append(max(0,n-8))
    peaks=[]
    pending={}
    bg=torch.as_tensor(bg,device=p.device).reshape(1,1,HEIGHT,WIDTH,3)
    for j in range(0,len(starts),batch):
        offsets=starts[j:j+batch]
        ids=np.minimum(np.array(offsets)[:,None]+np.arange(8),n-1)
        images=torch.as_tensor(video[ids],device=p.device)
        x=torch.cat((bg.expand(len(offsets),-1,-1,-1,-1),images),dim=1)
        x=x.flip(-1).permute(0,2,3,1,4).reshape(len(offsets),HEIGHT,WIDTH,27)
        maps=model(x.permute(0,3,1,2).to(p.dtype).div_(255)).float().cpu().numpy()
        for start,chunk in zip(offsets,maps):
            if stride==4:
                for f,heat in enumerate(chunk,start):
                    if f<n:
                        pending.setdefault(f,[]).append(heat.copy())
                through=n if start==starts[-1] else start+1
                while len(peaks)<through:
                    avg=np.mean(pending.pop(len(peaks)),axis=0)
                    peaks.append(_peak_candidates(avg,.20,max_candidates=5))
                continue
            for f,heat in enumerate(chunk,start):
                if f==len(peaks) and f<n:
                    peaks.append(_peak_candidates(heat,.20,max_candidates=5))
    if len(peaks)!=n:
        raise RuntimeError("Dropped heatmap")
    return peaks


def analyze(model,decoded,r,stride=8):
    video,w,h,top=decoded
    peaks=detect(model,video,stride=stride)
    result=associate(peaks,(w,720),30.,.20)
    rows=[]
    for i,point in enumerate(result):
        observed=bool(point["visibility"])
        rows.append(dict(video_stem=Path(r["path"]).stem,source_id=r["source_id"],split=r["split"],
            rally_id=r["rally_id"],frame_id=i,source_frame=int(r["start_frame"])+i,
            timestamp=round(i/30,6),width=w,height=h,visibility=int(observed),
            x=point["x"] if observed else "",y=round(point["y"]+top,2) if observed else "",
            confidence=point["confidence"] if observed else "",is_interpolated=0,
            label_source="tracknet_pseudo" if observed else "missing"))
    return rows


def track(base,weights,device="auto",limit=None,stride=8):
    output=base/("provisional" if stride==8 else "overlap4")
    folder=output/"tracks"
    folder.mkdir(exist_ok=True,parents=True)
    items=list(select(base))
    # Short smoke cases in all four domains, followed by all remaining clips.
    seeds=[next(r for r in items if r["source_id"]==tag and 210<=int(r["end_frame"])-int(r["start_frame"])<=360)
           for tag in ("v1","v2","v3","v4")]
    ordered=(seeds+[r for r in items if r not in seeds])[:limit]
    write_rows(output/"tracking_gate.csv",items)
    config=dict(version=VERSION,dataset=digest(base/"segments.csv"),weights=digest(weights),
                seq_len=8,heatmap_floor=.20,source_size=[WIDTH,HEIGHT],fps=30)
    if stride!=8:
        config["stride"]=stride
    manifest=output/"tracker.json"
    if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8"))!=config:
        raise ValueError("Tracker configuration changed. Use a new output folder.")
    save(manifest,config)
    cv2.setNumThreads(1)
    model=model_for(weights,device)
    jobs=[]
    for r in ordered:
        name=Path(r["path"]).stem
        target=folder/(name+".csv")
        if target.exists():
            if len(read_rows(target))!=int(r["end_frame"])-int(r["start_frame"]):
                raise ValueError(target)
            continue
        jobs.append((r,target))
    t=time.monotonic()
    with ThreadPoolExecutor(1) as pool:
        pending=pool.submit(decode,base,jobs[0][0]) if jobs else None
        for j,(r,path) in enumerate(jobs):
            data=pending.result()
            if j+1<len(jobs):
                pending=pool.submit(decode,base,jobs[j+1][0])
            rows=analyze(model,data,r,stride)
            tmp=path.with_suffix(".part")
            write_rows(tmp,rows)
            tmp.replace(path)
            del data
            if j<4 or (j+1)%10==0 or j+1==len(jobs):
                print(j+1,len(jobs),path.stem,sum(x["visibility"] for x in rows),len(rows),round(time.monotonic()-t,1),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base",type=Path)
    parser.add_argument("--weights",type=Path,default=Path("../weights/tracknet/ckpts/TrackNet_best.pt"))
    parser.add_argument("--limit",type=int)
    parser.add_argument("--device",default="auto")
    parser.add_argument("--stride",type=int,choices=[4,8],default=8)
    track(**vars(parser.parse_args()))
