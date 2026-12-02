import numpy as np
from badminton_data_process.analysis.offline_side3d_v3 import replay_state
from badminton_data_process.analysis.shot_speed import MetricCamera
def test_media_pts_sparse_support_and_next_unknown():
 pts=np.array([17.1,17.13,17.18,17.23,17.31,17.4])
 shots=[dict(contact_frame=1,frames=[2,3],initial_speed_kmh=100),dict(contact_frame=5,frames=[],initial_speed_kmh=None)]
 f,s,prefix,current=replay_state(shots,pts,.07)
 assert f==1 and prefix==0 and current is None
 f,s,prefix,current=replay_state(shots,pts,.08)
 assert f==2 and prefix==1 and current==0
 f,s,prefix,current=replay_state(shots,pts,.22)
 assert f==4 and prefix==2 and current is None
 f,s,prefix,current=replay_state(shots,pts,.3)
 assert f==5 and s["initial_speed_kmh"] is None and prefix==0
def test_image_transform_preserves_metric_rays():
 K=np.array([[1500.,0,1425],[0,1500,847],[0,0,1]])
 R=np.eye(3);t=np.array([0,0,10.])
 a=MetricCamera(K,R,t,0,"test")
 H=np.array([[1.02,.003,25],[.002,.99,-40],[1e-6,-2e-6,1]])
 b=MetricCamera(H@K,R,t,0,"test")
 p=np.array([2.,3.,2.])
 np.testing.assert_allclose(a.point_at_height(a.project(p[None])[0],2),p,atol=1e-8)
 np.testing.assert_allclose(b.point_at_height(b.project(p[None])[0],2),p,atol=1e-8)

def test_v3_nonuniform_pts_physics_and_late_path_speed_separation():
 from test_shot_speed import known_camera
 from test_offline_side3d import independent_flight
 from badminton_data_process.analysis.offline_side3d_v3 import fit_segment
 cam=known_camera()
 t=np.arange(28)/30.;t[1::2]+=.002;pts=t+17.123
 fs=np.arange(1,22);states,initial=independent_flight(t[fs]);pixels=cam.project(states[:,:3])
 r=fit_segment(cam,fs,pixels,np.ones(len(fs)),pts,0,23,initial[:2],None,.12,True)
 assert r.get("frames"),r["reason"]
 assert r["fit_rmse_px"]<1.
 assert abs(r["initial_speed_kmh"]-np.linalg.norm(initial[3:])*3.6)<10
 fs=np.arange(6,24);states,_=independent_flight(t[fs])
 r=fit_segment(cam,fs,cam.project(states[:,:3]),np.ones(len(fs)),pts,0,25,None,None,.12,False)
 assert r.get("frames"),r["reason"]
 assert r["initial_speed_kmh"] is None
 assert min(r["frames"])==6
