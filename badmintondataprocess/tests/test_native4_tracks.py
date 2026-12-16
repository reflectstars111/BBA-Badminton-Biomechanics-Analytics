import json
import numpy as np
import pytest
import torch

from scripts import native4_contacts as contacts
from scripts import native4_package as pack
from scripts import native4_edits as edits
from scripts import native4_track as tracker
from scripts.build_native4 import read_rows,write_rows
from badminton_data_process.tactics.agent import _connected,_sequence


def trajectory(ys):
    return [dict(frame_id=i,visibility="1" if y else "0",x=520 if y else "",y=y or "",
                 confidence=.87 if y else "",width=1280,height=720,is_interpolated=0)
            for i,y in enumerate(ys)]


def test_extra_turn_keeps_repeated_frame_once():
    rows=trajectory([300,320,340,360,390,415,415,380,340,300,270,255,250])
    found=contacts.extra_turns(rows,[],[5.1])
    assert len(found)==1 and found[0]["frame"] in (5,6)
    assert not contacts.extra_turns(rows,found,[5.1])
    assert not contacts.extra_turns(trajectory([400,380,330,310,290,283,270,280,295,310,335,360]),[],[])


def test_flight_breaks_despite_alternation():
    rows=trajectory([320,330,340,350,360,375,390,405,390,375,360,345,330,315,300])
    reason=pack.flight_break(rows,0,14)
    assert "折返" in reason
    group=_sequence({},[dict(stem="t",rally="1",first_frame=frame,seconds=frame/30,player=role,
                             source="BST",label="挑球",break_after=reason if not frame else "")
                        for frame,role in [(0,"near"),(14,"far")]])[0]
    assert not _connected(*group)
    for i in range(3,13):
        rows[i]["visibility"]="0"
    assert "稀疏" in pack.flight_break(rows,0,14)


def test_audio_alignment_no_double_use():
    e=[dict(frame=i,side="near",point_source="observed",turn_deg=90,audio_ms=-50)
       for i in (20,40,60,61)]
    pack.match_audio(e,[18.5,38.5,58.5])
    assert [r["residual_ms"] for r in e]==[0,0,0,None]
    assert all(r["lag_ms"]==-50 for r in e)


def test_weak_motion_never_counted_as_a_hit():
    e=dict(frame=10,x=520,y=310,serve_motion=False,score=2,point_source="observed",turn_deg=150,audio_ms=0,
           players=[dict(side="near",box=[500,200,580,420],keypoints=[[500,315,.9]]*17)])
    result=pack.qualify([e],[10],"s","1",trajectory([300]*40))
    assert result[0]["quality"]=="review" and "落地" in result[0]["warning"]


def test_tail_order_and_rgb_layout():
    class Fake(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.marker=torch.nn.Parameter(torch.ones(1))
        def forward(self,x):
            assert x.shape[1]==27 and torch.all(x[:,3:27:3]>x[:,5:27:3])
            out=x.new_zeros((len(x),8,288,512))
            for i in range(len(x)):
                for j in range(8):
                    out[i,j,72,round(float(x[i,3+j*3,0,0])*255)]=1
            return out
    frames=np.zeros((19,288,512,3),dtype=np.uint8)
    frames[:,:,:,2]=np.arange(1,20)[:,None,None]
    for stride in (4,8):
        for n in (5,8,19):
            peaks=tracker.detect(Fake(),frames[:n],batch=2,stride=stride)
            assert [row[0][1] for row in peaks]==list(range(1,n+1))


def test_sparse_correction_protects_split_and_original(tmp_path):
    target=tmp_path/"provisional"/"tracks"/"v4_001.csv"
    write_rows(tmp_path/"segments.csv",[dict(path="v4_001.mp4",split="test")])
    row=dict(frame_id=0,source_frame=100,video_stem="v4_001",width=100,height=100,
             split="test",visibility=0,x="",y="",confidence="",is_interpolated=0)
    write_rows(target,[row])
    doc=tmp_path/"edits.json"
    doc.write_text(json.dumps(dict(version="native04_edits_v1",edits=[dict(row,x=0,y=99,visibility=1)])))
    edits.apply(tmp_path,doc,tmp_path/"corrected")
    assert read_rows(tmp_path/"corrected/test.csv")[0]["x"]=="0"
    assert read_rows(target)[0]["x"]==""
    for wrong in [dict(split="train"),dict(y=50),dict(source_frame=232),dict(width=24)]:
        with pytest.raises(ValueError):
            edits.correction(row,dict(row,x=None,y=None)|wrong)


def test_training_mask_distinguishes_misses_from_explicit_negatives():
    from scripts.native4_windows import target
    r=dict(label_source="tracknet_pseudo",visibility="1",confidence=".8",is_interpolated="0",
           x="640",y="398",width="1280",height="796")
    maps,weights=target([r,dict(r,confidence=".5"),dict(r,visibility="0",confidence=""),
                         dict(r,label_source="user_point_edit",visibility="0"),
                         dict(r,label_source="user_point_edit",confidence=""),dict(r,is_interpolated="1"),r,r])
    assert list(weights)==[.5,0,0,1,1,0,.5,.5]
    assert maps[0,144,256]==1 and maps[3].sum()==0


def test_unconfirmed_stroke_hints_never_become_reviewed_labels():
    from badminton_data_process.tactics.initiative import usable
    report=dict(biomechanics=dict(events=[dict(video_stem="clip",rally_id="1",candidate_frame=10,
                candidate_timestamp=.33,player_id="near",event_eligibility="eligible",serve_hint=True,
                classification_eligibility="pending",suggestion="发球",break_after="中段球点缺失")]))
    stroke=_sequence(report,[])[0][0]
    assert not stroke.label and stroke.break_after
    assert not usable(stroke,report["biomechanics"]["events"][0])
