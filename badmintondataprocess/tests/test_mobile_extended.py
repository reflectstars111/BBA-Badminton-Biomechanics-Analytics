from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
import httpx
from badminton_data_process.mobile import coach, metadata
from badminton_data_process.mobile.coach_server import Prompt, advice, options


def test_generated_question_cannot_prescribe_an_unsupported_attack():
    prompt = Prompt(side="near", query="怎么练", observation="", drill="",
                    sequences=[[{"role": "对手", "stroke": "网前小球"}]])
    choices = options(prompt)
    assert set(choices) == {"A", "F"}
    assert "上网" in advice("A|对手回放时，你的拍头是否已抬起？", choices)
    assert not advice("C|对手回放时，你是否准备进攻？", choices)
    assert not advice("A|若对手回放你就直接杀球？", choices)
    assert not advice("A|你已经赢了10分？", choices)
    prompt.sequences = [[{"role": "对手", "stroke": "杀球"}]]
    assert set(options(prompt)) == {"B", "F"}
    prompt.sequences = [[{"role": "本方", "stroke": "杀球"}]]
    assert set(options(prompt)) == {"C", "F"}


def segment(key, start, end):
    return dict(rally_id=key, source_start_frame=start, source_end_frame=end, fps=30)


def test_actual_render_order_excludes_cuts_and_truncation():
    rallies = [segment("001", 15, 45), segment("002", 60, 75), segment("003", 90, 135)]
    rendered = [dict(rally_id="001", frames=30), dict(rally_id="003", frames=36)]
    mapping = metadata.timeline(rallies, rendered, 30, 66)
    assert mapping["status"] == "verified"
    assert metadata.seek(mapping, "source", 500)["analysis_ms"] == 0
    assert metadata.seek(mapping, "analysis", 1000)["source_ms"] == 3000
    for gap in (0, 499, 1500, 2100, 2999, 4200):
        assert not metadata.seek(mapping, "source", gap)["mapped"]
    for ms in (0, 999, 1000, 1506, 2199):
        target = metadata.seek(mapping, "analysis", ms)
        assert metadata.seek(mapping, "source", target["source_ms"])["analysis_ms"] == ms
    assert not metadata.seek(mapping, "analysis", 2200)["mapped"]
    assert metadata.timeline(rallies, rendered, 30, 67)["status"] == "unavailable"
    assert not metadata.seek(None, "analysis", 15)["mapped"]


def test_chart_scope_and_unknown():
    keys = ["player_near_standardized_halfcourt_heatmap", "player_far_standardized_halfcourt_heatmap",
            "player_rally_003_topdown_trajectory", "shuttle_visible_ratio", "other",
            "player_rally_004_topdown_trajectory"]
    rows = list(metadata.charts(dict.fromkeys(keys, "/x"), [segment("003", 0, 1)], "dual_side"))
    assert [r["side"] for r in rows] == ["near", "far", "both", "none", "unknown", "unknown"]
    assert rows[2]["rally_id"] == "003" and rows[2]["scope"] == "rally"
    assert all(x["rally_id"] is None for x in rows if x != rows[2])


def test_quality_ignores_filled_positions(tmp_path):
    folder = tmp_path / "annotations"
    folder.mkdir()
    (tmp_path / "rallies.csv").write_text("rally_id,output_path\n001,r.mp4\n")
    (folder / "court_calibration_summary.csv").write_text("video_stem,status\nr,success\n")
    (folder / "player_smoothing_summary.csv").write_text(
        "rally_id,player_id,rows,source_valid_rows\n001,near,100,99\n001,far,100,80\n")
    (folder / "shuttle_smoothing_summary.csv").write_text(
        "rally_id,rows,source_valid_rows,smoothed_valid_rows\n001,100,55,99\n")
    rows = [dict(segment("001", 0, 100), duration_ms=3333)]
    metadata.add_quality(tmp_path, rows)
    result = rows[0]["quality"]
    assert result["score"] == 55 and result["grade"] == "review" and result["reasons"]
    assert metadata.quality(result["coverage"], False, 4000)["score"] is None
    assert metadata.quality(dict(result["coverage"], near=None), True, 4000)["score"] is None
    assert metadata.quality(dict.fromkeys(result["coverage"], 1), True, 2000)["confidence"] == "low"


def test_inference_uses_scoped_facts_and_preserves_references(monkeypatch):
    result = dict(answer="根据回合证据", evidence_ids=["w1"], revision=4,
                  evidence=[dict(id="w1", events=[dict(side="near", stroke="吊球", private="hidden")])])
    question = SimpleNamespace(side="near", query="如何改进")
    report = dict(coach_cards=[], media_url="private", evidence=[])
    def generate(request):
        assert "private" not in str(request) and request["sequences"][0][0]["stroke"] == "吊球"
        assert request["sequences"][0][0]["role"] == "本方"
        return "如果对方回放网前，先上网抢高点再回中。", "test"
    monkeypatch.setattr(coach, "_generate", generate)
    coach.expand(result, report, question)
    assert result["engine"] == "llm" and result["model"] == "test"
    assert result["evidence_ids"] == ["w1"] and result["revision"] == 4

    def timeout(request):
        raise httpx.ReadTimeout("test")
    monkeypatch.setattr(coach, "_generate", timeout)
    saved = dict(answer="保留证据", evidence=result["evidence"])
    coach.expand(saved, report, question)
    assert saved["fallback_reason"] == "timeout" and saved["answer"] == "保留证据"
    monkeypatch.setattr(coach, "_generate", lambda data: ("这场比赛会有99%的胜率", "test"))
    coach.expand(saved, report, question)
    assert saved["fallback_reason"] == "invalid_output" and saved["answer"] == "保留证据"
    empty = dict(evidence=[])
    coach.expand(empty, report, question)
    assert empty["fallback_reason"] == "no_evidence"
