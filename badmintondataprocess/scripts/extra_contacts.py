"""Indonesia highlights. Generate experimental contacts without promoting any label or re-timing video."""
from collections import Counter
import argparse
import json
from pathlib import Path
import cv2

from scripts.build_native4 import digest,read_rows,write_rows,save,pose_model
from scripts.native4_contacts import proposals,extra_turns,evidence
from scripts.native4_package import qualify,suggest,notes,player_row
from badminton_data_process.webui.coach_media import metadata,onsets,read_audio

SOURCE="1a495fa4f6d24693f63c80c32a6939df4c2f4679ce61769374dc0cd7dc162520"
# Checked visually at the middle of each source cut. Keep the identities tied to its exact intervals.
NEAR_LOH={144,471,1621,2862,5098,6546,11294}
NEAR_AXELSEN={7494,9030,13683,15906,17301,20612,21910}


def normalize(tracks,hz):
    # Only the velocity-rule proposal clock runs at 30 Hz. No synthetic observations.
    if hz<30:raise ValueError("Require >=30 fps for this proposal clock")
    frames=[round(i*hz/30) for i in range(len(tracks)) if round(i*hz/30)<len(tracks)]
    return frames,[dict(tracks[f],frame_id=str(j)) for j,f in enumerate(frames)]


def candidates(path,clip,tracks,model):
    hz,n=metadata(path)
    if n!=len(tracks) or abs(hz-50)>.01:raise ValueError(path)
    mapping,dense=normalize(tracks,hz)
    audio=list(onsets(read_audio(dict(path=path,source=None,length=n/hz,start=0)))*30)
    hits=proposals(dense,audio)
    hits=sorted(hits+extra_turns(dense,hits,audio),key=lambda e:e["frame"])
    for hit in hits:
        hit["tick"]=hit["frame"]
        hit["frame"]=mapping[hit["tick"]]
    evidence(path,hits,model)
    for hit in hits:
        hit["frame"]=hit["tick"]
    qualify(hits,audio,path.stem,clip["rally_id"],dense)
    suggest(hits,dense)
    for hit in hits:
        hit["frame"]=mapping[hit["tick"]]
    return hits


def build(base):
    source=base/"d3"
    work=base/"experiments"/"d3"
    meta=json.loads((source/"manifest.json").read_text(encoding="utf8"))
    if meta["source_sha256"]!=SOURCE:raise ValueError("Source not reviewed")
    dest=work/"annotations";dest.mkdir(exist_ok=True,parents=True)
    folder=work/"pose";folder.mkdir(exist_ok=True)
    cv2.setNumThreads(1)
    model=pose_model()
    clips=read_rows(source/"blind_segments.csv")
    cases,players,all_tracks=[],[],[]
    roles={}
    for clip in clips:
        path=Path(clip["output_path"])
        rid=clip["rally_id"];start=int(clip["start_frame"])
        if start not in NEAR_AXELSEN|NEAR_LOH:raise ValueError("New clip needs kit review")
        roles[path.stem]=dict(index=int(start in NEAR_AXELSEN),reason="片段中点服装复核")
        file=work/"tracks"/(path.stem+".csv")
        info=json.loads(file.with_suffix(".json").read_text(encoding="utf8"))
        if info["source"]!=digest(path):raise ValueError("Stale tracks")
        rows=read_rows(file)
        if any(int(row["frame_id"])!=i or int(row["source_frame"])!=start+i for i,row in enumerate(rows)):
            raise ValueError("Track clock does not match")
        all_tracks.extend(rows)
        result=folder/(path.stem+".json")
        stamp=dict(track=digest(file),detector=digest(Path(model.det_model.onnx_model)),
                   pose=digest(Path(model.pose_model.onnx_model)),clock="nearest30_from50_v1")
        if not result.exists() or json.loads(result.read_text(encoding="utf8"))["stamp"]!=stamp:
            save(result,dict(stamp=stamp,hits=candidates(path,clip,rows,model)))
        hits=json.loads(result.read_text(encoding="utf8"))["hits"]
        for i,h in enumerate(hits):
            f=h["frame"]
            count=Counter(p["side"] for p in h["players"])
            for person in h["players"]:
                if count[person["side"]]==1:
                    row=player_row(path.stem,rid,h,person)
                    row.update(timestamp=f/50)
                    players.append(row)
            approved=h["quality"]!="review" and not h["serve_motion"]
            side=h["side"] if approved else ""
            following=hits[i+1] if i+1<len(hits) else None
            step=dict(side=side,frame=f,level=h["state"] if approved else "",source="新机位待核",
                      reason=h["basis"],shot=h["suggestion"] if approved else "",
                      stop=h.get("break_after","") if following else "片段结束",
                      next_frame=following["frame"] if following else None)
            cases.append(dict(video_stem=path.stem,rally_id=rid,event_id=f"{path.stem}_f{f:05d}",
                         source_id="d3",source_frame=start+f,candidate_frame=f,candidate_timestamp=f/50,
                         player_id=side,event_eligibility="not_eligible",classification_eligibility="pending",
                         stroke_class="",classification_reject_reason="unreviewed",review_note=notes(h),
                         serve_hint=h["serve_motion"],proposal=h.get("proposal","velocity"),exchange=step))
        print(path.stem,len(hits),sum(bool(h["state"]) for h in hits),flush=True)
    write_rows(work/"rallies.csv",clips)
    write_rows(dest/"player_tracks.csv",players)
    write_rows(dest/"shuttle_tracks.csv",all_tracks)
    turns=[k for (prior,a),(k,b) in zip(roles.items(),list(roles.items())[1:]) if a["index"]!=b["index"]]
    report=dict(run_dir=str(work.resolve()),run_id="d3",native04_provisional=True,
                exchange_version="extra50_screen",exchange_fps=50,players=[],
                player_map=dict(names=["骆建佑","安赛龙"],by_stem=roles,turns=turns),
                biomechanics={"events":cases})
    save(work/"webui_report.json",report)
    print(len(all_tracks),len(cases),len(players))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base",type=Path,default=Path("runs/extra7"))
    build(parser.parse_args().base)
