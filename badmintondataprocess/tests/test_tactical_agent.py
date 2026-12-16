import io
import json

import pytest

from badminton_data_process.tactics import agent
from badminton_data_process.webui.tactical_review import render_review
from badminton_data_process.webui.stroke_fallback import save_feedback
from badminton_data_process.webui.stroke_review import review_candidates, contact_preview, feedback_choices


def _events(labels, rally="001", stem="clip", first="near"):
    other = "far" if first == "near" else "near"
    return [
        dict(video_stem=stem, rally_id=rally, player_id=first if i % 2 == 0 else other,
             candidate_frame=i * 15, candidate_timestamp=i / 2, event_id=f"event_{i}",
             event_eligibility="eligible", classification_eligibility="eligible",
             stroke_class=label)
        for i, label in enumerate(labels)
    ]


def _report(events):
    return {"players": [{"player_id": "near", "average_speed_m_s": 2.2, "maximum_speed_m_s": 5.0}],
            "biomechanics": {"events": events}}


def test_repeated_net_attack_and_alternating_clear_drop():
    net = _events(["net_drop", "lift", "smash"])
    net += _events(["cross_court_net", "defensive_lift", "half_smash"], rally="002")
    net += _events(["net_drop", "lift", "clear"], rally="003")
    pull = _events(["clear", "drive", "slice", "lift", "smash"], "004", first="far")
    result = agent.review(_report(list(reversed(net + pull))), [], use_model=False)
    near, far = result["sides"].values()
    assert near["tendencies"] == ["控网抢攻"]
    assert near["net_followups"] == {"杀球": 2, "高远球": 1}
    assert near["replies"]["网前小球"] == {"挑球": 3}
    assert far["replies"]["挑球"] == {"杀球": 2, "高远球": 1}
    assert "2/3（66.7%）" in render_review(result)
    assert near["patterns"]["控网抢攻"]["rallies"] == 2
    assert far["patterns"]["拉吊突击"]["examples"][0]["frames"] == [0, 15, 30, 45, 60]
    assert far["tendencies"] == []
    assert near["counts"]["平抽"] == 1 and far["counts"]["吊球"] == 1
    assert "训练建议" in render_review(result)


@pytest.mark.parametrize("change", [
    {"classification_eligibility": "not_eligible"}, {"event_eligibility": "not_eligible"},
    {"player_id": "near"}, {"player_id": "unknown"}, {"video_stem": "other"},
    {"rally_id": "002"}, {"candidate_timestamp": 10}, {"stroke_class": "unknown"},
])
def test_incomplete_exchanges_are_not_joined(change):
    events = _events(["net_drop", "lift", "smash"])
    events[1].update(change)
    assert not agent.analyze(_report(events), [])["sides"]["near"]["patterns"]


def test_corrections_override_matched_events_without_counting_twice():
    events = _events(["net_drop", "lift", "clear"])
    shot = dict(stem="clip", rally="001", player="near", event_id="event_2",
                first_frame=30, label="杀球", source="人工纠正", fps=30)
    data = agent.analyze(_report(events), [shot])["sides"]["near"]
    assert data["classified"] == 2 and data["counts"]["杀球"] == 1
    assert data["patterns"]["控网抢攻"]["windows"] == 1
    shot["label"] = "无法判定"
    data = agent.analyze(_report(events), [shot])["sides"]["near"]
    assert data["pending"] == 1 and not data["patterns"]


def test_no_evidence_and_rejected_speed_are_missing(monkeypatch):
    monkeypatch.setattr(agent, "urlopen", lambda *args, **kwargs: pytest.fail("unexpected request"))
    report = _report([])
    report["shot_speed"] = {"shots": [
        {"player_id": "near", "status": "rejected", "speed_kmh": 330},
        {"player_id": "far", "status": "estimated", "speed_kmh": 150},
    ]}
    result = agent.review(report, [])
    assert result["sides"]["near"]["estimated_shuttle_kmh"] is None
    assert result["sides"]["far"]["estimated_shuttle_kmh"] == 150
    assert result["sides"]["far"]["counts"]["高远球"] is None
    assert result["selection"] == "no_evidence"


@pytest.mark.parametrize("reply,mode", [
    ({"near": 1, "far": 0}, "model"), ({"near": -1, "far": 0}, "fallback"),
    ({"near": True}, "fallback"), ({"near": 77, "far": 0}, "fallback"),
])
def test_model_only_selects_existing_drills_and_sees_no_paths(monkeypatch, reply, mode):
    def respond(request, timeout):
        payload = json.loads(request.data)
        prompt = payload["messages"][0]["content"]
        assert "private-video" not in prompt and "移动均速" in prompt
        assert "近端" not in payload["format"]["properties"]
        return io.BytesIO(json.dumps({"message": {"content": json.dumps(reply)}}).encode())

    monkeypatch.setattr(agent, "urlopen", respond)
    report = _report(_events(["net_drop", "lift", "smash"], stem="private-video"))
    result = agent.review(report, [])
    assert result["selection"] == mode
    assert result["sides"]["near"]["recommendation"]["drill"] == agent.DRILLS["控网抢攻"][int(mode == "model")]


def test_ollama_unavailable_returns_review(monkeypatch):
    def unavailable(*args, **kwargs):
        raise TimeoutError()

    monkeypatch.setattr(agent, "urlopen", unavailable)
    result = agent.review(_report(_events(["drive", "drive", "drive"])), [])
    assert result["selection"] == "fallback"
    assert "平抽相持" in render_review(result)


def test_offline_report_from_cli(tmp_path, capsys, monkeypatch):
    from badminton_data_process.cli import main
    monkeypatch.setattr(agent, "urlopen", lambda *args, **kwargs: pytest.fail("offline request"))
    path = tmp_path / "webui_report.json"
    path.write_text(json.dumps(_report(_events(["smash", "block", "unknown", "lift"]))), encoding="utf-8")
    assert main(["report", "tactics", str(path), "--offline"]) == 0
    output = capsys.readouterr().out
    assert "| 杀球 | 1 次 | 挡小球 1 次 |" in output
    assert "| 挡小球 | 1 次 |" not in output
    assert "按规则推荐训练方案" in output


def test_correction_wins_over_an_earlier_match_to_same_event():
    event = _events(["clear"])
    shot = dict(stem="clip", rally="001", player="near", event_id="event_0",
                first_frame=0, label="高远球", source="BST", fps=30)
    corrected = dict(shot, first_frame=2, label="杀球", source="人工纠正")
    data = agent.analyze(_report(event), [shot, corrected])["sides"]["near"]
    assert data["classified"] == 1 and data["counts"]["杀球"] == 1


def test_event_only_correction_recovers_a_missing_response(tmp_path):
    events = _events(["smash", "", "net_kill"])
    events[1]["top2_json"] = json.dumps([{"player_id": "far", "stroke_class": "block"},
                                         {"player_id": "near", "stroke_class": "smash"}])
    events[1].update(classification_eligibility="not_eligible",
                     classification_reject_reason="insufficient_opponent_pose_coverage")
    report = dict(_report(events), run_dir=str(tmp_path))
    candidates = review_candidates(report, [])
    before = agent.review(report, candidates, use_model=False)
    first, key = feedback_choices(candidates, before)[0]
    assert key == candidates[1]["key"] and "优先核对" in first
    assert "挡小球" in first and "杀球" not in first
    assert before["sides"]["far"]["classified"] == 0
    assert "对手姿态覆盖不足 1 拍" in render_review(before)
    assert before["sides"]["far"]["review_first"][0]["frame"] == 15
    assert not before["sides"]["near"]["patterns"]
    assert not candidates[1]["can_serve"]
    with pytest.raises(ValueError):
        save_feedback(tmp_path, candidates[1], "short_serve")
    save_feedback(tmp_path, candidates[1], "block")
    after = agent.review(report, review_candidates(report, []), use_model=False)
    assert after["sides"]["far"]["sources"] == {"人工纠正": 1}
    assert not after["sides"]["far"]["review_first"]
    assert after["sides"]["near"]["patterns"]["杀上网"]["windows"] == 1
    assert after["sides"]["near"]["tendencies"] == []
    assert events[1]["stroke_class"] == ""
    save_feedback(tmp_path, candidates[1], "unknown")
    reverted = agent.analyze(report, review_candidates(report, []))
    assert not reverted["sides"]["near"]["patterns"]
    assert not reverted["sides"]["far"]["review_first"]


def test_two_strokes_are_evidence_for_drill_not_full_tactic():
    result = agent.review(_report(_events(["smash", "block"])), [], use_model=False)
    near = result["sides"]["near"]
    assert not near["patterns"] and not near["tendencies"]
    assert near["recommendation"]["topic"] == "杀球后衔接"
    assert "其中对方挡小球 1 次" in render_review(result)
    assert "本方杀球 → 对方挡小球" in render_review(result)


def test_mixed_review_retains_final_contact_and_uses_flight_once(tmp_path):
    events = _events(["net_drop", "lift", "smash"])
    report = dict(_report(events), run_dir=str(tmp_path))
    flight = dict(stem="clip", rally="001", event_id="event_1", first_frame=14, fps=30,
                  last_frame_exclusive=30, player="far", label="挑球", source="BST", key="flight")
    shots = review_candidates(report, [flight])
    assert [shot["first_frame"] for shot in shots] == [0, 14, 30]
    assert flight["key"] == "flight"
    assert agent.analyze(report, shots)["sides"]["near"]["patterns"]["控网抢攻"]["windows"] == 1
    flight["last_frame_exclusive"] = 25
    assert not agent.analyze(report, shots)["sides"]["near"]["patterns"]
    assert contact_preview(report, shots[0]["key"]) is None


def test_no_correction_for_rejected_event(tmp_path):
    events = _events(["net_drop", "lift", "smash"])
    events[1].update(event_eligibility="not_eligible")
    report = dict(_report(events), run_dir=str(tmp_path))
    candidates = review_candidates(report, [])
    assert len(candidates) == 2
    result = agent.analyze(report, candidates)
    assert not result["sides"]["near"]["patterns"]


def test_saved_report_accepts_same_run_event_csv(tmp_path, capsys):
    from badminton_data_process.cli import main
    import csv
    path = tmp_path / "webui_report.json"
    path.write_text("{}", encoding="utf-8")
    events = _events(["smash", "block", "push"])
    csv_path = tmp_path / "action_events.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(events[0]))
        writer.writeheader()
        writer.writerows(events)
    assert main(["report", "tactics", str(path), "--events", str(csv_path), "--offline"]) == 0
    assert "杀上网" in capsys.readouterr().out
