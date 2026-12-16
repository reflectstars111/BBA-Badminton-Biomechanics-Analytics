import pytest

from badminton_data_process.tactics import coach_tools, rally_review as rr
from badminton_data_process.tactics.agent import Stroke
from badminton_data_process.webui import coach_media
from badminton_data_process.webui.coach_session import CoachSession
from scripts.native4_exchanges import barrier, counts, proposed


def make(tmp_path, labels=("网前小球","挑球","杀球")):
    data = []
    # Final stroke supplies the receiving position needed by the last predicted shot.
    for i,label in enumerate((*labels,"")):
        f = 8+i*15
        side = "near" if i%2==0 else "far"
        e = dict(video_stem="v1_001",rally_id="001",event_id=str(i),candidate_frame=f,
                 candidate_timestamp=f/30,player_id="" if i==1 else side,
                 event_eligibility="not_eligible" if i==1 else "eligible",
                 classification_eligibility="pending",stroke_class="",
                 exchange=dict(side=side,level=["均势","被动","主动","半被动","主动","均势"][i],
                               shot=label,next_frame=f+15 if i<len(labels) else None,
                               stop="" if i<len(labels) else "片段结束",
                               source="音画补查" if i==1 else "原候选"))
        data.append(e)
    return CoachSession(dict(run_dir=str(tmp_path),exchange_version="native04_v3",
                             native04_provisional=True,biomechanics=dict(events=data)))


def test_derived_sequences_never_enter_confirmed_counts(tmp_path):
    s = make(tmp_path)
    before = s.tactics()["sides"]["near"]["patterns"]
    text,cases = coach_tools.answer(s,"near","控网抢攻")
    assert "球种组合匹配 1 组" in text and len(cases)==1
    assert not cases[0][1][1].side and not any(hit.label for hit in cases[0][1])
    assert s.tactics()["sides"]["near"]["patterns"]==before and "控网抢攻" not in before
    assert not rr.find(s,"far","控网抢攻")
    s.blind=True
    assert not rr.find(s,"near","连续回合") and not rr.steps(s,s.index(0))


def test_opportunity_not_attack_and_manual_unknown_breaks_chain(tmp_path):
    s = make(tmp_path,("网前小球","挑球","高远球"))
    assert rr.find(s,"near","控网抢攻")[0][1]=="控网后有进攻机会"
    assert "球种组合匹配 0 组" in coach_tools.answer(s,"near","控网抢攻")[0]
    s.edit(0,23,"confirm","far","无法判定")
    assert not rr.find(s,"near","连续回合")
    s.undo()
    assert len(rr.find(s,"near","补拍复核"))==1
    s.edit(0,23,"confirm","near","挑球")
    assert not rr.find(s,"near","连续回合")
    assert not rr.steps(s,s.index(0))[0].shot


def test_reaction_requires_four_contacts_and_respects_manual_pressure(tmp_path):
    s = make(tmp_path,("挡小球","挑球","杀球","挡小球"))
    key = s.index(0)
    s.evidence[key][8]["exchange"]["level"]="半被动"
    assert len(rr.find(s,"near","防守反击"))==1
    s.pressure[(*key,38)]="远端主动"
    assert not rr.find(s,"near","防守反击")
    s.pressure.clear()
    s.evidence[key][38]["exchange"]["stop"]="中段球点缺失"
    assert not rr.find(s,"near","防守反击")


def test_five_shots_and_rejected_flight_after_manual_removal(tmp_path):
    s=make(tmp_path,("高远球","平抽","吊球","挑球","杀球"))
    assert rr.find(s,"near","拉吊突击")[0][1]=="球种组合"
    key=s.index(0)
    s.evidence[key][38]["exchange"].update(shot="",top="吊球",score=.68)
    assert rr.find(s,"near","拉吊突击")[0][1]=="拉吊线索待核"
    s.edit(0,23,"exclude")
    s.edit(0,38,"exclude")
    assert rr.steps(s,key)[0].stop=="缺少复查轨迹"
    assert all(w[0].hit.frame>8 for _,_,w in rr.find(s,"near","连续回合"))


def test_missing_gap_serve_and_same_side_are_barriers():
    evt = dict(serve_hint=False,event_eligibility="not_eligible",player_id="",
               role_hint="near",proposal="zoom_contact",cue="gap")
    assert not proposed(evt,None,(10,20))[0]
    assert not proposed(dict(evt,serve_hint=True,cue="soft_turn"),None,(10,20))[0]
    assert not proposed(dict(evt,cue="soft_turn"),None,None)[0]
    a,b = dict(frame=7,side="near"),dict(frame=17,side="far")
    assert barrier(a,dict(b,side="near"),[])=="连续同侧"
    assert barrier(a,b,[dict(visibility="0")]*20)=="拍间球点稀疏"
    assert barrier(a,dict(b,frame=12),[])=="间隔过短"


def test_same_segments_compared_with_and_without_review_candidates(tmp_path):
    s=make(tmp_path)
    rows=list(s.evidence[s.index(0)].values())
    assert counts([rows],True)["longest"]==2
    assert counts([rows],False)["windows"]["3"]==2


def test_extended_video_preserves_final_hit(monkeypatch,tmp_path):
    monkeypatch.setattr(coach_media,"metadata",lambda _: (30,500))
    captured=[]
    monkeypatch.setattr(coach_media.subprocess,"run",lambda args,**kwargs:captured.extend(args))
    sample=({"path":tmp_path/"clip.mp4"},30)
    coach_media.cut_video(tmp_path,[sample,sample],last_frames=[279,75])
    filters=captured[captured.index("-filter_complex")+1]
    assert filters.count("trim=end_frame=309")==2
    with pytest.raises(ValueError):
        coach_media.cut_video(tmp_path,[sample],last_frames=[999])
