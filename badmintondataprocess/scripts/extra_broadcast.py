"""Experimental native-frame tracking for additional broadcast clips. Keep blind labels separate."""
import argparse
from pathlib import Path
import subprocess
import json

from imageio_ffmpeg import get_ffmpeg_exe
import cv2
import numpy as np

from scripts.build_native4 import read_rows,write_rows,digest,save
from scripts.native4_track import model_for,detect,associate,WIDTH,HEIGHT
from badminton_data_process.webui.coach_media import metadata


def track(base,tag,weights):
    work=base/"experiments"/tag
    folder=work/"tracks"
    folder.mkdir(parents=True,exist_ok=True)
    model=model_for(weights,"auto")
    sha=digest(weights)
    for clip in read_rows(base/tag/"blind_segments.csv"):
        path=Path(clip["output_path"])
        target=folder/(path.stem+".csv")
        info=target.with_suffix(".json")
        cap=cv2.VideoCapture(str(path))
        try:
            width,height=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        finally:
            cap.release()
        if not width or not height:
            raise ValueError(path)
        version="extra_native_v1" if (width,height)==(1280,720) else "extra_native_size_v2"
        trace=dict(source=digest(path),weights=sha,version=version)
        if target.exists() and info.exists() and json.loads(info.read_text())==trace:
            continue
        hz,n=metadata(path)
        if n!=int(clip["end_frame"])-int(clip["start_frame"]):raise ValueError(path)
        raw=subprocess.run([get_ffmpeg_exe(),"-nostdin","-v","error","-i",str(path),"-an",
            "-threads","3","-vf",f"scale={WIDTH}:{HEIGHT}","-fps_mode","passthrough","-f","rawvideo","-pix_fmt","bgr24","-"],
            check=True,stdout=subprocess.PIPE).stdout
        frames=np.frombuffer(raw,np.uint8).reshape(n,HEIGHT,WIDTH,3)
        points=associate(detect(model,frames,batch=4),(width,height),hz,.20)
        rows=[]
        for i,p in enumerate(points):
            vis=bool(p["visibility"])
            rows.append(dict(video_stem=path.stem,source_id=tag,split="development",rally_id=clip["rally_id"],
                frame_id=i,source_frame=int(clip["start_frame"])+i,timestamp=round(i/hz,6),width=width,height=height,
                visibility=int(vis),x=p["x"] if vis else "",y=p["y"] if vis else "",confidence=p["confidence"] if vis else "",
                is_interpolated=0,label_source="tracknet_pseudo" if vis else "missing"))
        if len(rows)!=n:raise ValueError(path)
        write_rows(target,rows)
        save(info,trace)
        print(path.stem, sum(r["visibility"] for r in rows), n,flush=True)
        del frames,raw


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base",type=Path,default=Path("runs/extra7"))
    parser.add_argument("--tag",choices=["d1","d2","d3","d5","d6","d8"],default="d3")
    parser.add_argument("--weights",type=Path,default=Path("../weights/tracknet/ckpts/TrackNet_best.pt"))
    args=parser.parse_args()
    track(args.base,args.tag,args.weights)
