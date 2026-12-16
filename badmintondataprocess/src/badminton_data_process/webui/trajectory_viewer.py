"""Build the interactive shot-by-shot view from persisted reconstruction artifacts."""
from __future__ import annotations

import html
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

import cv2

from badminton_data_process.analysis.biomechanics.bst import STROKE_GROUP_LABELS
from badminton_data_process.core.io import read_csv_rows, read_json
from badminton_data_process.webui.stroke_fallback import LABELS, MODEL, SOURCE, SERVES, saved_labels, trajectory_quality_note


def viewer_data(report: dict[str, Any]) -> dict[str, Any]:
    run = Path(report["run_dir"])
    reconstruction = report.get("shuttle_3d", {})
    groups = defaultdict(list)
    times = defaultdict(dict)
    for row in read_csv_rows(run / "outputs/shuttle_3d/trajectory.csv"):
        point = [int(row["frame_id"]), *[float(row[k]) for k in ("x_m", "y_m", "z_m")]]
        if all(math.isfinite(v) for v in point):
            group = row["video_stem"], row["rally_id"], str(row["shot_id"])
            groups[group].append(point)
            times[group][point[0]] = float(row["timestamp"])
    predictions, corrections = saved_labels(run)
    manifest = read_json(run / "manifest.json")
    max_rallies = manifest.get("config", {}).get("demo_rendering", {}).get("max_rallies")
    offsets = {}
    offset = 0
    output_fps = None
    for row in read_csv_rows(run / "rallies.csv"):
        path = Path(row["output_path"])
        capture = cv2.VideoCapture(str(path))
        try:
            count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
            fps = float(capture.get(cv2.CAP_PROP_FPS))
        finally:
            capture.release()
        if count <= 0 or not math.isfinite(fps) or fps <= 0:
            continue
        output_fps = output_fps or fps
        offsets[path.stem, row["rally_id"]] = (offset, fps)
        offset += count
        if max_rallies and len(offsets) >= max_rallies:
            break
    actions = defaultdict(list)
    for row in report.get("biomechanics", {}).get("events", []):
        actions[row.get("video_stem"), row.get("rally_id"), row.get("player_id")].append(row)
    shots = []
    first_shots = {}
    for shot in reconstruction.get("shots", []):
        group = shot["video_stem"], shot["rally_id"]
        first_shots[group] = min(first_shots.get(group, float("inf")), int(shot["start_frame"]))
    for shot in reconstruction.get("shots", []):
        stem, rally = shot["video_stem"], shot["rally_id"]
        start, end = int(shot["start_frame"]), int(shot["end_frame"])
        timeline = offsets.get((stem, rally))
        group = stem, rally, str(shot["shot_id"])
        points = sorted(groups[group])
        key = json.dumps([*group, start, end], ensure_ascii=False, separators=(",", ":"))
        fps = timeline[1] if timeline else 30.0
        if len(points) >= 2:
            seconds = times[group][points[-1][0]] - times[group][points[0][0]]
            if seconds > 0:
                fps = (points[-1][0] - points[0][0]) / seconds
        matches = [
            row for row in actions[stem, rally, shot.get("player_id")]
            if abs(int(row["candidate_frame"]) - start) <= max(2, round(fps * .15))
        ]
        event = min(matches, key=lambda row: abs(int(row["candidate_frame"]) - start), default={})
        can_serve = start == first_shots[stem, rally] and not any(
            int(row["candidate_frame"]) < start - max(2, round(fps * .15))
            for role in ("near", "far") for row in actions[stem, rally, role]
            if row.get("event_eligibility") == "eligible"
        )
        label, source = "待人工确认", ""
        prediction = prediction_model = None
        confidence = None
        quality_note = trajectory_quality_note(shot, points)
        if event.get("classification_eligibility") == "eligible" and (
            can_serve or event.get("stroke_class") not in SERVES
        ):
            label = STROKE_GROUP_LABELS.get(event.get("stroke_class"), (event.get("stroke_class_zh") or "无法判定", ""))[0]
            if label != "无法判定":
                source = "BST" if str(event.get("model_id", "")).startswith("BST/") else "已有分类"
                prediction = event.get("stroke_class")
                prediction_model = event.get("model_id")
                if event.get("classification_confidence") not in ("", None):
                    confidence = float(event["classification_confidence"])
        if not source:
            label = "待人工确认"
            candidate = predictions.get(key)
            if not quality_note and candidate in LABELS and (can_serve or candidate not in SERVES):
                prediction, prediction_model = candidate, MODEL
                if candidate != "unknown":
                    label, source = LABELS[candidate], SOURCE + "（待核对）"
        correction = corrections.get(key)
        if not can_serve and correction in SERVES:
            correction = None
        if correction in LABELS:
            label, source, confidence = LABELS[correction], "人工纠正", None
        if timeline:
            base, _ = timeline
            start_time, end_time = (base + start) / output_fps, (base + end) / output_fps
        else:
            start_time = end_time = None
        shots.append({
            "key": key, "stem": stem, "fps": fps, "event_id": event.get("event_id"), "can_serve": can_serve,
            "rally": rally, "shot": shot["shot_id"], "player": shot.get("player_id"),
            "label": label, "source": source, "prediction": prediction,
            "prediction_model": prediction_model,
            "label_note": quality_note,
            "confidence": confidence, "start": start_time, "end": end_time,
            "first_frame": start, "last_frame_exclusive": end,
            "points": points, "status": shot["status"],
            "reconstruction_span": shot.get("reconstruction_span"),
            "reason": shot.get("reason", ""),
        })
    return {"fps": output_fps or 30, "shots": shots}


def build_trajectory_viewer(report: dict[str, Any], data: dict[str, Any] | None = None) -> str:
    data = viewer_data(report) if data is None else data
    if not data["shots"]:
        return ""
    template = Path(__file__).with_name("trajectory_viewer.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=True, allow_nan=False).replace("<", "\\u003c")
    document = template.replace("__BBA_TRAJECTORY_DATA__", payload)
    return (
        '<iframe title="交互式羽毛球三维轨迹" '
        'style="width:100%;height:490px;border:0;border-radius:12px;" '
        'srcdoc="' + html.escape(document, quote=True) + '"></iframe>'
    )
