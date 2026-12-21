"""Private practice projected from immutable video observations and the current report revision."""

import itertools
import json
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Literal

from fastapi import Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.background import BackgroundTask
from starlette.responses import FileResponse

from . import match_profile, practice_bank, reports
from .identity import IdentityMap
from .practice import Clip, Record, Reveal
from .store import Problem, digest, dump, missing, owned

BANDS = {"主动": "A", "半主动": "A", "均势": "N", "被动": "P", "半被动": "P"}
CHOICES = {"A": "ACTIVE", "P": "PRESSURED", "N": "EVEN"}
Pick = Literal["A", "B", "ACTIVE", "EVEN", "PRESSURED", "UNSURE"]


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=1)
    profile_version: int = Field(ge=0)
    players: tuple[str, str] | None = None
    match: str = Field(default="", max_length=64)
    near_by_rally: dict[str, Literal[1, 2]] = Field(
        default_factory=dict, max_length=1000
    )


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choice: Pick


class Outcome(BaseModel):
    choice: Pick
    answer: Pick
    correct: bool | None
    clips: list[Reveal]


class Drill(BaseModel):
    id: str
    player_id: str
    opponent_id: str
    side: Literal["near", "far"]
    clips: list[Clip]
    result: Outcome | None


class Companion(BaseModel):
    analysis_id: str
    status: Literal["appearance_candidate", "confirmed_pair"]
    reversed_ends: bool | None


class Training(BaseModel):
    method: Literal["upload_estimate_v1"] = "upload_estimate_v1"
    bank_id: str
    profile: IdentityMap
    settings: Edit
    peer: IdentityMap | None
    candidates: list[Companion]
    players: dict[str, str]
    records: list[Record]
    windows: int
    questions: list[Drill]
    correct: int
    counted: int
    skipped: int
    reasons: list[str]


def read(store, owner, key):
    with store.connect() as db:
        job = owned(db, "jobs", key, owner)
        if not job["revision"]:
            raise Problem(409, "REPORT_UNAVAILABLE", "报告尚未完成。")
        info = json.loads(owned(db, "uploads", job["upload"], owner)["info"])
        row = db.execute("SELECT * FROM match_profiles WHERE job=?", (key,)).fetchone()
    report = json.loads(job["report"])
    video = store.folder(job["upload"]) / "source.mp4"
    if not row:
        # Backfill legacy jobs once. Never hold the SQLite write lock while decoding video.
        raw = match_profile.prepare(reports.run_path(store, job), video, report, info)
        with store.connect(True) as db:
            owned(db, "jobs", key, owner)
            db.execute(
                "INSERT OR IGNORE INTO match_profiles(job,features) VALUES(?,?)",
                (key, raw),
            )
            row = db.execute(
                "SELECT * FROM match_profiles WHERE job=?", (key,)
            ).fetchone()
    features = json.loads(row["features"])
    edit = json.loads(row["mapping"] or "{}")
    profile = match_profile.resolve(report, features, row["version"], edit, owner)
    return SimpleNamespace(
        key=key,
        owner=owner,
        report=report,
        video=video,
        features=features,
        edit=edit,
        profile=profile,
        day=datetime.fromtimestamp(job["created"], tz=timezone.utc).date().isoformat(),
        title=edit.get("match") or info.get("file_name", "上传比赛"),
    )


def check(db, items):
    for item in items:
        current = db.execute(
            """SELECT j.revision,p.version FROM jobs j JOIN match_profiles p ON p.job=j.id
                            WHERE j.id=? AND j.owner=?""",
            (item.key, item.owner),
        ).fetchone()
        if not current:
            raise missing()
        if tuple(current) != (item.profile.revision, item.profile.profile_version):
            raise Problem(409, "TRAINING_CHANGED", "报告或选手映射已更新，请重新读取。")


def edit_profile(store, item, body):
    if item.profile.method in ("catalog", "unavailable"):
        raise Problem(409, "MAPPING_LOCKED", "已核验的固定样本或非双端报告不支持改绑。")
    if (body.revision, body.profile_version) != (
        item.profile.revision,
        item.profile.profile_version,
    ):
        raise Problem(409, "TRAINING_CHANGED", "报告或选手映射已更新。")
    if body.players and (
        any(not n or len(n) > 40 for n in body.players)
        or body.players[0].casefold() == body.players[1].casefold()
    ):
        raise Problem(422, "INVALID_PLAYERS", "请填写两个不同且不超过 40 字的选手名。")
    if not set(body.near_by_rally) <= {r["rally_id"] for r in item.report["rallies"]}:
        raise Problem(422, "INVALID_RALLY", "回合编号不存在。")
    settings = body.model_dump(
        exclude={"revision", "profile_version"}, exclude_defaults=True
    )
    if settings == item.edit:
        return
    with store.connect(True) as db:
        check(db, [item])
        db.execute(
            "UPDATE match_profiles SET mapping=?,version=version+1 WHERE job=?",
            (dump(settings), item.key),
        )
        db.execute(
            "DELETE FROM match_progress WHERE job=? OR peer=?", (item.key, item.key)
        )


def candidates(db, item):
    first = next(iter(item.features["pairs"].values()), None)
    for row in db.execute(
        """SELECT j.id,p.features,p.mapping FROM jobs j JOIN match_profiles p ON p.job=j.id
                           WHERE j.owner=? AND j.id<>? ORDER BY j.created DESC LIMIT 100""",
        (item.owner, item.key),
    ):
        features = json.loads(row["features"])
        if match_profile.duplicate(item.features, features):
            continue
        flip = match_profile.align(first, next(iter(features["pairs"].values()), None))
        edit = json.loads(row["mapping"] or "{}")
        names = edit.get("players") or []
        if item.edit.get("players") and {n.casefold() for n in names} == {
            n.casefold() for n in item.edit["players"]
        }:
            status = "confirmed_pair"
        elif flip is not None:
            status = "appearance_candidate"
        else:
            continue
        yield Companion(
            analysis_id=row["id"],
            status=status,
            reversed_ends=None if flip is None else bool(flip),
        )


def event_key(e):
    return tuple(e.get(k) for k in ("frame", "time_ms", "side", "source", "stroke"))


def windows(item):
    """Keep explicit three-contact evidence only. Never bridge an unknown or edited contact."""
    p = item.profile
    mapped = {r.rally_id: r for r in p.rallies}
    events = defaultdict(dict)
    for w in item.report["evidence"]:
        if w["eligibility"] in ("experimental", "eligible") and len(w["events"]) == 3:
            events[w["rally_id"]][tuple(map(event_key, w["events"]))] = w["events"]
    used = set()
    for r in item.report["rallies"]:
        rid = r["rally_id"]
        quality = r.get("quality") or {}
        if (
            rid not in mapped
            or quality.get("grade") not in ("good", "review")
            or quality.get("calibration_ok") is not True
        ):
            continue
        raw = r["events"]
        counts = Counter(e["frame"] for e in raw)
        fps = r["fps"]
        for i in range(len(raw) - 2):
            group = raw[i : i + 3]
            hits = events[rid].get(tuple(map(event_key, group)))
            if not hits or any(
                e["source"] != "candidate"
                or e.get("pressure") not in ("未标注", "", None)
                or not e["stroke"]
                or e["stroke"] in ("无法判定", "未知", "待核")
                or counts[e["frame"]] != 1
                for e in group
            ):
                continue
            a, b, c = hits
            if (a["side"], b["side"], c["side"]) not in (
                ("near", "far", "near"),
                ("far", "near", "far"),
            ):
                continue
            if "发球" in (b["stroke"], c["stroke"]) or any(
                e["level"] not in BANDS for e in hits
            ):
                continue
            frames = [r["source_start_frame"] + e["frame"] for e in hits]
            if (
                not r["source_start_frame"]
                <= frames[0]
                < frames[1]
                < frames[2]
                < r["source_end_frame"]
            ):
                continue
            if any(
                not 0.15 <= (y - x) / fps <= 3 for x, y in itertools.pairwise(frames)
            ):
                continue
            if tuple(frames) in used:
                continue
            used.add(tuple(frames))
            yield {
                "job": item.key,
                "match_id": p.match_id,
                "source_id": p.source_id,
                "rally_id": rid,
                "side": a["side"],
                "player": getattr(mapped[rid], a["side"]),
                "opponent": getattr(mapped[rid], b["side"]),
                "frames": frames,
                "fps": fps,
                "code": "".join(BANDS[e["level"]] for e in hits),
                "strokes": [e["stroke"] for e in hits],
                "levels": [e["level"] for e in hits],
                "start": max(r["source_start_frame"], frames[0] - round(0.85 * fps)),
                "stop": min(r["source_end_frame"], frames[2] + round(0.7 * fps) + 1),
            }


def eligible(a, b):
    if not all(p.identity_confirmed and p.match_confirmed for p in (a, b)):
        return "请先核对两场的选手、回合站位和场次标识。"
    if set(a.players) != set(b.players):
        return "两场选手不一致。"
    if a.source_id == b.source_id or a.match_id == b.match_id:
        return "同源或同场比赛不组成跨场对照。"
    return None


def generate(items):
    reasons = []
    rows = [list(windows(x)) for x in items]
    p = items[0].profile
    if p.method == "unavailable":
        reasons.append("需要双端报告。")
    if p.unresolved_rallies:
        reasons.append("部分回合站位待确认，已从统计和出题中排除。")
    if not rows[0]:
        reasons.append("缺少质量合格、连续且未经人工改写的已知三拍。")
    if len(items) == 2:
        reason = eligible(p, items[1].profile)
        if match_profile.duplicate(items[0].features, items[1].features):
            reason = "两份视频同源或画面高度重合，不能跨场计分。"
        if reason:
            return {}, [], [reason], "", 0
    records = []
    for item, group in zip(items, rows):
        for player in item.profile.players:
            match = SimpleNamespace(
                id=item.profile.match_id, day=item.day, event=item.title
            )
            records.extend(
                practice_bank.baseline(group, match, player, item.profile.players)
            )
    key = digest(
        dump(
            [
                "personal-v1",
                [(i.key, i.profile.revision, i.profile.profile_version) for i in items],
            ]
        )
    )
    deck = {}
    used = set()
    index = defaultdict(list)

    def signature(w):
        return (w["player"], w["side"], *w["strokes"][:2], w["code"][0])

    if len(items) == 2:
        for w in rows[1]:
            index[signature(w)].append(w)
    for a in rows[0]:
        if len(deck) >= 30:
            break
        selected = [a]
        if len(items) == 2:
            b = next(
                (
                    x
                    for x in index[signature(a)]
                    if practice_bank.compatible(a, x)
                    and not any((x["source_id"], f) in used for f in x["frames"])
                ),
                None,
            )
            if not b:
                continue
            selected.append(b)
        keys = {(w["source_id"], f) for w in selected for f in w["frames"]}
        if keys & used:
            continue
        used.update(keys)
        seed = digest(dump([key, [(w["rally_id"], w["frames"]) for w in selected]]))
        deck[seed[:32]] = selected if int(seed[-1], 16) % 2 else selected[::-1]
    if not deck and len(items) == 2:
        reasons.append("未找到起手、节奏与第三拍档位符合条件的跨场对照。")
    return deck, records, reasons, key, sum(map(len, rows))


def target(pair):
    if len(pair) == 1:
        return CHOICES[pair[0]["code"][2]]
    return "A" if pair[0]["code"][2] == "A" else "B"


def card(db, items, state):
    deck, records, reasons, key, total = state
    first, last = items[0], items[-1]
    profile = first.profile
    saved = dict(
        db.execute(
            "SELECT question,choice FROM match_progress WHERE job=? AND peer=? AND choice IS NOT NULL",
            (first.key, last.key),
        )
    )
    questions = []
    correct = counted = skipped = 0
    suffix = "?against=" + last.key if len(items) == 2 else ""
    for qid, pair in deck.items():
        clips = []
        reveals = []
        choice = saved.get(qid)
        for slot, w in zip("AB", pair):
            url = f"/api/v1/analyses/{first.key}/training/{qid}/clips/{slot}/"
            offsets = [round((f - w["start"]) * 1000 / w["fps"]) for f in w["frames"]]
            clips.append(
                Clip(
                    slot=slot,
                    preview_url=url + "preview" + suffix,
                    first_two_ms=offsets[:2],
                )
            )
            if choice:
                reveals.append(
                    Reveal(
                        slot=slot,
                        replay_url=url + "replay" + suffix,
                        match_id=w["match_id"],
                        source_id=w["source_id"],
                        rally_id=w["rally_id"],
                        source_frames=w["frames"],
                        clip_ms=offsets,
                        levels=w["levels"],
                        strokes=w["strokes"],
                    )
                )
        result = None
        if choice:
            answer = target(pair)
            result = Outcome(
                choice=choice,
                answer=answer,
                correct=None if choice == "UNSURE" else choice == answer,
                clips=reveals,
            )
            skipped += choice == "UNSURE"
            counted += choice != "UNSURE"
            correct += choice == answer
        questions.append(
            Drill(
                id=qid,
                player_id=pair[0]["player"],
                opponent_id=pair[0]["opponent"],
                side=pair[0]["side"],
                clips=clips,
                result=result,
            )
        )
    return Training(
        bank_id=key,
        profile=profile,
        peer=last.profile if len(items) == 2 else None,
        settings=Edit(
            revision=profile.revision,
            profile_version=profile.profile_version,
            **first.edit,
        ),
        candidates=list(candidates(db, first)),
        players=profile.players,
        records=records,
        windows=total,
        questions=questions,
        correct=correct,
        counted=counted,
        skipped=skipped,
        reasons=reasons,
    )


def mount(api, store, owner, decoder):
    auth = Depends(owner)
    base = "/analyses/{id}/training"

    def training(id: str, against: str | None = None, user=auth):
        items = [read(store, user, id)]
        if against:
            items.append(read(store, user, against))
        return items, generate(items)

    session = Depends(training)

    @api.get(base, response_model=Training)
    def get(data=session):
        items, state = data
        with store.connect() as db:
            check(db, items)
            return card(db, items, state)

    @api.put(base + "/identity", response_model=Training)
    def update(id: str, body: Edit, user=auth):
        item = read(store, user, id)
        edit_profile(store, item, body)
        return get(training(id, None, user))

    @api.post(base + "/{qid}/answer", response_model=Training)
    def vote(qid: str, body: Selection, data=session):
        items, state = data
        pair = state[0].get(qid)
        if not pair:
            raise missing()
        options = (
            ("A", "B", "UNSURE")
            if len(pair) == 2
            else ("ACTIVE", "EVEN", "PRESSURED", "UNSURE")
        )
        if body.choice not in options:
            raise Problem(422, "INVALID_CHOICE", "选项与题型不符。")
        args = (items[0].key, items[-1].key, qid)
        with store.connect(True) as db:
            check(db, items)
            row = db.execute(
                "SELECT previews,choice FROM match_progress WHERE job=? AND peer=? AND question=?",
                args,
            ).fetchone()
            if not row or row["previews"] != (1 << len(pair)) - 1:
                raise Problem(409, "PREVIEW_REQUIRED", "请先播放预判片段。")
            if row["choice"] and row["choice"] != body.choice:
                raise Problem(409, "ALREADY_ANSWERED", "已揭晓，请重新读取练习。")
            db.execute(
                "UPDATE match_progress SET choice=? WHERE job=? AND peer=? AND question=?",
                (body.choice, *args),
            )
            return card(db, items, state)

    @api.get(
        base + "/{qid}/clips/{slot}/{part}",
        response_class=FileResponse,
        responses={
            200: {"content": {"video/mp4": {}}},
            206: {"description": "Byte range"},
        },
    )
    def video(
        qid: str,
        slot: Literal["A", "B"],
        part: Literal["preview", "replay"],
        request: Request,
        data=session,
    ):
        items, state = data
        pair = state[0].get(qid)
        idx = int(slot == "B")
        if not pair or idx >= len(pair):
            raise missing()
        args = (items[0].key, items[-1].key, qid)
        with store.connect() as db:
            check(db, items)
            if (
                part == "replay"
                and not db.execute(
                    "SELECT 1 FROM match_progress WHERE job=? AND peer=? AND question=? AND choice IS NOT NULL",
                    args,
                ).fetchone()
            ):
                raise Problem(403, "ANSWER_REQUIRED", "请先完成预判。")
        ranges = request.headers.getlist("range")
        if ranges and (len(ranges) != 1 or len(ranges[0]) > 44 or "," in ranges[0]):
            return Response(status_code=416)
        w = pair[idx]
        item = next(i for i in items if i.key == w["job"])
        stop = w["frames"][1] + 1 if part == "preview" else w["stop"]
        tmp = TemporaryDirectory(prefix="bba-practice-")
        file = Path(tmp.name) / "clip.mp4"
        try:
            with decoder():
                practice_bank.render(item.video, file, w["start"], stop, w["fps"])
            with store.connect() as db:
                check(db, items)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            tmp.cleanup()
            raise Problem(409, "CLIP_UNAVAILABLE", "片段生成失败，请重试。") from exc

        def served():
            tmp.cleanup()
            if part == "preview":
                with store.connect(True) as db:
                    try:
                        check(db, items)
                    except Problem:
                        return
                    db.execute(
                        """INSERT INTO match_progress(job,peer,question,previews) VALUES(?,?,?,?)
                                  ON CONFLICT(job,peer,question) DO UPDATE SET previews=previews | excluded.previews""",
                        (*args, 1 << idx),
                    )

        return FileResponse(
            file, media_type="video/mp4", background=BackgroundTask(served)
        )
