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

## 3. Where we are (1:15 PM)

| Part | State |
|---|---|
| Backend: city client, workers, fraud core, workflow, AI layer, portal API | Done and committed, 852 tests |
| Front end | Committed. Types, lint, build and 19 tests are clean |
| Unseen cases | `python -m scripts.check_unseen`: 24 of 24 right with the live model |
| Reviews | Our own (15 findings) and two audits in `debug report/` (never commit that folder). Fixed, each serious one has a story in `tests/integration/test_workflow.py`. Its probes: 26 of 26 pass |
| Docs and diagrams | Written. Update them when behaviour changes |
| Docker image | Being built and checked |
| Railway deployment | **Live**, project `discerning-delight`. Every push to `main` is deployed. Logins, restart and login limits are checked there. No city event has reached it yet |

Results on the real Test Runner. They show what we tested, they are no measure of accuracy:

| Problem | Result |
|---|---|
| test-1 to test-6 (D1 to D12) | Every case decided correctly |
| test-7 and test-8 at 9 s per minute, with a crash in the middle | 14 of 14 cases as we expect them, 123 of 123 events, $0.0008 to $0.0036 per case. In one earlier run an honest tutor's release was refused, see section 7 |
| Restart drill during test-8 | Killed for 25 seconds: 80 of 80 events handled, no double freeze, freezes confirmed again under the new rule |
| A bank that did not answer (504) | The freeze was found in the bank's own list and not sent twice |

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

1. **Evaluator:** put its `CITY_URL` and `CITY_KEY` on Railway and deploy. Until then the live service
   gets no events. Then check that `GET /v1/documents` works from there and watch the first case.
2. **Model keys on Railway:** proven only by the first real message. See the admin panel, LLM cost.
3. **Live screens with a real case:** case page, money map, and the same case as BCB and as NEON.
4. **Private logs:** search the Railway logs for a phone number after the first run.
5. **Visual diagrams** in `docs/diagrams/visual/`: check and commit them before 4:00 PM.
6. **Submission:** open the repository to the judges, turn off auto-deploy after the last push, send
   the form by 3:50 PM. The text is ready in `captures/submission_form.md` (not in git).

If time is short, cut in this order: officer corrections, money map polish, admin charts. Never cut
the restart drill, bank visibility or the case record.

## 6. What only the team can do

- The three passwords live only on Railway and in the team's own notes.
- Railway: new project from the GitHub repository, add PostgreSQL, set the variables
  (`DATABASE_URL=${{Postgres.DATABASE_URL}}`, `CITY_URL`, `CITY_KEY`, `GEMINI_API_KEY`,
  `GROQ_API_KEY`, `FINGERPRINT_SALT` (any long random text),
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
- **Don't close a case while money is frozen.** A bank changed its rule nine minutes after we had
  closed, and the freeze could not be confirmed again.
- **Don't close as "not a theft" while a freeze request is on its way.** It would stay for good.
- **Read a caller's later answer together with the first message.** Alone, "the supplier's number
  asked me to pay" looks like a quarrel over goods.
- **BCB takes one freeze request per account in a case,** so the amount must be right the first time.
- **Anyone may report a theft from another account** (City Notice 2), but may not hear details.
- **`FC-02` is not a rule.** Its issuer has no authority (City Notice 1).
- **A model's opinion must not count twice.** At -10 points it once turned a theft into a quarrel,
  which cost 40 points more and lifted the freeze.
- **No decision may hang on one word of the model.** A tutor paid by a pupil's father was read as
  SALARY in one night and as FAMILY in the next, and the second time his money stayed frozen. Now
  his own words are compared with the memo, and months of payments outweigh a label.
- **A receipt is no reason.** Every thief has the transfer's receipt. Only an invoice, a contract or
  a payslip explains a payment.
- **Tests that wait for "any event in work" are flaky.** Use `world.is_handling(n)`.
- **After pulling, run `alembic upgrade head`.** Migration 0003 adds `runs.real_minutes`.
- **Small pieces add up.** A thief who cut the money into pieces under 2,500 Tk was not followed,
  because each piece looked like shopping. Four new payees within the hour now count together.
- **A typed cover page can hide a scan.** Such a PDF goes to the model as a whole.
- **pypdf's `page.images` needs Pillow,** which the image doesn't have. Read `/XObject` instead.
- **Half a police report proves nothing.** An amount without the transaction could be any payment.
- **Never plan the next look past the closing time.** Looking every two minutes can step over a
  window of one minute.
- **Free Gemini keys allow short bursts only.** About 20 calls in a few seconds get a 429. The
  service waits for its turn, so give tests and runs a minute between them.
- **Use `127.0.0.1`, not `localhost`,** for the database on Windows. It is 2 seconds faster.
- **Keys:** one was once pasted into `config.py`. It never reached git. Check staged changes for keys
  before every commit.
- **Old Docker containers** from earlier projects (`ruet-hackathon-*`, `aegis-grid-*`) start with
  Docker and use a lot of processor time. They belong to the team, ask before stopping them.

## 8. Rules that must not be broken

No code from earlier projects. The Test Runner only through its API and dashboard. Nothing that fits
only one problem, person or account. No keys or phone numbers in logs, git or chat.
