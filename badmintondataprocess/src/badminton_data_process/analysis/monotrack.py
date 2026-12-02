"""MonoTrack (Liu et al., CVPRW 2022, §4.5) adapted to BBA observations."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import least_squares

from badminton_data_process.analysis.shot_speed import calibrate_metric_camera, integrate_flight
from badminton_data_process.core.io import read_csv_rows, read_json, write_csv_rows, write_json

METHOD = "monotrack_bba_v3"
TRAJECTORY_FIELDS = [
    "video_stem", "rally_id", "shot_id", "frame_id", "timestamp",
    "x_m", "y_m", "z_m", "observed_x_px", "observed_y_px", "observed_2d",
    "qualification", "sample_evidence",
]


def fit_flight(camera, times, pixels, sample_times, shooter=None, receiver=None, *, bridge=False):
    """Fit one flight using reprojection and soft start/end player priors."""
    duration = float(sample_times[-1])
    lower = np.array([-2., -3., .05, -120., -120., -120., .005])
    upper = np.array([8.1, 16.4, 4.5, 120., 120., 120., .4])
    if shooter is not None:
        if shooter[1] < 6.7:
            upper[1], lower[4] = 6.7, 0.
        else:
            lower[1], upper[4] = 6.7, 0.

    def residual(state):
        trajectory = integrate_flight(state, np.unique(np.r_[times, duration]))
        points = trajectory[:len(times), :3]
        camera_depth = points @ camera.rotation[2] + camera.translation[2]
        projected = points @ camera.rotation.T + camera.translation
        homogeneous = projected @ camera.matrix.T
        errors = (homogeneous[:, :2] / np.maximum(camera_depth[:, None], .01) - pixels).ravel()
        priors = []
        if shooter is not None:
            priors.extend(8 * (state[:3] - [*shooter, 2.]))
        if receiver is not None:
            priors.extend(8 * (trajectory[-1, :3] - [*receiver, 2.]))
        below_floor = 30 * np.minimum(trajectory[:, 2], 0)
        return np.r_[errors, priors, below_floor]

    fits = []
    heights = [(1.2, 1.2), (2.6, 2.6), (3.8, 3.8)]
    if bridge:
        heights.extend([(1.6, 3.8), (2.6, 1.5), (3.8, 1.3)])
    for height, end_height in heights:
        try:
            start = camera.point_at_height(pixels[0], height)
            end = camera.point_at_height(pixels[-1], end_height)
            velocity = (end - start) / (times[-1] - times[0])
            velocity[2] += 4.905 * duration
            seed = np.clip(np.r_[start - velocity * times[0], velocity * 1.5, .10],
                           lower + 1e-5, upper - 1e-5)
            result = least_squares(residual, seed, bounds=(lower, upper), loss="soft_l1",
                                   f_scale=5., max_nfev=160 if bridge else 85)
            track = integrate_flight(result.x, sample_times)
        except (ValueError, OverflowError, np.linalg.LinAlgError):
            continue
        camera_depth = track[:, :3] @ camera.rotation[2] + camera.translation[2]
        if ((result.success or (bridge and result.status == 0)) and np.isfinite(track).all() and np.min(track[:, 2]) >= -.05
                and np.min(camera_depth) > 0 and np.linalg.norm(result.x[3:6]) <= 120):
            fit_pixels = camera.project(integrate_flight(result.x, times)[:, :3])
            rmse = float(np.sqrt(np.mean(np.sum((fit_pixels - pixels) ** 2, axis=1))))
            fits.append((float(result.cost), rmse, track))
    if not fits:
        return None, None
    _, rmse, track = min(fits, key=lambda fit: fit[0])
    return track, rmse


def reconstruct_rallies(rallies_csv, tracks_csv, players_csv, events_csv, calibration_dir,
                        output_csv, output_json, *, plot_path, net_top_points=None, hitnet_hits_csv=None,
                        min_hit_confidence=.3, progress_callback=None):
    observations = defaultdict(dict)
    for row in read_csv_rows(tracks_csv):
        if row.get("visibility") != "1" or row.get("is_interpolated", "0") != "0":
            continue
        try:
            pixel = [float(row["x"]), float(row["y"])]
        except (KeyError, ValueError):
            continue
        if np.isfinite(pixel).all():
            observations[row["video_stem"]][int(row["frame_id"])] = pixel

    positions = defaultdict(dict)
    for row in read_csv_rows(players_csv):
        if row.get("ground_anchor_valid") != "1" or row.get("is_interpolated") != "0":
            continue
        try:
            xy = [float(row["court_x"]), 13.4 - float(row["court_y"])]
        except (KeyError, ValueError):
            continue
        if np.isfinite(xy).all():
            positions[row["video_stem"], row["player_id"]][int(row["frame_id"])] = xy

    hits = defaultdict(dict)
    if hitnet_hits_csv is not None:
        for row in read_csv_rows(hitnet_hits_csv):
            if float(row["confidence"]) >= min_hit_confidence:
                hits[row["video_stem"]][int(row["frame_id"])] = row["player_id"]
    candidates = defaultdict(dict)
    corroborated = defaultdict(dict)
    for row in read_csv_rows(events_csv):
        role = row.get("player_id")
        if role not in {"near", "far"}:
            continue
        stem, frame = row["video_stem"], int(row["candidate_frame"])
        candidates[stem][frame] = role
        evidence = set(row.get("evidence_source", "").split("|"))
        if (row.get("event_eligibility") == "eligible"
                and {"shuttle_turn", "shuttle_proximity", "wrist_motion"} <= evidence
                and float(row.get("shuttle_wrist_distance_ratio") or 1) <= .30):
            corroborated[stem][frame] = role

    def player_prior(stem, player, frame):
        points = positions[stem, player]
        closest = min(range(frame - 4, frame + 5), key=lambda i: abs(i - frame) if i in points else 10)
        return points.get(closest)

    points_3d, shot_reports, rally_reports = [], [], []
    rallies = read_csv_rows(rallies_csv)
    for index, rally in enumerate(rallies):
        video = Path(rally["output_path"])
        stem, rally_id = video.stem, rally["rally_id"]
        capture = cv2.VideoCapture(str(video))
        try:
            width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
            fps = float(capture.get(cv2.CAP_PROP_FPS))
            frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        finally:
            capture.release()
        contacts = dict(hits[stem] if len(hits[stem]) >= 2 else candidates[stem])
        source = "hitnet" if len(hits[stem]) >= 2 else "action_candidates"
        if source == "hitnet" and fps > 0:
            original_frames = list(contacts)
            for frame, role in corroborated[stem].items():
                nearest = min(original_frames, key=lambda f: abs(f - frame))
                if abs(nearest - frame) <= round(.17 * fps):
                    contacts[nearest] = role
                else:
                    contacts[frame] = role
            if corroborated[stem]:
                source = "hitnet_with_corroborated_actions"
        report = {"video_stem": stem, "rally_id": rally_id, "contact_source": source,
                  "estimated_shots": 0, "reason": ""}
        rally_reports.append(report)
        try:
            if not np.isfinite(fps) or fps <= 0 or frame_count < 1:
                raise ValueError("invalid_video_metadata")
            calibration_file = calibration_dir / f"{stem}.json"
            if not calibration_file.is_file():
                raise ValueError("court_calibration_missing")
            calibration = read_json(calibration_file)
            if calibration.get("validated") is not True:
                raise ValueError("court_calibration_not_validated")
            net = None if net_top_points is None else np.asarray(net_top_points).reshape(2, 2) * [width, height]
            camera = calibrate_metric_camera(calibration["image_points_tl_tr_br_bl"], width, height, net)
        except (ValueError, cv2.error, np.linalg.LinAlgError) as exc:
            report["reason"] = str(exc)
        else:
            report["camera_method"] = camera.method
            report["camera_rmse_px"] = round(camera.rmse_px, 3)
            frames = sorted(frame for frame in contacts if 0 <= frame < frame_count)
            observed = observations[stem]
            for shot_id, (start, stop) in enumerate(zip(frames, frames[1:]), 1):
                shot = {"video_stem": stem, "rally_id": rally_id, "shot_id": shot_id,
                        "player_id": contacts[start], "start_frame": start, "end_frame": stop,
                        "status": "not_eligible", "reason": "insufficient_observed_frames"}
                shot_reports.append(shot)
                sample_frames = np.arange(start, stop)
                used = np.array([frame for frame in sample_frames if frame in observed], dtype=int)
                shot["observed_frames"] = len(used)
                if len(used) < 7:
                    continue
                max_gap = max(3, round(.10 * fps))
                chunks = np.split(used, np.flatnonzero(np.diff(used) > max_gap) + 1)
                full = (len(chunks) == 1 and used[0] - start <= 4 and stop - used[-1] <= 5
                        and (stop - start) / fps <= 3)
                shot["reason"] = "incomplete_track_between_contacts" if not full else "trajectory_fit_failed"
                segment_candidates = []
                if full:
                    segment_candidates.append((used, start, stop, True))
                # Fit one physical flight across an occlusion only when both
                # sides have independent observations in this contact interval.
                bridge_limit = max(max_gap, round(.60 * fps))
                bridge_groups = np.split(used, np.flatnonzero(np.diff(used) > bridge_limit) + 1)
                for group in sorted(bridge_groups, key=len, reverse=True):
                    breaks = np.flatnonzero(np.diff(group) > max_gap) + 1
                    if not len(breaks) or (group[-1] - group[0]) / fps > 3:
                        continue
                    if any(len(side) < 3 for side in np.split(group, breaks)):
                        continue
                    first, last = int(group[0]), int(group[-1]) + 1
                    segment_candidates.append((group, first, last, first-start <= 4 and stop-last <= 4))
                    # An isolated false-detection island can sit in the middle of
                    # a genuine gap. Try dropping it, but require good residuals
                    # on the remaining islands and strong disagreement with it.
                    islands = np.split(group, breaks)
                    for i in range(1, len(islands) - 1):
                        discarded = islands[i]
                        left, right = islands[i-1], islands[i+1]
                        if len(discarded) >= min(len(left), len(right)) or right[0]-left[-1] > bridge_limit:
                            continue
                        for trim in (0, max_gap):
                            joined = np.r_[left[trim:], right]
                            if len(left) - trim >= 4:
                                segment_candidates.append((joined, int(joined[0]), int(joined[-1])+1, False))
                for chunk in sorted(chunks, key=len, reverse=True):
                    if len(chunk) >= 7 and (chunk[-1] - chunk[0]) / fps <= 3:
                        segment_candidates.append((chunk, int(chunk[0]), int(chunk[-1])+1, False))
                # Some intervals contain a missed hit or a transient false detection.
                # Try bounded subintervals while retaining the same residual gate.
                for chunk in chunks:
                    if len(chunk) < 18:
                        continue
                    width_frames = max(12, round(.42 * fps))
                    windows = []
                    for pivot in chunk[::max(5, width_frames // 2)]:
                        local = chunk[(chunk >= pivot) & (chunk < pivot + width_frames)]
                        if len(local) >= max(9, round(.17 * fps)):
                            windows.append((local, int(local[0]), int(local[-1]) + 1, False))
                    segment_candidates.extend(sorted(windows, key=lambda window: -len(window[0])))
                for selected, first, last, complete in segment_candidates:
                    span = np.arange(first, last)
                    bridge_breaks = np.flatnonzero(np.diff(selected) > max_gap) + 1
                    min_density = .50 if len(bridge_breaks) else .65
                    if len(selected) / len(span) < min_density or (selected[-1]-selected[0])/fps < .12:
                        continue
                    if not complete and np.linalg.norm(np.ptp([observed[f] for f in selected], axis=0)) < 35:
                        continue
                    reliable_roles = contacts[start] != contacts[stop]
                    shooter = player_prior(stem, contacts[start], start) if complete and reliable_roles else None
                    receiver = player_prior(stem, contacts[stop], stop) if complete and reliable_roles else None
                    ts = (selected - first) / fps
                    pixels = np.asarray([observed[frame] for frame in selected])
                    track, rmse = fit_flight(camera, ts, pixels, np.arange(last-first+1) / fps, shooter, receiver, bridge=bool(len(bridge_breaks)))
                    if track is None or rmse is None:
                        continue
                    if rmse > max(14., .009 * max(width, height)):
                        if complete:
                            shot.update(reason="high_reprojection_error", fit_rmse_px=round(rmse, 3))
                        continue
                    ys = track[:, 1] - 6.7
                    crossing = np.flatnonzero(ys[:-1] * ys[1:] < 0)
                    if any(np.interp(0, sorted(ys[i:i+2]), track[i:i+2, 2][np.argsort(ys[i:i+2])]) < 1.43
                           for i in crossing):
                        continue
                    support = np.linalg.norm(camera.project(track[selected-first,:3]) - pixels, axis=1)
                    if np.mean(support < max(18., .012 * max(width, height))) < .8:
                        continue
                    if len(bridge_breaks):
                        # A fit must agree with every observed island, including
                        # the samples immediately before and after each gap.
                        pixel_gate = max(12., .006 * max(width, height))
                        if any(np.median(island) > pixel_gate for island in np.split(support, bridge_breaks)):
                            continue
                        if any(np.max(support[i-2:i+2]) > 1.5 * pixel_gate for i in bridge_breaks):
                            continue
                    bridged = [(int(selected[i-1])+1, int(selected[i])) for i in bridge_breaks]
                    selected_frames = set(selected)
                    discarded = sorted(f for f in span if f in observed and f not in selected_frames)
                    if discarded:
                        discarded_error = np.linalg.norm(
                            camera.project(track[np.asarray(discarded)-first,:3]) -
                            np.asarray([observed[f] for f in discarded]), axis=1
                        )
                        if np.min(discarded_error) < 50:
                            continue
                    shot.update(status="estimated", reason="", fit_rmse_px=round(rmse, 3),
                                bridged_intervals=bridged,
                                bridged_frames=sum(b-a for a,b in bridged),
                                reconstruction_span="full" if complete else "partial",
                                first_reconstructed_frame=first, end_reconstructed_frame=last,
                                reconstructed_observations=len(selected))
                    report["estimated_shots"] += 1
                    for frame, (x, y, z, *_velocity) in zip(span, track[:-1], strict=True):
                        supported = frame in selected_frames
                        pixel = observed[frame] if supported else [None, None]
                        points_3d.append(dict(video_stem=stem, rally_id=rally_id, shot_id=shot_id,
                            frame_id=int(frame), timestamp=round(frame / fps, 6),
                            x_m=round(x, 4), y_m=round(y, 4), z_m=round(max(0., z), 4),
                            observed_x_px=pixel[0], observed_y_px=pixel[1], observed_2d=int(supported),
                            sample_evidence=("observed_support" if supported else
                                             "bridged_occlusion" if any(a <= frame < b for a,b in bridged) else
                                             "inferred_short_gap"),
                            qualification="experimental" if complete else "experimental_partial"))
                    break
            if not report["estimated_shots"]:
                report["reason"] = "no_flight_passed" if len(frames) >= 2 else "fewer_than_two_contacts"
        if progress_callback is not None:
            progress_callback("shuttle_reconstruction_3d", index + 1, len(rallies))

    summary = {"method": METHOD, "qualification": "experimental",
               "frame_interval": "[start_frame,end_frame)", "coordinates": "metres; y increases away from near baseline; z up",
               "estimated_shots": sum(r["estimated_shots"] for r in rally_reports),
               "candidate_shots": len(shot_reports), "estimated_frames": len(points_3d),
               "rallies": rally_reports, "shots": shot_reports,
               "bridged_frames": sum(s.get("bridged_frames", 0) for s in shot_reports)}
    write_csv_rows(output_csv, TRAJECTORY_FIELDS, points_3d)
    write_json(output_json, summary)
    if points_3d:
        plot_trajectories(points_3d, plot_path)
    else:
        plot_path.unlink(missing_ok=True)
    return summary


def plot_trajectories(points, path):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    first_rally = points[0]["video_stem"]
    flights = defaultdict(list)
    for point in points:
        if point["video_stem"] == first_rally:
            flights[point["shot_id"]].append([point["x_m"], point["y_m"], point["z_m"]])
    figure = Figure(figsize=(8, 6), layout="constrained")
    FigureCanvasAgg(figure)
    axes = figure.add_subplot(projection="3d")
    axes.plot([0, 6.1, 6.1, 0, 0], [0, 0, 13.4, 13.4, 0], [0] * 5, color=".35")
    axes.plot([0, 0, 6.1, 6.1], [6.7] * 4, [0, 1.55, 1.55, 0], color=".45")
    for shot_id, flight in flights.items():
        axes.plot(*np.asarray(flight).T, label=f"Shot {shot_id}")
    axes.set(xlabel="Width (m)", ylabel="Length (m)", zlabel="Height (m)",
             title=f"Estimated shuttle flights · rally {points[0]['rally_id']}")
    axes.legend(loc="upper left", ncol=2)
    figure.savefig(path, dpi=140)
