"""Experimental 2-D racket head observations near low-angle shuttle turns."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
import logging
import math
import os
from pathlib import Path

import cv2
import numpy as np


@dataclass(frozen=True, slots=True)
class Head:
    x: float
    y: float
    hand: str
    score: float
    gap: float


def _shaft(gray, wrist, center, scale):
    """Fraction of cross sections showing a narrow shaft from wrist to rim."""
    delta = center - wrist
    normal = np.array([-delta[1], delta[0]]) / np.linalg.norm(delta)
    offsets = np.linspace(-.045, .045, 21) * scale
    grid = (wrist + np.linspace(.21, .63, 18)[:, None, None] * delta
            + offsets[None, :, None] * normal).astype(np.float32)
    samples = cv2.remap(gray, grid[..., 0], grid[..., 1], cv2.INTER_LINEAR).astype(float)
    middle = samples[:, 5:-5]
    contrast = np.maximum(np.minimum(middle - samples[:, :-10], middle - samples[:, 10:]),
                          np.minimum(samples[:, :-10] - middle, samples[:, 10:] - middle))
    return float((contrast.max(axis=1) >= 14).mean())


def detect_head(image, shuttle, wrists, scale):
    """Find a visible ellipse with a shaft. Never extrapolate a head from pose alone."""
    if image is None or scale < 70 or not wrists:
        return None
    x, y = shuttle
    radius = math.ceil(.65 * scale)
    x0, y0 = max(0, int(x) - radius), max(0, int(y) - radius)
    crop = image[y0:int(y) + radius, x0:int(x) + radius]
    if not crop.size:
        return None
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    best = None
    for threshold in range(75, 211, 20):
        mask = cv2.threshold(gray, threshold, 255, cv2.THRESH_BINARY)[1]
        contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
        for contour in contours:
            if not .006 * scale**2 <= cv2.contourArea(contour) <= .035 * scale**2:
                continue
            if len(contour) < 5:
                continue
            (cx, cy), (minor, major), _ = cv2.fitEllipse(contour)
            if not (.10 * scale <= major <= .23 * scale and .28 * major <= minor <= 1.01 * major):
                continue
            gap = math.hypot(cx + x0 - x, cy + y0 - y) / scale
            if gap > .21:
                continue
            # Ignore holes, skin, clothing and dark advertising graphics.
            r = max(2, int(.26 * minor))
            inner = np.s_[int(cy)-r:int(cy)+r+1, int(cx)-r:int(cx)+r+1]
            if not crop[inner].size or gray[inner].mean() < max(112, threshold):
                continue
            if np.ptp(crop[inner].mean(axis=(0, 1))) > 48:
                continue
            fit = cv2.contourArea(contour) / (math.pi * .25 * major * minor)
            if not .86 < fit < 1.12:
                continue
            center = np.array([cx, cy])
            for hand, wrist in wrists.items():
                origin = np.array(wrist) - (x0, y0)
                reach = np.linalg.norm(origin - center) / scale
                if not .16 < reach < .48:
                    continue
                support = _shaft(gray, origin, center, scale)
                if support < .39:
                    continue
                score = .5 * support + .3 * min(fit, 1.) + .2 * (1 - gap / .21)
                if best is None or score > best.score:
                    best = Head(round(cx + x0, 1), round(cy + y0, 1), hand, round(score, 3), round(gap, 3))
    return best


@lru_cache(maxsize=1)
def _runtime(folder):
    from .racketvision import RacketVision

    return RacketVision(folder)


def load_rackets():
    folder = os.environ.get("BBA_RACKETVISION_DIR")
    if folder == "off":
        return None
    directory = Path(folder) if folder else Path(__file__).resolve().parents[5] / "weights/racketvision"
    if all((directory / f"{name}.safetensors").is_file() for name in ("epoch_300", "best_PCK_epoch_90")):
        try:
            return _runtime(directory)
        except (ImportError, RuntimeError, OSError, ValueError) as exc:
            logging.getLogger(__name__).warning("RacketVision unavailable, using contours: %s", exc)
    return None


def match_pose(predictions, shuttle, wrists, scale):
    """Match the handle to a visible wrist and the rim to the observed shuttle."""
    if not wrists or scale <= 0:
        return None
    best = None
    for points, detection in predictions:
        if detection < .35 or not np.isfinite(points).all() or points[:3, 2].min() < .20:
            continue
        top, bottom, handle, left, right = points[:, :2]
        center = (top + bottom) / 2
        length = math.dist(top, bottom) / scale
        if not .055 < length < .28 or math.dist(center, (left + right) / 2) > .07 * scale:
            continue
        if not .12 < math.dist(handle, center) / scale < .50:
            continue
        gap = math.dist(center, shuttle) / scale
        distances = sorted((math.dist(handle, pt) / scale, hand) for hand, pt in wrists.items())
        error, hand = distances[0]
        if gap > .18 or error > .135:
            continue
        if len(distances) == 2 and distances[1][0] - error < .035:
            hand = ""
        score = .5 * detection + .3 * min(1., float(points[:, 2].mean())) + .2 * (1 - error / .135)
        if best is None or score > best[0].score:
            best = (Head(*(round(float(v), 1) for v in center), hand, round(score, 3), round(gap, 3)),
                    json.dumps(points.round(3).tolist(), separators=(",", ":")))
    return best


def observe_heads(candidates, shuttles, players, heights, threshold):
    """Read each required frame once. Leave all visual fields empty if unavailable."""
    from badminton_data_process.analysis.biomechanics.events import _bbox_height, _points

    if not candidates:
        return
    path = Path(str(candidates[0].get("video_path") or ""))
    if not path.is_file():
        return
    runtime = load_rackets()
    capture = cv2.VideoCapture(str(path))
    try:
        previous = -1
        for item in sorted(candidates, key=lambda row: row["candidate_frame"]):
            frame = item["candidate_frame"]
            ball = shuttles[frame]
            center = float(ball["x"]), float(ball["y"])
            if frame != previous:
                if not all(capture.grab() for _ in range(frame - previous)):
                    break
                ok, image = capture.retrieve()
                if not ok:
                    break
                previous = frame
                poses = []
                if runtime:
                    try:
                        poses = runtime.detect(image, center, image.shape[1] / 3)
                    except (KeyError, RuntimeError, cv2.error) as exc:
                        logging.getLogger(__name__).warning("RacketVision failed on %s: %s", path.name, exc)
                        runtime = None
            role = item["player_id"]
            player = next(p for p in players[frame] if p["player_id"] == role)
            h = _bbox_height(player)
            if not h:
                continue
            wrists = {name.split("_")[0]: (p.x, p.y) for name, p in _points(player, threshold).items()
                      if name in {"left_wrist", "right_wrist"}}
            scale = max(h, min(1.65 * h, heights[role]))
            matched = match_pose(poses, center, wrists, scale)
            if matched:
                head, item["racket_keypoints_json"] = matched
            else:
                head = detect_head(image, center, wrists, scale)
            if head:
                item["racket_source"] = "RacketVision" if matched else "ellipse_shaft"
                item.update(racket_head_x=head.x, racket_head_y=head.y, racket_hand=head.hand,
                            racket_head_score=head.score, racket_gap_ratio=head.gap)
                item["evidence_source"] += "|racket_head"
                item["evidence_count"] += 1
    finally:
        capture.release()


def draw_head(image, event):
    """Overlay only the frame whose pixels supplied the observation."""
    if event.get("racket_head_x") in (None, "") or event.get("racket_head_y") in (None, ""):
        return
    center = (round(float(event["racket_head_x"])), round(float(event["racket_head_y"])))
    if event.get("racket_keypoints_json"):
        points = np.rint(np.asarray(json.loads(event["racket_keypoints_json"]))[:, :2]).astype(int)
        for i, j in ((0, 3), (0, 4), (1, 3), (1, 4), (1, 2)):
            cv2.line(image, tuple(points[i]), tuple(points[j]), (65, 255, 145), 2, cv2.LINE_AA)
    cv2.circle(image, center, max(8, image.shape[1] // 66), (0, 225, 255), 3, cv2.LINE_AA)
    cv2.drawMarker(image, center, (0, 225, 255), cv2.MARKER_CROSS, 14, 2)
