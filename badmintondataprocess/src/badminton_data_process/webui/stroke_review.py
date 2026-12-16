"""Recover reviewable contacts that did not start a reconstructed flight."""
from __future__ import annotations

import json
import math
from pathlib import Path

import cv2

from badminton_data_process.analysis.biomechanics.bst import STROKE_GROUP_LABELS
from badminton_data_process.core.io import read_csv_rows
from badminton_data_process.webui.stroke_fallback import LABELS, SERVES, saved_labels


def _side_warning(event):
    """Surface the disagreement without assigning a rejected prediction to the other side."""
    if event.get("classification_reject_reason") == "smooth_arc_without_contact":
        return "疑似球路弧顶，请核对是否触球"
    if event.get("classification_reject_reason") == "possible_duplicate_contact":
        return "疑似同一方重复触球，请核对相邻拍"
    if event.get("classification_reject_reason") != "predicted_player_mismatch":
        return ""
    try:
        items = json.loads(event.get("top2_json") or "[]")
    except (TypeError, ValueError):
        items = []
    if isinstance(items, list) and items and isinstance(items[0], dict):
        stroke = items[0].get("stroke_class")
        cues = str(event.get("evidence_source", "")).split("|")
        if stroke in ("lift", "smash") and stroke + "_review" in cues:
            return f"轨迹与模型均提示{STROKE_GROUP_LABELS[stroke][0]}，击球方有冲突"
    return "击球方有冲突，请核对画面"


def _alternatives(event):
    """Show same-side alternatives for review without using them in tactical counts."""
    try:
        items = json.loads(event.get("top2_json") or "[]")
    except (TypeError, ValueError):
        return ""
    if not isinstance(items, list):
        return ""
    labels = []
    suggestion = STROKE_GROUP_LABELS.get(event.get("low_angle_suggestion"))
    if suggestion:
        labels.append(f"{suggestion[0]}（低机位模型）")
    hints = event.get("evidence_source", "").split("|")
    if "lift_review" in hints:
        labels.append("挑球（轨迹线索）")
    if "smash_review" in hints:
        labels.append("杀球（轨迹线索）")
    for item in items[:2]:
        if not isinstance(item, dict) or item.get("player_id") != event.get("player_id"):
            continue
        group = STROKE_GROUP_LABELS.get(item.get("stroke_class"))
        if group and group[0] not in labels:
            labels.append(group[0])
    return " / ".join(labels)


def feedback_choices(shots, result):
    gaps = {(r["video_stem"], r["rally"], r["frame"]): (r["triples"], r["fives"])
            for r in result.get("continuity", {}).get("priority", [])}
    priority = {(item["video_stem"], item["rally"], item["frame"])
                for side in result["sides"].values() for item in side["review_first"]}
    first, rest = [], []
    for shot in shots:
        location = (shot["stem"], str(shot["rally"]), shot["first_frame"])
        role = {"near": "近端", "far": "远端"}.get(shot["player"], "待确认")
        text = f"回合 {shot['rally']} · 第 {shot['first_frame']} 帧 · {role} · {shot['label']}"
        if shot.get("side_warning"):
            text += f"（{shot['side_warning']}）"
        if shot.get("alternatives"):
            text += f"（备选 {shot['alternatives']}）"
        if location in gaps or location in priority or shot.get("side_warning"):
            three, five = gaps.get(location, (0, 0))
            gain = f"可补三拍 {three} 组、五拍 {five} 组 · " if three + five else ""
            first.append((three + five, "优先核对 · " + gain + text, shot["key"]))
        else:
            rest.append((text, shot["key"]))
    return [(text, key) for _, text, key in sorted(first, key=lambda item: -item[0])] + rest


def review_candidates(report, flights):
    """Keep flight keys stable. Additional event keys never enter the 3-D viewer."""
    rows = list(flights)
    events = report.get("biomechanics", {}).get("events", [])
    if not events:
        return rows
    _, corrections = saved_labels(Path(report["run_dir"]))
    represented = set()
    occupied = set()
    earliest = {}
    by_id = {(e["video_stem"], str(e["rally_id"]), e["event_id"]): e
             for e in events if e.get("event_id")}
    for index, shot in enumerate(rows):
        group = shot["stem"], str(shot["rally"])
        occupied.add((*group, shot["first_frame"]))
        if shot.get("event_id"):
            represented.add((*group, shot["event_id"]))
            if shot.get("source") != "人工纠正":
                event = by_id.get((*group, shot["event_id"]), {})
                warning = _side_warning(event)
                if warning or (not shot.get("source") and event.get("low_angle_suggestion")):
                    rows[index] = dict(shot, side_warning=warning, alternatives=_alternatives(event))
        earliest[group] = min(earliest.get(group, math.inf), shot["first_frame"])
    for event in events:
        group = event["video_stem"], str(event["rally_id"])
        earliest[group] = min(earliest.get(group, math.inf), int(event["candidate_frame"]))
    for event in events:
        stem, rally = group = event["video_stem"], str(event["rally_id"])
        frame = int(event["candidate_frame"])
        event_id = event.get("event_id")
        player = event.get("player_id")
        if (event.get("event_eligibility") != "eligible" or player not in ("near", "far")
                or (*group, event_id) in represented or (*group, frame) in occupied):
            continue
        occupied.add((*group, frame))
        key = json.dumps(["event", stem, rally, event_id, frame, player], ensure_ascii=False, separators=(",", ":"))
        can_serve = earliest[group] == frame
        prediction = event.get("stroke_class")
        label, source, confidence = "待人工确认", "", None
        if (event.get("classification_eligibility") == "eligible" and prediction in STROKE_GROUP_LABELS
                and (can_serve or prediction not in SERVES)):
            label = STROKE_GROUP_LABELS[prediction][0]
            source = "BST" if str(event.get("model_id", "")).startswith("BST/") else "已有分类"
            confidence = event.get("classification_confidence")
        corrected = corrections.get(key)
        if corrected in LABELS and (can_serve or corrected not in SERVES):
            label, source, confidence = LABELS[corrected], "人工纠正", None
        rows.append(dict(key=key, stem=stem, rally=rally, shot=event_id or frame, player=player,
                         first_frame=frame, seconds=event.get("candidate_timestamp"), event_id=event_id,
                         can_serve=can_serve, prediction=prediction, prediction_model=event.get("model_id"),
                         label=label, source=source, confidence=confidence,
                         side_warning="" if source else _side_warning(event),
                         alternatives="" if source else _alternatives(event)))
    return sorted(rows, key=lambda row: (str(row["rally"]), row["stem"], row["first_frame"]))


def contact_preview(report, shot_key):
    """Read three frames from the corresponding rally, including those outside the demo."""
    if not report or not shot_key:
        return None
    key = json.loads(shot_key)
    if len(key) == 6 and key[0] == "event":
        _, stem, rally, _, frame, _ = key
    else:
        stem, rally, _, frame, _ = key
    run = Path(report["run_dir"])
    listing = "blind_segments.csv" if report.get("blind_annotation") and (run / "blind_segments.csv").is_file() else "rallies.csv"
    for row in read_csv_rows(run / listing):
        path = Path(row["output_path"])
        if path.stem != stem or row["rally_id"] != str(rally):
            continue
        if not path.is_file():
            path = run / "rallies" / path.name
        cap = cv2.VideoCapture(str(path))
        try:
            fps = cap.get(cv2.CAP_PROP_FPS)
            length = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            if not 0 <= frame < length or not math.isfinite(fps) or fps <= 0:
                return None
            offset = max(1, round(0.16 * fps))
            images = []
            for pos in (max(0, frame - offset), frame, min(length - 1, frame + offset)):
                cap.set(cv2.CAP_PROP_POS_FRAMES, pos)
                ok, image = cap.read()
                if not ok:
                    return None
                height, width = image.shape[:2]
                if pos == frame:
                    from badminton_data_process.analysis.biomechanics.racket import draw_head

                    for event in report.get("biomechanics", {}).get("events", []):
                        if (event["video_stem"] == stem and str(event["rally_id"]) == str(rally)
                                and int(event["candidate_frame"]) == frame):
                            draw_head(image, event)
                image = cv2.resize(image, (512, max(1, round(512 * height / width))))
                cv2.putText(image, f"#{pos}", (8, 24), cv2.FONT_HERSHEY_SIMPLEX, .65, (0, 220, 255), 2)
                images.append(image)
            return cv2.cvtColor(cv2.hconcat(images), cv2.COLOR_BGR2RGB)
        finally:
            cap.release()
    return None
