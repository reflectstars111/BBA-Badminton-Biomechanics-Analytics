import csv
import json

import pytest

from badminton_data_process.tactics import coach_tools, contact_context, initiative
from badminton_data_process.tactics.agent import Stroke
from badminton_data_process.tactics.contact_context import Contact
from badminton_data_process.webui.coach_session import CoachSession


def match(tmp_path):
    events = [dict(video_stem="demo", rally_id="1", player_id=side, candidate_frame=f,
                   candidate_timestamp=f/50, event_id=str(f), event_eligibility="eligible",
                   classification_eligibility="eligible", stroke_class=shot)
              for f, side, shot in [(20, "near", "lift"), (50, "far", "clear"), (85, "near", "smash")]]
    return {"run_dir": str(tmp_path), "biomechanics": {"events": events}}


def write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        out = csv.DictWriter(stream, list(rows[0]))
        out.writeheader()
        out.writerows(rows)


def fixture(tmp_path):
    r = match(tmp_path)
    path = tmp_path / "annotations"
    path.mkdir()
    pose = [dict(name=side+"_"+part, x=x, y=y, confidence=.9)
            for side, x in (("left", 90), ("right", 110))
            for part, y in (("shoulder", 150), ("hip", 210), ("wrist", 135))]
    common = [dict(video_stem="demo", rally_id="1", frame_id=f, is_interpolated=0) for f in (20, 50, 85)]
    write(path/"player_tracks.csv", [dict(row, player_id=s, pose_valid=1, pose_keypoints_json=json.dumps(pose))
                                    for row, s in zip(common, ("near", "far", "near"))])
    write(path/"shuttle_tracks.csv", [dict(row, x=120, y=y, confidence=.8, visibility=1)
                                     for row, y in zip(common, (180, 155, 80))])
    return r


@pytest.mark.parametrize("h,tilt,reach,zone,expected", [
    (1.2, 12, .4, "前场", "主动"), (1.2, 12, .4, "后场", "半主动"),
    (1.2, 49, 1.9, "中场", "均势"), (.4, 25, 2.2, "", "均势"),
    (-.4, 20, 1, "", "半被动"), (-.4, 38, 2, "", "被动")])
def test_contact_options_are_not_a_shot_lookup(h, tilt, reach, zone, expected):
    a = initiative.assess(Contact(h, tilt, reach, 1), "挑球", zone)
    assert a.level == expected
    assert a.transition == expected.endswith("被动")


def test_real_csv_and_manual_override_undo(tmp_path):
    s = CoachSession(fixture(tmp_path))
    key = s.index(0)
    a = s.assessments(key)
    assert a[20].level == "半被动" and a[20].after == "均势"
    assert a[50].after == "近端主动" and not a[85].after
    assert "转为主动" in a[20].result
    assert "估计" in coach_tools.pressure_chart(s, key)
    s.edit(0, 20, "pressure", pressure="无法判断")
    assert s.assessments(key)[20].after == "无法判断"
    s.undo()
    assert s.assessments(key)[20].after == "均势"
    with open(s.export(), encoding="utf-8-sig") as stream:
        first = next(csv.DictReader(stream))
        assert first["pressure"] == "未标注" and first["after_source"] == "估计"
    s.edit(0, 50, "confirm", "near", "高远球")
    assert not s.assessments(key)[20].result and not s.assessments(key)[20].after
    assert not s.assessments(key)[50].level


def test_knowledge_before_model_resolves_actual_frames(tmp_path, monkeypatch):
    s = CoachSession(fixture(tmp_path))
    monkeypatch.setattr(coach_tools, "plan_query", lambda q: pytest.fail("must stay offline"))
    text, cases = coach_tools.answer(s, "near", "哪些过渡后摆脱了被动", True)
    assert "第 85 帧主动" in text and "Shuttle Time" in text
    assert [a.frame for a in cases[0][1]] == [20, 50, 85]
    assert not coach_tools.answer(s, "near", "哪些过渡后仍受压")[1]
    assert len(coach_tools.answer(s, "near", "哪些拍是高点")[1]) == 1
    assert len(coach_tools.answer(s, "near", "我的哪些拍比较主动")[1]) == 1
    assert not coach_tools.answer(s, "near", "接杀怎么选")[1]
    assert len(coach_tools.answer(s, "near", "后场怎么处理")[1]) == 1
    assert not coach_tools.answer(s, "near", "高远球一定被动吗")[1]
    assert "过渡候选 1 拍" in s.tactics()["initiative"]
    s.edit(0, 20, "pressure", pressure="远端主动")
    assert coach_tools.answer(s, "far", "哪一拍丢掉主动权")[1][0][1][0].frame == 50


def test_unobserved_or_rejected_does_not_create_results(tmp_path):
    r = fixture(tmp_path)
    r["biomechanics"]["events"][1]["classification_reject_reason"] = "predicted_player_mismatch"
    s = CoachSession(r)
    a = s.assessments(s.index(0))
    assert not a[50].level and not a[20].after and not a[20].result
    assert not initiative.assess(Contact(-1, 10, 1, .8), "杀球").level
    assert not contact_context.ball_point(dict(visibility=1, x=10, y="nan", confidence=.6))
    assert not contact_context.ball_point(dict(visibility=1, x=10, y=20, confidence=.01))
    assert not contact_context.estimate(dict(pose_valid=1, pose_keypoints_json="[]"), (10, 20))
    assert not initiative.linked([Stroke("a", "1", 1, 0, "near", "", ""),
                                  Stroke("a", "1", 3, .06, "far", "", "")], 0)


def test_blind_no_auto_cues_or_export_leak(tmp_path):
    r = fixture(tmp_path)
    s = CoachSession(r)
    s.blind = True
    key = s.index(0)
    assert not any(row.level or row.after for row in s.assessments(key).values())
    assert not s.observations
    assert not coach_tools.answer(s, "near", "主动权")[1]
    s.finish(0, True)
    with open(s.export(), encoding="utf-8-sig") as stream:
        assert "contact_estimate" not in next(csv.reader(stream))


def test_missed_contact_requires_consistent_flight_and_sound(tmp_path, monkeypatch):
    group = [Stroke("s", "1", f, f/50, "near", "", "BST") for f in (10, 70)]
    balls = {("s", "1", f): (200-10*abs(f-40), 100) for f in range(38, 43)}
    def read(*args):
        return balls, {("s", "1", 40, "far"): Contact(.5, 23, .9, .8)}
    monkeypatch.setattr(contact_context, "read_contacts", read)
    def scan(peaks, excluded=()):
        return contact_context.missed_contacts(tmp_path, ("s", "1"), group, peaks, 50, excluded)
    assert scan([41])[0]["frame"] == 40
    assert not scan([]) and not scan([41], [40])
    balls["s", "1", 40] = (600, 250)
    assert not scan([41])
