"""Anti-slop quality barrier and strictly capped AI card generator."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

import httpx

from app.config import settings
from app.db import db_session, utc_now

MAX_QUESTION_CHARS = 140
MAX_QUESTION_LINES = 2
MAX_ANSWER_CHARS = 60
MAX_OPTION_CHARS = 40
MAX_EXPLANATION_CHARS = 180

SLOP_PATTERNS = [
    r"\bas an ai\b",
    r"\bin the (?:fascinating |ever-evolving |dynamic )?(?:world|realm) of\b",
    r"\bit(?:'s| is) important to note\b",
    r"\blet(?:'s| us) (?:delve|explore|dive)\b",
    r"\bdelve into\b",
    r"\bgreat question\b",
    r"\bcomprehensive overview\b",
    r"\bin conclusion\b",
    r"\bfurthermore\b",
    r"\bmoreover\b",
    r"\bcrucial role\b",
    r"\btapestry\b",
    r"\bunlock the power\b",
]

_SLOP_REGEX = re.compile("|".join(SLOP_PATTERNS), re.IGNORECASE)
_MULTI_SENTENCE_RE = re.compile(r"[.!?]\s+[A-Z]")


@dataclass
class ValidationResult:
    ok: bool
    reasons: list[str]
    cleaned_question: str
    cleaned_answer: str
    cleaned_options: list[str]
    cleaned_explanation: str


def validate_card_quality(
    card_type: str,
    question: str,
    answer: str,
    options: list[str] | None = None,
    explanation: str = "",
    strict_ai: bool = False,
) -> ValidationResult:
    """Reject verbose, multi-paragraph, or filler-heavy cards before they reach the user."""
    reasons: list[str] = []
    q = re.sub(r"[ \t]+", " ", (question or "").strip())
    a = re.sub(r"\s+", " ", (answer or "").strip())
    exp = re.sub(r"\s+", " ", (explanation or "").strip())
    opts = [re.sub(r"\s+", " ", o.strip()) for o in (options or []) if o and o.strip()]

    if not q:
        reasons.append("Question is empty")
    if not a:
        reasons.append("Answer is empty")

    if len(q) > MAX_QUESTION_CHARS:
        reasons.append(f"Question exceeds {MAX_QUESTION_CHARS} chars ({len(q)})")

    lines = [ln for ln in q.splitlines() if ln.strip()]
    if len(lines) > MAX_QUESTION_LINES:
        reasons.append(f"Question exceeds {MAX_QUESTION_LINES} lines ({len(lines)})")

    if len(a) > MAX_ANSWER_CHARS:
        reasons.append(f"Answer exceeds {MAX_ANSWER_CHARS} chars ({len(a)})")

    if len(exp) > MAX_EXPLANATION_CHARS:
        reasons.append(f"Explanation exceeds {MAX_EXPLANATION_CHARS} chars ({len(exp)})")

    if card_type == "mcq":
        if not (2 <= len(opts) <= 4):
            reasons.append("MCQ must have 2 to 4 options")
        if len({o.lower() for o in opts}) != len(opts):
            reasons.append("MCQ options must be distinct")
        if a and a not in opts:
            reasons.append("MCQ answer must match one of the options")
        for idx, opt in enumerate(opts):
            if len(opt) > MAX_OPTION_CHARS:
                reasons.append(f"Option {idx + 1} exceeds {MAX_OPTION_CHARS} chars ({len(opt)})")

    if card_type == "cloze" and "{{c1::" not in q and "___" not in q:
        reasons.append("Cloze card must contain {{c1::...}} or ___ blank")

    combined = f"{q}\n{a}\n{exp}\n{' '.join(opts)}"
    if _SLOP_REGEX.search(combined):
        reasons.append("Detected generic AI filler phrasing")

    if strict_ai and _MULTI_SENTENCE_RE.search(q):
        reasons.append("AI question must be a single crisp sentence")

    return ValidationResult(
        ok=len(reasons) == 0,
        reasons=reasons,
        cleaned_question=q,
        cleaned_answer=a,
        cleaned_options=opts,
        cleaned_explanation=exp,
    )


def get_remaining_ai_quota(db_path: str | None = None) -> int:
    today = utc_now().strftime("%Y-%m-%d")
    with db_session(db_path) as conn:
        row = conn.execute(
            "SELECT cards_generated FROM ai_quota_log WHERE day_utc = ?",
            (today,),
        ).fetchone()
    used = row["cards_generated"] if row else 0
    return max(0, settings.max_ai_cards_per_day - used)


def consume_ai_quota(count: int, db_path: str | None = None) -> None:
    today = utc_now().strftime("%Y-%m-%d")
    with db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO ai_quota_log (day_utc, cards_generated) VALUES (?, ?)
            ON CONFLICT(day_utc) DO UPDATE SET cards_generated = cards_generated + excluded.cards_generated
            """,
            (today, count),
        )


def generate_strict_ai_cards(topic: str, count: int = 3, db_path: str | None = None) -> dict:
    """Optionally call a configured OpenAI-compatible/Ollama endpoint and enforce Anti-Slop gate."""
    if not settings.llm_enabled:
        raise RuntimeError("AI generation is disabled (set LLM_ENABLED=true in .env to enable).")

    remaining = get_remaining_ai_quota(db_path)
    if remaining <= 0:
        raise RuntimeError(f"Daily AI card limit reached ({settings.max_ai_cards_per_day}/day).")

    requested = min(count, remaining, 5)
    system_prompt = (
        "You generate ultra-concise flashcards. "
        "STRICT RULES: question <= 120 chars (1 line), answer <= 40 chars, "
        "MCQ options <= 30 chars each, explanation <= 120 chars. "
        "Zero filler, zero fluff, no intro text. Return JSON: {\"cards\": [{\"card_type\": \"mcq|cloze|flashcard\", "
        "\"question\": \"...\", \"answer\": \"...\", \"options\": [...], \"explanation\": \"...\"}]}"
    )

    with httpx.Client(timeout=30.0) as client:
        resp = client.post(
            f"{settings.llm_base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            json={
                "model": settings.llm_model,
                "temperature": 0.3,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Topic: {topic}. Generate {requested} punchy cards."},
                ],
            },
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]

    raw_cards = json.loads(content).get("cards", [])
    accepted = []
    rejected = []

    for item in raw_cards:
        res = validate_card_quality(
            card_type=item.get("card_type", "flashcard"),
            question=item.get("question", ""),
            answer=item.get("answer", ""),
            options=item.get("options", []),
            explanation=item.get("explanation", ""),
            strict_ai=True,
        )
        if res.ok:
            accepted.append(
                {
                    "card_type": item.get("card_type", "flashcard"),
                    "question": res.cleaned_question,
                    "answer": res.cleaned_answer,
                    "options": res.cleaned_options,
                    "explanation": res.cleaned_explanation,
                }
            )
        else:
            rejected.append({"question": item.get("question", "")[:60], "reasons": res.reasons})

    if accepted:
        consume_ai_quota(len(accepted), db_path)

    return {
        "accepted": accepted,
        "rejected": rejected,
        "remaining_quota": get_remaining_ai_quota(db_path),
    }
