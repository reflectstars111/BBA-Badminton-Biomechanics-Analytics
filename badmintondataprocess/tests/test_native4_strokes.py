from types import SimpleNamespace

from scripts import native4_strokes as strokes
from scripts.native4_recover import candidates
from scripts.native4_track_benchmark import evaluate, stats
from badminton_data_process.tactics import coach_tools, reply_review
from badminton_data_process.tactics.agent import Stroke
from badminton_data_process.tactics.initiative import Assessment


def test_public_pairs_are_local_and_do_not_use_gold_landing_or_height():
    matrix = strokes.transform([[0,0],[100,0],[100,100],[0,100]])
    a = dict(player="A", rally="1", ball_round="2", frame_num="21", type="切球",
             player_location_x=46,player_location_y=80,opponent_location_x=51,opponent_location_y=22)
    b = dict(player="B",rally="1",ball_round="3",frame_num="40",player_location_x=22,player_location_y=32)
    x,y = strokes.public_pair(a,b,matrix,30)
    assert y == "吊球"
    assert strokes.public_pair(dict(a,hit_height="2",landing_x=800),dict(b,type="殺球"),matrix,30)[0] == x
    for field,value in (("rally","2"),("player","A"),("ball_round","4"),("player_location_y",75),
                        ("player_location_x",""),("frame_num","22")):
        assert strokes.public_pair(a,dict(b,**{field:value}),matrix,30) is None
    assert strokes.public_pair(dict(a,type="發短球"),b,matrix,30) is None
    assert [strokes.split_for(i) for i in (5,6,7)] == ["test","val","train"]


def test_sparse_benchmark_counts_far_predictions_against_both_denominators():
    truth = [dict(Frame=i,Visibility=i!=2,X=5,Y=6) for i in range(4)]
    preds = [dict(visibility=int(i!=3),x=x,y=6) for i,x in enumerate([9,10,11,12])]
    result = stats(list(evaluate("clip",truth,preds,640,"val",4)))
    assert result["precision"] == result["recall"] == result["f1"] == .3333
    assert result["off_target"] == result["spurious"] == result["missed"] == 1


def test_recovery_requires_audio_and_excludes_existing_and_smooth_flight():
    def flight(speed):
        return [dict(visibility=1,is_interpolated=0,confidence=.95,width=1280,height=720,
                     x=600,y=200+(i-7)*(speed if i>7 else 5)) for i in range(16)]
    assert candidates(flight(40),[],[7.1])[0]["frame"] == 7
    assert not candidates(flight(40),[6],[7.1])
    assert not candidates(flight(40),[],[])
    assert not candidates(flight(5),[],[7.1])


def session():
    key = ("demo","2")
    group = [Stroke(*key,i,i/30,side,"","模型分类") for i,side in [(10,"near"),(20,"far"),(30,"near")]]
    events = {s.frame:dict(player_id=s.side,event_eligibility="eligible") for s in group}
    events[10]["stroke_hint"] = dict(suggestion="吊球",score=.8,second="杀球",frame=10,reply_frame=20,side="near")
    rows = {10:Assessment(level="半主动",after="近端主动"),20:Assessment(level="半被动",after="远端主动"),
            30:Assessment(level="被动")}
    return SimpleNamespace(blind=False,groups={key:group},evidence={key:events},assessments=lambda k:rows),key,group


def test_pressure_query_targets_opponent_then_own_third_and_respects_manual_override():
    s,k,g = session()
    text,cases = coach_tools.answer(s,"near","哪些吊球让对手被动")
    assert cases == [(0,g[:2])] and "疑似吊球" in text and not g[0].label
    assert coach_tools.answer(s,"near","哪些进攻后反而被动")[1] == [(0,g)]
    s.assessments(k)[10].after = "远端主动"
    assert not coach_tools.answer(s,"near","哪些球让对手被动")[1]
    s.blind = True
    assert not coach_tools.answer(s,"near","疑似吊球")[1]


def test_hint_does_not_survive_edit_or_gap():
    s,k,g = session()
    assert reply_review.hint_for(s,k,g,0)
    g[1] = Stroke(*k,20,20/30,"far","无法判定","人工纠正")
    assert not coach_tools.answer(s,"near","疑似吊球")[1]
    g.pop(1)
    assert not reply_review.hint_for(s,k,g,0)


def test_recovery_is_a_separate_review_candidate():
    s,k,g = session()
    s.evidence[k][10].update(proposal="audio_velocity",role_hint="near",review_note="检查同帧手腕")
    g[0] = Stroke(*k,10,10/30,"","","模型分类",reason="击球证据不足")
    assert coach_tools.answer(s,"near","漏拍")[1] == [(0,g[:1])]
    assert not coach_tools.answer(s,"far","漏拍")[1]
    assert not coach_tools.answer(s,"near","哪些球让对手被动")[1]
