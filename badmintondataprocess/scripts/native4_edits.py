"""Validate and materialize sparse point corrections. Never overwrite the model or blind records."""
import argparse
import json
from pathlib import Path
from scripts.build_native4 import read_rows, write_rows, digest, save


def correction(old, edit):
    if (edit.get("split")!=old["split"] or edit.get("video_stem")!=old["video_stem"]
            or any(type(edit.get(k)) is not int or edit[k]!=int(old[k])
                   for k in ("frame_id","source_frame","width","height"))):
        raise ValueError("Wrong clip, dimensions, frame identity or split")
    visible=edit.get("visibility")
    if type(visible) is not int or visible not in (0,1):
        raise ValueError("Invalid visibility")
    for axis,side in (("x","width"),("y","height")):
        v=edit.get(axis)
        if visible and (type(v) is not int or not 0<=v<edit[side]):
            raise ValueError("Out-of-range point")
        if not visible and v is not None:
            raise ValueError("Hidden point must have empty coordinates")
    return dict(old,x=edit["x"] if visible else "",y=edit["y"] if visible else "",
                visibility=visible,label_source="user_point_edit",confidence="",is_interpolated=0)


def apply(base,patch,dest):
    data=json.loads(patch.read_text(encoding="utf-8-sig"))
    if data.get("version")!="native04_edits_v1" or not isinstance(data.get("edits"),list) or not data["edits"]:
        raise ValueError("Expected a non-empty Native04 patch")
    by_name={Path(r["path"]).stem:r for r in read_rows(base/"segments.csv")}
    pending={}
    for edit in data["edits"]:
        name=edit.get("video_stem")
        f=edit.get("frame_id")
        if name not in by_name or type(f) is not int or f in pending.setdefault(name,{}):
            raise ValueError("Unknown clip or duplicate key")
        pending[name][f]=edit
    corrected=[]
    for name,edits in pending.items():
        rows=read_rows(base/"provisional"/"tracks"/(name+".csv"))
        for f,edit in edits.items():
            if not 0<=f<len(rows):
                raise ValueError("Frame outside clip")
            corrected.append(correction(rows[f],edit))
    dest.mkdir(parents=True,exist_ok=False)
    for split in ("train","val","test"):
        rows=[r for r in corrected if r["split"]==split]
        if rows:
            write_rows(dest/(split+".csv"),rows)
    save(dest/"manifest.json",dict(source_patch=digest(patch),scope="sparse_only",
                                   count=len(corrected),dataset=digest(base/"segments.csv")))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("base","patch","dest"):
        parser.add_argument(key,type=Path)
    apply(**vars(parser.parse_args()))
