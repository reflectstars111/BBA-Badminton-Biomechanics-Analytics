"""One durable worker per private store. No GPU work in the HTTP event loop."""

from filelock import FileLock
import json
import logging
import os
from time import monotonic, sleep, time

from ..core.io import read_json
from ..core.schemas import STAGE_ORDER
from ..webui.adapter import submit_web_analysis, WebAnalysisRequest
from ..webui.app import estimate_remaining_seconds
from .schemas import Report
from . import match_profile, metadata
from .reports import project, report_status, ReviewSession, run_path

LOG = logging.getLogger("bba.mobile")
STAGES = [s.value for s in STAGE_ORDER]
REASONS = {
    "empty": "未找到可用回合，请检查机位和片段。",
    "rejected": "素材或标定未通过质量检查，请核对场地和视频。",
    "failed": "分析未完成，请重试或联系管理员。",
}


def recover(store):
    # Only the holder of the process lock may conclude a previous worker has stopped.
    with store.connect(True) as db:
        db.execute(
            """UPDATE jobs SET status=CASE WHEN attempt<2 THEN 'queued' ELSE 'failed' END,
                      reason='计算进程中断',stage=NULL,progress=NULL,updated=? WHERE status='running'""",
            (int(time()),),
        )


def claim(store):
    with store.connect(True) as db:
        row = db.execute(
            "SELECT id FROM jobs WHERE status='queued' ORDER BY created,rowid LIMIT 1"
        ).fetchone()
        if not row:
            return None
        db.execute(
            """UPDATE jobs SET status='running',attempt=attempt+1,stage='main_view',eta=NULL,
                   progress=0,reason=NULL,updated=? WHERE id=?""",
            (int(time()), row["id"]),
        )
        return db.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone()


def stages(run):
    try:
        return read_json(run / "manifest.json").get("stages", [])
    except (OSError, ValueError):
        return []


def live(job, run):
    known = stages(run)
    if known:
        n = sum(s["status"] in ("success", "skipped") for s in known)
        boundary = round(n * 100 / len(STAGES), 1)
        if n == len(known) and n < len(STAGES) and boundary >= (job["progress"] or 0):
            return STAGES[n], boundary
    return job["stage"], job["progress"]


def execute(store, job):
    folder = store.folder(job["upload"])
    run = run_path(store, job)
    params = json.loads(job["params"])
    request = WebAnalysisRequest(
        input_video=folder / "source.mp4",
        input_kind=params["input_kind"],
        view_kind=params["view_kind"],
        root=store.root,
        runs_dir=run.parent,
        run_id=run.name,
        manual_reference_points=params["reference_points"],
        enable_shot_speed=params["enable_shot_speed"],
        net_top_points=params["net_top_points"],
        shuttle_backend=os.getenv("BBA_SHUTTLE_BACKEND", "default"),
        shared_source=True,
    )
    last = 0.0
    starts = {}
    high_water = 0.0

    def progress(stage, current, total):
        nonlocal last, high_water
        if stage not in STAGES or total <= 0 or (monotonic() - last < 0.6 and current < total):
            return
        last = monotonic()
        began = starts.setdefault(stage, last)
        eta = estimate_remaining_seconds(
            {"stages": stages(run)},
            dict(
                stage=stage,
                completed_units=current,
                total_units=total,
                stage_elapsed_seconds=last - began,
            ),
        )
        pct = round(100 * (STAGES.index(stage) + min(1, current / total)) / len(STAGES), 1)
        # Replaying an interrupted parallel stage must not move the UI backwards.
        if pct < high_water:
            return
        high_water = pct
        if pct >= 99:
            # Identity extraction and report validation still follow video rendering.
            eta = None
        with store.connect(True) as db:
            db.execute(
                "UPDATE jobs SET stage=?,progress=?,eta=?,updated=? WHERE id=? AND status='running'",
                (stage, min(99, pct), None if eta is None else round(eta), int(time()), job["id"]),
            )

    try:
        folder_run, summary, raw = submit_web_analysis(request, progress)
        if folder_run.resolve() != run or summary.get("status") != "success":
            raise RuntimeError("No complete analysis")
        records = stages(run)
        if not any(s["name"] == "court_calibration" and s["status"] == "success" for s in records):
            raise RuntimeError("Missing validated calibration")
        with store.connect() as db:
            upload = json.loads(
                db.execute("SELECT info FROM uploads WHERE id=?", (job["upload"],)).fetchone()[0]
            )
        result = project(ReviewSession(run, []), job, upload, {}, 1)
        video = run / raw["match"]["analysis_video"]
        result["timeline"] = metadata.video_timeline(video, result["rallies"])
        metadata.add_quality(run, result["rallies"])
        features = match_profile.prepare(run, folder / "source.mp4", result, upload)
        with store.connect(True) as db:

            def register(path, mime):
                return store.register_media(db, job["owner"], job["upload"], path, mime)

            result["analysis_video_url"] = register(video, "video/mp4") if video.is_file() else None
            result["charts"] = {
                path.stem: register(path, "image/png")
                for path in sorted((run / "outputs/tracking_charts").glob("*.png"))
            }
            result["chart_metadata"] = list(metadata.charts(result["charts"], result["rallies"], result["scope"]))
            state, reason = report_status(result)
            db.execute("INSERT INTO match_profiles(job,features) VALUES(?,?)", (job["id"],features))
            db.execute(
                """UPDATE jobs SET status=?,stage='demo_rendering',progress=100,reason=?,
                          report=?,revision=1,updated=? WHERE id=?""",
                (
                    state,
                    reason,
                    Report.model_validate(result).model_dump_json(),
                    int(time()),
                    job["id"],
                ),
            )
    except Exception:
        LOG.exception("analysis %s stopped", job["id"])
        bad = next((s for s in stages(run) if s.get("status") in ("rejected", "empty", "failed")), {})
        state = bad.get("status", "failed")
        with store.connect(True) as db:
            db.execute(
                "UPDATE jobs SET status=?,stage=COALESCE(?,stage),reason=?,updated=? WHERE id=?",
                (state, bad.get("name"), REASONS[state], int(time()), job["id"]),
            )


def work(store, once=False):
    with FileLock(str(store.home / "compute.lock"), timeout=0):
        recover(store)
        cleanup_at = 0
        while True:
            if monotonic() >= cleanup_at:
                try:
                    store.cleanup()
                except OSError:
                    LOG.exception("Storage cleanup failed")
                cleanup_at = monotonic() + 3600
            job = claim(store)
            if job:
                execute(store, job)
            if once:
                return
            if not job:
                sleep(0.8)
