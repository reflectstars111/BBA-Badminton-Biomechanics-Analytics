"""Offline monocular reconstruction. Never used by the causal diagnostic demo.

All artifacts live in a caller-owned run. Manual camera observations are explicit;
missing detections are never promoted to observations or metric speed evidence.
"""
from __future__ import annotations
import argparse, csv, hashlib, json, subprocess, time
from pathlib import Path
import cv2
import numpy as np
from scipy.optimize import least_squares
from .shot_speed import MetricCamera, calibrate_metric_camera, integrate_flight

VERSION = "side3d_rework_v3"
def dump(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
def read_csv(path):
    with open(path, encoding="utf-8-sig") as f: return list(csv.DictReader(f))
def write_csv(path, rows):
    if not rows: return
    with open(path,"w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
def sha(path):
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for block in iter(lambda:f.read(1048576),b""): h.update(block)
    return h.hexdigest()
def court_lines():
    lines=[]
    for x,n in [(0,"double_left"),(.46,"single_left"),(5.64,"single_right"),(6.1,"double_right")]:
        lines.append((n,[[x,0,0],[x,13.4,0]]))
    for y,n in [(0,"near_baseline"),(.76,"near_double_service"),(4.72,"near_short_service"),(8.68,"far_short_service"),(12.64,"far_double_service"),(13.4,"far_baseline")]:
        lines.append((n,[[0,y,0],[6.1,y,0]]))
    lines += [("near_center",[[3.05,0,0],[3.05,4.72,0]]),("far_center",[[3.05,8.68,0],[3.05,13.4,0]])]
    return lines
def load_camera(run):
    a=json.loads((run/"camera.json").read_text())
    if not a["metric_eligible"]: raise ValueError("camera_not_validated")
    return MetricCamera(np.array(a["K"]),np.array(a["R"]),np.array(a["t"]),a["rmse_px"],a["method"])
def camera_stage(args):
    run=args.run; run.mkdir(parents=True,exist_ok=True)
    if sha(args.source)!="1d87fe5f7c4bbcdedc824dfe0858d914cd0389da4c3c87516bae31404af23586":
        raise ValueError("camera_annotations_are_specific_to_the_reviewed_side_view_source")
    cap=cv2.VideoCapture(str(args.source)); cap.set(cv2.CAP_PROP_POS_FRAMES,656); ok,im=cap.read()
    if not ok: raise ValueError("source_frame_missing")
    h,w=im.shape[:2]; cap.release()
    # Source-frame line-centre annotations, made by Codeagent from frame 656.
    # The previous automatic left corners were on internal/right-side markings.
    corners=np.array([[1710,899],[2699,920],[1800,1658],[114,1466]],float)
    tops=np.array([[1144,780],[2408,787]],float)
    annotations=dict(source_frame=656,source="codeagent_manual_line_centres",image_size=[w,h],
        corners_tl_tr_br_bl=corners.tolist(),net_post_tops=tops.tolist(),inferred_corners=[],
        convention="x across width, y away from near baseline, z up; metres",
        heldout=[dict(id="left_post_base",world=[0,6.7,0],pixel=[1162,1094]),
                 dict(id="right_post_base",world=[6.1,6.7,0],pixel=[2414,1159])])
    dump(run/"camera_annotations.json",annotations)
    cam=calibrate_metric_camera(corners,w,h,tops)
    held=np.array([a["world"] for a in annotations["heldout"]])
    held_pixels=np.array([a["pixel"] for a in annotations["heldout"]])
    held_errors=np.linalg.norm(cam.project(held)-held_pixels,axis=1)
    # Independent full court line support: not part of the camera fit.
    hsv=cv2.cvtColor(im,cv2.COLOR_BGR2HSV)
    white=((hsv[:,:,1]<95)&(hsv[:,:,2]>140)).astype(np.uint8)
    distance=cv2.distanceTransform(1-white,cv2.DIST_L2,3)
    line_checks=[]
    for name,ends in court_lines():
        a,b=np.array(ends)
        p=cam.project(a[None]+np.linspace(.05,.95,90)[:,None]*(b-a))
        xy=np.rint(p).astype(int); mask=(xy[:,0]>=0)&(xy[:,0]<w)&(xy[:,1]>=0)&(xy[:,1]<h)
        ds=distance[xy[mask,1],xy[mask,0]]
        line_checks.append(dict(id=name,median_white_distance_px=float(np.median(ds)),fraction_within_8px=float(np.mean(ds<8))))
    valid=bool(cam.rmse_px<10 and np.max(held_errors)<17.1 and sum(a["median_white_distance_px"]<8 for a in line_checks)>=10)
    obj=dict(version=VERSION,method=cam.method,image_transforms=np.load(run/"image_transforms.npy").tolist(),K=cam.matrix.tolist(),R=cam.rotation.tolist(),t=cam.translation.tolist(),
        center_m=cam.center.tolist(),rmse_px=cam.rmse_px,metric_eligible=valid,
        manual_annotations=True,source_sha256=sha(args.source),image_size=[w,h],
        dimensions_m=[6.1,13.4],coordinate_system=annotations["convention"])
    dump(run/"camera.json",obj)
    dump(run/"camera_diagnostics.json",dict(heldout_errors_px=held_errors.tolist(),line_checks=line_checks,
        principal_point_model="centred, square pixels, zero distortion; no additional freedoms released",
        old_wrong_left_corners=[[2164.7229,907.0328],[864.04,1540.9646]],metric_eligible=valid))
    for frame in [0,310,656]:
        cap=cv2.VideoCapture(str(args.source));cap.set(cv2.CAP_PROP_POS_FRAMES,frame);ok,img=cap.read();cap.release()
        if not ok: continue
        for name,ends in court_lines():
            p=np.rint(cam.project(np.array(ends))).astype(int)
            cv2.line(img,tuple(p[0]),tuple(p[1]),(255,80,255),3,cv2.LINE_AA)
        for x in [0,6.1]:
            p=np.rint(cam.project(np.array([[x,6.7,0],[x,6.7,1.55]]))).astype(int)
            cv2.line(img,tuple(p[0]),tuple(p[1]),(0,255,255),4)
        cv2.putText(img,f"Independent full line overlay | frame {frame}",(40,80),cv2.FONT_HERSHEY_SIMPLEX,1.4,(255,255,255),3)
        cv2.imwrite(str(run/f"court_overlay_{frame:04d}.jpg"),img)
    cv2.imwrite(str(run/"court_overlay_near.jpg"),img[1050:1694,:])
    cv2.imwrite(str(run/"court_overlay_far.jpg"),img[850:1110,1450:2800])
    print(json.dumps(dict(camera_eligible=valid,rmse=cam.rmse_px,heldout=held_errors.tolist(),lines=line_checks)),flush=True)
    if not valid: raise ValueError("camera_independent_validation_failed")


def timeline(source):
    result=subprocess.run(["/home/dell/anaconda3/bin/ffprobe","-v","error","-select_streams","v:0","-show_entries","frame=best_effort_timestamp_time","-of","json",str(source)],capture_output=True,text=True,check=True)
    ts=np.array([float(r["best_effort_timestamp_time"]) for r in json.loads(result.stdout)["frames"]])
    if len(ts)<2 or np.any(np.diff(ts)<=0): raise ValueError("invalid_source_pts")
    return ts

def track_stage(args):
    """Run a higher-detail ROI comparison; retain peaks and source coordinates."""
    import torch
    from ..tracking.shuttle.tracknet import TrackNetDetector, _peak_candidates
    run=args.run; load_camera(run)
    pts=timeline(args.source); np.save(run/"source_pts.npy",pts)
    x0,y0,x1,y1=600,0,2800,1450
    cap=cv2.VideoCapture(str(args.source)); frames=[]
    while True:
        ok,im=cap.read()
        if not ok: break
        frames.append(cv2.cvtColor(cv2.resize(im[y0:y1,x0:x1],(512,288)),cv2.COLOR_BGR2RGB))
    cap.release()
    if len(frames)!=len(pts): raise ValueError("decode_pts_count_mismatch")
    det=TrackNetDetector(args.weights,device=args.device);det._ensure_model()
    if det._bg_mode!="concat": raise ValueError("unsupported_checkpoint_preprocessing")
    bg=np.median(np.stack(frames[::8]),axis=0).astype(np.float32).transpose(2,0,1)
    all_peaks=[]; started=time.time()
    # The temporal window ends at f, and only its last heatmap is used, as in
    # the existing detector; no shifting of source frame IDs or timestamps.
    temporal_map=getattr(args,"temporal_map","last")
    channel=0 if temporal_map=="first" else det._seq_len-1
    offset=det._seq_len-1 if temporal_map=="first" else 0
    for f in range(len(frames)):
        seq=[frames[min(len(frames)-1,max(0,f+offset-det._seq_len+1+i))].transpose(2,0,1).astype(np.float32) for i in range(det._seq_len)]
        tensor=torch.from_numpy(np.concatenate([bg]+seq)[None]/255).to(det.device)
        with torch.inference_mode(): heat=det._model(tensor)[0,channel].cpu().numpy()
        peaks=[]
        for conf,cx,cy in _peak_candidates(heat,.12,max_candidates=10):
            xx,yy=int(cx),int(cy)
            xa,xb=max(0,xx-2),min(512,xx+3);ya,yb=max(0,yy-2),min(288,yy+3)
            patch=heat[ya:yb,xa:xb]; gy,gx=np.mgrid[ya:yb,xa:xb]
            weight=np.maximum(0,patch-conf*.35); total=weight.sum()
            if total>0: cx=float((gx*weight).sum()/total);cy=float((gy*weight).sum()/total)
            peaks.append(dict(x=x0+cx*(x1-x0)/512,y=y0+cy*(y1-y0)/288,confidence=conf))
        all_peaks.append(dict(source_frame=f,pts_s=float(pts[f]),peaks=peaks))
        if f%100==0: print("track",f,len(frames),flush=True)
    dump(run/("tracknet_roi_candidates.json" if temporal_map=="last" else "tracknet_roi_future_candidates.json"),all_peaks)
    dump(run/("tracking_identity.json" if temporal_map=="last" else "tracking_future_identity.json"),dict(source_sha256=sha(args.source),weights_sha256=sha(args.weights),
        roi=[x0,y0,x1,y1],network_size=[512,288],coordinate_formula="x=600+u*2200/512; y=v*1450/288",
        temporal_output=temporal_map+" map; first uses source_frame through source_frame+2 (offline)",device=args.device,
        seconds=time.time()-started,frames=len(frames),first_pts_s=float(pts[0]),last_pts_s=float(pts[-1])))
    print("track finished",time.time()-started,flush=True)


def observations_stage(args):
    run=args.run
    peaks=json.loads((run/"tracknet_roi_candidates.json").read_text())
    original=read_csv(args.cache/"annotations"/"shuttle_tracks.csv")
    n=len(peaks); baseline=np.full((n,2),np.nan)
    for r in original:
        f=int(r["frame_id"])
        if r["x"] and r["visibility"]=="1" and r["is_interpolated"]!="1": baseline[f]=[float(r["x"]),float(r["y"])]
    xy=np.full((n,2),np.nan); conf=np.zeros(n); sources=["missing"]*n
    # Evidence-based association, retaining all discarded peaks in the raw JSON.
    for f,rec in enumerate(peaks):
        ps=rec["peaks"]
        if not ps:
            if np.isfinite(baseline[f]).all(): xy[f]=baseline[f];conf[f]=float(original[f]["confidence"]);sources[f]="fullframe_tracknet"
            continue
        anchor=baseline[f]
        if not np.isfinite(anchor).all():
            before=[i for i in range(max(0,f-4),f) if np.isfinite(baseline[i]).all()]
            after=[i for i in range(f+1,min(n,f+5)) if np.isfinite(baseline[i]).all()]
            if before and after:
                a,b=before[-1],after[0];anchor=baseline[a]+(baseline[b]-baseline[a])*(f-a)/(b-a)
        scores=[-np.log(max(p["confidence"],1e-6))+(min(np.linalg.norm(np.array([p["x"],p["y"]])-anchor)/40,5) if np.isfinite(anchor).all() else 0) for p in ps]
        p=ps[int(np.argmin(scores))]
        pos=np.array([p["x"],p["y"]])
        if np.isfinite(baseline[f]).all() and np.linalg.norm(pos-baseline[f])>55:
            xy[f]=baseline[f];conf[f]=float(original[f]["confidence"]);sources[f]="fullframe_tracknet"
        elif p["confidence"]>=.15:
            xy[f]=pos;conf[f]=p["confidence"];sources[f]="roi_tracknet"
    # Isolated detections inconsistent with both adjacent measured points are
    # rejected; do not invent a replacement point.
    rejected=[]
    for f in range(1,n-1):
        if np.isfinite(xy[f-1:f+2]).all() and np.linalg.norm(xy[f]-(xy[f-1]+xy[f+1])/2)>100:
            rejected.append(f)
    for f in rejected:xy[f]=np.nan;conf[f]=0;sources[f]="rejected_isolated_peak"
    pts=np.load(run/"source_pts.npy")
    rows=[dict(source_frame=f,pts_s=float(pts[f]),x=float(xy[f,0]) if np.isfinite(xy[f,0]) else "",
        y=float(xy[f,1]) if np.isfinite(xy[f,1]) else "",confidence=float(conf[f]),
        evidence="observed" if np.isfinite(xy[f]).all() else "missing",source=sources[f]) for f in range(n)]
    write_csv(run/"observations.csv",rows)
    dump(run/"tracking_comparison.json",dict(fullframe_observed=int(np.isfinite(baseline[:,0]).sum()),
        merged_observed=int(np.isfinite(xy[:,0]).sum()),roi_observed=int(sum(s=="roi_tracknet" for s in sources)),
        rejected_isolated_frames=rejected,all_candidates="tracknet_roi_candidates.json"))
    # Review all model contact windows including same-side pairs and low confidence.
    events=read_csv(run/"hitnet_automatic"/"hits.csv")
    cap=cv2.VideoCapture(str(args.source))
    for page in range((len(events)+3)//4):
        canvas=np.zeros((4*240,6*400,3),np.uint8)
        for j,e in enumerate(events[page*4:page*4+4]):
            cf=int(e["frame_id"])
            for col,offset in enumerate([-12,-9,-6,-3,0,3]):
                f=cf+offset;cap.set(cv2.CAP_PROP_POS_FRAMES,f);ok,img=cap.read()
                if not ok:continue
                if np.isfinite(xy[f]).all():
                    p=tuple(np.rint(xy[f]).astype(int));cv2.circle(img,p,17,(0,255,255),4)
                img=cv2.resize(img,(400,238))
                cv2.putText(img,f"f={f} {e['player_id']} peak {cf}",(6,22),cv2.FONT_HERSHEY_SIMPLEX,.55,(255,255,255),1)
                canvas[j*240:j*240+238,col*400:(col+1)*400]=img
        cv2.imwrite(str(run/f"contact_review_{page}.jpg"),canvas)
    cap.release()
    print(json.dumps(json.loads((run/"tracking_comparison.json").read_text())),flush=True)


def player_evidence(args,cam):
    out={}
    for r in read_csv(args.cache/"annotations"/"player_tracks.csv"):
        f=int(r["frame_id"]); role=r["player_id"]
        try:
            p=cam.point_at_height(np.array([float(r["ground_image_x"]),float(r["ground_image_y"])]),0)
            wrists=[np.array([float(k["x"]),float(k["y"])]) for k in json.loads(r["pose_keypoints_json"] or "[]")
                if k.get("name") in ("left_wrist","right_wrist") and float(k.get("confidence",0))>.3]
            out[f,role]=(p[:2],wrists)
        except (ValueError,KeyError,TypeError):continue
    return out

def contact_stage(args):
    run=args.run;cam=load_camera(run);rows=read_csv(run/("observations_automatic.csv" if (run/"observations_automatic.csv").exists() else "observations.csv"))
    xy=np.array([[float(r["x"]),float(r["y"])] if r["x"] else [np.nan,np.nan] for r in rows])
    evidence=player_evidence(args,cam);events=[];pts=np.load(run/"source_pts.npy")
    for e in read_csv(run/"hitnet_automatic"/"hits.csv"):
        c=int(e["frame_id"]);role=e["player_id"];candidates=[]
        lo,hi=max(0,c-12),min(len(rows)-1,c+4)
        for f in range(lo,hi+1):
            ids=np.arange(max(0,c-15),min(len(rows),c+12));good=np.isfinite(xy[ids]).all(1)
            ids=ids[good]
            if np.sum(ids<f)<4 or np.sum(ids>f)<4:continue
            t=pts[ids]-pts[f]
            neg=np.minimum(t,0);pos=np.maximum(t,0)
            mat=np.stack([np.ones(len(t)),neg,neg*neg,pos,pos*pos],axis=1)
            coef=np.linalg.lstsq(mat,xy[ids],rcond=None)[0]
            for _ in range(3):
                err=np.linalg.norm(mat@coef-xy[ids],axis=1)
                w=np.sqrt(np.minimum(1,25/np.maximum(err,.01)))
                coef=np.linalg.lstsq(mat*w[:,None],xy[ids]*w[:,None],rcond=None)[0]
            error=float(np.mean(np.minimum(np.linalg.norm(mat@coef-xy[ids],axis=1),80)**2))
            # Racket proximity is supporting evidence, with a generous racket reach.
            wrist_penalty=0
            if np.isfinite(xy[f]).all() and (f,role) in evidence and evidence[f,role][1]:
                d=min(np.linalg.norm(xy[f]-w) for w in evidence[f,role][1])
                wrist_penalty=(max(0,d-110)/5)**2
            score=error+wrist_penalty+((f-c)/5)**2
            candidates.append((score,f))
        chosen=min(candidates)[1] if candidates else c
        events.append(dict(candidate_frame=c,refined_frame=chosen,player_id=role,
            confidence=float(e["confidence"]),search_window=[lo,hi],time_uncertainty_frames=2,
            contact_source="hitnet_plus_piecewise_image_motion",manual=False))
    dump(run/"contact_events_automatic.json",events)
    overrides=run/"manual_overrides.json"
    if overrides.exists():
        corrections=json.loads(overrides.read_text())
        for e in events:
            key=str(e["candidate_frame"])
            if key in corrections.get("contacts",{}):
                e["refined_frame"]=corrections["contacts"][key]["frame"]
                e["contact_source"]="codeagent_manual_frame_review";e["manual"]=True
                e["manual_note"]=corrections["contacts"][key]["note"]
        events=[e for e in events if e["candidate_frame"] not in corrections.get("delete_candidates",[])]
        events+=corrections.get("add_contacts",[])
    events=sorted(events,key=lambda e:e["refined_frame"])
    pts=np.load(run/"source_pts.npy")
    for i,e in enumerate(events):
        e.update(shot_id=i+1,candidate_pts_s=float(pts[e["candidate_frame"]]),refined_pts_s=float(pts[e["refined_frame"]]))
    dump(run/"contact_events.json",events)
    print([(e["candidate_frame"],e["refined_frame"],e["player_id"]) for e in events],flush=True)

def fit_segment(cam,frames,pixels,confidence,pts,contact,next_contact,shooter=None,receiver=None,k_shared=.12,sensitivity=True):
    result=dict(status="not_eligible",initial_speed_kmh=None,reason="",method="metric_camera_quadratic_drag_v2",
        contact_frame=int(contact),observed_frames=len(frames),available_frame=int(frames[-1]) if len(frames) else None)
    frames=np.asarray(frames,dtype=int);pixels=np.asarray(pixels,float);pts=np.asarray(pts,float)
    if pts.ndim!=1 or not np.isfinite(pts).all() or np.any(np.diff(pts)<=0):
        result["reason"]="invalid_source_pts";return result
    if pixels.shape!=(len(frames),2) or not np.isfinite(pixels).all() or not np.isfinite(confidence).all():
        result["reason"]="invalid_observations";return result
    if len(frames) and (np.any(np.diff(frames)<=0) or frames[0]<=contact or frames[-1]>=next_contact or next_contact>=len(pts)):
        result["reason"]="invalid_source_frame_interval";return result
    if len(frames)<6:result["reason"]="insufficient_observed_frames";return result
    
    if np.max(np.diff(frames))>10:result["reason"]="long_observation_gap";return result
    t0=pts[contact];times=pts[frames]-t0;duration=times[-1]
    if duration<.17 or duration>3:result["reason"]="flight_duration_out_of_range";return result
    if np.linalg.norm(np.ptp(pixels,axis=0))<35:result["reason"]="insufficient_image_motion";return result
    weights=np.sqrt(np.clip(confidence,.15,1))
    lower=np.array([-2,-3,.15,-180,-180,-180,.025,-.015])
    upper=np.array([8.1,16.4,12.,180,180,180,.35,.015])
    def residual(p,obs=pixels,ts=times,k0=k_shared):
        flight=integrate_flight(p[:7],ts-p[7])
        errors=((cam.project(flight[:,:3])-obs)*weights[:,None]/4).ravel()
        priors=[(p[6]-k0)/.055,(p[2]-1.8)/1.4,p[7]/.012]
        if shooter is not None:priors.extend((p[:2]-shooter)/1.1)
        if receiver is not None:
            endpoint=integrate_flight(p[:7],np.array([pts[next_contact]-t0-p[7]]))[0]
            priors.extend((endpoint[:2]-receiver)/1.8)
        # Penalize below-floor trajectories without forcing an unknown landing.
        priors.extend(np.minimum(flight[:,2],0)*15)
        return np.r_[errors,priors]
    candidates=[];attempts=[];result["optimization_attempts"]=attempts
    for height in [.8,1.8,3.0,3.9,6.,9.]:
        try:
            start=cam.point_at_height(pixels[0],height)
            end=None
            for end_height in [max(.4,height*.8),4.5,8.0,12.0]:
                try:
                    end=cam.point_at_height(pixels[-1],end_height)
                    break
                except ValueError:pass
            if end is None:continue
        except ValueError as exc:
            attempts.append(dict(initial_height=height,stage="ray_initialization",reason=str(exc)));continue
        vel=(end-start)/duration;vel[2]+=9.81*duration/2
        initial=np.clip(np.r_[start,vel*1.5,k_shared,0],lower+1e-5,upper-1e-5)
        opt=least_squares(residual,initial,bounds=(lower,upper),loss="soft_l1",f_scale=2,x_scale="jac",max_nfev=180)
        flight=integrate_flight(opt.x[:7],times-opt.x[7])
        err=np.linalg.norm(cam.project(flight[:,:3])-pixels,axis=1)
        inliers=err<15
        attempts.append(dict(initial_height=height,initial=initial.tolist(),solver_status=int(opt.status),solver_message=opt.message,nfev=int(opt.nfev),state=opt.x.tolist(),errors_px=err.tolist(),inliers=int(inliers.sum()),min_height=float(flight[:,2].min()),max_height=float(flight[:,2].max()),min_camera_depth=float((flight[:,:3]@cam.rotation.T+cam.translation)[:,2].min()),bound_parameters=np.where(np.minimum(opt.x-lower,upper-opt.x)/(upper-lower)<.002)[0].tolist()))
        if inliers.sum()>=6 and np.min(flight[:,2])>-.08 and np.all((flight[:,:3]@cam.rotation.T+cam.translation)[:,2]>0):
            candidates.append((float(np.mean(np.minimum(err,30)**2)),opt,err))
    if not candidates:result["reason"]="no_physical_fit";return result
    best_score,best,errors=min(candidates,key=lambda v:v[0]);p=best.x
    inlier=errors<15
    rmse=float(np.sqrt(np.mean(errors[inlier]**2)))
    result.update(fit_rmse_px=rmse,inlier_frames=int(inlier.sum()),outlier_frames=frames[~inlier].tolist(),
        drag_per_m=float(p[6]),contact_offset_s=float(p[7]),contact_height_m=float(p[2]),
        first_observation_gap_s=float(times[0]-p[7]),flight_duration_s=float(duration))
    result.update(diagnostic_state=p[:7].tolist(),diagnostic_errors_px=errors.tolist(),diagnostic_observation_frames=frames.tolist())
    if rmse>8 or np.mean(inlier)<.75:result["reason"]="trajectory_reprojection_error_high";return result
    if np.any(np.minimum(p[:7]-lower[:7],upper[:7]-p[:7])/(upper[:7]-lower[:7])<.002):
        result["reason"]="fit_at_physical_bound";return result
    speed=float(np.linalg.norm(p[3:6])*3.6)
    variants=[float(np.linalg.norm(v[1].x[3:6])*3.6) for v in candidates if v[0]<best_score+4]
    if sensitivity:
        for dt,dk in [(-1/30,0),(1/30,0),(0,-.04),(0,.04)]:
            ts=times-dt
            # Preserve observation timestamps and shift the candidate contact,
            # dropping points that would precede that alternate contact.
            if ts[0]<=.016:continue
            opt=least_squares(lambda q:residual(q,ts=ts,k0=k_shared+dk),p,bounds=(lower,upper),loss="soft_l1",f_scale=2,x_scale="jac",max_nfev=70)
            fl=integrate_flight(opt.x[:7],ts-opt.x[7]);err=np.linalg.norm(cam.project(fl[:,:3])-pixels,axis=1)
            good=err<15
            physical=np.all(np.minimum(opt.x[:7]-lower[:7],upper[:7]-opt.x[:7])/(upper[:7]-lower[:7])>.002)
            if good.sum()>=6 and good.mean()>=.75 and np.sqrt(np.mean(err[good]**2))<min(8,rmse+1) and np.min(fl[:,2])>=0 and physical:
                variants.append(float(np.linalg.norm(opt.x[3:6])*3.6))
    low,high=min(variants+[speed]),max(variants+[speed])
    speed_sensitive=(high-low)/max(speed,1)>.6
    result["qualification"]="approximate_preview_only_minimum_six_independent_source_observations"
    result["speed_definition"]="3.6 * norm(v(contact+)); not flight mean"
    allf=np.arange(int(frames[0]),int(frames[-1])+1)
    allowed=np.zeros(len(allf),bool)
    for a,b in zip(frames[:-1],frames[1:]):
        if b-a<=6:allowed|=(allf>=a)&(allf<=b)
    allowed|=np.isin(allf,frames);allf=allf[allowed]
    alltimes=pts[allf]-t0-p[7]
    positive=alltimes>=0;allf=allf[positive];alltimes=alltimes[positive]
    flight=integrate_flight(p[:7],alltimes)
    if np.min(flight[:,2])<-.2:result["reason"]="trajectory_below_floor_before_next_contact";return result
    if np.max(flight[:,2])>15:result["reason"]="trajectory_height_not_physical";return result
    ys=flight[:,1]-6.7
    crossings=np.where(ys[:-1]*ys[1:]<0)[0]
    if any(min(flight[i,2],flight[i+1,2])<1.4 for i in crossings):
        result["reason"]="trajectory_crosses_below_net";return result
    early_lo=max(0,times[0]-p[7]);early_hi=min(duration,.2)
    early=integrate_flight(p[:7],np.linspace(early_lo,early_hi,8)) if early_hi>early_lo else None
    result.update(status="preview_estimate",reason="unvalidated_monocular_depth_sensitive",initial_speed_kmh=None if speed_sensitive or frames[0]-contact>3 else speed,
        speed_reason="timing_depth_sensitive" if speed_sensitive else ("early_flight_missing" if frames[0]-contact>3 else "approximate"),
        sensitivity_low_kmh=low,sensitivity_high_kmh=high,early_window_mean_speed_kmh=float(np.mean(np.linalg.norm(early[:,3:6],axis=1))*3.6) if early is not None else None,
        early_window_s=[float(max(0,times[0]-p[7])),float(min(duration,.2))],
        state=p[:7].tolist(),frames=allf.tolist(),trajectory=flight.tolist(),
        contact_extrapolation_s=float(times[0]-p[7]),uncertainty_kind="parameter_timing_sensitivity_not_calibrated_confidence_interval")
    return result

def fit_stage(args):
    from concurrent.futures import ProcessPoolExecutor
    run=args.run;cam=load_camera(run)
    automatic=getattr(args,"automatic",False);prefix="automatic_" if automatic else ""
    obs=read_csv(run/("observations_automatic.csv" if automatic else "observations.csv"));pts=np.load(run/"source_pts.npy")
    xy=np.array([[float(r["x"]),float(r["y"])] if r["x"] else [np.nan,np.nan] for r in obs])
    conf=np.array([float(r["confidence"]) for r in obs]);events=json.loads((run/("contact_events_automatic.json" if automatic else "contact_events.json")).read_text())
    evidence=player_evidence(args,cam);jobs=[];meta=[]
    for i,e in enumerate(events):
        e.setdefault("shot_id",i+1);e.setdefault("refined_pts_s",float(pts[e["refined_frame"]]))
        c=e["refined_frame"];end=events[i+1]["refined_frame"] if i+1<len(events) else min(c+45,len(pts)-1)
        # No inference across a long loss. Leave a diagnostic failure for it.
        frames=np.arange(c+1,min(max(c+1,end-2),c+37));frames=frames[np.isfinite(xy[frames]).all(1)]
        full_end=end
        if len(frames)>1:
            gaps=np.where(np.diff(frames)>5)[0]
            if len(gaps):frames=frames[:gaps[0]+1]
            # Only reconstruct the observed outgoing window. Never draw a
            # complete flight through a long loss as if it were tracked.
            end=min(full_end,int(frames[-1])+1)
        shooter=evidence.get((c,e["player_id"]),(None,[]))[0]
        nxt=events[i+1] if i+1<len(events) else None
        receiver=evidence.get((end,nxt["player_id"]),(None,[]))[0] if nxt and end==full_end else None
        jobs.append((cam,frames,xy[frames],conf[frames],pts,c,end,shooter,receiver,.12,True));meta.append(e)
    results=[];tr=[]
    with ProcessPoolExecutor(max_workers=4) as pool:
        futures=[pool.submit(fit_segment,*job) for job in jobs]
        for e,future in zip(meta,futures):
            r=future.result();r.update(shot_id=e["shot_id"],contact_source=e["contact_source"],manual=e["manual"],candidate_contact_frame=e["candidate_frame"],contact_pts_s=e["refined_pts_s"])
            manual_inputs=[]
            if e["manual"]:manual_inputs.append("contact")
            next_event=meta[e["shot_id"]] if e["shot_id"]<len(meta) else None
            if next_event and next_event["manual"]:manual_inputs.append("next_contact_window_boundary")
            if any(obs[f]["source"]=="codeagent_reviewed_source_blob" for f in r.get("diagnostic_observation_frames",[])):
                manual_inputs.append("reviewed_ball_centroids")
            r.update(manual_calibration=True,manual_inputs=manual_inputs,manual=bool(manual_inputs))
            if "trajectory" in r:
                for f,state in zip(r["frames"],r["trajectory"]):
                    tr.append(dict(shot_id=e["shot_id"],source_frame=f,pts_s=float(pts[f]),x=state[0],y=state[1],z=state[2],
                        vx=state[3],vy=state[4],vz=state[5],instantaneous_speed_kmh=float(np.linalg.norm(state[3:6])*3.6),
                        evidence="model_predicted",observation_available=bool(np.isfinite(xy[f]).all())))
            results.append(r);print(e["shot_id"],e["refined_frame"],r["reason"],r["initial_speed_kmh"],flush=True)
    dump(run/(prefix+"shot_speeds.json"),results)
    dump(run/(prefix+"preview_estimates.json"),[r for r in results if r["status"]=="preview_estimate"])
    write_csv(run/(prefix+"trajectory3d.csv"),tr)
    flat=[{k:v for k,v in r.items() if k not in ("trajectory","frames","state","outlier_frames","early_window_s","diagnostic_state","diagnostic_errors_px","diagnostic_observation_frames")} for r in results]
    keys=sorted(set().union(*(r.keys() for r in flat)))
    write_csv(run/(prefix+"shot_speeds.csv"),[{k:r.get(k) for k in keys} for r in flat])


def view_project(points,width,height,azimuth=-.85,elevation=.55):
    target=np.array([3.05,6.7,1.0])
    eye=target+np.array([np.sin(azimuth)*23,-np.cos(azimuth)*23,23*np.sin(elevation)])
    forward=(target-eye);forward/=np.linalg.norm(forward)
    right=np.cross(forward,[0,0,1]);right/=np.linalg.norm(right);up=np.cross(right,forward)
    p=np.asarray(points)-eye;z=p@forward
    return np.column_stack([width/2+(p@right)*width*1.65/z,height*.52-(p@up)*width*1.65/z])
def card3d(width,height,trajectory=None,current=None,frames=None):
    im=np.full((height,width,3),(26,23,20),np.uint8)
    def project(a): return np.rint(view_project(a,width,height)).astype(int)
    ground=project(np.array([[0,0,0],[6.1,0,0],[6.1,13.4,0],[0,13.4,0]]))
    cv2.fillConvexPoly(im,ground,(83,91,33),cv2.LINE_AA)
    for _,ends in court_lines():
        p=project(ends);cv2.line(im,tuple(p[0]),tuple(p[1]),(207,222,203),2,cv2.LINE_AA)
    for z in np.linspace(0,1.55,7):
        p=project([[0,6.7,z],[6.1,6.7,z]]);cv2.line(im,tuple(p[0]),tuple(p[1]),(110,125,120),1,cv2.LINE_AA)
    for x in np.linspace(0,6.1,17):
        p=project([[x,6.7,0],[x,6.7,1.55]]);cv2.line(im,tuple(p[0]),tuple(p[1]),(110,125,120),1)
    for x in [0,6.1]:
        p=project([[x,6.7,0],[x,6.7,1.55]]);cv2.line(im,tuple(p[0]),tuple(p[1]),(240,240,240),3)
    for z in range(0,7):
        q=project([[-.5,6.7,z],[-.2,6.7,z]])
        cv2.line(im,tuple(q[0]),tuple(q[1]),(160,180,180),1)
        cv2.putText(im,f"{z}m",tuple(q[0]+[-25,0]),0,.4,(210,220,220),1)
    q=project([[-.3,6.7,0],[-.3,6.7,6]]);cv2.line(im,tuple(q[0]),tuple(q[1]),(120,140,140),1)
    if trajectory is not None and len(trajectory)>1:
        q=project(np.array(trajectory)[:,:3])
        blocks=np.split(q,np.where(np.diff(frames)>1)[0]+1) if frames is not None else [q]
        for block in blocks:
            if len(block)>1:cv2.polylines(im,[block],False,(75,245,110),4,cv2.LINE_AA)
    if current is not None:
        q=project([current[:3],np.r_[current[:2],0]])
        cv2.line(im,tuple(q[0]),tuple(q[1]),(130,160,140),1,cv2.LINE_AA)
        cv2.circle(im,tuple(q[0]),9,(100,255,170),-1,cv2.LINE_AA)
        cv2.circle(im,tuple(q[0]),11,(240,255,240),2,cv2.LINE_AA)
    return im

def replay_state(shots, pts, media_time):
    """Media zero is first decoded frame. Sparse support never invents a current ball."""
    f=max(0,min(len(pts)-1,int(np.searchsorted(pts-pts[0],media_time+1e-7,side="right")-1)))
    active=next((s for s in reversed(shots) if s["contact_frame"]<=f),None)
    frames=active.get("frames",[]) if active else []
    index=int(np.searchsorted(frames,f,side="right")-1)
    current=index if index>=0 and frames[index]==f else None
    return f,active,max(0,index+1),current

def render_stage(args):
    run=args.run;cam=load_camera(run);pts=np.load(run/"source_pts.npy")
    Hs=np.load(run/"image_transforms.npy");basecam=cam
    shots=json.loads((run/"shot_speeds.json").read_text());obs=read_csv(run/"observations.csv")
    byframe={}
    for s in shots:
        for f,state in zip(s.get("frames",[]),s.get("trajectory",[])):byframe[f]=(s,state)
    cap=cv2.VideoCapture(str(args.source));fps=float(cap.get(cv2.CAP_PROP_FPS));w,h=2560,1440
    ffmpeg="/home/dell/anaconda3/bin/ffmpeg"
    preview=getattr(args,"preview_only",False)
    output=run/("side_view_3d_preview_v3.mp4" if preview else "side_view_3d_shot_speed_v3.mp4")
    proc=subprocess.Popen([ffmpeg,"-y","-v","error","-f","rawvideo","-pix_fmt","bgr24","-s",f"{w}x{h}","-r",str(fps),"-i","-","-an","-c:v","libx264","-preset","fast","-crf","20","-pix_fmt","yuv420p","-movflags","+faststart",str(output)],stdin=subprocess.PIPE)
    # Actual source PTS are used for reconstruction; the source has uniform PTS.
    if np.ptp(np.diff(pts))>1e-4:raise ValueError("vfr_render_requires_explicit_frame_pts")
    active=None;still=card3d(600,740);count=0
    frame_ids=list(range(278,550)) if preview else list(range(len(pts)))
    previous=-2
    for f in frame_ids:
        if f!=previous+1:cap.set(cv2.CAP_PROP_POS_FRAMES,f)
        ok,im=cap.read();previous=f
        cam=MetricCamera(Hs[f]@basecam.matrix,basecam.rotation,basecam.translation,basecam.rmse_px,basecam.method)
        if not ok:raise ValueError("render_decode_missing")
        _,active,upto,current_index=replay_state(shots,pts,float(pts[f]-pts[0]))
        # Thin complete court overlay, without covering the actual ball.
        for _,ends in court_lines():
            p=np.rint(cam.project(np.array(ends))).astype(int)
            cv2.line(im,tuple(p[0]),tuple(p[1]),(180,220,180),2,cv2.LINE_AA)
        r=obs[f]
        if r["x"]:
            p=(round(float(r["x"])),round(float(r["y"])))
            cv2.circle(im,p,10,(0,230,255),2,cv2.LINE_AA)
        item=byframe.get(f)
        if item is not None:
            shot,state=item
            upto=shot["frames"].index(f)+1
            proj=np.rint(cam.project(np.array(shot["trajectory"][:upto])[:,:3])).astype(int)
            for block in np.split(proj,np.where(np.diff(shot["frames"][:upto])>1)[0]+1):
                if len(block)>1:cv2.polylines(im,[block],False,(80,245,100),3,cv2.LINE_AA)
            q=np.rint(cam.project(np.array(state[:3])[None])[0]).astype(int)
            cv2.drawMarker(im,tuple(q),(80,245,100),cv2.MARKER_CROSS,18,2)
            card=card3d(600,740,shot["trajectory"][:upto],state,shot["frames"][:upto])
        elif active and active.get("trajectory"):
            card=card3d(600,740,active["trajectory"],None,active["frames"])
        else:card=still.copy()
        canvas=np.full((h,w,3),(15,17,21),np.uint8)
        canvas[150:1292,:1920]=cv2.resize(im,(1920,1142))
        canvas[55:795,1940:2540]=card
        cv2.putText(canvas,"OFFLINE 3D REPLAY",(45,72),0,1.15,(220,230,235),2,cv2.LINE_AA)
        cv2.putText(canvas,f"SOURCE FRAME {f:04d}    {pts[f]-pts[0]:05.2f} s",(45,1370),0,.95,(190,200,210),2)
        cv2.putText(canvas,"SHOT SPEED",(1980,880),0,1.3,(200,220,215),3,cv2.LINE_AA)
        speed=active.get("initial_speed_kmh") if active else None
        # Unicode approximation/dash rendered with a real font, not OpenCV '?'.
        from PIL import Image,ImageDraw,ImageFont
        pil=Image.fromarray(cv2.cvtColor(canvas,cv2.COLOR_BGR2RGB));draw=ImageDraw.Draw(pil)
        font=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",94)
        draw.text((1980,910),f"≈ {speed:.0f}" if speed is not None else "—",font=font,fill=(120,255,165))
        draw.text((2010,1035),"km/h",font=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",36),fill=(220,230,230))
        canvas=cv2.cvtColor(np.array(pil),cv2.COLOR_RGB2BGR)
        cv2.putText(canvas,"Approximate path / speed",(1980,1140),0,.75,(160,175,185),2)
        cv2.putText(canvas,"Green: 3D reconstruction",(1970,1220),0,.64,(100,240,130),1)
        cv2.putText(canvas,"Yellow: image observation",(1970,1255),0,.64,(0,230,255),1)
        if active:cv2.putText(canvas,f"SHOT {active['shot_id']:02d}",(1980,1320),0,.85,(220,225,230),2)
        proc.stdin.write(canvas.tobytes());count+=1
        if f in [310,320,350,380,410,500,580]:cv2.imwrite(str(run/f"render_check_{f:04d}.jpg"),canvas)
        if f%200==0:print("render",f,flush=True)
    cap.release();proc.stdin.close()
    if proc.wait()!=0:raise RuntimeError("ffmpeg_failed")
    dump(run/("preview_render_manifest.json" if preview else "render_manifest.json"),dict(frames=count,source_intervals=[[278,550]] if preview else [[0,count]],fps=fps,offline=True,output=output.name,render_source="shot_speeds.json / actual XYZ",source_sha256=sha(args.source)))
    print("render complete",count,flush=True)


def refine_image_stage(args):
    """Localize actual source-frame bright blobs, supported by network peaks.

    This is an observation refinement, not extrapolation. Raw candidates and
    rejected alternatives remain available. Static arena lights are excluded
    by temporal background contrast.
    """
    run=args.run
    raw_path=run/"observations_before_image_refinement.csv"
    old=read_csv(raw_path if raw_path.exists() else run/"observations.csv")
    write_csv(raw_path,old)
    past=json.loads((run/"tracknet_roi_candidates.json").read_text())
    future=json.loads((run/"tracknet_roi_future_candidates.json").read_text())
    cap=cv2.VideoCapture(str(args.source));samples=[]
    for f in range(0,len(old),25):
        cap.set(1,f);ok,img=cap.read()
        if ok:samples.append(cv2.cvtColor(img,cv2.COLOR_BGR2GRAY))
    background=np.median(np.stack(samples),axis=0).astype(np.uint8)
    cap.set(1,0);rows=[];raw=[];thumbnails=[];repeat=[]
    for f in range(len(old)):
        ok,im=cap.read()
        if not ok:raise ValueError("refinement_decode_missing")
        small=cv2.resize(im,(285,169))
        if thumbnails:repeat.append(float(np.mean(np.abs(small.astype(float)-thumbnails[-1].astype(float)))))
        thumbnails.append(small)
        hsv=cv2.cvtColor(im,cv2.COLOR_BGR2HSV);gray=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
        mask=((hsv[:,:,1]<110)&(hsv[:,:,2]>175)&(gray.astype(float)-background>30)).astype(np.uint8)
        mask[:30]=0;mask[1350:]=0;mask[:,:600]=0;mask[:,2800:]=0
        n,labels,stats,centers=cv2.connectedComponentsWithStats(mask)
        candidates=[]
        peaks=past[f]["peaks"]+future[f]["peaks"]
        for stat,center in zip(stats[1:],centers[1:]):
            x,y,ww,hh,area=stat
            if not(8<=area<=1600 and 3<=ww<=90 and 2<=hh<=65):continue
            best=None
            for p in peaks:
                dist=float(np.linalg.norm(center-[p["x"],p["y"]]))
                if dist>48:continue
                score=dist/13-np.log(max(p["confidence"],.01))
                if best is None or score<best:best=score
            if best is not None:candidates.append(dict(x=float(center[0]),y=float(center[1]),score=best,area=int(area)))
        candidates.sort(key=lambda c:c["score"])
        r=old[f].copy()
        if candidates and candidates[0]["score"]<4.2:
            p=candidates[0];r.update(x=p["x"],y=p["y"],confidence=max(.2,float(r["confidence"])),
                evidence="observed",source="tracknet_supported_source_blob")
        else:r.update(x="",y="",confidence=0,evidence="missing",source="no_source_blob_support")
        rows.append(r);raw.append(dict(source_frame=f,candidates=candidates))
    cap.release()
    # Duplicate images carry no new measurement. Keep the last source frame in
    # each detected repeat group; retain the original PTS, never multiply speed.
    duplicate=[]
    for f,delta in enumerate(repeat):
        if delta<.12:
            rows[f].update(x="",y="",confidence=0,evidence="missing",source="duplicate_source_image")
            duplicate.append(f)
    redundant=[]
    for i in range(len(rows)-1):
        a,b=rows[i:i+2]
        if a["x"] and b["x"] and np.linalg.norm(np.array([float(a["x"]),float(a["y"])])-np.array([float(b["x"]),float(b["y"])]))<2:
            a.update(x="",y="",confidence=0,evidence="missing",source="redundant_source_blob")
            redundant.append(i)
    boxes={}
    for a in read_csv(args.cache/"annotations"/"player_tracks.csv"):
        try:boxes.setdefault(int(a["frame_id"]),[]).append([float(a[k]) for k in ["bbox_x1","bbox_y1","bbox_x2","bbox_y2"]])
        except ValueError:pass
    ambiguous=[]
    for i,a in enumerate(rows):
        if not a["x"]:continue
        x,y=float(a["x"]),float(a["y"])
        if any(b[0]<x<b[2] and b[1]+20<y<b[3] for b in boxes.get(i,[])):
            a.update(x="",y="",confidence=0,evidence="missing",source="ambiguous_inside_player_body")
            ambiguous.append(i)
    write_csv(run/"observations_automatic.csv",rows)
    overrides=run/"manual_overrides.json"
    if overrides.exists():
        manual=json.loads(overrides.read_text()).get("ball_points",{})
        for key,p in manual.items():
            rows[int(key)].update(x=p["x"],y=p["y"],confidence=.8,evidence="observed",source="codeagent_reviewed_source_blob")
    dump(run/"observation_filters.json",dict(redundant_frames=redundant,body_ambiguous_frames=ambiguous,
        policy="retain source PTS, remove redundant or ambiguous measurements; no speed scaling"))
    write_csv(run/"observations.csv",rows)
    dump(run/"source_blob_candidates.json",raw)
    dump(run/"source_content_timing.json",dict(duplicate_previous_frames=duplicate,
        duplicate_threshold_mean_rgb=.12,adjacent_mean_differences=repeat,
        speed_timebase="original PTS; no inferred slow-motion correction",
        kept="last frame of each near-identical source-image group"))
    print("image-refined observations",sum(bool(r["x"]) for r in rows),"duplicates",len(duplicate),flush=True)


def html_stage(args):
    run=args.run;pts=np.load(run/"source_pts.npy");shots=json.loads((run/"shot_speeds.json").read_text())
    obs=read_csv(run/"observations.csv");cam=load_camera(run)
    data=dict(fps=30,pts=(pts-pts[0]).tolist(),shots=shots,lines=[v for _,v in court_lines()],
        observations=[[float(r["x"]),float(r["y"])] if r["x"] else None for r in obs],
        image_transforms=np.load(run/"image_transforms.npy").tolist(),K=cam.matrix.tolist(),R=cam.rotation.tolist(),t=cam.translation.tolist())
    html=r"""<!doctype html><html lang="zh"><meta charset="utf-8"><title>侧面 3D 同步回放</title>
<style>*{box-sizing:border-box}body{background:#10151c;color:#e7f1ed;font:16px system-ui;margin:22px}h1{font-size:24px}.grid{display:grid;grid-template-columns:minmax(480px,1.5fr) minmax(420px,1fr);gap:18px}.video{position:relative}video{width:100%;display:block}.video canvas{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}#court{width:100%;height:560px;background:#191f27;touch-action:none;cursor:grab}button,select{background:#293744;color:white;border:1px solid #5a6a71;border-radius:6px;padding:10px;margin:5px}#speed{font-size:54px;color:#83ffad}.muted{color:#a4b6be}label{margin-right:15px}pre{white-space:pre-wrap;font:14px system-ui}@media(max-width:1000px){.grid{grid-template-columns:1fr}}</style>
<h1>侧面 3D · 离线重建回放</h1><p class="muted">拖动三维球场可旋转 360°，滚轮缩放。单目估计；≈ 表示深度敏感的近似值，无可用解显示 —。</p>
<div class="grid"><div><div class="video"><video id="v" src="side_view_source.mp4" controls preload="metadata"></video><canvas id="overlay"></canvas></div>
<div><button id="prev">上一拍</button><button id="back">◀ 逐帧</button><button id="play">播放 / 暂停</button><button id="step">逐帧 ▶</button><button id="next">下一拍</button>
<select id="rate"><option value=".25">0.25×</option><option value=".5">0.5×</option><option value="1" selected>1×</option></select></div>
<label><input id="raw" type="checkbox" checked>黄色原始观测</label><label><input id="model" type="checkbox" checked>绿色模型投影</label><label><input id="all" type="checkbox">完整本拍离线轨迹（取消：截至播放时刻）</label><p id="frame"></p><select id="shot"></select><pre id="details"></pre></div>
<div><canvas id="court" width="900" height="800"></canvas><button id="reset">重置视角</button><div>SHOT SPEED</div><div id="speed">—</div><div class="muted">km/h · 每拍击球后初速度</div></div></div>
<script>const D=__DATA__;
const v=document.getElementById('v'),can=document.getElementById('court'),ctx=can.getContext('2d'),ov=document.getElementById('overlay'),oc=ov.getContext('2d');
let currentFrame=0;function floorIndex(a,t){let lo=0,hi=a.length;while(lo<hi){let m=(lo+hi)>>1;if(a[m]<=t+1e-7)lo=m+1;else hi=m}return lo-1}function mediaFrame(){return Math.max(0,floorIndex(D.pts,v.currentTime))}
let az=-.85,el=.55,zoom=1,drag=null,last=-1; const $=id=>document.getElementById(id);
const sub=(a,b)=>a.map((x,i)=>x-b[i]),dot=(a,b)=>a.reduce((s,x,i)=>s+x*b[i],0),cross=(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]],norm=a=>{let n=Math.hypot(...a);return a.map(x=>x/n)};
function project(p){let target=[3.05,6.7,1],eye=[target[0]+Math.sin(az)*23/zoom,target[1]-Math.cos(az)*23/zoom,target[2]+23*Math.sin(el)/zoom],fw=norm(sub(target,eye)),right=norm(cross(fw,[0,0,1])),up=cross(right,fw),q=sub(p,eye),z=dot(q,fw);return [450+dot(q,right)*1400/z,410-dot(q,up)*1400/z]}
function line(a,b,color,width=2){a=project(a);b=project(b);ctx.beginPath();ctx.moveTo(...a);ctx.lineTo(...b);ctx.strokeStyle=color;ctx.lineWidth=width;ctx.stroke()}
function imageProject(p){let q=D.R.map((r,i)=>dot(r,p)+D.t[i]);let z=D.K.map(r=>dot(r,q));let a=[z[0]/z[2],z[1]/z[2],1],h=D.image_transforms[currentFrame].map(r=>dot(r,a));return[h[0]/h[2],h[1]/h[2]]}
function draw(){let f=mediaFrame(),s=null;currentFrame=f;for(let x of D.shots)if(x.contact_frame<=f)s=x;
ctx.clearRect(0,0,900,800);let corners=[[0,0,0],[6.1,0,0],[6.1,13.4,0],[0,13.4,0]].map(project);ctx.beginPath();corners.forEach((p,i)=>i?ctx.lineTo(...p):ctx.moveTo(...p));ctx.closePath();ctx.fillStyle='#295749';ctx.fill();
for(let z=0;z<=6;z++){line([-.4,6.7,z],[-.1,6.7,z],'#93a6af',1);let q=project([-.6,6.7,z]);ctx.fillStyle='#dce7ea';ctx.fillText(z+' m',...q)}line([-.2,6.7,0],[-.2,6.7,6],'#93a6af',1);D.lines.forEach(l=>line(l[0],l[1],'#dbe9df'));for(let z=0;z<=1.55;z+=.2)line([0,6.7,z],[6.1,6.7,z],'#839a99',1);for(let x=0;x<=6.1;x+=.4)line([x,6.7,0],[x,6.7,1.55],'#839a99',1);[0,6.1].forEach(x=>line([x,6.7,0],[x,6.7,1.55],'white',3));
let index=s&&s.frames?floorIndex(s.frames,f):-1,trajectory=s&&s.trajectory?s.trajectory:[],limit=$('all').checked?trajectory.length:Math.max(0,index+1);
if($('model').checked){for(let i=1;i<limit;i++)if(s.frames[i]-s.frames[i-1]===1)line(trajectory[i-1].slice(0,3),trajectory[i].slice(0,3),'#65f395',4);if(index>=0&&s.frames[index]===f){let p=trajectory[index].slice(0,3),q=project(p);line(p,[p[0],p[1],0],'#7dba95',1);ctx.beginPath();ctx.arc(...q,8,0,2*Math.PI);ctx.fillStyle='#d5ffe0';ctx.fill()}}
ov.width=2850;ov.height=1694;oc.clearRect(0,0,2850,1694);let ob=D.observations[f];if($('raw').checked&&ob){oc.beginPath();oc.arc(...ob,13,0,Math.PI*2);oc.strokeStyle='#ffe061';oc.lineWidth=3;oc.stroke()}
if($('model').checked&&trajectory.length&&limit>0){oc.beginPath();trajectory.slice(0,limit).forEach((p,i)=>{let q=imageProject(p.slice(0,3));i&&s.frames[i]-s.frames[i-1]===1?oc.lineTo(...q):oc.moveTo(...q)});oc.strokeStyle='#65f395';oc.lineWidth=4;oc.stroke()}
window.replayDebug={frame:f,shot:s?s.shot_id:null,prefix:limit,current:index>=0&&s.frames[index]===f,trajectoryFrames:trajectory.length,speed:s?s.initial_speed_kmh:null};$('frame').textContent='源帧 '+f+' / '+(D.pts.length-1)+' · '+v.currentTime.toFixed(3)+' s';$('speed').textContent=s&&s.initial_speed_kmh!=null?'≈ '+s.initial_speed_kmh.toFixed(0):'—';
if(s){$('shot').value=s.shot_id;$('details').textContent='第 '+s.shot_id+' 拍 · 触球源帧 '+s.contact_frame+'\n'+(s.initial_speed_kmh!=null?'参数 / 时间敏感性范围 '+s.sensitivity_low_kmh.toFixed(0)+'–'+s.sensitivity_high_kmh.toFixed(0)+' km/h；并非经过真值校准的置信区间。':s.reason)+'\n来源：'+s.contact_source+' · 观测帧 '+s.observed_frames+(s.manual?' · 含人工修正':' · 自动');}
requestAnimationFrame(draw)}
D.shots.forEach(s=>{let o=document.createElement('option');o.value=s.shot_id;o.textContent='第 '+s.shot_id+' 拍 / 源帧 '+s.contact_frame;$('shot').append(o)});
function seek(f){v.pause();v.currentTime=Math.max(0,D.pts[Math.max(0,Math.min(D.pts.length-1,f))])}
$('step').onclick=()=>seek(mediaFrame()+1);$('back').onclick=()=>seek(mediaFrame()-1);$('play').onclick=()=>v.paused?v.play():v.pause();$('rate').onchange=e=>v.playbackRate=+e.target.value;
$('shot').onchange=e=>seek(D.shots.find(s=>s.shot_id==e.target.value).contact_frame);
$('next').onclick=()=>{let s=D.shots.find(s=>s.contact_frame>mediaFrame()+1);if(s)seek(s.contact_frame)};
$('prev').onclick=()=>{let a=D.shots.filter(s=>s.contact_frame<mediaFrame()-1);if(a.length)seek(a[a.length-1].contact_frame)};
can.onpointerdown=e=>{drag=[e.clientX,e.clientY];can.setPointerCapture(e.pointerId)};can.onpointermove=e=>{if(drag){az+=(e.clientX-drag[0])*.008;el=Math.max(.15,Math.min(1.4,el+(e.clientY-drag[1])*.006));drag=[e.clientX,e.clientY]}};can.onpointerup=()=>drag=null;
can.onwheel=e=>{e.preventDefault();zoom=Math.max(.65,Math.min(1.55,zoom*Math.exp(-e.deltaY*.001)))};$('reset').onclick=()=>{az=-.85;el=.55;zoom=1};document.onkeydown=e=>{if(e.target.tagName==='SELECT')return;if(e.key==='ArrowRight')$('step').click();if(e.key==='ArrowLeft')$('back').click();if(e.key===' '){e.preventDefault();$('play').click()}};draw();
</script></html>"""
    (run/"side_view_3d_replay.html").write_text(html.replace("__DATA__",json.dumps(data,ensure_ascii=False,allow_nan=False)),encoding="utf-8")
    if not (run/"side_view_source.mp4").exists():subprocess.run(["/home/dell/anaconda3/bin/ffmpeg","-y","-v","error","-i",str(args.source),"-vf","scale=1280:-2","-an","-c:v","libx264","-crf","20","-movflags","+faststart",str(run/"side_view_source.mp4")],check=True)

def main():
    from ..core.paths import RunLayout
    parser=argparse.ArgumentParser(description="Independent offline side-view 3D replay (does not alter causal demo).")
    parser.add_argument("stage",choices=["camera","track","observations","refine","contacts","fit","render","html"])
    parser.add_argument("--project-root",type=Path,default=Path(__file__).resolve().parents[3])
    parser.add_argument("--run-id",default="side3d_rework_v3")
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--cache",type=Path,required=True)
    parser.add_argument("--weights",type=Path,default=Path("/media/dell/DATA4/yuqi/BBA/weights/tracknet/ckpts/TrackNet_best.pt"))
    parser.add_argument("--preview-only",action="store_true",help="Render representative source intervals before the full video")
    parser.add_argument("--automatic",action="store_true",help="Fit automatic observations/events into separately prefixed artifacts")
    parser.add_argument("--device",default="cuda:0");parser.add_argument("--temporal-map",choices=["first","last"],default="last")
    args=parser.parse_args();args.run=RunLayout.create(args.project_root,args.run_id).run_dir
    args.run.mkdir(parents=True,exist_ok=True)
    if args.stage!="camera":
        camera=json.loads((args.run/"camera.json").read_text())
        if camera["source_sha256"]!=sha(args.source):raise ValueError("source_identity_mismatch")
    from .side3d_v3_fit import fit_stage
    stages=dict(camera=camera_stage,track=track_stage,observations=observations_stage,refine=refine_image_stage,
        contacts=contact_stage,fit=fit_stage,render=render_stage,html=html_stage)
    stages[args.stage](args)

if __name__=="__main__":main()

