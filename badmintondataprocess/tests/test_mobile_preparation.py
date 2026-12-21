"""Admission, scheduling, failure recovery and a real packet-copy round trip."""

import hashlib
import shutil
import subprocess
from fractions import Fraction
from itertools import pairwise
from types import SimpleNamespace

import pytest
from badminton_data_process.mobile import media
from badminton_data_process.mobile import preparation as prep

VIDEO = {
    "codec_name": "h264",
    "codec_tag_string": "avc1",
    "profile": "High",
    "level": 40,
    "width": 1920,
    "height": 1080,
    "sample_aspect_ratio": "1:1",
    "field_order": "progressive",
    "pix_fmt": "yuv420p",
    "start_pts": 0,
    "duration_ts": 3003,
    "nb_frames": "3",
    "time_base": "1/30000",
    "r_frame_rate": "30000/1001",
    "avg_frame_rate": "30000/1001",
}


def test_cfr_admission():
    clock = prep.inspect_video(VIDEO)
    assert clock.copy_video and not clock.audio
    assert clock.rate == Fraction(30000, 1001)
    assert not prep.inspect_video({**VIDEO, "codec_name": "hevc"}).copy_video
    for invalid in (
        {"side_data_list": [{"rotation": 90}]},
        {"width": 1919},
        {"start_pts": 1},
        {"r_frame_rate": "30/1"},
        {"duration_ts": 3000},
        {"nb_frames": "4000000"},
    ):
        with pytest.raises(ValueError):
            prep.inspect_video({**VIDEO, **invalid})
    with pytest.raises(ValueError):
        prep.inspect_video(VIDEO, {"start_time": 1, "duration": 0.1})


def test_packet_verification_allows_b_frames():
    rows = [b"0,1001,K__", b"2002,1001,___", b"1001,1001,___"]
    clock = prep.inspect_video(VIDEO)
    prep.check_packets(rows, clock)
    for invalid in (
        rows[:2],
        rows + [rows[2]],
        rows[:2] + [b"1002,1001,___"],
        rows[:2] + [b"1001,900,___"],
        [b"0,1001,___", *rows[1:]],
        [b"0,1001,K_C", *rows[1:]],
    ):
        with pytest.raises(ValueError):
            prep.check_packets(invalid, clock)


def test_slots_and_exact_segment_boundaries(monkeypatch):
    monkeypatch.setenv("BBA_MEDIA_GPUS", "0,1")
    status = SimpleNamespace(
        stdout="0, GPU-A, 8000, 0, 0\n1, GPU-B, 3277, 0, 0\n2, GPU-C, 5000, 0, 0"
    )
    monkeypatch.setattr(prep.subprocess, "run", lambda *a, **k: status)
    clock = prep.inspect_video(VIDEO)
    assert prep.gpu_slots(clock) == ["GPU-A", "GPU-B", "GPU-A", "GPU-B"]
    status.stdout = "0, GPU-A, 2800, 0, 0\n1, GPU-B, 6000, 0, 94"
    assert prep.gpu_slots(clock) == ["GPU-A"]
    status.stdout = "0, GPU-A, 1200, 0, 0"
    assert not prep.gpu_slots(clock)
    intervals = prep.pieces(93003, 4)
    assert intervals[0][0] == 0 and intervals[-1][1] == 93003
    assert all(a[1] == b[0] for a, b in pairwise(intervals))
    assert max(b - a for a, b in intervals) - min(b - a for a, b in intervals) <= 1


def test_failed_encoder_never_publishes(tmp_path, monkeypatch):
    raw = tmp_path / "upload.bin"
    raw.write_bytes(b"video")
    target = tmp_path / "source.mp4"
    monkeypatch.setenv("BBA_MEDIA_MODE", "gpu")
    monkeypatch.setattr(prep.shutil, "which", lambda name: name)
    monkeypatch.setattr(prep, "inspect_file", lambda *_: prep.inspect_video(VIDEO))
    monkeypatch.setattr(prep, "verify_packets", lambda *_: None)
    monkeypatch.setattr(prep, "gpu_slots", lambda *_: ["GPU-A"])
    monkeypatch.setattr(
        prep.shutil, "disk_usage", lambda *_: SimpleNamespace(free=10**10)
    )

    def fail(cmd, env):
        assert "h264_nvenc" in cmd and env["CUDA_VISIBLE_DEVICES"] == "GPU-A"
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(prep, "run", fail)
    assert prep.prepare(raw, target, "mov") is None
    assert not target.exists() and list(tmp_path.iterdir()) == [raw]


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
    reason="system FFmpeg pair required",
)
def test_real_remux_and_fallback(tmp_path, monkeypatch):
    raw = tmp_path / "raw.bin"
    out = tmp_path / "source.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=30000/1001",
            "-frames:v",
            "61",
            "-c:v",
            "libx264",
            "-threads",
            "1",
            "-pix_fmt",
            "yuv420p",
            "-f",
            "mp4",
            str(raw),
        ],
        check=True,
    )

    def digest(path):
        payload = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(path),
                "-map",
                "0:v:0",
                "-c",
                "copy",
                "-f",
                "data",
                "-",
            ]
        )
        return hashlib.sha256(payload).hexdigest()

    monkeypatch.setenv("BBA_MEDIA_MODE", "auto")
    info = media.normalize(raw, out, "mov")
    assert info["preparation_method"] == "remux" and info["frame_count"] == 61
    assert digest(raw) == digest(out)
    monkeypatch.setenv("BBA_MEDIA_MODE", "gpu")
    monkeypatch.delenv("BBA_MEDIA_GPUS", raising=False)
    info = media.normalize(raw, tmp_path / "fallback.mp4", "mov")
    assert info["preparation_method"] == "cpu" and info["frame_count"] == 61
