import json

import numpy as np
import pytest

from badminton_data_process.tracking.shuttle.low_angle import associate, changing_peaks, motion_peaks
from badminton_data_process.webui.stroke_review import feedback_choices, review_candidates


def test_consensus_aligns_head_indices_and_flushes_partial_windows():
    torch = pytest.importorskip("torch")
    from badminton_data_process.tracking.shuttle.tracknet import TrackNetDetector

    detector = TrackNetDetector("unused", device="cpu")
    detector._bg_mode = "concat"
    detector._seq_len = 3

    def predict(tensor):
        result = torch.zeros(1, 3, 288, 512)
        for j in range(3):
            x = round(float(tensor[0, 3 + 3 * j, 0, 0]) * 255)
            result[0, j, 15, x] = (.9, .6, .3)[j]
        return result

    detector._model = predict
    frames = [np.full((288, 512, 3), x, np.uint8) for x in range(10, 15)]
    peaks = detector.consensus_peaks(frames, {})
    assert [p[0][1] for p in peaks] == list(range(10, 15))
    assert [p[0][0] for p in peaks] == pytest.approx([.6, .6, .6, .45, .3])
    assert detector.consensus_peaks(frames[:1], {})[0][0][0] == pytest.approx(.3)


def test_stationary_distractor_reversal_gap_and_scaling():
    peaks = [[(.99, 300, 40), (.75, 50 + 6 * abs(i - 9), 70)] for i in range(19)]
    peaks[5].pop()
    result = associate(peaks, (1024, 576), 50., .15)
    assert result[5]["x"] is None and result[5]["observation_source"] == "missing"
    assert [row["x"] for row in result if row["visibility"]] == [
        100 + 12 * abs(i - 9) for i in range(19) if i != 5]
    assert not associate([[(.99, 250, 50)]], (512, 288), 50., .15)[0]["visibility"]


def test_motion_highlights_require_model_support():
    frames = [np.zeros((288, 512, 3), np.uint8) for _ in range(15)]
    for i, frame in enumerate(frames):
        frame[20:23, 100:103] = 255
        frame[70:73, 30+6*i:33+6*i] = 255
    motion = motion_peaks(frames, 50.)
    assert motion[7] == [(255., 73., 71.)]
    tracks = associate([[] for _ in frames], (512, 288), 50., .15, motion)
    assert not any(t["visibility"] for t in tracks)
    peaks = [[(.9, 31 + 6 * i, 71)] if i != 7 else [] for i in range(15)]
    recovered = associate(peaks, (512, 288), 50., .15, motion)
    assert recovered[7]["observation_source"] == "motion"
    assert recovered[7]["x"] == 73 and recovered[6]["observation_source"] == "tracknet"


def test_unchanged_pixels_and_low_confidence_drift_cannot_sustain_a_track():
    images = [np.full((288, 512), 155, np.uint8) for _ in range(20)]
    peaks = [[(.92, 150 + i, 100)] for i in range(20)]
    assert not any(changing_peaks(images, peaks, 50.))
    images[10][100, 160] = 255
    assert changing_peaks(images, peaks, 50.)[10] == peaks[10]
    weak = [[(.22, 150 + i, 100)] for i in range(20)]
    assert not any(b["visibility"] for b in associate(weak, (512, 288), 50., .15))


def test_unrelated_edge_track_cannot_replace_active_central_shuttle():
    peaks = [[(.55, 180 + 3*i, 145)] for i in range(25)]
    for i in range(9, 25):
        peaks[i].append((.99, 509 - 2*i, 15 + 2*i))
    tracked = associate(peaks, (512, 288), 50., .15)
    assert [b["x"] for b in tracked] == [180 + 3*i for i in range(25)]
    boundary = [[(.8, 390 + 5*i, 145)] for i in range(23)]
    assert associate(boundary, (512, 288), 50., .15)[-1]["x"] == 500


def test_fast_run_requires_distinct_observations_between_anchors():
    peaks = [[(.9, 40 + 8*i, 90)] if i < 5 or i > 26 else [] for i in range(32)]
    motion = [[(160, 40 + 8*i, 90)] if i != 13 else [] for i in range(32)]
    result = associate(peaks, (512, 288), 50., .15, motion)
    assert result[15]["observation_source"] == "motion" and result[15]["x"] == 160
    assert not result[13]["visibility"]
    repeated = associate(peaks, (512, 288), 50., .15, [[(210, 160, 90)]] * 32)
    assert not repeated[15]["visibility"]
    with pytest.raises(ValueError):
        associate(peaks, (512, 288), 50., .15, motion[:-1])


def test_side_conflict_is_reviewable_and_kept_out_of_predictions(tmp_path):
    event = dict(video_stem="match", rally_id="1", event_id="a", candidate_frame=20,
                 player_id="far", event_eligibility="eligible", evidence_source="wrist_motion|lift_review",
                 classification_reject_reason="predicted_player_mismatch", classification_eligibility="not_eligible",
                 top2_json=json.dumps([dict(player_id="near", stroke_class="lift", confidence=.7)]))
    report = dict(run_dir=str(tmp_path), biomechanics=dict(events=[event]))
    shots = review_candidates(report, [])
    assert not shots[0]["prediction"] and not shots[0]["source"]
    assert "均提示挑球，击球方有冲突" in feedback_choices(shots, dict(sides={}))[0][0]
    flight = dict(stem="match", rally="1", event_id="a", first_frame=20, source="")
    assert review_candidates(report, [flight])[0]["side_warning"] == shots[0]["side_warning"]
    assert "side_warning" not in flight
    flight["source"] = "人工纠正"
    assert not review_candidates(report, [flight])[0].get("side_warning")
