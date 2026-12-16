"""Public mobile response models. Fields containing local paths never cross this boundary."""

from typing import Literal
from pydantic import BaseModel


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str
    retryable: bool


class Failure(BaseModel):
    error: ErrorDetail


class Account(BaseModel):
    user_id: str
    username: str


class Identity(Account):
    expires_at: int


class Login(BaseModel):
    access_token: str
    token_type: Literal["bearer"]
    expires_at: int
    user_id: str


class Upload(BaseModel):
    upload_id: str
    file_name: str
    width: int
    height: int
    fps: float
    frame_count: int
    duration_ms: int
    media_url: str
    retention_days: int


class Preview(BaseModel):
    upload_id: str
    preview_id: str
    input_kind: str
    view_kind: str
    width: int
    height: int
    frame: int
    reference_points: list[float] | None
    image_url: str
    media_url: str
    capture_check: str
    warnings: list[str]


class Task(BaseModel):
    analysis_id: str
    upload_id: str
    file_name: str
    parameters: dict
    status: Literal["queued", "running", "success", "partial", "empty", "rejected", "failed"]
    stage: str | None
    progress_pct: float | None
    eta_s: int | None
    reason: str | None
    report_ready: bool
    revision: int
    created_at: int
    updated_at: int


class History(BaseModel):
    items: list[Task]
    next_cursor: str | None


class Event(BaseModel):
    frame: int
    time_ms: int
    side: str | None
    stroke: str | None
    source: Literal["confirmed", "candidate", "unknown"]
    level: str | None
    pressure: str
    angles_2d_deg: dict[str, float]


class Rally(BaseModel):
    rally_id: str
    source_start_frame: int
    source_end_frame: int
    source_start_ms: int
    duration_ms: int
    fps: float
    events: list[Event]
    phases: list[dict]
    estimated_speeds: list[dict]


class Player(BaseModel):
    side: str
    distance_m: float | None
    avg_speed_mps: float | None
    max_speed_mps: float | None
    coverage: float | None
    eligibility: str
    reason: str | None


class Evidence(BaseModel):
    id: str
    rally_id: str
    eligibility: str
    events: list[Event]


class Initiative(BaseModel):
    eligibility: str
    reason: str | None
    pressure: int | None
    kept: int | None
    lost: int | None
    even: int | None
    pending: int | None


class Card(BaseModel):
    side: str
    title: str
    detail: str
    drill: str
    sample_size: int
    evidence_ids: list[str]
    eligibility: str
    tendencies: list[str]


class StrokeCount(BaseModel):
    side: str | None
    label: str | None
    confirmed: int
    pending: int


class Report(BaseModel):
    analysis_id: str
    revision: int
    scope: Literal["dual_side", "near_only", "far_only", "unavailable"]
    identity_confirmed: bool
    calibration: str
    media_url: str
    analysis_video_url: str | None
    charts: dict[str, str]
    players: list[Player]
    strokes: list[StrokeCount]
    initiative: Initiative
    initiative_by_side: dict[str, Initiative]
    shuttle_avg_px_s: float | None
    coach_cards: list[Card]
    rallies: list[Rally]
    evidence: list[Evidence]


class Answer(BaseModel):
    answer: str
    mode: str
    sample_size: int
    revision: int
    evidence_ids: list[str]
    evidence: list[Evidence]
