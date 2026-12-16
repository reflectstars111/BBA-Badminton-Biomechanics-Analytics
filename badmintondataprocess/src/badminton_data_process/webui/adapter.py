from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any, Callable

from badminton_data_process.core.io import read_json
from badminton_data_process.core.paths import RunLayout
from badminton_data_process.pipeline.full import run_full_analysis
from badminton_data_process.pipeline.run import run_pipeline
from badminton_data_process.webui.court_annotation import MANUAL_MAX_OUT_OF_BOUNDS_RATIO
from badminton_data_process.webui.reporting import build_web_report


INPUT_KINDS = ("uncut", "clipped")
VIEW_KINDS = ("overhead", "low")
MODE_CONFIGS = {
    ("uncut", "overhead"): Path("configs/production/full_video_gpu.yaml"),
    ("uncut", "low"): Path("configs/webui/low_angle_gpu.yaml"),
    ("clipped", "overhead"): Path("configs/webui/clipped_overhead_gpu.yaml"),
    ("clipped", "low"): Path("configs/webui/clipped_low_angle_gpu.yaml"),
}


@dataclass(frozen=True, slots=True)
class RunSpecification:
    """UI-neutral input with the same semantics as ``bdp pipeline run``."""

    input_video: Path
    run_id: str
    root: Path
    config_path: Path | None = None
    stop_after: str | None = None
    skip_visualize: bool = False
    skip_demo: bool = False
    force: bool = False
    runs_dir: Path | None = None


@dataclass(frozen=True, slots=True)
class WebAnalysisRequest:
    input_video: Path
    input_kind: str
    view_kind: str
    run_id: str
    root: Path
    runs_dir: Path | None = None
    manual_reference_points: list[float] | None = None
    enable_shot_speed: bool = True
    net_top_points: list[float] | None = None
    shuttle_backend: str = "default"
    shared_source: bool = False


def shuttle_backend_overrides(root: Path, backend: str) -> dict[str, Any]:
    if backend == "default":
        return {}
    if backend != "wfbarnet":
        raise ValueError(f"Unsupported shuttle backend: {backend!r}")
    weights = Path(root).resolve().parent / "weights/wfbarnet/model_best.pt"
    return {"tactical_analysis": {"extended_review": True}, "shuttle_tracking": {
        "model": "wfbarnet", "wfbarnet_weights": weights.as_posix(),
        "wfbarnet_threshold": 0.35, "tracknet_device": "cuda",
    }}


def stroke_classification_overrides(root: Path) -> dict[str, Any]:
    base = root.resolve().parent
    preferred = base / "weights/wfbarnet/bst/bst_CG_AP_JnB_bone_merged_10.pt"
    bundled = base / "weights/bst/bst_AP_JnB_bone_train_partial_0p25_merged_2.pt"
    use_ap = not preferred.is_file() and bundled.is_file()
    return {"biomechanics_analysis": {
        "classification_backend": "bst",
        "bst_repository": "",
        "bst_weights": str(bundled if use_ap else preferred),
        "bst_model_name": "BST_AP" if use_ap else "BST_CG_AP",
        "bst_pose_style": "JnB_bone",
        "bst_seq_len": 30,
        "bst_num_classes": 25,
    }}



def resolve_mode_config(root: Path, input_kind: str, view_kind: str) -> Path:
    """Map explicit user choices to a reviewed pipeline profile."""

    if input_kind not in INPUT_KINDS:
        raise ValueError(f"Unsupported input kind: {input_kind!r}")
    if view_kind not in VIEW_KINDS:
        raise ValueError(f"Unsupported view kind: {view_kind!r}")
    config_path = Path(root) / MODE_CONFIGS[(input_kind, view_kind)]
    if not config_path.is_file():
        raise FileNotFoundError(f"WebUI mode configuration does not exist: {config_path}")
    return config_path


def submit_web_analysis(
    request: WebAnalysisRequest,
    progress_callback: Callable[[str, int, int], None] | None = None,
) -> tuple[Path, dict[str, Any], dict[str, Any]]:
    """Run the one-click workflow and build its detailed UI-neutral report."""

    if os.environ.get("BBA_CLUSTER_MODE", "").lower() in {"1", "true", "yes"}:
        return submit_cluster_analysis(request)

    config_path = resolve_mode_config(request.root, request.input_kind, request.view_kind)
    overrides: dict[str, Any] = {"shot_speed": {
        "enabled": request.enable_shot_speed, "net_top_points": request.net_top_points,
    }}
    overrides.update(shuttle_backend_overrides(request.root, request.shuttle_backend))
    overrides.update(stroke_classification_overrides(request.root))
    if request.view_kind == "low":
        fallback = request.root.resolve().parent / "weights/bst/bst_0_JnB_bone_merged_2.pt"
        if fallback.is_file() and os.environ.get("BBA_BST_FALLBACK") != "off":
            overrides["biomechanics_analysis"]["bst_fallback_weights"] = str(fallback)
        if os.environ.get("BBA_POSE_MODE") == "performance":
            overrides["player_tracking"] = {"rtmpose_mode": "performance"}
    if request.manual_reference_points is not None:
        if len(request.manual_reference_points) != 8:
            raise ValueError("manual court reference must contain four normalized x,y pairs")
        overrides["court_calibration"] = {
                "reference_points": request.manual_reference_points,
                # The user already reviewed this standard-court model in the
                # WebUI. Preserve off-frame corners in the pipeline; the
                # downstream geometric and line-support gates still apply.
                "max_out_of_bounds_ratio": MANUAL_MAX_OUT_OF_BOUNDS_RATIO,
        }
    run_dir, summary = run_full_analysis(
        request.input_video,
        run_id=request.run_id,
        config_path=config_path,
        root=request.root,
        runs_dir=request.runs_dir,
        config_overrides=overrides,
        progress_callback=progress_callback,
    )
    report = build_web_report(run_dir)
    return run_dir, summary, report


def submit_cluster_analysis(
    request: WebAnalysisRequest,
    *,
    partition: str | None = None,
    poll_seconds: float = 3.0,
) -> tuple[Path, dict[str, Any], dict[str, Any]]:
    """Submit the analysis to Slurm and wait for its persisted run artifacts."""

    root = Path(request.root).resolve()
    request_dir = root / "runs" / ".cluster_requests"
    request_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "input_video": "",
        "input_kind": request.input_kind,
        "view_kind": request.view_kind,
        "run_id": request.run_id,
        "root": str(root),
        "runs_dir": str(request.runs_dir) if request.runs_dir else None,
        "manual_reference_points": request.manual_reference_points,
        "enable_shot_speed": request.enable_shot_speed,
        "net_top_points": request.net_top_points,
        "shuttle_backend": request.shuttle_backend,
    }
    if request.shared_source:
        shared_upload = request.input_video.resolve()
    else:
        shared_upload = request_dir / "uploads" / f"{request.run_id}{Path(request.input_video).suffix.lower()}"
        shared_upload.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(request.input_video, shared_upload)
    payload["input_video"] = str(shared_upload)
    request_path = request_dir / f"{request.run_id}.json"
    request_path.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
    # The WebUI package root is ``badmintondataprocess``; cluster scripts live
    # one level above it in the deployment project root.
    job_script = root.parent / "cluster" / "bba_analysis.sbatch"
    if not job_script.is_file():
        raise FileNotFoundError(f"Cluster job script does not exist: {job_script}")
    selected_partition = partition or os.environ.get("BBA_SLURM_PARTITION", "a100x4")
    command = ["sbatch", f"--partition={selected_partition}", str(job_script), str(request_path)]
    submitted = subprocess.run(command, cwd=root, check=True, capture_output=True, text=True)
    job_id = submitted.stdout.strip().split(";")[-1].strip()
    error_path = request_path.with_suffix(".error.json")
    state_path = request_path.with_suffix(".state.json")
    try:
        while True:
            if error_path.is_file():
                error = json.loads(error_path.read_text(encoding="utf-8"))
                raise RuntimeError(error.get("message", "Slurm analysis failed"))
            run_state = read_run_state(root, request.run_id, request.runs_dir)
            if run_state.get("status") in {"success", "failed", "rejected", "empty"}:
                break
            if state_path.is_file():
                state = json.loads(state_path.read_text(encoding="utf-8"))
                if state.get("status") == "failed":
                    raise RuntimeError(state.get("message", "Slurm analysis failed"))
            queue = subprocess.run(
                ["squeue", "-h", "-j", job_id, "-o", "%T"],
                capture_output=True,
                text=True,
                check=False,
            ).stdout.strip()
            if not queue and not run_state.get("stages"):
                accounting = subprocess.run(
                    ["sacct", "-n", "-X", "-j", job_id, "--format=State", "--starttime", "now-2days"],
                    capture_output=True,
                    text=True,
                    check=False,
                ).stdout.strip()
                if accounting and any(token in accounting for token in ("FAILED", "CANCELLED", "OUT_OF_MEMORY", "TIMEOUT")):
                    raise RuntimeError(f"Slurm job {job_id} ended with {accounting.strip()}")
            time.sleep(poll_seconds)
    finally:
        request_path.unlink(missing_ok=True)
        error_path.unlink(missing_ok=True)
        state_path.unlink(missing_ok=True)
    run_dir = Path(str(run_state["run_dir"]))
    summary_path = run_dir / "analysis_summary.json"
    summary = read_json(summary_path) if summary_path.is_file() else {}
    return run_dir, summary, build_web_report(run_dir)


def submit_run(specification: RunSpecification) -> Path:
    """Call the single research pipeline Interface; no UI-side orchestration."""

    return run_pipeline(
        input_video=specification.input_video,
        run_id=specification.run_id,
        config_path=specification.config_path,
        root=specification.root,
        stop_after=specification.stop_after,
        skip_visualize=specification.skip_visualize,
        skip_demo=specification.skip_demo,
        force=specification.force,
        runs_dir=specification.runs_dir,
    )


def read_run_state(root: Path, run_id: str, runs_dir: Path | None = None) -> dict[str, Any]:
    """Read status and browseable artifacts without mutating historical runs."""

    layout = RunLayout.create(root, run_id, runs_dir or "runs")
    if not layout.manifest_json.is_file():
        return {
            "run_id": run_id,
            "run_dir": str(layout.run_dir),
            "status": "missing",
            "capability": "near_only; dual-side observation is experimental",
            "stages": [],
            "artifacts": [],
        }
    manifest = read_json(layout.manifest_json)
    stages = list(manifest.get("stages", []))
    artifacts = [
        artifact
        for stage in stages
        for artifact in stage.get("artifacts", [])
    ]
    status = stages[-1].get("status", "pending") if stages else "pending"
    return {
        "run_id": manifest.get("run_id", run_id),
        "run_dir": manifest.get("run_dir", str(layout.run_dir)),
        "status": status,
        "capability": "near_only; dual-side observation is experimental",
        "stages": stages,
        "artifacts": artifacts,
    }
