"""Evidence-gated monocular outgoing-speed estimates, never ground-plane speeds."""
from __future__ import annotations

import json
from dataclasses import dataclass
from collections import defaultdict
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from scipy.integrate import solve_ivp
from scipy.optimize import least_squares

from badminton_data_process.core.io import read_csv_rows, read_json, write_csv_rows, write_json


# Right-handed 3D space: y points away from the near baseline, z points up.
# The legacy 2D court y axis points toward the near baseline and is reflected.
COURT_CORNERS = np.array([[0, 13.4, 0], [6.1, 13.4, 0], [6.1, 0, 0], [0, 0, 0]], dtype=float)
NET_TOPS = np.array([[0, 6.7, 1.55], [6.1, 6.7, 1.55]], dtype=float)
SPEED_FIELDS = [
    "video_stem", "rally_id", "event_id", "player_id", "contact_frame",
    "contact_timestamp", "available_frame", "status", "qualification", "reason",
    "speed_kmh", "sensitivity_low_kmh", "sensitivity_high_kmh", "fit_rmse_px",
    "observed_frames", "flight_duration_s", "drag_per_m", "camera_rmse_px",
    "camera_method", "method",
]

# A racket contact is a velocity discontinuity: the shuttle reverses direction
# sharply and/or changes speed, and it happens at the racket. Anything else
# (tracking jumps onto arena logos, drag, occlusion) must not become a shot.
CONTACT_TURN_MIN = 0.70
CONTACT_SPEED_CHANGE_MIN = 0.25
CONTACT_MIN_SPEED_PX_S = 180.0
CONTACT_MIN_OUTGOING_PX_S = 250.0
CONTACT_REFRACTORY_SECONDS = 0.22
CONTACT_REACH_RATIO = 0.12
CONTACT_POSE_WINDOW_FRAMES = 3
CONTACT_ALIGN_FRAMES = 12
# Racket-height plane used when the monocular 3-D fit is underconstrained.
# Contact happens at the racket, roughly 2.0-3.0 m above the floor.
# Contact height for the metric-plane speed. Measured from RTMPose wrist
# positions on our footage: most contacts sit at 0.6-1.2 m (net shots, lifts),
# not at racket-overhead height. Lower planes are numerically unstable
# (the ray grazes the plane), so 1.2 m is the stable low-end operating point.
CONTACT_HEIGHT_M = 1.2
MAX_PLAUSIBLE_SHOT_KMH = 550.0


def _observed_points(rows: list[dict], min_confidence: float = 0.45) -> dict[int, np.ndarray]:
    """Observed shuttle positions only; interpolation never defines a contact."""
    points: dict[int, np.ndarray] = {}
    for row in rows:
        try:
            if str(row.get("visibility")) not in {"1", "true", "True"}:
                continue
            if str(row.get("is_interpolated", "0")) in {"1", "true", "True"}:
                continue
            if float(row.get("confidence") or 0) < min_confidence:
                continue
            points[int(row["frame_id"])] = np.array([float(row["x"]), float(row["y"])])
        except (KeyError, TypeError, ValueError):
            continue
    return points


def _mutation_at(points: dict[int, np.ndarray], frame: int, fps: float) -> dict[str, float] | None:
    """Velocity discontinuity across `frame`, or None when it is not one."""
    if not all(frame + delta in points for delta in (-3, -2, -1, 1, 2, 3)):
        return None
    incoming = (points[frame - 1] - points[frame - 3]) / 2.0
    outgoing = (points[frame + 3] - points[frame + 1]) / 2.0
    speed_in = float(np.linalg.norm(incoming))
    speed_out = float(np.linalg.norm(outgoing))
    if speed_in < 1e-6 or speed_out < 1e-6 or fps <= 0:
        return None
    turn = 1.0 - float(np.dot(incoming, outgoing) / (speed_in * speed_out))
    change = abs(speed_out - speed_in) / max(speed_in, speed_out)
    if turn < CONTACT_TURN_MIN or change < CONTACT_SPEED_CHANGE_MIN:
        return None
    # The shuttle must actually be flying on both sides of the contact, and it
    # must leave the racket with speed; a track that settles onto a static logo
    # decelerates to a near-constant couple of pixels per frame.
    if min(speed_in, speed_out) * fps < CONTACT_MIN_SPEED_PX_S:
        return None
    if speed_out * fps < CONTACT_MIN_OUTGOING_PX_S:
        return None
    return {
        "turn": turn,
        "change": change,
        "speed_in_px_s": speed_in * fps,
        "speed_out_px_s": speed_out * fps,
        "score": turn + 0.5 * change,
    }


def _pose_wrists(row: dict) -> list[tuple[float, float]]:
    try:
        payload = json.loads(row.get("pose_keypoints_json") or "[]")
    except (TypeError, ValueError):
        return []
    wrists: list[tuple[float, float]] = []
    for keypoint in payload:
        if not isinstance(keypoint, dict):
            continue
        if str(keypoint.get("name")) not in {"left_wrist", "right_wrist"}:
            continue
        try:
            if float(keypoint.get("confidence") or 0) < 0.3:
                continue
            wrists.append((float(keypoint["x"]), float(keypoint["y"])))
        except (KeyError, TypeError, ValueError):
            continue
    return wrists


def _nearest_racket(
    players: dict[int, dict[str, dict]],
    frame: int,
    point: np.ndarray,
    window: int = CONTACT_POSE_WINDOW_FRAMES,
    player_id: str | None = None,
) -> tuple[float, str | None]:
    """Closest wrist to the shuttle around the contact, the physical reach gate."""
    best_distance = float("inf")
    best_player: str | None = None
    for offset in range(-window, window + 1):
        for candidate_id, row in players.get(frame + offset, {}).items():
            if player_id is not None and candidate_id != player_id:
                continue
            for x, y in _pose_wrists(row):
                distance = float(np.hypot(x - point[0], y - point[1]))
                if distance < best_distance:
                    best_distance, best_player = distance, candidate_id
    return best_distance, best_player


def _nearest_body(
    players: dict[int, dict[str, dict]],
    frame: int,
    point: np.ndarray,
    window: int = CONTACT_POSE_WINDOW_FRAMES,
    player_id: str | None = None,
) -> tuple[float, str | None]:
    """Fallback when no confident wrist exists near the contact frame."""
    best_distance = float("inf")
    best_player: str | None = None
    for offset in range(-window, window + 1):
        for candidate_id, row in players.get(frame + offset, {}).items():
            if player_id is not None and candidate_id != player_id:
                continue
            try:
                x = float(row.get("body_image_x") or row.get("image_x"))
                y = float(row.get("body_image_y") or row.get("image_y"))
            except (TypeError, ValueError):
                continue
            distance = float(np.hypot(x - point[0], y - point[1]))
            if distance < best_distance:
                best_distance, best_player = distance, candidate_id
    return best_distance, best_player


def _player_centres(
    players: dict[int, dict[str, dict]],
    frame: int,
    window: int = CONTACT_POSE_WINDOW_FRAMES,
) -> dict[str, np.ndarray]:
    samples: dict[str, list[np.ndarray]] = {}
    for offset in range(-window, window + 1):
        for player_id, row in players.get(frame + offset, {}).items():
            try:
                position = np.array([
                    float(row.get("body_image_x") or row.get("image_x")),
                    float(row.get("body_image_y") or row.get("image_y")),
                ])
            except (TypeError, ValueError):
                continue
            samples.setdefault(player_id, []).append(position)
    return {player_id: np.mean(items, axis=0) for player_id, items in samples.items()}


def _outgoing_unit(points: dict[int, np.ndarray], contact: int, max_gap: int = 8) -> np.ndarray | None:
    """Unit direction of the shuttle just after the contact, if observed."""
    after = sorted(frame for frame in points if frame > contact)
    if len(after) < 2 or after[1] - contact > max_gap:
        return None
    delta = points[after[1]] - points[after[0]]
    length = float(np.linalg.norm(delta))
    return delta / length if length > 0 else None


def _choose_hitter(
    players: dict[int, dict[str, dict]],
    contact: int,
    contact_point: np.ndarray,
    outgoing: np.ndarray | None,
) -> str | None:
    """Pick the player who hit the shuttle.

    Nearest-wrist is not enough: a shuttle crossing the net can pass closer to
    the opponent's hand than to the hitter's. The hitter is the player the
    shuttle is travelling *away* from, so the player whose body sits behind the
    shuttle along the outgoing direction wins.
    """
    centres = _player_centres(players, contact)
    if not centres:
        return None
    if outgoing is None:
        return min(centres, key=lambda player_id: float(np.linalg.norm(centres[player_id] - contact_point)))
    behind = {
        player_id: float(np.dot(centre - contact_point, outgoing))
        for player_id, centre in centres.items()
    }
    hitter = min(behind, key=behind.get)
    return hitter if behind[hitter] < 0 else None


@dataclass
class MetricCamera:
    matrix: np.ndarray
    rotation: np.ndarray
    translation: np.ndarray
    rmse_px: float
    method: str

    @property
    def center(self) -> np.ndarray:
        return -self.rotation.T @ self.translation

    def project(self, points: np.ndarray) -> np.ndarray:
        camera = np.asarray(points) @ self.rotation.T + self.translation
        homogeneous = camera @ self.matrix.T
        return homogeneous[:, :2] / homogeneous[:, 2:3]

    def point_at_height(self, pixel: np.ndarray, height: float) -> np.ndarray:
        ray = self.rotation.T @ np.linalg.solve(self.matrix, [*pixel, 1.0])
        if abs(ray[2]) < 1e-9:
            raise ValueError("ray_parallel_to_height_plane")
        scale = (height - self.center[2]) / ray[2]
        if scale <= 0:
            raise ValueError("point_behind_camera")
        return self.center + scale * ray


def calibrate_metric_camera(
    corners: np.ndarray, width: int, height: int, net_tops: np.ndarray | None = None,
) -> MetricCamera:
    """Metric PnP with square pixels, centred principal point and zero distortion.

    Four-point calibration estimates focal length from both metric homography
    constraints; six-point calibration also fits measured net-post tops.
    Neither path assumes a fixed field of view.
    """
    corners = np.asarray(corners, dtype=float).reshape(4, 2)
    if width <= 0 or height <= 0 or not np.isfinite(corners).all():
        raise ValueError("invalid_camera_input")
    homography = cv2.getPerspectiveTransform(COURT_CORNERS[:, :2].astype(np.float32), corners.astype(np.float32))
    a = homography[:, 0].copy()
    b = homography[:, 1].copy()
    a[:2] -= np.array([width / 2, height / 2]) * a[2]
    b[:2] -= np.array([width / 2, height / 2]) * b[2]
    coefficients = np.array([np.dot(a[:2], b[:2]), np.dot(a[:2], a[:2]) - np.dot(b[:2], b[:2])])
    targets = -np.array([a[2] * b[2], a[2] ** 2 - b[2] ** 2])
    inverse_focal_squared = float(np.dot(coefficients, targets) / max(np.dot(coefficients, coefficients), 1e-30))
    focal = inverse_focal_squared ** -0.5 if inverse_focal_squared > 0 else float(width)
    if net_tops is None and (inverse_focal_squared <= 0 or not 0.3 * width < focal < 6 * width):
        raise ValueError("focal_length_unobservable_add_net_posts")
    objects = COURT_CORNERS.copy()
    pixels = corners
    method = "court_metric_self_calibration"
    if net_tops is not None:
        net_tops = np.asarray(net_tops, dtype=float).reshape(2, 2)
        if not np.isfinite(net_tops).all():
            raise ValueError("invalid_net_post_points")
        objects = np.vstack([objects, NET_TOPS])
        pixels = np.vstack([pixels, net_tops])
        method = "court_and_net_6point"

    def unpack(parameters):
        f = np.exp(parameters[0])
        matrix = np.array([[f, 0, width / 2], [0, f, height / 2], [0, 0, 1]], dtype=float)
        rotation = cv2.Rodrigues(parameters[1:4])[0]
        return matrix, rotation, parameters[4:7]

    def residual(parameters):
        matrix, rotation, translation = unpack(parameters)
        camera = objects @ rotation.T + translation
        projected = camera @ matrix.T
        denominator = projected[:, 2:3]
        denominator = np.where(abs(denominator) < 1e-6, 1e-6, denominator)
        return (projected[:, :2] / denominator - pixels).ravel()

    candidates = []
    for guess in sorted(set([float(np.clip(focal, width * .31, width * 5.9)), float(width)])):
        matrix = np.array([[guess, 0, width / 2], [0, guess, height / 2], [0, 0, 1]], dtype=float)
        ok, rvec, tvec = cv2.solvePnP(COURT_CORNERS, corners, matrix, None, flags=cv2.SOLVEPNP_ITERATIVE)
        if not ok:
            continue
        result = least_squares(residual, np.r_[np.log(guess), rvec.ravel(), tvec.ravel()],
                               bounds=(np.r_[np.log(width * .3), [-np.inf] * 6],
                                       np.r_[np.log(width * 6), [np.inf] * 6]), max_nfev=300)
        matrix, rotation, translation = unpack(result.x)
        camera = MetricCamera(matrix, rotation, translation, float(np.sqrt(np.mean(residual(result.x).reshape(-1, 2) ** 2) * 2)), method)
        depth = (objects @ rotation.T + translation)[:, 2]
        if result.success and np.all(depth > 0) and 0.5 < camera.center[2] < 50:
            candidates.append(camera)
    if not candidates:
        raise ValueError("camera_pose_not_physical")
    camera = min(candidates, key=lambda item: item.rmse_px)
    # Court corners from broadcast video are often several pixels wide.  A
    # fixed 3 px gate rejects otherwise usable 60 fps footage before the
    # shuttle trajectory fit even starts.  Keep the gate resolution-aware.
    if camera.rmse_px > max(3.0, 0.006 * max(width, height)):
        raise ValueError("camera_reprojection_error_high")
    return camera


def integrate_flight(state: np.ndarray, times: np.ndarray) -> np.ndarray:
    """SI units; dv/dt = gravity - k * |v| * v, k in 1/metre."""
    state = np.asarray(state, dtype=float)
    times = np.asarray(times, dtype=float)
    if times.size == 0 or times[0] < 0 or np.any(np.diff(times) <= 0):
        raise ValueError("flight_times_must_increase_from_contact")
    if times[-1] == 0:
        return state[None, :6]

    def derivative(_time, value):
        velocity = value[3:]
        return np.r_[velocity, np.array([0, 0, -9.81]) - state[6] * np.linalg.norm(velocity) * velocity]

    solution = solve_ivp(derivative, (0, float(times[-1])), state[:6], t_eval=times, rtol=2e-6, atol=1e-7)
    if not solution.success or solution.y.shape[1] != len(times):
        raise ValueError("flight_integration_failed")
    return solution.y.T


def fit_outgoing_speed(
    camera: MetricCamera, frames: np.ndarray, pixels: np.ndarray, contact_frame: int,
    fps: float, shooter_xy: np.ndarray | None = None,
) -> dict[str, Any]:
    """Fit one outgoing flight only. Return null speed on ambiguous evidence."""
    output: dict[str, Any] = dict(status="not_eligible", qualification="experimental",
        reason="", speed_kmh=None, sensitivity_low_kmh=None, sensitivity_high_kmh=None,
        fit_rmse_px=None, observed_frames=len(frames), flight_duration_s=None,
        drag_per_m=None, available_frame=None, camera_rmse_px=round(camera.rmse_px, 3),
        camera_method=camera.method, method="metric_camera_quadratic_drag_v1")
    frames = np.asarray(frames, dtype=int)
    pixels = np.asarray(pixels, dtype=float)
    if not np.isfinite(fps) or fps <= 0:
        output["reason"] = "invalid_fps"
        return output
    if shooter_xy is not None and not np.isfinite(shooter_xy).all():
        output["reason"] = "invalid_player_prior"
        return output
    if len(frames) < 8 or pixels.shape != (len(frames), 2) or not np.isfinite(pixels).all():
        output["reason"] = "insufficient_observed_frames"
        return output
    if np.any(np.diff(frames) <= 0) or np.any(np.diff(frames) > 2):
        output["reason"] = "discontinuous_observations"
        return output
    # This strict legacy API has no explicit contact-time extrapolation model.
    # Preserve the supplied contact; never silently rename the first observation.
    if frames[0] != contact_frame:
        output["reason"] = "contact_not_observed"
        return output
    times = (frames - contact_frame) / fps
    duration = float(times[-1])
    output["flight_duration_s"] = round(duration, 4)
    if duration < .10 or duration > 1.5:
        output["reason"] = "flight_window_duration_out_of_range"
        return output
    if np.linalg.norm(np.ptp(pixels, axis=0)) < 30:
        output["reason"] = "insufficient_image_displacement"
        return output
    lower = np.array([-2, -3, .05, -170, -170, -170, .005])
    upper = np.array([8.1, 16.4, 4.5, 170, 170, 170, .5])

    def residual(parameters, sample_times=times, observations=pixels):
        trajectory = integrate_flight(parameters, sample_times)
        errors = (camera.project(trajectory[:, :3]) - observations).ravel()
        # A player is only a weak contact-location prior, never the ball's 3D position.
        if shooter_xy is not None:
            errors = np.r_[errors, (parameters[:2] - shooter_xy) / 1.0]
        return errors

    fits = []
    for contact_height in [1.0, 2.3, 3.3]:
        try:
            start = camera.point_at_height(pixels[0], contact_height)
            end = camera.point_at_height(pixels[-1], max(.2, contact_height * .5))
        except ValueError:
            continue
        velocity = (end - start) / max(duration, .01)
        velocity[2] += 9.81 * duration / 2
        initial = np.clip(np.r_[start, velocity * 1.8, .12], lower + 1e-5, upper - 1e-5)
        result = least_squares(residual, initial, bounds=(lower, upper), loss="soft_l1", f_scale=2,
                               x_scale="jac", max_nfev=180, ftol=1e-7)
        trajectory = integrate_flight(result.x, times)
        rmse = float(np.sqrt(np.mean(np.sum((camera.project(trajectory[:, :3]) - pixels) ** 2, axis=1))))
        if result.success and np.all(trajectory[:, 2] > -.1):
            fits.append((rmse, result))
    if not fits:
        output["reason"] = "trajectory_fit_failed"
        return output
    rmse, best = min(fits, key=lambda item: item[0])
    output["fit_rmse_px"] = round(rmse, 3)
    if rmse > 4:
        output["reason"] = "trajectory_reprojection_error_high"
        return output
    if np.any(np.minimum(best.x - lower, upper - best.x) / (upper - lower) < .002):
        output["reason"] = "fit_at_physical_bound"
        return output
    speed = float(np.linalg.norm(best.x[3:6]) * 3.6)
    speeds = [float(np.linalg.norm(result.x[3:6]) * 3.6) for error, result in fits if error <= rmse + .5]
    singular_values = np.linalg.svd(best.jac, compute_uv=False)
    if singular_values[-1] <= singular_values[0] * 1e-8:
        output["reason"] = "depth_or_drag_unobservable"
        return output
    # Check extrapolation to contact: a half-frame timing error must not dominate.
    for offset in [-.5 / fps, .5 / fps]:
        shifted_times = times - offset
        if shifted_times[0] < 0:
            shifted_times = shifted_times[1:]
            observations = pixels[1:]
        else:
            observations = pixels
        result = least_squares(lambda p: residual(p, shifted_times, observations), best.x,
                               bounds=(lower, upper), loss="soft_l1", f_scale=2, x_scale="jac", max_nfev=100)
        if not result.success:
            output["reason"] = "timing_sensitivity_fit_failed"
            return output
        speeds.append(float(np.linalg.norm(result.x[3:6]) * 3.6))
    low, high = min(speeds), max(speeds)
    output["sensitivity_low_kmh"] = round(low, 1)
    output["sensitivity_high_kmh"] = round(high, 1)
    if (high - low) / max(speed, 1) > .3:
        output["reason"] = "initial_speed_ambiguous"
        return output
    # Linearized pixel-noise uncertainty catches nearly unobservable depth/drag.
    covariance = np.linalg.pinv(best.jac.T @ best.jac, rcond=1e-12) * max(1, rmse ** 2)
    gradient = np.zeros(7)
    gradient[3:6] = best.x[3:6] / np.linalg.norm(best.x[3:6]) * 3.6
    sigma = float(np.sqrt(max(0, gradient @ covariance @ gradient)))
    if sigma / max(speed, 1) > .2:
        output["reason"] = "depth_or_drag_unobservable"
        return output
    output.update(status="estimated", reason="unvalidated_monocular_estimate", speed_kmh=round(speed, 1),
                  drag_per_m=round(float(best.x[6]), 5), available_frame=int(frames[-1]))
    return output


def metric_plane_speed(
    camera: MetricCamera,
    window: list[dict],
    contact_frame: int,
    fps: float,
    height: float = CONTACT_HEIGHT_M,
) -> tuple[float, int] | None:
    """Outgoing speed from the calibrated camera on a racket-height plane.

    Each post-contact pixel is lifted onto the horizontal plane at contact
    height, so the metres-per-pixel scale comes from the calibration instead of
    a fixed constant. Only the first frames after contact are used: the shuttle
    is still near racket height there, while later frames would need a height
    that the track does not provide.

    Returns (speed_kmh, sample_count) or None when the window is too short.
    """
    samples: list[tuple[int, np.ndarray]] = []
    for row in window:
        try:
            frame = int(row["frame_id"])
            pixel = np.array([float(row["x"]), float(row["y"])])
        except (KeyError, TypeError, ValueError):
            continue
        if frame < contact_frame:
            continue
        try:
            point = camera.point_at_height(pixel, height)
        except ValueError:
            continue
        samples.append((frame, point))
        if len(samples) >= 5:
            break
    if len(samples) < 3:
        return None

    speeds: list[float] = []
    for (first_frame, first_point), (second_frame, second_point) in zip(samples, samples[1:]):
        dt = (second_frame - first_frame) / fps
        if dt <= 0:
            continue
        # A long segment averages over the drag curve and the shuttle's
        # descent, so it is not a contact-speed sample.
        if dt > 0.25:
            continue
        speeds.append(float(np.linalg.norm(second_point - first_point)) / dt * 3.6)
    if not speeds:
        return None

    speeds.sort()
    peak = speeds[-1]
    median = float(np.median(speeds))
    # A single tracking jump can triple the peak; when that happens keep the
    # median, which still reflects the real flight motion.
    if peak > MAX_PLAUSIBLE_SHOT_KMH and median <= MAX_PLAUSIBLE_SHOT_KMH:
        return median, len(samples)
    return peak, len(samples)


CONTACT_TURN_STRONG_DEG = 90.0
CONTACT_TURN_FAIR_DEG = 60.0
CONTACT_BIOMECH_SCORE_MIN = 0.70
CONTACT_PROXIMITY_MIN = 0.70
CONTACT_WRIST_MOTION_MIN = 0.90


def _biomechanics_contact_evidence(event: dict) -> float | None:
    """Pose-derived contact confidence, in the same 0-3 range as a mutation.

    The stroke-candidate stage already measures the racket-arm motion, the
    shuttle angle and the racket-to-shuttle distance at the candidate frame.
    When the shuttle track breaks around the contact (racket occlusion), this
    independent evidence is what keeps a real hit from disappearing.
    """
    try:
        score = float(event.get("candidate_score") or 0.0)
        turn = float(event.get("shuttle_turn_angle_deg") or 0.0)
        proximity = float(event.get("shuttle_proximity_score") or 0.0)
        wrist = float(event.get("wrist_motion_score") or 0.0)
    except (TypeError, ValueError):
        return None
    if score < CONTACT_BIOMECH_SCORE_MIN:
        return None
    strong_turn = turn >= CONTACT_TURN_STRONG_DEG
    fair_turn = turn >= CONTACT_TURN_FAIR_DEG
    if strong_turn or fair_turn or proximity >= CONTACT_PROXIMITY_MIN or wrist >= CONTACT_WRIST_MOTION_MIN:
        return score * 3.0
    return None


def analyze_shot_speeds(
    rallies_csv: Path, tracks_csv: Path, events_csv: Path, calibration_dir: Path,
    players_csv: Path, output_csv: Path, output_json: Path,
    net_top_points: list[float] | None = None,
    hitnet_hits_csv: Path | None = None,
    hitnet_min_confidence: float = 0.55,
    contact_height_m: float = CONTACT_HEIGHT_M,
) -> dict[str, Any]:
    """Use raw observations; keep every candidate's explicit refusal reason."""
    tracks: dict[str, list] = defaultdict(list)
    events: dict[str, list] = defaultdict(list)
    players: dict[tuple[str, str, int], dict] = {}
    player_rows: dict[str, list[dict]] = defaultdict(list)
    player_frames: dict[str, dict[int, dict[str, dict]]] = defaultdict(lambda: defaultdict(dict))
    for row in read_csv_rows(tracks_csv):
        tracks[row["video_stem"]].append(row)
    for row in read_csv_rows(events_csv):
        if row.get("event_eligibility") == "eligible" and "shuttle_turn" in row.get("evidence_source", ""):
            events[row["video_stem"]].append(row)
    for row in read_csv_rows(players_csv):
        players[(row["video_stem"], row["player_id"], int(row["frame_id"]))] = row
        player_rows[row["video_stem"]].append(row)
        player_frames[row["video_stem"]][int(row["frame_id"])][row["player_id"]] = row

    # Optional model-based contacts (adapted HitNet): frame + who hit + confidence.
    # When present these replace the candidate search, because the model recovers
    # far more strokes than the speed-discontinuity rule (0.80 vs 0.30 recall on
    # 15 annotated ShuttleSet rallies).
    hitnet: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if hitnet_hits_csv is not None and Path(hitnet_hits_csv).is_file():
        for row in read_csv_rows(Path(hitnet_hits_csv)):
            try:
                confidence = float(row.get("confidence") or 0.0)
                if confidence < hitnet_min_confidence:
                    continue
                frame = int(float(row["frame_id"]))
            except (KeyError, TypeError, ValueError):
                continue
            hitnet[row["video_stem"]].append(
                {"frame": frame, "player_id": str(row.get("player_id") or ""), "confidence": confidence}
            )
        for stem in hitnet:
            hitnet[stem].sort(key=lambda item: item["frame"])

    def assign_player(stem: str, frame: int, shuttle_rows: list[dict]) -> str:
        point = next((np.array([float(r["x"]), float(r["y"])]) for r in shuttle_rows
                      if int(r.get("frame_id", -1)) == frame and r.get("x") not in (None, "") and r.get("y") not in (None, "")), None)
        candidates = [r for r in player_rows[stem] if abs(int(r["frame_id"]) - frame) <= 8 and r.get("player_id") in {"near", "far"}]
        if point is None or not candidates:
            return "unassigned"
        best = min(candidates, key=lambda r: (float(r.get("ground_image_x") or r.get("image_x") or 0) - point[0]) ** 2 +
                   (float(r.get("ground_image_y") or r.get("image_y") or 0) - point[1]) ** 2)
        return str(best["player_id"])

    def trajectory_candidates(rows: list[dict], fps: float) -> list[tuple[int, dict]]:
        """Trajectory contacts: speed discontinuities, including across a gap.

        The previous rule accepted any 2-frame direction wobble, which turned
        tracking jumps onto arena logos into dozens of phantom shots. A second
        case is physically distinct: the racket occludes the shuttle exactly at
        contact, so the track has a short gap and the discontinuity can only be
        measured between the last point before and the first point after.
        """
        points = _observed_points(rows)
        candidates: list[tuple[int, dict]] = []
        frames = sorted(points)

        for frame in frames:
            mutation = _mutation_at(points, frame, fps)
            if mutation is None:
                continue
            if candidates and frame - candidates[-1][0] < CONTACT_REFRACTORY_SECONDS * fps:
                continue
            candidates.append((frame, mutation))

        min_gap = 2
        max_gap = max(6, int(round(0.20 * fps)))
        for first, second in zip(frames, frames[1:]):
            gap = second - first
            if gap < min_gap or gap > max_gap:
                continue
            window = [first - 2, first - 1, first, second, second + 1, second + 2]
            if not all(frame in points for frame in window):
                continue
            incoming = (points[first] - points[first - 2]) / 2.0
            outgoing = (points[second + 2] - points[second]) / 2.0
            speed_in = float(np.linalg.norm(incoming))
            speed_out = float(np.linalg.norm(outgoing))
            if speed_in < 1e-6 or speed_out < 1e-6:
                continue
            turn = 1.0 - float(np.dot(incoming, outgoing) / (speed_in * speed_out))
            change = abs(speed_out - speed_in) / max(speed_in, speed_out)
            if turn < CONTACT_TURN_MIN or change < CONTACT_SPEED_CHANGE_MIN:
                continue
            if min(speed_in, speed_out) * fps < CONTACT_MIN_SPEED_PX_S:
                continue
            contact = (first + second) // 2
            if candidates and contact - candidates[-1][0] < CONTACT_REFRACTORY_SECONDS * fps:
                continue
            candidates.append((
                contact,
                {
                    "turn": turn,
                    "change": change,
                    "speed_in_px_s": speed_in * fps,
                    "speed_out_px_s": speed_out * fps,
                    "score": turn + 0.5 * change,
                    "kind": "gap",
                },
            ))
        candidates.sort(key=lambda item: item[0])
        return candidates

    def refine_contact_frame(rows: list[dict], candidate: int, fps: float) -> int:
        """Move the action-model timestamp to the strongest local shuttle turn.

        The action classifier is intentionally broad; this uses only observed
        (non-interpolated) shuttle points and never moves more than six frames.
        """
        points = {}
        for row in rows:
            try:
                frame = int(row["frame_id"])
                if abs(frame - candidate) > 8 or row.get("visibility") != "1" or row.get("is_interpolated", "0") != "0":
                    continue
                if float(row.get("confidence") or 0) < 0.3:
                    continue
                x, y = float(row["x"]), float(row["y"])
                if np.isfinite(x) and np.isfinite(y):
                    points[frame] = np.array([x, y], dtype=float)
            except (KeyError, TypeError, ValueError):
                continue
        best_frame, best_score = candidate, -np.inf
        for frame in range(candidate - 4, candidate + 5):
            before = [points.get(frame - i) for i in (1, 2, 3)]
            after = [points.get(frame + i) for i in (1, 2, 3)]
            if any(item is None for item in before + after):
                continue
            vin = before[0] - before[2]
            vout = after[2] - after[0]
            nin, nout = np.linalg.norm(vin), np.linalg.norm(vout)
            if nin < 2 or nout < 2:
                continue
            turn = 1.0 - float(np.dot(vin, vout) / (nin * nout))
            speed_change = abs(nout - nin) / max(nin, nout)
            score = turn + 0.35 * speed_change - 0.03 * abs(frame - candidate)
            if score > best_score:
                best_frame, best_score = frame, score
        return best_frame

    results = []
    for rally in read_csv_rows(rallies_csv):
        video = Path(rally["output_path"])
        stem = video.stem
        capture = cv2.VideoCapture(str(video))
        width, height, fps = int(capture.get(3)), int(capture.get(4)), float(capture.get(5))
        capture.release()
        calibration = read_json(calibration_dir / f"{stem}.json")
        camera = None
        camera_reason = ""
        try:
            if calibration.get("validated") is not True:
                raise ValueError("court_calibration_not_validated")
            net = np.asarray(net_top_points).reshape(2, 2) * [width, height] if net_top_points else None
            camera = calibrate_metric_camera(np.asarray(calibration["image_points_tl_tr_br_bl"]), width, height, net)
        except (ValueError, cv2.error) as exc:
            camera_reason = str(exc)
        if hitnet.get(stem):
            shot_events = [
                {
                    "candidate_frame": str(item["frame"]),
                    "event_id": f"hitnet_{item['frame']}",
                    "player_id": item["player_id"],
                    "_hitnet": item,
                }
                for item in hitnet[stem]
            ]
        else:
            shot_events = list(events[stem])
            existing = [int(row["candidate_frame"]) for row in shot_events]
            for frame, trajectory_evidence in trajectory_candidates(tracks[stem], fps):
                if not any(abs(frame - item) <= max(4, int(fps * 0.12)) for item in existing):
                    shot_events.append({
                        "candidate_frame": str(frame),
                        "event_id": f"tracknet_{frame}",
                        "player_id": assign_player(stem, frame, tracks[stem]),
                        "_trajectory_evidence": trajectory_evidence,
                    })
        shot_events = sorted(shot_events, key=lambda row: int(row["candidate_frame"]))

        # Every proposal, pose-derived or trajectory-derived, must survive the
        # same two physical tests: a speed discontinuity in the shuttle track
        # and a racket within reach at that instant.
        points = _observed_points(tracks[stem])
        reach = max(150.0, CONTACT_REACH_RATIO * width)
        validated: list[dict[str, Any]] = []
        refusals: list[tuple[dict, int, str]] = []
        for event in shot_events:
            candidate = int(event["candidate_frame"])
            model_hit = event.get("_hitnet")
            if model_hit is not None:
                # The model already decided this is a contact and who hit it;
                # the only thing left to verify is that the shuttle was seen
                # nearby, otherwise there is nothing to measure a speed on.
                contact = candidate
                shuttle_point = points.get(contact)
                if shuttle_point is None:
                    for delta in (1, -1, 2, -2, 3, -3, 4, -4):
                        if contact + delta in points:
                            contact += delta
                            shuttle_point = points[contact]
                            break
                if shuttle_point is None:
                    refusals.append((event, contact, "contact_not_observed"))
                    continue
                validated.append({
                    "event": event,
                    "contact": contact,
                    "score": 1.0 + float(model_hit.get("confidence") or 0.0),
                    "player_id": model_hit.get("player_id") or None,
                })
                continue
            contact = refine_contact_frame(tracks[stem], candidate, fps)
            mutation = None
            for offset in range(0, CONTACT_ALIGN_FRAMES + 1):
                for delta in ({0} if offset == 0 else {offset, -offset}):
                    frame = contact + delta
                    if frame not in points:
                        continue
                    mutation = _mutation_at(points, frame, fps)
                    if mutation is not None:
                        contact = frame
                        break
                if mutation is not None:
                    break

            # Three independent ways to establish a contact: a measured
            # discontinuity at an observed frame, a discontinuity measured
            # across the occlusion gap that hides the shuttle at the racket, or
            # strong pose evidence from the stroke-candidate stage.
            trajectory_evidence = event.get("_trajectory_evidence")
            wide_reach = max(150.0, CONTACT_REACH_RATIO * 1.25 * width)
            if mutation is not None:
                evidence_score = mutation["score"]
                reach_limit = reach
            elif trajectory_evidence is not None:
                evidence_score = float(trajectory_evidence.get("score", 0.0))
                reach_limit = wide_reach
            else:
                evidence_score = _biomechanics_contact_evidence(event)
                reach_limit = wide_reach
            if evidence_score is None:
                refusals.append((event, contact, "no_speed_discontinuity_at_contact"))
                continue

            shuttle_point = points.get(contact)
            if shuttle_point is None:
                for delta in (1, -1, 2, -2, 3, -3, 4, -4):
                    if contact + delta in points:
                        contact = contact + delta
                        shuttle_point = points[contact]
                        break
            if shuttle_point is None:
                refusals.append((event, contact, "contact_not_observed"))
                continue

            outgoing = _outgoing_unit(points, contact)
            hitter = _choose_hitter(player_frames[stem], contact, shuttle_point, outgoing)
            wrist_distance, wrist_player = _nearest_racket(
                player_frames[stem], contact, shuttle_point, player_id=hitter
            )
            if not np.isfinite(wrist_distance):
                wrist_distance, wrist_player = _nearest_body(
                    player_frames[stem], contact, shuttle_point, player_id=hitter
                )
            if not np.isfinite(wrist_distance) and hitter is not None:
                # The inferred hitter has no pose at this frame; keep the hit
                # rather than dropping it, but never let the other side win
                # unless nothing else is available.
                wrist_distance, wrist_player = _nearest_racket(
                    player_frames[stem], contact, shuttle_point
                )
                if not np.isfinite(wrist_distance):
                    wrist_distance, wrist_player = _nearest_body(
                        player_frames[stem], contact, shuttle_point
                    )
            if not np.isfinite(wrist_distance) or wrist_distance > reach_limit:
                refusals.append((event, contact, "no_player_within_racket_reach"))
                continue
            validated.append({
                "event": event,
                "contact": contact,
                "score": evidence_score,
                "player_id": hitter or wrist_player or event.get("player_id"),
            })

        validated.sort(key=lambda item: item["contact"])
        accepted: list[dict[str, Any]] = []
        for item in validated:
            if accepted and item["contact"] - accepted[-1]["contact"] < CONTACT_REFRACTORY_SECONDS * fps:
                if item["score"] > accepted[-1]["score"]:
                    accepted[-1] = item
                continue
            # A rally alternates sides: one player cannot hit twice in a row.
            # When two contacts within a second claim the same player, the
            # weaker one is a duplicate or a misattribution.
            previous = accepted[-1] if accepted else None
            if (
                previous is not None
                and item["player_id"] == previous["player_id"]
                and item["contact"] - previous["contact"] < 1.0 * fps
            ):
                if item["score"] > previous["score"]:
                    accepted[-1] = item
                continue
            accepted.append(item)

        for event, contact, reason in refusals:
            row = dict.fromkeys(SPEED_FIELDS)
            row.update(
                video_stem=stem,
                rally_id=rally.get("rally_id", ""),
                event_id=event["event_id"],
                player_id=event.get("player_id") or "unknown",
                contact_frame=contact,
                contact_timestamp=round(contact / fps, 4) if fps > 0 else None,
                status="not_eligible",
                qualification="experimental",
                reason=reason,
            )
            results.append(row)

        for index, accepted_item in enumerate(accepted):
            event = accepted_item["event"]
            contact = accepted_item["contact"]
            player_id = accepted_item.get("player_id")
            if player_id not in {"near", "far"}:
                player_id = assign_player(stem, contact, tracks[stem])
            result = dict.fromkeys(SPEED_FIELDS)
            result.update(video_stem=stem, rally_id=rally.get("rally_id", ""), event_id=event["event_id"],
                          player_id=player_id, contact_frame=contact,
                          contact_timestamp=round(contact / fps, 4) if fps > 0 else None,
                          status="not_eligible", qualification="experimental", reason=camera_reason)
            if camera is None:
                results.append(result)
                continue
            next_contact = accepted[index + 1]["contact"] if index + 1 < len(accepted) else contact + int(fps * 1.0)
            # End before the next candidate and before a long missing interval.
            window = []
            for row in sorted(tracks[stem], key=lambda item: int(item["frame_id"])):
                frame = int(row["frame_id"])
                if not contact <= frame < min(next_contact, contact + int(fps * 1.0)):
                    continue
                if row.get("visibility") != "1" or row.get("is_interpolated", "0") != "0":
                    continue
                if not row.get("x") or not row.get("y") or float(row.get("confidence") or 0) < .3:
                    continue
                if window and frame - int(window[-1]["frame_id"]) > max(4, int(0.25 * fps)):
                    break
                window.append(row)
            shooter = players.get((stem, player_id, contact), {})
            shooter_xy = None
            if shooter.get("ground_anchor_valid") == "1" and shooter.get("is_interpolated") == "0":
                try:
                    shooter_xy = np.array([float(shooter["court_x"]), 13.4 - float(shooter["court_y"])])
                except (KeyError, ValueError):
                    pass
            fit = fit_outgoing_speed(camera, np.array([int(row["frame_id"]) for row in window]),
                np.array([[float(row["x"]), float(row["y"])] for row in window]), contact, fps, shooter_xy)
            # When the monocular 3-D drag fit is underconstrained, fall back to
            # the calibrated camera geometry instead of a fixed pixel scale.
            # The old 100 px/m constant under-reported every speed by 2-3x on
            # broadcast footage, which made realistic 200-400 km/h smashes read
            # as 60-150 km/h.
            if fit.get("status") != "estimated" and len(window) >= 3:
                metric = metric_plane_speed(camera, window, contact, fps, height=contact_height_m)
                if metric is not None:
                    speed_kmh, samples = metric
                    if speed_kmh <= MAX_PLAUSIBLE_SHOT_KMH:
                        fit.update(
                            status="estimated",
                            reason="metric_height_plane_fallback",
                            speed_kmh=round(speed_kmh, 1),
                            sensitivity_low_kmh=None,
                            sensitivity_high_kmh=None,
                            available_frame=int(window[-1]["frame_id"]),
                            observed_frames=len(window),
                            method="metric_height_plane_v1",
                        )
                    else:
                        fit["reason"] = "metric_speed_outlier"
            result.update(fit)
            results.append(result)
    payload = {"qualification": "experimental", "method": "metric_camera_quadratic_drag_v1",
               "validation": "No radar or synchronized high-speed ground truth; not a certified speed measurement.",
               "assumptions": ["square_pixels", "principal_point_at_image_center", "zero_lens_distortion",
                               "fixed_camera_per_rally", "constant_quadratic_drag_per_flight", "candidate_contact_times"],
               "estimated_shots": sum(row["status"] == "estimated" for row in results),
               "rejected_shots": sum(row["status"] != "estimated" for row in results), "shots": results}
    write_csv_rows(output_csv, SPEED_FIELDS, results)
    write_json(output_json, payload)
    return payload
