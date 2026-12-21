"""Authenticated independent-match practice, separate from editable user reports."""

import json
import re
from pathlib import Path
from typing import Literal

from fastapi import Depends, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, ConfigDict
from starlette.background import BackgroundTask

from .practice_bank import LEVELS, MATCHES, NAMES, REVISION, compatible, sha
from .store import Problem, digest, missing

Choice = Literal["A", "B", "UNSURE"]
Slot = Literal["A", "B"]


class Vote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choice: Choice


class Clip(BaseModel):
    slot: Slot
    preview_url: str
    first_two_ms: list[int]


class Reveal(BaseModel):
    slot: Slot
    replay_url: str
    match_id: str
    source_id: str
    rally_id: str
    source_frames: list[int]
    clip_ms: list[int]
    levels: list[str]
    strokes: list[str]


class Result(BaseModel):
    choice: Choice
    answer: Slot
    correct: bool | None
    clips: list[Reveal]


class PracticeQuestion(BaseModel):
    id: str
    player_id: str
    opponent_id: str
    side: Literal["near", "far"]
    clips: list[Clip]
    result: Result | None


class Scorecard(BaseModel):
    bank_id: str
    method: Literal["annotated_three_shot_v1"]
    players: dict[str, str]
    questions: list[PracticeQuestion]
    correct: int
    counted: int
    skipped: int


class Mapping(BaseModel):
    rally_id: str
    game: int
    near: str
    far: str
    start_frame: int
    end_frame: int


class Source(BaseModel):
    match_id: str
    source_id: str
    day: str
    event: str
    file: str
    fps: int
    identity_confirmed: bool
    rallies: list[Mapping]
    windows: int
    excluded_indices: list[int]


class Record(BaseModel):
    id: str
    kind: Literal["match"]
    k: Literal["keep", "create", "escape"]
    day: str
    player: str
    player_id: str
    match_id: str
    scene: str
    total: int
    success: int


class Baselines(BaseModel):
    bank_id: str
    dataset: str
    revision: str
    players: dict[str, str]
    sources: list[Source]
    records: list[Record]


def load_bank(folder):
    manifest = folder / "bank.json"
    if not manifest.is_file():
        return None
    data = json.loads(manifest.read_text("utf8"))
    if data["revision"] != REVISION or data["players"] != NAMES or not data["pairs"]:
        raise ValueError("Unsupported practice bank")
    data["bank_id"] = sha(manifest)
    Baselines.model_validate(data)
    matches = {m.id: m for m in MATCHES.values()}
    rallies = {}
    for source in data["sources"]:
        match = matches[source["match_id"]]
        if not source["identity_confirmed"] or match.video != source["source_id"]:
            raise ValueError("Unverified match")
        for r in source["rallies"]:
            rallies[match.id, r["rally_id"]] = r
    used = set()
    for a, b in data["pairs"]:
        if not compatible(a, b):
            raise ValueError("Invalid independent pair")
        for w in (a, b):
            match = matches[w["match_id"]]
            r = rallies[match.id, w["rally_id"]]
            frames = w["frames"]
            if (
                len(frames) != 3
                or not r["start_frame"]
                <= frames[0]
                < frames[1]
                < frames[2]
                < r["end_frame"]
                or w["source_id"] != match.video
                or r[w["side"]] != w["player"]
                or {r["near"], r["far"]} != {w["player"], w["opponent"]}
            ):
                raise ValueError("Invalid rally mapping")
            for frame in frames:
                key = (match.id, frame)
                if key in used:
                    raise ValueError("Repeated contact")
                used.add(key)
            for part in ("preview", "replay"):
                f = w["files"][part]
                file = (folder / f["name"]).resolve()
                if (
                    file.parent != folder.resolve()
                    or file.suffix != ".mp4"
                    or sha(file) != f["sha256"]
                ):
                    raise ValueError("Invalid practice clip")
    return data


def deck(bank, user):
    # Account-specific opaque paths, stable across devices and retries.
    result = {}
    for i, pair in enumerate(bank["pairs"]):
        seed = digest(f"{user}:{bank['bank_id']}:{i}")
        result[seed[:32]] = pair if int(seed[-1], 16) % 2 else pair[::-1]
    return dict(sorted(result.items()))


def scorecard(db, bank, user):
    choices = dict(
        db.execute(
            "SELECT question,choice FROM practice_progress WHERE owner=? AND choice IS NOT NULL",
            (user,),
        )
    )
    questions = []
    counted = correct = skipped = 0
    for qid, pair in deck(bank, user).items():
        choice = choices.get(qid)
        answer = "A" if pair[0]["code"][2] == "A" else "B"
        clips, reveals = [], []
        for slot, w in zip("AB", pair):
            base = f"/api/v1/practice/{qid}/clips/{slot}/"
            offsets = [round((frame - w["start"]) * 1000 / 30) for frame in w["frames"]]
            clips.append(
                Clip(slot=slot, preview_url=base + "preview", first_two_ms=offsets[:2])
            )
            if choice:
                reveals.append(
                    Reveal(
                        slot=slot,
                        replay_url=base + "replay",
                        match_id=w["match_id"],
                        source_id=w["source_id"],
                        rally_id=w["rally_id"],
                        source_frames=w["frames"],
                        clip_ms=offsets,
                        levels=[LEVELS[c] for c in w["code"]],
                        strokes=w["strokes"],
                    )
                )
        result = None
        if choice:
            skipped += choice == "UNSURE"
            counted += choice != "UNSURE"
            correct += choice == answer
            result = Result(
                choice=choice,
                answer=answer,
                correct=None if choice == "UNSURE" else choice == answer,
                clips=reveals,
            )
        questions.append(
            PracticeQuestion(
                id=qid,
                player_id=pair[0]["player"],
                opponent_id=pair[0]["opponent"],
                side=pair[0]["side"],
                clips=clips,
                result=result,
            )
        )
    return Scorecard(
        bank_id=bank["bank_id"],
        method="annotated_three_shot_v1",
        players=NAMES,
        questions=questions,
        counted=counted,
        correct=correct,
        skipped=skipped,
    )


def mount(api, store, owner):
    authenticated = Depends(owner)
    folder = store.home / "practice-v1"
    bank = load_bank(folder)

    def library():
        if not bank:
            raise Problem(404, "PRACTICE_UNAVAILABLE", "当前环境未安装独立场次题库。")
        return bank

    @api.get("/practice/play", include_in_schema=False)
    def play():
        return HTMLResponse(
            Path(__file__).with_name("practice.html").read_text("utf8"),
            headers={
                "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; "
                "style-src 'unsafe-inline'; connect-src 'self'; media-src blob:; "
                "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
            },
        )

    @api.get("/practice/baselines", response_model=Baselines)
    def baselines(user=authenticated):
        return Baselines.model_validate(library())

    @api.get("/practice", response_model=Scorecard)
    def questions(user=authenticated):
        with store.connect() as db:
            return scorecard(db, library(), user)

    @api.post("/practice/{qid}/answer", response_model=Scorecard)
    def answer(qid: str, body: Vote, user=authenticated):
        if qid not in deck(library(), user):
            raise missing()
        with store.connect(True) as db:
            row = db.execute(
                "SELECT previews,choice FROM practice_progress WHERE owner=? AND question=?",
                (user, qid),
            ).fetchone()
            if not row or row["previews"] != 3:
                raise Problem(409, "PREVIEW_REQUIRED", "请先加载两段预判视频。")
            if row["choice"] and row["choice"] != body.choice:
                raise Problem(409, "ALREADY_ANSWERED", "已揭晓，请重新读取练习。")
            db.execute(
                "UPDATE practice_progress SET choice=? WHERE owner=? AND question=?",
                (body.choice, user, qid),
            )
            return scorecard(db, bank, user)

    @api.get(
        "/practice/{qid}/clips/{slot}/{part}",
        response_class=FileResponse,
        responses={
            200: {"content": {"video/mp4": {}}},
            206: {"description": "Byte range"},
        },
    )
    def video(
        qid: str,
        slot: Slot,
        part: Literal["preview", "replay"],
        request: Request,
        user=authenticated,
    ):
        pair = deck(library(), user).get(qid)
        if not pair:
            raise missing()
        index = 0 if slot == "A" else 1
        if part == "replay":
            with store.connect() as db:
                if not db.execute(
                    "SELECT 1 FROM practice_progress WHERE owner=? AND question=? AND choice IS NOT NULL",
                    (user, qid),
                ).fetchone():
                    raise Problem(403, "ANSWER_REQUIRED", "请先完成预判。")
        file = folder / pair[index]["files"][part]["name"]
        ranges = request.headers.getlist("range")
        if ranges and (
            len(ranges) != 1
            or not re.fullmatch(r"bytes=(?:\d{1,18}-\d{0,18}|-\d{1,18})", ranges[0])
        ):
            return Response(
                status_code=416,
                headers={"Content-Range": f"bytes */{file.stat().st_size}"},
            )
        response = FileResponse(file, media_type="video/mp4")
        if part == "preview":
            # Register only a successfully served 200/206. Playback completion belongs to the client.
            def served():
                with store.connect(True) as db:
                    db.execute(
                        """INSERT INTO practice_progress(owner,question,previews) VALUES(?,?,?)
                                  ON CONFLICT(owner,question) DO UPDATE SET previews=previews | excluded.previews""",
                        (user, qid, 1 << index),
                    )

            response.background = BackgroundTask(served)
        return response
