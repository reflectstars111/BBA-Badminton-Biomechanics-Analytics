"""Local media helpers. Audio is supplementary and never changes a shot label."""
from __future__ import annotations

import math
from hashlib import sha256
from pathlib import Path
import subprocess
from uuid import uuid4

import cv2
from imageio_ffmpeg import get_ffmpeg_exe
import numpy as np

from badminton_data_process.core.io import read_csv_rows, read_json

RATE = 16000


def recordings(run):
    manifest = run / "manifest.json"
    source = None
    if manifest.is_file():
        for stage in read_json(manifest).get("stages", []):
            if stage.get("name") in {"main_view", "rally_segmentation"}:
                source = next((Path(p) for p in stage.get("inputs", []) if isinstance(p, str)
                               and Path(p).suffix.lower() in {".mp4", ".mov", ".avi", ".mkv"}
                               and Path(p).is_file()), None)
                if source:
                    break
    clips = {}
    for row in read_csv_rows(run / "rallies.csv" if (run / "rallies.csv").is_file() else run / "blind_segments.csv"):
        path = Path(row["output_path"])
        if not path.is_file():
            path = run / "rallies" / path.name
        clips[path.stem, str(row["rally_id"])] = dict(
            path=path, source=source, start=float(row.get("start_time") or 0),
            length=float(row.get("duration_seconds") or 0))
    return clips


def metadata(path):
    cap = cv2.VideoCapture(str(path))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        if not (math.isfinite(fps) and 0 < fps <= 1000 and math.isfinite(count) and count >= 1):
            raise ValueError("回合视频丢失或无法读取。")
        return fps, int(count)
    finally:
        cap.release()


def full_video(run, clip):
    """Encode OpenCV's mp4v rally clips for browser playback without system FFmpeg."""
    source = clip["path"].resolve()
    fps, count = metadata(source)
    stat = source.stat()
    digest = sha256(f"{source}:{stat.st_size}:{stat.st_mtime_ns}".encode()).hexdigest()[:20]
    folder = run / "outputs/coach/replays"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{digest}.mp4"
    if not path.is_file():
        temporary = folder / f"{uuid4().hex}.mp4"
        try:
            subprocess.run([get_ffmpeg_exe(), "-nostdin", "-v", "error", "-i", str(source),
                            "-an", "-vf", "scale=trunc(min(1280\\,iw)/2)*2:-2", "-c:v", "libx264",
                            "-preset", "veryfast", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                            str(temporary)], timeout=180, check=True, capture_output=True)
            temporary.replace(path)
        except (subprocess.SubprocessError, OSError) as exc:
            raise ValueError("完整回合转码失败。") from exc
        finally:
            temporary.unlink(missing_ok=True)
    return str(path), f"完整回合　{fps:.2f} fps，帧号 0 至 {count-1}。时间乘帧率可定位到附近画面。"


def read_audio(clip):
    """Use the original clock because OpenCV rally exports can be silent."""
    duration = clip["length"]
    if not duration:
        fps, length = metadata(clip["path"])
        duration = length / fps
    if not 0 < duration <= 600:
        return None
    for path, start in ((clip["source"], clip["start"]), (clip["path"], 0.)):
        if path and path.is_file():
            try:
                proc = subprocess.run([get_ffmpeg_exe(), "-nostdin", "-v", "error", "-ss", str(start),
                                       "-i", str(path.resolve()), "-t", str(duration), "-map", "0:a:0",
                                       "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=35)
                if proc.returncode == 0 and len(proc.stdout) >= RATE // 2:
                    return np.frombuffer(proc.stdout, dtype="<i2").astype(float) / 32768
            except (OSError, subprocess.TimeoutExpired):
                continue
    return None


def onsets(audio):
    """Positive spectral flux above 1 kHz, adaptive noise floor and refractory period."""
    from scipy.ndimage import median_filter
    from scipy.signal import find_peaks

    if audio is None or len(audio) < 1024:
        return np.array([])
    frames = np.lib.stride_tricks.sliding_window_view(audio, 256)[::80]
    # Chunk the FFT for long uploads.
    levels = []
    for i in range(0, len(frames), 1024):
        spectrum = np.abs(np.fft.rfft(frames[i:i+1024] * np.hanning(256)))[:, 16:112]
        levels.append(np.log1p(spectrum * 8))
    flux = np.maximum(np.diff(np.vstack(levels), axis=0), 0).mean(axis=1)
    baseline = median_filter(flux, 81)
    deviation = median_filter(np.abs(flux - baseline), 81)
    peaks, _ = find_peaks(flux, height=np.maximum(.065, baseline + 7 * deviation), distance=24)
    return (peaks + 1) * .005 + .008


def align_audio(peaks, anchors, manual_ms=None):
    """Estimate a common lag from multiple distinct, visually supported hits."""
    if manual_ms is not None:
        if not math.isfinite(manual_ms) or abs(manual_ms) > 500:
            raise ValueError("音画偏移需在正负 500 毫秒内。")
        return float(manual_ms) / 1000, "手动偏移"
    offsets = []
    used = set()
    for t in anchors:
        if len(peaks) == 0:
            break
        j = int(np.argmin(np.abs(peaks - t)))
        if abs(peaks[j] - t) <= .16 and j not in used:
            offsets.append(peaks[j] - t)
            used.add(j)
    if len(offsets) >= 3:
        center = float(np.median(offsets))
        close = [d for d in offsets if abs(d - center) <= .035]
        if len(close) >= max(3, .7 * len(anchors)):
            return float(np.median(close)), "多拍估计"
    return 0., "未校准，沿用原时间"


def inspect_audio(clip, group, manual_ms=None):
    audio = read_audio(clip)
    peaks = onsets(audio)
    if not len(peaks):
        return {"note": "无可用音轨" if audio is None else "未检出清晰瞬态声",
                "matches": {}, "extra": [], "peaks": []}
    anchors = [s.seconds for s in group if s.seconds is not None and s.label and s.side in ("near", "far")]
    lag, mode = align_audio(peaks, anchors, manual_ms)
    peaks = peaks - lag
    matches, used = {}, set()
    pairs = [(abs(float(t) - s.seconds), i, s.frame, float(t) - s.seconds)
             for s in group if s.seconds is not None
             for i, t in enumerate(peaks) if abs(t - s.seconds) <= .065]
    for _, i, frame, delta in sorted(pairs):
        if i not in used and frame not in matches:
            matches[frame] = round(delta * 1000)
            used.add(i)
    fps, count = metadata(clip["path"])
    extra = [round(float(t)*fps) for t in peaks if 0 <= round(t*fps) < count
             and all(abs(t - s.seconds) > .14 for s in group if s.seconds is not None)]
    return dict(note=f"{mode}（{lag*1000:+.0f} ms），{len(peaks)} 个瞬态声，"
                     f"{len(matches)} 拍在 ±65 ms 内匹配。邻场声和鞋声需人工排除。",
                matches=matches, extra=extra, peaks=[round(float(x), 4) for x in peaks])


def capture_check(path, corners=None):
    if not path:
        return "请先上传一段试拍录像。"
    fps, count = metadata(path)
    cap = cv2.VideoCapture(str(path))
    light, sharp = [], []
    try:
        for i in np.linspace(0, count-1, min(9, count), dtype=int):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(i))
            ok, frame = cap.read()
            if not ok:
                continue
            h, w = frame.shape[:2]
            gray = cv2.cvtColor(cv2.resize(frame, (640, max(1, round(h*640/w)))), cv2.COLOR_BGR2GRAY)
            light.append(float(gray.mean()))
            sharp.append(cv2.Laplacian(gray, cv2.CV_64F).var())
    finally:
        cap.release()
    if not light:
        raise ValueError("无法解码试拍帧。")
    tips = []
    if corners is not None and len(corners) == 8:
        p = np.array(corners, dtype=float).reshape(4, 2)
        outside = int(np.any((p < 0) | (p > 1), axis=1).sum())
        if outside:
            tips.append(f"标定显示 {outside} 个球场角点在画外，建议后移或扩大取景。")
        if abs(p[1,1] - p[0,1]) > .08 or abs(p[3,1] - p[2,1]) > .08:
            tips.append("底线两端高度差较大，检查相机水平和侧拍角度。")
        if abs(p[1,0] - p[0,0]) < .25:
            tips.append("远端底线占画面宽度不足四分之一，尝试提高机位并调整取景。")
    if fps < 40:
        tips.append("高速挥拍容易跨帧，光照允许时试拍 50 或 60 fps。")
    if min(w, h) < 720 or w < h:
        tips.append("优先横拍并提高分辨率，让远端球员占据更多像素。")
    if np.median(light) < 55 or np.median(light) > 215:
        tips.append("画面偏暗或过亮，调整曝光并避免逆光。")
    if np.median(sharp) < 65:
        tips.append("细节偏少，检查对焦、手抖和运动模糊。")
    tips.append("请在标定预览核对两侧底线、远端球员和球网上方空间，避开网柱遮挡。")
    return (f"**试拍自检**　{w} × {h}，{fps:.1f} fps，抽取 {len(light)} 帧。"
            f"亮度中位数 {np.median(light):.0f}/255，清晰度参考值 {np.median(sharp):.0f}。"
            "\n\n" + "\n".join("- " + tip for tip in tips))


def cut_video(run, samples, *, last_frames=None):
    """One clip or a synchronized pair. Pad boundaries so both contacts are at t=1 s."""
    if len(samples) not in (1, 2):
        raise ValueError("请选择一拍或两拍。")
    frames = 120
    if last_frames is not None:
        if len(samples)!=len(last_frames):
            raise ValueError("片段与结束帧数量不符。")
        for (clip, first),last in zip(samples,last_frames):
            fps,length = metadata(clip["path"])
            if not 0<=first<=last<length:
                raise ValueError("连续片段范围超出视频。")
            frames = max(frames,math.ceil((last-first)*30/fps)+60)
    folder = run / "outputs/coach/clips"
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / f"{uuid4().hex}.mp4"
    command = [get_ffmpeg_exe(), "-nostdin", "-v", "error"]
    filters = []
    for i, (clip, frame) in enumerate(samples):
        fps, length = metadata(clip["path"])
        if not 0 <= frame < length:
            raise ValueError("帧号超出回合。")
        t = frame / fps
        command.extend(["-ss", str(max(0., t-1)), "-t", str(frames/30+.2), "-i", str(clip["path"].resolve())])
        pad = max(0, 30 - round(t * 30))
        filters.append(f"[{i}:v]setpts=PTS-STARTPTS,fps=30:start_time=0,"
                       f"scale=768:432:force_original_aspect_ratio=decrease,pad=768:432:(ow-iw)/2:(oh-ih)/2,"
                         f"setsar=1,tpad=start={pad}:start_mode=clone:stop={frames}:stop_mode=clone,"
                         f"trim=end_frame={frames},setpts=PTS-STARTPTS[v{i}]")
    if len(samples) == 2:
        filters.append("[v0][v1]hstack=inputs=2[both]")
    command.extend(["-filter_complex", ";".join(filters), "-map", "[both]" if len(samples)==2 else "[v0]",
                    "-an", "-r", "30", "-fps_mode", "cfr", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", str(output)])
    try:
        subprocess.run(command, timeout=60, check=True, capture_output=True)
    except (subprocess.SubprocessError, OSError) as exc:
        output.unlink(missing_ok=True)
        raise ValueError("无法剪辑，请检查视频和 FFmpeg。") from exc
    return str(output)
