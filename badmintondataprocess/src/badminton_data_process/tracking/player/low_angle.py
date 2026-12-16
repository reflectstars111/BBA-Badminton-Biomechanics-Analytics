"""Assign poses in the image when vertical parallax makes ankle projections unstable."""
from __future__ import annotations

from itertools import product
import math

import cv2
import numpy as np

from badminton_data_process.calibration.reference import COURT_LENGTH_M, COURT_WIDTH_M, NET_Y_M
from badminton_data_process.tracking.player.anchors import AnchorSource, ImageAnchor


def shoe_contact(frame, candidate, threshold):
    """Observed shoe-to-floor boundaries on green courts, not a fixed ankle offset."""
    pose = candidate.get("pose")
    if pose is None:
        return None
    points = pose.anchor_keypoints()
    height = candidate["bbox"][3] - candidate["bbox"][1]
    radius = max(3, round(.05 * height))
    support = max(3, round(.02 * height))
    contacts = []
    for side in ("left", "right"):
        ankle = points.get(side + "_ankle")
        if ankle is None or ankle[2] < threshold:
            continue
        x, y = round(ankle[0]), round(ankle[1])
        x0, y0 = max(0, x - radius), max(0, y)
        roi = frame[y0:y + round(.16 * height), x0:x + radius + 1]
        if roi.shape[0] < support * 2 or roi.shape[1] < radius:
            continue
        blue, green, red = cv2.split(roi.astype(np.int16))
        floor = (green - red > 14) & (green - blue > 5) & (green > 55)
        # At least three adjacent scan lines of court must be visible under the
        # edge. Use the first such transition to avoid jumping to a service line.
        runs = np.cumsum(np.vstack((np.zeros((1, floor.shape[1]), dtype=int), floor)), axis=0)
        strips = runs[support:] - runs[:-support]
        edge = (strips[support:] == support) & (strips[:-support] <= support // 3)
        columns = np.flatnonzero(edge.any(axis=0))
        if len(columns) < radius:
            continue
        ys = edge[:, columns].argmax(axis=0) + support
        mid = np.median(ys)
        consistent = abs(ys - mid) <= max(2, .018 * height)
        if consistent.sum() < radius or not .025 * height <= mid <= .13 * height:
            continue
        contacts.append((x0 + float(np.median(columns[consistent])), y0 + float(mid), ankle[2]))
    if not contacts:
        return None
    # An elevated foot must not pull the estimated support above the playing surface.
    lowest = max(y for _, y, _ in contacts)
    support_points = [p for p in contacts if lowest - p[1] <= .045 * height]
    x, y, confidence = np.mean(support_points, axis=0)
    return ImageAnchor(float(x), float(y), AnchorSource.POSE_SHOE_EDGE, float(confidence))


class LowAngleTracker:
    """Joint singles assignment. Memory helps reacquisition but never creates observations."""

    def __init__(self, homography, roles, near_gap, far_gap, near_distance, far_distance):
        inverse = np.linalg.inv(homography)
        self.roles = tuple(roles)
        self.polygons = {}
        for role, front, back in (("far", 0, NET_Y_M), ("near", NET_Y_M, COURT_LENGTH_M)):
            quad = np.float32([[0, front], [COURT_WIDTH_M, front],
                               [COURT_WIDTH_M, back], [0, back]])
            self.polygons[role] = cv2.perspectiveTransform(quad[None], inverse)[0]
        self.gaps = {"near": near_gap, "far": far_gap}
        self.max_distance = {"near": near_distance, "far": far_distance}
        self.tracks = {}
        self.last_seen = {}
        self.frame = 0

    @staticmethod
    def _geometry(candidate):
        x, y = candidate["bottom_center"]
        left, top, right, bottom = candidate["bbox"]
        height = max(1, bottom - top)
        # A small ankle-to-sole allowance is for matching only, never a metric measurement.
        return float(x), float(y + .05 * height), height

    def _score(self, role, candidate):
        x, y, height = self._geometry(candidate)
        margin = cv2.pointPolygonTest(self.polygons[role], (x, y), True) / height
        prior = self.tracks.get(role)
        if margin < (-.26 if prior else -.11):
            return None
        score = float(candidate["score"]) + 3 * min(.10, margin)
        if prior:
            px, py, ph, missed = prior
            distance = math.hypot(px - x, py - y)
            if distance > self.max_distance[role] * (1 + .25 * missed) or not .5 <= height / ph <= 1.9:
                return None
            score += .8 - distance / ph - .6 * abs(math.log(height / ph))
        elif role in self.last_seen:
            # During a dissolve the same athlete can be detected twice. After
            # the short tracking gap, veto distant ghosts without predicting a box.
            last, px, py = self.last_seen[role]
            age = self.frame - last
            if (age <= 3 * self.gaps[role]
                    and math.hypot(px - x, py - y) > self.max_distance[role] * (1 + .1 * age)):
                return None
        return score

    def select(self, candidates):
        self.frame += 1
        options = []
        for role in self.roles:
            choices = [(0., None)]
            for index, candidate in enumerate(candidates):
                score = self._score(role, candidate)
                if score is not None and score > 0:
                    choices.append((score, index))
            options.append(choices)

        def rank(pair):
            indices = [i for _, i in pair if i is not None]
            if len(indices) != len(set(indices)):
                return -math.inf
            score = sum(value for value, _ in pair)
            if len(indices) == 2:
                heights = {role: self._geometry(candidates[i])[2]
                           for role, (_, i) in zip(self.roles, pair)}
                # Perspective is a soft cue: a near player can be crouching.
                score -= max(0., math.log(heights["far"] / heights["near"]))
            return score

        best = max(product(*options), key=rank)
        selected = {}
        for role, (_, index) in zip(self.roles, best):
            if index is not None:
                candidate = candidates[index]
                self.tracks[role] = (*self._geometry(candidate), 0)
                self.last_seen[role] = (self.frame, *self.tracks[role][:2])
                selected[role] = (candidate["bbox"], float(candidate["score"]), False)
            else:
                if role in self.tracks:
                    x, y, h, missed = self.tracks[role]
                    if missed >= self.gaps[role]:
                        del self.tracks[role]
                    else:
                        self.tracks[role] = (x, y, h, missed + 1)
                selected[role] = (None, 0., True)
        return selected
