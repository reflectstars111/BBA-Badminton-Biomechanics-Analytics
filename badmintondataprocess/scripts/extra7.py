"""Local source catalogue and frame-accurate candidate clips. No inferred wins or accepted labels."""
import argparse
import json
from pathlib import Path
import subprocess
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import cv2
import numpy as np
from imageio_ffmpeg import get_ffmpeg_exe
from scipy.ndimage import median_filter

from scripts.build_native4 import digest, read_rows, save, spans, write_rows
from badminton_data_process.webui.coach_media import metadata

# Match-level identities and a sampled full-court frame fraction per broadcast.
RECORDS=[
 ("115741416232355","2020 全英 · 李梓嘉 / 安赛龙",.18),
 ("548543332","2011 总决赛 · 谌龙 / 李宗伟",.60),
 ("570301508","2021 印尼 · 安赛龙 / 骆建佑",.18),
 ("117176405069970","2026 林丹杯 · 周泽奇 / 詹俊为",None),
 ("206748837","2012 印度 · 李宗伟 / 陶菲克",.18),
 ("854321245","2018 中国 · 桃田贤斗 / 金廷",.18),
 ("117014605797608","2026 林丹杯 · 赵俊鹏 / 王正行",None),
 ("587761542","2017 亚锦赛 · 林丹 / 李宗伟",.60),
]


def screen(path,fps,count,ref):
    # Decode all frames, retaining only a low-resolution luminance buffer.
    cmd=[get_ffmpeg_exe(),"-nostdin","-loglevel","error","-xerror","-i",str(path),
         "-an","-vf","scale=160:90:flags=fast_bilinear","-fps_mode","passthrough",
         "-pix_fmt","gray","-f","rawvideo","-"]
    result=subprocess.run(cmd,check=True,stdout=subprocess.PIPE)
    frames=np.frombuffer(result.stdout,np.uint8).reshape(-1,90,160)
    if len(frames)!=count:
        raise ValueError(f"Frame mismatch {path}")
    ref=frames[int(count*ref)]
    stats=[]
    step=max(1,round(fps*.12))
    for start in range(0,count,256):
        batch=frames[start:start+256]
        idx=np.arange(start,start+len(batch))
        delta=lambda shift:np.abs(batch.astype(np.int16)-frames[np.maximum(idx-shift,0)])
        crop=(slice(None),slice(19,84),slice(12,148))
        mismatch=(np.abs(batch.astype(np.int16)-ref)[crop]>32).mean(axis=(1,2))
        diff=delta(1)[crop].mean(axis=(1,2))
        move=delta(step)>22
        stats.append(np.column_stack([mismatch,diff,move[:,26:55,41:118].sum(axis=(1,2)),
                                      move[:,54:85,30:130].sum(axis=(1,2))]))
    return np.concatenate(stats)


def windows(stats,fps):
    mismatch,diff,far,near=stats.T
    cuts=diff-median_filter(diff,11)>5
    stable=(mismatch<.20)&~cuts
    active=(far>17)&(near>24)
    for start,end in spans(stable):
        a=int(start)+round(.15*fps)
        b=int(end)-round(.15*fps)
        if b-a<3.5*fps:continue
        rate=float(np.mean(active[a:b]))
        reason="candidate"
        if rate<.24:
            reason="weak_motion"
        elif b-a>80*fps:
            reason="long_sequence"
        yield dict(start_frame=a,end_frame=b,seconds=round((b-a)/fps,3),motion=round(rate,3),decision=reason)


def probe(path):
    cap=cv2.VideoCapture(str(path))
    try:
        w,h,fps,count=[cap.get(k) for k in (3,4,5,7)]
        if min(w,h,fps,count)<=0:raise ValueError("Invalid video "+str(path))
    finally:
        cap.release()
    info=subprocess.run([get_ffmpeg_exe(),"-hide_banner","-i",str(path)],capture_output=True).stderr
    return dict(width=int(w),height=int(h),fps=round(fps,3),frames=int(count),
                audio=b"Audio:" in info,seconds=round(count/fps,3))


def scan(root,base,material):
    base.mkdir(exist_ok=True,parents=True)
    prev={r["sha256"]:r["source_id"] for r in read_rows(base.parent/"native4_v1/sources.csv")} if (base.parent/"native4_v1/sources.csv").exists() else {}
    seen=set()
    sources=[]
    for i,(aid,title,ref) in enumerate(RECORDS,1):
        tag=f"d{i}"
        matches=list(root.glob(f"*Av{aid},P1).mp4"))
        if not matches and aid=="587761542":
            continue
        if len(matches)!=1:raise ValueError(f"Check source Av{aid}")
        path=matches[0].resolve()
        sha=digest(path)
        if sha in seen or sha in prev:raise ValueError(f"Duplicate source {path}")
        seen.add(sha)
        aliases=[str(f.resolve()) for f in material.rglob("*.mp4") if f.stat().st_size==path.stat().st_size and digest(f)==sha]
        src=dict(tag=tag,title=title,av=aid,path=str(path),sha256=sha,
                 url=f"https://www.bilibili.com/video/av{aid}/",
                 group="av"+aid,alias=aliases[0] if aliases else "",
                 view="broadcast" if ref else "low_angle",split="holdout" if i==7 else "development",**probe(path))
        sources.append(src)
        if ref:
            cache=base/(tag+"-"+sha[:16]+".npy")
            if not cache.exists():
                stats=screen(path,src["fps"],src["frames"],ref)
                np.save(cache,stats)
            decisions=list(windows(np.load(cache),src["fps"]))
            write_rows(base/(tag+"_decisions.csv"),decisions)
            print(tag,Counter(x["decision"] for x in decisions),sum(x["seconds"] for x in decisions if x['decision']=='candidate'),flush=True)
    write_rows(base/"sources.csv",sources)
    return sources


def save_clip(task):
    src,row,target=task
    start,end,fps=row["start_frame"],row["end_frame"],src["fps"]
    path=Path(src["path"])
    if not target.exists():
        # Decode from just before the requested PTS, with no resampling of the native frames.
        tmp=target.with_suffix(".tmp.mp4")
        cmd=[get_ffmpeg_exe(),"-nostdin","-loglevel","error","-xerror","-y","-threads","3",
             "-ss",f"{max(0,start/fps-.0005):.7f}","-i",str(path),"-t",f"{(end-start)/fps:.8f}",
             "-map","0:v:0","-map","0:a:0","-vf","scale=trunc(min(1280\\,iw)/2)*2:-2:flags=fast_bilinear",
             "-fps_mode","passthrough","-c:v","libx264","-preset","veryfast","-crf","19","-bf","0",
             "-threads","3","-pix_fmt","yuv420p","-c:a","aac","-b:a","96k","-movflags","+faststart",str(tmp)]
        subprocess.run(cmd,check=True,timeout=180)
        hz,n=metadata(tmp)
        if n!=end-start or abs(hz-fps)>.06:
            raise ValueError(f"Incorrect frame count {target} {n}/{end-start} {hz}")
        tmp.replace(target)
    hz,n=metadata(target)
    if n!=end-start or abs(hz-fps)>.06:
        raise ValueError("Invalid clip "+str(target))


def export(base,sources):
    segments=[]
    for src in sorted(sources,key=lambda x:x["tag"]!="d3"):
        tag=src["tag"]
        folder=base/tag
        folder.mkdir(exist_ok=True)
        if tag in ("d4","d7"):
            ref=base.parent/("coach_blind_zhao_wang" if tag=="d7" else "low_angle_eval/coach_demo")
            manifest=json.loads((ref/"manifest.json").read_text(encoding="utf8"))
            known=manifest.get("source_sha256")
            if not known:
                original=next(Path(s["inputs"][0]) for s in manifest["stages"] if s["name"]=="main_view")
                known=digest(original)
            if known!=src["sha256"]:
                raise ValueError("Unexpected existing low-angle source")
            samples=read_rows(ref/("blind_segments.csv" if tag=="d7" else "rallies.csv"))
        else:
            ref=folder
            samples=[r for r in read_rows(base/(tag+"_decisions.csv")) if r["decision"]=="candidate"]
        rows=[]
        tasks=[]
        for i,x in enumerate(samples,1):
            rid=x.get("rally_id",f"{i:03d}")
            a,b=int(x["start_frame"]),int(x["end_frame"])
            if not 0<=a<b<=src["frames"]:raise ValueError("Out of range")
            clip=Path(x["output_path"]) if ref!=folder else folder/"rallies"/f"{tag}_{src['sha256'][:10]}_{rid}.mp4"
            row=dict(rally_id=rid,start_frame=a,end_frame=b,start_time=a/src["fps"],
                duration_seconds=(b-a)/src["fps"],output_path=str(clip.resolve()),status="unverified_segment")
            if ref==folder:
                clip.parent.mkdir(exist_ok=True)
                tasks.append((src,row,clip))
            else:
                hz,n=metadata(clip)
                if n!=b-a or abs(hz-src["fps"])>.06:raise ValueError(f"Check low angle clip {clip}")
            rows.append(row)
            segments.append(dict(tag=tag,split=src["split"],sha256=src["sha256"],fps=src["fps"],
                                 reused=ref!=folder,**row))
        if tasks:
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(save_clip,tasks))
            write_rows(folder/"blind_segments.csv",rows)
            save(folder/"manifest.json",dict(blind_annotation=True,source_sha256=src["sha256"],
                 frame_interval="[start_frame,end_frame)",source_frames=src["frames"],fps=src["fps"],
                 split=src["split"],stages=[dict(name="main_view",status="candidates_only",inputs=[src["path"]])]))
        print("verified",tag,len(rows),flush=True)
    write_rows(base/"segments.csv",segments)
    return segments


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("--material",type=Path,required=True)
    parser.add_argument("--out",type=Path,default=Path("runs/extra7"))
    args=parser.parse_args()
    sources=scan(args.root,args.out,args.material)
    export(args.out,sources)
