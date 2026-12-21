"""Optional fast paths for the upload worker. Never publish an unverified timeline."""

import json
import logging
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

import cv2

LOG = logging.getLogger("bba.upload")
MAX_SECONDS = 3 * 3600
MAX_PIXELS = 16777216
TIMEOUT = 120
ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    ArithmeticError,
    subprocess.SubprocessError,
    cv2.error,
)


@dataclass(frozen=True)
class Timeline:
    rate: Fraction
    frames: int
    width: int
    height: int
    tick: int
    copy_video: bool
    copy_audio: bool
    audio: bool


def inspect_video(video, audio=None):
    """Conservative admission. Nonstandard/variable clocks take the original CPU path."""
    fps = Fraction(video["avg_frame_rate"])
    n = int(video["nb_frames"])
    width, height = int(video["width"]), int(video["height"])
    tick = 1 / (fps * Fraction(video["time_base"]))
    if not (
        video["codec_name"] in ("h264", "hevc")
        and video.get("pix_fmt") == "yuv420p"
        and video.get("sample_aspect_ratio", "1:1") == "1:1"
        and video.get("field_order") in ("progressive", "unknown")
        and not any(side.get("rotation") for side in video.get("side_data_list", []))
        and 64 <= min(width, height)
        and max(width, height) <= 4096
        and width % 2 == height % 2 == 0
        and width * height <= MAX_PIXELS
        and 1 <= fps <= 120
        and Fraction(video["r_frame_rate"]) == fps
        and 1 <= n <= MAX_SECONDS * fps
        and tick.denominator == 1
        and tick > 0
        and video["start_pts"] == 0
        and video["duration_ts"] == n * tick
    ):
        raise ValueError("Unsupported source geometry or clock")
    if audio and (
        abs(float(audio.get("start_time", 0))) > 0.1
        or abs(float(audio["duration"]) - float(n / fps)) > 0.5
    ):
        raise ValueError("Non-standard audio timeline")
    copy_video = (
        video["codec_name"] == "h264"
        and video.get("codec_tag_string") == "avc1"
        and video.get("profile") in ("High", "Main", "Baseline", "Constrained Baseline")
        and 0 < video.get("level", 0) <= 52
    )
    copy_audio = not audio or (
        audio["codec_name"] == "aac"
        and audio.get("profile") == "LC"
        and audio.get("channels") in (1, 2)
        and int(audio["sample_rate"]) in (32000, 44100, 48000)
    )
    return Timeline(
        fps, n, width, height, int(tick), copy_video, copy_audio, bool(audio)
    )


def probe_command(probe):
    return [
        probe,
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-max_pixels",
        str(MAX_PIXELS),
        "-f",
        "mov",
    ]


def inspect_file(probe, path):
    fields = (
        "stream=codec_type,codec_name,codec_tag_string,profile,level,pix_fmt,width,height,"
        "sample_aspect_ratio,field_order,avg_frame_rate,r_frame_rate,nb_frames,time_base,"
        "start_pts,duration_ts,start_time,duration,channels,sample_rate:stream_side_data=rotation"
    )
    result = subprocess.run(
        [*probe_command(probe), "-show_entries", fields, "-of", "json", str(path)],
        check=True,
        timeout=TIMEOUT,
        capture_output=True,
    )
    streams = json.loads(result.stdout)["streams"]
    videos = [v for v in streams if v["codec_type"] == "video"]
    if len(videos) != 1:
        raise ValueError("Expected one video track")
    audio = next((v for v in streams if v["codec_type"] == "audio"), None)
    return inspect_video(videos[0], audio)


def check_packets(rows, clock):
    """Check every presentation timestamp, allowing decode-order B frames."""
    seen = bytearray(clock.frames)
    for row in rows:
        pts, duration, flags = row.strip().split(b",")
        t, rem = divmod(int(pts), clock.tick)
        if (
            rem
            or not 0 <= t < clock.frames
            or seen[t]
            or int(duration) != clock.tick
            or b"C" in flags
            or b"D" in flags
            or (t == 0 and b"K" not in flags)
        ):
            raise ValueError("Non-uniform or invalid presentation timeline")
        seen[t] = 1
    if not all(seen):
        raise ValueError("Incomplete presentation timeline")


def verify_packets(probe, path, clock):
    # A temporary file avoids buffering attacker-controlled packet lists in RAM.
    with TemporaryFile() as output:
        subprocess.run(
            [
                *probe_command(probe),
                "-select_streams",
                "V:0",
                "-show_entries",
                "packet=pts,duration,flags",
                "-of",
                "csv=p=0",
                "-read_intervals",
                f"%+#{clock.frames + 1}",
                str(path),
            ],
            check=True,
            timeout=TIMEOUT,
            stdout=output,
            stderr=subprocess.DEVNULL,
        )
        output.seek(0)
        check_packets(output, clock)


def gpu_slots(clock):
    configured = os.getenv("BBA_MEDIA_GPUS", "").strip()
    if not configured:
        return []
    # Explicit upload-worker allowlist, independent of the analysis/coach GPU masks.
    allowed = {int(s) for s in configured.split(",")}
    out = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=index,uuid,memory.free,utilization.encoder,utilization.decoder",
            "--format=csv,noheader,nounits",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=6,
    )
    lanes = []
    for line in out.stdout.splitlines():
        index, uuid, free, enc, dec = (s.strip() for s in line.split(","))
        if int(index) not in allowed or max(int(enc), int(dec)) >= 85:
            continue
        per_lane = 850 if clock.width * clock.height <= 1920 * 1080 else 1800
        slots = min(2, (int(free) - 1400) // per_lane)
        if slots > 0:
            lanes.append((int(free), uuid, slots))
    lanes.sort(reverse=True)
    return [uuid for slot in range(2) for _, uuid, count in lanes if slot < count][:4]


def pieces(frames, count):
    return [(frames * i // count, frames * (i + 1) // count) for i in range(count)]


def run(cmd, env=None):
    subprocess.run(
        cmd,
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=MAX_SECONDS,
        env=env,
    )


def encode_parts(ffmpeg, raw, temp, clock, devices):
    intervals = pieces(clock.frames, len(devices))

    def encode(i):
        first, end = intervals[i]
        # Accurate input seek decodes preroll. Rebase timestamps at each segment.
        start = f"{float(first / clock.rate):.9f}"
        env = dict(os.environ, CUDA_VISIBLE_DEVICES=devices[i])
        run(
            [
                *ffmpeg,
                "-hwaccel",
                "cuda",
                "-hwaccel_device",
                "0",
                "-hwaccel_output_format",
                "cuda",
                "-max_pixels",
                str(MAX_PIXELS),
                "-threads",
                "2",
                "-f",
                "mov",
                "-ss",
                start,
                "-i",
                str(raw),
                "-map",
                "0:V:0",
                "-an",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                "-frames:v",
                str(end - first),
                "-vf",
                "setpts=PTS-STARTPTS,setsar=1",
                "-fps_mode",
                "passthrough",
                "-c:v",
                "h264_nvenc",
                "-gpu",
                "0",
                "-preset",
                "p4",
                "-profile:v",
                "high",
                "-rc",
                "vbr",
                "-cq",
                "19",
                "-b:v",
                "0",
                "-g",
                "120",
                "-bf",
                "2",
                str(temp / f"part{i}.mp4"),
            ],
            env,
        )

    with ThreadPoolExecutor(len(devices)) as pool:
        list(pool.map(encode, range(len(devices))))
    manifest = temp / "video.txt"
    manifest.write_text(
        "".join(
            f"file part{i}.mp4\nduration {float((end - first) / clock.rate):.9f}\n"
            for i, (first, end) in enumerate(intervals)
        ),
        encoding="ascii",
    )
    return ["-f", "concat", "-safe", "1", "-i", str(manifest)], [
        start for start, _ in intervals[1:]
    ]


def verify_output(probe, path, clock, seams):
    final = inspect_file(probe, path)
    if (
        not final.copy_video
        or not final.copy_audio
        or (final.frames, final.rate, final.width, final.height, final.audio)
        != (clock.frames, clock.rate, clock.width, clock.height, clock.audio)
    ):
        raise ValueError("Output metadata mismatch")
    verify_packets(probe, path, final)
    capture = cv2.VideoCapture(str(path))
    try:
        points = {0, clock.frames // 2, clock.frames - 1}
        for boundary in seams:
            points.update((boundary - 1, boundary))
        for index in sorted(points):
            if not capture.set(cv2.CAP_PROP_POS_FRAMES, index):
                raise ValueError("Output seek failed")
            ok, frame = capture.read()
            if not ok or frame.shape[:2] != (clock.height, clock.width):
                raise ValueError("Output decode failed")
    finally:
        capture.release()


def prepare(raw, target, fmt):
    mode = os.getenv("BBA_MEDIA_MODE", "cpu")
    if fmt != "mov" or mode not in ("auto", "gpu", "remux"):
        return None
    ffmpeg, probe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not (ffmpeg and probe):
        return None
    try:
        clock = inspect_file(probe, raw)
        verify_packets(probe, raw, clock)
        copy = mode != "gpu" and clock.copy_video
        if not copy and mode == "remux":
            return None
        devices = []
        if not copy:
            lanes = gpu_slots(clock)
            devices = lanes[: max(1, int(clock.frames / clock.rate) // 60)]
            if (
                not devices
                or shutil.disk_usage(target.parent).free
                < raw.stat().st_size * 10 + 1024**3
            ):
                return None
        base = [
            ffmpeg,
            "-nostdin",
            "-loglevel",
            "error",
            "-xerror",
            "-protocol_whitelist",
            "file",
        ]
        with TemporaryDirectory(dir=target.parent, prefix="prepare-") as folder:
            temp = Path(folder)
            video = temp / "checked.mp4"
            extra, seams = (
                encode_parts(base, raw, temp, clock, devices) if devices else ([], [])
            )
            # One continuous audio track avoids boundary drift and per-segment encoder delay.
            run(
                [
                    *base,
                    *extra,
                    "-max_pixels",
                    str(MAX_PIXELS),
                    "-f",
                    "mov",
                    "-i",
                    str(raw),
                    "-map",
                    "0:V:0",
                    "-map",
                    f"{int(bool(devices))}:a:0?",
                    "-map_metadata",
                    "-1",
                    "-map_metadata:s",
                    "-1",
                    "-map_chapters",
                    "-1",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "copy" if clock.copy_audio else "aac",
                    *([] if clock.copy_audio else ["-ar", "48000", "-ac", "2"]),
                    "-movflags",
                    "+faststart",
                    str(video),
                ]
            )
            verify_output(probe, video, clock, seams)
            video.replace(target)
        return {
            "width": clock.width,
            "height": clock.height,
            "fps": float(clock.rate),
            "frame_count": clock.frames,
            "duration_ms": round(1000 * clock.frames / clock.rate),
            "preparation_method": "nvenc" if devices else "remux",
            "gpu_count": len(set(devices)),
        }
    except ERRORS as exc:
        LOG.warning("Using CPU video normalization after %s", type(exc).__name__)
        return None
