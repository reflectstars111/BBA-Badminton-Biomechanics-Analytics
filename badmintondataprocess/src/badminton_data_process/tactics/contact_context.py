"""Single-camera coaching cues from measured observations, never projected shuttle metres."""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
import math

from badminton_data_process.analysis.biomechanics.events import _points

TRUE = {"true", "1"}
FALSE = {"false", "0"}


@dataclass(frozen=True)
class Contact:
    height: float  # Above shoulder midpoint in projected torso lengths
    tilt: float  # Absolute angle from image vertical
    reach: float  # Horizontal offset, same scale as height
    gap: float  # Projected distance to nearest visible wrist
    wrist: float | None = field(default=None, compare=False)  # Signed height of that wrist


def measured_rows(path, targets):
    if not path.is_file():
        return
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            try:
                key = row["video_stem"], row["rally_id"]
                if key not in targets or str(row.get("is_interpolated")).lower() not in FALSE:
                    continue
                frame = int(row["frame_id"])
                if frame in targets[key]:
                    yield (*key, frame), row
            except (KeyError, TypeError, ValueError):
                continue


def ball_point(row):
    if str(row.get("visibility")).lower() not in TRUE:
        return
    try:
        x, y, score = (float(row[k]) for k in ("x", "y", "confidence"))
    except (KeyError, ValueError, TypeError):
        return
    if .30 <= score <= 1 and all(math.isfinite(v) and v > 0 for v in (x, y)):
        return x, y


def estimate(row, ball):
    if str(row.get("pose_valid")).lower() not in TRUE:
        return
    try:
        pts = _points(row, max(.4, float(row.get("pose_keypoint_threshold") or 0)))
        def midpoint(joint):
            a, b = (pts[side+"_"+joint] for side in ("left", "right"))
            return (a.x+b.x)/2, (a.y+b.y)/2
        sx, sy = midpoint("shoulder")
        hx, hy = midpoint("hip")
        length = math.hypot(sx-hx, hy-sy)
        if hy <= sy or length < 14:
            return
        gap, wrist = min((math.dist(ball, (p.x, p.y))/length, (sy-p.y)/length)
                         for k,p in pts.items() if k.endswith("_wrist"))
        result = Contact((sy-ball[1])/length, math.degrees(math.atan2(abs(sx-hx), hy-sy)),
                         abs(sx-ball[0])/length, gap, wrist)
    except (KeyError, ValueError, TypeError, AttributeError):
        return
    if gap <= 1.95 and result.reach <= 3.1 and -2.6 <= result.height <= 3.1:
        return result


def read_contacts(run, targets):
    """Index only requested frames, not full pose tracks, in the UI session."""
    ann = run / "annotations"
    balls = {}
    for key, row in measured_rows(ann / "shuttle_tracks.csv", targets):
        point = ball_point(row)
        if point:
            balls[key] = point
    observations = {}
    if balls:
        for key, row in measured_rows(ann / "player_tracks.csv", targets):
            if key in balls and row.get("player_id") in ("near", "far"):
                contact = estimate(row, balls[key])
                if contact:
                    observations[(*key, row["player_id"])] = contact
    return balls, observations


def missed_contacts(run, key, group, sound_frames, fps, excluded):
    """Require audio onset, measured shuttle turn and wrist proximity inside an exchange."""
    if not sound_frames or len(group) < 2:
        return []
    radius, step = max(1, int(.055*fps)), max(2, round(.045*fps))
    possible = {}
    for peak in sound_frames:
        for a, b in zip(group, group[1:]):
            if not a.frame < peak < b.frame or a.side != b.side or a.side not in ("near", "far"):
                continue
            if b.frame-a.frame > 4*fps or b.label == "发球":
                continue
            if a.reason == "击球证据不足" or b.reason == "击球证据不足":
                continue
            for frame in range(peak-radius, peak+radius+1):
                if min(frame-a.frame, b.frame-frame) >= .18*fps and all(abs(frame-f) > radius for f in excluded):
                    possible[frame] = (peak, a.frame, b.frame, "near" if a.side == "far" else "far")
    if not possible:
        return []
    balls, contacts = read_contacts(run, {key: {f+t for f in possible for t in (-step, -1, 0, 1, step)}})
    winners = {}
    for f, (peak, left, right, side) in possible.items():
        obs = contacts.get((*key, f, side))
        other = contacts.get((*key, f, "far" if side == "near" else "near"))
        if not obs or obs.gap > 1.55 or (other and other.gap <= obs.gap + .15):
            continue
        a, b, c = (balls.get((*key, t)) for t in (f-step, f, f+step))
        if not (a and b and c) or min(math.dist(a, b), math.dist(b, c)) < 3:
            continue
        # A one-frame jump to a shirt or shoe can create a near-perfect reversal.
        before, after = (balls.get((*key, t)) for t in (f-1, f+1))
        if not before or not after or any(math.dist(b, p) > .85*math.dist(b, q)
                                          for p, q in ((before, a), (after, c))):
            continue
        cos = sum((y-x)*(z-y) for x, y, z in zip(a, b, c)) / (math.dist(a, b)*math.dist(b, c))
        if cos > .5:
            continue
        score = 1-cos - obs.gap*.35 - abs(peak-f)/fps
        if (left, right) not in winners or winners[left, right][0] < score:
            winners[left, right] = (score, dict(frame=f, side=side, left=left, right=right,
                angle=round(math.degrees(math.acos(max(-1., cos)))), audio_ms=round(1000*(peak-f)/fps)))
    return [v for _, v in sorted(winners.values(), key=lambda x: -x[0])]
