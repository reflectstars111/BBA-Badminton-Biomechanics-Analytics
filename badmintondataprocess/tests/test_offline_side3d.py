
import numpy as np
import pytest
from scipy.integrate import odeint
from badminton_data_process.analysis.offline_side3d import fit_segment,court_lines
from test_shot_speed import known_camera

def independent_flight(times):
    initial=np.array([2.,10.,2.8,4.,-35.,6.])
    def ode(s,t):
        v=s[3:];return np.r_[v,np.array([0,0,-9.81])-.12*np.linalg.norm(v)*v]
    return odeint(ode,initial,np.r_[0,times],rtol=1e-10,atol=1e-11)[1:],initial

@pytest.mark.parametrize("fps",[30,60])
def test_pts_offset_and_nonuniform_time_recover_initial_speed(fps):
    camera=known_camera()
    times=np.arange(22)/fps
    times[1::2]+=.002
    pts=times+17.123
    frames=np.arange(1,21)
    trajectory,initial=independent_flight(times[frames])
    # Independent homogeneous projection, not MetricCamera.project().
    homogeneous=(camera.matrix @ (camera.rotation @ trajectory[:,:3].T+camera.translation[:,None])).T
    pixels=homogeneous[:,:2]/homogeneous[:,2,None]
    r=fit_segment(camera,frames,pixels,np.ones(len(frames)),pts,0,21,initial[:2],None,.12,False)
    assert r["status"]=="preview_estimate",r
    assert r["initial_speed_kmh"]==pytest.approx(np.linalg.norm(initial[3:])*3.6,rel=.05)
    assert r["early_window_mean_speed_kmh"]<r["initial_speed_kmh"]
    assert r["contact_frame"]==0
    assert r["available_frame"]==20
    assert np.min(np.array(r["trajectory"])[:,2])>=0

def test_missing_contact_prefix_has_no_metric_number():
    camera=known_camera();pts=np.arange(30)/30
    frames=np.arange(5,20);flight,_=independent_flight(pts[frames])
    r=fit_segment(camera,frames,camera.project(flight[:,:3]),np.ones(len(frames)),pts,0,21)
    assert r["reason"]=="early_flight_missing"
    assert r["initial_speed_kmh"] is None

def test_long_loss_is_not_filled_with_speed_evidence():
    camera=known_camera();pts=np.arange(30)/30
    frames=np.array([1,2,3,4,5,6,15,16]);flight,_=independent_flight(pts[frames])
    r=fit_segment(camera,frames,camera.project(flight[:,:3]),np.ones(len(frames)),pts,0,21)
    assert r["reason"]=="long_observation_gap"
    assert r["initial_speed_kmh"] is None

def test_full_doubles_lines_have_correct_service_intervals():
    lines=dict(court_lines())
    assert lines["near_short_service"]==[[0,4.72,0],[6.1,4.72,0]]
    assert lines["far_double_service"]==[[0,12.64,0],[6.1,12.64,0]]
    assert lines["near_center"][-1]==[3.05,4.72,0]

