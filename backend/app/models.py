"""Pydantic request and response models for DopaGate API."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str


class UserSummary(BaseModel):
    id: int
    username: str
    credits: float
    streak_count: int
    best_streak: int
    due_cards_count: int
    ai_remaining_today: int


class DeckCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=240)


class CardCreate(BaseModel):
    deck_id: int
    card_type: Literal["mcq", "cloze", "flashcard"]
    question: str
    answer: str
    options: list[str] = Field(default_factory=list)
    explanation: str = ""


class MarkdownImportRequest(BaseModel):
    deck_id: int
    content: str


class JsonImportCardItem(BaseModel):
    card_type: Literal["mcq", "cloze", "flashcard"] = "flashcard"
    question: str
    answer: str
    options: list[str] = Field(default_factory=list)
    explanation: str = ""


class JsonImportRequest(BaseModel):
    deck_id: int | None = None
    deck_name: str | None = Field(default=None, min_length=1, max_length=80)
    cards: list[JsonImportCardItem] = Field(min_length=1, max_length=200)


class AIGenerateRequest(BaseModel):
    deck_id: int
    topic: str = Field(min_length=2, max_length=120)
    count: int = Field(default=3, ge=1, le=5)


class SprintStartRequest(BaseModel):
    device_id: str = "web"
    count: int = Field(default=5, ge=1, le=10)
    deck_id: int | None = None


class SprintAnswerRequest(BaseModel):
    card_id: int
    rating: int = Field(ge=1, le=4)
    is_correct: bool
    response_ms: int = Field(default=3000, ge=0)
    device_id: str = "web"


class TargetRuleCreate(BaseModel):
    pattern: str = Field(min_length=2, max_length=120)
    platform: Literal["web", "arch_proc", "android_pkg"]
    tier_id: str
    label: str = Field(min_length=1, max_length=80)


class TierUpdateRequest(BaseModel):
    credits_per_minute: float | None = Field(default=None, ge=0.0, le=50.0)
    max_unlock_minutes: int | None = Field(default=None, ge=1, le=240)
    pass_cost: int | None = Field(default=None, ge=1, le=500)
    pass_minutes: int | None = Field(default=None, ge=5, le=360)
    escalating_multiplier: float | None = Field(default=None, ge=1.0, le=5.0)


class LeaseRequest(BaseModel):
    target: str = Field(min_length=1, max_length=200)
    platform: Literal["web", "arch_proc", "android_pkg"] = "web"
    device_id: str = "web"
    pass_type: Literal["burst", "deep_pass"] = "burst"
    requested_minutes: int | None = Field(default=None, ge=1, le=180)


class OfflineSyncEvent(BaseModel):
    event_id: str = Field(min_length=4, max_length=120)
    event_type: Literal["sprint_answer", "local_lease_spend", "flag_slop"]
    device_id: str
    occurred_at: str
    payload: dict


class OfflineSyncBatchRequest(BaseModel):
    events: list[OfflineSyncEvent]
