"""Masked eight-frame TrackNet windows. Unknown frames receive zero loss weight."""
from __future__ import annotations

import argparse
from pathlib import Path
import cv2
import numpy as np

from scripts.build_native4 import read_rows,write_rows,save,digest

WIDTH,HEIGHT=512,288


def valid(row):
    if row["label_source"]=="user_point_edit":
        return True
    return (row["visibility"]=="1" and row["is_interpolated"]=="0"
            and float(row["confidence"])>=.75 and row["label_source"]=="tracknet_pseudo")


def target(rows):
    if len(rows)!=8:
        raise ValueError("Expected eight frames")
    maps=np.zeros((8,HEIGHT,WIDTH),np.float32)
    weights=np.zeros(8,np.float32)
    for i,r in enumerate(rows):
        if not valid(r):
            continue
        if r["label_source"]=="user_point_edit" and r["visibility"]=="0":
            weights[i]=1.
            continue
        top=(int(r["height"])-720)//2
        x=float(r["x"])*WIDTH/int(r["width"])
        y=(float(r["y"])-top)*HEIGHT/720
        if not 0<=x<WIDTH or not 0<=y<HEIGHT:
            continue
        x,y=min(round(x),WIDTH-1),min(round(y),HEIGHT-1)
        cv2.circle(maps[i],(x,y),3,1.,-1)
        weights[i]=1. if r["label_source"]=="user_point_edit" else .5
    return maps,weights


def windows(base,split,corrections=None):
    if split not in ("train","val","test"):
        raise ValueError("Specify train, val or test")
    edits={}
    if corrections:
        file=Path(corrections)/(split+".csv")
        if file.is_file():
            for r in read_rows(file):
                if r["split"]!=split or r["label_source"]!="user_point_edit":
                    raise ValueError("Wrong correction split")
                edits[r["video_stem"],int(r["frame_id"])]=r
    for seg in read_rows(base/"segments.csv"):
        if seg["split"]!=split:
            continue
        name=Path(seg["path"]).stem
        track=read_rows(base/"provisional/tracks"/(name+".csv"))
        if len(track)!=int(seg["end_frame"])-int(seg["start_frame"]):
            raise ValueError(name)
        for i,old in enumerate(track):
            if (old["video_stem"]!=name or old["split"]!=split or int(old["frame_id"])!=i
                    or int(old["source_frame"])!=i+int(seg["start_frame"])):
                raise ValueError("Frame identity mismatch")
            if (name,i) in edits:
                r=edits.pop((name,i))
                if any(r[k]!=old[k] for k in ("width","height","source_frame","source_id","rally_id")):
                    raise ValueError("Mismatched edit")
                track[i]=r
        for i in range(0,len(track)-7,8):
            rows=track[i:i+8]
            mask="".join("1" if valid(r) else "0" for r in rows)
            if mask.count("1")<6:
                continue
            yield dict(source_id=seg["source_id"],split=split,video=seg["path"],video_stem=name,
                       start_frame=i,end_frame=i+8,source_start=int(seg["start_frame"])+i,
                       source_end=int(seg["start_frame"])+i+8,loss_mask=mask),rows
    if edits:
        raise ValueError("Unknown correction key")


def samples(base,split,corrections=None):
    """Yield input (27,H,W), target (8,H,W), mask (8,), metadata in temporal order."""
    from scripts.native4_track import decode
    qc={(r["source_id"],r["rally_id"]):r["sha256"] for r in read_rows(base/"qc.csv")}
    segments={Path(r["path"]).stem:r for r in read_rows(base/"segments.csv")}
    last=None
    for meta,rows in windows(base,split,corrections):
        name=meta["video_stem"]
        if name!=last:
            seg=segments[name]
            seg["sha256"]=qc[seg["source_id"],seg["rally_id"]]
            frames,*_=decode(base,seg)
            background=np.median(frames[np.linspace(0,len(frames)-1,min(len(frames),31),dtype=int)],axis=0).astype(np.uint8)
            last=name
        rgb=np.concatenate((background[None],frames[meta["start_frame"]:meta["end_frame"]]))[...,::-1]
        inputs=rgb.transpose(0,3,1,2).reshape(27,HEIGHT,WIDTH).astype(np.float32)/255.
        maps,weights=target(rows)
        yield inputs,maps,weights,meta


def build_index(base,corrections=None):
    folder=base/"provisional"/"windows"
    if corrections:
        folder=Path(corrections)/"windows"
    folder.mkdir(parents=True,exist_ok=True)
    stats={}
    for split in ("train","val","test"):
        records=[meta for meta,_ in windows(base,split,corrections)]
        write_rows(folder/(split+".csv"),records)
        stats[split]=dict(windows=len(records),supervised=sum(r["loss_mask"].count("1") for r in records))
    save(folder/"summary.json",dict(dataset=digest(base/"segments.csv"),splits=stats))
    print(stats)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base",type=Path)
    parser.add_argument("--corrections",type=Path)
    build_index(**vars(parser.parse_args()))
