from __future__ import annotations

import argparse
import hashlib
import subprocess
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

from badminton_data_process.core.paths import discover_project_root
from badminton_data_process.analysis.biomechanics.review import export_action_event_review
from badminton_data_process.analysis.biomechanics.bst import STROKE_GROUP_LABELS
from badminton_data_process.core.run import make_run_id
from badminton_data_process.core.schemas import STAGE_ORDER
from badminton_data_process.tactics.agent import review
from badminton_data_process.webui.tactical_review import render_review
from badminton_data_process.webui.adapter import (
    WebAnalysisRequest,
    read_run_state,
    submit_web_analysis,
)
from badminton_data_process.webui.court_annotation import (
    MODEL_LINE_LABELS,
    accept_auto_annotation,
    add_clicked_model_line,
    apply_manual_annotation,
    clear_manual_annotation,
    format_reference_points,
    prepare_court_preview,
)
from badminton_data_process.webui.styles import INITIAL_WEBUI_CSS
from badminton_data_process.webui.stroke_fallback import LABELS, SERVES, predict_missing, save_feedback
from badminton_data_process.webui.stroke_review import contact_preview, feedback_choices, review_candidates
from badminton_data_process.webui.trajectory_viewer import build_trajectory_viewer, viewer_data

INPUT_LABELS = {
    "未裁切：包含采访、回放或切镜头": "uncut",
    "已裁切：仅包含实际打球片段": "clipped",
}


def prepare_browser_video(video_path: str | None) -> str | None:
    """Create an H.264 preview for browser-incompatible uploaded videos."""

    if not video_path:
        return None
    import cv2

    source = Path(video_path)
    capture = cv2.VideoCapture(str(source))
    if not capture.isOpened():
        return str(source)
    try:
        codec = int(capture.get(cv2.CAP_PROP_FOURCC) or 0)
    finally:
        capture.release()
    codec_name = "".join(chr((codec >> (8 * index)) & 0xFF) for index in range(4)).strip().lower()
    if codec_name not in {"mp4v", "fmp4", "divx", "xvid"}:
        return str(source)

    identity = hashlib.sha256(str(source.resolve()).encode("utf-8")).hexdigest()[:20]
    preview_path = source.parent / f"{identity}_browser.mp4"
    if preview_path.is_file() and preview_path.stat().st_mtime >= source.stat().st_mtime:
        return str(preview_path)
    try:
        import imageio_ffmpeg

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError as exc:
        raise RuntimeError("生成浏览器视频预览需要 imageio-ffmpeg") from exc
    subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
         "-an", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         "-movflags", "+faststart", str(preview_path)],
        check=True,
        capture_output=True,
        text=True,
    )
    return str(preview_path)
VIEW_LABELS = {
    "俯视 / 标准转播视角": "overhead",
    "低视角 / 侧面固定机位": "low",
}

STAGE_LABELS = {
    "main_view": "主视角检测与素材清洗",
    "rally_segmentation": "有效回合切分",
    "court_calibration": "白色边线与球场标定",
    "player_tracking": "球员检测与骨骼跟踪",
    "shuttle_tracking": "羽毛球跟踪",
    "trajectory_smoothing": "轨迹平滑与异常插值过滤",
    "visualization": "热力图与轨迹图生成",
    "tactical_analysis": "战术与统计分析",
    "biomechanics_analysis": "骨骼动作与二维运动学分析",
    "shuttle_reconstruction_3d": "羽毛球三维轨迹重建",
    "demo_rendering": "最终分析视频渲染",
}
TOTAL_PIPELINE_STAGES = len(STAGE_ORDER)

# Relative GPU/CPU cost learned from the current pipeline shape. The estimate
# is calibrated with completed stages from the active run, so it adapts to the
# uploaded video and machine instead of promising a fixed global speed.
STAGE_ETA_WEIGHTS = {
    "main_view": 0.08,
    "rally_segmentation": 0.05,
    "court_calibration": 0.04,
    "player_tracking": 0.27,
    "shuttle_tracking": 0.30,
    "trajectory_smoothing": 0.04,
    "visualization": 0.06,
    "tactical_analysis": 0.05,
    "biomechanics_analysis": 0.05,
    "shuttle_reconstruction_3d": 0.05,
    "demo_rendering": 0.06,
}

_ACTIVE_WEBUI_RUN: dict[str, Any] | None = None
_ACTIVE_WEBUI_RUN_LOCK = threading.Lock()

PLAYER_COLUMNS = [
    "场地角色", "回合数", "有效帧", "跟踪覆盖率", "骨骼有效率",
    "总移动距离(m)", "平均速度(m/s)", "最高速度(m/s)",
    "末个有效步速度(m/s)", "平均重心相对高度", "前场占比", "中场占比", "后场占比",
]
RALLY_PLAYER_COLUMNS = [
    "回合", "场地角色", "有效帧", "跟踪覆盖率", "骨骼有效率", "移动距离(m)",
    "平均速度(m/s)", "最高速度(m/s)", "末个有效步速度(m/s)", "平均重心相对高度",
]
SHUTTLE_COLUMNS = [
    "回合", "有效观测帧", "可见率", "平均图像速度(px/s)", "最高图像速度(px/s)",
    "末个有效步速度(px/s)", "平均屏幕对角线/秒",
]

ACTION_COLUMNS = [
    "回合", "事件", "球员", "候选帧", "回合内时间 (秒)", "候选置信度", "证据", "球种",
    "分类置信度", "平均支撑宽度", "身体偏移 RMS", "躯干摆动(°)",
    "膝角差(°)", "候选帧左肘(°)", "右肘(°)", "左肩(°)", "右肩(°)",
    "左膝(°)", "右膝(°)", "躯干倾角(°)", "窗口路径(m)", "最高步速(m/s)",
    "回位时间(s)", "分析资格",
]
PHASE_COLUMNS = [
    "回合", "事件", "球员", "阶段", "帧区间", "时长(s)", "置信度",
    "运动侧候选", "边界证据",
]


def _number(value: Any, digits: int = 2) -> str:
    if value is None or value == "":
        return "—"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def _percent(value: Any) -> str:
    if value is None or value == "":
        return "—"
    try:
        return f"{float(value) * 100.0:.1f}%"
    except (TypeError, ValueError):
        return "—"


def player_overview_table(report: dict[str, Any]) -> list[list[str]]:
    return [
        [
            row.get("player_id", ""), str(row.get("rallies", 0)), str(row.get("valid_frames", 0)),
            _percent(row.get("tracking_coverage_ratio")), _percent(row.get("pose_valid_ratio")),
            _number(row.get("total_distance_m")), _number(row.get("average_speed_m_s")),
            _number(row.get("maximum_speed_m_s")), _number(row.get("current_speed_m_s")),
            _percent(row.get("average_body_center_height_ratio")),
            _percent(row.get("front_court_ratio")), _percent(row.get("mid_court_ratio")),
            _percent(row.get("back_court_ratio")),
        ]
        for row in report.get("players", [])
    ]


def player_rally_table(report: dict[str, Any]) -> list[list[str]]:
    return [
        [
            str(row.get("rally_id", "")), row.get("player_id", ""), str(row.get("valid_frames", 0)),
            _percent(row.get("tracking_coverage_ratio")), _percent(row.get("pose_valid_ratio")),
            _number(row.get("total_distance_m")), _number(row.get("average_speed_m_s")),
            _number(row.get("maximum_speed_m_s")), _number(row.get("current_speed_m_s")),
            _percent(row.get("average_body_center_height_ratio")),
        ]
        for row in report.get("player_rallies", [])
    ]


def shuttle_rally_table(report: dict[str, Any]) -> list[list[str]]:
    return [
        [
            str(row.get("rally_id", "")), str(row.get("valid_observed_frames", 0)),
            _percent(row.get("visibility_ratio")), _number(row.get("average_image_speed_px_s"), 1),
            _number(row.get("maximum_image_speed_px_s"), 1),
            _number(row.get("current_image_speed_px_s"), 1),
            _number(row.get("average_screen_diagonals_s"), 3),
        ]
        for row in report.get("shuttle_rallies", [])
    ]


def action_event_table(report: dict[str, Any]) -> list[list[str]]:
    events = report.get("biomechanics", {}).get("events", [])
    first_events = {}
    for event in events:
        group = event.get("video_stem"), event.get("rally_id")
        frame = int(event["candidate_frame"])
        first_events[group] = min(first_events.get(group, frame), frame)
    return [
        [
            str(row.get("rally_id", "")),
            str(row.get("event_id", "")),
            str(row.get("player_id", "")),
            str(row.get("candidate_frame", "")),
            _number(row.get("candidate_timestamp"), 2),
            _number(row.get("candidate_score"), 3),
            str(row.get("evidence_source", "")),
            "未分类" if row.get("classification_reject_reason") == "classifier_not_configured"
            else "无法判定" if row.get("stroke_class") in SERVES
            and int(row["candidate_frame"]) != first_events[row.get("video_stem"), row.get("rally_id")]
            else STROKE_GROUP_LABELS.get(str(row.get("stroke_class")), ("无法判定", ""))[0],
            _number(row.get("classification_confidence"), 3),
            _number(row.get("mean_support_width_ratio"), 3),
            _number(row.get("body_support_offset_rms"), 3),
            _number(row.get("trunk_sway_std_deg"), 2),
            _number(row.get("mean_knee_asymmetry_deg"), 2),
            _number(row.get("candidate_left_elbow_angle_deg"), 2),
            _number(row.get("candidate_right_elbow_angle_deg"), 2),
            _number(row.get("candidate_left_shoulder_angle_deg"), 2),
            _number(row.get("candidate_right_shoulder_angle_deg"), 2),
            _number(row.get("candidate_left_knee_angle_deg"), 2),
            _number(row.get("candidate_right_knee_angle_deg"), 2),
            _number(row.get("candidate_trunk_lean_deg"), 2),
            _number(row.get("event_path_distance_m"), 2),
            _number(row.get("max_footwork_speed_m_s"), 2),
            _number(row.get("recovery_time_s"), 2),
            f"稳定性:{row.get('stability_eligibility', '—')} / 步法:{row.get('footwork_eligibility', '—')}",
        ]
        for row in events
    ]


def stroke_overview_rows(report: dict[str, Any], shots: list[dict]) -> list[list[str]]:
    events = report.get("biomechanics", {}).get("events", [])
    matched = {(shot["stem"], shot["rally"], shot["event_id"]) for shot in shots if shot["event_id"]}
    rows = [
        [shot["rally"], _number(shot["first_frame"] / shot["fps"] if shot.get("fps")
                                else shot.get("seconds"), 2), shot["player"],
         shot["label"], _number(shot["confidence"], 3), shot["source"] or "—"]
        for shot in shots
    ]
    for event, row in zip(events, action_event_table(report)):
        if (event.get("video_stem"), event.get("rally_id"), event.get("event_id")) not in matched:
            source = "—"
            if event.get("classification_eligibility") == "eligible" and event.get("stroke_class") and (
                event["stroke_class"] not in SERVES or row[7] != "无法判定"
            ):
                row[7] = STROKE_GROUP_LABELS.get(event["stroke_class"],
                                               (event.get("stroke_class_zh") or row[7], ""))[0]
                source = "BST" if str(event.get("model_id", "")).startswith("BST/") else "已有分类"
            rows.append([*(row[i] for i in (0, 4, 2, 7, 8)), source])
    return sorted(rows, key=lambda row: (str(row[0]), float(row[1]) if row[1] != "—" else float("inf")))


def swing_phase_table(report: dict[str, Any]) -> list[list[str]]:
    return [
        [
            str(row.get("rally_id", "")),
            str(row.get("event_id", "")),
            str(row.get("player_id", "")),
            str(row.get("phase") or row.get("phase_reject_reason", "")),
            str(row.get("frame_interval", "")),
            _number(row.get("duration_seconds"), 3),
            _number(row.get("phase_confidence"), 3),
            str(row.get("motion_side_candidate", "")),
            str(row.get("boundary_evidence", "")),
        ]
        for row in report.get("biomechanics", {}).get("phases", [])
    ]


def report_summary_markdown(report: dict[str, Any]) -> str:
    match = report.get("match", {})
    shuttle = report.get("shuttle", {})
    speed_report = report.get("shot_speed", {})
    shot_lines = ""
    if speed_report:
        shot_lines = "\n\n### 离拍初速（实验估计）\n\n"
        estimated = [shot for shot in speed_report.get("shots", []) if shot.get("status") == "estimated"]
        if estimated:
            shot_lines += "| 回合 | 击球时刻 | 球员 | 初速 km/h | 时间敏感性范围 km/h |\n|---|---|---|---|---|\n"
            for shot in estimated:
                low = shot.get("sensitivity_low_kmh")
                high = shot.get("sensitivity_high_kmh")
                sensitivity = f"{float(low):.0f}–{float(high):.0f}" if low is not None and high is not None else "—"
                shot_lines += (
                    f"| {shot['rally_id']} | {float(shot['contact_timestamp']):.2f}s | {shot['player_id']} | "
                    f"{float(shot['speed_kmh']):.0f} | {sensitivity} |\n"
                )
        else:
            shot_lines += "本次没有满足测速条件的击球。\n"
            reasons = sorted({shot.get("reason", "") for shot in speed_report.get("shots", [])})
            if reasons:
                shot_lines += "\n拒绝原因：" + ", ".join(f"`{reason}`" for reason in reasons) + "。\n"
        shot_lines += f"\n已估计 {len(estimated)} 拍，拒绝 {speed_report.get('rejected_shots', 0)} 拍。尚未经雷达或同步高速摄影验证；范围表示拟合与击球时间敏感性，不是准确度保证。"
        if not estimated:
            tracknet_peaks = [
                float(row["maximum_image_speed_px_s"])
                for row in report.get("shuttle_rallies", [])
                if row.get("maximum_image_speed_px_s") not in (None, "")
            ]
            if tracknet_peaks:
                peak_kmh = max(tracknet_peaks) * 3.6 / 100.0
                shot_lines += (
                    f"\n\n### TrackNet 速度（屏幕速度换算）\n\n"
                    f"本次严格出拍拟合未通过，TrackNet 检测到的最高速度为 **{peak_kmh:.1f} km/h**。"
                    "该值为图像速度换算，不等同于经过三维标定的真实出拍速度。"
                )
    return (
        "### 分析结果\n\n"
        f"- 有效回合：**{match.get('usable_rallies', 0)}**\n"
        f"- 有效比赛时长：**{_number(match.get('analyzed_duration_seconds'), 1)} 秒**\n"
        f"- 羽毛球可见率：**{_percent(shuttle.get('visibility_ratio'))}**\n"
        f"- 羽毛球平均图像速度：**{_number(shuttle.get('average_image_speed_px_s'), 1)} px/s**\n"
        f"- 羽毛球稳健最高图像速度：**{_number(shuttle.get('maximum_image_speed_px_s'), 1)} px/s**\n\n"
        "> 球员移动使用已验证球场平面的米制坐标。图像速度以 px/s 表示；离拍初速另用三维相机与空气阻力模型估计。"
        + shot_lines
    )


def quality_markdown(report: dict[str, Any]) -> str:
    quality = report.get("quality", {})
    biomechanics = report.get("biomechanics", {})
    development = report.get("development", {})
    return (
        "### 指标口径与能力边界\n\n"
        f"- {quality.get('metric_contract', '')}\n"
        f"- {quality.get('body_center_contract', '')}\n"
        f"- {quality.get('dual_side_capability', '')}\n"
        f"- {quality.get('biomechanics_contract', '')}\n\n"
        "### 骨骼动作细节分析\n\n"
        f"- 击球候选：**{biomechanics.get('candidate_events', 0)}**\n"
        f"- 已分类动作：**{biomechanics.get('classified_events', 0)}**\n"
        f"- 稳定性合格事件：**{biomechanics.get('stability_eligible_events', 0)}**\n"
        f"- 步法合格事件：**{biomechanics.get('footwork_eligible_events', 0)}**\n"
        f"- 合格阶段记录：**{biomechanics.get('eligible_phase_rows', 0)}**\n\n"
        f"> {development.get('bone_action_detail', '')}"
    )


def stage_status_markdown(state: dict[str, Any], *, running: bool) -> str:
    stages = state.get("stages", [])
    lines = ["### 阶段记录"]
    if not stages:
        lines.append("- 正在进行视频、模型与 GPU 预检……" if running else "- 尚未开始")
    for stage in stages:
        status = stage.get("status", "pending")
        icon = "✅" if status == "success" else "❌" if status in {"failed", "rejected", "empty"} else "⏳"
        duration = stage.get("duration_seconds")
        suffix = f" · {_number(duration, 1)} 秒" if duration not in (None, "") else ""
        lines.append(f"- {icon} `{stage.get('name', '')}`：{status}{suffix}")
        if stage.get("name") == "main_view" and status == "empty":
            lines.append(
                "\n未找到满足质量要求的主视角片段。若上传的是已清洗的固定机位打球片段，"
                "请选择“已裁切”模式；低视角素材请选择对应视角。"
                "未裁切比赛请检查场地是否完整可见，并查看主视角拒绝记录。"
            )
    if running:
        lines.append("\n分析正在后台运行，请保持本页面打开。长视频可能需要较长时间。")
    return "\n".join(lines)


def pipeline_progress(state: dict[str, Any], *, running: bool) -> dict[str, Any]:
    """Derive honest stage-level progress from the persisted Run Manifest."""

    stages = list(state.get("stages", []))
    completed_statuses = {"success", "skipped"}
    completed = sum(stage.get("status") in completed_statuses for stage in stages)
    terminal = next(
        (
            stage
            for stage in stages
            if stage.get("status") in {"failed", "rejected", "empty"}
        ),
        None,
    )

    if terminal is not None:
        stage_name = str(terminal.get("name", ""))
        current = STAGE_LABELS.get(stage_name, stage_name or "未知阶段")
        state_label = {
            "failed": "分析失败",
            "rejected": "输入被拒绝",
            "empty": "没有可分析结果",
        }.get(str(terminal.get("status")), "分析停止")
    elif running and completed >= TOTAL_PIPELINE_STAGES:
        current = "生成详细分析报告"
        state_label = "正在收尾"
    elif running:
        next_stage = STAGE_ORDER[min(completed, TOTAL_PIPELINE_STAGES - 1)].value
        current = (
            "环境预检 / 主视角检测与素材清洗"
            if not stages
            else STAGE_LABELS.get(next_stage, next_stage)
        )
        state_label = "正在分析"
    elif completed >= TOTAL_PIPELINE_STAGES:
        current = "全部阶段已完成"
        state_label = "分析完成"
    else:
        current = "等待上传视频"
        state_label = "尚未开始"

    percent = round(completed / TOTAL_PIPELINE_STAGES * 100)
    if running and completed >= TOTAL_PIPELINE_STAGES:
        percent = 99
    if not running and completed >= TOTAL_PIPELINE_STAGES and terminal is None:
        percent = 100
    return {
        "completed": completed,
        "total": TOTAL_PIPELINE_STAGES,
        "percent": percent,
        "current_stage": current,
        "state_label": state_label,
        "failed": terminal is not None,
    }


def estimate_remaining_seconds(
    state: dict[str, Any],
    live_progress: dict[str, Any] | None = None,
) -> float | None:
    """Estimate remaining work only when the active stage exposes real units."""

    stages = list(state.get("stages", []))
    statuses = {str(stage.get("name", "")): str(stage.get("status", "")) for stage in stages}
    live = live_progress or {}
    live_stage = str(live.get("stage", ""))
    live_completed = max(0, int(live.get("completed_units", 0) or 0))
    live_total = max(0, int(live.get("total_units", 0) or 0))
    live_elapsed = max(0.0, float(live.get("stage_elapsed_seconds", 0.0) or 0.0))
    if live_stage not in STAGE_ETA_WEIGHTS or live_total <= 0 or live_completed <= 0:
        return None
    live_fraction = min(1.0, live_completed / live_total)
    if live_fraction < 0.02 or live_elapsed < 2.0:
        return None

    observed_duration = 0.0
    observed_weight = 0.0
    for stage in stages:
        name = str(stage.get("name", ""))
        duration = stage.get("duration_seconds")
        if stage.get("status") != "success" or duration in (None, ""):
            continue
        duration_value = max(0.0, float(duration))
        weight = STAGE_ETA_WEIGHTS.get(name, 0.0)
        if duration_value > 0.0 and weight > 0.0:
            observed_duration += duration_value
            observed_weight += weight
    current_weight = STAGE_ETA_WEIGHTS[live_stage]
    measured_duration = observed_duration + live_elapsed
    measured_weight = observed_weight + current_weight * live_fraction
    remaining_weight = sum(
        weight
        for name, weight in STAGE_ETA_WEIGHTS.items()
        if statuses.get(name) not in {"success", "skipped"}
    )
    remaining_weight = max(0.0, remaining_weight - current_weight * live_fraction)
    if measured_duration <= 0.0 or measured_weight <= 0.0:
        return None
    return measured_duration / measured_weight * remaining_weight


def duration_label(seconds: float | None, *, approximate: bool = False) -> str:
    if seconds is None:
        return "—"
    seconds = max(0.0, float(seconds))
    if seconds < 60.0:
        value = "不足 1 分钟" if approximate else f"{int(seconds)} 秒"
    else:
        total_minutes = max(1, int(seconds / 60.0 + 0.5))
        hours, minutes = divmod(total_minutes, 60)
        value = f"{hours} 小时 {minutes} 分钟" if hours else f"{minutes} 分钟"
    return f"约 {value}" if approximate and seconds >= 60.0 else value


def progress_html(
    state: dict[str, Any],
    *,
    running: bool,
    elapsed_seconds: float | None = None,
    live_progress: dict[str, Any] | None = None,
) -> str:
    progress = pipeline_progress(state, running=running)
    color_class = " pipeline-progress-error" if progress["failed"] else ""
    remaining_seconds = (
        estimate_remaining_seconds(state, live_progress) if running else None
    )
    live = live_progress or {}
    live_completed = max(0, int(live.get("completed_units", 0) or 0))
    live_total = max(0, int(live.get("total_units", 0) or 0))
    live_fraction = min(1.0, live_completed / live_total) if live_total else 0.0
    current_stage_label = progress["current_stage"]
    is_qwen = running and live.get("stage") == "qwen_stroke_types"
    if is_qwen:
        current_stage_label = "Qwen 三维球路补判"
        progress["percent"] = min(99, progress["percent"])
    if running and live.get("stage") == "tactical_review":
        current_stage_label = "AI 技战术复盘"
        progress["percent"] = min(99, progress["percent"])
    elif running and live_total > 0:
        unit = "拍" if is_qwen else "帧"
        current_stage_label += (
            f" · {live_completed} / {live_total} {unit}（{live_fraction * 100.0:.1f}%）"
        )
    if running and remaining_seconds is None:
        remaining_label = "正在测量当前阶段"
    elif running:
        remaining_label = duration_label(remaining_seconds, approximate=True)
    elif progress["percent"] == 100:
        remaining_label = "已完成"
    else:
        remaining_label = "—"
    elapsed_label = duration_label(elapsed_seconds)
    segments = "".join(
        (
            '<span class="progress-segment is-complete"></span>'
            if index < progress["completed"]
            else '<span class="progress-segment is-active"></span>'
            if running and index == progress["completed"]
            else '<span class="progress-segment"></span>'
        )
        for index in range(progress["total"])
    )
    return (
        f'<section class="pipeline-progress-card{color_class}">'
        '<div class="pipeline-progress-heading"><div>'
        '<span class="progress-kicker">ANALYSIS PIPELINE</span>'
        f'<strong>{progress["state_label"]}</strong></div>'
        f'<span class="progress-percent">{progress["percent"]}%</span></div>'
        f'<progress class="pipeline-progress" value="{progress["percent"]}" max="100" '
        f'aria-label="分析进度 {progress["percent"]}%"></progress>'
        f'<div class="progress-segments" aria-hidden="true">{segments}</div>'
        '<div class="pipeline-progress-detail">'
        f'<span><small>当前阶段</small><b>{current_stage_label}</b></span>'
        f'<span><small>预计剩余</small><b>{remaining_label}</b></span>'
        f'<span><small>{"总用时" if not running and elapsed_seconds is not None else "已运行"}</small>'
        f'<b>{elapsed_label}</b></span>'
        f'<span class="progress-count"><small>流程进度</small><b>已完成 {progress["completed"]} / {progress["total"]} 阶段</b></span>'
        '</div></section>'
    )


def _result_files(report: dict[str, Any]) -> list[str]:
    candidates = [
        report.get("outputs", {}).get("extended_review_zip"),
        report.get("outputs", {}).get("shuttle_3d_csv"),
        report.get("outputs", {}).get("shuttle_3d_json"),
        report.get("outputs", {}).get("extended_review"),
        report.get("outputs", {}).get("web_report"), report.get("outputs", {}).get("tactical_summary"),
        report.get("outputs", {}).get("player_tracks"), report.get("outputs", {}).get("shuttle_tracks"),
        report.get("outputs", {}).get("biomechanics_kinematics"),
        report.get("outputs", {}).get("biomechanics_action_events"),
        report.get("outputs", {}).get("biomechanics_swing_phases"),
        report.get("outputs", {}).get("biomechanics_rally_summary"),
        report.get("outputs", {}).get("biomechanics_match_summary"),
        report.get("outputs", {}).get("manifest"),
        report.get("outputs", {}).get("shot_speeds_csv"),
        report.get("outputs", {}).get("shot_speeds_json"),
    ]
    return [str(path) for path in candidates if path and Path(path).is_file()]


def _chart_files(report: dict[str, Any]) -> list[str]:
    outputs = report.get("outputs", {})
    plot = outputs.get("shuttle_3d_plot")
    charts = [str(plot)] if plot and Path(plot).is_file() else []
    chart_value = outputs.get("tracking_charts")
    if not chart_value:
        return charts
    chart_dir = Path(chart_value)
    return charts + [str(path) for path in sorted(chart_dir.glob("*.png"))]


def build_app(*, coach_report=None):
    """Build the Gradio shell around the shared full-analysis Adapter."""

    global gr  # Gradio resolves event type hints from the module namespace.
    try:
        import gradio as gr
    except ImportError as exc:  # pragma: no cover - optional UI dependency
        raise RuntimeError("WebUI requires the optional dependency: pip install '.[ui]'") from exc

    def apply_stroke_feedback(report, shot_key, corrected):
        if not report or not report.get("run_dir") or not shot_key or corrected not in LABELS:
            raise gr.Error("请选择需要纠正的拍次和球种。")
        data = viewer_data(report)
        candidates = review_candidates(report, data["shots"])
        shot = next((shot for shot in candidates if shot["key"] == shot_key), None)
        if not shot:
            raise gr.Error("找不到这拍。")
        if corrected in SERVES and not shot["can_serve"]:
            raise gr.Error("只有回合第一拍可以是发球。")
        save_feedback(Path(report["run_dir"]), shot, corrected)
        data = viewer_data(report)
        candidates = review_candidates(report, data["shots"])
        result = review(report, candidates)
        return (build_trajectory_viewer(report, data), stroke_overview_rows(report, candidates),
                gr.update(choices=feedback_choices(candidates, result), value=shot_key),
                "已保存人工纠正。", render_review(result))

    def run(
        video_path: str | None,
        input_label: str,
        view_label: str,
        manual_reference_points: list[float] | None,
        speed_enabled: bool = True,
        net_points_text: str = "",
        shuttle_backend: str = "default",
    ) -> tuple[Any, ...]:
        empty = (None, "", [], [], [], [], [], "", [], [], {}, "",
                 "", "", gr.update(value=[], visible=False), gr.update(visible=False),
                 gr.update(choices=[], value=None), gr.update(value=None), "", "")
        if not video_path:
            missing_state: dict[str, Any] = {"stages": []}
            return (
                progress_html(missing_state, running=False),
                "### 无法开始\n\n请先上传视频。",
                *empty,
                None, gr.update(active=False),
            )
        if not manual_reference_points:
            waiting_state: dict[str, Any] = {"stages": []}
            return (
                progress_html(waiting_state, running=False),
                "### 尚未开始\n\n请先检查代表帧中的场地标定，并选择“接受自动标定”或应用手动四点标注。",
                *empty,
                None, gr.update(active=False),
            )
        net_points = None
        if net_points_text.strip():
            try:
                net_points = [float(value.strip()) for pair in net_points_text.split(";") for value in pair.split(",")]
                if len(net_points) != 4 or not all(0 <= value <= 1 for value in net_points):
                    raise ValueError()
            except ValueError as exc:
                raise gr.Error("网柱顶部坐标应为两组归一化 x,y，按左、右排列。") from exc
        root = discover_project_root()
        run_id = make_run_id("webui")
        request = WebAnalysisRequest(
            input_video=Path(video_path), input_kind=INPUT_LABELS[input_label],
            view_kind=VIEW_LABELS[view_label], run_id=run_id, root=root,
            manual_reference_points=manual_reference_points,
            enable_shot_speed=speed_enabled, net_top_points=net_points,
            shuttle_backend=shuttle_backend,
        )
        global _ACTIVE_WEBUI_RUN
        live_progress: dict[str, Any] = {}
        progress_lock = threading.Lock()

        def update_live_progress(stage: str, completed: int, total: int) -> None:
            now = time.monotonic()
            with progress_lock:
                if live_progress.get("stage") != stage:
                    live_progress.clear()
                    live_progress["stage"] = stage
                    live_progress["stage_started_at"] = now
                live_progress["completed_units"] = max(0, int(completed))
                live_progress["total_units"] = max(0, int(total))

        run_context: dict[str, Any] = {
            "root": root,
            "run_id": run_id,
            "started_at": time.monotonic(),
            "live_progress": live_progress,
            "progress_lock": progress_lock,
            "result": {},
        }

        def worker() -> None:
            try:
                value = submit_web_analysis(
                    request,
                    progress_callback=update_live_progress,
                )
                _, _, report = value
                data = viewer_data(report)
                warning = ""
                if data["shots"]:
                    warning = predict_missing(Path(report["run_dir"]), data["shots"], update_live_progress)
                    data = viewer_data(report)
                update_live_progress("tactical_review", 0, 1)
                candidates = review_candidates(report, data["shots"])
                tactics = review(report, candidates)
                run_context["result"].update(value=value, qwen_warning=warning, tactics=tactics,
                                             viewer=data, candidates=candidates)
            except Exception as exc:  # noqa: BLE001 - surface pipeline failure in UI
                run_context["result"]["error"] = exc

        thread = threading.Thread(target=worker, name=f"analysis-{run_id}", daemon=True)
        run_context["thread"] = thread
        with _ACTIVE_WEBUI_RUN_LOCK:
            if _ACTIVE_WEBUI_RUN and _ACTIVE_WEBUI_RUN["thread"].is_alive():
                raise gr.Error("已有分析任务正在运行，请等待当前任务完成。")
            _ACTIVE_WEBUI_RUN = run_context
            thread.start()
        return (
            progress_html({"stages": []}, running=True, elapsed_seconds=0.0),
            "### 分析任务已提交\n\n后台正在处理视频；本页进度会自动刷新。",
            *empty,
            run_context, gr.update(active=True),
        )

    def refresh_progress(context: dict[str, Any] | None) -> tuple[Any, ...]:
        if context is None:
            return (*(gr.skip() for _ in outputs[:-1]), gr.update(active=False))

        now = time.monotonic()
        live = context["live_progress"]
        with context["progress_lock"]:
            live_snapshot = dict(live)
        stage_started_at = live_snapshot.pop("stage_started_at", None)
        if stage_started_at is not None:
            live_snapshot["stage_elapsed_seconds"] = max(0.0, now - stage_started_at)

        state = read_run_state(context["root"], context["run_id"])
        thread = context["thread"]
        if thread.is_alive():
            return (
                progress_html(
                    state,
                    running=True,
                    elapsed_seconds=now - context["started_at"],
                    live_progress=live_snapshot,
                ),
                stage_status_markdown(state, running=True)
                + ("\n\nQwen 正在补判球种。" if live_snapshot.get("stage") == "qwen_stroke_types" else "")
                + ("\n\n正在复盘双方球路与战术。" if live_snapshot.get("stage") == "tactical_review" else ""),
                *(gr.skip() for _ in outputs[2:]),
            )

        thread.join()
        elapsed_seconds = now - context["started_at"]
        result = context["result"]
        if "error" in result:
            message = str(result["error"]) or type(result["error"]).__name__
            return (
                progress_html(state, running=False, elapsed_seconds=elapsed_seconds),
                stage_status_markdown(state, running=False)
                + f"\n\n### 分析未完成\n\n`{message}`\n\n请检查 Run Manifest 或终端日志。",
                *(gr.skip() for _ in outputs[2:-2]),
                None, gr.update(active=False),
            )

        _, _, report = result["value"]
        trajectory = report.get("shuttle_3d", {})
        if trajectory.get("estimated_shots"):
            partial = sum(s.get("reconstruction_span") == "partial" for s in trajectory.get("shots", []))
            reconstruction = (
                f"### 羽毛球三维轨迹\n\n"
                f"**{trajectory['estimated_shots']} / {trajectory['candidate_shots']}** 段候选有三维球路，"
                f"其中 **{partial}** 段仅重建可见部分，共 **{trajectory['estimated_frames']}** 帧。"
            )
        else:
            reasons = {item.get("reason") for item in trajectory.get("rallies", [])}
            detail = (
                "没有识别到足够的击球时刻，无法切出飞行段。"
                if reasons == {"fewer_than_two_contacts"}
                else "各段球路未通过重建条件，详情见三维重建摘要。"
            )
            reconstruction = f"### 羽毛球三维轨迹\n\n{detail}"
        action_rows = action_event_table(report)
        data = result["viewer"]
        rows = stroke_overview_rows(report, result["candidates"])
        choices = feedback_choices(result["candidates"], result["tactics"])
        stroke_notice = result.get("qwen_warning") or (
            "" if rows else "### 击球类型（实验）\n\n本次未找到可分类的击球候选。"
        )
        return (
            progress_html(state, running=False, elapsed_seconds=elapsed_seconds),
            stage_status_markdown(state, running=False) + "\n\n### ✅ 分析完成",
            report.get("match", {}).get("analysis_video"), report_summary_markdown(report),
            player_overview_table(report), player_rally_table(report), shuttle_rally_table(report),
            action_rows, swing_phase_table(report), quality_markdown(report),
            _result_files(report), _chart_files(report), report,
            reconstruction, build_trajectory_viewer(report, data), stroke_notice,
            gr.update(value=rows, visible=bool(rows)), gr.update(visible=bool(choices)),
            gr.update(choices=choices, value=choices[0][1] if choices else None),
            gr.update(value=None), "", render_review(result["tactics"]),
            None, gr.update(active=False),
        )

    with gr.Blocks(
        title="BBA · Badminton Biomechanics Analytics",
        theme=gr.themes.Base(primary_hue="orange", neutral_hue="slate"),
        css=INITIAL_WEBUI_CSS,
    ) as app:
        gr.HTML(
            "<header id='top' class='bba-topbar'>"
            "<div class='bba-brand'><span class='bba-mark'>BBA</span><span class='bba-name'>"
            "<b>Badminton Biomechanics Analytics</b><small>羽毛球生物力学分析系统</small>"
            "</span></div><div class='runtime-badge'><i></i>LOCAL GPU WORKSPACE</div></header>"
        )
        gr.HTML(
            "<section class='bba-intro'><span class='overline'>MATCH INTELLIGENCE / 01</span>"
            "<h1>从比赛画面，读取运动表现。</h1>"
            "<p>自动清洗复杂视频，建立标准球场坐标，追踪球员骨骼与羽毛球轨迹，最终形成可复核的数据报告。</p>"
            "</section>",
            elem_classes=["page-intro"],
        )
        gr.HTML(
            "<nav class='stage-rail' aria-label='分析流程'>"
            "<div class='stage-node is-current'><b>01</b><span>素材配置<small>UPLOAD</small></span></div>"
            "<div class='stage-node'><b>02</b><span>场地校准<small>CALIBRATE</small></span></div>"
            "<div class='stage-node'><b>03</b><span>模型分析<small>PROCESS</small></span></div>"
            "<div class='stage-node'><b>04</b><span>结果报告<small>REPORT</small></span></div>"
            "</nav>",
            elem_classes=["page-rail"],
        )

        gr.HTML(
            "<header id='upload' class='stage-heading'><span>01</span><div><small>INPUT</small>"
            "<h2>建立分析任务</h2><p>上传一段比赛视频，并选择与素材相符的处理模式。</p></div></header>",
            elem_classes=["page-upload-heading"],
        )
        if coach_report:
            gr.HTML('<p><a href="#report">已配置本地录像，跳到教练工作台 ↓</a></p>')
        with gr.Group(elem_classes=["workspace-panel", "upload-panel"]):
            uploaded_video = gr.File(
                label="上传比赛视频",
                file_count="single",
                file_types=[".mp4", ".mov", ".mkv", ".avi"],
                type="filepath",
                elem_classes=["video-upload"],
            )
            video = gr.Video(label="视频预览", interactive=False, elem_classes=["video-upload-preview"])
            with gr.Accordion("试拍自检", open=False):
                from .coach_media import capture_check
                check_capture = gr.Button("检查帧率、曝光与清晰度")
                capture_advice = gr.Markdown()
                uploaded_video.change(lambda: "", [], capture_advice, api_name=False)
            gr.HTML("<div class='panel-divider'><span>任务参数</span></div>")
            with gr.Row(elem_classes=["config-row"]):
                input_kind = gr.Radio(
                    list(INPUT_LABELS),
                    value=list(INPUT_LABELS)[0],
                    label="素材状态",
                    info="未裁切素材会自动排除采访、回放、特写及切镜头。",
                )
                view_kind = gr.Radio(
                    list(VIEW_LABELS),
                    value=list(VIEW_LABELS)[0],
                    label="固定机位",
                    info="低视角支持画外角点建模，目前属于实验配置。",
                )
            shuttle_backend = gr.Dropdown(
                choices=[("原有追踪方案", "default"), ("WFBARNet 追踪（实验）", "wfbarnet")],
                value="wfbarnet" if (Path(__file__).resolve().parents[4] /
                                     "weights/wfbarnet/model_best.pt").is_file() else "default",
                label="羽毛球追踪方案",
                info="已迁入 BBA 的多候选追踪与扩展复盘；实验指标不代表真实球速测量。",
            )
            gr.HTML(
                "<aside class='privacy-note'><b>本地分析</b><span>视频与结果保留在当前计算机；"
                "首次运行会自动检查 CUDA、模型与环境。</span></aside>"
            )

        base_court_frame = gr.State(value=None)
        clicked_model_points = gr.State(value=[])
        auto_reference_points = gr.State(value=None)
        manual_reference_points = gr.State(value=None)
        check_capture.click(capture_check, [uploaded_video, manual_reference_points], capture_advice, api_name=False)
        with gr.Accordion("三维重建标定与离拍测速", open=False):
            speed_enabled = gr.Checkbox(value=True, label="估计每拍离拍初速（实验）")
            net_points_text = gr.Textbox(label="网柱顶部坐标（可选，左 x,y; 右 x,y，归一化）", value="")
            net_button = gr.Button("标注网柱顶部", variant="secondary")
            net_image = gr.Image(label="左、右网柱顶部", type="numpy", interactive=False)
            net_clicks = gr.State(value=[])

        def prepare_net_annotation(base):
            if base is None:
                raise gr.Error("请先上传视频并生成代表帧。")
            return base.copy(), [], ""

        def select_net_top(base, points, evt: gr.SelectData):
            import cv2
            if base is None:
                raise gr.Error("请先生成代表帧。")
            points = list(points or [])
            if len(points) >= 2:
                points = []
            x, y = evt.index
            height, width = base.shape[:2]
            points.append([float(x) / width, float(y) / height])
            image = base.copy()
            for index, point in enumerate(points):
                pixel = (round(point[0] * width), round(point[1] * height))
                cv2.circle(image, pixel, 8, (0, 220, 255), 2, cv2.LINE_AA)
                cv2.putText(image, "L" if index == 0 else "R", (pixel[0] + 10, pixel[1]),
                            cv2.FONT_HERSHEY_SIMPLEX, .6, (0, 220, 255), 2, cv2.LINE_AA)
            text = "; ".join(f"{x:.7f},{y:.7f}" for x, y in points) if len(points) == 2 else ""
            return image, points, text

        net_button.click(prepare_net_annotation, [base_court_frame], [net_image, net_clicks, net_points_text])
        net_image.select(select_net_top, [base_court_frame, net_clicks], [net_image, net_clicks, net_points_text])
        uploaded_video.change(
            prepare_browser_video,
            [uploaded_video],
            [video],
            show_progress="hidden",
        ).then(lambda: (None, [], ""), [], [net_image, net_clicks, net_points_text])
        view_kind.change(lambda: (None, [], ""), [], [net_image, net_clicks, net_points_text])
        gr.HTML(
            "<header id='calibration' class='stage-heading'><span>02</span><div><small>CALIBRATION</small>"
            "<h2>核对球场坐标</h2><p>这一步决定球员位置、移动距离和速度指标是否可信。</p></div></header>",
            elem_classes=["page-calibration-heading"],
        )
        with gr.Group(elem_classes=["workspace-panel", "calibration-panel"]):
            corner_status = gr.Markdown(
                "上传视频后，系统会自动挑选代表帧并给出球场建议。",
                elem_classes=["calibration-status"],
            )
            court_preview = gr.Image(
                label="黄色场线投影",
                type="numpy",
                interactive=False,
                height=520,
                format="png",
                elem_classes=["court-preview"],
            )
            with gr.Row(elem_classes=["primary-actions"]):
                accept_auto_button = gr.Button(
                    "确认球场",
                    variant="primary",
                    interactive=False,
                )
                preview_button = gr.Button("重新选择代表帧", variant="secondary")
                clear_corners_button = gr.Button("清除确认", variant="secondary")
            with gr.Accordion(
                "高级标定",
                open=False,
                elem_classes=["manual-calibration"],
            ):
                gr.Markdown(
                    "选择同一片球场中可见的两条不同纵线（边线或中线）和两条不同横线"
                    "（底线或发球线，两条可以在同一半场）。按选项顺序在每条线上点两处，"
                    "共 8 点，然后应用手动模型。系统根据标准球场推算画外角点。",
                    elem_classes=["manual-help"],
                )
                longitudinal_lines = [
                    "left_doubles_sideline", "left_singles_sideline", "far_center", "near_center",
                    "right_singles_sideline", "right_doubles_sideline",
                ]
                transverse_lines = [
                    "far_baseline", "far_doubles_long_service", "far_short_service",
                    "near_short_service", "near_doubles_long_service", "near_baseline",
                ]
                longitudinal_choices = [(MODEL_LINE_LABELS[name], name) for name in longitudinal_lines]
                transverse_choices = [(MODEL_LINE_LABELS[name], name) for name in transverse_lines]
                with gr.Row(elem_classes=["line-selectors"]):
                    left_model_line = gr.Dropdown(
                        choices=longitudinal_choices,
                        value="left_doubles_sideline",
                        label="纵线 1",
                    )
                    right_model_line = gr.Dropdown(
                        choices=longitudinal_choices,
                        value="right_doubles_sideline",
                        label="纵线 2",
                    )
                    far_model_line = gr.Dropdown(
                        choices=transverse_choices,
                        value="far_short_service",
                        label="横线 1",
                    )
                    near_model_line = gr.Dropdown(
                        choices=transverse_choices,
                        value="near_short_service",
                        label="横线 2",
                    )
                with gr.Accordion("高级坐标编辑", open=False, elem_classes=["advanced-corners"]):
                    corner_coordinates = gr.Textbox(
                        label="归一化外角 · TL, TR, BR, BL",
                        placeholder="0.10,0.30; 0.90,0.30; 1.20,0.95; 0.05,0.95",
                    )
                apply_corners_button = gr.Button("应用手动模型", variant="primary")

        with gr.Group(elem_classes=["launch-panel"]):
            gr.HTML(
                "<div class='launch-copy'><small>READY WHEN CALIBRATED</small>"
                "<b>场地确认后即可运行完整分析</b><span>同一台机器一次处理一个任务，请保持页面打开。</span></div>"
            )
            submit = gr.Button(
                "等待场地确认",
                variant="primary",
                elem_id="run-button",
                interactive=False,
            )

        gr.HTML(
            "<header id='process' class='stage-heading'><span>03</span><div><small>PROCESS</small>"
            "<h2>分析运行状态</h2><p>完整分析包含羽毛球三维轨迹重建。</p></div></header>",
            elem_classes=["page-process-heading"],
        )
        progress_bar = gr.HTML(
            progress_html({"stages": []}, running=False),
            elem_classes=["page-process-progress"],
        )
        with gr.Accordion("运行日志与阶段记录", open=False, elem_classes=["stage-log"]):
            status = gr.Markdown("### 阶段记录\n\n- 等待分析任务")

        gr.HTML(
            "<header id='report' class='stage-heading report-heading'><span>04</span><div><small>REPORT</small>"
            "<h2>比赛分析结果</h2><p>视频、球员指标、逐回合数据和原始文件集中在这里。</p></div></header>",
            elem_classes=["page-report-heading"],
        )
        with gr.Tabs(selected="coach" if coach_report else None, elem_classes=["results-tabs", "page-report-tabs"]):
            with gr.Tab("视频与核心指标"):
                output_video = gr.Video(label="骨骼与轨迹分析视频", elem_classes=["results-video"])
                reconstruction_summary = gr.Markdown()
                reconstruction_plot = gr.HTML(label="交互式羽毛球三维球场")
                stroke_notice = gr.Markdown()
                stroke_overview = gr.Dataframe(
                    headers=["回合", "回合内时间 (秒)", "球员", "球种", "置信度", "来源"],
                    datatype=["str"] * 6,
                    label="击球类型（实验）",
                    interactive=False,
                    visible=False,
                    max_height=320,
                    elem_classes=["report-table"],
                )
                with gr.Group(visible=False) as correction_group:
                    contact_frames = gr.Image(label="击球前 · 候选帧 · 击球后", interactive=False)
                    with gr.Row():
                        correction_shot = gr.Dropdown(label="纠错拍次")
                        correction_type = gr.Dropdown([(label, code) for code, label in LABELS.items()],
                                                      label="正确球种")
                    correction_button = gr.Button("保存球种纠正", variant="secondary")
                    correction_status = gr.Markdown()
                summary = gr.Markdown(elem_classes=["report-summary"])
                player_overview = gr.Dataframe(
                    headers=PLAYER_COLUMNS,
                    datatype=["str"] * len(PLAYER_COLUMNS),
                    interactive=False,
                    wrap=True,
                    label="球员全场指标",
                    elem_classes=["report-table"],
                )
            report_state = gr.State(value={})
            with gr.Tab("AI 技战术复盘"):
                tactical_review = gr.Markdown("完成分析后自动生成双方移动、球种分布和训练建议。")
            with gr.Tab("教练工作台", id="coach"):
                from .coach_panel import install
                install(gr, report_state, coach_report)
            with gr.Tab("逐回合数据"):
                rally_players = gr.Dataframe(
                    headers=RALLY_PLAYER_COLUMNS,
                    datatype=["str"] * len(RALLY_PLAYER_COLUMNS),
                    interactive=False,
                    wrap=True,
                    label="球员逐回合指标",
                    elem_classes=["report-table"],
                )
                rally_shuttle = gr.Dataframe(
                    headers=SHUTTLE_COLUMNS,
                    datatype=["str"] * len(SHUTTLE_COLUMNS),
                    interactive=False,
                    wrap=True,
                    label="羽毛球逐回合指标",
                    elem_classes=["report-table"],
                )
            with gr.Tab("可视化与文件"):
                gallery = gr.Gallery(label="轨迹、散点与热力图", columns=2, height="auto")
                downloads = gr.Files(label="下载 JSON / CSV / Run Manifest")
            with gr.Tab("动作细节分析"):
                action_events_table = gr.Dataframe(
                    headers=ACTION_COLUMNS,
                    datatype=["str"] * len(ACTION_COLUMNS),
                    interactive=False,
                    wrap=True,
                    label="击球候选、稳定性与步法描述",
                    elem_classes=["report-table"],
                )
                swing_phases_table = gr.Dataframe(
                    headers=PHASE_COLUMNS,
                    datatype=["str"] * len(PHASE_COLUMNS),
                    interactive=False,
                    wrap=True,
                    label="挥拍阶段",
                    elem_classes=["report-table"],
                )
                quality = gr.Markdown(
                    "### 骨骼动作细节分析\n\n"
                    "分析完成后将在此显示击球候选、挥拍阶段、二维关节与稳定性、步法描述。"
                )
                with gr.Group(elem_classes=["review-export"]):
                    gr.Markdown(
                        "### 人工复核包\n\n"
                        "从各回合均衡抽取最多 200 个候选，生成前帧 / 候选帧 / 后帧三联图与待审核 CSV。"
                    )
                    review_button = gr.Button("生成动作人工复核包", variant="secondary")
                    review_status = gr.Markdown("分析完成后可生成。")
                    review_download = gr.File(label="下载复核包 ZIP")
        active_run = gr.State(value=None)
        progress_timer = gr.Timer(value=2.0, active=False)
        outputs = [
            progress_bar, status, output_video, summary, player_overview,
            rally_players, rally_shuttle, action_events_table, swing_phases_table,
            quality, downloads, gallery, report_state,
            reconstruction_summary, reconstruction_plot, stroke_notice, stroke_overview,
            correction_group, correction_shot, correction_type, correction_status, tactical_review,
            active_run, progress_timer,
        ]
        progress_timer.tick(
            refresh_progress,
            inputs=[active_run],
            outputs=outputs,
            queue=False,
            show_progress="hidden",
            show_progress_on=[progress_bar],
        )
        correction_shot.change(contact_preview, [report_state, correction_shot], contact_frames, api_name=False)
        correction_button.click(
            apply_stroke_feedback,
            [report_state, correction_shot, correction_type],
            [reconstruction_plot, stroke_overview, correction_shot, correction_status, tactical_review],
            api_name=False,
        )

        def build_review_package(report: dict[str, Any] | None):
            if not report or not report.get("run_dir"):
                raise gr.Error("请先完成一次分析。")
            run_dir = Path(str(report["run_dir"])).resolve()
            action_events = run_dir / "outputs" / "biomechanics" / "action_events.csv"
            player_tracks = run_dir / "annotations" / "player_tracks_smoothed.csv"
            if not action_events.is_file():
                raise gr.Error("当前 Run 没有动作事件产物。")
            review_dir = run_dir / "outputs" / "biomechanics" / "review"
            result = export_action_event_review(
                action_events,
                review_dir,
                player_tracks_csv=player_tracks if player_tracks.is_file() else None,
                max_events=200,
            )
            package_path = review_dir.parent / "biomechanics_review_package.zip"
            with zipfile.ZipFile(package_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for path in sorted(review_dir.rglob("*")):
                    if path.is_file():
                        archive.write(path, path.relative_to(review_dir))
            message = (
                "### 复核包已生成\n\n"
                f"- 候选：**{result['selected_events']}**\n"
                f"- 成功图片：**{result['rendered_montages']}**\n"
                f"- 缺图：**{result['missing_montages']}**\n\n"
                "CSV 初始状态为 `pending`；确认后改为 `accepted` 或 `rejected`。"
            )
            return message, str(package_path)
        def prepare_annotation(video_path: str | None, view_label: str):
            if not video_path:
                return (
                    None,
                    None,
                    [],
                    None,
                    None,
                    "",
                    "请先上传视频；正式分析必须经过场地标定确认。",
                    gr.update(value="请先确认场地标定", interactive=False),
                    gr.update(interactive=False),
                )
            try:
                preview, base, auto_points, message = prepare_court_preview(
                    video_path,
                    VIEW_LABELS[view_label],
                )
            except Exception as exc:  # noqa: BLE001 - UI boundary
                raise gr.Error(str(exc)) from exc
            return (
                preview,
                base,
                [],
                auto_points,
                None,
                format_reference_points(auto_points) if auto_points else "",
                message,
                gr.update(value="请先确认场地标定", interactive=False),
                gr.update(interactive=bool(auto_points)),
            )

        def select_model_line(
            base: Any,
            points: list[tuple[float, float]] | None,
            left_line: str,
            right_line: str,
            far_line: str,
            near_line: str,
            view_label: str,
            evt: gr.SelectData,
        ):
            try:
                preview, updated, text, message = add_clicked_model_line(
                    base,
                    points,
                    tuple(evt.index),
                    [left_line, right_line, far_line, near_line],
                    VIEW_LABELS[view_label],
                )
            except Exception as exc:  # noqa: BLE001 - UI boundary
                raise gr.Error(str(exc)) from exc
            return (
                preview,
                updated,
                None,
                text,
                message,
                gr.update(value="请先确认场地标定", interactive=False),
            )

        def accept_annotation(base: Any, points: list[float] | None, view_label: str):
            try:
                preview, normalized, message = accept_auto_annotation(
                    base,
                    points,
                    VIEW_LABELS[view_label],
                )
            except Exception as exc:  # noqa: BLE001 - UI boundary
                raise gr.Error(str(exc)) from exc
            return (
                preview,
                normalized,
                message,
                gr.update(value="开始完整分析", interactive=True),
            )

        def apply_annotation(base: Any, text: str, view_label: str):
            try:
                preview, normalized, message = apply_manual_annotation(
                    base,
                    text,
                    VIEW_LABELS[view_label],
                )
            except Exception as exc:  # noqa: BLE001 - UI boundary
                raise gr.Error(str(exc)) from exc
            return (
                preview,
                normalized,
                message,
                gr.update(value="开始完整分析", interactive=True),
            )

        def clear_annotation(base: Any):
            preview, points, confirmed, text, message = clear_manual_annotation(base)
            return (
                preview,
                points,
                confirmed,
                text,
                message,
                gr.update(value="请先确认场地标定", interactive=False),
            )

        def reset_model_selection():
            return (
                [],
                None,
                "",
                "模型线选择已变更；请按当前四条线重新点击 8 个点。",
                gr.update(value="请先确认场地标定", interactive=False),
            )

        annotation_prepare_outputs = [
            court_preview,
            base_court_frame,
            clicked_model_points,
            auto_reference_points,
            manual_reference_points,
            corner_coordinates,
            corner_status,
            submit,
            accept_auto_button,
        ]

        preview_button.click(
            prepare_annotation,
            [video, view_kind],
            annotation_prepare_outputs,
        )
        video.change(
            prepare_annotation,
            [video, view_kind],
            annotation_prepare_outputs,
            show_progress="hidden",
        )
        view_kind.change(
            prepare_annotation,
            [video, view_kind],
            annotation_prepare_outputs,
        )
        court_preview.select(
            select_model_line,
            [
                base_court_frame,
                clicked_model_points,
                left_model_line,
                right_model_line,
                far_model_line,
                near_model_line,
                view_kind,
            ],
            [
                court_preview,
                clicked_model_points,
                manual_reference_points,
                corner_coordinates,
                corner_status,
                submit,
            ],
        )
        accept_auto_button.click(
            accept_annotation,
            [base_court_frame, auto_reference_points, view_kind],
            [court_preview, manual_reference_points, corner_status, submit],
        )
        apply_corners_button.click(
            apply_annotation,
            [base_court_frame, corner_coordinates, view_kind],
            [court_preview, manual_reference_points, corner_status, submit],
        )
        clear_corners_button.click(
            clear_annotation,
            [base_court_frame],
            [
                court_preview,
                clicked_model_points,
                manual_reference_points,
                corner_coordinates,
                corner_status,
                submit,
            ],
        )
        for model_line_selector in (
            left_model_line,
            right_model_line,
            far_model_line,
            near_model_line,
        ):
            model_line_selector.change(
                reset_model_selection,
                [],
                [
                    clicked_model_points,
                    manual_reference_points,
                    corner_coordinates,
                    corner_status,
                    submit,
                ],
            )
        submit.click(
            run,
            [uploaded_video, input_kind, view_kind, manual_reference_points, speed_enabled,
             net_points_text, shuttle_backend],
            outputs,
            concurrency_limit=1,
            show_progress="hidden",
            show_progress_on=[progress_bar],
        )
        review_button.click(
            build_review_package,
            [report_state],
            [review_status, review_download],
            concurrency_limit=1,
        )
    return app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Launch the BBA browser analysis workspace.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--share", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--coach-report", type=Path, help="打开已有 webui_report.json，或用 manifest.json 盲标")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = discover_project_root()
    if args.coach_report and (args.share or args.host not in {"localhost", "127.0.0.1", "::1"}
                              or not args.coach_report.is_file()):
        raise ValueError("载入已有报告需使用本机地址、关闭分享并提供有效文件。")
    build_app(coach_report=args.coach_report).queue(default_concurrency_limit=1).launch(
        server_name=args.host, server_port=args.port, share=args.share,
        inbrowser=not args.no_browser, allowed_paths=[str(root / "runs")],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
