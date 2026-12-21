"""Single-pass browser-compatible render. Only the final presentation uses NVENC."""

import os
import subprocess
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from uuid import uuid4

import cv2


class EncodeError(RuntimeError):
    pass


class NvWriter:
    def __init__(self, path, fps, size):
        self.path = Path(path)
        self.temp = self.path.with_name(f".{uuid4().hex}.mp4")
        self.count = 0
        self.size = size
        self.fps = fps
        self.log = TemporaryFile()
        cmd = [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuv420p",
            "-s:v",
            f"{size[0]}x{size[1]}",
            "-framerate",
            str(Fraction(fps).limit_denominator(100000)),
            "-i",
            "pipe:0",
            "-an",
            "-vf",
            "setsar=1",
            "-gpu",
            "0",
            "-c:v",
            "h264_nvenc",
            "-preset",
            "p4",
            "-rc",
            "vbr",
            "-cq",
            "19",
            "-b:v",
            "0",
            "-movflags",
            "+faststart",
            str(self.temp),
        ]
        try:
            self.pipe = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=self.log)
        except OSError as exc:
            self.log.close()
            raise EncodeError("Cannot launch ffmpeg") from exc

    def write(self, frame):
        try:
            self.pipe.stdin.write(cv2.cvtColor(frame, cv2.COLOR_BGR2YUV_I420))
            self.count += 1
        except (OSError, cv2.error) as exc:
            raise EncodeError("NVENC input failed") from exc

    def release(self):
        try:
            self.pipe.stdin.close()
            if self.pipe.wait(timeout=90):
                self.log.seek(0)
                raise EncodeError(self.log.read(1024).decode(errors="replace"))
            cap = cv2.VideoCapture(str(self.temp))
            try:
                if (
                    not self.count
                    or int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) != self.count
                    or abs(cap.get(cv2.CAP_PROP_FPS) - self.fps) > 0.001
                    or not cap.set(cv2.CAP_PROP_POS_FRAMES, self.count - 1)
                ):
                    raise EncodeError("Unexpected demo timeline")
                ok, frame = cap.read()
                if not ok or frame.shape[1::-1] != self.size:
                    raise EncodeError("Incomplete demo")
            finally:
                cap.release()
            os.replace(self.temp, self.path)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise EncodeError("NVENC export failed") from exc
        finally:
            if self.pipe.poll() is None:
                self.pipe.kill()
                self.pipe.wait()
            self.log.close()
            self.temp.unlink(missing_ok=True)


def intervals(rows, lanes):
    """Balance frame counts while keeping each complete rally on one encoder."""
    from bisect import bisect_left
    from itertools import accumulate

    cumulative = list(accumulate((int(r["end_frame"]) - int(r["start_frame"]) for r in rows), initial=0))
    boundaries = [0]
    for n in range(1, lanes):
        edge = bisect_left(cumulative, cumulative[-1] * n / lanes)
        if boundaries[-1] < edge < len(rows):
            boundaries.append(edge)
    boundaries.append(len(rows))
    return list(zip(boundaries, boundaries[1:]))


def _part(options, bounds, dest, card):
    from badminton_data_process.visualization.demo import render_demo

    os.environ["CUDA_VISIBLE_DEVICES"] = card
    return render_demo(output_video=dest, writer_factory=NvWriter, rally_range=bounds, **options)


def render_browser(target, options, callback):
    import logging
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor, as_completed

    from badminton_data_process.core.io import read_csv_rows, read_json, write_json
    from badminton_data_process.mobile.preparation import (
        ERRORS,
        inspect_file,
        verify_output,
    )
    from badminton_data_process.tracking.parallel import devices, eligible_cards
    from badminton_data_process.visualization.demo import render_demo

    def progress(n, total):
        if callback:
            callback("demo_rendering", n, total)

    cards = eligible_cards(devices())
    rows = read_csv_rows(options["rallies_csv"])[: options["max_rallies"]]
    if not cards:
        raise EncodeError("No eligible GPU for demo")
    if len(rows) >= 8 and len(cards) == 2:
        try:
            parts = intervals(rows, 4)
            with TemporaryDirectory(dir=target.parent) as tmp:
                work = Path(tmp)
                paths = [work / f"part{i}.mp4" for i in range(len(parts))]
                with ProcessPoolExecutor(
                    max_workers=len(parts), mp_context=multiprocessing.get_context("spawn")
                ) as pool:
                    jobs = [
                        pool.submit(_part, options, bounds, paths[i], cards[i % len(cards)])
                        for i, bounds in enumerate(parts)
                    ]
                    done = 0
                    for job in as_completed(jobs):
                        done += job.result()["rallies"]
                        progress(done, len(rows) + 1)
                entries, seams, segments = [], [], []
                total = 0
                for path in paths:
                    record = read_json(path.with_suffix(".timeline.json"))
                    if total:
                        seams.append(total)
                    else:
                        fps = record["fps"]
                    if record["fps"] != fps:
                        raise EncodeError("Inconsistent demo frame rates")
                    segments.extend(record["segments"])
                    count = sum(r["frames"] for r in record["segments"])
                    entries.append(f"file {path.name}\nduration {count / fps:.9f}\n")
                    total += count
                expected = [
                    dict(rally_id=r["rally_id"], frames=int(r["end_frame"]) - int(r["start_frame"]))
                    for r in rows
                ]
                if segments != expected:
                    raise EncodeError("Unexpected rally sequence")
                manifest = work / "parts.txt"
                manifest.write_text("".join(entries), encoding="ascii")
                merged = work / "render.mp4"
                subprocess.run(
                    [
                        "ffmpeg",
                        "-nostdin",
                        "-v",
                        "error",
                        "-f",
                        "concat",
                        "-safe",
                        "1",
                        "-i",
                        str(manifest),
                        "-c",
                        "copy",
                        "-movflags",
                        "+faststart",
                        str(merged),
                    ],
                    check=True,
                    timeout=300,
                )
                clock = inspect_file("ffprobe", merged)
                if clock.frames != total or abs(float(clock.rate) - fps) > 0.001:
                    raise EncodeError("Merged demo timing mismatch")
                verify_output("ffprobe", merged, clock, seams)
                os.replace(merged, target)
                write_json(target.with_suffix(".timeline.json"), dict(fps=fps, segments=segments))
                print(f"Verified NVENC demo: {len(parts)} parts, {total} frames, seams={seams}")
                return
        except ERRORS + (RuntimeError,):
            logging.getLogger(__name__).exception("Retrying demo on one encoder")
    render_demo(output_video=target, writer_factory=NvWriter, progress=progress, **options)
