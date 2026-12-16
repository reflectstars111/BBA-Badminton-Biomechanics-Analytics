"""Retrospective, bounded correction for the Native04 main camera. No metric height."""

from collections import defaultdict
from dataclasses import replace
from statistics import median
import math

import numpy as np

from .initiative import assess


def fit(records):
    """Only training recordings. Equal weight per player, no labels or outcome matching."""
    groups = defaultdict(lambda: defaultdict(list))
    for r in records:
        if (
            r["split"] == "train"
            and r["source"] == "原候选"
            and r["person"]
            and r["side"] in ("near", "far")
            and all(math.isfinite(r[k]) for k in ("height", "wrist"))
        ):
            groups[r["tag"], r["person"]][r["side"]].append([r["height"], r["wrist"]])
    pairs = []
    for (tag, person), ends in sorted(groups.items()):
        if min(len(ends[k]) for k in ("near", "far")) < 40:
            continue
        a, b = (np.quantile(ends[k], [0.2, 0.3, 0.4], axis=0) for k in ("near", "far"))
        h, w = np.median(a - b, axis=0)
        pairs.append(
            dict(
                tag=tag,
                person=person,
                near=len(ends["near"]),
                far=len(ends["far"]),
                height=float(h),
                wrist=float(w),
            )
        )
    if len({p["tag"] for p in pairs}) < 2:
        raise ValueError("至少需要两场有可靠换边的训练录像")
    result = dict(version="native04_view_v1", pairs=pairs)
    for k, limit in (("height", 0.55), ("wrist", 0.25)):
        shift = median(p[k] for p in pairs) / 2
        if shift <= 0 or any(p[k] <= 0 for p in pairs):
            raise ValueError("跨场偏差方向不一致，暂停校正")
        result[k] = round(min(limit, shift), 5)
    return result


def adjusted(obs, side, model, shot="", zone="", rushed=False):
    """Taper continuously for overhead contacts. Keep unmodified observations for audit."""
    if obs is None or side not in ("near", "far") or obs.wrist is None:
        return assess(obs, shot, zone, rushed), {}
    direction = -1 if side == "near" else 1
    weight = min(1.0, max(0.0, (1.85 - obs.height) / 1.25))
    dh, dw = (direction * weight * model[k] for k in ("height", "wrist"))

    def infer(scale):
        effective = replace(obs, height=obs.height + scale * dh)
        wrist = obs.wrist + scale * dw
        result = assess(effective, shot, zone, rushed)
        # A high image point alone is weak evidence when the hand stays low and stretched.
        if result.level.endswith("主动") and wrist < -0.35 and (obs.reach >= 1.45 or obs.gap >= 1.5):
            result.level = "均势"
            result.reason += "、腕低且伸展或球腕间距大，暂按均势"
        return result

    state = infer(1)
    fragile = any(infer(t).level != state.level for t in (0.75, 1.25))
    state.reason = (
        f"原始肩上相对高度 {obs.height:+.2f}，校正后 {obs.height+dh:+.2f}，"
        f"腕相对高度 {obs.wrist+dw:+.2f}。" + state.reason
    )
    if fragile:
        state.reason += "。对修正量敏感，优先复核"
    return state, dict(
        raw_height=round(obs.height, 4),
        height=round(obs.height + dh, 4),
        raw_wrist=round(obs.wrist, 4),
        wrist=round(obs.wrist + dw, 4),
        tilt=round(obs.tilt, 2),
        reach=round(obs.reach, 3),
        gap=round(obs.gap, 3),
        sensitive=fragile,
    )
