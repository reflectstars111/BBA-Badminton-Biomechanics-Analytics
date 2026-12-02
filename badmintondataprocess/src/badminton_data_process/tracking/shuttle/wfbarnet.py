"""WFBARNet measured-track adapter, preserving BBA missing-data semantics."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import os
from typing import Callable

UPSTREAM_COMMIT = 'eafcb45fd60c4c8515352879edc62076de9476e1'


def runtime_identity(weights: str) -> dict[str, str]:
    from badminton_data_process._vendor import wfbarnet as native
    repo = Path(native.__file__).resolve().parent
    interpreter, checkpoint = Path(sys.executable).absolute(), Path(weights).absolute()
    if not checkpoint.is_file():
        raise FileNotFoundError(f'BBA native tracking weights not found: {checkpoint}')
    code = hashlib.sha256()
    for path in sorted(repo.rglob('*.py')):
        code.update(path.relative_to(repo).as_posix().encode())
        code.update(path.read_bytes())
    worker = Path(__file__).with_name('wfbarnet_worker.py')
    code.update(worker.read_bytes())
    with checkpoint.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest() if hasattr(hashlib, 'file_digest') else ''
        if not digest:  # Python 3.10
            hasher = hashlib.sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                hasher.update(block)
            digest = hasher.hexdigest()
    return {'repository': str(repo), 'python': str(interpreter), 'weights': str(checkpoint),
            'weights_sha256': digest, 'code_sha256': code.hexdigest(),
            'reference_commit': UPSTREAM_COMMIT, 'route': 'candidate_graph',
            'qualification': 'experimental', 'interpolation': 'disabled'}


def observation_row(record: dict, *, video: Path, fps: float, width: int, height: int,
                    expected_frame: int) -> dict[str, object]:
    from .tracking import rally_id_from_stem
    if type(record.get('frame_id')) is not int or record['frame_id'] != expected_frame:
        raise ValueError('WFBARNet output frame IDs must be contiguous from zero')
    visible = record.get('visible')
    if type(visible) is not bool:
        raise ValueError('WFBARNet output visibility must be boolean')
    x, y, score = float(record['x']), float(record['y']), float(record['score'])
    if not all(math.isfinite(v) for v in (x, y, score)) or not 0 <= score <= 1:
        raise ValueError('WFBARNet output contains invalid coordinates or confidence')
    if visible and not (0 <= x < width and 0 <= y < height):
        raise ValueError('WFBARNet observation is outside the image')
    return {'video_path': str(video), 'video_stem': video.stem,
            'rally_id': rally_id_from_stem(video.stem), 'frame_id': expected_frame,
            'timestamp': round(expected_frame / fps, 3),
            'x': round(x, 2) if visible else '', 'y': round(y, 2) if visible else '',
            'confidence': round(score, 3) if visible else 0.0,
            'visibility': int(visible), 'is_interpolated': 0}


def process_video_wfbarnet(video_path: Path, calibration_dir: Path, debug_dir: Path,
                          weights: str,
                          device: str = 'auto', threshold: float = 0.35,
                          progress_callback: Callable[[int, int], None] | None = None):
    from .tracking import cv2, draw_debug, load_calibration, require_opencv
    require_opencv()
    identity = runtime_identity(weights)
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        capture.release()
        raise ValueError(f'Cannot open WFBARNet input: {video_path}')
    fps = float(capture.get(cv2.CAP_PROP_FPS))
    width, height = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)), int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
    expected = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    capture.release()
    if not math.isfinite(fps) or fps <= 0 or min(width, height) <= 0:
        raise ValueError('Invalid WFBARNet input video metadata')
    work = debug_dir / f'{video_path.stem}_wfbarnet'
    work.mkdir(parents=True, exist_ok=True)
    raw_path = work / 'measurements.jsonl'
    command = [sys.executable, '-u', str(Path(__file__).with_name('wfbarnet_worker.py').resolve()),
               '--weights', str(Path(weights).absolute()),
               '--video', str(video_path.resolve()), '--output', str(raw_path.resolve()),
               '--device', device, '--threshold', str(threshold)]
    with (work / 'worker.log').open('w', encoding='utf-8') as errors:
        process = subprocess.Popen(command, cwd=work, stdout=subprocess.PIPE, stderr=errors,
                                   text=True, encoding='utf-8', errors='replace',
                                   env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[3]) + os.pathsep + os.environ.get('PYTHONPATH', '')})
        try:
            assert process.stdout is not None
            for line in process.stdout:
                try:
                    update = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if progress_callback and isinstance(update, dict) and 'processed' in update:
                    progress_callback(int(update['processed']), max(expected, int(update['total'])) * 2)
            if process.wait() != 0:
                raise RuntimeError(f'WFBARNet inference failed; see {work / "worker.log"}')
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            if process.stdout:
                process.stdout.close()
    rows = []
    with raw_path.open(encoding='utf-8') as stream:
        for index, line in enumerate(stream):
            rows.append(observation_row(json.loads(line), video=video_path, fps=fps,
                                        width=width, height=height, expected_frame=index))
    if not rows or (expected > 0 and len(rows) != expected):
        raise ValueError(f'WFBARNet returned incomplete output: {len(rows)} / {expected}')
    debug_video = debug_dir / f'{video_path.stem}.mp4'
    capture = cv2.VideoCapture(str(video_path))
    writer = cv2.VideoWriter(str(debug_video), cv2.VideoWriter_fourcc(*'mp4v'), fps, (width, height))
    if not writer.isOpened():
        capture.release()
        writer.release()
        raise RuntimeError(f'Cannot create WFBARNet debug video: {debug_video}')
    corners = load_calibration(calibration_dir / f'{video_path.stem}.json')
    try:
        for i, row in enumerate(rows):
            ok, frame = capture.read()
            if not ok:
                raise ValueError('WFBARNet debug video decode ended early')
            point = (float(row['x']), float(row['y'])) if row['visibility'] else None
            writer.write(draw_debug(frame, corners, point, float(row['confidence']), False))
            if progress_callback and (i % 10 == 0 or i == len(rows) - 1):
                progress_callback(len(rows) + i + 1, len(rows) * 2)
    finally:
        capture.release()
        writer.release()
    identity.update({'video': str(video_path), 'frames': len(rows)})
    (work / 'provenance.json').write_text(json.dumps(identity, indent=2), encoding='utf-8')
    return rows, {'video_path': str(video_path), 'video_stem': video_path.stem, 'status': 'success',
                  'track_rows': len(rows), 'visible_rows': sum(r['visibility'] for r in rows),
                  'interpolated_rows': 0, 'debug_video': str(debug_video),
                  'message': 'experimental WFBARNet candidate_graph; measured observations only'}
