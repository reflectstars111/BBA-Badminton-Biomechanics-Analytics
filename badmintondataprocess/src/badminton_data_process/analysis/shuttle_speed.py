from __future__ import annotations

import json
import math
import argparse
import csv
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Iterable, Mapping, Sequence

import cv2
import numpy as np
from scipy.optimize import least_squares


@dataclass(frozen=True)
class SpeedEstimate:
    status: str
    qualification: str
    estimated_initial_speed_kmh: float | None
    peak_speed_kmh: float | None
    fit_rmse_px: float | None
    trajectory_rows: int
    observed_rows: int
    fps: float
    method: str
    contact_frame_id: int | None = None
    contact_speed_kmh: float | None = None
    speed_curve: tuple[dict[str, object], ...] = ()
    warnings: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def _number(value: object) -> float | None:
    try:
        if value in (None, ""):
            return None
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _read_calibration(path: Path) -> tuple[np.ndarray, np.ndarray]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    image_points = np.asarray(
        payload.get("image_points_tl_tr_br_bl"), dtype=np.float64
    )
    if image_points.shape != (4, 2):
        raise ValueError("calibration must contain four image corner points")
    homography = np.asarray(payload.get("homography_image_to_court"), dtype=np.float64)
    if homography.shape != (3, 3):
        raise ValueError("calibration must contain a 3x3 image-to-court homography")
    return image_points, homography


def _camera_pose(
    image_points: np.ndarray,
    width: int,
    height: int,
    horizontal_fov_deg: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Recover a pose from the court homography under an explicit FOV prior."""
    focal = width / (2.0 * math.tan(math.radians(horizontal_fov_deg) / 2.0))
    camera_matrix = np.array(
        [[focal, 0.0, width / 2.0], [0.0, focal, height / 2.0], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    court_points = np.array(
        [[0.0, 0.0], [6.10, 0.0], [6.10, 13.40], [0.0, 13.40]],
        dtype=np.float64,
    )
    homography = cv2.getPerspectiveTransform(
        court_points.astype(np.float32), image_points.astype(np.float32)
    ).astype(np.float64)
    ok, rotations, translations, _ = cv2.decomposeHomographyMat(
        homography, camera_matrix
    )
    if ok <= 0:
        raise ValueError("unable to decompose court homography")
    # Select the physically plausible solution with the camera above the court.
    candidates = []
    for rotation, translation in zip(rotations, translations):
        camera_center = -rotation.T @ translation.reshape(3)
        candidates.append((camera_center[2], rotation, translation.reshape(3)))
    valid = [candidate for candidate in candidates if candidate[0] > 0]
    if not valid:
        valid = candidates
    _, rotation, translation = max(valid, key=lambda item: item[0])
    return camera_matrix, np.column_stack((rotation, translation))


def _project(points: np.ndarray, camera_matrix: np.ndarray, pose: np.ndarray) -> np.ndarray:
    camera_points = (pose[:, :3] @ points.T + pose[:, 3:4]).T
    pixels = (camera_matrix @ camera_points.T).T
    return pixels[:, :2] / pixels[:, 2:3]


def _trajectory_model(
    state: np.ndarray,
    times: np.ndarray,
    camera_matrix: np.ndarray,
    pose: np.ndarray,
    drag: float,
) -> np.ndarray:
    position = state[:3]
    velocity = state[3:]
    # A simple quadratic-drag model is intentionally explicit. The fitted
    # initial velocity is an estimate, not a direct 3D measurement.
    speeds = np.linalg.norm(velocity)
    if speeds < 1e-9:
        positions = position + times[:, None] * velocity
    else:
        decay = np.exp(-drag * times)
        positions = position + velocity * ((1.0 - decay) / drag)[:, None]
        positions[:, 2] -= 0.5 * 9.81 * times * times
    return _project(positions, camera_matrix, pose)


def estimate_initial_speed(
    rows: Iterable[Mapping[str, object]],
    calibration_path: str | Path,
    *,
    video_width: int,
    video_height: int,
    fps: float,
    horizontal_fov_deg: float = 70.0,
    drag: float = 0.08,
    min_observed_rows: int = 8,
    contact_frame_ids: Sequence[int] | None = None,
) -> SpeedEstimate:
    """Estimate 3D initial shuttle speed from one calibrated video track.

    The estimator uses the court homography plus an assumed camera FOV to
    recover a camera pose, then fits a gravity/drag trajectory to image points.
    The result is marked experimental because monocular depth and camera FOV
    are not uniquely observable from four court points alone.
    """
    points: list[tuple[int, float, float, float]] = []
    for row in rows:
        frame_id = _number(row.get("frame_id"))
        x, y, timestamp = (_number(row.get(key)) for key in ("x", "y", "timestamp"))
        visible = str(row.get("visibility", "1")) in {"1", "true", "True"}
        interpolated = str(row.get("is_interpolated", "0")) in {"1", "true", "True"}
        if frame_id is None:
            frame_id = timestamp * fps if timestamp is not None else None
        if x is not None and y is not None and timestamp is not None and frame_id is not None and visible and not interpolated:
            points.append((int(round(frame_id)), timestamp, x, y))
    if len(points) < min_observed_rows:
        return SpeedEstimate(
            status="not_eligible", qualification="experimental",
            estimated_initial_speed_kmh=None, peak_speed_kmh=None, fit_rmse_px=None,
            trajectory_rows=len(points), observed_rows=len(points), fps=fps,
            method="monocular_ballistic_fit",
            warnings=("insufficient_observed_track",),
        )

    image_points, _ = _read_calibration(Path(calibration_path))
    camera_matrix, pose = _camera_pose(image_points, video_width, video_height, horizontal_fov_deg)

    segments: list[list[tuple[int, float, float, float]]] = []
    for point in points:
        if not segments or point[0] - segments[-1][-1][0] > 2:
            segments.append([])
        segments[-1].append(point)
    windows: list[tuple[list[tuple[int, float, float, float]], int | None]] = []
    for segment in segments:
        if len(segment) <= 32:
            if len(segment) >= min_observed_rows:
                windows.append((segment, None))
            continue
        for start in range(0, len(segment) - min_observed_rows + 1, 4):
            window = segment[start:start + 32]
            if len(window) >= min_observed_rows:
                windows.append((window, None))

    contact_windows: list[tuple[list[tuple[int, float, float, float]], int]] = []
    point_frames = [point[0] for point in points]
    for contact_frame in sorted(set(contact_frame_ids or ())):
        start_index = next(
            (index for index, frame_id in enumerate(point_frames) if frame_id >= contact_frame),
            None,
        )
        if start_index is None:
            continue
        point_frame = point_frames[start_index]
        segment = next(
            (candidate for candidate in segments if candidate and candidate[0][0] <= point_frame <= candidate[-1][0]),
            None,
        )
        if segment is None:
            continue
        segment_start = next(index for index, point in enumerate(segment) if point[0] >= contact_frame)
        window = segment[segment_start:segment_start + 32]
        if len(window) >= min_observed_rows:
            contact_windows.append((window, contact_frame))
    windows.extend((window, contact_frame) for window, contact_frame in contact_windows)
    if not windows:
        return SpeedEstimate(
            status="not_eligible", qualification="experimental",
            estimated_initial_speed_kmh=None, peak_speed_kmh=None, fit_rmse_px=None,
            trajectory_rows=len(points), observed_rows=len(points), fps=fps,
            method="monocular_ballistic_fit",
            warnings=("no_contiguous_flight_window",),
        )

    fitted_windows: list[tuple[float, int, float, float, int | None]] = []
    best: tuple[float, np.ndarray, np.ndarray, int, bool] | None = None
    for window, anchor_frame in windows:
        observed = np.asarray(window, dtype=np.float64)
        times = observed[:, 1] - observed[0, 1]
        pixels = observed[:, 2:4]

        def residual(state: np.ndarray) -> np.ndarray:
            prediction = _trajectory_model(state, times, camera_matrix, pose, drag)
            return (prediction - pixels).reshape(-1)

        initial = np.array([3.05, 6.70, 1.5, 0.0, -8.0, 2.0], dtype=np.float64)
        result = least_squares(residual, initial, bounds=(
            np.array([-10.0, -10.0, 0.05, -100.0, -100.0, -100.0]),
            np.array([16.0, 24.0, 12.0, 100.0, 100.0, 100.0]),
        ))
        errors = residual(result.x).reshape(-1, 2)
        rmse = float(np.sqrt(np.mean(np.sum(errors * errors, axis=1))))
        start_frame = int(window[0][0])
        start_speed = float(np.linalg.norm(result.x[3:])) * 3.6
        fitted_windows.append((rmse, start_frame, start_speed, float(times[-1]), anchor_frame))
        if best is None or rmse < best[0]:
            best = (rmse, result.x, times, start_frame, result.success)

    assert best is not None
    rmse, state, times, contact_frame_id, fit_success = best
    velocity = state[3:]
    initial_speed = float(np.linalg.norm(velocity))
    sample_times = np.linspace(0.0, max(float(times[-1]), 0.0), 64)
    decay = np.exp(-drag * sample_times)
    velocities = velocity[None, :] * decay[:, None]
    velocities[:, 2] -= 9.81 * sample_times
    peak_speed = float(np.max(np.linalg.norm(velocities, axis=1)))
    warnings = ["camera_fov_prior_required", "monocular_depth_not_directly_observed"]
    if rmse > 8.0:
        warnings.append("trajectory_fit_error_high")
    fitted_windows.sort(key=lambda item: item[1])
    accepted_contact_windows = [
        item for item in fitted_windows if item[4] is not None and item[0] <= 8.0
    ]
    selected_contact = min(accepted_contact_windows, key=lambda item: item[0]) if accepted_contact_windows else None
    contact_frame = selected_contact[4] if selected_contact is not None else None
    contact_speed = selected_contact[2] if selected_contact is not None else None
    if contact_frame_ids and selected_contact is None:
        warnings.append("contact_event_fit_rejected")
    speed_curve = tuple(
        {
            "frame_id": frame_id,
            "speed_kmh": round(speed, 2),
            "fit_rmse_px": round(window_rmse, 3),
            "window_duration_s": round(duration, 4),
            "contact_window": anchor_frame is not None,
            "contact_frame_id": anchor_frame,
        }
        for window_rmse, frame_id, speed, duration, anchor_frame in fitted_windows
    )
    status = "success" if fit_success and rmse <= 8.0 else "not_eligible"
    if status != "success":
        initial_speed_value = None
        peak_speed_value = None
        contact_frame_value = None
        contact_speed_value = None
    else:
        initial_speed_value = initial_speed * 3.6
        peak_speed_value = peak_speed * 3.6
        contact_frame_value = contact_frame
        contact_speed_value = contact_speed
    return SpeedEstimate(
        status, "experimental", initial_speed_value, peak_speed_value, round(rmse, 3),
        len(points), len(points), fps, "monocular_ballistic_fit",
        contact_frame_value, contact_speed_value, speed_curve, tuple(warnings),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Estimate monocular shuttle initial speed.")
    parser.add_argument("track_csv", type=Path)
    parser.add_argument("--calibration", required=True, type=Path)
    parser.add_argument("--video", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=Path("outputs/shuttle_speed.json"))
    parser.add_argument("--horizontal-fov-deg", type=float, default=70.0)
    parser.add_argument("--drag", type=float, default=0.08)
    parser.add_argument(
        "--events",
        type=Path,
        help="Action-event CSV; candidate_frame values anchor outgoing-speed windows.",
    )
    args = parser.parse_args(argv)

    capture = cv2.VideoCapture(str(args.video))
    if not capture.isOpened():
        raise SystemExit(f"cannot open video: {args.video}")
    width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
    capture.release()
    with args.track_csv.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    contact_frame_ids: list[int] = []
    if args.events is not None:
        with args.events.open(newline="", encoding="utf-8") as handle:
            for event in csv.DictReader(handle):
                if event.get("event_eligibility", "eligible").strip().lower() not in {"", "eligible"}:
                    continue
                try:
                    contact_frame_ids.append(int(float(event["candidate_frame"])))
                except (KeyError, TypeError, ValueError):
                    continue
    estimate = estimate_initial_speed(
        rows,
        args.calibration,
        video_width=width,
        video_height=height,
        fps=fps,
        horizontal_fov_deg=args.horizontal_fov_deg,
        drag=args.drag,
        contact_frame_ids=contact_frame_ids,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(estimate.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(estimate.as_dict(), ensure_ascii=False, indent=2))
    return 0 if estimate.status == "success" else 2
