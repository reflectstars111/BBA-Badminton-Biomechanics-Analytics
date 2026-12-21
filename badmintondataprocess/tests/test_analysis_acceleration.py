"""Numerical and ordering invariants for the opt-in match worker."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from badminton_data_process.analysis.rally_pool import ordered_map
from badminton_data_process.main_view.analyze import analyze_main_view
from badminton_data_process.main_view.scoring import green_mask
from badminton_data_process.rally.activity import MotionSamples, analyze_video
from badminton_data_process.rally.segmentation import _module
from badminton_data_process.tracking.parallel import devices, track_rallies
from badminton_data_process.tracking.player.detector_split import overlaps_court
from badminton_data_process.tracking.shuttle.background import pixel_median


@pytest.fixture
def video(tmp_path):
    source = tmp_path / "court.mp4"
    writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"mp4v"), 25, (320, 180))
    assert writer.isOpened()
    for i in range(46):
        frame = np.zeros((180, 320, 3), np.uint8)
        court = np.array([[80 + i, 30], [240, 30], [305, 175], [14, 175]])
        cv2.fillConvexPoly(frame, court, (60, 150, 30))
        cv2.polylines(frame, [court], True, (230, 230, 230), 2)
        cv2.rectangle(frame, (120 + i, 62), (145 + i, 100), (80, 50, 180), -1)
        writer.write(frame)
    writer.release()
    return source


def test_sample_intervals_and_evidence_match_two_pass_scan(video, tmp_path):
    samples = MotionSamples(3)
    progress = []
    analyze_main_view(video, tmp_path / "original", sample_every=5)
    analyze_main_view(
        video,
        tmp_path / "shared",
        sample_every=5,
        motion_samples=samples,
        progress=lambda n, total: progress.append((n, total)),
    )
    assert progress[-1] == (46, 46)
    for path in (tmp_path / "original").glob("*.csv"):
        assert path.read_bytes() == (tmp_path / "shared" / path.name).read_bytes()
    args = (video, 3, 0.008, 0.6, 0.1, 0.1, 0.1, 0.1, 0.1, 0.5, 0.1, 0.1)
    assert analyze_video(*args) == analyze_video(*args, samples=samples)
    assert [row[0] for row in samples.rows] == list(range(0, 46, 3))


def test_shared_green_mask_exact_thresholds():
    frame = np.random.default_rng(1).integers(256, size=(360, 640, 3), dtype=np.uint8)
    h, s, v = cv2.split(cv2.cvtColor(frame, cv2.COLOR_BGR2HSV))
    expected = (h >= 35) & (h <= 95) & (s >= 35) & (v >= 30)
    np.testing.assert_array_equal(green_mask(frame), expected.astype(np.uint8) * 255)


def test_parallel_clips_keep_exact_frames_and_order(video, tmp_path, monkeypatch):
    clips = [(0, 5), (7, 16), (20, 29), (31, 46)]
    write = _module().write_rally_clips
    sets = []
    for fast in ("0", "1"):
        monkeypatch.setenv("BBA_ANALYSIS_FAST", fast)
        folder = tmp_path / fast
        folder.mkdir()
        rows = write(video, folder, clips, 25, "court")
        sets.append(
            [
                (r["rally_id"], r["start_frame"], r["end_frame"], Path(r["output_path"]).read_bytes())
                for r in rows
            ]
        )
    assert sets[0] == sets[1]


def test_gpu_selection_requires_explicit_distinct_devices(monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "1,0")
    monkeypatch.delenv("BBA_ANALYSIS_FAST", raising=False)
    assert not devices()
    monkeypatch.setenv("BBA_ANALYSIS_FAST", "1")
    assert devices() == ("1", "0")
    for value in ("", "-1", "2,2", "0,"):
        monkeypatch.setenv("CUDA_VISIBLE_DEVICES", value)
        assert not devices()


def test_single_card_progress_and_temporal_order(monkeypatch):
    monkeypatch.setenv("BBA_ANALYSIS_FAST", "1")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")
    seen = []

    def process(video_path, progress_callback):
        progress_callback(1, video_path)
        return [video_path], {"status": "success"}

    results = track_rallies(
        process, [2, 5, 3], [2, 5, 3], {}, lambda n, total: seen.append(n), parallel=True
    )
    assert [group for group, _ in results] == [[2], [5], [3]]
    assert seen == sorted(seen) and seen[0] == 0 and seen[-1] == 10


def test_physics_job_order(monkeypatch):
    monkeypatch.setenv("BBA_ANALYSIS_FAST", "1")
    assert list(ordered_map(abs, [-4, 0, -2])) == [4, 0, 2]


def test_court_crop_includes_padding_and_clamped_border():
    mask = np.zeros((150, 200), np.uint8)
    mask[83:125, 80:125] = 255
    assert overlaps_court([90, 40, 111, 81], mask)
    assert not overlaps_court([4, 14, 20, 42], mask)
    mask[0, 0] = 255
    assert overlaps_court([-10, -20, -4, -8], mask)


@pytest.mark.parametrize("n", [1, 2, 7, 100, 399, 400])
def test_exact_median_no_uint8_overflow(n):
    torch = pytest.importorskip("torch")
    a = np.random.default_rng(n).integers(120, 256, (n, 1551), np.uint8)
    expected = np.median(a, axis=0).astype(np.uint8)
    for inputs in (a, torch.from_numpy(a)):
        np.testing.assert_array_equal(pixel_median(inputs, (1551,)), expected)


def test_reused_windows_preserve_original_fp32_and_padding():
    torch = pytest.importorskip("torch")
    from badminton_data_process.tracking.shuttle.tracknet import (
        HEIGHT,
        WIDTH,
        TrackNetDetector,
    )

    net = TrackNetDetector("unused", device="cpu")
    rng = np.random.default_rng(0)
    bg = rng.integers(0, 256, (3, HEIGHT, WIDTH), dtype=np.uint8)
    frames = [rng.integers(0, 256, (HEIGHT, WIDTH, 3), dtype=np.uint8) for _ in range(5)]
    for i, tensor in enumerate(net._windows(frames, bg)):
        assert torch.equal(tensor[0], torch.from_numpy(net._build_input(frames, bg, i)))


def test_stage_boundary_advances_despite_rounded_percentage(tmp_path):
    import json

    from badminton_data_process.mobile.worker import live

    (tmp_path / "manifest.json").write_text(json.dumps({"stages": [{"status": "success"}]}))
    assert live({"stage": "main_view", "progress": 9.1}, tmp_path) == ("rally_segmentation", 9.1)
    assert live({"stage": "player_tracking", "progress": 35.1}, tmp_path) == ("player_tracking", 35.1)


def test_split_fallback_distinguishes_no_boxes_from_offcourt(monkeypatch):
    from types import SimpleNamespace

    from badminton_data_process.tracking.player.detector_split import CourtPose

    frame = np.zeros((128, 160, 3), dtype=np.uint8)
    mask = np.zeros(frame.shape[:2], dtype=np.uint8)
    mask[85:100, 75:115] = 255
    called = []
    boxes = []
    obj = CourtPose.__new__(CourtPose)
    obj.net = SimpleNamespace(run=lambda *a: [[], []])
    obj.nms = SimpleNamespace(run=lambda *a: [[]])
    obj.body = SimpleNamespace(
        det_model=SimpleNamespace(preprocess=lambda f: (f, 1), postprocess=lambda *a: boxes),
        pose_model=lambda frame, bboxes: called.append(bboxes),
    )
    obj(frame, mask)
    assert called == [[]]
    called.clear()
    boxes.append((8, 8, 10, 11))
    points, scores = obj(frame, mask)
    assert len(points) == len(scores) == 0 and not called
    boxes.append((78, 85, 94, 100))
    obj(frame, mask)
    assert called == [[boxes[1]]]


def test_prepared_tracknet_frames_preserve_source_geometry(video):
    torch = pytest.importorskip("torch")
    from badminton_data_process.tracking.shuttle.background import prepare_frames

    cap = cv2.VideoCapture(str(video))
    small, median = prepare_frames(cap, (72, 44), torch.device("cpu"), video.parent)
    cap.release()
    cap = cv2.VideoCapture(str(video))
    frames = [cap.read()[1] for _ in range(46)]
    cap.release()
    np.testing.assert_array_equal(median, np.median(np.stack(frames), axis=0).astype(np.uint8))
    for frame, resized in zip(frames, small, strict=True):
        np.testing.assert_array_equal(
            cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), (72, 44)),
            cv2.cvtColor(resized, cv2.COLOR_BGR2RGB),
        )


def test_nvenc_unavailable_uses_recoverable_error(tmp_path, monkeypatch):
    from badminton_data_process.media import nv_writer

    def missing(*args, **kwargs):
        raise FileNotFoundError("ffmpeg")

    monkeypatch.setattr(nv_writer.subprocess, "Popen", missing)
    with pytest.raises(nv_writer.EncodeError):
        nv_writer.NvWriter(tmp_path / "render.mp4", 30, (320, 180))
    assert not list(tmp_path.iterdir())


def test_memory_admission_respects_gpu_allowlist(monkeypatch):
    from types import SimpleNamespace

    from badminton_data_process.tracking import parallel

    monkeypatch.setenv("CUDA_DEVICE_ORDER", "PCI_BUS_ID")
    monkeypatch.setattr(
        parallel.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout="0, 1200\n1, 8000\n2, 10000\n")
    )
    assert parallel.eligible_cards(("0", "1")) == ("1",)
    assert parallel.eligible_cards(("1", "0")) == ("1",)


def test_rejected_reason_tie_is_stable():
    from types import SimpleNamespace

    from badminton_data_process.main_view.analyze import _rejected_row

    scores = [
        SimpleNamespace(sample_frame=n, main_view_score=0.52, reject_reason=r)
        for n, r in enumerate(["low_court_score", "low_main_view_score"])
    ]
    assert _rejected_row(scores, 30, 1, 1)["reject_reason"] == "low_main_view_score"


def test_kit_sampling_matches_random_seek(video, monkeypatch):
    from badminton_data_process.mobile.match_profile import sample

    picks = {i: {"near": (6, 10, 14, 15), "far": (125, 95, 130, 110)} for i in range(0, 46, 4)}
    monkeypatch.setenv("BBA_ANALYSIS_FAST", "0")
    old = sample(video, picks)
    monkeypatch.setenv("BBA_ANALYSIS_FAST", "1")
    assert old is not None and sample(video, picks) == old


@pytest.mark.parametrize(
    "lengths", [[3] * 10, [1000, 1, 1, 1, 1, 1, 1, 1], [1, 1, 1, 1, 1, 1, 1, 1000], [11, 17, 13, 19, 23]]
)
def test_encoder_intervals_cover_whole_rallies_once(lengths):
    from badminton_data_process.media.nv_writer import intervals

    pieces = intervals([dict(start_frame=100, end_frame=100 + n) for n in lengths], 4)
    assert len(pieces) <= 4 and all(j > i for i, j in pieces)
    assert [i for start, stop in pieces for i in range(start, stop)] == list(range(len(lengths)))
