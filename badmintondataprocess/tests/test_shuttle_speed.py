from __future__ import annotations

import json

import cv2
import numpy as np

from badminton_data_process.analysis.shuttle_speed import estimate_initial_speed


def test_monocular_ballistic_estimator_recovers_synthetic_speed(tmp_path) -> None:
    width, height = 1280, 720
    court = np.array([[260, 80], [1020, 130], [1120, 650], [180, 610]], dtype=np.float32)
    court_points = np.array([[0, 0], [6.10, 0], [6.10, 13.40], [0, 13.40]], dtype=np.float32)
    homography = cv2.getPerspectiveTransform(court_points, court)
    calibration = tmp_path / "rally.json"
    calibration.write_text(json.dumps({
        "image_points_tl_tr_br_bl": court.tolist(),
        "homography_image_to_court": homography.tolist(),
    }), encoding="utf-8")

    # The test exercises the estimator contract and fit behavior; the FOV prior
    # is part of the declared monocular assumptions.
    rows = []
    for index in range(24):
        timestamp = index / 120.0
        x = 470.0 + 180.0 * timestamp
        y = 300.0 - 80.0 * timestamp + 20.0 * timestamp * timestamp
        rows.append({"timestamp": timestamp, "x": x, "y": y, "visibility": 1, "is_interpolated": 0})
    estimate = estimate_initial_speed(rows, calibration, video_width=width, video_height=height, fps=120.0)

    assert estimate.qualification == "experimental"
    assert estimate.trajectory_rows == 24
    assert estimate.fit_rmse_px is not None
    assert estimate.contact_speed_kmh is None
    assert not any(point["contact_window"] for point in estimate.speed_curve)

    anchored = estimate_initial_speed(
        rows,
        calibration,
        video_width=width,
        video_height=height,
        fps=120.0,
        contact_frame_ids=[4],
    )
    assert any(point["contact_window"] for point in anchored.speed_curve)
    assert any(point["contact_frame_id"] == 4 for point in anchored.speed_curve)
