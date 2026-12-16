from types import SimpleNamespace
import numpy as np

from badminton_data_process.tactics import player_coach as pc
from badminton_data_process.tactics.kit_roles import assign, kit
from badminton_data_process.tactics.agent import Stroke
from badminton_data_process.tactics.rally_review import Step
from badminton_data_process.tactics.coach_tools import answer


def test_kit_anchor_and_isolated_swap():
    a = [40, 100, 120, 40, 180, 120]
    b = [42, 105, 123, 60, 100, 180]
    x, y = a + b, b + a
    vectors = [x, x, x, y, x, x, None, y, y, y]
    out = assign(vectors)
    assert [row["index"] for row in out] == [0, 0, 0, None, 0, 0, None, 1, 1, 1]
    for bad in ([None] + vectors[1:], [a + a] * 10, [x, y, y, y, x, x, x]):
        assert all(item["index"] is None for item in assign(bad))
    assert kit(np.zeros((5, 5, 3), np.uint8), np.zeros((17, 3))) is None


def session(monkeypatch, ids=(0, 1, None)):
    keys = [(str(i), str(i)) for i in range(len(ids))]
    mapping = dict(names=["甲", "乙"], by_stem={k[0]: dict(index=j) for k, j in zip(keys, ids)})
    s = SimpleNamespace(keys=keys, blind=False, report={"player_map": mapping})

    def step(k, i):
        side = ("near", "far")[(int(k[0]) + i) % 2]
        shot = ("吊球", "网前小球", "挑球")[i]
        hit = Stroke(*k, i * 10, None, side, shot, "原候选")
        return Step(
            hit,
            side,
            "原候选",
            ("主动", "均势", "被动")[i],
            "片段结束" if i == 2 else "",
            shot,
            after="未标注",
        )

    s.rows = {k: [step(k, i) for i in range(3)] for k in keys}
    monkeypatch.setattr(pc.rr, "steps", lambda s, k: s.rows[k])
    return s


def test_swaps_blind_and_unknown(monkeypatch):
    s = session(monkeypatch)
    profile, cases = pc.profile(s, "甲")
    assert profile["stats"]["主动后受压"] == dict(all=(2, 2), near=(1, 1), far=(1, 1))
    assert pc.profile(s, "乙")[0]["stats"]["主动后受压"]["all"] == (0, 0)
    assert all(case.n < 2 for case in cases)
    assert pc.request(s, "首段远端的画像") == "乙"
    assert pc.request(s, "控网抢攻") is None
    s.blind = True
    assert pc.request(s, "甲") is None and pc.collect(s, "甲")[0] == []


def test_drill_returns_matching_clip_and_respects_edits(monkeypatch):
    s = session(monkeypatch, [0, 1, 0, 1, 0, 1, 0, 1, 0, 1])
    for i in range(0, 10, 2):
        s.rows[s.keys[i]][1].after = "近端主动"
    text, cases = answer(s, "far", "甲的训练计划")
    assert "5/10" in text and "分端核对" in text
    assert len(cases) == 5 and all(len(w) == 3 and w[0].side == "far" for _, w in cases)
    s.rows[s.keys[1]][1].after = "无法判断"
    s.rows[s.keys[3]][0].stop = "断拍"
    assert pc.profile(s, "甲")[0]["stats"]["主动后受压"]["all"] == (3, 8)
    assert len(answer(s, "near", "甲的对手怎么应对")[1]) == 9
    assert not answer(s, "near", "甲的杀上网")[1]
