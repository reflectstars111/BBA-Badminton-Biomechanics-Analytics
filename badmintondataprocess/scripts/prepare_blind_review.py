"""Prepare blind annotation segments from a fixed-camera montage. Never approves rallies."""
import argparse
import hashlib
from pathlib import Path
import subprocess

import cv2
from imageio_ffmpeg import get_ffmpeg_exe
import numpy as np
from scipy.ndimage import median_filter
from scipy.signal import find_peaks

from badminton_data_process.core.io import write_csv_rows, write_json
from badminton_data_process.webui.coach_media import metadata


def differences(path):
    command = [get_ffmpeg_exe(), "-nostdin", "-v", "error", "-i", str(path),
               "-vf", "scale=256:144", "-vsync", "0", "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    last = None
    diffs = []
    with subprocess.Popen(command, stdout=subprocess.PIPE) as proc:
        while data := proc.stdout.read(256*144):
            current = np.frombuffer(data, dtype=np.uint8)
            if last is not None:
                diffs.append(float(cv2.absdiff(current, last).mean()))
            last = current
        if proc.wait():
            raise RuntimeError("Failed to decode video")
    return np.array(diffs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--threshold", type=float, default=2.65)
    args = parser.parse_args()
    path = args.video.resolve()
    fps, count = metadata(path)
    diff = differences(path)
    if len(diff)+1 != count:
        raise ValueError("Frame count mismatch. Supply a constant frame rate source.")
    cuts = find_peaks(diff - median_filter(diff, 11), height=args.threshold,
                      distance=max(1, round(fps*.75)))[0] + 1
    bounds = [0, *cuts.tolist(), count]
    target = args.output.resolve()
    target.mkdir(parents=True, exist_ok=False)
    clips = target / "rallies"
    clips.mkdir()
    fingerprint = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024*1024), b""):
            fingerprint.update(block)
    tag = fingerprint.hexdigest()[:12]
    command = [get_ffmpeg_exe(), "-nostdin", "-v", "error", "-i", str(path), "-an",
               "-vf", "scale=1280:-2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
               "-pix_fmt", "yuv420p", "-fps_mode", "passthrough", "-bf", "0"]
    if cuts.size:
        command.extend(["-force_key_frames", ",".join(str(int(f)/fps) for f in cuts),
                        "-f", "segment", "-segment_frames", ",".join(map(str, cuts)), "-reset_timestamps", "1",
                        "-segment_start_number", "1", str(clips / f"{tag}_%03d.mp4")])
    else:
        command.append(str(clips / f"{tag}_001.mp4"))
    subprocess.run(command, check=True)
    segments = []
    for i, (a, b) in enumerate(zip(bounds, bounds[1:]), 1):
        clip = clips / f"{tag}_{i:03d}.mp4"
        rate, length = metadata(clip)
        if length != b-a or abs(rate-fps) > .05:
            raise ValueError(f"Check segment {i}: {length} frames, expected {b-a}")
        segments.append(dict(rally_id=f"{i:03d}", start_frame=a, end_frame=b,
                             start_time=a/fps, duration_seconds=(b-a)/fps,
                             output_path=str(clip), status="unverified_segment"))
    write_csv_rows(target / "blind_segments.csv", list(segments[0]), segments)
    write_json(target / "manifest.json", dict(blind_annotation=True, source_sha256=fingerprint.hexdigest(),
              frame_interval="[start_frame,end_frame)", threshold=args.threshold,
              stages=[dict(name="main_view", status="not_evaluated", inputs=[str(path)])]))
    print(f"Prepared {len(segments)} unverified segments ({count} frames)")


if __name__ == "__main__":
    main()
