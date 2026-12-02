"""Evidence-bounded extended movement review, migrated from WFBARNet.

Heuristic trajectory events and apparent court-plane ball speed are diagnostic
artifacts only. They do not feed BBA formal tactical counts or coaching grades.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from html import escape
import json
import math
from pathlib import Path
import shutil

import cv2
import numpy as np

from badminton_data_process.core.io import read_csv_rows, write_json


def _finite(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (ValueError, TypeError):
        return None


def _true(value):
    return str(value).lower() in {'1', 'true', 'yes'}


def _pose(row):
    from badminton_data_process._vendor.wfbarnet.utils.structures import PersonPoseResult
    values = [_finite(row.get(k)) for k in ('bbox_x1', 'bbox_y1', 'bbox_x2', 'bbox_y2')]
    if any(v is None for v in values):
        return None
    keypoints = json.loads(row.get('pose_keypoints_json') or '[]')
    return PersonPoseResult(
        person_id=0 if row.get('player_id') == 'far' else 1,
        bbox=values, keypoints=[[p.get('x', 0), p.get('y', 0)] for p in keypoints],
        scores=[p.get('confidence', 0) for p in keypoints],
        person_score=_finite(row.get('confidence')) or 0,
    )


def analyze_rally(video: Path, shuttle_rows: list[dict], player_rows: list[dict], calibration: dict | None):
    from badminton_data_process._vendor.wfbarnet.postprocess.best_stack_events import BestStackTrajectoryEventDetector
    from badminton_data_process._vendor.wfbarnet.postprocess.rally_stats import RallyStatsAccumulator
    from badminton_data_process._vendor.wfbarnet.utils.structures import FrameResult, TrackResult
    cap = cv2.VideoCapture(str(video))
    try:
        if not cap.isOpened():
            raise ValueError(f'Cannot open extended-review input: {video}')
        fps = cap.get(cv2.CAP_PROP_FPS)
        width, height = int(cap.get(3)), int(cap.get(4))
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    finally:
        cap.release()
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError('Extended review requires a valid FPS')
    ordered = sorted(shuttle_rows, key=lambda r: int(r['frame_id']))
    if [int(r['frame_id']) for r in ordered] != list(range(len(ordered))) or (total > 0 and total != len(ordered)):
        raise ValueError('Extended review requires complete contiguous shuttle frames')
    players_by_frame = defaultdict(list)
    for row in player_rows:
        players_by_frame[int(row['frame_id'])].append(row)
    validated = bool(calibration and calibration.get('validated') is True)
    h = np.asarray(calibration['homography_image_to_court'], dtype=float) if validated else None
    if h is not None and (h.shape != (3, 3) or not np.isfinite(h).all()):
        raise ValueError('Invalid validated homography')
    stats = RallyStatsAccumulator(rally_id=video.stem, rally_name=video.name, fps=fps, freeze_after_rally_end=False)
    detector = BestStackTrajectoryEventDetector(fps=fps)
    frames, candidates, speeds = [], [], []
    player_valid_counts = {'far': 0, 'near': 0}
    speed_valid_count = 0
    for row in ordered:
        frame_id = int(row['frame_id'])
        timestamp_ms = int(round(frame_id * 1000 / fps))
        x, y = _finite(row.get('x')), _finite(row.get('y'))
        score = _finite(row.get('confidence')) or 0
        visible = _true(row.get('visibility')) and not _true(row.get('is_interpolated')) and x is not None and y is not None
        points, poses = {}, []
        for player in players_by_frame[frame_id]:
            role = player.get('player_id')
            if role not in player_valid_counts:
                continue
            pose = _pose(player)
            if pose is not None:
                poses.append(pose)
            px, py = _finite(player.get('court_x')), _finite(player.get('court_y'))
            if validated and px is not None and py is not None and not _true(player.get('is_interpolated')) and (_finite(player.get('confidence')) or 0) > 0:
                points[0 if role == 'far' else 1] = (px * 100, py * 100)
                player_valid_counts[role] += 1
        ball = None
        if visible and h is not None:
            projected = cv2.perspectiveTransform(np.array([[[x, y]]], dtype=np.float64), h)[0, 0]
            if np.isfinite(projected).all():
                ball = tuple(float(v) * 100 for v in projected)
        previous_samples = stats.summary()['ball_speed']['samples']
        stats.update_frame(timestamp_ms=timestamp_ms, player_points=points,
                           ball_visible=visible, ball_xy=(x, y) if visible else None,
                           ball_court_xy=ball, ball_score=score, court_valid=validated)
        speed = stats.summary()['ball_speed']
        valid_speed = bool(speed['current_valid']) and visible and ball is not None and speed['samples'] > previous_samples
        if valid_speed:
            speed_valid_count += 1
        speeds.append({'frame_id': frame_id, 'timestamp_ms': timestamp_ms,
                       'qualification': 'experimental' if valid_speed else 'not_eligible',
                       'apparent_court_plane_kmh': speed['current_kmh'] if valid_speed else None})
        result = FrameResult(frame_id, poses, TrackResult([x, y] if visible else [-1, -1], int(visible), score if visible else 0))
        event = detector.update(result, timestamp_ms=timestamp_ms, frame_shape=(height, width, 3))
        if event:
            candidates.append(event)
        frames.append({'frame_id': frame_id, 'time_s': frame_id / fps,
                       'ball': [x, y] if visible else None,
                       'poses': [{'bbox': p.bbox, 'keypoints': p.keypoints, 'scores': p.scores} for p in poses],
                       'court_players_cm': {str(k): list(v) for k, v in points.items()}})
    candidates.extend(detector.flush())
    for event in candidates:
        event['qualification'] = 'experimental'
        event['interpretation'] = 'unvalidated trajectory candidate; not confirmed hit, landing or score'
    summary = stats.summary()
    # No confirmed event labels enter the accumulator. Unknown is not zero.
    for key in ('rally_hit_count', 'landing_count', 'avg_hit_interval_ms', 'hit_confidence_avg', 'rally_state'):
        summary[key] = None
    summary['stroke_distribution'] = None
    summary['motion_intensity_score'] = None  # No calibrated absolute ability score.
    summary['ball_speed'] = {
        **summary['ball_speed'], 'qualification': 'experimental' if speed_valid_count else 'not_eligible',
        'interpretation': 'apparent image-ray intersection speed on court plane; not physical flight speed',
    }
    if not speed_valid_count:
        for key in ('current_mps', 'current_kmh', 'avg_mps', 'avg_kmh', 'max_mps', 'max_kmh'):
            summary['ball_speed'][key] = None
    for key, role in (('top', 'far'), ('bottom', 'near')):
        player = summary['players'][key]
        player['role'] = role
        player['qualification'] = 'experimental' if player_valid_counts[role] >= 2 else 'not_eligible'
        player['valid_frames'] = player_valid_counts[role]
        for field in ('hit_count', 'zone_hits', 'passive_hit_count'):
            player[field] = None
        if player_valid_counts[role] < 2:
            for field in ('distance_m', 'avg_speed_mps', 'max_speed_mps', 'stop_count', 'start_count',
                          'high_intensity_count', 'max_continuous_m', 'front_back_movement_ratio',
                          'left_right_movement_ratio', 'avg_stance_depth_cm'):
                player[field] = None
    record = {'rally_id': video.stem, 'video_path': str(video), 'summary': summary,
              'qualification': 'experimental', 'validated_calibration': validated,
              'diagnostic_event_candidates': candidates, 'apparent_speed_samples': speeds}
    return record, {'width': width, 'height': height, 'fps': fps, 'frames': frames}


def export_extended_review(run_dir: Path) -> Path:
    run_dir = Path(run_dir)
    shuttle = read_csv_rows(run_dir / 'annotations/shuttle_tracks.csv')
    players = read_csv_rows(run_dir / 'annotations/player_tracks.csv')
    groups, player_groups = defaultdict(list), defaultdict(list)
    for row in shuttle:
        groups[row['video_stem']].append(row)
    for row in players:
        player_groups[row['video_stem']].append(row)
    if not groups:
        raise ValueError('Extended review requires nonempty shuttle observations')
    out = run_dir / 'outputs/extended_review'
    out.mkdir(parents=True, exist_ok=True)
    records = []
    for stem, rows in groups.items():
        calibration_path = run_dir / 'annotations/court_calibration' / f'{stem}.json'
        calibration = json.loads(calibration_path.read_text(encoding='utf-8')) if calibration_path.exists() else None
        record, replay = analyze_rally(Path(rows[0]['video_path']), rows, player_groups[stem], calibration)
        records.append(record)
        write_json(out / f'{stem}.json', record)
        write_json(out / f'{stem}_replay.json', replay)
        # Portable report: video beside the HTML, no absolute filesystem URL.
        video_path = out / f'{stem}.mp4'
        if not video_path.exists():
            shutil.copy2(rows[0]['video_path'], video_path)
        (out / f'{stem}.html').write_text(render_review(record, replay, video_path.name), encoding='utf-8')
    write_json(out / 'summary.json', {'qualification': 'experimental', 'rallies': records})
    from urllib.parse import quote
    links = ''.join(f'<li><a href="{quote(record["rally_id"], safe="")}.html">{escape(record["rally_id"])}</a></li>' for record in records)
    (out / 'index.html').write_text('<!doctype html><meta charset="utf-8"><title>BBA 扩展复盘</title><h1>BBA 扩展复盘（实验）</h1><ul>' + links + '</ul>', encoding='utf-8')
    shutil.make_archive(str(out.parent / 'extended_review'), 'zip', root_dir=out)
    return out / 'index.html'


def render_review(record: dict, replay: dict, video_name: str) -> str:
    rows, advice = [], []
    for player in record['summary']['players'].values():
        role = '远端' if player['role'] == 'far' else '近端'
        for field, label in [('distance_m', '移动距离(m)'), ('start_count', '启动次数'), ('stop_count', '停止次数'),
                             ('high_intensity_count', '高速移动段数'), ('max_continuous_m', '最长连续移动(m)'),
                             ('front_back_movement_ratio', '前向位移占前后位移比例'),
                             ('left_right_movement_ratio', '左向位移占左右位移比例')]:
            value = player.get(field)
            value = '数据不足' if value is None else str(round(value, 3))
            rows.append(f'<tr><td>{role}</td><td>{label}</td><td>{value}</td></tr>')
        if player['qualification'] != 'not_eligible':
            advice.append(f'{role}：结合启动、停止及连续移动片段复核回位与步法；这些描述性指标不判定动作优劣。')
    if not advice:
        advice = ['有效标定或球员观测不足，暂不生成针对性训练判断。']
    payload = json.dumps(replay, ensure_ascii=True, allow_nan=False).replace('<', '\\u003c')
    summary = escape(json.dumps(record['summary'], ensure_ascii=False, indent=2))
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>BBA 交互复盘</title><style>body{font:16px system-ui;max-width:1150px;margin:24px auto;padding:16px;background:#f4f7fa;color:#17263a}video,canvas{max-width:100%}.player{position:relative}.player video{width:100%;display:block}.player canvas{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}table{border-collapse:collapse;width:100%;background:white}td,th{padding:10px;border:1px solid #ccd5df}.note{padding:14px;background:#fff0c2}pre{white-space:pre-wrap}</style>
<h1>BBA 交互复盘（实验）</h1><p class="note">移动指标需有效球场标定；near/far 是场地角色。轨迹事件只是候选。球场平面投影速度不是羽毛球真实三维球速，不用于正式击球、落点或胜负统计。</p>
<label><input id="overlay" type="checkbox" checked>显示同步骨骼与球轨迹</label>
<div class="player"><video id="video" controls src="''' + escape(video_name, quote=True) + '''"></video><canvas id="canvas"></canvas></div>
<canvas id="court" width="244" height="536" aria-label="同步俯视球场"></canvas>
<p id="time"></p><h2>移动描述</h2><table><tr><th>角色</th><th>指标</th><th>值</th></tr>''' + ''.join(rows) + '''</table><h2>复核建议</h2><ul>''' + ''.join('<li>' + escape(t) + '</li>' for t in advice) + '''</ul><details><summary>结构化统计与资格</summary><pre>''' + summary + '''</pre></details>
<script>const data=''' + payload + ''';
const v=document.getElementById('video'),c=document.getElementById('canvas'),ctx=c.getContext('2d'),court=document.getElementById('court'),g=court.getContext('2d');c.width=data.width;c.height=data.height;
const edges=[[5,6],[5,7],[7,9],[6,8],[8,10],[5,11],[6,12],[11,12],[11,13],[13,15],[12,14],[14,16]];
function paint(){const i=Math.max(0,Math.min(data.frames.length-1,Math.floor(v.currentTime*data.fps))),f=data.frames[i];ctx.clearRect(0,0,c.width,c.height);g.fillStyle='#145744';g.fillRect(0,0,244,536);g.strokeStyle='white';g.strokeRect(1,1,242,534);g.beginPath();g.moveTo(0,268);g.lineTo(244,268);g.stroke();
if(document.getElementById('overlay').checked){ctx.strokeStyle='#00d7ff';for(const p of f.poses){for(const [a,b] of edges){if(p.keypoints[a]&&p.keypoints[b]&&p.scores[a]>.3&&p.scores[b]>.3){ctx.beginPath();ctx.moveTo(...p.keypoints[a]);ctx.lineTo(...p.keypoints[b]);ctx.stroke()}}}ctx.strokeStyle='#ffca28';ctx.beginPath();let joined=false;for(let j=Math.max(0,i-Math.round(data.fps*.4));j<=i;j++){let b=data.frames[j].ball;if(!b){joined=false;continue}if(joined)ctx.lineTo(...b);else ctx.moveTo(...b);joined=true}ctx.stroke();}
for(const [role,p] of Object.entries(f.court_players_cm)){g.fillStyle=role==='0'?'#ffb74d':'#64b5f6';g.beginPath();g.arc(p[0]/610*244,p[1]/1340*536,5,0,7);g.fill()}document.getElementById('time').textContent='时间 '+v.currentTime.toFixed(2)+' s · 帧 '+f.frame_id;requestAnimationFrame(paint)}paint();</script></html>'''


def main(argv=None):
    parser = argparse.ArgumentParser(description='Export BBA native interactive movement review.')
    parser.add_argument('run_dir', type=Path)
    args = parser.parse_args(argv)
    print(export_extended_review(args.run_dir))
    return 0
