import numpy as np
import pytest
from scripts import build_native4 as b
from badminton_data_process.webui.coach_media import recordings


def test_view_windows_reject_low_motion_and_split_freeze():
    stats = np.tile([.03, .75, 350, 160, 1100], (70,1))
    stats[30:34,4] = 4
    assert b.find_windows(stats) == [(0,30,""), (34,70,"")]
    stats[:,2] = 0
    assert all(r=="insufficient_bilateral_motion" for _,_,r in b.find_windows(stats))
    stats[:,1] = .12
    assert b.find_windows(stats)==[]


def test_csv_readable_by_coach(tmp_path):
    path = tmp_path/"v1_002.mp4"
    b.write_rows(tmp_path/"blind_segments.csv",[dict(rally_id="002",output_path=str(path),
                 start_time=3,duration_seconds=5)])
    assert recordings(tmp_path)["v1_002","002"]["start"] == 3


def test_pairs_reject_duplicates_and_missing_far_player():
    near = [300,305,400,460]
    far = [310,145,360,251]
    assert b.player_pair(np.array([near,far]),500,800,0).tolist()==[near,far]
    assert b.player_pair(np.array([near]),500,800,0) is None
    assert b.player_pair(np.array([near,near,far]),500,800,0) is None


def test_source_frame_identity_and_truncated_proxy(tmp_path):
    assert len(set(r[0] for r in b.SOURCES))==4
    for (_,count,ref,*_),seeds in zip(b.SOURCES,b.ANGLE_SEEDS):
        assert all(0<=f<count and f%b.STEP==0 for f in [*seeds,ref])
    path=tmp_path/"test.yuv"
    path.write_bytes(bytes(b.FRAME_BYTES*2))
    assert len(b.proxy(path,7))==2
    with pytest.raises(ValueError):
        b.proxy(path,13)
