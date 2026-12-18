"""Project stored tracking observations and actual rendering order into mobile reports."""
from collections import defaultdict
import json
import math
from pathlib import Path
import re

from ..core.io import read_csv_rows, read_json
from .schemas import Report


def charts(urls, rallies, scope):
    sides = {"near_only": "near", "far_only": "far", "dual_side": "both"}
    players = sides.get(scope, "unknown")
    keys = {r["rally_id"] for r in rallies}
    for name, url in urls.items():
        rid, side, metric = None, "unknown", name
        match = re.fullmatch(r"player_rally_(.+)_topdown_trajectory", name)
        if match and match[1] in keys:
            rid, side, metric = match[1], players, "trajectory"
        elif name in ("player_near_standardized_halfcourt_heatmap", "player_far_standardized_halfcourt_heatmap"):
            side, metric = name.split("_")[1], "heatmap"
        elif name.startswith("shuttle_"):
            side = "none"
        elif name in ("player_movement_topdown", "player_smoothing_gain", "player_track_rows",
                      "player_standardized_fullcourt_split_compare"):
            side = players
        group = "rally" if rid else "unknown" if side == "unknown" else "match"
        yield dict(key=name, url=url, side=side, rally_id=rid, scope=group, metric=metric)


def quality(coverage, calibration, duration_ms):
    """A completeness score, not a probability of a correct tactical decision."""
    reasons = []
    if calibration is not True:
        reasons.append("缺少标定记录" if calibration is None else "球场标定未通过")
    for key, label in (("near", "近端"), ("far", "远端"), ("shuttle", "羽毛球")):
        value = coverage[key]
        if value is None:
            reasons.append(f"{label}缺少观测统计")
        elif value < 0.8:
            reasons.append(f"{label}有效观测覆盖率为 {value:.1%}")
    score, grade = None, "unavailable"
    if calibration is True and None not in coverage.values():
        # Conservative for two-sided analysis. Do not count interpolated positions.
        score = math.floor(100 * min(coverage.values()) + 1e-8)
        grade = "good" if score >= 80 else "review" if score >= 50 else "poor"
    confidence = "unknown"
    if score is not None:
        confidence = {"good": "high", "review": "medium", "poor": "low"}[grade]
        if duration_ms < 3000:
            confidence = "low"
            reasons.append("片段短于三秒，不宜概括打法")
    return dict(score=score, grade=grade, confidence=confidence,
                reasons=reasons or ["双方及球的有效观测覆盖率均达到 80%"],
                coverage=coverage, calibration_ok=calibration)


def add_quality(run, rallies):
    annotations = run / "annotations"
    calibration = {row["video_stem"]: row["status"] == "success"
                   for row in read_csv_rows(annotations / "court_calibration_summary.csv")}
    by_rally = defaultdict(dict)
    for kind in ("player", "shuttle"):
        for row in read_csv_rows(annotations / f"{kind}_smoothing_summary.csv"):
            by_rally[row["rally_id"]][row.get("player_id", "shuttle")] = row
    stems = {row["rally_id"]: Path(row["output_path"]).stem for row in read_csv_rows(run / "rallies.csv")}
    for rally in rallies:
        rid = rally["rally_id"]
        count = rally["source_end_frame"] - rally["source_start_frame"]
        coverage = {}
        for key in ("near", "far", "shuttle"):
            row = by_rally[rid].get(key, {})
            try:
                valid = int(row["source_valid_rows"])
                coverage[key] = valid / count if 0 <= valid <= int(row["rows"]) <= count and count else None
            except (KeyError, ValueError, TypeError):
                coverage[key] = None
        rally["quality"] = quality(coverage, calibration.get(stems.get(rid)), rally["duration_ms"])


def unavailable(reason):
    return dict(status="unavailable", reason=reason, source_fps=None, analysis_fps=None, segments=[])


def timeline(rallies, rendered, fps, frames):
    if not rallies or not rendered or not math.isfinite(fps) or fps <= 0:
        return unavailable("没有可验证的成片帧记录")
    by_id = {r["rally_id"]: r for r in rallies}
    cursor, previous_end, segments = 0, 0, []
    source_fps = rallies[0]["fps"]
    for row in rendered:
        rid, count = row["rally_id"], row["frames"]
        rally = by_id.get(rid)
        if not rally or rally["fps"] != source_fps or source_fps <= 0 or count <= 0:
            return unavailable("回合或帧率记录不一致")
        start = rally["source_start_frame"]
        if start < previous_end or start + count > rally["source_end_frame"]:
            return unavailable("回合区间重叠或超出原片范围")
        segments.append(dict(
            rally_id=rid, source_start_frame=start, source_end_frame=start + count,
            analysis_start_frame=cursor, analysis_end_frame=cursor + count,
            source_start_ms=round(start * 1000 / source_fps),
            source_end_ms=round((start + count) * 1000 / source_fps),
            analysis_start_ms=round(cursor * 1000 / fps),
            analysis_end_ms=round((cursor + count) * 1000 / fps),
        ))
        cursor += count
        previous_end = start + count
    if cursor != frames:
        return unavailable("成片帧数与渲染记录不一致")
    return dict(status="verified", reason=None, segments=segments, source_fps=source_fps, analysis_fps=fps)


def video_timeline(video, rallies, *, legacy=False):
    import cv2

    if not video or not video.is_file():
        return unavailable("没有分析成片")
    cap = cv2.VideoCapture(str(video))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    finally:
        cap.release()
    for ext in (".opencv.timeline.json", ".timeline.json"):
        path = video.with_suffix(ext)
        if path.is_file():
            info = read_json(path)
            if not math.isclose(info["fps"], fps, abs_tol=0.01):
                return unavailable("成片帧率与渲染记录不一致")
            return timeline(rallies, info["segments"], fps, frames)
    # The previous renderer also wrote a single frame per source frame. No
    # reconstruction for edits, multiple rallies or incomplete decodes.
    if legacy and len(rallies) == 1:
        r = rallies[0]
        if (frames == r["source_end_frame"] - r["source_start_frame"]
                and math.isclose(r["fps"], fps, abs_tol=0.01)):
            return timeline(rallies, [dict(rally_id=r["rally_id"], frames=frames)], fps, frames)
    return unavailable("缺少逐回合渲染记录")


def seek(mapping, track, ms):
    other = "analysis" if track == "source" else "source"
    for s in (mapping or {}).get("segments", []):
        start, end = s[track + "_start_ms"], s[track + "_end_ms"]
        if start <= ms < end:
            a, b = s[other + "_start_ms"], s[other + "_end_ms"]
            target = min(b - 1, a + round((ms - start) * (b - a) / (end - start)))
            return {"mapped": True, "rally_id": s["rally_id"], track + "_ms": ms,
                    other + "_ms": target, "reason": None}
    return dict(mapped=False, rally_id=None, source_ms=None, analysis_ms=None,
                reason=(mapping or {}).get("reason") or "此时间点没有对应画面")


def enrich(report, run, video, *, legacy=False):
    rallies = report["rallies"]
    report["chart_metadata"] = list(charts(report["charts"], rallies, report["scope"]))
    report["timeline"] = video_timeline(video, rallies, legacy=legacy)
    add_quality(run, rallies)


def upgrade(store):
    """Only enrich stored projections. Preserve action history, IDs, media and retention."""
    from .reports import run_path

    with store.connect() as db:
        ids = [r[0] for r in db.execute("SELECT id FROM jobs WHERE revision > 0")]
    count = 0
    for key in ids:
        with store.connect() as db:
            job = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
            if not job:
                continue
            report = json.loads(job["report"])
            if report.get("timeline") is not None:
                continue
            media_id = (report.get("analysis_video_url") or "").split("/")[-1]
            media = db.execute("SELECT path FROM media WHERE id=? AND upload=? AND owner=?",
                               (media_id, job["upload"], job["owner"])).fetchone()
        run = run_path(store, job)
        video = (store.folder(job["upload"]) / media[0]).resolve() if media else None
        if video and not video.is_relative_to(run):
            raise ValueError("Media outside analysis run")
        enrich(report, run, video, legacy=True)
        data = Report.model_validate(report).model_dump_json()
        with store.connect(True) as db:
            count += db.execute("UPDATE jobs SET report=? WHERE id=? AND revision=? AND report=?",
                                (data, key, job["revision"], job["report"])).rowcount
    return count
