from pathlib import Path

import pytest

from badminton_data_process.core.config_schema import ConfigValidationError, parse_config
from badminton_data_process.tracking.shuttle.wfbarnet import observation_row, runtime_identity


def row(record, expected=0):
    return observation_row(record, video=Path('match_rally_003.mp4'), fps=25,
                           width=1280, height=720, expected_frame=expected)


def test_rejected_detection_is_missing_not_an_observation():
    result = row(dict(frame_id=0, x=-1, y=-1, score=0.7, visible=False))
    assert result['x'] == result['y'] == ''
    assert result['visibility'] == result['is_interpolated'] == 0
    assert result['confidence'] == 0


def test_observation_retains_frame_identity_and_timing():
    result = row(dict(frame_id=4, x=100.25, y=200.75, score=.9, visible=True), expected=4)
    assert (result['rally_id'], result['frame_id'], result['timestamp']) == ('003', 4, .16)
    assert result['x'] == 100.25
    assert result['visibility'] == 1
    assert result['is_interpolated'] == 0


@pytest.mark.parametrize('change', [dict(frame_id=2), dict(frame_id=0.0), dict(x=float('nan')),
                                  dict(x=1280), dict(y=-1), dict(score=2), dict(visible='false')])
def test_invalid_external_output_is_rejected(change):
    record = dict(frame_id=0, x=100, y=200, score=.8, visible=True)
    record.update(change)
    with pytest.raises(ValueError):
        row(record)


def test_config_requires_explicit_external_runtime():
    with pytest.raises(ConfigValidationError, match='wfbarnet_weights'):
        parse_config({'shuttle_tracking': {'model': 'wfbarnet'}})
    parsed = parse_config({'shuttle_tracking': {
        'model': 'wfbarnet', 'wfbarnet_weights': '/external/model.pt',
    }})
    assert parsed.shuttle_tracking.wfbarnet_threshold == .35


def test_runtime_identity_changes_with_weights(tmp_path):
    weights = tmp_path / 'model.pt'
    weights.write_bytes(b'weights')
    first = runtime_identity(str(weights))
    weights.write_bytes(b'changed')
    second = runtime_identity(str(weights))
    assert first['weights_sha256'] != second['weights_sha256']
    assert first['code_sha256'] == second['code_sha256']


def test_missing_runtime_cannot_silently_fallback(tmp_path):
    with pytest.raises(FileNotFoundError, match='weights'):
        runtime_identity(str(tmp_path / 'absent.pt'))


def test_tracking_dispatches_to_wfbarnet(monkeypatch, tmp_path):
    from badminton_data_process.tracking.shuttle import tracking, wfbarnet
    seen = []
    monkeypatch.setattr(wfbarnet, 'process_video_wfbarnet', lambda *a: seen.append(a) or ([], {}))
    tracking.process_video(
        video_path=tmp_path / 'video.mp4', calibration_dir=tmp_path, debug_dir=tmp_path,
        diff_threshold=18, max_jump=80, max_missing_frames=3, min_brightness=165,
        min_candidate_area=1, max_candidate_area=55, max_candidate_size=14,
        direction_weight=24, speed_weight=.35, model='wfbarnet',
        wfbarnet_weights='weights',
    )
    assert seen[0][3] == 'weights'


def test_webui_backend_is_opt_in_and_reaches_pipeline(monkeypatch, tmp_path):
    from badminton_data_process.webui import adapter
    assert adapter.shuttle_backend_overrides(tmp_path, 'default') == {}
    external = tmp_path / 'external'
    monkeypatch.setenv('BBA_WFBARNET_ROOT', str(external))
    captured = {}
    def run(*args, **kwargs):
        captured.update(kwargs)
        return tmp_path, {}
    monkeypatch.delenv('BBA_CLUSTER_MODE', raising=False)
    monkeypatch.setattr(adapter, 'resolve_mode_config', lambda *a: tmp_path / 'config.yaml')
    monkeypatch.setattr(adapter, 'run_full_analysis', run)
    monkeypatch.setattr(adapter, 'build_web_report', lambda *a: {})
    request = adapter.WebAnalysisRequest(tmp_path / 'match.mp4', 'clipped', 'overhead',
                                         'test', tmp_path, shuttle_backend='wfbarnet')
    adapter.submit_web_analysis(request)
    options = captured['config_overrides']['shuttle_tracking']
    assert options['model'] == 'wfbarnet'
    assert options['wfbarnet_weights'].endswith('weights/wfbarnet/model_best.pt')
    assert options['tracknet_device'] == 'cuda'
    with pytest.raises(ValueError, match='Unsupported shuttle backend'):
        adapter.shuttle_backend_overrides(tmp_path, 'typo')


def test_resume_rejects_changed_external_model_identity(monkeypatch, tmp_path):
    import json
    from badminton_data_process.core.paths import discover_project_root
    from badminton_data_process.pipeline.run import run_pipeline
    from badminton_data_process.tracking.shuttle import wfbarnet
    run_dir = tmp_path / 'runs/changed'
    run_dir.mkdir(parents=True)
    (run_dir / 'manifest.json').write_text(json.dumps({'stages': [{
        'name': 'shuttle_tracking', 'parameters': {'wfbarnet_identity': {'code_sha256': 'old'}},
    }]}))
    monkeypatch.setattr(wfbarnet, 'runtime_identity', lambda *a: {'code_sha256': 'new'})
    with pytest.raises(RuntimeError, match='source/weights changed'):
        run_pipeline(tmp_path / 'match.mp4', root=discover_project_root(Path(__file__)),
                     run_id='changed', runs_dir=tmp_path / 'runs', config_overrides={
                         'shuttle_tracking': {'model': 'wfbarnet', 'wfbarnet_weights': 'weights'},
                     })
