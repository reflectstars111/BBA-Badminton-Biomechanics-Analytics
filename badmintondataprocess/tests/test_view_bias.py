import pytest
from badminton_data_process.tactics.contact_context import Contact
from badminton_data_process.tactics.view_bias import adjusted, fit
from scripts.native4_view_bias import blind_sample
from scripts.native4_score_blind import evaluate


def training():
    return [
        dict(split="train", source="原候选", tag=tag, person=tag, side=side, height=h, wrist=0.4 * h)
        for tag in ("a", "b")
        for side, h in (("near", 0.5), ("far", -0.5))
        for _ in range(45)
    ]


def test_fit_no_leakage_and_refusal():
    rows = training()
    model = fit(rows)
    assert model["height"] == 0.5 and model["wrist"] == 0.2
    assert model == fit(rows + [dict(r, split="test", height=99) for r in rows])
    assert model == fit(rows + [dict(r, source="音画补查", height=99) for r in rows])
    with pytest.raises(ValueError):
        fit(rows[:90])
    with pytest.raises(ValueError):
        fit([dict(r, height=-r["height"]) if r["tag"] == "b" else r for r in rows])


def test_same_contact_monotonic_and_high_anchors():
    model = fit(training())
    for side, h in [("near", 0.5), ("far", -0.5)]:
        state, meta = adjusted(Contact(h, 0, 0.8, 1, 0.1), side, model)
        assert state.level == "均势" and meta["height"] == 0
        assert adjusted(Contact(2, 10, 1, 1, 0.8), side, model)[1]["height"] == 2.0
        heights = [
            adjusted(Contact(i / 100, 0, 1, 1, 0), side, model)[1]["height"] for i in range(-130, 240)
        ]
        assert heights == sorted(heights)
    assert adjusted(None, "near", model)[0].level == ""
    assert adjusted(Contact(0, 0, 1, 1), "near", model)[1] == {}


def test_wrist_strain_and_sensitive_label():
    model = fit(training())
    assert adjusted(Contact(1.5, 10, 1.6, 1.9, -0.37), "near", model)[0].level == "均势"
    assert adjusted(Contact(0.2, 10, 1, 1, -0.1), "near", model)[1]["sensitive"]
    assert adjusted(Contact(0.1, 0, 1, 1, 0), "near", model, "杀球")[0].level == ""


def test_blind_no_label_leak_and_paired_scores():
    source = [
        dict(
            split="test",
            source="原候选",
            stem="c",
            tag="v4",
            frame=i,
            side="near",
            path="",
            source_frame=i + 1,
            before="主动",
            after="半被动",
        )
        for i in range(40)
    ]
    cards = blind_sample(source + [dict(r, split="train") for r in source])
    assert len(cards) == 25 and all("before" not in c and "after" not in c for c in cards)
    assert cards == blind_sample([dict(r, after="主动") for r in source])
    labels = [dict(cards[0], label="被动"), dict(cards[1], label="触球不符")]
    result = evaluate(cards, source, labels)
    assert result["overall"]["n"] == 1 and result["overall"]["after"]["three_class"] == 1
    assert result["overall"]["before"]["mean_absolute_steps"] == 4
    assert result["by_side"]["far"] == {"n": 0}
    assert evaluate(cards, source, [])["overall"] == {"n": 0}
    with pytest.raises(ValueError):
        evaluate(cards, source, labels + labels)
    with pytest.raises(ValueError):
        evaluate(cards, source, [dict(labels[0], source_frame=999)])
