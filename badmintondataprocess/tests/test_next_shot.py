from types import SimpleNamespace

import pytest

from badminton_data_process.tactics.agent import Stroke
from badminton_data_process.tactics import turns as tt
from badminton_data_process.webui.next_shot import build, lineup, render


def match():
    s = SimpleNamespace(keys=[("one", "01"), ("two", "02")], evidence={}, groups={},
                        blind=False, pressure={}, report={"exchange_version": "test", "exchange_fps": 50})
    s.report["player_map"] = lineup(s, "甲", "near", "", True)
    for n, key in enumerate(s.keys):
        s.evidence[key], s.groups[key] = {}, []
        # First interval is 1.60 s, valid on a 50 Hz clock.
        for i, f in enumerate([0, 80, 110]):
            side = ["near", "far", "near"][i]
            level = ("半主动", "被动", "半被动" if n else "主动")[i]
            s.groups[key].append(Stroke(*key, f, f/50, side, "", "原候选"))
            s.evidence[key][f] = dict(exchange=dict(
                side=side, source="原候选", level=level, next_frame=(80, 110, None)[i],
                stop="" if i < 2 else "结束", shot=("吊球", "挑球", "")[i]))
    return s


def test_never_bridge_manual_unknowns_gaps_or_blind_sessions():
    s = match()
    assert [t.code for t in tt.turns(s)] == ["APA", "APP"]
    s.pressure["one", "01", 80] = "无法判断"
    assert tt.breakdown(tt.turns(s))["pressure"] == 1
    assert not tt.pairings(tt.turns(s))
    s.pressure["two", "02", 80] = "近端主动"
    assert tt.turns(s)[1].code == "APA"
    s.evidence[s.keys[0]][80]["exchange"]["stop"] = "缺少观测"
    assert len(tt.turns(s)) == 1
    s.blind = True
    assert not tt.turns(s)
    with pytest.raises(ValueError):
        build([s])


def test_switches_and_missing_identity():
    s = match()
    m = lineup(s, "乙", "far", "2", True)
    assert [t.name for t in tt.turns(s, mapping=m)] == ["对手", "乙"]
    m["by_stem"].pop("two")
    assert not tt.turns(s, "乙", m)
    for bad in ("1", "2,2", "3", "x"):
        with pytest.raises(ValueError):
            lineup(s, "乙", "near", bad, True)


def test_similar_starts_and_caution():
    s = match()
    a, b = tt.turns(s)
    pair, = tt.pairings([a, a, b, b])
    assert not pair.caution and pair.common == (0, 1)
    b.window[1].shot = "杀球"
    assert not tt.pairings([a, b])
    b.window[1].shot = ""
    a.views[0]["sensitive"] = True
    pair, = tt.pairings([a, b])
    assert pair.caution and pair.common == (0,)
    b.opponent = "丙"
    assert not tt.pairings([a, b])
    b.opponent = a.opponent
    b.key = a.key
    assert not tt.pairings([a, b])


def test_clocks_and_lookup():
    s = match()
    text, clips = tt.answer(s, "甲", "lost", "吊球后为什么转为被动")
    assert "1 组" in text and [n for n, _ in clips] == [1]
    assert not tt.answer(s, "甲", "lost", "高远球后为什么转为被动")[1]
    s.report["exchange_fps"] = 30
    assert not tt.turns(s)


def test_export_does_not_interpret_player_name_as_html():
    result = render([{"name": "</script><bad>"}], [])
    assert "</script><bad>" not in result
    assert r"\u003c/script>" in result
