import csv
import json
from pathlib import Path

import numpy as np
import pytest

from badminton_data_process.analysis import stereo
from badminton_data_process.analysis.biomechanics.evaluation import evaluate_action_events
from badminton_data_process.analysis.biomechanics.stroke_training import training_rows
from badminton_data_process.core.io import write_csv_rows
from badminton_data_process.tactics import coach_tools as tools
from badminton_data_process.tactics.agent import Stroke
from badminton_data_process.tactics.exchanges import sequence_flags, windows
from badminton_data_process.webui import coach_media as media
from badminton_data_process.webui.coach_session import CoachSession


def report(tmp_path):
    events = []
    for i, code in enumerate(("net_drop", "lift", "", "block", "net_kill")):
        events.append(dict(video_stem="clip", rally_id="001", event_id=str(i),
                           candidate_frame=10+i*20, candidate_timestamp=.2+i*.4,
                           event_eligibility="eligible", player_id="far" if i%2 else "near",
                           classification_eligibility="eligible" if code else "not_eligible",
                           stroke_class=code))
    return dict(run_dir=str(tmp_path), biomechanics={"events": events})


def test_priority_merges_overlaps_preserves_barriers(tmp_path):
    s = CoachSession(report(tmp_path))
    assert s.gaps == {("clip", "001", 50): (3, 1)}
    assert s.table(0)[2][4] == "3 / 1"
    s.edit(0, 50, "confirm", "near", "杀球")
    assert s.coverage["windows"]["5"]["complete"] == 1
    assert s.tactics()["sides"]["near"]["patterns"]["杀上网"]["windows"] == 1
    s.edit(0, 50, "exclude")
    assert not s.gaps and len(s.groups[s.index(0)]) == 4
    assert s.coverage["windows"]["3"]["total"] == 0
    s.undo()
    assert CoachSession(report(tmp_path)).coverage["windows"]["5"]["complete"] == 1
    s.undo()
    assert s.gaps
    with pytest.raises(ValueError):
        s.edit(0, 50, "confirm", "near", "发球")
    s.edit(0, 50, "confirm", "far", "无法判定")
    assert not s.gaps
    assert any("交替序列" in row[-1] for row in s.table(0))


def test_manual_edits_are_local_and_stale_sessions_do_not_overwrite(tmp_path):
    source = report(tmp_path)
    a, b = CoachSession(source), CoachSession(source)
    a.edit(0, 50, "confirm", "near", "杀球")
    assert source["biomechanics"]["events"][2]["stroke_class"] == ""
    with pytest.raises(ValueError, match="变化"):
        b.edit(0, 50, "exclude")
    a.edit(0, 10, "pressure", pressure="近端主动")
    a.edit(0, 30, "pressure", pressure="均势")
    assert "变化帧　30" in tools.pressure_summary(a, a.index(0))
    a.edit(0, 30, "exclude")
    with Path(a.export()).open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert [r["stroke_class"] for r in rows if r["review_status"] == "accepted"] == ["smash"]
    assert sum(r["review_status"] == "rejected" for r in rows) == 1
    assert evaluate_action_events(source["biomechanics"]["events"], rows)["continuous_strokes"] is None


def test_no_model_output_becomes_blind_reference(tmp_path, monkeypatch):
    source = report(tmp_path)
    source["blind_annotation"] = True
    file = tmp_path / "clip.mp4"
    file.touch()
    write_csv_rows(tmp_path/"rallies.csv", ["rally_id", "output_path"],
                   [dict(rally_id="001", output_path=str(file))])
    monkeypatch.setattr("badminton_data_process.webui.coach_session.metadata", lambda p: (50, 100))
    s = CoachSession(source)
    assert not s.groups[s.index(0)]
    with pytest.raises(ValueError):
        s.export()
    with pytest.raises(ValueError):
        s.edit(0, 100, "add", "near", "挑球")
    for i, stroke in enumerate(["发球", "挑球", "杀球"]):
        s.edit(0, 10+i*20, "add", "far" if i==1 else "near", stroke)
    with pytest.raises(ValueError):
        s.finish(0, False)
    s.finish(0, True)
    with Path(s.export()).open(encoding="utf-8-sig") as f:
        truth = list(csv.DictReader(f))
    assert all(r["split"] == "holdout" for r in truth)
    with pytest.raises(ValueError, match="holdout"):
        training_rows(truth, None)
    guesses = source["biomechanics"]["events"][:3]
    guesses[0]["stroke_class"] = "long_serve"
    guesses[2].update(classification_eligibility="eligible", stroke_class="half_smash")
    assert evaluate_action_events(guesses, truth)["continuous_strokes"]["3"]["correct"] == 1
    s.edit(0, 50, "exclude")
    assert not s.finished


def test_continuous_detection_penalizes_insertions_and_role_errors(tmp_path):
    pred = report(tmp_path)["biomechanics"]["events"]
    pred[2].update(stroke_class="smash", classification_eligibility="eligible")
    refs = [dict(row, reference_frame=row["candidate_frame"]) for row in pred]
    def evaluate(guesses):
        return evaluate_action_events(guesses, refs[::-1])["continuous_strokes"]
    assert evaluate(pred)["5"]["rate"] == 1
    assert evaluate(pred + [dict(pred[2], candidate_frame=55)])["3"]["correct"] == 1
    assert evaluate(pred[:2]+pred[3:])["3"]["correct"] == 0
    pred[1]["player_id"] = "near"
    assert evaluate(pred)["5"]["rate"] == 0
    assert evaluate(pred)["3"]["correct"] == 1
    assert evaluate_action_events([], [])["continuous_strokes"] is None
    refs[1].update(review_status="pending")
    assert evaluate(pred) is None


def test_alignment_optimizes_number_of_matches_before_error():
    predicted = [dict(candidate_frame=n) for n in (8, 11)]
    refs = [dict(reference_frame=n) for n in (10, 13)]
    assert evaluate_action_events(predicted, refs, tolerance_frames=2)["matched_events"] == 2


def test_silence_and_transients():
    samples = np.zeros(media.RATE*2)
    assert not len(media.onsets(samples))
    for i in (4000, 12000, 26000):
        samples[i:i+100] = np.random.default_rng(42).normal(size=100)
    times = media.onsets(samples)
    assert times == pytest.approx([.25, .75, 1.625], abs=.015)
    assert media.align_audio(times+.1, [.25, .75, 1.625])[0] == pytest.approx(.1, abs=.015)
    assert media.align_audio(times[:2], [.25, .75])[0] == 0
    with pytest.raises(ValueError):
        media.align_audio(times, [], 501)


def test_query_tools_and_profile(tmp_path, monkeypatch):
    s = CoachSession(report(tmp_path))
    s.edit(0, 50, "confirm", "near", "杀球")
    text, cases = tools.answer(s, "near", "放网后有什么机会")
    assert len(cases) == 1 and "挑球 1 次" in text
    assert tools.answer(s, "near", "控网抢攻")[1]
    assert tools.answer(s, "near", "杀上网")[1]
    assert not tools.answer(s, "far", "高远球")[1]
    monkeypatch.setattr(tools, "plan_query", lambda q: ("杀球", "连续衔接"))
    assert "挡小球 → 扑球" in tools.answer(s, "near", "进攻", True)[0]
    with pytest.raises(ValueError):
        tools.profile(s, "A", "near", "", False)
    with pytest.raises(ValueError):
        tools.profile(s, "A", "near", "2", True)
    p = tools.profile(s, "A", "near", "", True)
    assert p["counts"][0]["杀球"] == 1
    assert "本方出球占比变化" in tools.describe_profile(p, json.dumps(dict(p, run="other")))
    with pytest.raises(ValueError):
        tools.describe_profile(p, json.dumps(dict(p, alias="B")))


def test_no_join_across_time_or_missing_anchors():
    group = [Stroke("s", "1", i, t, role, name, "BST") for i, (role, t, name) in enumerate([
        ("near", 0, "网前小球"), ("far", .5, ""), ("near", 4, "杀球")])]
    assert not windows([group])["priority"]
    assert not sequence_flags(group, {})


def test_stereo_metric_geometry_rejects_invalid_pairs():
    p = np.array([[600, 0, 320, 0], [0, 600, 240, 0], [0, 0, 1, 0]], dtype=float)
    q = p.copy()
    q[0, 3] = -600
    config = dict(left=p, right=q, right_delay_ms=50, units="m", validated=True)
    row = dict(video_stem="v", rally_id="1", timestamp=0., frame_id=1,
               x=320, y=240, visibility=1, confidence=.9)
    other = dict(row, x=200, timestamp=.05)
    result = stereo.triangulate([row], [other], config)
    assert result["samples"][0]["xyz_m"] == pytest.approx([0., 0., 5.])
    for bad in [dict(other, y=300), dict(other, timestamp=.2), dict(other, is_interpolated=1)]:
        assert stereo.triangulate([row], [bad], config)["estimated"] == 0
    for bad in [dict(config, validated=False), dict(config, right=p)]:
        with pytest.raises(ValueError):
            stereo.triangulate([row], [other], bad)


def test_pressure_chart_keeps_gaps_and_no_unmeasured_metres(tmp_path):
    s = CoachSession(report(tmp_path))
    key = s.index(0)
    assert "米" not in tools.movement(s, key, 0)
    s.positions = {(*key, 10, "far"): (3., 3.), (*key, 30, "far"): (3., 4.)}
    assert tools.movement(s, key, 0).endswith("1.00 米")
    for f in (10, 30, 70):
        s.edit(0, f, "pressure", pressure="近端主动")
    html = tools.pressure_chart(s, key)
    assert html.count("<circle") == 3 and html.count("stroke-width") == 1


def test_router_falls_back_without_network_and_rejects_unknown_tools(tmp_path, monkeypatch):
    from io import BytesIO
    from badminton_data_process.tactics import coach_search
    def answer(request, timeout):
        return BytesIO(json.dumps({"message": {"content": json.dumps({"topic": "杀球", "tool": "exec"})}}).encode())
    monkeypatch.setattr(tools, "urlopen", answer)
    with pytest.raises(ValueError):
        tools.plan_query("任意内容")
    monkeypatch.setattr(coach_search, "semantic_topic", lambda q: "网前小球")
    s = CoachSession(report(tmp_path))
    message, cases = tools.answer(s, "near", "轻搓后呢", True)
    assert "本地语义检索" in message and len(cases) == 1


def test_profile_switches_and_contrasting_pair(tmp_path):
    source = report(tmp_path)
    source["biomechanics"]["events"][2].update(stroke_class="smash", classification_eligibility="eligible")
    extra = [dict(r, rally_id="002", video_stem="next") for r in source["biomechanics"]["events"]]
    extra[2]["stroke_class"] = "clear"
    source["biomechanics"]["events"].extend(extra)
    s = CoachSession(source)
    p = tools.profile(s, "A", "near", "2", True)
    assert p["counts"][0]["杀球"] == p["counts"][1]["高远球"] == 1
    assert p["counts"][0]["高远球"] == 0
    assert tools.compare_pair(tools.answer(s, "near", "放网")[1]) == (0, 1)


def test_frame_tolerance_ties_do_not_grant_extra_matches():
    refs = [dict(reference_frame=20), dict(reference_frame=22)]
    m = evaluate_action_events([dict(candidate_frame=21)], refs)
    assert m["matched_events"] == 1 and m["recall"] == .5
    assert m["continuous_strokes"]["3"]["rate"] is None
