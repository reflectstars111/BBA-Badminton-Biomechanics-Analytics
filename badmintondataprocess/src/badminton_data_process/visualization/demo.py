from __future__ import annotations

import argparse
import math
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from badminton_data_process.analysis.biomechanics.bst import STROKE_GROUP_LABELS

from badminton_data_process.calibration.reference import (
    COURT_LENGTH_M,
    COURT_WIDTH_M,
    STANDARD_COURT,
)
from badminton_data_process.core.io import ensure_parent, read_csv_rows, read_json, write_json
from badminton_data_process.tracking.player.pose import (
    pose_keypoints_from_json,
    skeleton_segments,
)

try:
    import cv2
except ImportError:  # pragma: no cover - runtime dependency
    cv2 = None


PLAYER_COLORS = {"near": (64, 96, 255), "far": (255, 160, 48)}

# Overlay typography is sized relative to the rendered video width. A fixed
# pixel size looks fine at 1280 px but becomes unreadable once the clip is
# shown downscaled inside the WebUI player, which is how the results are read.
REFERENCE_WIDTH = 1280.0


def ui_scale(frame_width: int) -> float:
    return max(1.0, float(frame_width) / REFERENCE_WIDTH)

# Regulation doubles outline with singles sidelines and both singles/doubles
# service markings. Coordinates use the same 6.10 m x 13.40 m court space as
# calibration and player Observation artifacts.
_OUTER_COURT_LINES = {
    "far_baseline",
    "right_doubles_sideline",
    "near_baseline",
    "left_doubles_sideline",
}
COURT_MARKINGS_M = {
    line.name.replace("left_singles", "singles_left").replace("right_singles", "singles_right"): (
        line.start,
        line.end,
    )
    for line in STANDARD_COURT.lines
    if line.name not in _OUTER_COURT_LINES
}


def require_opencv() -> None:
    if cv2 is None:
        raise RuntimeError("OpenCV is required to render a demo video")


def parse_float(value: str | None) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_int(value: str | None) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def group_rows_by_rally(
    rows: list[dict[str, str]],
) -> dict[tuple[str, str], list[dict[str, str]]]:
    """Group frame data by its real identity, not by the reusable frame id."""
    grouped: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        grouped[(row.get("video_stem", ""), row.get("rally_id", ""))].append(row)
    return dict(grouped)


def index_rows_by_frame(
    rows: list[dict[str, str]],
    nested_key: str | None = None,
) -> dict[int, Any]:
    indexed: dict[int, Any] = {}
    for row in rows:
        frame_id = parse_int(row.get("frame_id"))
        if frame_id is None:
            continue
        if nested_key is None:
            indexed[frame_id] = row
        else:
            indexed.setdefault(frame_id, {})[row.get(nested_key, "")] = row
    return indexed


def load_calibration(calibration_dir: Path, video_stem: str) -> dict[str, Any]:
    path = calibration_dir / f"{video_stem}.json"
    if not path.exists():
        return {}
    return read_json(path)


def preferred_point(row: dict[str, str], x_key: str, y_key: str) -> tuple[float, float] | None:
    smoothed_x = parse_float(row.get(f"smoothed_{x_key}"))
    smoothed_y = parse_float(row.get(f"smoothed_{y_key}"))
    if row.get("is_smoothed_valid") in {"1", "true", "True"} and smoothed_x is not None and smoothed_y is not None:
        return smoothed_x, smoothed_y
    x = parse_float(row.get(x_key))
    y = parse_float(row.get(y_key))
    return (x, y) if x is not None and y is not None else None


def player_image_point(row: dict[str, str]) -> tuple[float, float] | None:
    body_point = preferred_point(row, "body_image_x", "body_image_y")
    if body_point is not None and row.get("body_anchor_valid", "1") not in {"0", "false", "False"}:
        return body_point
    return preferred_point(row, "image_x", "image_y")


def player_court_point(row: dict[str, str]) -> tuple[float, float] | None:
    if "is_smoothed_valid" in row and row["is_smoothed_valid"] not in {"1", "true", "True"}:
        return None
    if not row.get("is_gap_filled") == "1" and row.get("ground_anchor_valid") == "0":
        return None
    return preferred_point(row, "court_x", "court_y")


def shuttle_image_point(row: dict[str, str]) -> tuple[float, float] | None:
    if "is_smoothed_valid" in row and row.get("is_smoothed_valid") not in {"1", "true", "True"}:
        return None
    if "is_smoothed_valid" not in row and row.get("visibility", "1") in {"0", "false", "False"}:
        return None
    return preferred_point(row, "x", "y")


def image_to_court(
    point: tuple[float, float] | None,
    homography: np.ndarray | None,
) -> tuple[float, float] | None:
    if point is None or homography is None:
        return None
    source = np.array([point[0], point[1], 1.0], dtype=np.float64)
    projected = homography @ source
    if abs(float(projected[2])) < 1e-9:
        return None
    return float(projected[0] / projected[2]), float(projected[1] / projected[2])


def court_to_image(
    point: tuple[float, float],
    homography: np.ndarray | None,
) -> tuple[float, float] | None:
    if homography is None:
        return None
    try:
        inverse = np.linalg.inv(homography)
    except np.linalg.LinAlgError:
        return None
    return image_to_court(point, inverse)


def scale_point(
    point: tuple[float, float],
    scale_x: float,
    scale_y: float,
) -> tuple[float, float]:
    return point[0] * scale_x, point[1] * scale_y


def _frame_ui(frame) -> float:
    """Overlay scale for the frame currently being drawn."""
    return ui_scale(frame.shape[1])


def _draw_label(
    frame,
    text: str,
    origin: tuple[int, int],
    color: tuple[int, int, int] = (255, 255, 255),
    scale: float = 0.55,
) -> None:
    x, y = origin
    ui = _frame_ui(frame)
    scale = scale * ui
    thickness = max(1, int(round(ui)))
    (width, height), baseline = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thickness)
    pad_x = max(4, int(round(4 * ui)))
    pad_top = max(5, int(round(5 * ui)))
    pad_bottom = max(3, int(round(3 * ui)))
    cv2.rectangle(
        frame,
        (x - pad_x, y - height - pad_top),
        (x + width + pad_x, y + baseline + pad_bottom),
        (18, 18, 18),
        -1,
    )
    cv2.putText(frame, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, color, thickness, cv2.LINE_AA)


def _draw_court_outline(
    frame,
    calibration: dict[str, Any],
    scale_x: float = 1.0,
    scale_y: float = 1.0,
) -> np.ndarray | None:
    ui = _frame_ui(frame)
    corners = calibration.get("image_points_tl_tr_br_bl")
    if corners:
        polygon = np.asarray(
            [scale_point((float(point[0]), float(point[1])), scale_x, scale_y) for point in corners],
            dtype=np.int32,
        )
        cv2.polylines(frame, [polygon], True, (0, 220, 255), max(2, int(round(2 * ui))), cv2.LINE_AA)
    matrix = calibration.get("homography_image_to_court")
    if not matrix:
        return None
    homography = np.asarray(matrix, dtype=np.float64)
    if homography.shape != (3, 3):
        return None
    display_to_source = np.asarray(
        [[1.0 / scale_x, 0.0, 0.0], [0.0, 1.0 / scale_y, 0.0], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    return homography @ display_to_source


def _draw_players(
    frame,
    rows: dict[str, dict[str, str]],
    scale_x: float = 1.0,
    scale_y: float = 1.0,
) -> dict[str, tuple[float, float]]:
    ui = _frame_ui(frame)
    positions: dict[str, tuple[float, float]] = {}
    for player_id, row in rows.items():
        color = PLAYER_COLORS.get(player_id, (240, 240, 240))
        pose_threshold = parse_float(row.get("pose_keypoint_threshold")) or 0.35
        pose_keypoints = pose_keypoints_from_json(row.get("pose_keypoints_json"))
        if row.get("pose_valid") in {"1", "true", "True"} and pose_keypoints:
            for start, end in skeleton_segments(pose_keypoints, pose_threshold):
                start_point = scale_point((start.x, start.y), scale_x, scale_y)
                end_point = scale_point((end.x, end.y), scale_x, scale_y)
                cv2.line(
                    frame,
                    (round(start_point[0]), round(start_point[1])),
                    (round(end_point[0]), round(end_point[1])),
                    color,
                    2,
                    cv2.LINE_AA,
                )
            for keypoint in pose_keypoints:
                if keypoint.confidence < pose_threshold:
                    continue
                point = scale_point((keypoint.x, keypoint.y), scale_x, scale_y)
                cv2.circle(
                    frame,
                    (round(point[0]), round(point[1])),
                    3,
                    (245, 245, 245),
                    -1,
                    cv2.LINE_AA,
                )
        values = [parse_float(row.get(key)) for key in ("bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2")]
        if all(value is not None for value in values):
            x1 = int(round(values[0] * scale_x))
            y1 = int(round(values[1] * scale_y))
            x2 = int(round(values[2] * scale_x))
            y2 = int(round(values[3] * scale_y))
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, max(2, int(round(2 * ui))))
            _draw_label(frame, player_id, (x1, max(int(round(18 * ui)), y1 - 6)), color)
        point = player_image_point(row)
        if point is not None:
            point = scale_point(point, scale_x, scale_y)
            positions[player_id] = point
            cv2.circle(frame, (int(round(point[0])), int(round(point[1]))), max(5, int(round(5 * ui))), color, -1, cv2.LINE_AA)
    return positions


def _draw_shuttle(
    frame,
    row: dict[str, str] | None,
    trail: list[tuple[int, int]],
    trail_length: int,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
) -> tuple[float, float] | None:
    ui = _frame_ui(frame)
    point = shuttle_image_point(row) if row else None
    if point is None:
        trail.clear()
        return None
    point = scale_point(point, scale_x, scale_y)
    pixel = (int(round(point[0])), int(round(point[1])))
    interpolated = row.get("is_gap_filled") in {"1", "true", "True"} or row.get("is_interpolated") in {"1", "true", "True"}
    color = (0, 170, 255) if interpolated else (0, 255, 255)
    marker = max(1.0, ui * 0.8)
    trail.append(pixel)
    del trail[:-trail_length]
    for index in range(1, len(trail)):
        intensity = index / max(1, len(trail) - 1)
        thickness = max(1, int(round(4 * intensity * marker)))
        trail_color = tuple(int(channel * (0.3 + 0.7 * intensity)) for channel in color)
        cv2.line(frame, trail[index - 1], trail[index], (25, 25, 25), thickness + 2, cv2.LINE_AA)
        cv2.line(frame, trail[index - 1], trail[index], trail_color, thickness, cv2.LINE_AA)
    cv2.circle(frame, pixel, int(round(10 * marker)), (20, 20, 20), max(3, int(round(3 * marker))), cv2.LINE_AA)
    cv2.circle(frame, pixel, int(round(9 * marker)), color, max(2, int(round(2 * marker))), cv2.LINE_AA)
    cv2.circle(frame, pixel, max(3, int(round(3 * marker))), (255, 255, 255), -1, cv2.LINE_AA)
    return point


def _draw_events(
    frame,
    frame_id: int,
    events: list[dict[str, str]],
    homography: np.ndarray | None,
    event_hold_frames: int,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
) -> None:
    ui = _frame_ui(frame)
    active = []
    for event in events:
        event_frame = parse_int(event.get("frame_id"))
        if event_frame is not None and 0 <= frame_id - event_frame <= event_hold_frames:
            active.append(event)
    if not active:
        return
    event = active[-1]
    event_type = event.get("event_type", "event").upper()
    player_id = event.get("player_id", "")
    color = (0, 255, 255)
    image_x = parse_float(event.get("image_x"))
    image_y = parse_float(event.get("image_y"))
    if image_x is not None and image_y is not None:
        point = scale_point((image_x, image_y), scale_x, scale_y)
    else:
        court_x = parse_float(event.get("court_x"))
        court_y = parse_float(event.get("court_y"))
        point = court_to_image((court_x, court_y), homography) if court_x is not None and court_y is not None else None
    if point is not None:
        center = (int(round(point[0])), int(round(point[1])))
        cv2.circle(frame, center, int(round(15 * ui)), color, max(3, int(round(3 * ui))), cv2.LINE_AA)
    _draw_label(frame, f"{event_type}  {player_id}", (int(24 * ui), int(116 * ui)), color, 0.7)


@lru_cache(maxsize=8)
def _stroke_font(size: int):
    try:
        from PIL import ImageFont

        return ImageFont.truetype(str(Path(__file__).resolve().parents[4] / "simhei.ttf"), size)
    except (ImportError, OSError):
        return None


def _draw_stroke_label(frame, event: dict[str, str], origin: tuple[int, int]) -> None:
    player = event.get("player_id", "")
    color = PLAYER_COLORS.get(player, (255, 255, 255))
    reason = event.get("classification_reject_reason")
    eligibility = event.get("classification_eligibility")
    if reason == "classifier_not_configured" or (not reason and eligibility != "eligible"):
        score = parse_float(event.get("candidate_score"))
        suffix = f" {score:.2f}" if score is not None else ""
        _draw_label(frame, f"ACTION  {player}  stroke candidate{suffix}", origin, color)
        return

    labels = STROKE_GROUP_LABELS.get(event.get("stroke_class", "")) if eligibility == "eligible" else None
    chinese, english = labels or ("无法判定", "Undetermined")
    confidence = parse_float(event.get("classification_confidence")) if labels else None
    suffix = f"  {confidence:.0%}" if confidence is not None else ""
    font = _stroke_font(max(18, round(frame.shape[1] / 64)))
    if font is None:
        _draw_label(frame, f"SHOT ESTIMATE  {player}  {english}{suffix}", origin, color, 0.65)
        return

    from PIL import Image, ImageDraw

    side = {"near": "近端", "far": "远端"}.get(player, player)
    label = f"球种估计  {side} · {chinese}{suffix}"
    left, top, right, bottom = font.getbbox(label)
    image = Image.new("RGB", (right - left + 16, bottom - top + 12), (18, 18, 18))
    ImageDraw.Draw(image).text((8 - left, 6 - top), label, font=font, fill=(255, 255, 255))
    x, baseline = origin
    y = max(0, baseline - image.height + 4)
    width = min(image.width, frame.shape[1] - x)
    height = min(image.height, frame.shape[0] - y)
    frame[y:y + height, x:x + width] = np.asarray(image)[:height, :width, ::-1]


def _draw_biomechanics(
    frame,
    frame_id: int,
    action_events: list[dict[str, str]],
    swing_phases: list[dict[str, str]],
    event_hold_frames: int,
) -> None:
    ui = _frame_ui(frame)
    active_event = None
    active_candidate = -1
    for event in action_events:
        candidate = parse_int(event.get("candidate_frame"))
        if candidate is not None and active_candidate < candidate <= frame_id <= candidate + event_hold_frames:
            active_event = event
            active_candidate = candidate
    active_phase = None
    for phase in swing_phases:
        start = parse_int(phase.get("start_frame"))
        end = parse_int(phase.get("end_frame"))
        if (
            phase.get("phase_eligibility") == "eligible"
            and start is not None
            and end is not None
            and start <= frame_id < end
        ):
            active_phase = phase
            break
    if active_event is not None:
        _draw_stroke_label(frame, active_event, (int(24 * ui), int(152 * ui)))
    if active_phase is not None:
        side = active_phase.get("motion_side_candidate", "")
        _draw_label(
            frame,
            f"PHASE  {active_phase.get('phase', '')}  motion-side:{side}",
            (int(24 * ui), int(190 * ui)),
            (120, 255, 220),
            0.52,
        )


def _draw_stats(
    frame,
    stats: dict[str, dict[str, str]],
    rally_id: str,
    rally_index: int,
    rally_count: int,
) -> None:
    ui = _frame_ui(frame)
    # Anchored to the lower left so the larger typography never covers the
    # players or the scoreboard on the final summary frame.
    y = int(frame.shape[0] - 150 * ui)
    _draw_label(frame, f"Rally {rally_id}  {rally_index}/{rally_count}", (int(24 * ui), y), (255, 255, 255), 0.65)
    y += int(38 * ui)
    _draw_label(frame, "Full-rally summary", (int(24 * ui), y), (180, 180, 180), 0.5)
    y += int(38 * ui)
    for player_id in ("far", "near"):
        row = stats.get(player_id)
        if not row:
            continue
        color = PLAYER_COLORS[player_id]
        if row.get("movement_eligibility") == "not_eligible":
            movement_text = "movement N/A"
        else:
            distance = parse_float(row.get("total_distance_m")) or 0.0
            speed = parse_float(row.get("avg_speed_m_s")) or 0.0
            movement_text = f"{distance:.1f}m  {speed:.1f}m/s"
        if row.get("event_eligibility") == "not_eligible":
            event_text = "events N/A"
        else:
            candidates = parse_int(row.get("reversal_candidate_count")) or 0
            event_text = f"reversal candidates {candidates}"
        _draw_label(
            frame,
            f"{player_id}: {movement_text}  {event_text}",
            (int(24 * ui), y),
            color,
            0.5,
        )
        y += int(38 * ui)


def _topdown_pixel(
    point: tuple[float, float],
    rect: tuple[int, int, int, int],
) -> tuple[int, int] | None:
    if not (0.0 <= point[0] <= COURT_WIDTH_M and 0.0 <= point[1] <= COURT_LENGTH_M):
        return None
    left, top, width, height = rect
    x = left + int(round(point[0] / COURT_WIDTH_M * width))
    y = top + int(round(point[1] / COURT_LENGTH_M * height))
    return x, y


def _court_marking_segments(
    rect: tuple[int, int, int, int],
) -> dict[str, tuple[tuple[int, int], tuple[int, int]]]:
    """Map regulation court markings into the top-down panel rectangle."""
    segments: dict[str, tuple[tuple[int, int], tuple[int, int]]] = {}
    for name, (start_m, end_m) in COURT_MARKINGS_M.items():
        start = _topdown_pixel(start_m, rect)
        end = _topdown_pixel(end_m, rect)
        if start is not None and end is not None:
            segments[name] = (start, end)
    return segments


def _draw_topdown(
    frame,
    player_rows: dict[str, dict[str, str]],
) -> None:
    ui = _frame_ui(frame)
    frame_height, frame_width = frame.shape[:2]
    court_height = min(
        max(120, frame_height - 76),
        max(164, int(round(frame_height * 0.62))),
    )
    court_width = max(70, int(round(court_height * COURT_WIDTH_M / COURT_LENGTH_M)))
    left = max(8, frame_width - court_width - 20)
    top = 38
    rect = (left, top, court_width, court_height)
    panel = frame[max(0, top - 26):top + court_height + 9, max(0, left - 8):left + court_width + 9]
    if panel.size:
        overlay = np.empty_like(panel)
        overlay[:] = (18, 45, 24)
        cv2.addWeighted(overlay, 0.78, panel, 0.22, 0, panel)
    cv2.rectangle(frame, (left, top), (left + court_width, top + court_height), (235, 235, 235), max(2, int(round(2 * ui))))
    for name, (start, end) in _court_marking_segments(rect).items():
        if name == "net":
            cv2.line(frame, start, end, (80, 220, 255), max(2, int(round(2 * ui))), cv2.LINE_AA)
        else:
            cv2.line(frame, start, end, (225, 225, 225), max(1, int(round(ui))), cv2.LINE_AA)
    cv2.putText(
        frame,
        "COURT 6.10 x 13.40m",
        (left - 4, top - 10),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.32 * ui,
        (225, 225, 225),
        max(1, int(round(ui))),
        cv2.LINE_AA,
    )
    cv2.putText(
        frame,
        "FAR",
        (left + 5, int(top + 15 * ui)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.34 * ui,
        PLAYER_COLORS["far"],
        max(1, int(round(ui))),
        cv2.LINE_AA,
    )
    cv2.putText(
        frame,
        "NEAR",
        (left + 5, int(top + court_height - 6 * ui)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.34 * ui,
        PLAYER_COLORS["near"],
        max(1, int(round(ui))),
        cv2.LINE_AA,
    )
    rejected = 0
    for player_id, row in player_rows.items():
        point = player_court_point(row)
        if point is not None:
            pixel = _topdown_pixel(point, rect)
            if pixel is None:
                rejected += 1
                continue
            color = PLAYER_COLORS.get(player_id, (255, 255, 255))
            cv2.circle(frame, pixel, max(5, int(round(5 * ui))), (20, 20, 20), -1, cv2.LINE_AA)
            cv2.circle(frame, pixel, max(4, int(round(4 * ui))), color, -1, cv2.LINE_AA)
            label_x = pixel[0] + 7 if pixel[0] < left + court_width - 34 else pixel[0] - 31
            label_y = int(min(top + court_height - 4, max(top + 12 * ui, pixel[1] - 5)))
            cv2.putText(
                frame,
                player_id,
                (label_x, label_y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.32 * ui,
                color,
                max(1, int(round(ui))),
                cv2.LINE_AA,
            )
    if rejected:
        _draw_label(
            frame,
            f"projection rejected: {rejected}",
            (left - 4, int(top + court_height + 28 * ui)),
            (80, 80, 255),
            0.42,
        )


def should_show_full_rally_summary(frame_id: int, total_frames: int) -> bool:
    return total_frames > 0 and frame_id == total_frames - 1


def _rally_rows(
    grouped: dict[tuple[str, str], list[dict[str, str]]],
    video_stem: str,
    rally_id: str,
) -> list[dict[str, str]]:
    return grouped.get((video_stem, rally_id), [])


SHOT_LABEL_HOLD_SECONDS = 1.0


def visible_shot_speed(rows: list[dict[str, str]], frame_id: int, fps: float) -> dict[str, str] | None:
    # The outgoing speed belongs to the contact, not to the whole rally. A two
    # second hold kept a number on screen through frames where nothing was hit.
    visible = [row for row in rows
        if row.get("status") == "estimated" and row.get("speed_kmh")
        and row.get("available_frame")
        and int(row["available_frame"]) <= frame_id
        < int(row["available_frame"]) + max(1, int(fps * SHOT_LABEL_HOLD_SECONDS))]
    return max(visible, key=lambda row: int(row["available_frame"])) if visible else None


def tracknet_screen_speeds(
    rows: list[dict[str, str]],
    fps: float,
) -> dict[int, float]:
    """Compute TrackNet image-plane speed in pixels per second.

    The delta is divided by the observed frame gap so a hidden frame is not
    silently read as motion. Smoothed coordinates are preferred when the track
    artifact provides them.
    """
    if fps <= 0:
        return {}
    speeds: dict[int, float] = {}
    previous: tuple[int, float, float] | None = None
    for row in sorted(rows, key=lambda item: parse_int(item.get("frame_id")) or -1):
        frame_id = parse_int(row.get("frame_id"))
        point = preferred_point(row, "x", "y")
        visible = str(row.get("visibility", "0")).lower() in {"1", "true"}
        interpolated = str(row.get("is_interpolated", "0")).lower() in {"1", "true"}
        if frame_id is None or point is None or not visible or interpolated:
            continue
        x, y = point
        if previous is not None:
            previous_frame, previous_x, previous_y = previous
            frame_delta = frame_id - previous_frame
            if frame_delta > 0:
                speeds[frame_id] = float(
                    np.hypot(x - previous_x, y - previous_y) * fps / frame_delta
                )
        previous = (frame_id, x, y)
    return speeds


def smooth_screen_speeds(speeds: dict[int, float], window: int = 2) -> dict[int, float]:
    """Median-filter an instantaneous speed series for on-screen display.

    Detection jitter makes a single frame jump by hundreds of km/h. A median
    over the neighbouring frames removes those isolated spikes while leaving a
    real acceleration intact; the underlying per-frame values are unchanged.
    """
    if not speeds:
        return {}
    smoothed: dict[int, float] = {}
    for frame_id in sorted(speeds):
        values = [
            speeds[frame_id + offset]
            for offset in range(-window, window + 1)
            if frame_id + offset in speeds
        ]
        smoothed[frame_id] = float(np.median(values))
    return smoothed


def tracknet_shot_speeds(rows: list[dict[str, str]], fps: float) -> dict[int, float]:
    """Estimate and hold one outgoing speed after a trajectory reversal."""
    points = []
    for row in sorted(rows, key=lambda item: parse_int(item.get("frame_id")) or -1):
        frame_id = parse_int(row.get("frame_id"))
        x, y = parse_float(row.get("x")), parse_float(row.get("y"))
        visible = str(row.get("visibility", "0")).lower() in {"1", "true"}
        if frame_id is not None and x is not None and y is not None and visible:
            points.append((frame_id, x, y))
    if fps <= 0 or len(points) < 5:
        return {}
    speeds = {}
    vectors = {}
    for previous, current in zip(points, points[1:]):
        delta = current[0] - previous[0]
        if delta > 0:
            vx, vy = (current[1] - previous[1]) / delta, (current[2] - previous[2]) / delta
            vectors[current[0]] = (vx, vy)
            speeds[current[0]] = math.hypot(vx, vy) * fps
    events: dict[int, float] = {}
    vector_items = sorted(vectors.items())
    for index in range(1, len(vector_items)):
        frame_id, vector = vector_items[index]
        previous = vector_items[index - 1][1]
        dot = previous[0] * vector[0] + previous[1] * vector[1]
        if dot >= 0 or math.hypot(*previous) < 2 or math.hypot(*vector) < 2:
            continue
        window = [speed for frame, speed in speeds.items() if frame >= frame_id and frame <= frame_id + max(1, int(fps * 0.4))]
        if window:
            shot_speed = max(window)
            for held_frame in range(frame_id, frame_id + max(1, int(fps * 2.0))):
                events[held_frame] = shot_speed
    return events


def tracknet_screen_speed_kmh(screen_speed_px_s: float) -> float:
    """Convert the image-plane estimate to the displayed km/h value."""
    return screen_speed_px_s * 3.6 / 100.0


def render_demo(
    rallies_csv: Path,
    player_tracks_csv: Path,
    shuttle_tracks_csv: Path,
    calibration_dir: Path,
    output_video: Path,
    tactics_events_csv: Path | None = None,
    tactics_summary_csv: Path | None = None,
    action_events_csv: Path | None = None,
    swing_phases_csv: Path | None = None,
    max_rallies: int | None = None,
    trail_length: int = 18,
    event_hold_frames: int = 15,
    show_topdown: bool = True,
    show_stats: bool = True,
    codec: str = "mp4v",
    shot_speeds_csv: Path | None = None,
    writer_factory=None,
    rally_range=None,
    progress=None,
) -> dict[str, object]:
    require_opencv()
    if max_rallies is not None and max_rallies <= 0:
        raise ValueError("max_rallies must be greater than zero")
    if trail_length <= 0:
        raise ValueError("trail_length must be greater than zero")
    if event_hold_frames < 0:
        raise ValueError("event_hold_frames must be non-negative")
    if len(codec) != 4:
        raise ValueError("codec must contain exactly four characters")

    rally_rows = read_csv_rows(rallies_csv)
    selected: list[tuple[dict[str, str], Path]] = []
    for row in rally_rows:
        video_path = Path(row.get("output_path", ""))
        if video_path.exists():
            selected.append((row, video_path))
        if max_rallies is not None and len(selected) >= max_rallies:
            break
    if not selected:
        raise RuntimeError(f"No readable rally videos found in {rallies_csv}")

    players = group_rows_by_rally(read_csv_rows(player_tracks_csv))
    shuttles = group_rows_by_rally(read_csv_rows(shuttle_tracks_csv))
    events = group_rows_by_rally(read_csv_rows(tactics_events_csv)) if tactics_events_csv else {}
    summaries = group_rows_by_rally(read_csv_rows(tactics_summary_csv)) if tactics_summary_csv else {}
    action_events = group_rows_by_rally(read_csv_rows(action_events_csv)) if action_events_csv else {}
    swing_phases = group_rows_by_rally(read_csv_rows(swing_phases_csv)) if swing_phases_csv else {}
    shot_speeds = group_rows_by_rally(read_csv_rows(shot_speeds_csv)) if shot_speeds_csv else {}

    first_capture = cv2.VideoCapture(str(selected[0][1]))
    if not first_capture.isOpened():
        raise RuntimeError(f"Cannot open rally video: {selected[0][1]}")
    output_fps = float(first_capture.get(cv2.CAP_PROP_FPS) or 30.0)
    output_width = int(first_capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    output_height = int(first_capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    first_capture.release()
    if output_width <= 0 or output_height <= 0:
        raise RuntimeError(f"Invalid video dimensions: {selected[0][1]}")

    ensure_parent(output_video)
    if writer_factory:
        writer = writer_factory(output_video, output_fps, (output_width, output_height))
    else:
        writer = cv2.VideoWriter(
            str(output_video),
            cv2.VideoWriter_fourcc(*codec),
            output_fps,
            (output_width, output_height),
        )
        if not writer.isOpened():
            raise RuntimeError(f"Cannot create demo video: {output_video}")

    rendered_frames = 0
    rendered_rallies = 0
    segments = []
    try:
        start, stop = rally_range or (0, len(selected))
        for rally_index, (rally, video_path) in enumerate(selected[start:stop], start=start + 1):
            video_stem = video_path.stem
            rally_id = rally.get("rally_id", "")
            player_frames = index_rows_by_frame(_rally_rows(players, video_stem, rally_id), "player_id")
            shuttle_frames = index_rows_by_frame(_rally_rows(shuttles, video_stem, rally_id))
            event_rows = _rally_rows(events, video_stem, rally_id)
            action_rows = _rally_rows(action_events, video_stem, rally_id)
            phase_rows = _rally_rows(swing_phases, video_stem, rally_id)
            speed_rows = _rally_rows(shot_speeds, video_stem, rally_id)
            shuttle_rows = _rally_rows(shuttles, video_stem, rally_id)
            # Readout: instantaneous image speed, median-filtered for display.
            # The direction-reversal peak is a shot-level number that jumps to
            # the largest single-frame spike, so it stays in the dedicated
            # outgoing-speed pipeline instead of this label.
            screen_speeds = smooth_screen_speeds(
                tracknet_screen_speeds(shuttle_rows, output_fps)
            )
            stat_rows = {
                row.get("player_id", ""): row
                for row in _rally_rows(summaries, video_stem, rally_id)
            }
            # Mark every confirmed contact at the instant it happens. The
            # speed number can only be shown once the outgoing flight window
            # has been observed, so without this the hit itself is invisible
            # for a second.
            contact_marks: list[dict[str, object]] = []
            for row in speed_rows:
                if row.get("status") != "estimated" or not row.get("contact_frame"):
                    continue
                try:
                    contact_frame = int(row["contact_frame"])
                except (TypeError, ValueError):
                    continue
                # Anchor the mark on the hitter's racket hand. The shuttle track
                # is least reliable exactly at contact (racket occlusion), while
                # the pose wrist is measured on the player.
                point = None
                hitter = player_frames.get(contact_frame, {}).get(row.get("player_id", ""))
                shuttle_point = shuttle_image_point(shuttle_frames.get(contact_frame))
                if hitter is not None:
                    wrists = [
                        keypoint
                        for keypoint in pose_keypoints_from_json(hitter.get("pose_keypoints_json"))
                        if keypoint.name in {"left_wrist", "right_wrist"} and keypoint.confidence >= 0.3
                    ]
                    if wrists:
                        if shuttle_point is not None:
                            wrist = min(
                                wrists,
                                key=lambda keypoint: (keypoint.x - shuttle_point[0]) ** 2
                                + (keypoint.y - shuttle_point[1]) ** 2,
                            )
                        else:
                            wrist = max(wrists, key=lambda keypoint: keypoint.confidence)
                        point = (float(wrist.x), float(wrist.y))
                if point is None:
                    point = shuttle_point
                if point is None:
                    continue
                try:
                    available = int(row["available_frame"]) if row.get("available_frame") else None
                except (TypeError, ValueError):
                    available = None
                contact_marks.append({
                    "frame": contact_frame,
                    "point": point,
                    "player": str(row.get("player_id", "")),
                    "speed": row.get("speed_kmh"),
                    "available": available,
                })
            calibration = load_calibration(calibration_dir, video_stem)

            capture = cv2.VideoCapture(str(video_path))
            if not capture.isOpened():
                continue
            source_width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            source_height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            total_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if source_width <= 0 or source_height <= 0:
                capture.release()
                continue
            scale_x = output_width / source_width
            scale_y = output_height / source_height
            ui = ui_scale(output_width)
            frame_id = 0
            trail: list[tuple[int, int]] = []
            last_screen_speed: float | None = None
            speed_hold_age = 0
            speed_hold_limit = max(1, int(round(output_fps * 0.5)))
            while True:
                ok, frame = capture.read()
                if not ok:
                    break
                if frame.shape[1] != output_width or frame.shape[0] != output_height:
                    frame = cv2.resize(frame, (output_width, output_height), interpolation=cv2.INTER_AREA)
                homography = _draw_court_outline(frame, calibration, scale_x, scale_y)
                current_players = player_frames.get(frame_id, {})
                _draw_players(frame, current_players, scale_x, scale_y)
                _draw_shuttle(
                    frame,
                    shuttle_frames.get(frame_id),
                    trail,
                    trail_length,
                    scale_x,
                    scale_y,
                )
                hit_hold = max(2, int(round(output_fps * 0.25)))
                speed_hold = max(2, int(round(output_fps * 0.90)))
                latest_mark = None
                for mark in contact_marks:
                    if int(mark["frame"]) <= frame_id:
                        latest_mark = mark
                for mark in contact_marks:
                    age = frame_id - int(mark["frame"])
                    if 0 <= age < hit_hold:
                        raw_point = mark["point"]
                        mark_point = (
                            int(round(float(raw_point[0]) * scale_x)),
                            int(round(float(raw_point[1]) * scale_y)),
                        )
                        ring = max(2, int(round(2 * ui)))
                        cv2.circle(frame, mark_point, int(20 * ui), (60, 255, 120), ring, cv2.LINE_AA)
                        cv2.circle(frame, mark_point, int(28 * ui), (20, 60, 30), ring, cv2.LINE_AA)
                        _draw_label(
                            frame,
                            "HIT",
                            (mark_point[0] + int(22 * ui), mark_point[1] - int(20 * ui)),
                            (60, 255, 120),
                            0.5,
                        )
                # Only the newest contact keeps a readout, attached to its own
                # marker: a corner label used to linger into the next hit and
                # kept showing the previous player's speed.
                if latest_mark is not None:
                    age = frame_id - int(latest_mark["frame"])
                    if 0 <= age < speed_hold:
                        raw_point = latest_mark["point"]
                        mark_point = (
                            int(round(float(raw_point[0]) * scale_x)),
                            int(round(float(raw_point[1]) * scale_y)),
                        )
                        speed_text = (
                            f"{str(latest_mark['player']).upper()}  "
                            f"{float(latest_mark['speed']):.0f} km/h"
                        )
                        _draw_label(
                            frame,
                            speed_text,
                            (mark_point[0] + int(22 * ui), mark_point[1] + int(30 * ui)),
                            (255, 255, 0),
                            0.6,
                        )
                screen_speed = screen_speeds.get(frame_id)
                if screen_speed is not None:
                    last_screen_speed = screen_speed
                    speed_hold_age = 0
                elif last_screen_speed is not None and speed_hold_age < speed_hold_limit:
                    # Brief hold across detection gaps so the readout does not
                    # flicker between a number and "--".
                    screen_speed = last_screen_speed
                    speed_hold_age += 1
                speed_label = (
                    f"TrackNet screen estimate  {tracknet_screen_speed_kmh(screen_speed):.0f} km/h"
                    if screen_speed is not None
                    else "TrackNet screen estimate  -- km/h"
                )
                _draw_label(
                    frame,
                    speed_label,
                    (int(24 * ui), int(58 * ui)),
                    (0, 255, 255),
                    0.62,
                )
                _draw_events(
                    frame,
                    frame_id,
                    event_rows,
                    homography,
                    event_hold_frames,
                    scale_x,
                    scale_y,
                )
                _draw_biomechanics(
                    frame,
                    frame_id,
                    action_rows,
                    phase_rows,
                    max(event_hold_frames, round(output_fps)),
                )
                if show_stats and should_show_full_rally_summary(frame_id, total_frames):
                    _draw_stats(frame, stat_rows, rally_id, rally_index, len(selected))
                if show_topdown:
                    _draw_topdown(frame, current_players)
                writer.write(frame)
                frame_id += 1
                rendered_frames += 1
            capture.release()
            if writer_factory and frame_id != total_frames:
                raise RuntimeError(f"Incomplete rally {rally_id}")
            if progress:
                progress(rally_index, len(selected))
            if frame_id:
                rendered_rallies += 1
                segments.append(dict(rally_id=rally_id, frames=frame_id))
    finally:
        writer.release()

    if rendered_frames == 0:
        output_video.unlink(missing_ok=True)
        raise RuntimeError("No frames were rendered from the selected rally videos")
    # Record only frames actually written, including partially decoded clips.
    write_json(output_video.with_suffix(".timeline.json"), dict(fps=output_fps, segments=segments))
    return {
        "output_video": str(output_video),
        "rallies": rendered_rallies,
        "frames": rendered_frames,
        "fps": output_fps,
        "width": output_width,
        "height": output_height,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Render a combined annotated demo from pipeline outputs.")
    parser.add_argument("--rallies-csv", type=Path, required=True)
    parser.add_argument("--player-tracks-csv", type=Path, required=True)
    parser.add_argument("--shuttle-tracks-csv", type=Path, required=True)
    parser.add_argument("--calibration-dir", type=Path, required=True)
    parser.add_argument("--tactics-events-csv", type=Path, default=None)
    parser.add_argument("--tactics-summary-csv", type=Path, default=None)
    parser.add_argument("--action-events-csv", type=Path, default=None)
    parser.add_argument("--swing-phases-csv", type=Path, default=None)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-rallies", type=int, default=None)
    parser.add_argument("--trail-length", type=int, default=18)
    parser.add_argument("--event-hold-frames", type=int, default=15)
    parser.add_argument("--no-topdown", action="store_true")
    parser.add_argument("--no-stats", action="store_true")
    parser.add_argument("--codec", default="mp4v")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result = render_demo(
        rallies_csv=args.rallies_csv,
        player_tracks_csv=args.player_tracks_csv,
        shuttle_tracks_csv=args.shuttle_tracks_csv,
        calibration_dir=args.calibration_dir,
        tactics_events_csv=args.tactics_events_csv,
        tactics_summary_csv=args.tactics_summary_csv,
        action_events_csv=args.action_events_csv,
        swing_phases_csv=args.swing_phases_csv,
        output_video=args.output,
        max_rallies=args.max_rallies,
        trail_length=args.trail_length,
        event_hold_frames=args.event_hold_frames,
        show_topdown=not args.no_topdown,
        show_stats=not args.no_stats,
        codec=args.codec,
    )
    print(
        f"Rendered {result['rallies']} rallies / {result['frames']} frames "
        f"-> {result['output_video']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
