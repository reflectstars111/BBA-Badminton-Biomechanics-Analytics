"""Project server-only report artifacts into explicit mobile fields, never raw paths."""

from collections import Counter, defaultdict
import json
import math

from ..core.io import read_csv_rows, read_json
from ..tactics import agent, coach_tools, turns
from ..webui.coach_session import CoachSession
from .store import Problem, digest
from . import metadata, coach


class ReviewSession(CoachSession):
    """Use the same edit validation as Gradio. The API commits edits and report by revision in SQLite."""

    def __init__(self, run, actions):
        self.saved = actions
        super().__init__(dict(read_json(run / "webui_report.json"), run_dir=str(run)))

    def _load(self):
        return self.saved

    def _commit(self, actions):
        self.actions = actions
        self.rebuild()


def run_path(store, job):
    return store.folder(job["upload"]) / "runs" / f"{job['id']}_{job['attempt']}"


def number(x):
    try:
        value = float(x)
        return value if math.isfinite(value) else None
    except (ValueError, TypeError):
        return None


def movement(report):
    measured = {p["player_id"]: p for p in report.get("players", [])}
    result = []
    for side in agent.SIDES:
        p = measured.get(side, {})
        distance, speed = number(p.get("total_distance_m")), number(p.get("average_speed_m_s"))
        valid = bool(p.get("valid_frames")) and distance is not None
        result.append(
            dict(
                side=side,
                distance_m=distance if valid else None,
                avg_speed_mps=speed if valid else None,
                max_speed_mps=number(p.get("maximum_speed_m_s")) if valid else None,
                coverage=number(p.get("tracking_coverage_ratio")),
                eligibility="eligible" if valid else "not_eligible",
                reason=None if valid else "缺少有效的标定脚点观测",
            )
        )
    return result


def evidence(rid, events):
    token = rid + ":" + ",".join(str(e["frame"]) for e in events)
    return dict(id="w_" + digest(token)[:20], rally_id=rid, eligibility="experimental", events=events)


def context(session, key, fps, dual):
    states = session.assessments(key) if dual else {}
    for hit in session.groups[key]:
        manual = hit.source == "人工纠正"
        stroke = hit.label if hit.label in agent.STROKES else None
        row = session.evidence.get(key, {}).get(hit.frame, {})
        seconds = hit.seconds if hit.seconds is not None else hit.frame / fps
        angles = {
            k: number(v)
            for k, v in row.items()
            if k.startswith("candidate_") and k.endswith("_deg") and number(v) is not None
        }
        yield dict(
            frame=hit.frame,
            time_ms=round(1000 * seconds),
            side=hit.side if hit.side in agent.SIDES else None,
            stroke=stroke,
            source=("confirmed" if manual else "candidate") if stroke else "unknown",
            level=(states[hit.frame].level or None) if dual else None,
            pressure=session.pressure.get((*key, hit.frame), "未标注"),
            angles_2d_deg=angles if row.get("player_id") == hit.side else {},
        )


def summary(rows, dual):
    stats = turns.breakdown(rows)
    fields = ("pressure", "kept", "even", "lost")
    available = dual and stats["complete"] > 0
    return dict(
        eligibility="experimental" if available else "not_eligible",
        reason=None if available else "缺少可判定的连续三拍",
        pending=stats["missing"] if dual else None,
        **{k: stats[k] if available else None for k in fields},
    )


def report_status(result):
    if result["scope"] != "dual_side":
        return "partial", "部分球员指标缺少有效观测。"
    if not result["analysis_video_url"]:
        return "partial", "分析成片不可用，请查看原片。"
    if result["initiative"]["eligibility"] == "not_eligible":
        return "partial", result["initiative"]["reason"]
    return "success", None


def project(session, job, upload, media, revision):
    report = session.report
    players = movement(report)
    sides = {p["side"] for p in players if p["eligibility"] == "eligible"}
    dual = len(sides) == 2
    scope = "dual_side" if dual else next(iter(sides)) + "_only" if sides else "unavailable"
    counts = defaultdict(Counter)
    rallies, lookup, windows = [], {}, {}
    phases, speeds = defaultdict(list), defaultdict(list)
    for p in report.get("biomechanics", {}).get("phases", []):
        if p.get("phase_eligibility") == "eligible":
            phases[str(p["rally_id"])].append(
                dict(
                    phase=p["phase"],
                    side=p["player_id"],
                    start_frame=int(p["start_frame"]),
                    end_frame=int(p["end_frame"]),
                )
            )
    for p in report.get("shot_speed", {}).get("shots", []):
        if p.get("status") == "estimated":
            speeds[str(p["rally_id"])].append(
                dict(
                    frame=p["contact_frame"],
                    side=p["player_id"],
                    speed_kmh=number(p.get("speed_kmh")),
                    eligibility="experimental",
                )
            )
    raw = {str(x["rally_id"]): x for x in read_csv_rows(session.run / "rallies.csv")}
    for key in session.keys:
        rid = key[1]
        row = raw[rid]
        events = list(context(session, key, upload["fps"], dual))
        lookup[key] = {e["frame"]: e for e in events}
        for event in events:
            counts[event["side"], event["stroke"]][event["source"]] += 1
        rallies.append(
            dict(
                rally_id=rid,
                source_start_frame=int(row["start_frame"]),
                source_end_frame=int(row["end_frame"]),
                fps=upload["fps"],
                source_start_ms=round(float(row["start_time"]) * 1000),
                duration_ms=round(float(row["duration_seconds"]) * 1000),
                events=events,
                phases=phases[rid],
                estimated_speeds=speeds[rid],
            )
        )
    strokes = [
        dict(side=s, label=k, confirmed=v["confirmed"], pending=v["candidate"] + v["unknown"])
        for (s, k), v in counts.items()
    ]

    def remember(key, frames, levels=None):
        events = [dict(lookup[key][f]) for f in frames]
        if levels:
            for event, level in zip(events, levels):
                event["level"] = level or None
        item = evidence(key[1], events)
        windows.setdefault(item["id"], item)
        return item["id"]

    rows = turns.turns(session) if dual else []
    for turn in rows:
        remember(turn.key, turn.frames, turn.levels)
    cards = []
    for side, data in (session.tactics()["sides"].items() if dual else []):
        rec = data.get("recommendation")
        if not rec:
            continue
        ex, title = rec["example"], rec["topic"]
        key = ex["video_stem"], ex["rally"]
        ref = remember(key, ex["frames"])
        if title in data["patterns"]:
            n = data["patterns"][title]["windows"]
        elif len(ex["strokes"]) == 2:
            n = agent._pair_count(data, ex)
        else:
            n = data["counts"][ex["strokes"][0]]
        cards.append(
            dict(
                side=side,
                title=title,
                detail=rec["reason"],
                drill=rec["drill"],
                sample_size=n,
                evidence_ids=[ref],
                eligibility="experimental",
                tendencies=data["tendencies"],
            )
        )
    return dict(
        analysis_id=job["id"],
        revision=revision,
        scope=scope,
        identity_confirmed=False,
        calibration="validated",
        media_url=upload["media_url"],
        **media,
        players=players,
        strokes=strokes,
        initiative=summary(rows, dual),
        initiative_by_side={s: summary([t for t in rows if t.side == s], dual) for s in agent.SIDES},
        shuttle_avg_px_s=number(report.get("shuttle", {}).get("average_image_speed_px_s")),
        coach_cards=cards,
        rallies=rallies,
        evidence=list(windows.values()),
    )


def answer(store, job, question):
    report = json.loads(job["report"])
    result = retrieve(store, job, question, report)
    if store.ai:
        coach.expand(result, report, question)
    return result


def retrieve(store, job, question, report):
    cases = []
    if any(
        key in question.query
        for key in ("打法倾向", "优缺点", "对手策略", "如何改进", "训练建议", "怎么练")
    ):
        cards = [c for c in report["coach_cards"] if c["side"] == question.side]
        if cards:
            card = cards[0]
            refs = card["evidence_ids"]
            tendency = "、".join(card["tendencies"]) or "跨回合样本不足，先核对这组片段"
            return dict(
                answer=f"打法倾向　{tendency}。{card['detail']} {card['drill']}",
                sample_size=card["sample_size"],
                revision=job["revision"],
                mode="report",
                evidence_ids=refs,
                evidence=[e for e in report["evidence"] if e["id"] in refs],
            )
        return dict(
            answer="暂无可由片段支持的建议，请先复核击球。",
            sample_size=0,
            revision=job["revision"],
            mode="report",
            evidence_ids=[],
            evidence=[],
        )
    if report["scope"] != "dual_side":
        text = "当前报告缺少双端观测，请先查看可用的单端指标。"
    else:
        session = ReviewSession(run_path(store, job), json.loads(job["actions"]))
        try:
            text, cases = coach_tools.answer(session, question.side, question.query, use_model=False)
        except ValueError:
            text = "请明确球种或复盘主题，例如「吊球后对手怎么回」或「攻防转折」。"
    lookup = {r["rally_id"]: {e["frame"]: e for e in r["events"]} for r in report["rallies"]}
    known = {w["id"]: w for w in report["evidence"]}
    items = {}
    for index, hits in cases[:50]:
        rid = session.keys[index][1]
        item = evidence(rid, [lookup[rid][h.frame] for h in hits])
        items[item["id"]] = known.get(item["id"], item)
    return dict(
        answer=text,
        sample_size=len(cases),
        evidence_ids=list(items),
        evidence=list(items.values()),
        revision=job["revision"],
        mode="coach",
    )


def revise(store, job, upload, change):
    if change.revision != job["revision"]:
        raise conflict()
    session = ReviewSession(run_path(store, job), json.loads(job["actions"]))
    try:
        if change.op == "undo":
            session.undo()
        else:
            index = next(i for i, key in enumerate(session.keys) if key[1] == change.rally_id)
            session.edit(index, change.frame, change.op, change.side, change.stroke, change.pressure)
    except (StopIteration, ValueError):
        raise Problem(422, "INVALID_ACTION", "请核对回合、帧号、操作与球种。") from None
    old = json.loads(job["report"])
    media = {k: old[k] for k in ("analysis_video_url", "charts")}
    result = project(session, job, upload, media, job["revision"] + 1)
    result["timeline"] = old.get("timeline")
    result["chart_metadata"] = old.get("chart_metadata", [])
    metadata.add_quality(run_path(store, job), result["rallies"])
    return session.actions, result


def conflict():
    return Problem(409, "REVISION_CONFLICT", "复核记录已更新，请刷新后再确认。")
