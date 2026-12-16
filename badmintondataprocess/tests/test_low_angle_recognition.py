import json

import numpy as np
import pytest

from badminton_data_process.analysis.biomechanics import bst, events
from badminton_data_process.tracking.player.low_angle import LowAngleTracker, shoe_contact
from badminton_data_process.tracking.player.anchors import AnchorSource
from types import SimpleNamespace
from badminton_data_process.webui.adapter import stroke_classification_overrides
from badminton_data_process.webui.stroke_review import _alternatives


def _candidate(x, y, h):
    return dict(bbox=(x - 10, y - h, x + 10, y), bottom_center=(x, y), score=.85)


def _tracker():
    # Court extends from y=200 to y=334, the net is at y=267.
    matrix = np.array([[.1, 0., 0.], [0., .1, -20.], [0., 0., 1.]])
    return LowAngleTracker(matrix, ("near", "far"), 2, 3, 100, 100)


def test_joint_assignment_preserves_lifted_ankles_and_excludes_background():
    tracker = _tracker()
    far, near = _candidate(20, 190, 100), _candidate(30, 295, 160)
    bystander = _candidate(40, 106, 85)
    a = tracker.select([near, bystander, far])
    assert a["far"][0] == far["bbox"] and a["near"][0] == near["bbox"]
    assert far["bottom_center"] == (20, 190)
    assert tracker.select([])["far"][0] is None
    jump = _candidate(20, 177, 100)
    assert tracker.select([jump])["far"][0] == jump["bbox"]
    for _ in range(4):
        assert tracker.select([bystander])["far"][0] is None
    assert tracker.select([jump])["far"][0] is None


def test_one_detection_at_net_is_never_two_players():
    result = _tracker().select([_candidate(30, 262, 100)])
    assert sum(box is not None for box, _, _ in result.values()) == 1


def test_distant_ghost_after_occlusion_is_not_an_immediate_reacquisition():
    tracker = LowAngleTracker(np.diag([.01, .01, 1.]), ("far",), 2, 3, 100, 100)
    tracker.select([_candidate(40, 300, 130)])
    for _ in range(4):
        tracker.select([])
    assert tracker.select([_candidate(550, 300, 130)])["far"][0] is None
    assert tracker.select([_candidate(70, 300, 130)])["far"][0] is not None


def test_shoe_boundary_uses_observed_pixels_and_abstains_without_them():
    frame = np.full((360, 160, 3), (130, 200, 120), dtype=np.uint8)
    candidate = _candidate(80, 280, 200)
    candidate["pose"] = SimpleNamespace(anchor_keypoints=lambda: {"left_ankle": (80, 280, .88)})
    assert shoe_contact(frame, candidate, .35) is None
    frame[275:295, 62:98] = 220
    edge = shoe_contact(frame, candidate, .35)
    assert edge is not None and edge.source == AnchorSource.POSE_SHOE_EDGE
    assert edge.y == 295 and edge.x == 80
    assert shoe_contact(frame, candidate, .9) is None
    frame[295:] = 180
    assert shoe_contact(frame, candidate, .35) is None


def _player(i):
    points = {"right_wrist": (200, 100), "right_elbow": (180, 100),
              "left_shoulder": (130, 90), "right_shoulder": (150, 90)}
    return dict(frame_id=i, timestamp=i / 50, player_id="far", bbox_y1=40, bbox_y2=160,
                pose_keypoints_json=json.dumps([dict(name=k, x=x, y=y, confidence=.9)
                                                for k, (x, y) in points.items()]))


def _ball(i, x, y=100):
    return dict(frame_id=i, timestamp=i / 50, x=x, y=y, confidence=.9, visibility=1)


def test_turn_supported_despite_an_outlier_and_not_from_interpolation():
    balls = [_ball(i, 200 - 8 * abs(i - 10)) for i in range(21)]
    balls[7]["x"] = 800
    contacts = events.detect_action_events([_player(10)], balls, low_angle=True)
    assert [c["candidate_frame"] for c in contacts] == [10]
    assert contacts[0]["event_version"] == events.LOW_ANGLE_EVENT_VERSION
    assert "two_sided_flight" in contacts[0]["evidence_source"]
    balls[10]["is_interpolated"] = 1
    assert not events.detect_action_events([_player(10)], balls, low_angle=True)


def test_single_shuttle_spike_is_not_a_low_angle_contact():
    balls = [_ball(i, 100 if i != 10 else 200) for i in range(21)]
    assert events.detect_action_events([_player(10)], balls)
    assert not events.detect_action_events([_player(10)], balls, low_angle=True)


def test_highlight_at_stationary_wrist_cannot_trigger_a_contact():
    balls = [_ball(i, 200 - 8 * abs(i - 10)) for i in range(21)]
    balls[10]["observation_source"] = "motion"
    assert not events.detect_action_events([_player(10)], balls, low_angle=True)


def test_flight_hint_requires_sustained_climb_and_is_only_a_review_option():
    balls = [_ball(i, 200, 100 - i * 12) for i in range(16)]
    hint = events._flight_hint(balls, 0, _player(0), .35)
    assert hint == "lift_review"
    assert "挑球" in _alternatives(dict(evidence_source=hint))
    assert not events._flight_hint([_ball(i, 200, -99 if i == 12 else 100)
                                    for i in range(16)], 0, _player(0), .35)


def test_vote_does_not_inflate_top_two_confidence():
    voted = bst._temporal_vote([(1, .7), (2, .2)], [(2, .6), (3, .3)])
    assert voted[0] == pytest.approx((2, .4))
    assert voted[1] == pytest.approx((1, .35))


def test_installer_weights_use_matching_architecture(tmp_path):
    installed = tmp_path / "weights/bst/bst_AP_JnB_bone_train_partial_0p25_merged_2.pt"
    installed.parent.mkdir(parents=True)
    installed.touch()
    config = stroke_classification_overrides(tmp_path / "badmintondataprocess")["biomechanics_analysis"]
    assert config["bst_weights"] == str(installed)
    assert config["bst_model_name"] == "BST_AP"
