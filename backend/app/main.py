"""FastAPI entrypoint for DopaGate — Dopamine Tollbooth & Micro-Learning Server."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.auth import authenticate_user, create_access_token, get_current_user
from app.db import db_session, init_db, utc_iso
from app.models import (
    AIGenerateRequest,
    CardCreate,
    DeckCreate,
    JsonImportRequest,
    LeaseRequest,
    LoginRequest,
    MarkdownImportRequest,
    OfflineSyncBatchRequest,
    SprintAnswerRequest,
    SprintStartRequest,
    TargetRuleCreate,
    TierUpdateRequest,
    TokenResponse,
    UserSummary,
)
from app.services.anti_slop import (
    generate_strict_ai_cards,
    get_remaining_ai_quota,
    validate_card_quality,
)
from app.services.economy import (
    DuplicateSprintAnswerError,
    InsufficientCreditsError,
    build_offline_sync_bundle,
    flag_card_as_slop,
    get_active_leases,
    process_offline_sync_events,
    request_lease,
    resolve_target_rule,
    start_sprint,
    submit_sprint_answer,
)
from app.services.importers import import_anki_apkg, import_json_cards, import_markdown_cards

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="DopaGate API",
    description="Cross-device Dopamine Tollbooth & FSRS Micro-Learning Engine",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_index():
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        return {"service": "dopagate", "status": "ok"}
    return FileResponse(str(index_path))


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/v1/auth/login", response_model=TokenResponse)
def login(body: LoginRequest):
    user = authenticate_user(body.username, body.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )
    token = create_access_token(user["id"], user["username"])
    return TokenResponse(access_token=token, username=user["username"])


@app.get("/api/v1/me", response_model=UserSummary)
def get_me(user: dict = Depends(get_current_user)):
    now_iso = utc_iso()
    with db_session() as conn:
        row = conn.execute(
            "SELECT id, username, credits, streak_count, best_streak FROM users WHERE id = ?",
            (user["id"],),
        ).fetchone()
        due_count = conn.execute(
            "SELECT COUNT(*) AS c FROM cards WHERE status = 'active' AND due_at <= ?",
            (now_iso,),
        ).fetchone()["c"]
    return UserSummary(
        id=row["id"],
        username=row["username"],
        credits=row["credits"],
        streak_count=row["streak_count"],
        best_streak=row["best_streak"],
        due_cards_count=due_count,
        ai_remaining_today=get_remaining_ai_quota(),
    )


@app.get("/api/v1/tiers")
def list_tiers(_user: dict = Depends(get_current_user)):
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM activity_tiers ORDER BY credits_per_minute DESC").fetchall()
    return [dict(r) for r in rows]


@app.patch("/api/v1/tiers/{tier_id}")
def update_tier(tier_id: str, body: TierUpdateRequest, _user: dict = Depends(get_current_user)):
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")
    with db_session() as conn:
        existing = conn.execute("SELECT id FROM activity_tiers WHERE id = ?", (tier_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Tier not found")
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(
            f"UPDATE activity_tiers SET {set_clause} WHERE id = ?",
            [*updates.values(), tier_id],
        )
        row = conn.execute("SELECT * FROM activity_tiers WHERE id = ?", (tier_id,)).fetchone()
    return dict(row)


@app.get("/api/v1/rules")
def list_rules(_user: dict = Depends(get_current_user)):
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT r.*, t.name AS tier_name, t.credits_per_minute, t.pass_cost, t.pass_minutes
            FROM target_rules r
            JOIN activity_tiers t ON t.id = r.tier_id
            ORDER BY r.platform, r.pattern
            """
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/v1/rules", status_code=201)
def create_rule(body: TargetRuleCreate, _user: dict = Depends(get_current_user)):
    with db_session() as conn:
        tier = conn.execute("SELECT id FROM activity_tiers WHERE id = ?", (body.tier_id,)).fetchone()
        if not tier:
            raise HTTPException(status_code=404, detail="Tier not found")
        cur = conn.execute(
            """
            INSERT INTO target_rules (pattern, platform, tier_id, label)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(pattern) DO UPDATE SET platform = excluded.platform, tier_id = excluded.tier_id, label = excluded.label
            """,
            (body.pattern.strip().lower(), body.platform, body.tier_id, body.label.strip()),
        )
        row = conn.execute("SELECT * FROM target_rules WHERE pattern = ?", (body.pattern.strip().lower(),)).fetchone()
    return dict(row)


@app.get("/api/v1/rules/resolve")
def resolve_rule(target: str, platform: str = "web", _user: dict = Depends(get_current_user)):
    with db_session() as conn:
        return resolve_target_rule(conn, target, platform)


@app.get("/api/v1/decks")
def list_decks(_user: dict = Depends(get_current_user)):
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT d.*,
                (SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id AND c.status = 'active') AS active_cards,
                (SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id AND c.status = 'flagged_slop') AS flagged_cards
            FROM decks d
            ORDER BY d.id ASC
            """
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/v1/decks", status_code=201)
def create_deck(body: DeckCreate, _user: dict = Depends(get_current_user)):
    now_iso = utc_iso()
    with db_session() as conn:
        existing = conn.execute("SELECT id FROM decks WHERE name = ?", (body.name,)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="Deck already exists")
        cur = conn.execute(
            "INSERT INTO decks (name, description, created_at) VALUES (?, ?, ?)",
            (body.name, body.description, now_iso),
        )
        row = conn.execute("SELECT * FROM decks WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


@app.post("/api/v1/cards", status_code=201)
def create_card(body: CardCreate, _user: dict = Depends(get_current_user)):
    res = validate_card_quality(
        body.card_type, body.question, body.answer, body.options, body.explanation
    )
    if not res.ok:
        raise HTTPException(status_code=422, detail={"message": "Failed Anti-Slop quality check", "reasons": res.reasons})

    now_iso = utc_iso()
    with db_session() as conn:
        deck = conn.execute("SELECT id FROM decks WHERE id = ?", (body.deck_id,)).fetchone()
        if not deck:
            raise HTTPException(status_code=404, detail="Deck not found")
        cur = conn.execute(
            """
            INSERT INTO cards
            (deck_id, card_type, question, answer, options_json, explanation, source, status, due_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'curated', 'active', ?, ?)
            """,
            (
                body.deck_id,
                body.card_type,
                res.cleaned_question,
                res.cleaned_answer,
                json.dumps(res.cleaned_options),
                res.cleaned_explanation,
                now_iso,
                now_iso,
            ),
        )
        row = conn.execute("SELECT * FROM cards WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


@app.post("/api/v1/cards/import/markdown")
def import_markdown(body: MarkdownImportRequest, _user: dict = Depends(get_current_user)):
    return import_markdown_cards(body.deck_id, body.content)


@app.post("/api/v1/cards/import/json")
def import_json(body: JsonImportRequest, _user: dict = Depends(get_current_user)):
    try:
        return import_json_cards(
            cards=[c.model_dump() for c in body.cards],
            deck_id=body.deck_id,
            deck_name=body.deck_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/cards/import/apkg")
async def import_apkg(
    deck_id: int = Form(...),
    file: UploadFile = File(...),
    _user: dict = Depends(get_current_user),
):
    raw = await file.read()
    try:
        return import_anki_apkg(deck_id, raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/cards/generate-ai")
def generate_ai(body: AIGenerateRequest, _user: dict = Depends(get_current_user)):
    try:
        result = generate_strict_ai_cards(body.topic, body.count)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    now_iso = utc_iso()
    saved_ids = []
    with db_session() as conn:
        for card in result["accepted"]:
            cur = conn.execute(
                """
                INSERT INTO cards
                (deck_id, card_type, question, answer, options_json, explanation, source, status, due_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'ai_filtered', 'active', ?, ?)
                """,
                (
                    body.deck_id,
                    card["card_type"],
                    card["question"],
                    card["answer"],
                    json.dumps(card["options"]),
                    card["explanation"],
                    now_iso,
                    now_iso,
                ),
            )
            saved_ids.append(cur.lastrowid)

    return {
        "saved_ids": saved_ids,
        "accepted_count": len(saved_ids),
        "rejected": result["rejected"],
        "remaining_quota": result["remaining_quota"],
    }


@app.post("/api/v1/cards/{card_id}/flag-slop")
def flag_slop(
    card_id: int,
    sprint_id: int | None = None,
    user: dict = Depends(get_current_user),
):
    try:
        return flag_card_as_slop(user["id"], card_id, sprint_id=sprint_id)
    except DuplicateSprintAnswerError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/v1/sprints/start")
def api_start_sprint(body: SprintStartRequest, user: dict = Depends(get_current_user)):
    return start_sprint(user["id"], body.device_id, body.count, body.deck_id)


@app.post("/api/v1/sprints/{sprint_id}/answer")
def api_submit_answer(
    sprint_id: int,
    body: SprintAnswerRequest,
    user: dict = Depends(get_current_user),
):
    try:
        return submit_sprint_answer(
            user["id"],
            sprint_id,
            body.card_id,
            body.rating,
            body.is_correct,
            body.response_ms,
            body.device_id,
        )
    except DuplicateSprintAnswerError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/v1/leases/request")
def api_request_lease(body: LeaseRequest, user: dict = Depends(get_current_user)):
    try:
        return request_lease(
            user["id"],
            body.target,
            body.platform,
            body.device_id,
            body.pass_type,
            body.requested_minutes,
        )
    except InsufficientCreditsError as exc:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={
                "message": str(exc),
                "required_credits": exc.required,
                "available_credits": exc.available,
                "tier_id": exc.tier_id,
                "target": exc.target,
            },
        ) from exc


@app.get("/api/v1/leases/active")
def api_active_leases(user: dict = Depends(get_current_user)):
    return {"leases": get_active_leases(user["id"])}


@app.post("/api/v1/leases/{lease_id}/end")
def api_end_lease(lease_id: int, user: dict = Depends(get_current_user)):
    with db_session() as conn:
        cur = conn.execute(
            "UPDATE leases SET ended_early = 1 WHERE id = ? AND user_id = ?",
            (lease_id, user["id"]),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Lease not found")
    return {"ended": True, "lease_id": lease_id}


@app.get("/api/v1/sync/bundle")
def api_sync_bundle(card_limit: int = 50, user: dict = Depends(get_current_user)):
    return build_offline_sync_bundle(user["id"], card_limit=card_limit)


@app.post("/api/v1/sync/events")
def api_sync_events(body: OfflineSyncBatchRequest, user: dict = Depends(get_current_user)):
    return process_offline_sync_events(
        user["id"],
        [e.model_dump() for e in body.events],
    )
