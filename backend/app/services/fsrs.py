"""Pure-Python FSRS-4.5 spaced repetition scheduler."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

# Default FSRS-4.5 weights
W = [
    0.4, 0.6, 2.4, 5.8,
    4.93, 0.94, 0.86, 0.01,
    1.49, 0.14, 0.94, 2.18,
    0.05, 0.34, 1.26, 0.29,
    2.61,
]

DECAY = -0.5
FACTOR = 19 / 81  # ~0.2345679 such that R(t=S, S) = 0.9
REQUEST_RETENTION = 0.9
MAX_INTERVAL_DAYS = 365


class CardState:
    NEW = 0
    LEARNING = 1
    REVIEW = 2
    RELEARNING = 3


class Rating:
    AGAIN = 1
    HARD = 2
    GOOD = 3
    EASY = 4


@dataclass
class FSRSRecord:
    fsrs_state: int = CardState.NEW
    stability: float = 0.0
    difficulty: float = 5.0
    elapsed_days: int = 0
    scheduled_days: int = 0
    reps: int = 0
    lapses: int = 0
    last_review_at: datetime | None = None
    due_at: datetime | None = None


def _clamp_difficulty(d: float) -> float:
    return max(1.0, min(10.0, d))


def _init_stability(rating: int) -> float:
    return max(0.1, W[rating - 1])


def _init_difficulty(rating: int) -> float:
    return _clamp_difficulty(W[4] - math.exp(W[5] * (rating - 1)) + 1)


def _forgetting_curve(elapsed_days: int, stability: float) -> float:
    if stability <= 0:
        return 0.0
    return (1 + FACTOR * elapsed_days / stability) ** DECAY


def _next_interval(stability: float) -> int:
    interval = (stability / FACTOR) * (REQUEST_RETENTION ** (1 / DECAY) - 1)
    return max(1, min(MAX_INTERVAL_DAYS, round(interval)))


def _next_difficulty(d: float, rating: int) -> float:
    next_d = d - W[6] * (rating - 3)
    mean_reverted = W[7] * _init_difficulty(Rating.GOOD) + (1 - W[7]) * next_d
    return _clamp_difficulty(mean_reverted)


def _next_recall_stability(d: float, s: float, r: float, rating: int) -> float:
    hard_penalty = W[15] if rating == Rating.HARD else 1.0
    easy_bonus = W[16] if rating == Rating.EASY else 1.0
    factor = (
        math.exp(W[8])
        * (11 - d)
        * (s ** -W[9])
        * (math.exp((1 - r) * W[10]) - 1)
        * hard_penalty
        * easy_bonus
    )
    return max(0.1, s * (1 + factor))


def _next_forget_stability(d: float, s: float, r: float) -> float:
    return max(
        0.1,
        W[11]
        * (d ** -W[12])
        * (((s + 1) ** W[13]) - 1)
        * math.exp((1 - r) * W[14]),
    )


def schedule_review(record: FSRSRecord, rating: int, now: datetime | None = None) -> FSRSRecord:
    """Compute the next FSRS scheduling state for a card given rating (1..4)."""
    if rating not in (Rating.AGAIN, Rating.HARD, Rating.GOOD, Rating.EASY):
        raise ValueError(f"Invalid rating {rating}; expected 1..4")

    review_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    elapsed = 0
    if record.last_review_at is not None:
        elapsed = max(0, (review_time - record.last_review_at.astimezone(timezone.utc)).days)

    reps = record.reps + 1
    lapses = record.lapses

    if record.fsrs_state == CardState.NEW:
        stability = _init_stability(rating)
        difficulty = _init_difficulty(rating)
        if rating == Rating.AGAIN:
            next_state = CardState.LEARNING
            scheduled_days = 0
            due_at = review_time + timedelta(minutes=2)
            lapses += 1
        elif rating == Rating.HARD:
            next_state = CardState.LEARNING
            scheduled_days = 0
            due_at = review_time + timedelta(minutes=10)
        elif rating == Rating.GOOD:
            next_state = CardState.REVIEW
            scheduled_days = _next_interval(stability)
            due_at = review_time + timedelta(days=scheduled_days)
        else:
            next_state = CardState.REVIEW
            scheduled_days = max(2, _next_interval(stability))
            due_at = review_time + timedelta(days=scheduled_days)
    else:
        retrievability = _forgetting_curve(elapsed, max(0.1, record.stability))
        difficulty = _next_difficulty(record.difficulty, rating)
        if rating == Rating.AGAIN:
            lapses += 1
            stability = _next_forget_stability(difficulty, max(0.1, record.stability), retrievability)
            next_state = CardState.RELEARNING
            scheduled_days = 0
            due_at = review_time + timedelta(minutes=5)
        else:
            stability = _next_recall_stability(
                difficulty, max(0.1, record.stability), retrievability, rating
            )
            next_state = CardState.REVIEW
            scheduled_days = _next_interval(stability)
            due_at = review_time + timedelta(days=scheduled_days)

    return FSRSRecord(
        fsrs_state=next_state,
        stability=round(stability, 4),
        difficulty=round(difficulty, 4),
        elapsed_days=elapsed,
        scheduled_days=scheduled_days,
        reps=reps,
        lapses=lapses,
        last_review_at=review_time,
        due_at=due_at,
    )
