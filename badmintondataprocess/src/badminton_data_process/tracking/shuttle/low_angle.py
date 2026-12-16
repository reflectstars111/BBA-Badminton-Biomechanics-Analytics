"""Offline association of low-angle TrackNet peaks in 512 x 288 model coordinates."""
from __future__ import annotations

from dataclasses import dataclass
import math

import cv2
import numpy as np


@dataclass(slots=True)
class _Node:
    frame: int
    point: tuple[float, float]
    confidence: float
    score: float
    parent: _Node | None
    velocity: tuple[float, float] | None
    source: str


def _motion_candidates(images, i, stride):
    """Compact moving highlights from actual pixels, scored independently of TrackNet."""
    gray = images[i]
    before = images[max(0, i - stride)]
    after = images[min(len(images) - 1, i + stride)]
    diff = cv2.min(cv2.subtract(gray, before), cv2.subtract(gray, after))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    strength = cv2.min(cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel), diff)
    contours, _ = cv2.findContours((strength >= 28).astype("uint8"), cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    found = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if max(w, h) > 16 or w * h < 3:
            continue
        patch = strength[y:y+h, x:x+w]
        brightness = float(gray[y:y+h, x:x+w].max())
        score = float(patch.max()) * (brightness / 255) * min(1., (patch >= 28).sum() / 5)
        if brightness >= 130 and score >= 85:
            found.append((float(score), x + (w - 1) / 2, y + (h - 1) / 2))
    return sorted(found, reverse=True)[:8]


def motion_peaks(frames, fps):
    images = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in frames]
    stride = max(2, round(.08 * fps))
    return [_motion_candidates(images, i, stride) for i in range(len(images))]


def changing_peaks(images, peaks, fps):
    """Reject heatmap tracks crossing unchanged pixels, even when the prediction moves."""
    stride = max(2, round(.08 * fps))
    kept = []
    for i, candidates in enumerate(peaks):
        current = []
        for confidence, x, y in candidates:
            region = np.s_[max(0, int(y) - 4):int(y) + 5, max(0, int(x) - 4):int(x) + 5]
            patch = images[i][region]
            if any(cv2.absdiff(patch, images[j][region]).max() >= 18
                   for j in (max(0, i - stride), min(len(images) - 1, i + stride))):
                current.append((confidence, x, y))
        kept.append(current)
    return kept


def _stationary(peaks, frame, x, y, radius):
    # Nearby frames can repeat at slow motion. Only reject persistent fixed peaks.
    start = max(0, frame - radius)
    end = min(len(peaks), frame + radius + 1)
    if end - start < 9:
        return False
    hits = sum(any(abs(px - x) <= 2 and abs(py - y) <= 2 for _, px, py in peaks[i])
               for i in range(start, end))
    return hits >= .75 * (end - start)


def _fast_flight(motion, start, stop, anchor, fps, max_speed):
    """Find a fast, nearly straight run of actual highlights from one end of a gap.

    Repeated video frames can have identical centers. Allow timing jitter along
    the flight, but require independent positions and a narrow lateral corridor.
    """
    step = 1 if start < stop else -1
    x0, y0 = anchor
    samples = []
    best = []
    for i in range(start + step, stop, step):
        dt = abs(i - start)
        if dt > .45 * fps:
            break
        points = [(s, x - x0, y - y0) for s, x, y in motion[i] if s >= 100]
        samples.append((i, points))
        for _, dx, dy in points:
            length = math.hypot(dx, dy)
            speed = length / dt
            if length < 65 or not 220 / fps <= speed <= max_speed:
                continue
            run = []
            last_distance = distinct = 0
            last_frame = start
            for j, options in samples:
                if abs(j - last_frame) > max(3, round(.12 * fps)):
                    break
                matches = []
                for strength, u, v in options:
                    along = (u * dx + v * dy) / length
                    cross = abs(u * dy - v * dx) / length
                    error = abs(along - abs(j - start) * speed)
                    if cross <= 8 and error <= speed * max(1, .04 * fps) and along >= last_distance - 3:
                        matches.append((cross + error, along, strength, u, v))
                if matches:
                    _, along, strength, u, v = min(matches)
                    if along >= last_distance + 10:
                        distinct += 1
                        last_distance = along
                    last_frame = j
                    run.append((j, strength, x0 + u, y0 + v))
            if distinct >= 4 and last_frame == i and len(run) >= .55 * dt and len(run) > len(best):
                best = run
    return best


def associate(peaks, size, fps, threshold, motion=None):
    """Trace back the best supported path. Skipped frames remain missing observations."""
    from badminton_data_process.tracking.shuttle.tracknet import HEIGHT, WIDTH

    width, height = size
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError("Invalid video frame rate")
    gap = max(2, min(6, round(.1 * fps)))
    radius = max(7, round(.24 * fps))
    max_speed = min(.22 * WIDTH, 5.5 * WIDTH / fps)
    if motion is not None and len(motion) != len(peaks):
        raise ValueError("Motion and heatmap frames do not match")
    paths = []
    prefix = [None]
    for frame, candidates in enumerate(peaks):
        current = []
        highlights = motion[frame] if motion is not None else ()
        choices = []
        for confidence, x, y in candidates:
            if confidence < threshold or _stationary(peaks, frame, x, y, radius):
                continue
            moving = any(math.hypot(x - u, y - v) < 4 and s >= 85 for s, u, v in highlights)
            choices.append((confidence, x, y, "tracknet", .35 + confidence + .55 * moving))
        for strength, x, y in highlights:
            if strength < 85 or any(math.hypot(x - u, y - v) < 4 for _, u, v, _, _ in choices):
                continue
            # The confidence column holds a contrast score for these observations,
            # never a model probability. A path still needs nearby model evidence.
            confidence = min(1., strength / 255.)
            choices.append((confidence, x, y, "motion", .06 + confidence))
        for confidence, x, y, source, reward in choices:
            # Starting a new track needs support from multiple observations.
            parent = prefix[max(0, frame - 1)]
            # A second shuttle may enter at the edge of a multi-court view.
            # Do not start an unrelated track there while a central rally is
            # active. Continuous flights can still travel to either boundary.
            edge = min(x, WIDTH - x) < .12 * WIDTH
            if (edge and parent and frame - parent.frame <= .4 * fps
                    and abs(parent.point[0] - x) > .3 * WIDTH):
                continue
            score = (parent.score if parent else 0.) - 2.1
            velocity = None
            for group in paths[-gap:]:
                for previous in group:
                    dt = frame - previous.frame
                    vx = (x - previous.point[0]) / dt
                    vy = (y - previous.point[1]) / dt
                    speed = math.hypot(vx, vy)
                    if speed > max_speed:
                        continue
                    # Cap acceleration cost so a real change of direction is possible.
                    penalty = .14 * (dt - 1) + .25 * speed / max_speed
                    if previous.velocity:
                        ax, ay = previous.velocity
                        penalty += min(.75, .075 * math.hypot(vx - ax, vy - ay))
                    if previous.score - penalty > score:
                        parent = previous
                        score = previous.score - penalty
                        velocity = vx, vy
            current.append(_Node(frame, (x, y), confidence, score + reward, parent, velocity, source))
        paths.append(current)
        best = prefix[-1]
        for node in current:
            if node.score > (best.score if best else 0.):
                best = node
        prefix.append(best)

    result = [dict(frame_id=i, visibility=0, x=None, y=None, confidence=0., observation_source="missing")
              for i in range(len(peaks))]
    node = prefix[-1]
    segment = []
    while node is not None:
        segment.append(node)
        if node.velocity is None:
            confirmed = {item.frame for item in segment if item.source == "tracknet"
                         and item.confidence >= .30}
            # Short clusters on a moving shirt or logo rarely travel far.
            if not confirmed or all(math.dist(item.point, segment[0].point) < 10 for item in segment):
                segment.clear()
                node = node.parent
                continue
            for item in segment:
                support = gap if item.source == "motion" else 2 * gap
                if not any(i in confirmed for i in range(item.frame - support, item.frame + support + 1)):
                    continue
                x, y = item.point
                result[item.frame].update(visibility=1, x=round(x * width / WIDTH, 2),
                                          y=round(y * height / HEIGHT, 2), confidence=round(item.confidence, 3),
                                          observation_source=item.source)
            segment.clear()
        node = node.parent
    if motion is not None:
        anchors = [row for row in result if row["observation_source"] == "tracknet"]
        for left, right in zip(anchors, anchors[1:]):
            span = right["frame_id"] - left["frame_id"]
            if not 2 * gap < span <= .65 * fps:
                continue
            runs = []
            for a, b in ((left, right), (right, left)):
                anchor = a["x"] * WIDTH / width, a["y"] * HEIGHT / height
                runs.append(_fast_flight(motion, a["frame_id"], b["frame_id"], anchor, fps, max_speed))
            for i, strength, x, y in max(runs, key=len):
                if not result[i]["visibility"]:
                    result[i].update(visibility=1, x=round(x * width / WIDTH, 2),
                                     y=round(y * height / HEIGHT, 2), confidence=round(strength / 255., 3),
                                     observation_source="motion")
    return result
