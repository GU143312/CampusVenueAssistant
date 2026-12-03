from __future__ import annotations

from datetime import date, time
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class Intent(StrEnum):
    SEARCH = "search"
    BOOK = "book"
    LIST_BOOKINGS = "list_bookings"
    CANCEL = "cancel"
    REMEMBER_PREFERENCE = "remember_preference"
    HELP = "help"


class RunStatus(StrEnum):
    COLLECTING = "collecting"
    SEARCHING = "searching"
    REFLECTING = "reflecting"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    COMMITTING = "committing"
    RECOVERING = "recovering"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"


class BookingGoal(BaseModel):
    intent: Intent = Intent.SEARCH
    booking_date: date | None = None
    earliest_start: time | None = None
    latest_end: time | None = None
    duration_minutes: int | None = Field(default=None, ge=30, le=840)
    attendees: int | None = Field(default=None, ge=1, le=100)
    purpose: Literal["study","discussion"] | None = None
    origin: str | None = Field(default=None, pattern=r"^(?:[BCON](?:[1-8](?:[0-9]{2})?)?|LIB[1-3])$")
    lift_only: bool = False
    room_id: str | None = None
    required_building: str | None = None
    required_features: list[str] = Field(default_factory=list)
    preferred_buildings: list[str] = Field(default_factory=list)
    flexible_time: bool = True
    priority_note: str | None = None
    source_text: str = ""

    @field_validator("required_features", "preferred_buildings")
    @classmethod
    def deduplicate(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(item.strip() for item in value if item.strip()))

    def missing_fields(self) -> list[str]:
        missing: list[str] = []
        if self.purpose is None:
            missing.append("用途（自习还是讨论）")
        if self.booking_date is None:
            missing.append("日期")
        if self.earliest_start is None:
            missing.append("开始时间")
        if self.duration_minutes is None:
            missing.append("使用时长")
        if self.attendees is None:
            missing.append("人数")
        if self.origin is None and any(x in self.source_text for x in ("离我最近","离我近","从我这里")):
            missing.append("当前位置或最近的楼栋（按一楼入口估算）")
        return missing


class RoomCandidate(BaseModel):
    room_id: str
    room_name: str
    building: str
    capacity: int
    remaining_seats: int
    match_type: str
    usable_minutes: int
    legs: list[dict[str, Any]]
    features: list[str]
    start_at: str
    end_at: str
    score: float = Field(ge=0, le=100)
    reasons: list[str] = Field(default_factory=list)
    cautions: list[str] = Field(default_factory=list)


class ReflectionResult(BaseModel):
    approved: bool
    checked_count: int = 0
    removed_count: int = 0
    notes: list[str] = Field(default_factory=list)


class PendingActionView(BaseModel):
    action_id: str
    action_type: Literal["CREATE_BOOKING", "CANCEL_BOOKING"]
    expires_at: str
    status: str


class ToolEventView(BaseModel):
    event_id: int
    tool_name: str
    phase: str
    status: str
    latency_ms: int
    created_at: str
    summary: str = ""


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1200)
    session_id: str = Field(min_length=6, max_length=100)
    user_id: str = Field(default="demo-user", min_length=3, max_length=100)


class ConfirmRequest(BaseModel):
    session_id: str
    user_id: str = "demo-user"
    room_id: str | None = None
    start_at: str | None = None
    end_at: str | None = None


class SimulateConflictRequest(BaseModel):
    session_id: str
    user_id: str = "demo-user"
    room_id: str
    start_at: str
    end_at: str


class ChatResponse(BaseModel):
    message: str
    intent: Intent
    status: RunStatus
    run_id: str | None = None
    goal: BookingGoal | None = None
    candidates: list[RoomCandidate] = Field(default_factory=list)
    pending_action: PendingActionView | None = None
    bookings: list[dict[str, Any]] = Field(default_factory=list)
    trace: list[ToolEventView] = Field(default_factory=list)
    reflection: ReflectionResult | None = None
    guardrail_notice: str | None = None


class BootstrapResponse(BaseModel):
    rooms: list[dict[str, Any]]
    bookings: list[dict[str, Any]]
    policies: list[dict[str, Any]]
    llm_enabled: bool

