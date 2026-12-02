"""Native learned court proposals; BBA validation remains authoritative."""
from pathlib import Path

import numpy as np

from .validation import CalibrationCandidate, CalibrationCandidateSource


def create_detectors(backend: str):
    from badminton_data_process._vendor.wfbarnet._paths import PROJECT_ROOT
    from badminton_data_process._vendor.wfbarnet.court.court_line_detector import create_court_line_detector
    from badminton_data_process._vendor.wfbarnet.court.courtkeynet_detector import CourtKeyNetConfig
    from badminton_data_process._vendor.wfbarnet.court.shuttlecourt_seg_detector import ShuttleCourtSegConfig
    from badminton_data_process._vendor.wfbarnet.court.court_pose_detector import CourtPoseConfig
    options = {
        'courtkeynet': CourtKeyNetConfig(weights=str(PROJECT_ROOT / 'weights/wfbarnet/courtkeynet/CourtKeyNet.safetensors'), confirmation_frames=1),
        'shuttlecourt_seg': ShuttleCourtSegConfig(weights=str(PROJECT_ROOT / 'weights/wfbarnet/ShuttleCourtNet/ShuttleCourt.pt')),
        'court_pose': CourtPoseConfig(weights=str(PROJECT_ROOT / 'weights/wfbarnet/court_pose/CourtPose.pt')),
        'monotrack': None, 'opencv': None,
    }
    names = ['courtkeynet', 'shuttlecourt_seg', 'monotrack', 'opencv'] if backend == 'learned_hybrid' else [backend]
    engines = []
    for name in names:
        config = options[name]
        if config is not None and not Path(config.weights).is_file():
            if backend == 'learned_hybrid':
                continue
            raise FileNotFoundError(f'Court weights missing: {config.weights}')
        engines.append((name, create_court_line_detector(name, config=config)))
    return engines


def learned_candidates(frame, frame_index: int, engines):
    candidates = []
    for name, engine in engines:
        # Independent samples: a previous lock must not masquerade as temporal evidence.
        engine.reset()
        prediction = engine.predict(frame, frame_index, 0, force=True)
        corners = getattr(prediction, 'corners', None)
        if corners is None:
            continue
        points = np.asarray(corners, dtype=np.float32)
        if points.shape != (4, 2) or not np.isfinite(points).all():
            continue
        candidates.append(CalibrationCandidate(
            corners=points, source=CalibrationCandidateSource.LEARNED,
            frame_index=frame_index, diagnostics={
                'backend': name, 'model_confidence': float(prediction.confidence),
                'model_valid': bool(prediction.valid), 'model_reason': str(prediction.reason),
            },
        ))
    return candidates
