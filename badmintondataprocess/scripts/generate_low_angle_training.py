"""Generate isolated low-angle experiments from ShuttleSet shot pairs.

The original labels and player locations are real. Camera, flight, contact
heights and timing are sampled assumptions. No measured ball track is implied.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import gzip
from pathlib import Path

import cv2
import numpy as np

from badminton_data_process.analysis.biomechanics.stroke_training import (
    FEATURES, VERSION, FlightFeatures, _fit,
)
from badminton_data_process.core.io import read_csv_rows, write_json


TYPES = {"長球": "clear", "挑球": "lift", "切球": "slice", "平球": "drive", "放小球": "net_drop"}
# Ranges used to generate varied training hypotheses, not measured athlete parameters.
# Each row contains start height, end height, duration and arch above the chord.
RANGES = {
    "clear": ((1.9, 2.9), (1.5, 2.7), (1., 1.9), (1.6, 4.)),
    "lift": ((.3, 1.4), (1.6, 2.7), (.85, 1.8), (1.3, 4.)),
    "slice": ((1.9, 2.9), (.35, 1.5), (.45, 1.1), (.05, .75)),
    "drive": ((1., 2.), (.85, 2.), (.34, .74), (.08, .56)),
    "net_drop": ((.45, 1.65), (.4, 1.6), (.42, .95), (.3, 1.)),
}


def floor_position(row, transform):
    x, y = float(row["player_location_x"]), float(row["player_location_y"])
    X, Y, W = transform @ np.array([x, y, 1.])
    if abs(W) < 1e-6:
        raise ValueError("Degenerate court")
    return np.array([X/W, Y/W])


def shot_pairs(root):
    for entry in read_csv_rows(root / "homography.csv"):
        corners = [[float(entry[key + "_x"]), float(entry[key + "_y"])]
                   for key in ("upleft", "upright", "downright", "downleft")]
        court = [[-3.05, -6.7], [3.05, -6.7], [3.05, 6.7], [-3.05, 6.7]]
        transform = cv2.getPerspectiveTransform(np.float32(corners), np.float32(court))
        for path in sorted((root / entry["video"]).glob("set*.csv")):
            rows = read_csv_rows(path)
            for a, b in zip(rows, rows[1:]):
                if (a["type"] not in TYPES or a["rally"] != b["rally"]
                        or a["player"] == b["player"] or a.get("flaw") or b.get("flaw")):
                    continue
                try:
                    if float(b["ball_round"]) != float(a["ball_round"]) + 1:
                        continue
                    start, end = floor_position(a, transform), floor_position(b, transform)
                except (TypeError, ValueError):
                    continue
                if not (start[1] * end[1] < 0 and (np.abs([start, end]) < [4., 8.]).all()):
                    continue
                identity = (entry["id"], path.stem, a["rally"], a["ball_round"])
                yield TYPES[a["type"]], identity, start, end


def camera(rng):
    # Pinhole projection from the baseline or sideline, facing the court center.
    angle = rng.uniform(.1, 1.48)
    origin = np.array([rng.choice([-1, 1]) * np.sin(angle), np.cos(angle), 0.]) * rng.uniform(12., 18.)
    origin[2] = rng.uniform(1.2, 3.1)
    forward = np.array([0., 0., 1.6]) - origin
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, [0., 0., 1.])
    right /= np.linalg.norm(right)
    basis = np.stack([right, np.cross(forward, right), forward])
    focal = rng.uniform(980, 1450)

    def project(xyz):
        p = (xyz - origin) @ basis.T
        return p[..., :2] / p[..., 2:] * focal + np.array([960., 540.])
    return project


def simulate(label, start, end, rng):
    z0, z1, duration, arch = [rng.uniform(*bounds) for bounds in RANGES[label]]
    drag = rng.uniform(.3, 2.2)
    net_fraction = start[1] / (start[1] - end[1])
    net_t = np.expm1(net_fraction * np.log1p(drag)) / drag

    def height(t):
        return z0 + (z1-z0)*t + 4 * arch * t * (1-t)

    if height(net_t) < 1.55:
        return None
    project = camera(rng)
    fps = int(rng.choice([25, 30, 50, 60]))
    times = np.arange(round(fps * .34) + 1) / fps
    t = times / duration
    xy = start + (end-start) * (np.log1p(drag*t) / np.log1p(drag))[:, None]
    samples = project(np.column_stack([xy, height(t)]))
    samples += rng.normal(0, 2.5, samples.shape)
    common = dict(video_stem="synthetic", rally_id="0")
    balls = [dict(common, frame_id=i, timestamp=times[i], x=x, y=y, confidence=1, visibility=1)
             for i, (x, y) in enumerate(samples)
             if 0 <= x < 1920 and 0 <= y < 1080 and (not i or rng.random() > .12)]
    foot = project(np.r_[start, 0.])[1]
    top = project(np.r_[start, rng.uniform(1.58, 1.98)])[1]
    player = dict(common, player_id="near" if start[1] > 0 else "far", frame_id=0,
                  bbox_y1=top, bbox_y2=foot)
    features = FlightFeatures([player], balls).extract(player, 0)
    return (fps, samples.round(2), {b["frame_id"] for b in balls}, features) if features else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shuttleset", type=Path, help="ShuttleSet/set directory")
    parser.add_argument("output", type=Path)
    parser.add_argument("--per-class", type=int, default=500)
    parser.add_argument("--seed", type=int, default=621)
    args = parser.parse_args()
    if args.per_class < 1:
        parser.error("--per-class must be positive")
    rng = np.random.default_rng(args.seed)
    groups = defaultdict(list)
    for label, identity, start, end in shot_pairs(args.shuttleset):
        groups[label].append((identity, start, end))
    if not groups:
        parser.error("No usable pairs in the supplied ShuttleSet directory")
    args.output.mkdir(exist_ok=True, parents=True)
    train = []
    with gzip.open(args.output / "synthetic_flights.csv.gz", "wt", encoding="utf-8", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(["source", "match", "set", "rally", "round", "type", "fps", "frame", "x", "y",
                         "used_for_features"])
        for label, entries in groups.items():
            rng.shuffle(entries)
            count = 0
            for identity, start, end in entries:
                for _ in range(5):
                    result = simulate(label, start, end, rng)
                    if result:
                        break
                if not result:
                    continue
                fps, samples, used, features = result
                train.append((identity, label, features))
                for i, (x, y) in enumerate(samples):
                    writer.writerow(["synthetic", *identity, label, fps, i, x, y, int(i in used)])
                count += 1
                if count >= args.per_class:
                    break
    counts = dict(Counter(row[1] for row in train))
    model = dict(version=VERSION, source="synthetic", seed=args.seed, features=FEATURES,
                 classes_count=counts, groups=[], **_fit(train))
    write_json(args.output / "synthetic_model.json", model)
    print(counts)


if __name__ == "__main__":
    main()
