"""Learn retrospective stroke suggestions from ShuttleSet. Never write confirmed labels."""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import json
import math
import shutil

import cv2
import joblib
import numpy as np
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier
from sklearn.metrics import classification_report, f1_score, confusion_matrix
from threadpoolctl import threadpool_limits

from scripts.build_native4 import digest, read_rows, write_rows, save

GROUPS = {
    "网前小球": ("放小球", "勾球"), "挑球": ("挑球", "防守回挑"), "挡小球": ("擋小球",),
    "推球": ("推球",), "高远球": ("長球",), "杀球": ("殺球", "點扣"),
    "吊球": ("切球", "過度切球"), "平抽": ("平球", "後場抽平球", "防守回抽", "小平球"),
    "扑球": ("撲球",),
}
LABEL = {name: group for group, names in GROUPS.items() for name in names}
MIN_SCORE = .65
MIN_MARGIN = .15
VERSION = "shuttleset_positions_v1"


def split_for(match_id):
    return {0: "test", 1: "val"}.get(int(match_id) % 5, "train")


def transform(corners):
    return cv2.getPerspectiveTransform(np.float32(corners), np.float32([[-1,-1],[1,-1],[1,1],[-1,1]]))


def features(matrix, feet, dt):
    """Approximate court-relative zones of hitter, opponent, then opponent on reply."""
    if not .2 <= dt <= 2.53 or any(p is None for p in feet):
        return None
    raw = np.asarray(feet, dtype=float)
    if raw.shape != (3, 2) or not np.isfinite(raw).all():
        return None
    xy = cv2.perspectiveTransform(raw[None], matrix)[0]
    (x,y), (u,v), (a,b) = xy
    if not np.isfinite(xy).all() or np.abs(xy).max() > 1.55 or y*v >= 0 or y*b >= 0:
        return None
    lateral = abs(a-x)
    depth = abs(y-b)
    shift = math.hypot(a-u, b-v)
    return [dt, abs(x), abs(y), abs(u), abs(v), abs(a), abs(b), lateral, depth,
            abs(x-u), abs(a-u), abs(b)-abs(v), shift, shift/dt, depth/dt, lateral/dt]


def rate(rows):
    def seconds(row):
        h,m,s = map(float,row["time"].split(":"))
        return h*3600+m*60+s
    valid = [r for r in rows if r["frame_num"] and r["time"]]
    first,last = valid[0],valid[-1]
    fps = round((float(last["frame_num"])-float(first["frame_num"]))/(seconds(last)-seconds(first)))
    if fps not in (25,30):
        raise ValueError(f"Unexpected frame rate {fps}")
    return fps


def public_pair(a, b, matrix, fps):
    label = LABEL.get(a["type"])
    if (not label or a["rally"] != b["rally"] or not a["rally"]
            or {a["player"],b["player"]} != {"A","B"}):
        return None

    def pos(row, role):
        return [float(row[role+"_location_"+axis]) for axis in "xy"]
    try:
        if float(b["ball_round"]) != float(a["ball_round"])+1:
            return None
        dt = (float(b["frame_num"])-float(a["frame_num"]))/fps
        feet = [pos(a,"player"), pos(a,"opponent"), pos(b,"player")]
    except (TypeError,ValueError):
        return None
    x = features(matrix, feet, dt)
    return (x,label) if x is not None else None


def samples(root):
    inventory = []
    sets = defaultdict(list)
    seen = set()
    for match in read_rows(root/"homography.csv"):
        video = match["video"]
        fold = split_for(match["id"])
        if video in seen:
            raise ValueError("Duplicate match")
        seen.add(video)
        corners = [[float(match[p+"_"+axis]) for axis in "xy"]
                   for p in ("upleft","upright","downright","downleft")]
        matrix = transform(corners)
        files = sorted((root/video).glob("set*.csv"))
        if not files:
            raise FileNotFoundError(root/video)
        for path in files:
            rows = read_rows(path)
            fps = rate(rows)
            pairs = [pair for a,b in zip(rows,rows[1:]) if (pair := public_pair(a,b,matrix,fps))]
            sets[fold].extend(pairs)
            inventory.append(dict(video=video, set_file=path.name, split=fold, samples=len(pairs),
                                  fps=fps, sha256=digest(path)))
    if len({r["sha256"] for r in inventory}) != len(inventory):
        raise ValueError("Duplicate set")
    return {k: tuple(map(np.asarray,zip(*v))) for k,v in sets.items()}, inventory


def predict(model, x):
    probs = model.predict_proba(x)
    indices = np.argsort(-probs,axis=1)[:,:2]
    scores = np.take_along_axis(probs,indices,axis=1)
    keep = (scores[:,0] >= MIN_SCORE) & (scores[:,0]-scores[:,1] >= MIN_MARGIN)
    return model.classes_[indices], scores, keep


def evaluate(model, data):
    x,y = data
    labels, _, keep = predict(model,x)
    top = labels[:,0]
    return dict(n=len(y), accuracy=float(np.mean(top==y)), top2=float(np.mean((labels==y[:,None]).any(axis=1))),
                macro_f1=float(f1_score(y,top,average="macro",labels=list(GROUPS),zero_division=0)),
                suggested=int(keep.sum()), coverage=float(keep.mean()),
                suggested_accuracy=float(np.mean(top[keep]==y[keep])) if keep.any() else None,
                details=classification_report(y,top,output_dict=True,zero_division=0),
                classes=list(GROUPS), confusion=confusion_matrix(y,top,labels=list(GROUPS)).tolist())


def train(root, dest):
    sets, inventory = samples(root)
    write_rows(dest/"stroke_splits.csv",inventory)
    models = {
        "trees": ExtraTreesClassifier(n_estimators=120,max_depth=16,min_samples_leaf=4,n_jobs=4,random_state=42),
        "boost": HistGradientBoostingClassifier(max_iter=90,max_leaf_nodes=23,learning_rate=.12,
                                                l2_regularization=1,early_stopping=False,random_state=42),
    }
    scores = {}
    for name,model in models.items():
        model.fit(*sets["train"])
        scores[name] = evaluate(model,sets["val"])
    chosen = max(scores,key=lambda k:scores[k]["macro_f1"])
    model = models[chosen]
    majority = Counter(sets["train"][1]).most_common(1)[0][0]
    result = dict(version=VERSION, groups=GROUPS, min_score=MIN_SCORE, min_margin=MIN_MARGIN,
                  homography=digest(root/"homography.csv"), samples={k:len(y) for k,(_,y) in sets.items()},
                  matches=dict(Counter(split_for(r["id"]) for r in read_rows(root/"homography.csv"))),
                  selection="validation macro F1", validation=scores, selected=chosen,
                  test=evaluate(model,sets["test"]), majority=majority,
                  majority_test_accuracy=float(np.mean(sets["test"][1]==majority)))
    joblib.dump(model,dest/"strokes.joblib",compress=3)
    save(dest/"stroke_metrics.json",result)
    for name,metric in [*scores.items(),("test "+chosen,result["test"])]:
        print(name,{k:v for k,v in metric.items() if k not in ("details","classes","confusion")},flush=True)
    return model


def ankle_proxy(row):
    # Relative image proxy for retrospective classification only. No metric ground anchor.
    if not row or row["pose_valid"] != "1" or row["is_interpolated"] != "0":
        return None
    points = [p for p in json.loads(row["pose_keypoints_json"])
              if p["name"] in ("left_ankle","right_ankle") and p["confidence"] >= .42]
    if len(points) != 2:
        return None
    return (sum(p["x"] for p in points)/2, float(row["bbox_y2"]))


def connects(a,b):
    return (a["video_stem"] == b["video_stem"] and a["rally_id"] == b["rally_id"]
            and a["source_id"] == b["source_id"] and not a["break_after"]
            and int(a["chain"]) >= 2 and {a["player_id"],b["player_id"]} == {"near","far"}
            and all(r["event_eligibility"] == "eligible" and str(r["serve_hint"]) == "False"
                    and r["suggestion"] != "发球" for r in (a,b)))


def native_pairs(base, events):
    lookup = {s["source_id"]:s for s in read_rows(base/"sources.csv")}
    for tag,source in lookup.items():
        root = base/"provisional"/tag/"annotations"
        info = next(iter(read_rows(root/"shuttle_tracks.csv")))
        scale = np.array([float(info["width"])/800,float(info["height"])/450])
        matrix = transform(np.asarray(json.loads(source["corners_800x450_seed"]))*scale)
        feet = {(r["video_stem"],r["frame_id"],r["player_id"]):ankle_proxy(r)
                for r in read_rows(root/"player_tracks.csv")}
        def at(event,side):
            return feet.get((event["video_stem"],event["candidate_frame"],side))
        rows = [r for r in events if r["source_id"] == tag]
        for a,b in zip(rows,rows[1:]):
            if not connects(a,b):
                continue
            dt = (int(b["candidate_frame"])-int(a["candidate_frame"]))/float(source["fps"])
            x = features(matrix,[at(a,a["player_id"]),at(a,b["player_id"]),at(b,b["player_id"])],dt)
            if x:
                yield a,b,x


def recovered_events(base, dest):
    path = dest/"recovered_candidates.csv"
    if not path.exists():
        return []
    clips = {Path(r["path"]).stem:r for r in read_rows(base/"segments.csv")}
    result = []
    for row in read_rows(path):
        stem = row["video_stem"]
        clip = clips[stem]
        f = int(row["frame"])
        role = {"near":"近端","far":"远端"}[row["side"]]
        note = (f"疑似漏拍，{role}待核。音差 {row['audio_ms']} ms，"
                f"画面速度 {row['in_px']} → {row['out_px']} 像素/帧，"
                f"球与手腕相距 {row['wrist_ratio']} 倍人体框高。")
        result.append(dict(video_stem=stem, rally_id=clip["rally_id"], source_id=clip["source_id"],
                           split=clip["split"], event_id=f"{stem}_f{f:05d}",candidate_frame=f,
                           candidate_timestamp=round(f/30,6),source_frame=int(clip["start_frame"])+f,
                           player_id="", role_hint=row["side"], event_eligibility="not_eligible",
                           classification_eligibility="pending",classification_reject_reason="unreviewed",
                           stroke_class="", review_note=note, proposal="audio_velocity",review_status="pending"))
    return result


def native(base,dest,model):
    source = base/"provisional"
    events = read_rows(source/"events.csv")
    recovered = recovered_events(base,dest)
    extra = defaultdict(list)
    for row in recovered:
        extra[row["video_stem"]].append(row["candidate_frame"])
    pairs = [(a,b,x) for a,b,x in native_pairs(base,events)
             if not any(int(a["candidate_frame"]) < f < int(b["candidate_frame"])
                        for f in extra[a["video_stem"]])]
    if not pairs:
        raise ValueError("No eligible pairs")
    labels,scores,keep = predict(model,np.asarray([x for _,_,x in pairs]))
    records = []
    for (a,b,x),names,values,ok in zip(pairs,labels,scores,keep):
        records.append(dict(event_id=a["event_id"], source_id=a["source_id"], video_stem=a["video_stem"],
                            frame=int(a["candidate_frame"]), reply_frame=int(b["candidate_frame"]),
                            side=a["player_id"], top=str(names[0]), score=round(float(values[0]),5),
                            second=str(names[1]), second_score=round(float(values[1]),5),
                            suggestion=str(names[0]) if ok else "", rule=a["suggestion"],
                            dt=round(x[0],4), status="pending"))
    write_rows(dest/"stroke_suggestions.csv",records)
    hints = {r["event_id"]:r for r in records if r["suggestion"]}
    summary = {}
    for tag in sorted({a["source_id"] for a in events}):
        report = json.loads((source/tag/"webui_report.json").read_text(encoding="utf-8"))
        work = dest/tag
        (work/"annotations").mkdir(parents=True,exist_ok=True)
        for rel in ("rallies.csv","annotations/player_tracks.csv","annotations/shuttle_tracks.csv"):
            shutil.copyfile(source/tag/rel,work/rel)
        report.update(run_dir=str(work.resolve()),stroke_hint_version=VERSION)
        additions = [r for r in recovered if r["source_id"] == tag]
        report["biomechanics"]["events"].extend(additions)
        report["biomechanics"]["events"].sort(key=lambda r:(r["video_stem"],int(r["candidate_frame"])))
        count = Counter()
        for row in report["biomechanics"]["events"]:
            hint = hints.get(row["event_id"])
            if row["event_eligibility"] == "eligible":
                row["review_note"] = ("音画与手腕吻合" if row.get("quality") == "multi" else "球路与手腕吻合")
                if row.get("break_after"):
                    row["review_note"] += "。" + row["break_after"]
            if hint and row["classification_eligibility"] == "pending" and not row["stroke_class"]:
                row["stroke_hint"] = hint
                count[hint["top"]] += 1
        summary[tag] = dict(recovered=len(additions),pairs=sum(r["source_id"] == tag for r in records),
                            suggested=sum(count.values()), distribution=dict(count))
        save(work/"webui_report.json",report)
    save(dest/"native_summary.json",summary)
    print(summary,flush=True)


def visual_check(base,dest,fixture="native4_visual_spots.csv",result_file="native_spot_check.csv"):
    # Incomplete blind visual spot checks. Unknown unmarked frames cannot count as false positives.
    events = read_rows(base/"provisional/events.csv")
    rows = []
    seen = set()
    for spot in read_rows(Path(__file__).resolve().parents[1]/"tests/fixtures"/fixture):
        def error(e):
            return abs(int(e["candidate_frame"])-int(spot["frame"]))
        cand = [r for r in events if r["video_stem"] == spot["video_stem"]
                and r["event_id"] not in seen and error(r) <= 5]
        event = min(cand,key=error,default={})
        if event:
            seen.add(event["event_id"])
        side = event.get("player_id","")
        rows.append(dict(spot, candidate_frame=event.get("candidate_frame",""), player_id=side,
                         result=("missing" if not event else "unknown" if not side else
                                 "matched" if side == spot["side"] else "wrong_side")))
    recovered_events_cache = recovered_events(base,dest)
    for r in rows:
        options = [e for e in recovered_events_cache if e["video_stem"] == r["video_stem"]
                   and abs(int(r["frame"])-e["candidate_frame"])<=5]
        r["extra_frame"] = options[0]["candidate_frame"] if options else ""
        r["extra_side"] = options[0]["role_hint"] if options else ""
    write_rows(dest/result_file,rows)
    print(Counter(r["result"] for r in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base",type=Path,default=Path("runs/native4_v1"))
    parser.add_argument("--shuttleset",type=Path,default=Path("runs/low_angle_eval/public/ShuttleSet/set"))
    args = parser.parse_args()
    dest = args.base/"validated_experiments"
    dest.mkdir(exist_ok=True,parents=True)
    with threadpool_limits(4):
        model = train(args.shuttleset,dest)
        native(args.base,dest,model)
    visual_check(args.base,dest)
    visual_check(args.base,dest,"native4_extra_spots.csv","extra_spot_check.csv")


if __name__ == "__main__":
    main()
