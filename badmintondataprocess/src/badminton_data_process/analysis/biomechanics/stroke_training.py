"""Role-independent low-angle stroke suggestions from reviewed image trajectories."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
from statistics import median

import numpy as np

from badminton_data_process.core.io import read_csv_rows, write_json
from .events import _bbox_height, _float, _int, _shuttle_is_observed, _true

VERSION = "low_angle_strokes_v1"
BINS = ((-.18, -.04), (.02, .12), (.12, .22), (.22, .34))
FEATURES = ["contact_height"] + [f"{name}_{i}" for i in range(len(BINS))
                                  for name in ("travel", "rise", "observed")]


def group(row):
    return str(row["video_stem"]), str(row["rally_id"])


class FlightFeatures:
    def __init__(self, players, shuttles):
        self.heights = defaultdict(list)
        self.players = {}
        self.balls = defaultdict(dict)
        for row in players:
            key = (*group(row), row["player_id"])
            if not _true(row.get("is_interpolated")) and (height := _bbox_height(row)):
                self.players[key, _int(row.get("frame_id"))] = row
                self.heights[key].append(height)
        self.scale = {key: median(values) for key, values in self.heights.items()}
        for row in shuttles:
            if not _shuttle_is_observed(row, .15):
                continue
            sample = tuple(_float(row.get(k)) for k in ("timestamp", "x", "y"))
            if None not in sample:
                self.balls[group(row)][_int(row.get("frame_id"))] = sample

    def extract(self, row, frame):
        key = (*group(row), row["player_id"])
        player = self.players.get((key, frame))
        balls = self.balls[group(row)]
        if player is None or frame not in balls:
            return None
        time, x, y = balls[frame]
        height = self.scale[key]
        features = [(float(player["bbox_y2"]) - y) / height]
        bins = [[] for _ in BINS]
        for index in range(frame - 32, frame + 65):
            if index not in balls:
                continue
            t, u, v = balls[index]
            for values, (start, stop) in zip(bins, BINS):
                if start <= t - time < stop:
                    values.append((abs(u - x) / height, (y - v) / height))
        if len(bins[1]) < 2 or max(map(len, bins[2:])) < 2:
            return None
        for values in bins:
            if len(values) < 2:
                features.extend([0., 0., 0.])
                continue
            dx, dy = map(median, zip(*values))
            if max(dx, abs(dy)) > 3.5:
                return None
            features.extend([dx, dy, 1.])
        return features


def training_rows(annotations, index, *, draft=False):
    from .bst import STROKE_GROUP_LABELS

    rows = []
    skipped = Counter()
    seen = set()
    for row in annotations:
        if row.get("split") == "holdout":
            raise ValueError("Independent holdout annotations cannot be used for training")
        if row.get("review_status") != ("assistant_draft" if draft else "accepted"):
            skipped["unreviewed_or_rejected"] += 1
            continue
        label = row.get("stroke_class")
        if label not in STROKE_GROUP_LABELS or row.get("player_id") not in {"near", "far"}:
            skipped["invalid_label_or_role"] += 1
            continue
        frame = _int(row.get("reference_frame"))
        if frame is None or frame < 0:
            skipped["invalid_frame"] += 1
            continue
        identity = (*group(row), frame)
        if identity in seen:
            raise ValueError(f"Duplicate annotation for {identity}")
        seen.add(identity)
        features = index.extract(row, frame)
        if features is None:
            skipped["insufficient_observations"] += 1
            continue
        rows.append((group(row), label, features))
    return rows, dict(skipped)


def _fit(rows):
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler

    x = np.asarray([r[2] for r in rows])
    scaler = StandardScaler().fit(x)
    classifier = LogisticRegression(class_weight="balanced", max_iter=500)
    classifier.fit(scaler.transform(x), [r[1] for r in rows])
    return dict(classes=classifier.classes_.tolist(), mean=scaler.mean_.tolist(), scale=scaler.scale_.tolist(),
                coefficients=classifier.coef_.tolist(), intercept=classifier.intercept_.tolist())


def predict(model, features):
    x = (np.asarray(features) - model["mean"]) / model["scale"]
    scores = np.asarray(model["coefficients"]) @ x + model["intercept"]
    if len(scores) == 1:
        scores = np.array([0., scores[0]])
    probabilities = np.exp(scores - scores.max())
    best = int(scores.argmax())
    return model["classes"][best], round(float(probabilities[best] / probabilities.sum()), 4)


def train(annotations, players, shuttles, *, draft=False):
    rows, skipped = training_rows(annotations, FlightFeatures(players, shuttles), draft=draft)
    counts = Counter(row[1] for row in rows)
    groups = sorted({row[0] for row in rows})
    if len(counts) < 2 or len(groups) < 2:
        raise ValueError("Need usable annotations for at least two stroke classes and two rallies")
    # All normalization and fitting is repeated inside each training fold.
    correct = evaluated = 0
    for held in groups:
        fold = [r for r in rows if r[0] != held]
        if len({r[1] for r in fold}) < 2:
            continue
        model = _fit(fold)
        for identity, label, features in rows:
            if identity == held:
                correct += int(predict(model, features)[0] == label)
                evaluated += 1
    return dict(version=VERSION, features=FEATURES, source="assistant_draft" if draft else "accepted",
                classes_count=dict(counts), groups=groups, skipped=skipped,
                leave_one_rally_out=dict(correct=correct, evaluated=evaluated, total=len(rows)), **_fit(rows))


def suggest(model, index, event):
    """Never feed training rallies or draft models back into the review suggestions."""
    if (model.get("source") != "accepted" or model.get("version") != VERSION
            or model.get("features") != FEATURES or group(event) in map(tuple, model["groups"])):
        return None
    frame = _int(event.get("candidate_frame"))
    values = index.extract(event, frame) if frame is not None else None
    if values is None:
        return None
    label, confidence = predict(model, values)
    return label if math.isfinite(confidence) and confidence >= .60 else None


def main(argv=None):
    parser = argparse.ArgumentParser(description="Train low-angle review suggestions from corrected contacts.")
    for key in ("annotations", "players", "shuttles", "model"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--assistant-draft", action="store_true", help="Isolated draft experiment, no UI use.")
    parser.add_argument("--events", type=Path, help="Include pose and aligned racket features from events CSV.")
    parser.add_argument("--estimator", choices=("logistic", "extra_trees"), default="logistic")
    args = parser.parse_args(argv)
    if args.estimator == "extra_trees" and not args.events:
        parser.error("--estimator extra_trees requires --events")
    if args.events and not args.events.is_file():
        parser.error(f"Events file not found: {args.events}")
    with args.annotations.open(encoding="utf-8-sig", newline="") as handle:
        annotations = list(csv.DictReader(handle))
    try:
        players, shuttles = read_csv_rows(args.players), read_csv_rows(args.shuttles)
        if args.events:
            from . import stroke_fusion
            model = stroke_fusion.train(annotations, players, shuttles, read_csv_rows(args.events),
                                        draft=args.assistant_draft, estimator=args.estimator)
        else:
            model = train(annotations, players, shuttles, draft=args.assistant_draft)
    except ValueError as exc:
        parser.error(str(exc))
    write_json(args.model, model)
    print(json.dumps({k: model[k] for k in ("source", "classes_count", "skipped", "leave_one_rally_out",
                                             "coverage", "ablation") if k in model}))
    return 0
