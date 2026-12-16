"""Retrospective stroke recognition from the outgoing flight, return position and optional previous flight."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import joblib
import numpy as np
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier
from threadpoolctl import threadpool_limits

from scripts.build_native4 import digest, read_rows, write_rows, save
from scripts.native4_strokes import (evaluate, features, predict, public_pair, rate,
                                     split_for, transform, samples, ankle_proxy, connects)
from scripts.native4_zoom import read_json


def return_position(matrix, feet):
    """Only compare the hitter's own two foot positions. No shuttle projection."""
    if any(p is None for p in feet):
        return None
    raw = np.asarray(feet,dtype=float)
    if not np.isfinite(raw).all():
        return None
    xy = cv2.perspectiveTransform(raw[None],matrix)[0]
    (x,y),(u,v) = xy
    if not np.isfinite(xy).all() or np.abs(xy).max()>1.55 or y*v<=0:
        return None
    return [abs(u),abs(v),abs(u)-abs(x),abs(v)-abs(y),abs(x-u),np.hypot(x-u,y-v)]


def extend(current, previous=None, recovery=None):
    # -9 represents an explicitly missing block; real values in these blocks cannot equal it.
    prior = (previous + [previous[0]/current[0], previous[0]+current[0],
                         current[2]-previous[4],current[8]-previous[8]]) if previous else [-9.]*20
    return current + [int(bool(previous))] + prior + [int(bool(recovery))] + (recovery or [-9.]*6)


def zone(row,role):
    try:
        return [float(row[role+"_location_"+axis]) for axis in "xy"]
    except (KeyError,TypeError,ValueError):
        return None


def prior_pair(p,a,matrix,fps):
    if (not p or p["rally"]!=a["rally"] or {p["player"],a["player"]}!={"A","B"}):
        return None
    try:
        if float(p["ball_round"])+1 != float(a["ball_round"]):
            return None
        elapsed = (float(a["frame_num"])-float(p["frame_num"]))/fps
    except (TypeError,ValueError):
        return None
    return features(matrix,[zone(p,"player"),zone(p,"opponent"),zone(a,"player")],elapsed)


def sequence_samples(root):
    folds = defaultdict(list)
    for match in read_rows(root/"homography.csv"):
        fold = split_for(match["id"])
        corners = [[float(match[p+"_"+axis]) for axis in "xy"]
                   for p in ("upleft","upright","downright","downleft")]
        matrix = transform(corners)
        for path in sorted((root/match["video"]).glob("set*.csv")):
            rows = read_rows(path)
            fps = rate(rows)
            for i,(a,b) in enumerate(zip(rows,rows[1:])):
                pair = public_pair(a,b,matrix,fps)
                if not pair:
                    continue
                x,y = pair
                prev = prior_pair(rows[i-1],a,matrix,fps) if i else None
                recovery = return_position(matrix,[zone(a,"player"),zone(b,"opponent")])
                folds[fold].append((extend(x,prev,recovery),y))
    return {k:tuple(map(np.asarray,zip(*v))) for k,v in folds.items()}


def compact(m):
    return {k:round(v,4) for k,v in dict(accuracy=m["accuracy"],macro=m["macro_f1"],
            drive=m["details"]["平抽"]["f1-score"],kill=m["details"]["扑球"]["f1-score"],
            coverage=m["coverage"],selected=m["suggested_accuracy"] or 0).items()}


def gated(model,data,threshold):
    x,y = data
    labels,scores,_ = predict(model,x)
    selected = (scores[:,0]>=threshold) & (scores[:,0]-scores[:,1]>=.15)
    return dict(n=int(selected.sum()),coverage=float(selected.mean()),
                accuracy=float((labels[selected,0]==y[selected]).mean()) if selected.any() else None)


def choose_threshold(model,data,target):
    # Freeze on validation. Retain at least 10% to avoid a tiny, uninformative subset.
    labels,scores,_ = predict(model,data[0])
    for threshold in np.arange(65,100)/100:
        mask = (scores[:,0]>=threshold) & (scores[:,0]-scores[:,1]>=.15)
        if mask.mean()>=.10 and np.mean(labels[mask,0]==data[1][mask])>=target:
            return float(threshold)
    raise ValueError("No threshold meets validation target")


def train(root,folder):
    original,inventory = samples(root)
    data = sequence_samples(root)
    for fold,(x,y) in data.items():
        if not (np.array_equal(x[:,:16],original[fold][0]) and np.array_equal(y,original[fold][1])):
            raise ValueError("Samples changed between models")
    write_rows(folder/"stroke_splits.csv",inventory)
    config = dict(n_estimators=120,max_depth=16,min_samples_leaf=4,n_jobs=4,random_state=42)
    base = ExtraTreesClassifier(**config).fit(*original["train"])
    baseline = evaluate(base,original["val"])
    print("baseline",compact(baseline),flush=True)
    x,y = data["train"]
    rng = np.random.default_rng(42)
    # Training-only masking models clips with a missing approach or an occluded player.
    x = x.copy()
    missing = rng.random(len(x))<.30
    x[missing,16],x[missing,17:37] = 0,-9
    missing = rng.random(len(x))<.12
    x[missing,37],x[missing,38:] = 0,-9
    frequencies = Counter(y)
    models = {}
    validation = {}
    for kind in ("trees","boost"):
        for power in (0,.35,.65):
            name = f"{kind}_{power}"
            model = (ExtraTreesClassifier(**config) if kind=="trees" else
                     HistGradientBoostingClassifier(max_iter=90,max_leaf_nodes=23,learning_rate=.12,
                         l2_regularization=1,early_stopping=False,random_state=42))
            weights = np.array([frequencies[label]**(-power) for label in y])
            model.fit(x,y,sample_weight=weights/weights.mean())
            models[name] = model
            metric = validation[name] = evaluate(model,data["val"])
            print(name,compact(metric),flush=True)
    feasible = [name for name,m in validation.items() if m["accuracy"]>=baseline["accuracy"]-.015
                and m["macro_f1"]>=baseline["macro_f1"] and all(
                    m["details"][k]["f1-score"]>=baseline["details"][k]["f1-score"] for k in ("扑球","平抽"))]
    if not feasible:
        raise ValueError("No model passed validation")
    chosen = max(feasible,key=lambda k:validation[k]["macro_f1"])
    model = models[chosen]
    threshold = choose_threshold(model,data["val"],baseline["suggested_accuracy"])
    old = evaluate(base,original["test"])
    new = evaluate(model,data["test"])
    print("test",chosen,compact(old),compact(new),flush=True)
    joblib.dump(model,folder/"context.joblib",compress=3)
    save(folder/"context_metrics.json",dict(chosen=chosen,validation=validation,baseline_val=baseline,
         threshold=threshold,gate_val=gated(model,data["val"],threshold),gate_test=gated(model,data["test"],threshold),
         baseline_test=old,test=new,weights=digest(folder/"context.joblib"),homography=digest(root/"homography.csv")))
    return model


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path("runs/low_angle_eval/public/ShuttleSet/set"))
    parser.add_argument("--base",type=Path,default=Path("runs/native4_v1"))
    args=parser.parse_args()
    dest=args.base/"contact_v2"
    dest.mkdir(exist_ok=True,parents=True)
    with threadpool_limits(4):
        train(args.root,dest)
