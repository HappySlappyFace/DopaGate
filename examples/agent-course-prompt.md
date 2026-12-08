# Agent Prompt: Convert University Course Notes into DopaGate Cards

Give this prompt (along with your lecture PDFs, slides, or Markdown notes) to an AI agent when you're ready to bulk-generate cards for a course:

---

Convert the attached course material into DopaGate micro-cards as JSON matching `examples/uni-course-example.json`.

**Strict Anti-Slop Rules (cards violating these are rejected by the server):**
- `question`: <= 140 chars, max 2 lines, 1 crisp sentence. Zero intro fluff.
- `answer`: <= 60 chars.
- `card_type`: `"mcq"`, `"cloze"` (use `{{c1::answer}}`), or `"flashcard"`.
- `options`: Required for `"mcq"` (3–4 items, <= 40 chars each, `answer` must match one option verbatim). Empty `[]` for cloze/flashcard.
- `explanation`: <= 180 chars (1 punchy sentence shown only if the user clicks "Why?").
- Focus on exam-testable concepts, mechanisms, edge cases, and definitions—never trivia or filler.

Output JSON only:
```json
{
  "deck_name": "<Course Code & Name>",
  "cards": [ ... ]
}
```

Then import directly via:
```bash
TOKEN=$(curl -s -X POST http://127.0.0.1:8420/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"hsf003","password":"dopagate-local"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['access_token'])")

curl -X POST http://127.0.0.1:8420/api/v1/cards/import/json \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d @examples/uni-course-example.json
```
