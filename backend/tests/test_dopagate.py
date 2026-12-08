"""Comprehensive backend test suite for DopaGate."""

from __future__ import annotations

import io
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db import init_db
from app.main import app
from app.services.anti_slop import validate_card_quality
from app.services.fsrs import FSRSRecord, Rating, schedule_review


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = str(tmp_path / "test_dopagate.db")
    monkeypatch.setattr(settings, "dopagate_db_path", db_file)
    init_db(db_file)
    with TestClient(app) as tc:
        yield tc


def _auth_headers(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": settings.dopagate_admin_user, "password": settings.dopagate_admin_pass},
    )
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_anti_slop_rejects_verbose_ai_text():
    long_ai_question = (
        "In the fascinating world of computer science, let's delve into how TCP works! "
        "It is important to note that reliable transport protocols use multiple mechanisms "
        "across several layers of the networking stack to guarantee delivery. Which handshake?"
    )
    res = validate_card_quality("flashcard", long_ai_question, "3-way handshake", strict_ai=True)
    assert not res.ok
    assert any("exceeds" in r for r in res.reasons)
    assert any("filler" in r.lower() for r in res.reasons)


def test_anti_slop_accepts_crisp_cards():
    res = validate_card_quality(
        "mcq",
        "Which command reloads systemd user units?",
        "systemctl --user daemon-reload",
        [
            "systemctl --user daemon-reload",
            "systemctl reload-all",
            "journalctl --reload",
            "loginctl refresh",
        ],
        "Required after editing ~/.config/systemd/user/*.service.",
        strict_ai=True,
    )
    assert res.ok
    assert res.reasons == []


def test_fsrs_progression():
    now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    rec = FSRSRecord()
    rec1 = schedule_review(rec, Rating.GOOD, now=now)
    assert rec1.scheduled_days >= 1
    assert rec1.reps == 1

    rec2 = schedule_review(rec1, Rating.EASY, now=rec1.due_at)
    assert rec2.scheduled_days > rec1.scheduled_days
    assert rec2.reps == 2


def test_tiered_economy_gaming_cheap_vs_instagram_expensive(client: TestClient):
    headers = _auth_headers(client)

    # Starting credits = 25.0. Buying a 90-min Deep Gaming Pass costs only 15 credits!
    game_lease = client.post(
        "/api/v1/leases/request",
        headers=headers,
        json={"target": "steam", "platform": "arch_proc", "device_id": "arch-main", "pass_type": "deep_pass"},
    )
    assert game_lease.status_code == 200
    data = game_lease.json()
    assert data["credits_spent"] == 15.0
    assert data["duration_minutes"] == 90
    assert data["interrupt_free"] is True
    assert data["remaining_credits"] == 10.0

    # Trying to buy an 8-min Instagram burst (8 * 8 = 64 credits) fails with 402
    insta_fail = client.post(
        "/api/v1/leases/request",
        headers=headers,
        json={"target": "https://www.instagram.com/reels/", "platform": "web", "device_id": "pixel8pro"},
    )
    assert insta_fail.status_code == 402
    assert insta_fail.json()["detail"]["required_credits"] == 64.0
    assert insta_fail.json()["detail"]["tier_id"] == "tier1_toxic"


def test_sprint_and_flag_slop_flow(client: TestClient):
    headers = _auth_headers(client)

    sprint_resp = client.post(
        "/api/v1/sprints/start",
        headers=headers,
        json={"device_id": "arch-kde", "count": 3},
    )
    assert sprint_resp.status_code == 200
    sprint = sprint_resp.json()
    assert len(sprint["cards"]) == 3

    first_card = sprint["cards"][0]
    slop_resp = client.post(
        f"/api/v1/cards/{first_card['id']}/flag-slop?sprint_id={sprint['sprint_id']}",
        headers=headers,
    )
    assert slop_resp.status_code == 200
    replacement = slop_resp.json()["replacement_card"]
    assert replacement is not None
    assert replacement["id"] != first_card["id"]

    ans_resp = client.post(
        f"/api/v1/sprints/{sprint['sprint_id']}/answer",
        headers=headers,
        json={
            "card_id": replacement["id"],
            "rating": 3,
            "is_correct": True,
            "response_ms": 2500,
            "device_id": "arch-kde",
        },
    )
    assert ans_resp.status_code == 200
    assert ans_resp.json()["credits_awarded"] >= 6.0


def test_markdown_and_anki_import_with_slop_filter(client: TestClient):
    headers = _auth_headers(client)
    decks = client.get("/api/v1/decks", headers=headers).json()
    deck_id = decks[0]["id"]

    md_resp = client.post(
        "/api/v1/cards/import/markdown",
        headers=headers,
        json={
            "deck_id": deck_id,
            "content": (
                "What does `uname -r` print? :: Kernel release version\n"
                "In the fascinating world of Linux, let's delve into a 200 char monologue "
                + ("x" * 160)
                + " :: Too long\n"
            ),
        },
    )
    assert md_resp.status_code == 200
    assert md_resp.json()["imported"] == 1
    assert len(md_resp.json()["rejected"]) == 1

    # Build a synthetic .apkg archive in memory
    with tempfile.NamedTemporaryFile(suffix=".sqlite") as tmp_sql:
        ac = sqlite3.connect(tmp_sql.name)
        ac.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, flds TEXT)")
        ac.execute("INSERT INTO notes (flds) VALUES (?)", ("<b>What is Wayland?</b>\x1fDisplay server protocol",))
        ac.execute("INSERT INTO notes (flds) VALUES (?)", ("Too long " + ("word " * 40) + "\x1fNo",))
        ac.commit()
        ac.close()

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.write(tmp_sql.name, arcname="collection.anki2")
        buf.seek(0)

    apkg_resp = client.post(
        "/api/v1/cards/import/apkg",
        headers=headers,
        data={"deck_id": str(deck_id)},
        files={"file": ("test.apkg", buf.getvalue(), "application/octet-stream")},
    )
    assert apkg_resp.status_code == 200
    assert apkg_resp.json()["imported"] == 1
    assert len(apkg_resp.json()["rejected"]) == 1


def test_offline_sync_idempotency(client: TestClient):
    headers = _auth_headers(client)
    bundle = client.get("/api/v1/sync/bundle", headers=headers).json()
    assert len(bundle["cards"]) >= 5
    card_id = bundle["cards"][0]["id"]

    batch = {
        "events": [
            {
                "event_id": "pixel8-evt-001",
                "event_type": "sprint_answer",
                "device_id": "pixel8pro",
                "occurred_at": datetime.now(timezone.utc).isoformat(),
                "payload": {"card_id": card_id, "rating": 3, "is_correct": True, "response_ms": 3000},
            }
        ]
    }
    r1 = client.post("/api/v1/sync/events", headers=headers, json=batch).json()
    assert r1["processed"] == 1
    assert r1["skipped_duplicates"] == 0
    credits_after_first = r1["credits"]

    # Replaying the exact same event_id must not award double credits
    r2 = client.post("/api/v1/sync/events", headers=headers, json=batch).json()
    assert r2["processed"] == 0
    assert r2["skipped_duplicates"] == 1
    assert r2["credits"] == credits_after_first


def test_no_infinite_credits_and_zero_for_wrong_answers(client: TestClient):
    headers = _auth_headers(client)
    start_balance = client.get("/api/v1/me", headers=headers).json()["credits"]

    sprint = client.post(
        "/api/v1/sprints/start",
        headers=headers,
        json={"device_id": "web", "count": 2},
    ).json()
    c1, c2 = sprint["cards"][0], sprint["cards"][1]

    # Wrong answer awards 0 credits
    wrong_resp = client.post(
        f"/api/v1/sprints/{sprint['sprint_id']}/answer",
        headers=headers,
        json={"card_id": c1["id"], "rating": 1, "is_correct": False, "response_ms": 2000, "device_id": "web"},
    )
    assert wrong_resp.status_code == 200
    assert wrong_resp.json()["credits_awarded"] == 0.0
    assert wrong_resp.json()["new_balance"] == start_balance

    # Correct answer awards credits once
    ok_resp = client.post(
        f"/api/v1/sprints/{sprint['sprint_id']}/answer",
        headers=headers,
        json={"card_id": c2["id"], "rating": 3, "is_correct": True, "response_ms": 2000, "device_id": "web"},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["credits_awarded"] > 0
    balance_after_ok = ok_resp.json()["new_balance"]

    # Repeating the same card or answering a completed sprint is rejected with 409
    dup_resp = client.post(
        f"/api/v1/sprints/{sprint['sprint_id']}/answer",
        headers=headers,
        json={"card_id": c2["id"], "rating": 3, "is_correct": True, "response_ms": 1000, "device_id": "web"},
    )
    assert dup_resp.status_code == 409
    assert client.get("/api/v1/me", headers=headers).json()["credits"] == balance_after_ok


def test_json_course_batch_import(client: TestClient):
    headers = _auth_headers(client)
    resp = client.post(
        "/api/v1/cards/import/json",
        headers=headers,
        json={
            "deck_name": "CS301 — Operating Systems",
            "cards": [
                {
                    "card_type": "mcq",
                    "question": "Which CPU scheduling algorithm can starve long jobs?",
                    "answer": "Shortest Job First",
                    "options": ["Round Robin", "Shortest Job First", "FIFO", "Lottery"],
                    "explanation": "Continuous short arrivals prevent long jobs from executing.",
                },
                {
                    "card_type": "flashcard",
                    "question": "In the fascinating world of operating systems, let's delve into a 200-char wall of text " + ("x" * 120),
                    "answer": "Too verbose",
                },
            ],
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["imported"] == 1
    assert len(data["rejected"]) == 1


def test_sprints_only_serve_due_cards(client):
    headers = _auth_headers(client)
    seen: set[int] = set()
    while True:
        sprint = client.post(
            "/api/v1/sprints/start", headers=headers, json={"device_id": "web", "count": 5}
        ).json()
        if not sprint["cards"]:
            break
        for card in sprint["cards"]:
            assert card["id"] not in seen, "a just-reviewed card was served again"
            seen.add(card["id"])
            client.post(
                f"/api/v1/sprints/{sprint['sprint_id']}/answer",
                headers=headers,
                json={"card_id": card["id"], "rating": 3, "is_correct": True, "response_ms": 20000, "device_id": "web"},
            )
    assert sprint["next_due_at"] is not None
    assert client.get("/api/v1/me", headers=headers).json()["due_cards_count"] == 0


def test_credits_scale_with_rating_and_reviews_cannot_repeat(client):
    headers = _auth_headers(client)
    sprint = client.post(
        "/api/v1/sprints/start", headers=headers, json={"device_id": "web", "count": 3}
    ).json()
    # Second open sprint (another tab/device) receives the same due cards.
    other = client.post(
        "/api/v1/sprints/start", headers=headers, json={"device_id": "pixel", "count": 3}
    ).json()

    awarded = {}
    for card, rating in zip(sprint["cards"], (2, 3, 4)):
        res = client.post(
            f"/api/v1/sprints/{sprint['sprint_id']}/answer",
            headers=headers,
            json={"card_id": card["id"], "rating": rating, "is_correct": True, "response_ms": 20000, "device_id": "web"},
        )
        awarded[rating] = res.json()["credits_awarded"]
    assert awarded[2] < awarded[3] < awarded[4]

    repeat = client.post(
        f"/api/v1/sprints/{other['sprint_id']}/answer",
        headers=headers,
        json={"card_id": sprint["cards"][2]["id"], "rating": 4, "is_correct": True, "response_ms": 20000, "device_id": "pixel"},
    )
    assert repeat.status_code == 409
