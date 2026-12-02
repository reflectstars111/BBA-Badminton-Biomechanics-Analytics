import json
from types import SimpleNamespace

import numpy as np

from badminton_data_process.analysis.extended import analyze_rally, render_review
from badminton_data_process.calibration.learned import learned_candidates


def test_learned_proposals_do_not_reuse_a_locked_prediction():
    class Engine:
        resets = 0
        def reset(self):
            self.resets += 1
        def predict(self, *a, **k):
            return SimpleNamespace(corners=[[2, 2], [8, 2], [9, 9], [1, 9]],
                                   confidence=.9, valid=True, reason='proposal')
    engine = Engine()
    candidates = learned_candidates(np.zeros((10, 10, 3), dtype=np.uint8), 7, [('model', engine)])
    assert engine.resets == 1
    assert candidates[0].frame_index == 7
    assert candidates[0].source.value == 'learned_court'


def test_missing_calibration_does_not_produce_metric_zeros(monkeypatch, tmp_path):
    from badminton_data_process.analysis import extended
    class Capture:
        def isOpened(self): return True
        def release(self): pass
        def get(self, key):
            return {extended.cv2.CAP_PROP_FPS: 25, 3: 1280, 4: 720,
                    extended.cv2.CAP_PROP_FRAME_COUNT: 2}.get(key, 0)
    monkeypatch.setattr(extended.cv2, 'VideoCapture', lambda *a: Capture())
    rows = [dict(frame_id=i, x='', y='', confidence=0, visibility=0, is_interpolated=0) for i in range(2)]
    record, replay = analyze_rally(tmp_path / 'match.mp4', rows, [], None)
    assert record['summary']['players']['bottom']['distance_m'] is None
    assert record['summary']['ball_speed']['max_kmh'] is None
    assert record['summary']['rally_hit_count'] is None
    assert all(s['apparent_court_plane_kmh'] is None for s in record['apparent_speed_samples'])
    html = render_review(record, replay, 'clip.mp4')
    assert '数据不足' in html
    assert 'requestAnimationFrame' in html
    assert 'sample_user_report_data' not in html
