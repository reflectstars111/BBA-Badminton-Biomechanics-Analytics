"""Classify reconstructed flights that have no eligible BST label."""
from __future__ import annotations

import json
import logging
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen
from uuid import uuid4

from badminton_data_process.core.io import read_json

MODEL = "qwen3.5:9b"
PREDICTION_POLICY = "flight_quality_v2"
SOURCE = "Qwen3.5‑9B 补判"
LABELS = {
    "clear": "高远球", "lift": "挑球", "drop": "吊球", "smash": "杀球",
    "drive": "平抽", "net_shot": "网前小球", "push": "推球", "block": "挡小球",
    "net_kill": "扑球", "cross_court_net": "勾球", "short_serve": "发短球",
    "long_serve": "发长球", "unknown": "无法判定",
}
PREDICTIONS = Path("outputs/shuttle_3d/qwen_stroke_types.json")
FEEDBACK = Path("outputs/shuttle_3d/stroke_feedback")
LOG = logging.getLogger(__name__)
SERVES = {"short_serve", "long_serve"}
MAX_REPROJECTION_ERROR_PX = 12.0
NET_Y_M = 6.7
NET_CENTER_HEIGHT_M = 1.524


def trajectory_quality_note(shot: dict, points: list) -> str:
    if shot["status"] != "estimated" or len(points) < 2:
        return "缺少可用三维球路"
    if shot.get("reconstruction_span") == "partial":
        return "只重建了部分飞行区间"
    error = shot.get("fit_rmse_px")
    if not isinstance(error, (int, float)) or not math.isfinite(error) or error < 0:
        return "缺少三维拟合误差"
    if error > MAX_REPROJECTION_ERROR_PX:
        return f"三维重投影误差 {error:.2f} px，超过 {MAX_REPROJECTION_ERROR_PX:g} px"
    for a, b in zip(points, points[1:]):
        if a[2] != b[2] and min(a[2], b[2]) <= NET_Y_M <= max(a[2], b[2]):
            fraction = (NET_Y_M - a[2]) / (b[2] - a[2])
            height = a[3] + fraction * (b[3] - a[3])
            if height < NET_CENTER_HEIGHT_M:
                return f"估计过网高度 {height:.2f} m，低于网高"
            return ""
    return "三维球路未观测到过网段"


def _write_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        except BaseException:
            handle.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def predict_missing(run: Path, shots: list[dict], progress=None) -> str:
    path = run / PREDICTIONS
    saved = read_json(path) if path.is_file() else {}
    predictions = saved.get("predictions", {}) if saved.get("model") == MODEL and saved.get("policy") == PREDICTION_POLICY else {}
    missing = [shot for shot in shots if not shot["source"] and shot["status"] == "estimated"
               and len(shot["points"]) >= 2 and not shot.get("label_note")
               and (predictions.get(shot["key"]) is None or
                    predictions[shot["key"]] in SERVES and not shot["can_serve"])]
    if not missing:
        return ""
    if progress is not None:
        progress("qwen_stroke_types", 0, len(missing))
    endpoint = os.environ.get("BBA_QWEN_OLLAMA_URL", "http://127.0.0.1:11439").rstrip("/")
    batches = []
    for can_serve in (False, True):
        eligible = [shot for shot in missing if shot["can_serve"] == can_serve]
        batches.extend(eligible[i:i + 6] for i in range(0, len(eligible), 6))
    completed = 0
    for batch in batches:
        choices = [label for label in LABELS if batch[0]["can_serve"] or label not in SERVES]
        samples = []
        for index, shot in enumerate(batch, 1):
            points = shot["points"]
            frame0 = points[0][0]
            indices = sorted({round(i * (len(points) - 1) / 11) for i in range(12)})
            sample = [[round((points[i][0] - frame0) / shot["fps"], 3),
                       *[round(v, 2) for v in points[i][1:]]] for i in indices]
            early = points[min(3, len(points) - 1)]
            seconds = (early[0] - frame0) / shot["fps"]
            speed = round(math.dist(points[0][1:], early[1:]) / seconds, 1)
            samples.append(dict(id=index, rally_shot=shot["shot"], points=sample, peak_z_m=round(max(p[3] for p in points), 2),
                                early_speed_m_s=speed, start_distance_to_net_m=round(abs(points[0][2] - NET_Y_M), 2),
                                lateral_displacement_m=round(abs(points[-1][1] - points[0][1]), 2)))
        schema = {"type": "object", "required": ["shots"], "properties": {"shots": {
            "type": "array", "items": {"type": "object", "required": ["id", "type"], "properties": {
                "id": {"type": "integer"}, "type": {"type": "string", "enum": choices}
            }},
        }}}
        prompt = (
            "Classify the stroke that initiated each estimated 3D shuttle trajectory independently. "
            "Each point is [seconds since contact, x across court, y along court, z height] in meters. "
            "Court width 6.10 m, length 13.40 m, net at y=6.70 m. The last point may be followed "
            "by the next contact. A stroke can hit the net or fall short and still have a stroke type. "
            "Cross-court net shots originate near the net and travel sideways across the court. "
            "A nearly straight shot originating near the baseline is inconsistent with a cross-court net shot. "
            "A serve can only be the opening stroke of a rally. Every later stroke is a return. "
            "Use unknown if multiple plausible strokes fit the trajectory or the initiating action is unclear. "
            f"Return one label per id from {', '.join(choices)}.\n{json.dumps(samples)}"
        )
        payload = dict(model=MODEL, messages=[dict(role="user", content=prompt)], think=False,
                       stream=False, format=schema, options=dict(temperature=0, num_ctx=8192, num_predict=512))
        request = Request(f"{endpoint}/api/chat", data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=120) as response:
                results = json.loads(json.load(response)["message"]["content"])["shots"]
            ids = [item["id"] for item in results]
            if sorted(ids) != list(range(1, len(batch) + 1)) or any(item["type"] not in choices for item in results):
                raise ValueError("unexpected Qwen shot IDs or labels")
            for item in results:
                shot = batch[item["id"] - 1]
                predictions[shot["key"]] = item["type"]
            _write_atomic(path, {"model": MODEL, "policy": PREDICTION_POLICY, "predictions": predictions})
        except (OSError, ValueError, KeyError, TypeError):
            LOG.exception("Qwen stroke classification failed for %s", run.name)
            return "Qwen 补判暂不可用，可在球种纠错中手动补录。"
        completed += len(batch)
        if progress is not None:
            progress("qwen_stroke_types", completed, len(missing))
    return ""


def saved_labels(run: Path) -> tuple[dict, dict]:
    path = run / PREDICTIONS
    data = read_json(path) if path.is_file() else {}
    predictions = data.get("predictions", {}) if data.get("model") == MODEL and data.get("policy") == PREDICTION_POLICY else {}
    corrections = {}
    for path in sorted((run / FEEDBACK).glob("*.json")):
        record = read_json(path)
        corrections[record["shot_key"]] = record["corrected_type"]
    return predictions, corrections


def save_feedback(run: Path, shot: dict, corrected: str) -> None:
    if corrected not in LABELS:
        raise ValueError("invalid shot or stroke type")
    if corrected in SERVES and not shot["can_serve"]:
        raise ValueError("只有回合第一拍可以是发球。")
    now = datetime.now(timezone.utc)
    _write_atomic(run / FEEDBACK / f"{now:%Y%m%dT%H%M%S%f}-{uuid4().hex}.json", {
        "shot_key": shot["key"], "rally_id": shot["rally"], "shot_id": shot["shot"],
        "frame_id": shot["first_frame"], "model": shot.get("prediction_model"), "predicted_type": shot.get("prediction"),
        "corrected_type": corrected, "created_at": now.isoformat(),
    })
