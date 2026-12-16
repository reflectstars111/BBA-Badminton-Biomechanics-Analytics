import json

import numpy as np
import pytest

from badminton_data_process.analysis.biomechanics import bst, sequence, stroke_training
from badminton_data_process.analysis.biomechanics.events import LOW_ANGLE_EVENT_VERSION
from badminton_data_process.analysis.biomechanics.racket import match_pose


def test_racket_requires_handle_wrist_and_shuttle_rim_agreement():
    points = np.array([[180, 100, .7], [150, 100, .8], [100, 100, .7],
                       [165, 110, .6], [165, 90, .7]])
    pred = [(points, .65)]
    a = match_pose(pred, (180, 100), {"right": (105, 100)}, 220)
    assert a[0].hand == "right" and (a[0].x, a[0].y) == (165, 100)
    assert len(json.loads(a[1])) == 5
    assert not match_pose(pred, (180, 100), {"left": (165, 100)}, 220)
    assert not match_pose(pred, (280, 100), {"right": (100, 100)}, 220)
    assert not match_pose(pred, (180, 100), {}, 220)
    assert not match_pose([(points, .1)], (180, 100), {"right": (100, 100)}, 220)
    points[2, 2] = .1
    assert not match_pose(pred, (180, 100), {"right": (100, 100)}, 220)


def _candidate(side, i=0, score=.82):
    return dict(event_version=LOW_ANGLE_EVENT_VERSION, candidate_frame=i, candidate_timestamp=i/50,
                event_eligibility="eligible", player_id=side, candidate_score=score, evidence_count=2,
                evidence_source="wrist_motion|two_sided_flight", shuttle_turn_angle_deg=112,
                classification_reject_reason="predicted_player_mismatch", model_id="primary", top2_json="[]")


def test_outgoing_direction_only_resolves_existing_close_alternatives():
    balls = [dict(timestamp=i/50, x=150 - 4*i, y=100) for i in range(12)]
    people = {0: [dict(player_id="near", body_image_x=200), dict(player_id="far", body_image_x=50)]}
    far, near = _candidate("far"), _candidate("near", score=.80)
    args = balls, {0: 0}, {"far": 100, "near": 110}, people
    assert sequence.resolve([far], {0: [far]}, *args)[0]["player_id"] == "far"
    result = sequence.resolve([far], {0: [far, near]}, *args)[0]
    assert result["player_id"] == "near" and "role_reselected" in result["evidence_source"]
    assert not sequence._link(balls[:2] + balls[9:], 100)
    assert not sequence._link([*balls[:5], dict(balls[5], x=999), *balls[6:]], 100)


def test_arc_and_continuous_reversal_are_distinct():
    balls = [dict(timestamp=i/50, x=150+i, y=100+.14*(i-10)**2) for i in range(21)]
    assert sequence._smooth_arc(balls, 10, 100)
    for i, b in enumerate(balls):
        b["x"] = 160 - abs(i-10)
    assert not sequence._smooth_arc(balls, 10, 100)


def test_far_retry_preserves_original_and_excludes_conflicting_contacts(monkeypatch):
    far = dict(_candidate("far"), evidence_source="two_sided_flight|wrist_motion|racket_head")
    original = [far, dict(far, player_id="near"), dict(far, classification_reject_reason=""),
                dict(far, evidence_source="wrist_motion|smooth_arc_review|racket_head"),
                dict(far, evidence_source="wrist_motion"), dict(far, event_version="overhead")]

    def classify(events, *args, **kwargs):
        assert events == [far] and kwargs["min_confidence"] == .55
        return [dict(far, classification_eligibility="eligible", classification_reject_reason="",
                     model_id="BST/BST_0/two_windows", stroke_class="lift")]

    monkeypatch.setattr(bst, "classify_events_with_bst", classify)
    bst.second_view(original, [], [], None, keypoint_threshold=.35, min_confidence=.45)
    assert original[0]["primary_model_id"] == "primary"
    assert original[0]["primary_rejection"] == "predicted_player_mismatch"
    assert original[0]["stroke_class"] == "lift"
    assert all("stroke_class" not in e for e in original[1:])


def test_non_racket_arm_does_not_veto_low_shot():
    pose = json.dumps([dict(name=name, x=100, y=y, confidence=.9) for name, y in
                       (("nose", 80), ("left_wrist", 50), ("right_wrist", 120))])
    players = [dict(player_id="far", frame_id=i, pose_keypoints_json=pose) for i in range(3)]
    event = _candidate("far", 1)
    assert bst._overhead_conflict(event, players, .35, "lift")
    assert not bst._overhead_conflict(dict(event, racket_hand="right"), players, .35, "lift")


def _data():
    labels, people, balls = [], [], []
    for j in range(6):
        common = dict(video_stem="clip", rally_id=str(j))
        labels.append(dict(common, player_id="near", reference_frame=10,
                           stroke_class="lift" if j % 2 else "net_drop", review_status="accepted"))
        people.append(dict(common, frame_id=10, player_id="near", bbox_y1=0, bbox_y2=200))
        for i in range(30):
            balls.append(dict(common, frame_id=i, timestamp=i/50, visibility=1, confidence=.85,
                              x=20+i, y=160-(i-10)*(10 if j%2 else 1)))
    return labels, people, balls


def test_review_only_training_disallows_leakage_and_interpolation():
    pytest.importorskip("sklearn")
    labels, people, balls = _data()
    index = stroke_training.FlightFeatures(people, balls)
    mixed = [*labels, dict(labels[1], review_status="pending"),
             dict(labels[1], review_status="rejected"), dict(labels[1], review_status="assistant_draft")]
    model = stroke_training.train(mixed, people, balls)
    assert model["leave_one_rally_out"] == dict(correct=6, evaluated=6, total=6)
    assert model["skipped"] == {"unreviewed_or_rejected": 3}
    event = dict(labels[0], candidate_frame=10)
    assert stroke_training.suggest(json.loads(json.dumps(model)), index, event) is None
    assert stroke_training.suggest(dict(model, groups=[], source="assistant_draft"), index, event) is None
    assert stroke_training.suggest(dict(model, groups=[], source="synthetic"), index, event) is None
    assert stroke_training.suggest(dict(model, groups=[]), index, event) == "net_drop"
    with pytest.raises(ValueError, match="Duplicate"):
        stroke_training.training_rows(labels + labels[:1], index)
    balls[10]["is_interpolated"] = 1
    assert stroke_training.FlightFeatures(people, balls).extract(event, 10) is None
