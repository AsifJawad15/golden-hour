# Walkthrough: continue the work from here

Read this first if you are picking up this project, as a person or as an AI session.
It says what we are building, what already works, what is left, and the traps we already hit.
Update the "Where we are" and "What is left" parts whenever something changes.

**Hard limits of the day (1 January 2027, Dhaka time):** build until 1:00 PM and from 2:30 to
4:00 PM. At 4:00 PM everything is frozen: restarting is allowed, changing is not.

## 1. The task in one minute

BYTE CITY Mission 02. Five fictional banks subscribe to our service. The city sends events to our
`POST /events`. We read each customer's message, open cases, look up transfers, follow stolen
money, ask banks to freeze it under the right document, lift wrong freezes, answer questions and
close each case with an outcome and two explanations. Everything we did, and why, must be stored
and shown in an admin panel and a bank portal. Judges test only the deployed version.

The problem statement is in the photos `WhatsApp Image *.jpeg` (pages 1 to 9, not in git).
The city's API is in `captures/openapi.json` (also not in git; get it again from
`http://localhost:12027/openapi.json`).

## 2. Read in this order

1. `CLAUDE.md`: binding rules, folder map, commands.
2. `docs/diagrams/README.md`: the whole system, then each part.
3. `docs/adr/README.md`: why it is built this way.
4. `docs/code-map.md`: which file answers which question.
5. `docs/contracts.md`: interfaces between parts and the portal's HTTP API.

## 3. Where we are (10:25 AM)

| Part | State |
|---|---|
| City client, inbox, outbox, restart recovery | Done, 117 tests |
| Fraud core: tracing, scorecard, bank rules, release, grouping | Done, about 250 tests |
| Case workflow (`backend/app/application`) | Works end to end. Few tests of its own yet |
| AI layer: reading messages and PDFs, answering questions | Works live with Gemini. Agent still polishing |
| Bank document library | 97 documents prepared. The 11 rule documents were checked by hand |
| Portal and admin API | Built, agent still testing |
| Front end | Built, agent still checking screens |
| Docs and diagrams | Written. Update them when behaviour changes |
| Railway deployment | **Not done.** Needs the team's account, see section 6 |

Results on the real Test Runner, at 2 seconds per city minute:

| Problem | Result |
|---|---|
| test-1 | Both thefts recovered |
| test-2 | Skyline theft recovered. The false "theft" from a phone shop rejected |
| test-4 | 130,000 Tk recovered with BCB's approval. Mother and son joined into one case. The thief's release request refused. The 85,000 Tk case was PARTIAL because of two bugs, both fixed since, re-test running |
| test-5 | 50,000 Tk recovered. 40,000 of 60,000 Tk saved, the rest was cash before the victim wrote |
| test-6 | False salary claim refused. Freeze confirmed again under the new rule `DW-C12` |
| test-3, test-7, test-8 | Not finished yet |

## 4. Start everything locally

```powershell
docker compose up -d db
docker run -d --rm --name byte-city -p 127.0.0.1:12027:12027 --add-host=host.docker.internal:host-gateway naim145/byte-city-test-runner
cd backend
.venv\Scripts\alembic upgrade head
.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
```

- Settings are in `backend/.env` (never commit or print it). `.env.example` lists the names.
- A new Test Runner container needs a new registration on `http://localhost:12027`, which gives a
  new `CITY_KEY`. The event address is `http://host.docker.internal:8000/events`.
- Start problems on the dashboard, or with the helper: `cd captures`, then
  `..\backend\.venv\Scripts\python play.py 3 test-3 test-4` (3 = seconds per city minute).
  Two runs at most at the same time.
- Read what a case did: `python steps.py R-27:K-2` in `captures`.

## 5. What is left, in order

1. **Check test-3 and test-4 again.** Expect: tuition freeze released, the husband's question about
   his wife's account refused, the 85,000 Tk case fully recovered or an honest reason why not.
2. **test-7 and test-8 at 9 seconds per minute.** Each takes about 11 minutes. Look for failed
   events, open cases at the end, and model limits. Both can run at once.
3. **Restart drill:** kill the service in the middle of a run, start it, check nothing is lost or
   done twice.
4. **Finish the three agents' parts** (portal API, front end, AI layer): run their tests, commit.
5. **Docker image:** `docker build -t golden-hour .`, run it against the local database.
6. **Deploy** (section 6), then the Evaluator's `CITY_URL` and `CITY_KEY`, then check
   `GET /v1/documents` answers from the deployed service.
7. **Review:** security, bank visibility, phone numbers in logs, clean code.
8. **Workflow tests:** the application layer is proven by live runs. Add tests for the two bugs
   found there (state not saved, early end of temporary freezes).
9. **Submission:** form, logins for admin, BCB and NEON, turn off auto-deploy, open the repository.

If time is short, cut in this order: officer corrections, money map polish, admin charts. Never cut
the restart drill, bank visibility or the case record.

## 6. What only the team can do

- Passwords in `backend/.env` and on Railway: `ADMIN_PASSWORD`, `BCB_PASSWORD`, `NEON_PASSWORD`.
- Railway: new project from the GitHub repository, add PostgreSQL, set the variables
  (`DATABASE_URL=${{Postgres.DATABASE_URL}}`, `CITY_URL`, `CITY_KEY`, `GEMINI_API_KEY`,
  `COOKIE_SECURE=true`, the three emails and passwords), generate a domain.
- Gemini: the free quota counts per project and resets at 2:00 PM. Paid credit is safer for the
  judges' run.
- The submission form, and making the repository visible to judges.
- Read `docs/defence.md`. Everybody must be able to explain the code.

## 7. Traps we already hit

- **Believe the API, not the paper.** NEON's document says a temporary freeze lasts 30 minutes, the
  bank's system ended it after 20. We renew early and learn the real time.
- **`WATCH_ACCOUNT` takes 5 to 30 minutes**, so a watch must be renewed.
- **A case's state must be copied when loaded.** Otherwise SQLAlchemy doesn't notice changes inside
  lists and saves nothing.
- **Use the bank's time (`ready_at`), not ours,** for when a freeze starts.
- **Read a caller's later answer together with the first message.** Alone, "the supplier's number
  asked me to pay" looks like a quarrel over goods.
- **BCB takes one freeze request per account in a case,** so the amount must be right the first time.
- **Anyone may report a theft from another account** (City Notice 2), but may not hear details.
- **`FC-02` is not a rule.** Its issuer has no authority (City Notice 1).
- **Use `127.0.0.1`, not `localhost`,** for the database on Windows. It is 2 seconds faster.
- **Keys:** one was once pasted into `config.py`. It never reached git. Check staged changes for keys
  before every commit.
- **Old Docker containers** from earlier projects (`ruet-hackathon-*`, `aegis-grid-*`) start with
  Docker and use a lot of processor time. They belong to the team, ask before stopping them.

## 8. Rules that must not be broken

No code from earlier projects. The Test Runner only through its API and dashboard. Nothing that fits
only one problem, person or account. No keys or phone numbers in logs, git or chat.
