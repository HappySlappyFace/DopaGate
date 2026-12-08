"""Tiered Dopamine Economy, Sprint Engine, and Offline Sync Reconciliation."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from app.db import db_session, utc_iso, utc_now
from app.services.fsrs import FSRSRecord, schedule_review


class InsufficientCreditsError(Exception):
    def __init__(self, required: float, available: float, tier_id: str, target: str):
        self.required = required
        self.available = available
        self.tier_id = tier_id
        self.target = target
        super().__init__(
            f"Need {required:.1f} credits for {target} ({tier_id}), have {available:.1f}."
        )


class DuplicateSprintAnswerError(Exception):
    """Raised when a card in a sprint is answered more than once or sprint is completed."""


class CardNotDueError(DuplicateSprintAnswerError):
    """Raised when a card is answered again before FSRS schedules it (e.g. two open sprints)."""


# Credits per FSRS rating. Again earns nothing; Good is the baseline tier prices assume.
RATING_CREDITS = {2: 2.0, 3: 5.0, 4: 6.0}


def _row_to_card_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "deck_id": row["deck_id"],
        "card_type": row["card_type"],
        "question": row["question"],
        "answer": row["answer"],
        "options": json.loads(row["options_json"] or "[]"),
        "explanation": row["explanation"],
        "source": row["source"],
        "due_at": row["due_at"],
        "reps": row["reps"],
    }


def resolve_target_rule(
    conn: sqlite3.Connection,
    target: str,
    platform: str,
) -> dict:
    """Match a URL/domain, Arch process name, or Android package to its Dopamine Tier."""
    normalized = target.strip().lower()
    if normalized.startswith(("http://", "https://")):
        normalized = normalized.split("://", 1)[1]
    normalized = normalized.removeprefix("www.")

    rows = conn.execute(
        """
        SELECT r.pattern, r.platform, r.tier_id, r.label,
               t.name AS tier_name, t.credits_per_minute, t.max_unlock_minutes,
               t.pass_cost, t.pass_minutes, t.escalating_multiplier, t.interrupt_free
        FROM target_rules r
        JOIN activity_tiers t ON t.id = r.tier_id
        WHERE r.platform = ?
        ORDER BY LENGTH(r.pattern) DESC
        """,
        (platform,),
    ).fetchall()

    for row in rows:
        pat = row["pattern"].lower()
        if platform == "web":
            # Match specific path prefixes like youtube.com/shorts before youtube.com
            if normalized == pat or normalized.startswith(f"{pat}/") or normalized.startswith(f"{pat}?") or (
                "/" not in pat and (f".{pat}" in normalized.split("/", 1)[0])
            ):
                return dict(row)
        elif platform == "arch_proc":
            if pat == normalized or pat in normalized:
                return dict(row)
        else:
            if pat == normalized:
                return dict(row)

    # Fallback to tier2_mixed if unconfigured target is gated manually
    tier = conn.execute(
        "SELECT * FROM activity_tiers WHERE id = 'tier2_mixed'"
    ).fetchone()
    return {
        "pattern": normalized,
        "platform": platform,
        "tier_id": tier["id"],
        "label": target,
        "tier_name": tier["name"],
        "credits_per_minute": tier["credits_per_minute"],
        "max_unlock_minutes": tier["max_unlock_minutes"],
        "pass_cost": tier["pass_cost"],
        "pass_minutes": tier["pass_minutes"],
        "escalating_multiplier": tier["escalating_multiplier"],
        "interrupt_free": tier["interrupt_free"],
    }


def start_sprint(
    user_id: int,
    device_id: str,
    count: int = 5,
    deck_id: int | None = None,
    db_path: str | None = None,
) -> dict:
    now = utc_now()
    now_iso = utc_iso(now)

    with db_session(db_path) as conn:
        query = """
            SELECT * FROM cards
            WHERE status = 'active' AND due_at <= ?
        """
        params: list = [now_iso]
        if deck_id is not None:
            query += " AND deck_id = ?"
            params.append(deck_id)

        query += " ORDER BY reps ASC, due_at ASC LIMIT ?"
        params.append(count)
        rows = conn.execute(query, params).fetchall()
        cards = [_row_to_card_dict(r) for r in rows]
        card_ids = [c["id"] for c in cards]

        next_due_at = None
        if not cards:
            next_due_at = conn.execute(
                "SELECT MIN(due_at) FROM cards WHERE status = 'active'"
                + (" AND deck_id = ?" if deck_id is not None else ""),
                [deck_id] if deck_id is not None else [],
            ).fetchone()[0]

        cur = conn.execute(
            """
            INSERT INTO sprints (user_id, device_id, card_ids_json, started_at)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, device_id, json.dumps(card_ids), now_iso),
        )
        sprint_id = cur.lastrowid

    return {
        "sprint_id": sprint_id,
        "cards": cards,
        "total_cards": len(cards),
        "next_due_at": next_due_at,
    }


def _apply_fsrs_and_credits(
    conn: sqlite3.Connection,
    user_id: int,
    card_row: sqlite3.Row,
    rating: int,
    is_correct: bool,
    response_ms: int,
    device_id: str,
    now: datetime,
) -> tuple[float, float, dict]:
    if datetime.fromisoformat(card_row["due_at"]) > now:
        raise CardNotDueError("Card was already reviewed and isn't due yet")

    last_review = (
        datetime.fromisoformat(card_row["last_review_at"])
        if card_row["last_review_at"]
        else None
    )
    record = FSRSRecord(
        fsrs_state=card_row["fsrs_state"],
        stability=card_row["stability"],
        difficulty=card_row["difficulty"],
        elapsed_days=card_row["elapsed_days"],
        scheduled_days=card_row["scheduled_days"],
        reps=card_row["reps"],
        lapses=card_row["lapses"],
        last_review_at=last_review,
    )
    updated = schedule_review(record, rating, now=now)
    now_iso = utc_iso(now)
    due_iso = utc_iso(updated.due_at)

    conn.execute(
        """
        UPDATE cards SET
            fsrs_state = ?, stability = ?, difficulty = ?,
            elapsed_days = ?, scheduled_days = ?, reps = ?, lapses = ?,
            due_at = ?, last_review_at = ?
        WHERE id = ?
        """,
        (
            updated.fsrs_state,
            updated.stability,
            updated.difficulty,
            updated.elapsed_days,
            updated.scheduled_days,
            updated.reps,
            updated.lapses,
            due_iso,
            now_iso,
            card_row["id"],
        ),
    )

    user = conn.execute(
        "SELECT credits, streak_count, best_streak, last_sprint_date FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()

    today_str = now.strftime("%Y-%m-%d")
    yesterday_str = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    streak = user["streak_count"]
    if user["last_sprint_date"] == today_str:
        pass
    elif user["last_sprint_date"] == yesterday_str:
        streak += 1
    else:
        streak = 1

    best_streak = max(user["best_streak"], streak)
    streak_mult = min(1.5, 1.0 + 0.05 * max(0, streak - 1))

    if is_correct and rating in RATING_CREDITS:
        speed_bonus = 1.0 if (0 < response_ms <= 8000) else 0.0
        awarded = round((RATING_CREDITS[rating] + speed_bonus) * streak_mult, 2)
    else:
        awarded = 0.0

    new_balance = round(user["credits"] + awarded, 2)

    conn.execute(
        """
        UPDATE users SET credits = ?, streak_count = ?, best_streak = ?, last_sprint_date = ?
        WHERE id = ?
        """,
        (new_balance, streak, best_streak, today_str, user_id),
    )
    if awarded > 0:
        conn.execute(
            """
            INSERT INTO credit_ledger (user_id, delta, balance_after, reason, device_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (user_id, awarded, new_balance, f"sprint_card:{card_row['id']}", device_id, now_iso),
        )

    return awarded, new_balance, {
        "next_due_at": due_iso,
        "scheduled_days": updated.scheduled_days,
        "streak_count": streak,
    }


def submit_sprint_answer(
    user_id: int,
    sprint_id: int,
    card_id: int,
    rating: int,
    is_correct: bool,
    response_ms: int,
    device_id: str,
    db_path: str | None = None,
) -> dict:
    now = utc_now()
    now_iso = utc_iso(now)

    with db_session(db_path) as conn:
        sprint = conn.execute(
            "SELECT * FROM sprints WHERE id = ? AND user_id = ?",
            (sprint_id, user_id),
        ).fetchone()
        if not sprint:
            raise ValueError("Sprint not found")
        if sprint["completed"]:
            raise DuplicateSprintAnswerError("Sprint already completed")

        card_ids = json.loads(sprint["card_ids_json"])
        if card_id not in card_ids:
            raise ValueError("Card is not part of this sprint")

        already_answered = conn.execute(
            "SELECT 1 FROM sprint_answers WHERE sprint_id = ? AND card_id = ?",
            (sprint_id, card_id),
        ).fetchone()
        if already_answered:
            raise DuplicateSprintAnswerError("Card already answered in this sprint")

        card_row = conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
        if not card_row:
            raise ValueError("Card not found")

        awarded, new_balance, fsrs_info = _apply_fsrs_and_credits(
            conn, user_id, card_row, rating, is_correct, response_ms, device_id, now
        )

        conn.execute(
            """
            INSERT INTO sprint_answers
            (sprint_id, card_id, rating, is_correct, response_ms, credits_awarded, answered_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (sprint_id, card_id, rating, int(is_correct), response_ms, awarded, now_iso),
        )

        new_answered = sprint["answered_count"] + 1
        new_correct = sprint["correct_count"] + (1 if is_correct else 0)
        new_earned = round(sprint["credits_earned"] + awarded, 2)
        completed = 1 if new_answered >= len(card_ids) else 0

        conn.execute(
            """
            UPDATE sprints SET
                answered_count = ?, correct_count = ?, credits_earned = ?,
                completed = ?, completed_at = CASE WHEN ? = 1 THEN ? ELSE completed_at END
            WHERE id = ?
            """,
            (new_answered, new_correct, new_earned, completed, completed, now_iso, sprint_id),
        )

    return {
        "sprint_id": sprint_id,
        "card_id": card_id,
        "credits_awarded": awarded,
        "new_balance": new_balance,
        "sprint_completed": bool(completed),
        "sprint_credits_earned": new_earned,
        **fsrs_info,
    }


def flag_card_as_slop(
    user_id: int,
    card_id: int,
    sprint_id: int | None = None,
    db_path: str | None = None,
) -> dict:
    """1-tap nuke for verbose or AI-slop cards; swaps a fresh card into an active sprint."""
    now_iso = utc_iso()
    with db_session(db_path) as conn:
        card = conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
        if not card:
            raise ValueError("Card not found")

        conn.execute(
            "UPDATE cards SET status = 'flagged_slop', slop_flags = slop_flags + 1 WHERE id = ?",
            (card_id,),
        )

        replacement = None
        if sprint_id is not None:
            sprint = conn.execute(
                "SELECT * FROM sprints WHERE id = ? AND user_id = ?",
                (sprint_id, user_id),
            ).fetchone()
            if sprint:
                existing_ids = json.loads(sprint["card_ids_json"])
                placeholders = ",".join("?" for _ in existing_ids) or "0"
                rep_row = conn.execute(
                    f"""
                    SELECT * FROM cards
                    WHERE status = 'active' AND due_at <= ? AND id NOT IN ({placeholders})
                    ORDER BY reps ASC, due_at ASC
                    LIMIT 1
                    """,
                    [now_iso, *existing_ids],
                ).fetchone()
                if rep_row:
                    replacement = _row_to_card_dict(rep_row)
                    new_ids = [replacement["id"] if cid == card_id else cid for cid in existing_ids]
                    conn.execute(
                        "UPDATE sprints SET card_ids_json = ? WHERE id = ?",
                        (json.dumps(new_ids), sprint_id),
                    )

    return {"flagged_card_id": card_id, "replacement_card": replacement}


def request_lease(
    user_id: int,
    target: str,
    platform: str,
    device_id: str,
    pass_type: str = "burst",
    requested_minutes: int | None = None,
    db_path: str | None = None,
) -> dict:
    now = utc_now()
    now_iso = utc_iso(now)

    with db_session(db_path) as conn:
        rule = resolve_target_rule(conn, target, platform)
        pattern = rule["pattern"]

        # Reuse active unexpired lease for the same target pattern
        existing = conn.execute(
            """
            SELECT * FROM leases
            WHERE user_id = ? AND target_pattern = ? AND ended_early = 0 AND expires_at > ?
            ORDER BY expires_at DESC LIMIT 1
            """,
            (user_id, pattern, now_iso),
        ).fetchone()
        if existing:
            user = conn.execute("SELECT credits FROM users WHERE id = ?", (user_id,)).fetchone()
            return {
                "lease_id": existing["id"],
                "reused": True,
                "target_pattern": existing["target_pattern"],
                "tier_id": existing["tier_id"],
                "pass_type": existing["pass_type"],
                "credits_spent": 0.0,
                "remaining_credits": user["credits"],
                "duration_minutes": existing["duration_minutes"],
                "interrupt_free": bool(existing["interrupt_free"]),
                "expires_at": existing["expires_at"],
            }

        if pass_type == "deep_pass" and rule["pass_cost"] is not None:
            cost = float(rule["pass_cost"])
            duration = int(rule["pass_minutes"])
            interrupt_free = bool(rule["interrupt_free"])
        else:
            pass_type = "burst"
            max_m = int(rule["max_unlock_minutes"])
            duration = min(requested_minutes or max_m, max_m)
            interrupt_free = bool(rule["interrupt_free"])

            # Escalating tax for repeated toxic-tier bursts in the last 60 minutes
            hour_ago = utc_iso(now - timedelta(minutes=60))
            recent_count = conn.execute(
                """
                SELECT COUNT(*) AS c FROM leases
                WHERE user_id = ? AND tier_id = ? AND granted_at >= ?
                """,
                (user_id, rule["tier_id"], hour_ago),
            ).fetchone()["c"]
            mult = float(rule["escalating_multiplier"]) ** recent_count
            cost = round(duration * float(rule["credits_per_minute"]) * mult, 2)

        user = conn.execute("SELECT credits FROM users WHERE id = ?", (user_id,)).fetchone()
        if user["credits"] < cost:
            raise InsufficientCreditsError(cost, user["credits"], rule["tier_id"], pattern)

        new_balance = round(user["credits"] - cost, 2)
        expires_at = utc_iso(now + timedelta(minutes=duration))

        conn.execute("UPDATE users SET credits = ? WHERE id = ?", (new_balance, user_id))
        cur = conn.execute(
            """
            INSERT INTO leases
            (user_id, target_pattern, tier_id, device_id, pass_type, credits_spent, duration_minutes, interrupt_free, granted_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                pattern,
                rule["tier_id"],
                device_id,
                pass_type,
                cost,
                duration,
                int(interrupt_free),
                now_iso,
                expires_at,
            ),
        )
        lease_id = cur.lastrowid

        conn.execute(
            """
            INSERT INTO credit_ledger (user_id, delta, balance_after, reason, device_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (user_id, -cost, new_balance, f"lease:{pattern}:{pass_type}", device_id, now_iso),
        )

    return {
        "lease_id": lease_id,
        "reused": False,
        "target_pattern": pattern,
        "tier_id": rule["tier_id"],
        "pass_type": pass_type,
        "credits_spent": cost,
        "remaining_credits": new_balance,
        "duration_minutes": duration,
        "interrupt_free": interrupt_free,
        "expires_at": expires_at,
    }


def get_active_leases(user_id: int, db_path: str | None = None) -> list[dict]:
    now_iso = utc_iso()
    with db_session(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM leases
            WHERE user_id = ? AND ended_early = 0 AND expires_at > ?
            ORDER BY expires_at ASC
            """,
            (user_id, now_iso),
        ).fetchall()
    return [
        {
            "lease_id": r["id"],
            "target_pattern": r["target_pattern"],
            "tier_id": r["tier_id"],
            "device_id": r["device_id"],
            "pass_type": r["pass_type"],
            "credits_spent": r["credits_spent"],
            "duration_minutes": r["duration_minutes"],
            "interrupt_free": bool(r["interrupt_free"]),
            "granted_at": r["granted_at"],
            "expires_at": r["expires_at"],
        }
        for r in rows
    ]


def build_offline_sync_bundle(user_id: int, card_limit: int = 50, db_path: str | None = None) -> dict:
    """Download pre-fetched FSRS cards, tier rules, active leases, and current balance for offline Pixel use."""
    now_iso = utc_iso()
    with db_session(db_path) as conn:
        user = conn.execute(
            "SELECT credits, streak_count, best_streak FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        cards = conn.execute(
            """
            SELECT * FROM cards
            WHERE status = 'active'
            ORDER BY CASE WHEN due_at <= ? THEN 0 ELSE 1 END, due_at ASC
            LIMIT ?
            """,
            (now_iso, card_limit),
        ).fetchall()
        tiers = conn.execute("SELECT * FROM activity_tiers").fetchall()
        rules = conn.execute("SELECT * FROM target_rules").fetchall()
        leases = conn.execute(
            """
            SELECT * FROM leases
            WHERE user_id = ? AND ended_early = 0 AND expires_at > ?
            """,
            (user_id, now_iso),
        ).fetchall()

    return {
        "synced_at": now_iso,
        "credits": user["credits"],
        "streak_count": user["streak_count"],
        "best_streak": user["best_streak"],
        "cards": [_row_to_card_dict(c) for c in cards],
        "tiers": [dict(t) for t in tiers],
        "rules": [dict(r) for r in rules],
        "active_leases": [dict(l) for l in leases],
    }


def process_offline_sync_events(
    user_id: int,
    events: list[dict],
    db_path: str | None = None,
) -> dict:
    """Idempotently replay offline sprint answers, credit spends, and slop flags from Pixel 8 Pro."""
    processed = 0
    skipped_duplicates = 0
    skipped_not_due = 0

    with db_session(db_path) as conn:
        for ev in events:
            event_id = ev["event_id"]
            exists = conn.execute(
                "SELECT 1 FROM sync_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            if exists:
                skipped_duplicates += 1
                continue

            ev_type = ev["event_type"]
            payload = ev["payload"]
            device_id = ev["device_id"]
            occurred_at = datetime.fromisoformat(ev["occurred_at"])
            now_iso = utc_iso()

            if ev_type == "sprint_answer":
                card_row = conn.execute(
                    "SELECT * FROM cards WHERE id = ?",
                    (payload["card_id"],),
                ).fetchone()
                if card_row:
                    try:
                        _apply_fsrs_and_credits(
                            conn,
                            user_id,
                            card_row,
                            int(payload["rating"]),
                            bool(payload["is_correct"]),
                            int(payload.get("response_ms", 3000)),
                            device_id,
                            occurred_at,
                        )
                    except CardNotDueError:
                        skipped_not_due += 1
            elif ev_type == "local_lease_spend":
                spent = float(payload.get("credits_spent", 0.0))
                target = str(payload.get("target_pattern", "offline"))
                user = conn.execute("SELECT credits FROM users WHERE id = ?", (user_id,)).fetchone()
                new_bal = max(0.0, round(user["credits"] - spent, 2))
                conn.execute("UPDATE users SET credits = ? WHERE id = ?", (new_bal, user_id))
                conn.execute(
                    """
                    INSERT INTO credit_ledger (user_id, delta, balance_after, reason, device_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, -spent, new_bal, f"offline_lease:{target}", device_id, now_iso),
                )
            elif ev_type == "flag_slop":
                conn.execute(
                    "UPDATE cards SET status = 'flagged_slop', slop_flags = slop_flags + 1 WHERE id = ?",
                    (payload["card_id"],),
                )

            conn.execute(
                "INSERT INTO sync_events (event_id, user_id, device_id, processed_at) VALUES (?, ?, ?, ?)",
                (event_id, user_id, device_id, now_iso),
            )
            processed += 1

        final_credits = conn.execute(
            "SELECT credits FROM users WHERE id = ?", (user_id,)
        ).fetchone()["credits"]

    return {
        "processed": processed,
        "skipped_duplicates": skipped_duplicates,
        "skipped_not_due": skipped_not_due,
        "credits": final_credits,
    }
