"""Offline synchronized two-view shuttle triangulation with known projection matrices."""
from __future__ import annotations

import argparse
from bisect import bisect_left
import math
from pathlib import Path

import cv2
import numpy as np

from badminton_data_process.core.io import read_csv_rows, read_json, write_json
from .biomechanics.events import _shuttle_is_observed


def _camera(value):
    p = np.asarray(value, dtype=float)
    if p.shape != (3, 4) or not np.isfinite(p).all() or np.linalg.matrix_rank(p[:, :3]) != 3:
        raise ValueError("Expected a finite camera projection matrix (3 x 4)")
    # Positive focal lengths and right-handed extrinsics.
    if np.linalg.det(p[:, :3]) < 0:
        p = -p
    center = np.linalg.solve(p[:, :3], -p[:, 3])
    return p / np.linalg.norm(p[2, :3]), center


def _samples(rows):
    if len({(r["video_stem"], r["rally_id"]) for r in rows}) != 1:
        raise ValueError("Provide exactly one corresponding rally per camera")
    data = []
    for row in rows:
        if _shuttle_is_observed(row, .15):
            t = float(row["timestamp"])
            if not math.isfinite(t) or t < 0:
                raise ValueError("Invalid timestamp")
            data.append((t, int(row["frame_id"]), np.array([float(row["x"]), float(row["y"])])))
    data.sort(key=lambda x: x[0])
    if len({x[0] for x in data}) != len(data) or len({x[1] for x in data}) != len(data):
        raise ValueError("Duplicate timestamps or frame IDs")
    return data


def triangulate(left, right, calibration):
    if calibration.get("units") != "m" or calibration.get("validated") is not True:
        raise ValueError("Require validated metric calibration in a shared world frame")
    a, ca = _camera(calibration["left"])
    b, cb = _camera(calibration["right"])
    if np.linalg.norm(ca - cb) < .05:
        raise ValueError("Insufficient camera baseline")
    lag = float(calibration["right_delay_ms"]) / 1000
    tolerance = float(calibration.get("tolerance_ms", 8)) / 1000
    if not math.isfinite(lag) or not 0 < tolerance <= .05:
        raise ValueError("Invalid synchronization parameters")
    l, r = _samples(left), _samples(right)
    times = [x[0] - lag for x in r]
    last = -1
    results = []
    for t, frame, u in l:
        pos = bisect_left(times, t, lo=last+1)
        pair = min((j for j in (pos-1, pos) if last < j < len(times)),
                   key=lambda j: abs(times[j]-t), default=None)
        out = dict(left_frame=frame, timestamp=t, status="unsynchronized", xyz_m=None)
        results.append(out)
        if pair is None or abs(times[pair]-t) > tolerance:
            continue
        last = pair
        _, other, v = r[pair]
        out.update(right_frame=other, residual_ms=(times[pair]-t)*1000, status="degenerate")
        point = cv2.triangulatePoints(a, b, u[:, None], v[:, None]).reshape(-1)
        if not np.isfinite(point).all() or abs(point[3]) < 1e-9:
            continue
        point /= point[3]
        ha, hb = a @ point, b @ point
        if min(ha[2], hb[2]) <= 1e-6:
            continue
        x, y = point[:3] - ca, point[:3] - cb
        angle = math.degrees(math.atan2(np.linalg.norm(np.cross(x, y)), abs(np.dot(x, y))))
        err = max(math.dist(u, ha[:2]/ha[2]), math.dist(v, hb[:2]/hb[2]))
        out.update(parallax_deg=angle, max_reprojection_px=err)
        if angle < 1.5 or err > 4:
            out["status"] = "weak_geometry"
            continue
        out.update(status="experimental", xyz_m=point[:3].tolist())
    return dict(left_observed=len(l), right_observed=len(r), paired=sum("right_frame" in p for p in results),
                estimated=sum(p["xyz_m"] is not None for p in results), samples=results)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("left", "right", "calibration", "output"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error("Choose a new output file")
    result = triangulate(read_csv_rows(args.left), read_csv_rows(args.right), read_json(args.calibration))
    write_json(args.output, result)
    return 0
