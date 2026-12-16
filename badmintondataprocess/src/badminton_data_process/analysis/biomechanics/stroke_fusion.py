"""Optional review classifier using measured shuttle, pose and racket geometry."""
from __future__ import annotations

import math
from collections import Counter

import numpy as np

from . import stroke_training as flight
from .events import _float, _int, _points

VERSION = "low_angle_strokes_v2"
POSE = ["wrist_height", "reach", "elbow_height", "arm_extension", "trunk_lean",
        "stance", "wrist_rise_before", "wrist_rise_after"]
RACKET = ["head_height", "shaft_rise", "shaft_width", "head_gap"]
FEATURES = flight.FEATURES + POSE + RACKET
BLOCKS = {"flight": len(flight.FEATURES), "flight_pose": len(flight.FEATURES + POSE),
          "flight_pose_racket": len(FEATURES)}


def _xy(points, name):
    p = points.get(name)
    return np.array([p.x, p.y]) if p else None


def _arm(points, ball):
    choices = []
    for side in ("left", "right"):
        wrist = _xy(points, side + "_wrist")
        shoulder = _xy(points, side + "_shoulder")
        if wrist is not None and shoulder is not None:
            choices.append((math.dist(wrist, ball), side, wrist, shoulder))
    return min(choices) if choices else None


class FusionIndex(flight.FlightFeatures):
    def __init__(self, players, shuttles, events):
        super().__init__(players, shuttles)
        self.rackets = {}
        for row in events:
            frame = _int(row.get("candidate_frame"))
            if frame is not None and row.get("racket_source") in {"RacketVision", "ellipse_shaft"}:
                self.rackets[(*flight.group(row), row["player_id"]), frame] = row

    def _motion(self, key, frame, time, side, wrist_y, scale, direction):
        target = time + .1 * direction
        candidates = []
        for offset in range(1, 25):
            player = self.players.get((key, frame + direction * offset))
            t = _float(player.get("timestamp")) if player else None
            if t is not None and abs(t - target) <= .04:
                candidates.append((abs(t - target), offset, player))
        for _, _, player in sorted(candidates):
            point = _points(player, .35).get(side + "_wrist")
            if point:
                return direction * (wrist_y - point.y) / scale
        return None

    def extract(self, row, frame):
        key = (*flight.group(row), row["player_id"])
        player = self.players.get((key, frame))
        observation = self.balls[flight.group(row)].get(frame)
        if not player or observation is None:
            return None
        trajectory = super().extract(row, frame)
        features = (trajectory or [None] * len(flight.FEATURES)) + [None] * (len(POSE) + len(RACKET))
        t, x, y = observation
        points = _points(player, .35)
        arm = _arm(points, (x, y))
        scale = self.scale[key]
        if not arm or arm[0] > .60 * scale:
            return features if trajectory else None
        _, side, wrist, shoulder = arm
        elbow = _xy(points, side + "_elbow")
        hip = _xy(points, side + "_hip")
        left = _xy(points, "left_ankle")
        right = _xy(points, "right_ankle")
        arm_length = math.dist(wrist, elbow) + math.dist(shoulder, elbow) if elbow is not None else 0.
        features[len(flight.FEATURES):BLOCKS["flight_pose"]] = [
            (shoulder[1] - wrist[1]) / scale, abs(wrist[0] - shoulder[0]) / scale,
            (shoulder[1] - elbow[1]) / scale if elbow is not None else None,
            math.dist(shoulder, wrist) / arm_length if arm_length else None,
            abs(shoulder[0] - hip[0]) / scale if hip is not None else None,
            abs(left[0] - right[0]) / scale if left is not None and right is not None else None,
            *(self._motion(key, frame, t, side, wrist[1], scale, d) for d in (-1, 1))]
        # Corrections to the frame or player invalidate the original racket association.
        racket = self.rackets.get((key, frame), {})
        hx, hy = (_float(racket.get("racket_head_" + axis)) for axis in "xy")
        if (hx is not None and hy is not None and racket.get("racket_hand") == side
                and math.dist((hx, hy), (x, y)) <= .20 * scale
                and .06 <= math.dist(wrist, (hx, hy)) / scale <= .65):
            features[-len(RACKET):] = [(shoulder[1] - hy) / scale, (wrist[1] - hy) / scale,
                                       abs(hx - wrist[0]) / scale, math.dist((hx, hy), (x, y)) / scale]
        return features


def _forest(x, labels):
    from sklearn.ensemble import ExtraTreesClassifier

    weights = {label: count ** -.5 for label, count in Counter(labels).items()}
    classifier = ExtraTreesClassifier(n_estimators=96, min_samples_leaf=3, random_state=42,
                                      class_weight=weights)
    classifier.fit(x, labels)
    # Store split nodes and terminal distributions as plain data. No executable pickle.
    trees = []
    for estimator in classifier.estimators_:
        tree = estimator.tree_
        nodes = []
        for i in range(tree.node_count):
            if tree.children_left[i] == -1:
                counts = tree.value[i, 0]
                nodes.append([-1, *(counts / counts.sum()).tolist()])
            else:
                nodes.append([int(tree.feature[i]), float(tree.threshold[i]),
                              int(tree.children_left[i]), int(tree.children_right[i])])
        trees.append(nodes)
    return dict(classes=classifier.classes_.tolist(), trees=trees)


def _vote(model, x):
    votes = np.zeros(len(model["classes"]))
    x = x.astype(np.float32)
    for tree in model["trees"]:
        i = 0
        while True:
            node = tree[i]
            if node[0] == -1:
                votes += node[1:]
                break
            child = node[2] if x[node[0]] <= node[1] else node[3]
            if child <= i:
                raise ValueError("Invalid tree branch")
            i = child
    if not model["trees"]:
        raise ValueError("Missing trees")
    best = int(votes.argmax())
    return model["classes"][best], round(float(votes[best] / len(model["trees"])), 4)


def _fit(rows, width, estimator):
    # Unobserved coordinates contribute zero after training-fold centering.
    x = np.array([r[2][:width] for r in rows], dtype=float)
    valid = np.isfinite(x)
    usable = valid.sum(axis=0) >= 2
    x[:, ~usable] = np.nan
    means = np.nansum(x, axis=0) / np.maximum(valid.sum(axis=0), 1)
    x = np.where(np.isfinite(x), x, means)
    if estimator == "extra_trees":
        model = _forest(x, [label for _, label, _ in rows])
        model["mean"] = means.tolist()
    elif estimator == "logistic":
        model = flight._fit([(group, label, values) for (group, label, _), values in zip(rows, x)])
    else:
        raise ValueError(f"Unsupported estimator {estimator}")
    return dict(model, available=usable.tolist())


def classify(model, features):
    if features is None:
        return None
    x = np.array(features[:len(model["mean"])], dtype=float)
    valid = np.isfinite(x) & np.array(model["available"])
    if not valid.any():
        return None
    filled = np.where(valid, x, model["mean"])
    return _vote(model, filled) if "trees" in model else flight.predict(model, filled)


def _subset(rows, width):
    return [row for row in rows if any(x is not None for x in row[2][:width])]


def evaluate(rows, *, estimator, on_prediction=None):
    """Compare on all measurable cases and separately on common flight-covered cases."""
    scores = {}
    groups = sorted({r[0] for r in rows})
    for name, width in BLOCKS.items():
        available = _subset(rows, width)
        confusion = {}
        common_correct = common_total = 0
        folds = []
        for held in groups:
            training = [r for r in available if r[0] != held]
            if len({r[1] for r in training}) < 2:
                continue
            model = _fit(training, width, estimator)
            correct = total = 0
            for index, (group, label, features) in enumerate(rows):
                if group != held or not (result := classify(model, features)):
                    continue
                predicted = result[0]
                if on_prediction is not None:
                    on_prediction(index, name, *result)
                confusion.setdefault(label, Counter())[predicted] += 1
                total += 1
                correct += int(predicted == label)
                if features[0] is not None:
                    common_total += 1
                    common_correct += int(predicted == label)
            folds.append(dict(group=held, correct=correct, evaluated=total))
        recalls = [counts[label] / sum(counts.values()) for label, counts in confusion.items()]
        scores[name] = dict(correct=sum(f["correct"] for f in folds),
                            macro_recall=sum(recalls) / len(recalls) if recalls else None,
                            evaluated=sum(f["evaluated"] for f in folds), total=len(rows),
                            flight_subset=dict(correct=common_correct, evaluated=common_total),
                            confusion=confusion, folds=folds)
    return scores


def fit_rows(rows, *, source, skipped, split, estimator="logistic", on_prediction=None):
    counts = Counter(row[1] for row in rows)
    groups = sorted({row[0] for row in rows})
    if len(counts) < 2 or len(groups) < 2:
        raise ValueError("Need usable annotations for at least two stroke classes and two groups")
    scores = evaluate(rows, estimator=estimator, on_prediction=on_prediction)
    return dict(version=VERSION, features=FEATURES, source=source, classes_count=dict(counts),
                groups=groups, skipped=skipped, split=split, ablation=scores, estimator=estimator,
                coverage={k: sum(row[2][i] is not None for row in rows)
                          for k, i in (("flight", 0), ("pose", len(flight.FEATURES)),
                                       ("racket", -len(RACKET)))}, **_fit(rows, len(FEATURES), estimator))


def train(annotations, players, shuttles, events, *, draft=False, estimator="logistic"):
    index = FusionIndex(players, shuttles, events)
    rows, skipped = flight.training_rows(annotations, index, draft=draft)
    return fit_rows(rows, source="assistant_draft" if draft else "accepted", skipped=skipped,
                    split="leave_one_rally_out", estimator=estimator)


def suggest(model, index, event):
    if (model.get("source") != "accepted" or model.get("version") != VERSION
            or model.get("features") != FEATURES or flight.group(event) in map(tuple, model["groups"])):
        return None
    frame = _int(event.get("candidate_frame"))
    result = classify(model, index.extract(event, frame)) if frame is not None else None
    if result and math.isfinite(result[1]) and result[1] >= .60:
        return result[0]
    return None
