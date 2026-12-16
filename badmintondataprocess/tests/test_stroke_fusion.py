import json

import pytest

from badminton_data_process.analysis.biomechanics import stroke_fusion as fusion
from badminton_data_process.analysis.biomechanics import stroke_training as flight


def sample(i=0):
    side = "near"
    key = dict(video_stem="clip", rally_id=str(i), player_id=side)
    event = dict(key, candidate_frame=10, racket_hand="right", racket_source="RacketVision",
                 racket_head_x=125, racket_head_y=110)
    annotation = dict(key, reference_frame=10, review_status="accepted",
                      stroke_class="lift" if i % 2 else "net_drop")
    people = []
    for frame in (5, 10, 15):
        points = [dict(name="right_" + name, x=x, y=y, confidence=.85)
                  for name, x, y in (("wrist", 100, 140-frame), ("shoulder", 75, 95),
                                     ("elbow", 90, 115))]
        people.append(dict(key, frame_id=frame, timestamp=frame/50, bbox_y1=0, bbox_y2=200,
                           pose_keypoints_json=json.dumps(points)))
    balls = [dict(key, frame_id=j, timestamp=j/50, x=130 + j - 10, y=110-(j-10)*(1+i%2*5),
                  visibility=1, confidence=.9) for j in range(30)]
    return annotation, event, people, balls


def test_measured_pose_and_racket_geometry_without_classifier_inputs():
    label, event, players, balls = sample()
    index = fusion.FusionIndex(players, balls, [event])
    values = index.extract(label, 10)
    assert len(values) == len(fusion.FEATURES)
    assert values[-4:] == pytest.approx([-.075, .1, .125, .025])
    assert values[-6:-4] == pytest.approx([.025, .025])
    assert values == index.extract(dict(label, stroke_class="drive", model_id="other"), 10)
    players[0]["is_interpolated"] = True
    assert fusion.FusionIndex(players, balls, [event]).extract(label, 10)[-6] is None


@pytest.mark.parametrize("change", [dict(player_id="far"), dict(candidate_frame=11),
                                    dict(rally_id="unrelated"), dict(racket_hand="left"),
                                    dict(racket_head_x="nan"), dict(racket_head_y=350)])
def test_racket_alignment_and_hand_required(change):
    label, event, players, balls = sample()
    values = fusion.FusionIndex(players, balls, [dict(event, **change)]).extract(label, 10)
    assert values[-4:] == [None] * 4
    assert values[0] is not None


def test_partial_observations_are_neutral_and_contact_must_be_real():
    label, event, players, balls = sample()
    without_flight = fusion.FusionIndex(players, balls[10:11], [event]).extract(label, 10)
    assert without_flight[0] is None and without_flight[-1] is not None
    players[1]["pose_keypoints_json"] = "[]"
    assert fusion.FusionIndex(players, balls, [event]).extract(label, 10) == (
        flight.FlightFeatures(players, balls).extract(label, 10) + [None] * 12)
    assert fusion.FusionIndex(players, balls[10:11], [event]).extract(label, 10) is None
    balls[10]["is_interpolated"] = True
    assert fusion.FusionIndex(players, balls, [event]).extract(label, 10) is None


def test_fold_scoped_normalization_and_provenance():
    pytest.importorskip("sklearn")
    labels, events, players, balls = zip(*(sample(i) for i in range(6)))
    players = [p for group in players for p in group]
    balls = [b for group in balls for b in group]
    model = fusion.train(labels, players, balls, events[:1])
    assert model["coverage"] == {"flight": 6, "pose": 6, "racket": 1}
    assert not any(model["available"][-4:])
    assert model["ablation"]["flight_pose_racket"]["flight_subset"]["evaluated"] == 6
    assert len(model["ablation"]["flight"]["folds"]) == 6
    index = fusion.FusionIndex(players, balls, events)
    assert fusion.suggest(model, index, events[0]) is None
    model = json.loads(json.dumps(model, allow_nan=False))
    assert fusion.suggest(model, index, events[0]) is None
    model["groups"] = []
    assert fusion.suggest(model, index, events[0]) == "net_drop"
    for source in ("assistant_draft", "synthetic", "fine_badminton_research"):
        assert fusion.suggest(dict(model, source=source), index, events[0]) is None
    assert fusion.classify(model, [None] * len(fusion.FEATURES)) is None


def test_cli_preserves_draft_isolation(tmp_path):
    pytest.importorskip("sklearn")
    from badminton_data_process.core.io import write_csv_rows

    labels, events, players, balls = zip(*(sample(i) for i in range(6)))
    data = [[dict(l, review_status="assistant_draft") for l in labels],
            [p for group in players for p in group], [b for group in balls for b in group], events]
    paths = [tmp_path / f"{i}.csv" for i in range(4)]
    for path, records in zip(paths, data):
        write_csv_rows(path, list(records[0]), list(records))
    output = tmp_path / "model.json"
    args = [*map(str, paths[:3]), str(output), "--events", str(paths[3])]
    with pytest.raises(SystemExit):
        flight.main(args)
    assert not output.exists()
    assert flight.main([*args, "--assistant-draft"]) == 0
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["source"] == "assistant_draft" and result["version"] == fusion.VERSION


def test_tree_json_matches_sklearn_and_rejects_corrupt_branches():
    pytest.importorskip("sklearn")
    from sklearn.ensemble import ExtraTreesClassifier
    import numpy as np

    x = np.array([[i, i % 4] for i in range(21)], dtype=float)
    labels = ["lift"] * 9 + ["slice"] * 6 + ["drive"] * 6
    weights = {k: labels.count(k) ** -.5 for k in set(labels)}
    ref = ExtraTreesClassifier(n_estimators=96, min_samples_leaf=3, random_state=42,
                               class_weight=weights).fit(x, labels)
    model = json.loads(json.dumps(fusion._forest(x, labels), allow_nan=False))
    for row, probs in zip(x, ref.predict_proba(x)):
        assert fusion._vote(model, row) == (ref.classes_[probs.argmax()], round(float(max(probs)), 4))
    with pytest.raises(ValueError, match="branch"):
        fusion._vote(dict(model, trees=[[[0, 0, 0, 0]]]), x[0])


def test_whole_match_prediction_never_sees_held_values():
    pytest.importorskip("sklearn")
    rows = [(n, "lift" if i % 2 else "slice", [float(i % 2)] + [None] * (len(fusion.FEATURES)-1))
            for n in ("A", "B", "C") for i in range(8)]
    before = {}
    after = {}
    for output in (before, after):
        fusion.evaluate(rows, estimator="logistic", on_prediction=lambda i, k, p, s: output.update({(i, k): (p, s)}))
        rows[0] = ("A", "slice", [9999.] + rows[0][2][1:])
    assert len(before) == len(rows) * 3
    assert all(before[i, k] == after[i, k] for i in range(1, 8) for k in fusion.BLOCKS)
