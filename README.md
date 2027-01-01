# Golden Hour

An AI service that five banks subscribe to. It reads customers' messages in Bangla, Banglish and
English, follows stolen money from bank to bank, asks the right bank to freeze it under the right
document, lifts freezes that were a mistake, answers questions, and records why. Nobody has to
click anything.

Built on 1 January 2027 for BYTE CITY, Mission 02 (RUET CSE Fest 2K27).

## Find your way

| You want to | Open |
|---|---|
| See how it works, in pictures | [docs/diagrams](docs/diagrams/README.md) |
| Know why it is built this way, and what we rejected | [docs/adr](docs/adr/README.md) |
| Find the code behind a question | [docs/code-map.md](docs/code-map.md) |
| See what happens when something fails | [docs/failure-matrix.md](docs/failure-matrix.md) |
| Check access, privacy and security | [docs/threat-model.md](docs/threat-model.md) |
| Read the interfaces | [docs/contracts.md](docs/contracts.md) |

## Run it on your computer

You need Docker, Python 3.12 with [uv](https://docs.astral.sh/uv/), and Node 22.

```bash
# 1. The database and the Test Runner
docker compose up -d db
docker run --rm -p 127.0.0.1:12027:12027 --add-host=host.docker.internal:host-gateway naim145/byte-city-test-runner

# 2. Settings: copy the example, then fill in CITY_KEY and GEMINI_API_KEY
cp backend/.env.example backend/.env

# 3. The front end
cd frontend && npm ci && npm run build && cd ..

# 4. The service, on http://localhost:8000
cd backend && uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
```

On the Test Runner's dashboard (http://localhost:12027) register
`http://host.docker.internal:8000/events` and start a problem.

## Tests

```bash
cd backend
uv run pytest tests/unit            # the fraud core and other pure code, no database
uv run pytest tests                 # everything, needs the database
uv run python -m scripts.check_unseen   # live: 24 situations that no practice problem contains
cd ../frontend && npm run lint && npm run build
```

## Stop and restart

- **Railway:** the service's menu, then *Restart*. Nothing is lost: see the
  [failure matrix](docs/failure-matrix.md).
- **Locally:** Ctrl+C, then start it again.
- `GET /health` answers `{"ok": true}` while the loops run and no event waits too long. An admin
  finds the details at `/api/admin/health`.

## Built with

- **Backend:** Python, FastAPI, SQLAlchemy, Alembic, asyncpg, httpx, Pydantic, argon2-cffi, pypdf.
- **Front end:** React, TypeScript, Vite, React Router, TanStack Query, Tailwind CSS.
- **Data:** PostgreSQL.
- **Language models:** Google Gemini 3.5 Flash-Lite and 3.1 Flash-Lite. Groq is supported as an
  optional fallback.
- **AI coding tools:** Claude Code (Claude Opus 5.6) wrote code, tests and documents with the team.

All people, banks, accounts and messages are fictional.
