"""Match-disjoint TrackNet comparison on sparse RacketVision ground truth."""
from pathlib import Path
import argparse
import math
import cv2
import numpy as np
from scripts.build_native4 import read_rows,write_rows,digest,save
from scripts.native4_track import detect,model_for,associate

RV=Path("runs/low_angle_eval/public/badminton")
DEST=Path("runs/native4_v1/validated_experiments")
WEIGHTS=Path("../weights/tracknet/ckpts/TrackNet_best.pt")


def stats(rows):
    tp=sum(r["status"]=="hit" for r in rows)
    visible=sum(r["visible"] for r in rows)
    predicted=sum(r["predicted"] for r in rows)
    return dict(frames=len(rows),visible=visible,predicted=predicted,correct=tp,
                missed=sum(r["status"]=="miss" for r in rows),
                off_target=sum(r["status"]=="off_target" for r in rows),
                spurious=sum(r["status"]=="spurious" for r in rows),
                precision=round(tp/max(1,predicted),4),recall=round(tp/max(1,visible),4),
                f1=round(2*tp/max(1,predicted+visible),4))


def evaluate(name,labels,tracks,width,split,stride):
    for r in labels:
        f=int(r["Frame"])
        pred=tracks[f]
        target=int(r["Visibility"])
        seen=pred["visibility"]
        error=None
        if target and seen:
            error=math.hypot(float(r["X"])-pred["x"],float(r["Y"])-pred["y"])*1280/width
            status="hit" if error<=8 else "off_target"
        else:
            status="miss" if target else ("spurious" if seen else "absent")
        yield dict(name=name,split=split,stride=stride,frame=f,visible=target,predicted=seen,
                   error1280=round(error,2) if error is not None else None,status=status)


def inputs(download=False):
    rows=read_rows(Path(__file__).with_name("racketvision_24.csv"))
    if len(rows)!=24 or len({r["name"].split("_")[0] for r in rows})!=24:
        raise ValueError("Expected 24 distinct matches")
    for row in rows:
        match,idx=row["name"].split("_")
        if not (match.startswith("match") and match[5:].isdigit() and idx.isdigit()):
            raise ValueError("Invalid match or clip ID")
        for key,obj in (("clip",f"videos/{match}_{idx}.mp4"),("labels",f"all/{match}/csv/{idx}_ball.csv")):
            path=RV/obj
            if download and not path.exists():
                import requests
                url="https://huggingface.co/datasets/linfeng302/RacketVision/resolve/main/badminton/"
                resp=requests.get(url+obj,timeout=(10,60))
                resp.raise_for_status()
                path.parent.mkdir(parents=True,exist_ok=True)
                tmp=path.with_suffix(".partial")
                tmp.write_bytes(resp.content)
                if digest(tmp)!=row[key]:
                    raise ValueError(f"Download mismatch: {obj}")
                tmp.replace(path)
            if digest(path)!=row[key]:
                raise ValueError(f"Changed input: {obj}")
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download",action="store_true")
    rows=inputs(parser.parse_args().download)
    DEST.mkdir(parents=True,exist_ok=True)
    model=model_for(WEIGHTS,"auto")
    result=[]
    inventory=[]
    for split in ("val","test"):
        for row in (r for r in rows if r["split"]==split):
            match,idx=row["name"].split("_")
            path=RV/"videos"/f"{match}_{idx}.mp4"
            truth=RV/"all"/match/"csv"/f"{idx}_ball.csv"
            inventory.append(dict(name=path.stem,split=split,clip=digest(path),labels=digest(truth)))
            cap=cv2.VideoCapture(str(path))
            w,h,fps=int(cap.get(3)),int(cap.get(4)),cap.get(5)
            small=[]
            while True:
                ok,im=cap.read()
                if not ok:
                    break
                small.append(cv2.resize(im,(512,288)))
            cap.release()
            video=np.stack(small)
            for stride in (8,4):
                tracks=associate(detect(model,video,stride=stride),(w,h),fps,.20)
                result.extend(evaluate(path.stem,read_rows(truth),tracks,w,split,stride))
        summary={stride:stats([x for x in result if x["split"]==split and x["stride"]==stride]) for stride in (8,4)}
        print(split,summary,flush=True)
        save(DEST/(split+"_tracking.json"),summary)
    if len({r["clip"] for r in inventory})!=len(inventory):
        raise ValueError("Duplicate clip")
    write_rows(DEST/"rv_clips.csv",inventory)
    write_rows(DEST/"rv_frames.csv",result)


if __name__=="__main__":
    main()
