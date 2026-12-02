"""Coverage-oriented offline fit. Does not feed tactical analysis or causal demos."""
from pathlib import Path
import json
import cv2,numpy as np
from concurrent.futures import ProcessPoolExecutor
from .offline_side3d_v3 import read_csv,write_csv,dump,load_camera,fit_segment,MetricCamera,integrate_flight

def fit_job(job):
 cam,frames,pixels,conf,pts,c,end,shooter,alternatives=job
 attempts=[]
 def solve(fs,ps,cs,label):
  origin=c if len(fs) and fs[0]-c<=3 else (int(fs[0])-1 if len(fs) else c)
  r=fit_segment(cam,fs,ps,cs,pts,origin,end,shooter if origin==c else None,None,.12,False)
  if origin!=c:r.update(initial_speed_kmh=None,speed_reason="contact_to_visible_segment_unobserved",model_origin_frame=origin)
  r.update(contact_frame=c,observation_variant=label)
  attempts.append(r)
  return r
 r=solve(frames,pixels,conf,"source_blob_before_body_filter")
 for fs,ps,cs,label in alternatives:
  if len(r.get("frames",[]))==0:r=solve(fs,ps,cs,label)
 # Diagnose locally observable portions without forcing one curve through mixed/ambiguous measurements.
 if not r.get("frames"):
  variants=[(frames,pixels,conf,"source_blob")]+alternatives
  for fs,ps,cs,label in variants[:2]:
   size=min(10,len(fs))
   if size<6:continue
   for start in range(0,len(fs)-size+1,4):
    ff=fs[start:start+size]
    if pts[ff[-1]]-pts[ff[0]]<.17 or np.max(np.diff(ff))>6:continue
    q=solve(ff,ps[start:start+size],cs[start:start+size],label+"_local_supported_interval")
    if q.get("frames") and (not r.get("frames") or len(q["frames"])>len(r["frames"])):r=q
 if not r.get("frames"):
  for fs,ps,cs,label in [(frames,pixels,conf,"source_blob")]+alternatives:
   for start in range(0,len(fs)-5,3):
    ff=fs[start:start+6]
    if pts[ff[-1]]-pts[ff[0]]<.17 or np.max(np.diff(ff))>6:continue
    q=solve(ff,ps[start:start+6],cs[start:start+6],label+"_six_point_local_approximation")
    if q.get("frames") and (not r.get("frames") or len(q["frames"])>len(r["frames"])):r=q
 r["alternative_solves"]=[{k:v for k,v in x.items() if k not in ("trajectory","alternative_solves")} for x in attempts]
 return r

def fit_stage(args):
 run=args.run;cam=load_camera(run);pts=np.load(run/'source_pts.npy');Hs=np.load(run/'image_transforms.npy')
 baseline=read_csv(run/'observations_before_duplicate_blob_filter.csv')
 reviewed=read_csv(run.parent/'side3d_rework_v2/observations.csv')
 # Reuse source measurements prior to destructive centroid/body blanket filters.
 # Exact duplicate images stay excluded; repeated ball pixels are timing-ambiguous, not independent.
 obs=[r.copy() for r in baseline]
 for i,r in enumerate(reviewed):
  if r['source']=='codeagent_reviewed_source_blob':obs[i]=r.copy()
 xy=np.array([[float(r['x']),float(r['y'])] if r['x'] else [np.nan,np.nan] for r in obs])
 conf=np.array([float(r['confidence']) for r in obs])
 duplicate=[]
 for i in range(len(xy)-1):
  if np.isfinite(xy[i:i+2]).all() and np.linalg.norm(xy[i+1]-xy[i])<2:
   duplicate.append(i+1)
 for i in duplicate:
  xy[i]=np.nan;obs[i].update(x='',y='',confidence=0,evidence='missing',source='repeated_ball_image_timing_ambiguous')
 # Coordinates are brought into the validated reference camera, with original source PTS.
 normxy=xy.copy()
 for f in range(len(xy)):
  if np.isfinite(xy[f]).all():normxy[f]=cv2.perspectiveTransform(xy[f:f+1][None],np.linalg.inv(Hs[f]))[0,0]
 write_csv(run/'observations.csv',obs)
 old=json.loads((run/'contact_events.json').read_text())
 # Source-frame strike-motion audit: retain uncertain time windows explicitly.
 extra=[(52,'near'),(63,'far'),(78,'near'),(110,'far'),(132,'near'),(190,'near'),(220,'far'),(244,'near'),(444,'far'),(683,'near'),(732,'far'),(746,'near'),(780,'far'),(808,'near')]
 events=[e for e in old if e['candidate_frame'] not in [523]]
 for c,role in extra:
  events.append(dict(candidate_frame=c,refined_frame=c,player_id=role,contact_source='source_strike_motion_review_window',manual=True,time_uncertainty_frames=5,search_window=[c-6,c+6],confidence=None))
 # Refine only within the reviewed strike window, using robust piecewise motion.
 for e in events:
  c=e['refined_frame'];cs=[]
  if e['contact_source']=='source_strike_motion_review_window':
   ids=np.arange(max(0,c-15),min(len(pts),c+16));ids=ids[np.isfinite(normxy[ids]).all(1)]
   for f in range(c-5,c+6):
    if sum(ids<f)<4 or sum(ids>f)<4:continue
    t=pts[ids]-pts[f];n=np.minimum(t,0);p=np.maximum(t,0);A=np.stack([np.ones(len(t)),n,n*n,p,p*p],1)
    co=np.linalg.lstsq(A,normxy[ids],rcond=None)[0]
    for _ in range(4):
     err=np.linalg.norm(A@co-normxy[ids],axis=1);w=np.sqrt(np.minimum(1,12/np.maximum(err,.1)))
     co=np.linalg.lstsq(A*w[:,None],normxy[ids]*w[:,None],rcond=None)[0]
    score=np.mean(np.minimum(np.linalg.norm(A@co-normxy[ids],axis=1),50)**2)+((f-c)/3)**2
    cs.append((score,f))
   if cs:e['refined_frame']=min(cs)[1]
  e.update(event_review='strike_motion_visible_contact_time_uncertain',contact_confirmed=False)
 events=sorted(events,key=lambda e:e['refined_frame'])
 dump(run/'contact_review.json',dict(original_candidate_count=len(old),reviewed_events=len(events),confirmed_exact_contacts=0,policy='Strike motion reviewed on source contact sheets; exact ball/racket intersection not independently confirmed. All remain approximate events; no formal contact accuracy claim.',excluded_candidates=[dict(frame=523,reason='same far-side action as candidate533, no intervening near strike')],events=events))
 # Source player positions, normalized with the same camera transform.
 player={}
 for r in read_csv(args.cache/'annotations/player_tracks.csv'):
  try:
   f=int(r['frame_id']);q=np.array([[[float(r['ground_image_x']),float(r['ground_image_y'])]]])
   q=cv2.perspectiveTransform(q,np.linalg.inv(Hs[f]))[0,0]
   player[f,r['player_id']]=cam.point_at_height(q,0)[:2]
  except (ValueError,KeyError):pass
 jobs=[];metadata=[]
 for i,e in enumerate(events):
  c=e['refined_frame'];end=events[i+1]['refined_frame'] if i+1<len(events) else len(pts)-1
  e['shot_id']=i+1;frames=np.arange(c+1,end-1);frames=frames[np.isfinite(normxy[frames]).all(1)]
  splits=np.split(frames,np.where(np.diff(frames)>10)[0]+1) if len(frames) else [frames]
  # Keep all observable subintervals as separate solves; long losses are not bridged.
  for chunk in splits:
   alts=[]
   for name in ["observations.csv","observations_before_image_refinement.csv"]:
    ar=read_csv(run.parent/'side3d_rework_v2'/name)
    af=np.array([f for f in range(c+1,end-1) if ar[f]["x"]],int)
    ap=np.array([[float(ar[f]["x"]),float(ar[f]["y"])] for f in af],float).reshape(-1,2)
    for j,f in enumerate(af):ap[j]=cv2.perspectiveTransform(ap[j:j+1][None],np.linalg.inv(Hs[f]))[0,0]
    ac=np.array([float(ar[f]["confidence"]) for f in af])
    alts.append((af,ap,ac,name))
   jobs.append((cam,chunk,normxy[chunk],conf[chunk],pts,c,end,player.get((c,e['player_id'])),alts))
   metadata.append((e,end,frames))
 results_by={};all_attempts=[]
 with ProcessPoolExecutor(max_workers=4) as pool:
  futures=[pool.submit(fit_job,j) for j in jobs]
  for (e,end,allframes),future in zip(metadata,futures):
   r=future.result();r.update(shot_id=e['shot_id'],contact_source=e['contact_source'],manual=e['manual'],next_contact_frame=end,full_observation_frames=allframes.tolist(),contact_pts_s=float(pts[e['refined_frame']]),manual_calibration=True,event_review=e['event_review'])
   # A coarse strike window cannot support a single reported contact speed.
   if e.get('time_uncertainty_frames',2)>2:r.update(initial_speed_kmh=None,speed_reason='reviewed_strike_window_not_exact_contact')
   all_attempts.append(r)
   existing=results_by.get(e['shot_id'])
   if existing is None or len(r.get('frames',[]))>len(existing.get('frames',[])):results_by[e['shot_id']]=r
   print(e['shot_id'],e['refined_frame'],r['reason'],len(r.get('frames',[])),r.get('initial_speed_kmh'),flush=True)
 results=list(results_by.values());tr=[]
 for r in results:
  for f,state in zip(r.get('frames',[]),r.get('trajectory',[])):
   tr.append(dict(shot_id=r['shot_id'],source_frame=f,pts_s=float(pts[f]),x=state[0],y=state[1],z=state[2],vx=state[3],vy=state[4],vz=state[5],instantaneous_speed_kmh=float(np.linalg.norm(state[3:6])*3.6),evidence='observed_supported_physical_model' if np.isfinite(xy[f]).all() else 'short_gap_physical_model',observation_available=bool(np.isfinite(xy[f]).all())))
 dump(run/'fit_attempts.json',all_attempts);dump(run/'shot_speeds.json',results);dump(run/'contact_events_v3.json',events);write_csv(run/'trajectory3d.csv',tr)
 flat=[dict(shot_id=r['shot_id'],contact_frame=r['contact_frame'],next_contact_frame=r['next_contact_frame'],status=r['status'],reason=r['reason'],initial_speed_kmh=r['initial_speed_kmh'],path_frames=len(r.get('frames',[])),observed_frames=r['observed_frames'],fit_rmse_px=r.get('fit_rmse_px'),speed_reason=r.get('speed_reason'),manual=r['manual']) for r in results];write_csv(run/'shot_speeds.csv',flat)
 covered=set(int(t['source_frame']) for t in tr)
 # Available source-observation interval is a measurable proxy, not a verified visible-flight truth mask.
 available=set()
 for r in results:
  fs=r['full_observation_frames']
  for a,b in zip(fs[:-1],fs[1:]):
   if b-a<=6:available.update(range(a,b+1))
 coverage=dict(candidate_events_v2=len(old),reviewed_strike_events=len(events),independently_confirmed_contacts=0,contact_time_unknown_events=len(events),path_shots=sum(bool(r.get('frames')) for r in results),speed_shots=sum(r['initial_speed_kmh'] is not None for r in results),evaluable_observation_shots=sum(r['observed_frames']>=6 for r in results),unique_source_frames=len(covered),whole_film_fraction=len(covered)/len(pts),observed_supported_model_seconds=len(covered)/30,source_measured_model_frames=sum(t['observation_available'] for t in tr),short_gap_model_frames=sum(not t['observation_available'] for t in tr),model_only_extrapolation_seconds=0,observation_supported_available_seconds=len(available)/30,available_flight_coverage=len(covered&available)/max(1,len(available)),unknown_whole_film_seconds=(len(pts)-len(covered))/30,visible_flight_truth_seconds=None,visible_flight_truth_reason='No independent full-film visibility annotation; observation availability is reported separately, not claimed as visibility ground truth',v2_path_shots=3,v2_frames=54,repeated_ball_centroids_excluded=duplicate,all_paths='approximate single-view reconstruction; gravity + quadratic drag, common drag prior .12/m; no official speed qualification')
 dump(run/'coverage.json',coverage);print(coverage,flush=True)

