"""Allowlisted, content-addressed Native4 mappings. No identity from file names."""

import json
from pathlib import Path

from pydantic import BaseModel

from .practice_bank import sha

CLIPS = json.loads(Path(__file__).with_suffix(".json").read_text("utf8"))
SIZES = {entry["size"] for entry in CLIPS.values()}
# Pre-fingerprint uploads were normalized on the GPU server. Exact normalized bytes only.
LEGACY = {
    "67fef2671489581ed81bf3ef9128d537d4277516587ddf54eb3dce633dad5b34": "9901f867ed9e46a1232069513130a5ceba6e68ec0cbb50c88c844644bade4dc9",
    "f463da96fa63fa2e4dfbf7139dd4e72be84a32762d9e34a5fbdb6f2ab4541984": "3977be7964f700e1a6733967e5a8634ba359c8af8654c52020c99acfa10dbfa8",
    "b1fb63223de662486e092d5adcc387d0a2b98c5acf451b011229a08c0180aea0": "fd83c8d86054505a566a2dda5cf242a574d010f6de4bfbff91cbe2151bff1c04",
}


class Change(BaseModel):
    before_end_frame: int
    after_start_frame: int
    near_before: str
    near_after: str


class RallyIdentity(BaseModel):
    rally_id: str
    near: str
    far: str
    raw_start_frame: int
    raw_end_frame: int


class IdentityMap(BaseModel):
    analysis_id: str
    revision: int
    identity_confirmed: bool = False
    scoring_allowed: bool = False
    match_id: str | None = None
    source_id: str | None = None
    fps: float | None = None
    method: str = "unavailable"
    profile_version: int = 0
    unresolved_rallies: list[str] = []
    match_confirmed: bool = False
    players: dict[str, str] = {}
    rallies: list[RallyIdentity] = []
    changes: list[Change] = []


def identify(report, info, video):
    result = IdentityMap(analysis_id=report["analysis_id"], revision=report["revision"])
    timeline = report.get("timeline") or {}
    if (
        report["scope"] != "dual_side"
        or timeline.get("status") != "verified"
        or timeline.get("source_fps") != 30
    ):
        return result
    key = info.get("known_clip")
    if not key and video.is_file() and video.stat().st_size < 16 * 1024**2:
        key = LEGACY.get(sha(video))
    clip = CLIPS.get(key)
    segments = timeline.get("segments", [])
    if not clip or clip["end"] - clip["start"] != info["frame_count"] or not segments:
        return result
    rows = []
    for s in segments:
        start, end = s["source_start_frame"], s["source_end_frame"]
        if not 0 <= start < end <= info["frame_count"]:
            return result
        rows.append(
            RallyIdentity(
                rally_id=s["rally_id"],
                near=clip["near"],
                far=clip["far"],
                raw_start_frame=clip["start"] + start,
                raw_end_frame=clip["start"] + end,
            )
        )
    return IdentityMap(
        analysis_id=result.analysis_id,
        revision=result.revision,
        identity_confirmed=True,
        match_confirmed=True,
        method="catalog",
        match_id=clip["match_id"],
        source_id=clip["source_id"],
        fps=30,
        players=clip["players"],
        rallies=rows,
        changes=clip["changes"],
    )
