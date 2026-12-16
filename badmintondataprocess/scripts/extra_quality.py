"""Acquire higher-quality renditions of existing matches without touching the source labels."""
import argparse
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe
import yt_dlp

from scripts.build_native4 import digest,read_rows,save
from scripts.extra7 import probe

# Canonical watch pages. One part per match, no tracking parameters or playlists.
PAGES = {
    "115741416232355": "BV1ySqDBrEFG",
    "548543332": "BV1Mq4y157hA",
    "206748837": "BV1uh411r7Vr",
    "854321245": "BV1354y1f7hK",
    "587761542": "BV17B4y1c7DT",
}


def best(formats, height, fps):
    streams = [r for r in formats if r.get("height") and r.get("fps")
               and r.get("vcodec","").startswith("avc") and not r.get("has_drm")
               and r["height"]>=height and r["fps"]>=fps-1
               and (r["height"]>height or r["fps"]>fps+1)]
    if not streams:return []
    # Keep the highest spatial resolution and, when different, highest temporal resolution.
    resolution=max(streams,key=lambda r:(r["height"],r["fps"]))
    speed=max(streams,key=lambda r:(r["fps"],r["height"]))
    return [resolution] + ([speed] if speed["fps"] > resolution["fps"]+1 else [])


def acquire(root,row):
    bvid=PAGES[row["av"]]
    url=f"https://www.bilibili.com/video/{bvid}/"
    opts=dict(quiet=True,noprogress=True,no_warnings=True,noplaylist=True,overwrites=False,
              ffmpeg_location=get_ffmpeg_exe(),merge_output_format="mp4",
              socket_timeout=25,retries=2,extractor_retries=1)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info=ydl.extract_info(url,download=False)
    if info["id"]!=bvid or abs(info["duration"]-float(row['seconds']))>1:
        raise ValueError("Unexpected video or duration")
    folder=root/"renditions"/row["tag"]
    folder.mkdir(parents=True,exist_ok=True)
    for stream in best(info['formats'],int(row['height']),float(row['fps'])):
        ident=stream['format_id']
        filename=f"{bvid}_{ident}"
        path=folder/(filename+".mp4")
        print(row['tag'],bvid,ident,stream['height'],stream['fps'],flush=True)
        if not path.exists():
            with yt_dlp.YoutubeDL(dict(opts,outtmpl=str(folder/(filename+".%(ext)s")),
                                      format=ident+"+ba[ext=m4a]")) as ydl:
                ydl.download([url])
        actual=probe(path)
        if (not actual['audio'] or abs(actual["seconds"]-float(row["seconds"]))>1
            or actual["height"]!=stream["height"] or abs(actual["fps"]-stream['fps'])>1):
            raise ValueError(f"Review rendition {path}")
        report=dict(tag=row['tag'],group=row['group'],split=row["split"],url=url,format_id=ident,
                    sha256=digest(path),original=row["sha256"],path=str(path.resolve()),
                    labels_aligned=False,**actual)
        save(path.with_suffix(".json"),report)
        print("verified",row['tag'],actual,flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base",type=Path,default=Path("runs/extra7"))
    parser.add_argument("--tags",nargs="+",default=["d5","d1","d2","d6"])
    args=parser.parse_args()
    rows={r["tag"]:r for r in read_rows(args.base/"sources.csv")}
    errors=[]
    for tag in args.tags:
        try:
            acquire(args.base,rows[tag])
        except Exception as exc:
            errors.append((tag,type(exc).__name__))
    if errors:raise SystemExit(str(errors))
