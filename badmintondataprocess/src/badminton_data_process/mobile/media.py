"""Normalize to one seekable timeline. Only registered objects leave storage."""

import json
import shutil
import subprocess
from pathlib import Path
from time import time

import cv2
from imageio_ffmpeg import get_ffmpeg_exe

from ..webui.coach_media import capture_check, metadata
from ..webui.court_annotation import (
    apply_manual_annotation,
    format_reference_points,
    preview_with_index,
)
from . import identity, preparation
from .store import Problem, dump, owned, uid

FORMATS = {".mov": "mov", ".mp4": "mov", ".mkv": "matroska", ".avi": "avi"}
MAX_SECONDS = preparation.MAX_SECONDS


def normalize(src, target, fmt):
    accelerated = preparation.prepare(src, target, fmt)
    if accelerated is not None:
        return accelerated
    # Explicit demuxer prevents playlist/network inputs. Strip non-media tracks and metadata.
    # Large match videos are encoded by the separate, single-consumer upload worker.
    large = src.stat().st_size > 90 * 1024**2
    cmd = [
        get_ffmpeg_exe(),
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-protocol_whitelist",
        "file",
        "-max_pixels",
        "16777216",
        "-threads",
        "3",
        "-f",
        fmt,
        "-i",
        str(src),
        "-t",
        str(MAX_SECONDS + 2),
        "-map",
        "0:V:0",
        "-map",
        "0:a:0?",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-vf",
        "scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1",
        "-fps_mode",
        "cfr",
        "-c:v",
        "libx264",
        "-crf",
        "17",
        "-threads",
        "8" if large else "3",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        str(target),
    ]
    try:
        subprocess.run(
            cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=MAX_SECONDS if large else 3600
        )
        hz, n = metadata(target)
        cap = cv2.VideoCapture(str(target))
        try:
            ok, frame = cap.read()
            if not ok:
                raise ValueError
            h, w = frame.shape[:2]
        finally:
            cap.release()
        if n / hz > MAX_SECONDS or not 1 <= hz <= 240 or min(w, h) < 64 or max(w, h) > 8192:
            raise ValueError
    except (subprocess.SubprocessError, ValueError, cv2.error):
        raise Problem(422, "INVALID_VIDEO", "无法解码视频，或时长、尺寸、帧率超出支持范围。") from None
    return {
        "width": w, "height": h, "fps": hz, "frame_count": n, "duration_ms": round(1000 * n / hz),
        "preparation_method": "cpu", "gpu_count": 0,
    }


def ingest(store, owner, file):
    name = (file.filename or "").replace("\\", "/").split("/")[-1]
    fmt = FORMATS.get(Path(name).suffix.lower())
    if not fmt:
        raise Problem(415, "UNSUPPORTED_MEDIA", "请上传 MP4、MOV、MKV 或 AVI。")
    if file.size is None or file.size > store.max_bytes:
        raise Problem(413, "TOO_LARGE", "视频超过上传限制。")
    upload, key = uid("u"), uid("m")
    folder = store.folder(upload)
    folder.mkdir(mode=0o700)
    try:
        raw = folder / "upload.bin"
        with raw.open("xb") as out:
            shutil.copyfileobj(file.file, out, 1024**2)
        video = folder / "source.mp4"
        info = normalize(raw, video, fmt)
        if raw.stat().st_size in identity.SIZES:
            key_hash = identity.sha(raw)
            if key_hash in identity.CLIPS:
                info["known_clip"] = key_hash
        raw.unlink()
        info.update(
            upload_id=upload,
            file_name=name[:200],
            media_url="/api/v1/media/" + key,
            retention_days=store.retention_days,
        )
        with store.connect(True) as db:
            db.execute(
                "INSERT INTO uploads VALUES(?,?,?,?,?)", (upload, owner, int(time()), dump(info), key)
            )
            store.register_media(db, owner, upload, video, key=key)
        return info
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def preview(store, owner, upload, kind, view, frame, image_format="png"):
    result = _preview(store, owner, upload, kind, view, frame)
    if image_format != "jpeg":
        return result
    # Keep the original PNG as the canonical image for validating manual annotations.
    name = result["preview_id"] + ".jpg"
    with store.connect(True) as db:
        owned(db, "previews", result["preview_id"], owner)
        cached = db.execute("SELECT id FROM media WHERE owner=? AND upload=? AND path=?",
                            (owner, upload, name)).fetchone()
        if cached:
            url = "/api/v1/media/" + cached[0]
        else:
            directory = store.folder(upload)
            bgr = cv2.imread(str(directory / (result["preview_id"] + ".png")))
            if bgr is None or not cv2.imwrite(str(directory / name), bgr, [cv2.IMWRITE_JPEG_QUALITY, 84]):
                raise Problem(422, "PREVIEW_FAILED", "生成标定预览失败。")
            url = store.register_media(db, owner, upload, directory / name, "image/jpeg")
    return {**result, "image_url": url}


def _preview(store, owner, upload, kind, view, frame):
    with store.connect() as db:
        info = json.loads(owned(db, "uploads", upload, owner)["info"])
        for saved in db.execute("SELECT frame, info FROM previews WHERE upload=? AND owner=? AND kind=? AND view=?",
                                (upload, owner, kind, view)):
            previous = json.loads(saved["info"])
            if saved["frame"] == frame or (frame is None and previous.get("auto_selected")):
                return previous
    if frame is not None and frame >= info["frame_count"]:
        raise Problem(422, "BAD_FRAME", "预览帧超出视频范围。")
    folder = store.folder(upload)
    src = folder / "source.mp4"
    try:
        _, rgb, points, _, index = preview_with_index(src, view, frame)
        advice = capture_check(src, points)
    except (RuntimeError, ValueError, cv2.error):
        raise Problem(422, "PREVIEW_FAILED", "无法解码代表帧，请更换位置。") from None
    key = uid("p")
    image = folder / (key + ".png")
    with store.connect(True) as db:
        owned(db, "uploads", upload, owner)
        old = db.execute(
            "SELECT info FROM previews WHERE upload=? AND kind=? AND view=? AND frame=?",
            (upload, kind, view, index),
        ).fetchone()
        if old:
            existing = json.loads(old["info"])
            if frame is None:
                existing["auto_selected"] = True
                db.execute("UPDATE previews SET info=? WHERE id=?", (dump(existing), existing["preview_id"]))
            return existing
        if db.execute("SELECT count(*) FROM previews WHERE upload=?", (upload,)).fetchone()[0] >= 32:
            raise Problem(409, "PREVIEW_LIMIT", "请复用已有代表帧。")
        if not cv2.imwrite(str(image), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)):
            raise OSError("image write failed")
        url = store.register_media(db, owner, upload, image, "image/png")
        result = dict(
            preview_id=key,
            auto_selected=frame is None,
            upload_id=upload,
            input_kind=kind,
            view_kind=view,
            frame=index,
            width=rgb.shape[1],
            height=rgb.shape[0],
            reference_points=points,
            image_url=url,
            media_url=info["media_url"],
            warnings=advice.split("\n- ")[1:],
            capture_check=advice.split("\n")[0],
        )
        db.execute(
            "INSERT INTO previews VALUES(?,?,?,?,?,?,?)",
            (key, owner, upload, kind, view, index, dump(result)),
        )
    return result


def validate_preview(store, owner, params):
    with store.connect() as db:
        p = owned(db, "previews", params.preview_id, owner)
    if (p["upload"], p["kind"], p["view"]) != (params.upload_id, params.input_kind, params.view_kind):
        raise Problem(422, "PREVIEW_MISMATCH", "素材或机位已改变，请重新预览。")
    image = cv2.imread(str(store.folder(p["upload"]) / (p["id"] + ".png")))
    try:
        apply_manual_annotation(
            cv2.cvtColor(image, cv2.COLOR_BGR2RGB),
            format_reference_points(params.reference_points),
            p["view"],
        )
    except (cv2.error, ValueError, RuntimeError):
        raise Problem(422, "INVALID_COURT", "请按左上、右上、右下、左下核对球场边线。") from None
