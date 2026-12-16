from types import SimpleNamespace


from scripts.native4_context import extend, prior_pair, return_position, transform
from scripts.native4_context_report import candidate, in_view, merge, vectors, continues, contrast_reason
from scripts.native4_zoom import probe_frames
from badminton_data_process.tactics.agent import Stroke
from badminton_data_process.tactics import coach_tools
from badminton_data_process.tactics.reply_review import hint_for


MATRIX = transform([[0,0],[100,0],[100,100],[0,100]])


def track(ys):
    return [dict(height=720,width=1280,x=600+i*2,y=y,visibility=int(bool(y)),
                 is_interpolated=0,confidence=.9) for i,y in enumerate(ys)]


def test_soft_turn_is_distinct_from_a_smooth_apex_and_deduplicated():
    ys = [242,246,250,254,256,260,256,253,250,247,243,241]
    assert probe_frames(track(ys),[],[])[0]["cue"]=="soft_turn"
    assert not probe_frames(track(ys),[],[7])
    assert not probe_frames(track([500-y for y in ys]),[],[])


def test_gap_requires_sound_and_retains_observed_endpoint():
    rows = track([200,210,220,230,240,250,None,None,None,None,270,280,300])
    assert not probe_frames(rows,[],[])
    found = probe_frames(rows,[5.8],[])
    assert [(e["frame"],e["cue"],e["y"]) for e in found]==[(5,"gap",250)]
    assert not continues(found[0],rows[:-1])
    assert continues(found[0],rows)


def test_conflicting_signals_go_to_review():
    assert contrast_reason("平抽",1.4,.2)
    assert contrast_reason("平抽",None,.2)
    assert contrast_reason("扑球",1.3,.8)
    assert not contrast_reason("扑球",1.3,.28)
    assert not contrast_reason("平抽",.30,.28)
    near,far = person("near",520),person("far",540)
    near["box"] = [480,120,560,360]
    e = dict(cue="soft_turn",x=600,y=250,players=[near,far],audio_ms=None)
    assert candidate(e)["role_hint"]==""
    assert candidate(e)["cue"]=="soft_turn"


def person(side,x):
    kp = [[x,250,.9]]*17
    return dict(side=side,box=[x-40,185,x+40,310],keypoints=kp)


def test_ambiguous_wrists_never_infer_side_or_enter_counts():
    e = dict(frame=7,x=600,y=250,audio_ms=23,cue="gap",players=[person("near",595),person("far",605)])
    assert candidate(e)["role_hint"]==""
    report = dict(biomechanics=dict(events=[]))
    seg = dict(path="v4_001.mp4",rally_id="001",source_id="v4",split="test",start_frame="100")
    result = list(merge(report,seg,[e],{},transform([[0,0],[1280,0],[1280,720],[0,720]])))
    row = report["biomechanics"]["events"][0]
    assert len(result)==1 and row["player_id"]=="" and row["source_frame"]==107
    assert row["event_eligibility"]=="not_eligible" and row["classification_eligibility"]=="pending"
    assert not list(vectors([row,row],{},MATRIX,30))
    assert not in_view(person("far",190),MATRIX)


def test_context_has_no_label_features_and_requires_consecutive_same_rally():
    p = dict(rally="4",ball_round=3,player="B",frame_num=60,player_location_x=41,
             player_location_y=19,opponent_location_x=70,opponent_location_y=78)
    a = dict(rally="4",ball_round=4,player="A",frame_num=81,player_location_x=49,player_location_y=85)
    prev = prior_pair(p,a,MATRIX,30)
    assert len(prev)==16 and prior_pair(dict(p,type="殺球",hit_height=2),a,MATRIX,30)==prev
    for change in (dict(rally="5"),dict(ball_round=6),dict(player="B")):
        assert prior_pair(p,dict(a,**change),MATRIX,30) is None
    assert return_position(MATRIX,[(30,70),(50,25)]) is None
    x = extend(prev,prev,return_position(MATRIX,[(30,70),(50,67)]))
    assert len(x)==44 and x[16]==x[37]==1
    assert extend(prev)[16]==extend(prev)[37]==0


def test_review_requires_previous_stroke_and_unknown_is_never_assigned_to_either_side():
    key=("test","1")
    g = [Stroke(*key,f,f/30,side,"","模型分类") for f,side in [(9,"far"),(22,"near"),(42,"far"),(66,"")]]
    events = {s.frame:dict(player_id=s.side,event_eligibility="eligible") for s in g}
    events[22]["contrast_hint"] = dict(top="平抽",second="杀球",score=.42,second_score=.39,
                                      frame=22,side="near",previous_frame=9,reply_frame=42)
    events[66].update(proposal="zoom_contact",cue="gap",role_hint="",review_note="未知")
    s = SimpleNamespace(groups={key:g},evidence={key:events},blind=False)
    assert not hint_for(s,key,g,1)
    assert coach_tools.answer(s,"near","平抽复核")[1]==[(0,g[1:3])]
    g.pop(0)
    assert not coach_tools.answer(s,"near","易混球复核")[1]
    for side in ("near","far"):
        assert not coach_tools.answer(s,side,"漏拍")[1]
        text,cases = coach_tools.answer(s,side,"遮挡复核")
        assert "未知" in text and cases==[(0,[g[-1]])]
    s.blind = True
    assert not coach_tools.answer(s,"near","遮挡复核")[1]
