"""Markdown and Anki (.apkg) micro-card importers with Anti-Slop enforcement."""

from __future__ import annotations

import html
import io
import json
import re
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from app.db import db_session, utc_iso
from app.services.anti_slop import validate_card_quality

_TAG_RE = re.compile(r"<[^>]+>")
_CLOZE_EXTRACT_RE = re.compile(r"\{\{c\d+::(.*?)(?:::(.*?))?\}\}")


def _strip_html(text: str) -> str:
    cleaned = _TAG_RE.sub(" ", text or "")
    cleaned = html.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def import_markdown_cards(deck_id: int, content: str, db_path: str | None = None) -> dict:
    """
    Parse micro-cards from simple Markdown lines:
    - `Question :: Answer`
    - `Question :: Answer :: Short explanation`
    - Cloze lines containing `{{c1::answer}}`
    """
    imported = 0
    rejected: list[dict] = []
    now_iso = utc_iso()

    with db_session(db_path) as conn:
        for raw_line in content.splitlines():
            line = raw_line.strip().lstrip("-* ").strip()
            if not line or line.startswith("#"):
                continue

            card_type = "flashcard"
            explanation = ""
            if "::" in line and "{{c" not in line:
                parts = [p.strip() for p in line.split("::")]
                if len(parts) < 2:
                    continue
                question, answer = parts[0], parts[1]
                explanation = parts[2] if len(parts) > 2 else ""
            elif "{{c" in line:
                card_type = "cloze"
                m = _CLOZE_EXTRACT_RE.search(line)
                if not m:
                    continue
                question = line
                answer = m.group(1).strip()
            else:
                continue

            res = validate_card_quality(card_type, question, answer, [], explanation)
            if not res.ok:
                rejected.append({"line": line[:70], "reasons": res.reasons})
                continue

            conn.execute(
                """
                INSERT INTO cards
                (deck_id, card_type, question, answer, options_json, explanation, source, status, due_at, created_at)
                VALUES (?, ?, ?, ?, '[]', ?, 'markdown', 'active', ?, ?)
                """,
                (deck_id, card_type, res.cleaned_question, res.cleaned_answer, res.cleaned_explanation, now_iso, now_iso),
            )
            imported += 1

    return {"imported": imported, "rejected": rejected}


def import_anki_apkg(deck_id: int, apkg_bytes: bytes, db_path: str | None = None) -> dict:
    """Import concise cards from an Anki .apkg archive, rejecting walls of text."""
    imported = 0
    rejected: list[dict] = []
    now_iso = utc_iso()

    with zipfile.ZipFile(io.BytesIO(apkg_bytes)) as zf:
        db_name = None
        for candidate in ("collection.anki21", "collection.anki2"):
            if candidate in zf.namelist():
                db_name = candidate
                break
        if not db_name:
            raise ValueError("Invalid .apkg archive: missing collection.anki2/anki21")

        with tempfile.NamedTemporaryFile(suffix=".sqlite") as tmp:
            tmp.write(zf.read(db_name))
            tmp.flush()

            anki_conn = sqlite3.connect(tmp.name)
            try:
                notes = anki_conn.execute("SELECT flds FROM notes").fetchall()
            finally:
                anki_conn.close()

    with db_session(db_path) as conn:
        for (flds,) in notes:
            fields = [_strip_html(f) for f in flds.split("\x1f")]
            if len(fields) < 2:
                continue
            front, back = fields[0], fields[1]
            if not front or not back:
                continue

            if "{{c" in front:
                card_type = "cloze"
                m = _CLOZE_EXTRACT_RE.search(front)
                answer = m.group(1).strip() if m else back
                question = front
            else:
                card_type = "flashcard"
                question = front
                answer = back

            res = validate_card_quality(card_type, question, answer, [], "")
            if not res.ok:
                rejected.append({"question": question[:70], "reasons": res.reasons})
                continue

            conn.execute(
                """
                INSERT INTO cards
                (deck_id, card_type, question, answer, options_json, explanation, source, status, due_at, created_at)
                VALUES (?, ?, ?, ?, '[]', '', 'anki', 'active', ?, ?)
                """,
                (deck_id, card_type, res.cleaned_question, res.cleaned_answer, now_iso, now_iso),
            )
            imported += 1

    return {"imported": imported, "rejected": rejected}


def import_json_cards(
    cards: list[dict],
    deck_id: int | None = None,
    deck_name: str | None = None,
    db_path: str | None = None,
) -> dict:
    """Import structured JSON cards (e.g. from an agent digesting uni course notes) via Anti-Slop gate."""
    if deck_id is None and not deck_name:
        raise ValueError("Provide either deck_id or deck_name")

    imported = 0
    rejected: list[dict] = []
    now_iso = utc_iso()

    with db_session(db_path) as conn:
        target_deck_id = deck_id
        if target_deck_id is None and deck_name:
            row = conn.execute("SELECT id FROM decks WHERE name = ?", (deck_name.strip(),)).fetchone()
            if row:
                target_deck_id = row["id"]
            else:
                cur = conn.execute(
                    "INSERT INTO decks (name, description, created_at) VALUES (?, ?, ?)",
                    (deck_name.strip(), "Imported course deck", now_iso),
                )
                target_deck_id = cur.lastrowid

        for item in cards:
            ctype = item.get("card_type", "flashcard")
            res = validate_card_quality(
                card_type=ctype,
                question=item.get("question", ""),
                answer=item.get("answer", ""),
                options=item.get("options", []),
                explanation=item.get("explanation", ""),
                strict_ai=True,
            )
            if not res.ok:
                rejected.append({"question": str(item.get("question", ""))[:70], "reasons": res.reasons})
                continue

            conn.execute(
                """
                INSERT INTO cards
                (deck_id, card_type, question, answer, options_json, explanation, source, status, due_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'curated', 'active', ?, ?)
                """,
                (
                    target_deck_id,
                    ctype,
                    res.cleaned_question,
                    res.cleaned_answer,
                    json.dumps(res.cleaned_options),
                    res.cleaned_explanation,
                    now_iso,
                    now_iso,
                ),
            )
            imported += 1

    return {"deck_id": target_deck_id, "imported": imported, "rejected": rejected}
