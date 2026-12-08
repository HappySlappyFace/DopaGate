"""SQLite persistence, schema initialization, and starter seed data."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.config import settings


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(dt: datetime | None = None) -> str:
    target = dt or utc_now()
    return target.astimezone(timezone.utc).isoformat()


def hash_password(password: str, salt: str | None = None) -> str:
    salt_val = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_val.encode("utf-8"), 120_000)
    return f"{salt_val}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_val, expected_hex = stored.split("$", 1)
    except ValueError:
        return False
    candidate = hash_password(password, salt_val).split("$", 1)[1]
    return secrets.compare_digest(candidate, expected_hex)


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    credits REAL NOT NULL DEFAULT 20.0,
    streak_count INTEGER NOT NULL DEFAULT 0,
    best_streak INTEGER NOT NULL DEFAULT 0,
    last_sprint_date TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    deck_id INTEGER NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
    card_type TEXT NOT NULL CHECK(card_type IN ('mcq', 'cloze', 'flashcard')),
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    options_json TEXT NOT NULL DEFAULT '[]',
    explanation TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'curated' CHECK(source IN ('curated', 'anki', 'markdown', 'ai_filtered')),
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'flagged_slop', 'archived')),
    slop_flags INTEGER NOT NULL DEFAULT 0,
    -- FSRS scheduling state
    fsrs_state INTEGER NOT NULL DEFAULT 0,
    stability REAL NOT NULL DEFAULT 0.0,
    difficulty REAL NOT NULL DEFAULT 5.0,
    elapsed_days INTEGER NOT NULL DEFAULT 0,
    scheduled_days INTEGER NOT NULL DEFAULT 0,
    reps INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    due_at TEXT NOT NULL,
    last_review_at TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cards_due ON cards(status, due_at);

CREATE TABLE IF NOT EXISTS activity_tiers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    credits_per_minute REAL NOT NULL,
    max_unlock_minutes INTEGER NOT NULL,
    pass_cost INTEGER,
    pass_minutes INTEGER,
    escalating_multiplier REAL NOT NULL DEFAULT 1.0,
    interrupt_free INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS target_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern TEXT NOT NULL UNIQUE,
    platform TEXT NOT NULL CHECK(platform IN ('web', 'arch_proc', 'android_pkg')),
    tier_id TEXT NOT NULL REFERENCES activity_tiers(id) ON DELETE CASCADE,
    label TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sprints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device_id TEXT NOT NULL,
    card_ids_json TEXT NOT NULL,
    answered_count INTEGER NOT NULL DEFAULT 0,
    correct_count INTEGER NOT NULL DEFAULT 0,
    credits_earned REAL NOT NULL DEFAULT 0.0,
    completed INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS sprint_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sprint_id INTEGER NOT NULL REFERENCES sprints(id) ON DELETE CASCADE,
    card_id INTEGER NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 4),
    is_correct INTEGER NOT NULL,
    response_ms INTEGER NOT NULL DEFAULT 0,
    credits_awarded REAL NOT NULL DEFAULT 0.0,
    answered_at TEXT NOT NULL,
    UNIQUE(sprint_id, card_id)
);

CREATE TABLE IF NOT EXISTS leases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    target_pattern TEXT NOT NULL,
    tier_id TEXT NOT NULL REFERENCES activity_tiers(id),
    device_id TEXT NOT NULL,
    pass_type TEXT NOT NULL CHECK(pass_type IN ('burst', 'deep_pass')),
    credits_spent REAL NOT NULL,
    duration_minutes INTEGER NOT NULL,
    interrupt_free INTEGER NOT NULL DEFAULT 0,
    granted_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    ended_early INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_leases_active ON leases(user_id, expires_at, ended_early);

CREATE TABLE IF NOT EXISTS credit_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    delta REAL NOT NULL,
    balance_after REAL NOT NULL,
    reason TEXT NOT NULL,
    device_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_quota_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day_utc TEXT NOT NULL,
    cards_generated INTEGER NOT NULL DEFAULT 0,
    UNIQUE(day_utc)
);

CREATE TABLE IF NOT EXISTS sync_events (
    event_id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device_id TEXT NOT NULL,
    processed_at TEXT NOT NULL
);
"""


DEFAULT_TIERS = [
    (
        "tier1_toxic",
        "Tier 1 — Cheap Dopamine",
        "Short-form feeds & infinite scroll. High burn rate + short burst caps.",
        8.0,
        8,
        None,
        None,
        1.5,
        0,
    ),
    (
        "tier2_mixed",
        "Tier 2 — Mixed Media",
        "Long-form video, streams, and forums. Moderate burn rate.",
        2.0,
        25,
        None,
        None,
        1.1,
        0,
    ),
    (
        "tier3_gaming",
        "Tier 3 — Sustained Attention (Gaming)",
        "Deep focus play to rebuild attention span. Ultra-cheap with uninterrupted 90m passes.",
        0.5,
        60,
        15,
        90,
        1.0,
        1,
    ),
]

DEFAULT_RULES = [
    ("instagram.com", "web", "tier1_toxic", "Instagram Web"),
    ("tiktok.com", "web", "tier1_toxic", "TikTok"),
    ("youtube.com/shorts", "web", "tier1_toxic", "YouTube Shorts"),
    ("reddit.com", "web", "tier1_toxic", "Reddit"),
    ("x.com", "web", "tier1_toxic", "X / Twitter"),
    ("youtube.com", "web", "tier2_mixed", "YouTube"),
    ("twitch.tv", "web", "tier2_mixed", "Twitch"),
    ("news.ycombinator.com", "web", "tier2_mixed", "Hacker News"),
    ("com.instagram.android", "android_pkg", "tier1_toxic", "Instagram"),
    ("com.zhiliaoapp.musically", "android_pkg", "tier1_toxic", "TikTok"),
    ("com.reddit.frontpage", "android_pkg", "tier1_toxic", "Reddit"),
    ("com.twitter.android", "android_pkg", "tier1_toxic", "X"),
    ("com.google.android.youtube", "android_pkg", "tier2_mixed", "YouTube"),
    ("tv.twitch.android.app", "android_pkg", "tier2_mixed", "Twitch"),
    ("steam", "arch_proc", "tier3_gaming", "Steam"),
    ("lutris", "arch_proc", "tier3_gaming", "Lutris"),
    ("heroic", "arch_proc", "tier3_gaming", "Heroic Games"),
    ("gamescope", "arch_proc", "tier3_gaming", "Gamescope"),
]

STARTER_DECKS = [
    (
        "Linux & Arch Internals",
        "Crisp Arch, systemd, kernel, and shell fundamentals.",
        [
            ("mcq", "Which systemd command inspects logs for a specific unit?", "journalctl -u <unit>", ["journalctl -u <unit>", "systemctl logs <unit>", "dmesg -u <unit>", "loginctl show <unit>"], "journalctl -u filters the systemd journal by unit name."),
            ("cloze", "In Arch Linux, {{c1::pacman -Syu}} syncs package DBs and upgrades all packages.", "pacman -Syu", [], "-S syncs, -y refreshes DBs, -u upgrades."),
            ("mcq", "Which KDE Wayland compositor manages windows on Plasma?", "KWin", ["KWin", "Mutter", "Sway", "Xfwm4"], "KWin is KDE Plasma's Wayland compositor and window manager."),
            ("flashcard", "What does `ss -tulpn` display?", "Listening TCP/UDP sockets + PIDs", [], "-t TCP, -u UDP, -l listening, -p process, -n numeric."),
            ("mcq", "Where do user-level systemd service units live?", "~/.config/systemd/user/", ["~/.config/systemd/user/", "/etc/systemd/root/", "/usr/lib/user/units/", "/var/systemd/user/"], "User units are stored in ~/.config/systemd/user/."),
        ],
    ),
    (
        "CS & Networking",
        "Short, high-signal computer science recall cards.",
        [
            ("cloze", "TCP establishes connections using a {{c1::3-way}} handshake (SYN, SYN-ACK, ACK).", "3-way", [], "SYN -> SYN-ACK -> ACK synchronizes sequence numbers."),
            ("mcq", "What is the average lookup time of a hash table?", "O(1)", ["O(1)", "O(log n)", "O(n)", "O(n log n)"], "Direct bucket indexing gives amortized constant time."),
            ("mcq", "Which HTTP status code means 'Too Many Requests'?", "429", ["429", "403", "409", "503"], "429 indicates rate limiting."),
            ("flashcard", "What problem does SQLite WAL mode solve?", "Concurrent reads during writes", [], "Write-Ahead Logging lets readers proceed without blocking writers."),
            ("cloze", "In CPU caches, spatial locality favors accessing {{c1::adjacent}} memory addresses.", "adjacent", [], "Cache lines fetch contiguous blocks (typically 64 bytes)."),
        ],
    ),
    (
        "Attention & Neuroscience",
        "Why cheap dopamine hijacks focus and how to reset it.",
        [
            ("mcq", "Which neurotransmitter spikes more on *anticipation* of reward than the reward itself?", "Dopamine", ["Dopamine", "Serotonin", "Melatonin", "GABA"], "Dopamine encodes reward prediction error and craving."),
            ("cloze", "Short-form feeds exploit {{c1::variable ratio}} reinforcement schedules.", "variable ratio", [], "Unpredictable rewards produce the highest compulsive checking rate."),
            ("flashcard", "Why does spacing reviews beat cramming?", "Retrieval effort strengthens memory traces", [], "FSRS schedules review right before forgetting to maximize consolidation."),
        ],
    ),
]


def get_connection(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or settings.dopagate_db_path
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def db_session(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | None = None) -> None:
    """Initialize database schema and seed defaults idempotently."""
    with db_session(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        # Ensure unique (sprint_id, card_id) even on pre-existing DB volumes
        conn.execute(
            """
            DELETE FROM sprint_answers
            WHERE id NOT IN (
                SELECT MIN(id) FROM sprint_answers GROUP BY sprint_id, card_id
            )
            """
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_sprint_answers_unique ON sprint_answers(sprint_id, card_id)"
        )
        now = utc_iso()

        # Default admin user
        existing_user = conn.execute(
            "SELECT id FROM users WHERE username = ?",
            (settings.dopagate_admin_user,),
        ).fetchone()
        if not existing_user:
            conn.execute(
                """
                INSERT INTO users (username, password_hash, credits, streak_count, best_streak, created_at)
                VALUES (?, ?, 25.0, 0, 0, ?)
                """,
                (settings.dopagate_admin_user, hash_password(settings.dopagate_admin_pass), now),
            )

        # Default activity tiers
        for tier in DEFAULT_TIERS:
            conn.execute(
                """
                INSERT OR IGNORE INTO activity_tiers
                (id, name, description, credits_per_minute, max_unlock_minutes, pass_cost, pass_minutes, escalating_multiplier, interrupt_free)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tier,
            )

        # Default target rules
        for pattern, platform, tier_id, label in DEFAULT_RULES:
            conn.execute(
                """
                INSERT OR IGNORE INTO target_rules (pattern, platform, tier_id, label)
                VALUES (?, ?, ?, ?)
                """,
                (pattern, platform, tier_id, label),
            )

        # Starter decks & cards (only seed if decks table is empty)
        deck_count = conn.execute("SELECT COUNT(*) AS c FROM decks").fetchone()["c"]
        if deck_count == 0:
            for deck_name, deck_desc, cards in STARTER_DECKS:
                cur = conn.execute(
                    "INSERT INTO decks (name, description, created_at) VALUES (?, ?, ?)",
                    (deck_name, deck_desc, now),
                )
                deck_id = cur.lastrowid
                for card_type, question, answer, options, explanation in cards:
                    conn.execute(
                        """
                        INSERT INTO cards
                        (deck_id, card_type, question, answer, options_json, explanation, source, status, due_at, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, 'curated', 'active', ?, ?)
                        """,
                        (
                            deck_id,
                            card_type,
                            question,
                            answer,
                            json.dumps(options),
                            explanation,
                            now,
                            now,
                        ),
                    )
