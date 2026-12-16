"""Build a local, match-disjoint dataset from the four known 30 fps recordings."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import json
from pathlib import Path
import subprocess

import cv2
from imageio_ffmpeg import get_ffmpeg_exe
import numpy as np

# Explicit identities. The two sets of venue coordinates are image-space seeds at
# 800 x 450, not validated camera geometry. The screen recording keeps its bars.
SOURCES = [
    ("27f854f124195dfdb2bd686d84bc45b00bc26fe6072e3e347fe6b5468b029800", 131550, 15654, "train", "AN_SY-WANG_ZY"),
    ("693fb6324a158ed905be019f7703ee9db38031aace1a1e3393efd5b3decaaaf7", 129600, 40434, "train", "NARAOKA-LANIER"),
    ("ea929518446c6f95127766674a8662bf256c32ded1146ff6aad29184397d80b9", 93000, 41016, "val", "CHOCHUWONG-YAMAGUCHI"),
    ("0e2b14e58f6897228d71aef6653b78a19ade30649647156569a6f514648c56fa", 125327, 6894, "test", "LIN_CY-VITIDSARN"),
]
CORNERS = [
    [(261,191),(542,191),(652,409),(148,409)],
    [(260,191),(543,191),(655,410),(145,410)],
    [(261,191),(542,191),(652,409),(148,409)],
    [(255,245),(551,246),(631,406),(174,405)],
]
FPS, STEP, W, H = 30, 6, 320, 180
FRAME_BYTES = W*H*3//2


def write_rows(path, rows):
    if not rows:
        raise ValueError(f"No rows for {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def scan(path, target, use_gpu=False):
    import subprocess
    decoder = ["-c:v", "h264_cuvid", "-resize", "320x180"] if use_gpu else ["-threads", "5"]
    vf = r"select=not(mod(n\,6)),scale=320:180:flags=fast_bilinear"
    command = [get_ffmpeg_exe(), "-v", "error", "-xerror", "-nostdin", "-n", *decoder,
               "-i", str(path), "-an", "-sn", "-filter_threads", "2", "-vf", vf,
               "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo", str(target)]
    subprocess.run(command, check=True)


def proxy(file, count):
    if file.stat().st_size != ((count+STEP-1)//STEP)*FRAME_BYTES:
        raise ValueError(f"Incomplete proxy {file}")
    return np.memmap(file, dtype="uint8", mode="r").reshape(-1,H*3//2,W)


def spans(mask):
    return np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)


def features(data, idx):
    # Screen for stable broadcast views using the actual venue reference.
    ref = data[SOURCES[idx][2]//STEP, :H]
    y = 90 if idx < 3 else 112
    cards = (slice(11,22),slice(17,63)) if idx < 3 else (slice(16,28),slice(13,52))
    channels = []
    for a in range(0,len(data),100):
        batch = data[a:a+100, :H]
        change = cv2.absdiff(batch.reshape(-1,W), data[np.maximum(
            np.arange(a,a+len(batch))-1,0), :H].reshape(-1,W)).reshape(-1,H,W)
        diff = np.abs(batch[:,38:164:2,22:300:2].astype(np.int16) - ref[38:164:2,22:300:2])
        near = change[:,y+3:163,74:247]
        far = change[:,y-38:y+4,94:228]
        channels.append(np.column_stack([
            (diff>25).mean((1,2)), (batch[(slice(None),*cards)]>170).mean((1,2)),
            (near>22).sum((1,2)), (far>22).sum((1,2)), (change>10).sum((1,2))]))
    return np.concatenate(channels)

def find_windows(stats):
    """Return disjoint runs. No holes are bridged across a cut, a freeze or an absent score overlay."""
    match, card, near, far, moving = stats.T
    view = match < .125
    live = view & (card > .45)
    quiet = moving < 30
    for a,b in spans(quiet):
        if b-a >= 3:
            live[a:b] = False
    takes = []
    for start, end in spans(live):
        a, b = int(start)+1, int(end)-1
        reason = ""
        if b-a < 20:
            reason = "short_view"
        else:
            active = (near[a:b] > 170) & (far[a:b] > 90)
            if active.mean() < .32 or not np.any(np.convolve(active.astype(int), np.ones(10), "valid") >= 7):
                reason = "insufficient_bilateral_motion"
            elif b-a > 375:
                reason = "check_unbroken_view"
        takes.append((int(start),int(end),reason))
    return takes


def export_clip(item):
    path, video, a, b = item
    target = path.with_suffix(".tmp.mp4")
    if not path.is_file():
        command = [get_ffmpeg_exe(), "-nostdin", "-v", "error", "-xerror", "-y",
                   "-threads", "3", "-ss", f"{a/FPS:.8f}", "-i", str(video),
                   "-t", f"{(b-a)/FPS:.8f}", "-map", "0:v:0", "-map", "0:a:0",
                   "-filter_threads", "1", "-vf", "scale=1280:-2:flags=fast_bilinear",
                   "-fps_mode", "passthrough", "-c:v", "libx264", "-threads", "3",
                   "-preset", "ultrafast", "-crf", "19", "-pix_fmt", "yuv420p", "-c:a", "aac",
                   "-b:a", "128k", "-movflags", "+faststart", str(target)]
        subprocess.run(command, check=True)
    cap = cv2.VideoCapture(str(path if path.is_file() else target))
    try:
        if cap.get(7) != b-a or cap.get(5) != FPS:
            raise ValueError(f"Mismatch {path} {cap.get(7)} vs {b-a}")
    finally:
        cap.release()
    if not path.is_file():
        target.replace(path)


def build_clips(base, idx, video, stats, workers):
    tag = f"v{idx+1}"
    sha, count, ref, split, title = SOURCES[idx]
    run = base / tag
    (run / "rallies").mkdir(parents=True, exist_ok=True)
    decisions, segments, items = [], [], []
    for j,(start,end,reason) in enumerate(find_windows(stats),1):
        sid = f"{j:03d}"
        path = run / "rallies" / f"{tag}_{sid}.mp4"
        decisions.append(dict(source_id=tag, rally_id=sid, start_frame=start*STEP, end_frame=min(end*STEP,count),
                              decision="rejected" if reason else "review", reason=reason or "candidate_not_confirmed"))
        if reason:
            continue
        a,b = (start+1)*STEP,(end-1)*STEP
        segments.append(dict(rally_id=sid, start_frame=a, end_frame=b, start_time=a/FPS,
                             duration_seconds=(b-a)/FPS, output_path=str(path), status="unverified_segment",
                             source_id=tag, split=split))
        items.append((path,video,a,b))
    write_rows(run/"decisions.csv", decisions)
    print(tag, "clips", len(items), "frames", sum(b-a for _,_,a,b in items),flush=True)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for n,_ in enumerate(ex.map(export_clip,items),1):
            if n%10 == 0:
                print(tag,n,flush=True)
    write_rows(run/"blind_segments.csv",segments)
    save(run/"manifest.json", dict(blind_annotation=True, source_sha256=sha, source_id=tag,
         source_frames=count, split=split, fps=FPS, frame_interval="[start_frame,end_frame)",
         stages=[dict(name="main_view", status="candidates_only", inputs=[str(video)])]))

def view_dataset(base, data, stats, idx):
    """ImageFolder for full end-court broadcast view vs other, independent of rally status."""
    tag, split = f"v{idx+1}", SOURCES[idx][3]
    distances = stats[:,0]
    classes = np.where(distances < .095, 1, np.where(distances > .43, -1, 0))
    rows = []
    for category, value in (("main",1),("other",-1)):
        sequence = np.flatnonzero(np.convolve((classes==value).astype(int), np.ones(5), "same")==5)
        # One image per two seconds at most. Skip static slides / long loading sequences.
        selected = []
        last_image = None
        for frame in sequence:
            if selected and frame-selected[-1] < 10:
                continue
            image = data[frame,:H]
            if last_image is not None and cv2.absdiff(last_image,image).mean() < 2.0:
                continue
            last_image = image
            selected.append(frame)
        folder = base/"views"/split/category
        folder.mkdir(parents=True, exist_ok=True)
        for frame in selected:
            path = folder/f"{tag}_{frame*STEP:06d}.jpg"
            image = cv2.cvtColor(data[frame],cv2.COLOR_YUV2BGR_I420)
            if not cv2.imwrite(str(path), image, [cv2.IMWRITE_JPEG_QUALITY,92]):
                raise IOError(path)
            rows.append(dict(image=path.relative_to(base).as_posix(), source_id=tag,
                        split=split, source_frame=int(frame*STEP), view=category, label_source="template_weak",
                        mismatch_fraction=round(float(distances[frame]),5)))
    write_rows(base/tag/"views.csv", rows)
    return rows

def audio_set(base, idx, workers):
    from badminton_data_process.webui.coach_media import onsets, read_audio
    tag = f"v{idx+1}"
    def cues(segment):
        path = base/tag/"rallies"/Path(segment["output_path"]).name
        a,b = int(segment["start_frame"]),int(segment["end_frame"])
        samples = read_audio(dict(path=path, source=None, start=0., length=(b-a)/FPS))
        if samples is None:
            raise ValueError(path)
        rms = float(np.std(samples))
        gain = min(30., .015/rms) if .0001 < rms < .003 else 1.
        return [dict(source_id=tag, split=SOURCES[idx][3], rally_id=segment["rally_id"],
                     clip_time_s=round(float(peak),4), clip_frame=round(peak*FPS),
                     source_frame=a+round(peak*FPS), cue="audio_transient_unverified",
                     audio_rms=round(rms,7),analysis_gain=round(gain,4))
                for peak in onsets(samples*gain) if round(peak*FPS)<b-a]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        groups = list(ex.map(cues,read_rows(base/tag/"blind_segments.csv")))
    rows = [r for group in groups for r in group]
    write_rows(base/tag/"audio.csv",rows)
    print(tag,len(rows),"onsets",flush=True)


def sample_grid(base, rows, tag):
    tiles, review = [], []
    for cls in ("main", "other"):
        subset = [r for r in rows if r["view"] == cls]
        order = sorted(subset,key=lambda r: float(r["mismatch_fraction"]),reverse=(cls=="main"))
        for i in [0,1,2,3, *np.linspace(4,len(order)-1,8,dtype=int)]:
            row = order[i]
            tile = cv2.resize(cv2.imread(str(base/row["image"])),(200,112))
            cv2.putText(tile, str(len(tiles)+1), (4,105),0,.55,(0,255,255),1,cv2.LINE_AA)
            tiles.append(tile)
            review.append(dict(sample=len(tiles), **row))
    cv2.imwrite(str(base/f"inspect_{tag}.jpg"),
                np.vstack([np.hstack(tiles[k:k+6]) for k in range(0,len(tiles),6)]))
    write_rows(base/tag/"inspect.csv",review)

def player_pair(boxes, h, w, idx):
    """Reject ambiguous detections. Class is court end, not player identity."""
    sides = ([], [])
    net = .60 if idx != 3 else .687
    for box in boxes:
        x1,y1,x2,y2 = box[:4]/np.array([w,h,w,h])
        x = (x1+x2)/2
        if not (.21 < x < .79 and .15 < y2-y1 < .54 and .014 < x2-x1 < .29 and y2 < .99):
            continue
        if y2 > net+.02 and y2-y1 > .195:
            sides[0].append(box)
        elif (.365 if idx!=3 else .49) < y2 < net-.015:
            sides[1].append(box)
    if all(len(c)==1 for c in sides):
        return np.array([c[0] for c in sides])


def pose_set(base, idx, model):
    tag, split = f"v{idx+1}", SOURCES[idx][3]
    folder = base / "pose"
    for name in ("images","labels"):
        (folder/name/split).mkdir(exist_ok=True, parents=True)
    rows = []
    audit = []
    for segment in read_rows(base/tag/"blind_segments.csv"):
        a,b = int(segment["start_frame"]),int(segment["end_frame"])
        cap = cv2.VideoCapture(segment["output_path"],cv2.CAP_FFMPEG,
                               [cv2.CAP_PROP_N_THREADS, 2]) if hasattr(cv2,"CAP_PROP_N_THREADS") else cv2.VideoCapture(segment["output_path"])
        try:
            targets = np.linspace(round(.18*(b-a)),round(.82*(b-a)), min(5,(b-a)//50+1),dtype=int)
            n = 0
            for f in targets:
                while n < f:
                    if not cap.grab():
                        raise ValueError("Early EOF")
                    n+=1
                ok,img = cap.read()
                n+=1
                if not ok:
                    raise ValueError("Bad sample")
                h,w = img.shape[:2]
                pair = player_pair(model.det_model(img),h,w,idx)
                audit.append(dict(source_id=tag, clip=segment["rally_id"], frame=a+f, status="ambiguous_boxes"))
                if pair is None:
                    continue
                kps, score = model.pose_model(img,bboxes=pair)
                if not (score.shape==(2,17) and np.isfinite(score).all() and np.isfinite(kps).all()
                        and score.mean(1).min() >= .48 and (score>=.4).sum(1).min()>=11):
                    audit[-1]["status"]="low_pose_support"
                    continue
                stem = f"{tag}_{a+f:06d}"
                path = folder/"images"/split/(stem+".jpg")
                labels = []
                for role,(box,points,conf) in enumerate(zip(pair,kps,score)):
                    x1,y1,x2,y2 = np.clip(box[:4]/[w,h,w,h],0,1)
                    values = [role,(x1+x2)/2,(y1+y2)/2,x2-x1,y2-y1]
                    for (x,y),sc in zip(points,conf):
                        values.extend([x/w,y/h,2] if sc>=.4 and 0<x<w and 0<y<h else [0,0,0])
                    labels.append(" ".join(f"{v:.7g}" for v in values))
                if not cv2.imwrite(str(path),img,[cv2.IMWRITE_JPEG_QUALITY,94]):
                    raise IOError(path)
                (folder/"labels"/split/(stem+".txt")).write_text("\n".join(labels)+"\n",encoding="utf-8")
                rows.append(dict(image=path.relative_to(base).as_posix(), source_id=tag, split=split,
                                 rally_id=segment["rally_id"], source_frame=a+f, clip_frame=f,
                                 near_score=round(float(score[0].mean()),4),far_score=round(float(score[1].mean()),4),
                                 label_source="YOLOX_m+RTMPose_m_pseudo"))
                audit[-1]["status"]="pseudo"
        finally:
            cap.release()
    write_rows(base/tag/"pose.csv",rows)
    write_rows(base/tag/"pose_audit.csv",audit)
    print(tag, "paired poses",len(rows),"/",len(audit),flush=True)


def pose_model():
    import torch
    import onnxruntime as ort
    ort.set_default_logger_severity(3)
    if hasattr(ort,"preload_dlls"):
        ort.preload_dlls()
    from rtmlib import Body
    return Body(device="cuda" if torch.cuda.is_available() else "cpu",mode="balanced")

def verify_clip(base, tag, raw, row):
    path = base/tag/"rallies"/Path(row["output_path"]).name
    a,b = int(row["start_frame"]),int(row["end_frame"])
    cap = cv2.VideoCapture(str(path),cv2.CAP_FFMPEG,
                           [cv2.CAP_PROP_N_THREADS,2]) if hasattr(cv2,"CAP_PROP_N_THREADS") else cv2.VideoCapture(str(path))
    n = 0
    errors = []
    try:
        fps = cap.get(5)
        while cap.grab():
            if n%STEP == 0:
                ok, image = cap.retrieve()
                if not ok:
                    raise ValueError(path)
                thumb = cv2.resize(cv2.cvtColor(cv2.resize(image,(W,H)),cv2.COLOR_BGR2GRAY),(80,45))
                dest = cv2.resize(raw[(a+n)//STEP,:H],(80,45))
                original = cv2.convertScaleAbs(dest,alpha=255/219,beta=-16*255/219)
                errors.append(float(cv2.absdiff(original,thumb).mean()))
            n+=1
    finally:
        cap.release()
    if n != b-a or fps != FPS:
        raise ValueError(f"Invalid decoded length or rate {path}")
    # Decode the audio stream as well. Do not count a missing stream as a negative example.
    audio = subprocess.check_output([get_ffmpeg_exe(),"-v","error","-xerror","-nostdin","-i",str(path),
                                    "-map","0:a:0","-ac","1","-ar","8000","-f","s16le","-"])
    pcm = np.frombuffer(audio,dtype="<i2")
    return dict(source_id=tag, rally_id=row["rally_id"], decoded_frames=n, fps=fps,
                seconds_audio=len(pcm)/8000, audio_active=int(np.any(pcm)),
                peak_mae_80x45=round(max(errors),3), mean_mae_80x45=round(float(np.mean(errors)),3),
                sha256=digest(path))


def verify_source(base, idx, raw, workers):
    tag = f"v{idx+1}"
    rows = read_rows(base/tag/"blind_segments.csv")
    with ThreadPoolExecutor(max_workers=workers) as ex:
        qc = list(ex.map(lambda row: verify_clip(base,tag,raw,row),rows))
    write_rows(base/tag/"qc.csv",qc)
    print(tag,len(qc),"decoded",sum(x["decoded_frames"] for x in qc),"peak error",
          max(x["peak_mae_80x45"] for x in qc),flush=True)

# Selected by visual inspection of alternate camera frames, independent of the pose detector.
# These broadcast inserts can be replays of the same exchanges or slow motion.
ANGLE_SEEDS = [
    [102834,120558,72618,78414,27546,129864,54264,90390,78234,70752,108648],
    [74832,126960,45744,78852,14688],
    [59358,60612,32244,38028,69480,69300],
    [44916,25818,52074,123426,115332,18696,21936,90786,74958,21756,102468,119514],
]


def alternate_set(base, idx, video, raw, workers):
    tag, split = f"v{idx+1}", SOURCES[idx][3]
    folder = base/"alternate"/split
    folder.mkdir(parents=True, exist_ok=True)
    tasks, rows = [], []
    for f in sorted(ANGLE_SEEDS[idx]):
        mid = f//STEP
        a = b = mid
        def close(i,j):
            return (cv2.absdiff(raw[i,:H],raw[j,:H]) > 34).mean() < .34
        while a>mid-8 and close(a,a-1):
            a-=1
        while b<mid+8 and close(b,b+1):
            b+=1
        first,last = a*STEP,b*STEP+1
        if first==f and last==f+1:
            raise ValueError("Isolated seed")
        path = folder/f"{tag}_{f:06d}.mp4"
        tasks.append((path,video,first,last))
        rows.append(dict(source_id=tag,split=split,video=path.relative_to(base).as_posix(),
                         start_frame=first,end_frame=last,source_frame=f,clip_frame=f-first,
                         scope="alternate_angle_visual_seed",timebase="possible_replay_or_slow_motion"))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(export_clip,tasks))
    for r in rows:
        cap = cv2.VideoCapture(str(base/r["video"]))
        n=0
        while cap.grab():
            if n == r["clip_frame"]:
                ok,image=cap.retrieve()
                if not ok:
                    raise ValueError("Unreadable alternate view")
                original=cv2.cvtColor(raw[r["source_frame"]//STEP],cv2.COLOR_YUV2BGR_I420)
                r["seed_mae"]=round(cv2.absdiff(cv2.resize(image,(W,H)),original).mean(),3)
                if not cv2.imwrite(str((base/r["video"]).with_suffix(".jpg")), image):
                    raise IOError(r["video"])
            n+=1
        cap.release()
        if n != r["end_frame"]-r["start_frame"]:
            raise ValueError("Bad alternate view length")
    write_rows(base/tag/"alternate.csv",rows)
    return rows

def pose_labels(base, row):
    image = base / row["image"]
    if not image.is_file():
        raise ValueError(image)
    label = base/"pose/labels"/row["split"]/(image.stem+".txt")
    labels = [list(map(float,line.split())) for line in label.read_text().splitlines()]
    if [p[0] for p in labels] != [0,1]:
        raise ValueError(label)
    for p in labels:
        if (len(p)!=56 or not all(p[i] in (0,2) if i>=7 and (i-7)%3==0 else 0<=p[i]<=1
                                   for i in range(1,len(p))) or min(p[3:5])<=0):
            raise ValueError(label)
    return labels


def finalize(base):
    data = dict(matches=[])
    meta = []
    tables = {k:[] for k in ("segments","views","pose","alternate","qc","audio","decisions","pose_audit")}
    for i, (sha, count, ref, split, title) in enumerate(SOURCES):
        tag = f"v{i+1}"
        run = base/tag
        manifest = json.loads((run/"manifest.json").read_text(encoding="utf-8"))
        if manifest["source_sha256"]!=sha or manifest["split"]!=split:
            raise ValueError(tag)
        source = Path(manifest["stages"][0]["inputs"][0])
        sets = [[],[],[],[],[]]
        local = {k:read_rows(run/(("blind_segments" if k=="segments" else k)+".csv")) for k in tables}
        cues = {}
        for r in local["audio"]:
            cues.setdefault(r["rally_id"],[]).append(r["clip_frame"])
        quality = {r["rally_id"]:r for r in local["qc"]}
        intervals = {}
        prev=0
        for r in local["segments"]:
            a,b = int(r["start_frame"]), int(r["end_frame"])
            rid = r["rally_id"]
            qc = quality[rid]
            if (not prev<=a<b<=count or int(qc["decoded_frames"])!=b-a
                    or qc["audio_active"]!="1" or abs(float(qc["seconds_audio"])-(b-a)/FPS)>.05
                    or float(qc["peak_mae_80x45"])>10 or rid in intervals):
                raise ValueError(f"Clip QC failed {tag}/{rid}")
            intervals[rid] = (a,b)
            prev=b
            file=(run/"rallies"/Path(r.pop("output_path")).name).relative_to(base).as_posix()
            if not (base/file).is_file():
                raise FileNotFoundError(file)
            r["path"] = file
            sets[0].append(dict(file=file, id=rid, desc=f"原片 [{a}, {b})　{(b-a)/FPS:.1f} 秒　"
                                + "声音提示帧　"+("、".join(cues.get(rid,[])) or "无")))
        for r in local["alternate"]:
            sets[1].append(dict(file=r["video"],id=len(sets[1])+1,desc=f"原片第 {r['source_frame']} 帧附近"))
        for r in local["pose"]+local["audio"]:
            a,b = intervals[r["rally_id"]]
            if not a+int(r["clip_frame"])==int(r["source_frame"])<b:
                raise ValueError(r)
        for r in local["pose"]:
            sets[2].append(dict(file=r["image"], id=len(sets[2])+1,labels=pose_labels(base,r),
                                desc=f"片段 {r['rally_id']}　第 {r['clip_frame']} 帧　原片第 {r['source_frame']} 帧"))
        for r in read_rows(run/"inspect.csv"):
            dest=sets[3 if r["view"]=="main" else 4]
            dest.append(dict(file=r["image"],id=len(dest)+1,desc=f"原片第 {r['source_frame']} 帧"))
        for k,rows in local.items():
            if any(r["source_id"]!=tag or r.get("split",split)!=split for r in rows):
                raise ValueError(f"Wrong split {tag}/{k}")
            tables[k].extend(rows)
        meta.append(dict(source_id=tag, match=title, split=split, path=str(source), sha256=sha, fps=FPS,
                         source_frames=count, segments=len(intervals), clip_frames=sum(b-a for a,b in intervals.values()),
                         views=len(local["views"]), paired_poses=len(local["pose"]), alternate=len(local["alternate"]),
                         onsets=len(local["audio"]), reference_frame=ref, corners_800x450_seed=json.dumps(CORNERS[i])))
        data["matches"].append(dict(name=f"{tag} · {title} · {split}",sets=sets))
    for k, rows in tables.items():
        write_rows(base/(k+".csv"),rows)
    write_rows(base/"sources.csv",meta)
    summary = "　·　".join(f"{len(tables[k]):,} {label}" for k,label in [
        ("segments","段对打候选"),("alternate","段其他角度"),("views","张视角样本"),("pose","张双人姿态图")])
    data["summary"]=summary
    save(base/"dataset.json",dict(version="BBA-native4-v1",summary=summary, sources=meta,
         counts={k:len(v) for k,v in tables.items()}, frame_interval="[start_frame,end_frame)",
         inspection_stride=STEP, labels="weak_and_pseudo_only", annotation_status="pending",
         builder_sha256=digest(Path(__file__)), ffmpeg=subprocess.check_output(
         [get_ffmpeg_exe(),"-version"]).decode(errors="ignore").splitlines()[0]))
    page=Path(__file__).with_name("native4_viewer.html").read_text(encoding="utf-8")
    (base/"index.html").write_text(page.replace("__DATA__",json.dumps(data,ensure_ascii=False)),encoding="utf-8")
    (base/"pose/dataset.yaml").write_text(
        "path: "+json.dumps((base/"pose").as_posix(),ensure_ascii=False)+"\n"
        "train: images/train\nval: images/val\ntest: images/test\nkpt_shape: [17, 3]\n"
        "flip_idx: [0,2,1,4,3,6,5,8,7,10,9,12,11,14,13,16,15]\nnames: [near, far]\n",encoding="utf-8")
    print(summary)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--workers",type=int,default=2)
    parser.add_argument("--cuvid",action="store_true",help="Use NVIDIA decode/resize for the screen capture")
    args=parser.parse_args()
    root=args.output.resolve()
    videos={digest(p):p.resolve() for p in args.input.glob("*.mp4")}
    if not all(sha in videos for sha,*_ in SOURCES):
        raise ValueError("Expected the four registered recordings. Check SHA-256 identities.")
    root.mkdir(parents=True,exist_ok=False)
    for i,(sha,count,*_) in enumerate(SOURCES):
        video=videos[sha]
        path=root/f"v{i+1}.yuv"
        scan(video,path,use_gpu=(i==3 and args.cuvid))
        raw=proxy(path,count)
        stats=features(raw,i)
        build_clips(root,i,video,stats,args.workers)
        sample_grid(root,view_dataset(root,raw,stats,i),f"v{i+1}")
        alternate_set(root,i,video,raw,args.workers)
        audio_set(root,i,args.workers)
        verify_source(root,i,raw,args.workers)
        del raw
        path.unlink()
    model=pose_model()
    for i in range(4):
        pose_set(root,i,model)
    finalize(root)


if __name__=="__main__":
    main()
