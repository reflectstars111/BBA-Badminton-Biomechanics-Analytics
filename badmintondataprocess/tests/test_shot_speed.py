from __future__ import annotations

import cv2
import numpy as np
import pytest
from scipy.integrate import odeint

from badminton_data_process.analysis.shot_speed import (
    COURT_CORNERS, NET_TOPS, MetricCamera, _biomechanics_contact_evidence,
    _choose_hitter, _mutation_at, calibrate_metric_camera, fit_outgoing_speed,
    integrate_flight, metric_plane_speed,
)


def known_camera():
    center = np.array([11., 22., 9.])
    forward = np.array([3.05, 6.7, 0]) - center
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, [0, 0, 1])
    right /= np.linalg.norm(right)
    down = np.cross(forward, right)
    rotation = np.array([right, down, forward])
    return MetricCamera(np.array([[1300., 0, 640], [0, 1300., 360], [0, 0, 1]]),
                        rotation, -rotation @ center, 0., "synthetic_ground_truth")


@pytest.mark.parametrize("use_net", [False, True])
def test_camera_recovers_metric_height_and_distance(use_net):
    camera = known_camera()
    recovered = calibrate_metric_camera(camera.project(COURT_CORNERS), 1280, 720,
                                       camera.project(NET_TOPS) if use_net else None)
    assert recovered.center == pytest.approx(camera.center, abs=.005)
    assert recovered.matrix[0, 0] == pytest.approx(1300, abs=.5)
    point = np.array([2.2, 8., 2.7])
    assert recovered.point_at_height(camera.project(point[None])[0], 2.7) == pytest.approx(point, abs=.005)


def test_front_parallel_court_rejects_unobservable_focal_length():
    with pytest.raises(ValueError, match="focal_length_unobservable"):
        calibrate_metric_camera(np.array([[300, 200], [900, 200], [900, 600], [300, 600]]), 1280, 720)


def test_broadcast_corner_order_recovers_camera_above_near_baseline():
    # Coordinates from the deployment sample catch the legacy 2D y reflection.
    corners = np.array([[440.04, 267], [843.365, 267], [979.54, 640], [310.733, 640]])
    camera = calibrate_metric_camera(corners, 1280, 720)
    assert camera.center[1] < 0
    assert camera.center[2] > 0
    assert camera.rmse_px < .1
    assert camera.project(COURT_CORNERS) == pytest.approx(corners, abs=.1)


def test_quadratic_drag_obeys_closed_form_horizontal_deceleration():
    # Very short interval keeps gravity's contribution to |v| negligible.
    state = np.array([3., 10., 3., 0., -90., 0., .15])
    times = np.array([0., .001, .002])
    actual = integrate_flight(state, times)
    expected = -90 / (1 + .15 * 90 * times)
    assert actual[:, 4] == pytest.approx(expected, rel=1e-6)
    assert actual[-1, 5] < 0


def test_outgoing_speed_recovers_independent_synthetic_drag_trajectory():
    camera = known_camera()
    initial = np.array([2., 10., 2.8, 4., -35., 6.])
    drag = .13
    fps = 120.
    frames = np.arange(40)
    times = frames / fps

    def derivative(state, _time):
        return np.r_[state[3:], [0, 0, -9.81] - drag * np.linalg.norm(state[3:]) * state[3:]]

    trajectory = odeint(derivative, initial, times, rtol=1e-10, atol=1e-10)
    pixels = camera.project(trajectory[:, :3])
    result = fit_outgoing_speed(camera, frames, pixels, 0, fps)
    assert result["status"] == "estimated", result
    assert result["speed_kmh"] == pytest.approx(np.linalg.norm(initial[3:]) * 3.6, rel=.025)
    assert result["available_frame"] == 39
    assert result["qualification"] == "experimental"


@pytest.mark.parametrize("frames,contact,reason", [
    (np.arange(4), 0, "insufficient_observed_frames"),
    (np.r_[np.arange(5), np.arange(10, 18)], 0, "discontinuous_observations"),
    (np.arange(4, 20), 0, "contact_not_observed"),
])
def test_missing_evidence_never_becomes_zero_or_fake_speed(frames, contact, reason):
    result = fit_outgoing_speed(known_camera(), frames, np.column_stack([frames, frames]) * 10, contact, 30.)
    assert result["status"] == "not_eligible"
    assert result["speed_kmh"] is None
    assert result["reason"] == reason


def test_contact_is_a_velocity_discontinuity():
    fps = 60.0
    straight = {frame: np.array([float(15 * (frame - 7)), 0.0]) for frame in range(7, 14)}
    assert _mutation_at(straight, 10, fps) is None

    reversed_points = {frame: np.array([float(15 * (frame - 7)), 0.0]) for frame in range(7, 11)}
    reversed_points.update({
        10: np.array([45.0, 0.0]),
        11: np.array([10.0, 0.0]),
        12: np.array([-25.0, 0.0]),
        13: np.array([-60.0, 0.0]),
    })
    mutation = _mutation_at(reversed_points, 10, fps)
    assert mutation is not None
    assert mutation["turn"] > 1.5
    assert mutation["speed_out_px_s"] > mutation["speed_in_px_s"]


def test_track_settling_on_a_static_object_is_not_a_contact():
    faster_in = {frame: np.array([float(15 * (frame - 7)), 0.0]) for frame in range(7, 11)}
    slower_out = {
        10: np.array([45.0, 0.0]),
        11: np.array([42.0, 0.0]),
        12: np.array([39.0, 0.0]),
        13: np.array([36.0, 0.0]),
    }
    points = {**faster_in, **slower_out}
    assert _mutation_at(points, 10, 60.0) is None


def test_metric_plane_speed_recovers_a_known_outgoing_speed():
    """The fallback must use the camera scale, not a fixed px-per-metre constant."""
    camera = known_camera()
    fps = 120.0
    speed_m_s = 80.0  # 288 km/h
    start = np.array([3.0, 8.0, 2.5])
    rows = []
    for index in range(5):
        point = start + np.array([0.0, -speed_m_s * index / fps, 0.0])
        pixel = camera.project(point[None])[0]
        rows.append({"frame_id": str(index), "x": str(pixel[0]), "y": str(pixel[1])})
    result = metric_plane_speed(camera, rows, 0, fps, height=float(start[2]))
    assert result is not None
    assert result[0] == pytest.approx(speed_m_s * 3.6, rel=0.02)


def test_pose_evidence_keeps_a_hit_when_the_shuttle_track_breaks():
    strong = {
        "candidate_score": "0.9",
        "shuttle_turn_angle_deg": "140",
        "shuttle_proximity_score": "0.45",
        "wrist_motion_score": "1.0",
    }
    assert _biomechanics_contact_evidence(strong) == pytest.approx(2.7)

    # Weak on every axis: no sharp turn, shuttle not close, racket barely moving.
    weak = {
        "candidate_score": "0.8",
        "shuttle_turn_angle_deg": "45",
        "shuttle_proximity_score": "0.5",
        "wrist_motion_score": "0.4",
    }
    assert _biomechanics_contact_evidence(weak) is None

    # A hard racket swing alone is enough; the pose stage already checked that
    # the shuttle is near this player.
    swing = {
        "candidate_score": "0.8",
        "shuttle_turn_angle_deg": "45",
        "shuttle_proximity_score": "0.5",
        "wrist_motion_score": "1.0",
    }
    assert _biomechanics_contact_evidence(swing) == pytest.approx(2.4)

    low_score = {
        "candidate_score": "0.5",
        "shuttle_turn_angle_deg": "140",
        "shuttle_proximity_score": "0.9",
        "wrist_motion_score": "1.0",
    }
    assert _biomechanics_contact_evidence(low_score) is None


def test_hitter_is_the_player_behind_the_outgoing_direction():
    """A shuttle can pass closer to the opponent's hand than to the hitter's."""
    players = {
        10: {
            "near": {"body_image_x": "800", "body_image_y": "700"},
            "far": {"body_image_x": "1050", "body_image_y": "700"},
        }
    }
    contact = np.array([1000.0, 700.0])
    assert _choose_hitter(players, 10, contact, np.array([1.0, 0.0])) == "near"
    assert _choose_hitter(players, 10, contact, np.array([-1.0, 0.0])) == "far"
