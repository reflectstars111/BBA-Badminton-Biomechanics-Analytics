"""Within-match kit matching. No face recognition or identity inference across matches."""

from __future__ import annotations

import cv2
import numpy as np
from sklearn.cluster import KMeans
from threadpoolctl import threadpool_limits


def kit(image, points):
    """Sample the trunk and upper shorts in a pose-relative frame."""
    if image is None or len(points) < 15:
        return None
    p = np.asarray(points, dtype=float)
    if not np.isfinite(p).all() or np.min(p[[5, 6, 11, 12, 13, 14], 2]) < 0.4:
        return None
    h, w = image.shape[:2]
    xy = p[:, :2]
    shoulders, hips, knees = (xy[i : i + 2] for i in (5, 11, 13))
    span = np.linalg.norm((hips - shoulders).mean(axis=0))
    if span < 12 or np.linalg.norm(shoulders[0] - shoulders[1]) < 0.18 * span:
        return None
    pad = int(0.3 * span) + 3
    region_xy = np.vstack([shoulders, hips, knees])
    x, y = np.maximum(0, region_xy.min(axis=0).astype(int) - pad)
    right, bottom = np.minimum([w, h], region_xy.max(axis=0).astype(int) + pad)
    if x >= right or y >= bottom:
        return None
    image = image[y:bottom, x:right]
    shoulders, hips, knees = (v - [x, y] for v in (shoulders, hips, knees))
    mask = np.zeros(image.shape[:2], np.uint8)
    torso = np.concatenate([shoulders * 0.78 + hips * 0.22, hips * 0.88 + shoulders * 0.12])
    cv2.fillConvexPoly(mask, cv2.convexHull(np.int32(torso)), 1)
    for a, b in zip(hips, knees):
        cv2.line(
            mask,
            tuple(np.int32(0.92 * a + 0.08 * b)),
            tuple(np.int32(0.59 * a + 0.41 * b)),
            2,
            max(3, round(0.26 * span)),
        )
    features = []
    for region in (1, 2):
        patch = image[mask == region]
        if len(patch) < 30:
            return None
        lab = cv2.cvtColor(patch.reshape(1, -1, 3), cv2.COLOR_BGR2LAB)[0]
        features.extend(np.median(lab, axis=0) * [0.35, 1.0, 1.0])
    return np.asarray(features)


def assign(vectors, min_separation=12.0, margin=0.18):
    """Map anonymous clusters to the opening near player. Ambiguous clips remain unassigned."""
    ok = [i for i, v in enumerate(vectors) if v is not None]
    result = [dict(index=None, margin=None, reason="缺少双侧姿态") for _ in vectors]
    if len(ok) < 6 or 0 not in ok:
        return [dict(index=None, margin=None, reason="缺少首段锚点或样本不足") for _ in vectors]
    # Pairwise difference cancels shared colour casts. Swap should reverse the sign.
    near, far = np.split(np.asarray([vectors[i] for i in ok], dtype=float), 2, axis=1)
    sample = near - far
    if np.max(np.ptp(sample, axis=0)) < 1e-6:
        return [dict(index=None, margin=None, reason="服装无法区分") for _ in vectors]
    with threadpool_limits(1):
        fit = KMeans(n_clusters=2, random_state=42, n_init=8).fit(sample)
    centers = np.array([np.median(sample[fit.labels_ == j], axis=0) for j in np.unique(fit.labels_)])
    if len(centers) < 2 or min(np.bincount(fit.labels_)) < 3:
        return [dict(index=None, margin=None, reason="缺少稳定的两组服装") for _ in vectors]
    gap = np.linalg.norm(centers[0] - centers[1])
    dist = np.linalg.norm(sample[:, None] - centers, axis=2)
    diff = np.abs(dist[:, 0] - dist[:, 1]) / np.maximum(dist.sum(axis=1), 1e-6)
    # Similar shirts may have a persistent lighting bias even when shorts swap.
    reverse = any(
        np.dot(*part) < 0 and np.linalg.norm(part[0] - part[1]) >= min_separation
        for part in np.split(centers, 2, axis=1)
    )
    if (
        gap < 2 * np.median(dist.min(axis=1))
        or not reverse
        or diff[0] < margin
        or min(dist[0]) >= gap * 0.8
    ):
        return [dict(index=None, margin=None, reason="服装或首段区分度不足") for _ in vectors]
    labels = dist.argmin(axis=1)
    for j, i in enumerate(ok):
        strong = diff[j] >= margin and min(dist[j]) < gap * 0.8
        result[i] = dict(
            index=int(labels[j] != labels[0]) if strong else None,
            margin=round(float(diff[j]), 4),
            reason="服装相符" if strong else "外观冲突",
        )
    # A single odd frame must never trigger a side change or define the opener.
    ids = [r["index"] for r in result]
    for i, value in enumerate(ids):
        if value is not None and not any(ids[j] == value for j in (i - 1, i + 1) if 0 <= j < len(ids)):
            result[i].update(index=None, reason="孤立站位待核")
    if result[0]["index"] is None:
        return [dict(index=None, margin=None, reason="首段站位不稳定") for _ in vectors]
    return result
