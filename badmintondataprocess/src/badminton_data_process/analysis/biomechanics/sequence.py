"""Conservative low-angle role selection from observed, contiguous flights."""
from __future__ import annotations

import math
from statistics import median


def _mark(item, cue):
    item["evidence_source"] += "|" + cue
    item["evidence_count"] += 1


def _link(samples, scale):
    """Do not infer alternation across a cut, a jump, a long gap or a stationary shuttle."""
    if len(samples) < 5 or scale <= 0:
        return False
    if any(s.get("timestamp") in (None, "") for s in samples):
        return False
    times = [float(s["timestamp"]) for s in samples]
    if not .16 <= times[-1] - times[0] <= 1.5:
        return False
    points = [(float(s["x"]), float(s["y"])) for s in samples]
    for i in range(1, len(samples)):
        dt = times[i] - times[i-1]
        if not 0 < dt <= .105 or math.dist(points[i], points[i-1]) > scale * min(.8, .1 + 15 * dt):
            return False
    return max(math.dist(points[0], pt) for pt in points) >= .22 * scale


def _smooth_arc(samples, index, scale):
    """A continuous arc over the net can trigger the turn detector near its apex."""
    current = samples[index]
    if current.get("timestamp") in (None, "") or not scale:
        return False
    vectors = []
    for direction in (-1, 1):
        nearby = [s for s in samples[max(0, index-20):index+21]
                  if s.get("timestamp") not in (None, "") and
                  .08 <= direction * (float(s["timestamp"]) - float(current["timestamp"])) <= .18]
        if len(nearby) < 3:
            return False
        vectors.append(tuple((median(float(s[k]) for s in nearby) - float(current[k])) / scale
                             for k in ("x", "y")))
    (ax, ay), (bx, by) = vectors
    return (ax * bx < 0 and min(abs(ax), abs(bx)) > .035 and abs(ax + bx) < .07
            and min(ay, by) > -.02 and .04 < ay + by < .38)


def _outgoing_role(shuttles, index, players, scale):
    """Use lateral travel only when the two players are well separated in the image."""
    current = shuttles[index]
    if current.get("timestamp") in (None, ""):
        return None
    centers = {p["player_id"]: float(p["body_image_x"]) for p in players
               if p.get("body_image_x") not in (None, "") and str(p.get("is_interpolated")) != "1"}
    if not {"near", "far"} <= centers.keys() or abs(centers["near"] - centers["far"]) < .65 * scale:
        return None
    dx = []
    last = current
    for sample in shuttles[index+1:index+21]:
        if sample.get("timestamp") in (None, ""):
            break
        dt = float(sample["timestamp"]) - float(last["timestamp"])
        elapsed = float(sample["timestamp"]) - float(current["timestamp"])
        if not 0 < dt <= .08 or elapsed > .22:
            break
        if abs(float(sample["x"]) - float(last["x"])) > .4 * scale:
            break
        if elapsed >= .08:
            dx.append(float(sample["x"]) - float(current["x"]))
        last = sample
    if len(dx) < 3 or abs(median(dx)) < .08 * scale:
        return None
    return "near" if median(dx) * (centers["far"] - centers["near"]) > 0 else "far"


def _support(row):
    return row["candidate_score"] + .1 * float(row.get("racket_head_score") or 0)


def resolve(selected, alternatives, shuttles, by_frame, heights, players):
    """Compare only same-frame candidates already passing the contact gates.

    Fixed neighbors supply context. A corrected role cannot trigger more changes.
    """
    if not selected:
        return []
    positions = [by_frame[item["candidate_frame"]] for item in selected]
    scale = max(heights.values())
    links = [_link(shuttles[a:b+1], scale) for a, b in zip(positions, positions[1:])]
    arcs = [not s.get("racket_head_score") and float(s["shuttle_turn_angle_deg"]) < 85
            and _smooth_arc(shuttles, positions[i], heights[s["player_id"]])
            for i, s in enumerate(selected)]
    result = []
    for i, original in enumerate(selected):
        options = alternatives[original["candidate_frame"]]
        neighbors = []
        if i and links[i-1] and not arcs[i-1]:
            neighbors.append(selected[i-1])
        if i < len(links) and links[i] and not arcs[i+1]:
            neighbors.append(selected[i+1])
        strong = [n for n in neighbors if n["candidate_score"] >= .75
                  and len(alternatives[n["candidate_frame"]]) == 1]
        outgoing = _outgoing_role(shuttles, positions[i], players[original["candidate_frame"]], scale)

        def rank(item):
            visual = float(item.get("racket_head_score") or 0)
            if float(item.get("racket_gap_ratio") or 0) > .16:
                visual = 0
            bonus = .12 * visual
            if outgoing == item["player_id"] and "wrist_motion" in item["evidence_source"]:
                bonus += .045
            if ("two_sided_flight" in item["evidence_source"]
                    and "wrist_motion" in item["evidence_source"]):
                bonus += .045 * sum(n["player_id"] != item["player_id"] for n in strong)
            return item["candidate_score"] + bonus

        choice = max(options, key=rank)
        if choice is not original:
            _mark(choice, "role_reselected")
        if outgoing == choice["player_id"]:
            _mark(choice, "outgoing_direction")
        result.append(choice)

    for i, item in enumerate(result):
        adjacent = []
        if i and links[i-1] and not arcs[i-1]:
            adjacent.append(result[i-1])
        if i < len(links) and links[i] and not arcs[i+1]:
            adjacent.append(result[i+1])
        if not arcs[i] and any(n["player_id"] != item["player_id"] for n in adjacent):
            _mark(item, "alternating_flight")
        if arcs[i]:
            _mark(item, "smooth_arc_review")
            continue
        for j in (i-1, i+1):
            if not 0 <= j < len(result) or arcs[j]:
                continue
            other = result[j]
            if other["player_id"] != item["player_id"]:
                continue
            start, end = sorted((positions[i], positions[j]))
            if not _link(shuttles[start:end+1], scale * .4):
                continue
            if (abs(float(other["candidate_timestamp"]) - float(item["candidate_timestamp"])) < .5
                    and _support(other) > _support(item)):
                _mark(item, "repeat_side_review")
                break
    return result
