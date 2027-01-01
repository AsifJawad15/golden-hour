# Golden Hour: working rules for everyone, people and agents

One service that five banks subscribe to. It reads customers' messages, traces stolen money
across banks, freezes it under the right bank document, and records why.

Picking the work up? Start with `walkthrough.md`.
Read first: `docs/contracts.md` (interfaces), `backend/app/domain/models.py` (vocabulary),
`backend/app/infrastructure/db/tables.py` (schema), `captures/openapi.json` (the city's API).

## Where things live

| Looking for | Go to |
|---|---|
| Why an account was or wasn't suspected | `backend/app/domain/signals.py` |
| Following the money | `backend/app/domain/tracing.py` |
| Which bank document applies | `backend/app/domain/rulebook.py` |
| What happens in a case, step by step | `backend/app/application/` |
| Talking to Byte City | `backend/app/infrastructure/city/` |
| Prompts and language models | `backend/app/infrastructure/llm/` |
| Reading bank documents | `backend/app/infrastructure/documents/` |
| Surviving duplicates and restarts | `backend/app/workers/` |
| Who may see what | `backend/app/api/visibility.py` |
| Screens | `frontend/src/` |

## Rules

1. Dependencies point inward: `api`, `workers`, `infrastructure` -> `application` -> `domain`.
   `domain` imports only the standard library.
   `application` may use the database tables directly: they are our records, not a vendor detail.
2. Only deterministic code acts. A language model reads, judges a story and answers questions.
   It never chooses an account, an amount, a document or an action.
3. Nothing may fit only one problem, person or account. No city account, transfer, customer or
   message ids in `backend/app` or `frontend/src`. A test enforces this.
4. Never log or store a phone number. Use `app/observability/redaction.py`.
5. Use the Test Runner only through its API and dashboard. Never open the image.
6. Write everything from scratch today. No code from earlier projects.
7. Never print, log or commit keys. They live in `backend/.env`.

## Code style

- Every module starts with a docstring: what it does, and why it is this way.
- Comments explain why, not what. Name things in the words of the domain (freeze, trace, hop).
- Small functions with full type hints. Python: `ruff check` and `ruff format`, 100 columns.
- Tests read like a specification: `test_honest_shop_is_never_frozen`.
- No dead code, no speculative options, no placeholder screens.

## Commands

```
cd backend
.venv/Scripts/python -m pytest tests/unit -q          # fast, no database
.venv/Scripts/python -m pytest tests/integration -q   # needs: docker compose up -d db
.venv/Scripts/ruff check app tests && .venv/Scripts/ruff format app tests
.venv/Scripts/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
cd frontend && npm run dev
```
