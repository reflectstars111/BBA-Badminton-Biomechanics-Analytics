"""Owner-local singles association. Only clothing statistics are retained, never face crops."""

import csv
import json
import logging
import os
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from math import dist

import cv2
import numpy as np

from . import identity
from .practice_bank import sha
from .store import dump

SIDES = ("near", "far")
LOG = logging.getLogger("bba.mobile.profile")


def torso(row):
    """Central torso from shoulders/hips, with a narrower box fallback."""
    try:
        points = {
            p["name"]: p
            for p in json.loads(row.get("pose_keypoints_json") or "[]")
            if p["confidence"] >= 0.45
        }
        joints = [
            points.get(s + "_" + j)
            for j in ("shoulder", "hip")
            for s in ("left", "right")
        ]
        if all(joints):
            x, y = np.mean([[p["x"], p["y"]] for p in joints], axis=0)
            radius = (
                abs(joints[0]["y"] + joints[1]["y"] - joints[2]["y"] - joints[3]["y"])
                * 0.09
            )
            if radius >= 3:
                return tuple(
                    map(round, (x - radius, y - radius, x + radius, y + radius))
                )
        x, y, u, v = (float(row["bbox_" + n]) for n in ("x1", "y1", "x2", "y2"))
        return tuple(
            map(
                round,
                (
                    x + 0.33 * (u - x),
                    y + 0.22 * (v - y),
                    x + 0.67 * (u - x),
                    y + 0.46 * (v - y),
                ),
            )
        )
    except (ValueError, KeyError, TypeError, OverflowError):
        return None


def sample(video, samples):
    cap = cv2.VideoCapture(str(video))
    colors = defaultdict(list)
    try:
        next_frame = None
        sequential = os.getenv("BBA_ANALYSIS_FAST") == "1"
        for frame, boxes in sorted(samples.items()):
            if sequential and next_frame is not None and 0 <= frame - next_frame <= 48:
                if not all(cap.grab() for _ in range(frame - next_frame)):
                    cap.set(cv2.CAP_PROP_POS_FRAMES, frame)
            else:
                cap.set(cv2.CAP_PROP_POS_FRAMES, frame)
            ok, img = cap.read()
            next_frame = frame + 1 if ok else None
            if not ok:
                continue
            for side, (x, y, u, v) in boxes.items():
                if (
                    not (0 <= x < u <= img.shape[1] and 0 <= y < v <= img.shape[0])
                    or min(u - x, v - y) < 4
                ):
                    continue
                lab = cv2.cvtColor(img[y:v, x:u], cv2.COLOR_BGR2Lab)
                colors[side].append(np.median(lab.reshape(-1, 3), axis=0))
    finally:
        cap.release()
    pair = []
    for side in SIDES:
        observations = colors[side]
        if len(observations) < 4:
            return None
        center = np.median(observations, axis=0)
        if sum(dist(v, center) <= 32 for v in observations) < 0.65 * len(observations):
            return None
        pair.append(center.round().astype(int).tolist())
    return pair if dist(*pair) >= 38 else None


def video_signature(video):
    """Tiny greyscale differences at fixed relative times for detecting re-encodes."""
    cap = cv2.VideoCapture(str(video))
    try:
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = cap.get(cv2.CAP_PROP_FPS)
        if n < 10 or not fps:
            return None
        frames = []
        for step in (1, 3, 5, 7, 9):
            cap.set(cv2.CAP_PROP_POS_FRAMES, n * step // 10)
            ok, img = cap.read()
            if not ok:
                return None
            small = cv2.resize(img, (65, 36), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.int16)
            dx = np.diff(gray, axis=1)
            frames.append(np.packbits(np.stack((dx > 8, dx < -8))).tobytes().hex())
        return {"ms": round(n * 1000 / fps), "hashes": frames}
    finally:
        cap.release()


def duplicate(a, b):
    if a["source"] == b["source"]:
        return True
    x, y = a.get("signature"), b.get("signature")
    if not x or not y or abs(x["ms"] - y["ms"]) > 200:
        return False
    return (
        sum(
            (int(i, 16) ^ int(j, 16)).bit_count() <= 60
            for i, j in zip(x["hashes"], y["hashes"])
        )
        >= 4
    )


def extract(run, video, report, info):
    catalog = identity.identify(report, info, video)
    result = {"source": catalog.source_id or sha(video), "pairs": {}}
    if catalog.identity_confirmed:
        result["catalog"] = catalog.model_dump()
        return result
    result["signature"] = video_signature(video)
    tracks = run / "annotations/player_tracks.csv"
    if report["scope"] != "dual_side" or not tracks.is_file():
        return result
    # Keep at most one detection per side for each of nine temporal bins.
    rallies = {r["rally_id"]: r for r in report["rallies"]}
    bins = defaultdict(dict)
    with tracks.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            rid = row["rally_id"]
            side = row["player_id"]
            if (
                rid not in rallies
                or side not in SIDES
                or row.get("is_interpolated") in ("1", "True", "true")
            ):
                continue
            try:
                frame = int(row["frame_id"])
                conf = float(row["confidence"])
            except (ValueError, KeyError):
                continue
            r = rallies[rid]
            n = r["source_end_frame"] - r["source_start_frame"]
            if not 0 <= frame < n or not conf >= 0.4:
                continue
            key = (frame * 9 // n, side)
            if key in bins[rid] and bins[rid][key][0] >= conf:
                continue
            box = torso(row)
            if box:
                bins[rid][key] = (conf, frame, box)
    def sample_pair(entry):
        rid, items = entry
        positions = defaultdict(dict)
        for (_, side), (_, frame, box) in items.items():
            positions[frame + rallies[rid]["source_start_frame"]][side] = box
        return rid, sample(video, positions)

    if os.getenv("BBA_ANALYSIS_FAST") == "1" and len(bins) > 1:
        with ThreadPoolExecutor(max_workers=3) as pool:
            pairs = list(pool.map(sample_pair, bins.items()))
    else:
        pairs = map(sample_pair, bins.items())
    result["pairs"] = {rid: colors for rid, colors in pairs if colors}
    return result


def prepare(run, video, report, info):
    try:
        return dump(extract(run, video, report, info))
    except Exception:
        LOG.exception("Clothing analysis unavailable for %s", report["analysis_id"])
        return dump({"source": sha(video), "pairs": {}})


def align(reference, pair):
    """Return 0 for same ends, 1 for reversed, None when even one player is ambiguous."""
    if not reference or not pair or min(dist(*reference), dist(*pair)) < 38:
        return None
    for flip in (0, 1):
        if all(
            dist(reference[i ^ flip], pair[i]) <= 36
            and dist(reference[1 - i ^ flip], pair[i])
            - dist(reference[i ^ flip], pair[i])
            >= 18
            for i in (0, 1)
        ):
            return flip
    return None


def resolve(report, features, version, edit, owner):
    from .store import digest

    if "catalog" in features:
        return identity.IdentityMap.model_validate(
            {**features["catalog"], "revision": report["revision"]}
        )
    rows = sorted(report["rallies"], key=lambda r: r["source_start_frame"])
    result = identity.IdentityMap(
        analysis_id=report["analysis_id"],
        revision=report["revision"],
        profile_version=version,
        source_id=features["source"],
        fps=rows[0]["fps"] if rows else None,
    )
    if not rows or report["scope"] != "dual_side":
        result.unresolved_rallies = [r["rally_id"] for r in rows]
        return result
    tag = edit.get("match", "").strip()
    result.match_id = (
        "match_" + digest(dump([owner, tag.casefold() or features["source"]]))[:24]
    )
    result.match_confirmed = bool(tag)
    names = edit.get("players") or ["选手 1", "选手 2"]
    labels = [
        "p_"
        + digest(
            dump(
                [
                    owner,
                    name.casefold(),
                    "" if edit.get("players") else features["source"],
                ]
            )
        )[:24]
        for name in names
    ]
    result.players = dict(zip(labels, names))
    result.method = "user" if edit else "appearance"
    pairs = features["pairs"]
    overrides = edit.get("near_by_rally", {})
    # Anchor anonymous IDs to the first observed ends. One explicit correction can seed a new look.
    references = []
    for i, row in enumerate(rows):
        rid = row["rally_id"]
        if rid in pairs and (rid in overrides or i == 0):
            references.append(
                pairs[rid][::-1] if overrides.get(rid) == 2 else pairs[rid]
            )
    for i, row in enumerate(rows):
        rid = row["rally_id"]
        flip = overrides[rid] - 1 if rid in overrides else 0 if i == 0 else None
        if flip is None:
            votes = {align(ref, pairs.get(rid)) for ref in references} - {None}
            if len(votes) == 1:
                flip = votes.pop()
        if flip is None:
            result.unresolved_rallies.append(rid)
            continue
        start, end = row["source_start_frame"], row["source_end_frame"]
        if result.rallies and result.rallies[-1].near != labels[flip]:
            prev = result.rallies[-1]
            result.changes.append(
                identity.Change(
                    before_end_frame=prev.raw_end_frame,
                    after_start_frame=start,
                    near_before=prev.near,
                    near_after=labels[flip],
                )
            )
        result.rallies.append(
            identity.RallyIdentity(
                rally_id=rid,
                near=labels[flip],
                far=labels[1 - flip],
                raw_start_frame=start,
                raw_end_frame=end,
            )
        )
    result.identity_confirmed = (
        bool(edit.get("players")) and not result.unresolved_rallies
    )
    return result
