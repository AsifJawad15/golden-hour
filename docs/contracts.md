# Contracts between the parts

These interfaces let several people build at once. Change one only together with its users.

## 1. Ownership

| Part | Folder | Talks to others through |
|---|---|---|
| City and reliability | `infrastructure/city`, `workers`, `api/events.py`, `observability` | `application/ports.py: City`, `application/handler.py` |
| Fraud core | `domain` | pure functions, section 2 |
| AI and documents | `infrastructure/llm`, `infrastructure/documents` | `ports.py: Reader, RuleLibrary` |
| Portal API | `api/auth.py`, `api/admin.py`, `api/portal.py`, `api/visibility.py` | the database, section 4 |
| Front end | `frontend` | HTTP, section 4 |
| Workflow | `application` | uses all ports |

## 2. Fraud core (pure functions, no I/O)

```python
# tracing.py
trace_money(disputed: Transfer, histories: Mapping[str, Sequence[AccountTransfer]],
            max_depth: int = 6) -> Trace
# Call again with more histories until trace.unexplored is empty.

# rulebook.py
resolve_rulebook(bank: Bank, policies: Sequence[Policy], at: datetime) -> Rulebook
plan_freeze(rulebook, account_id, amount, at, evidence: Sequence[EvidenceItem],
            already_requested: int = 0) -> FreezePlan
plan_confirm(rulebook, amount, evidence) -> ConfirmPlan
after_rejection(reason: RejectionReason) -> Remedy

# signals.py
assess_account(subject: AccountView, context: TraceContext) -> Assessment

# report_check.py
check_report(caller, claim, disputed, victim_account, victim_history) -> ReportCheck

# release.py
assess_release(caller, account, history, freeze, frozen_transfer, statement: Claim | None,
               ...) -> ReleaseAssessment

# grouping.py
place_report(...) -> Placement      # NEW case, SAME case, or NEW and LINKED

# access.py
may_discuss(caller, account, code_ok, activity_ok, now) -> AccessDecision   # CN-02
```

## 3. Workflow entry point

```python
# application/handler.py
class EventHandler:
    async def handle(self, run: Run, event: InboxEvent) -> None   # must be safe to repeat
    async def tick(self, run: Run) -> None                        # called every few seconds
```

Actions are never sent directly. The workflow adds an `OutboxAction` with a deterministic
`idempotency_key`; the outbox worker sends it and retries it.

## 4. Portal HTTP API

JSON, cookie session `gh_session` (httpOnly, SameSite=Lax). Errors: `{"error": "CODE", "message": "..."}`.
Times are ISO 8601. City times keep their +06:00 offset. Money is whole Taka. Cost is US dollars.

### Sign-in

| Request | Answer |
|---|---|
| `POST /api/auth/signup {bank, name, email, password}` | 201 `{"access": "PENDING"}` |
| `POST /api/auth/login {email, password}` | 200 Me, sets the cookie. 401 `BAD_LOGIN`, 429 `TOO_MANY_TRIES` |
| `POST /api/auth/logout` | 204 |
| `GET /api/auth/me` | 200 Me, 401 `SIGNED_OUT` |

`Me = {id, name, email, role: "ADMIN"|"OFFICER", bank, bank_name, access: "ACTIVE"|"PENDING"|"SUSPENDED"}`.
Without `ACTIVE`, every other request answers 403 `ACCESS_PENDING` or `ACCESS_SUSPENDED`.

### Bank portal: officers only, always limited to their own bank

| Request | Answer |
|---|---|
| `GET /api/portal/overview` | `{open_cases, urgent_cases, unsure_cases, frozen_amount, active_freezes, recent: [CaseRow]}` |
| `GET /api/portal/cases?status=&attention=urgent\|unsure&outcome=&q=&cursor=` | `{items: [CaseRow], next}` |
| `GET /api/portal/cases/{id}` | `CaseDetail`, 404 `NOT_FOUND` when the case does not concern the bank |
| `POST /api/portal/cases/{id}/corrections {account_id, verdict, reason}` | 201 Correction |
| `GET /api/portal/freezes?status=` | `{items: [FreezeRow]}` |
| `GET /api/portal/documents?q=` | `{items: [{document_id, issuer, title, effective, in_force, note}]}` |
| `GET /api/portal/documents/{document_id}` | the same plus `body` |
| `GET /api/portal/notices` | `{items: [Notice]}` |
| `POST /api/portal/notices {title, body}`, `PUT`/`DELETE /api/portal/notices/{id}` | Notice, or 204 |
| `GET /api/portal/search?q=` | `{cases: [CaseRow], accounts: [{account_id, bank, cases}], messages: [{case_id, snippet, at}], documents: [...], notices: [...]}` |

### Admin panel: admins only

| Request | Answer |
|---|---|
| `GET /api/admin/overview` | `{runs: [RunRow], totals: {messages, cases, open_cases, frozen_amount, failures, llm_cost_usd}, by_bank: [{bank, name, status, cases, frozen_amount}]}` |
| `GET /api/admin/banks` | `{items: [{bank, name, status, officers: [{id, name, email, status, created_at}]}]}` |
| `POST /api/admin/banks/{bank}/approve` or `/suspend` | bank |
| `POST /api/admin/users/{id}/approve` or `/suspend` | officer |
| `GET /api/admin/activity?bank=&cursor=` | `{items: [{at, run, bank, case_id, title, status}], next}` |
| `GET /api/admin/failures` | `{items: [{at, run, where, what, attempts, resolved}]}` |
| `GET /api/admin/costs` | `{total_usd, calls, by_model: [...], by_purpose: [...], by_case: [{case_id, title, calls, cost_usd}], shared_usd}` |
| `GET /api/admin/cases?...`, `GET /api/admin/cases/{id}`, `GET /api/admin/search?q=` | as in the portal, all banks, customer names hidden |

### Shapes

```
CaseRow    {id, city_case_id, run, kind, title, status, outcome, band, score, urgent,
            unsure_count, stolen_amount, frozen_amount, cashed_out_amount,
            banks: [bank], caller_bank, opened_at, closed_at, llm_cost_usd}

CaseDetail CaseRow + {
  summary, unsure: [text], message_to_caller, report_to_bank, visibility_note,
  messages:  [{id, bank, customer_name|null, text|null, hidden_reason|null, language, claim_summary, files: [name], at}],
  steps:     [{id, kind, title, detail, reason, result, status, bank, documents: [{id, title}],
               evidence: [id], unsure: [text], city_at, recorded_at}],
  accounts:  [{account_id, bank, role, band, score, stolen_resting, reasons: [{code, points, text}]}],
  money_map: {nodes: [{id, label, bank, role, resting, frozen}],
              edges: [{id, from, to, amount, stolen_amount, at}]},
  freezes:   [FreezeRow],
  links:     [{case_id, title, account_id, visible}],
  corrections:      [{id, account_id, verdict, reason, by, at}],
  corrections_used: [{reason, verdict, from_case, effect}],
  llm:       {cost_usd, calls: [{purpose, model, cost_usd, latency_ms, ok, at}]}
}

FreezeRow  {freeze_id, case_id, account_id, bank, amount, kind, status, basis, basis_title,
            created_at, expires_at}
Notice     {id, title, body, created_at, updated_at, by}
```

### Details agreed while building

- Every POST, PUT and DELETE needs `Content-Type: application/json`, also without a body. Otherwise
  415 `JSON_ONLY`, or 403 `FOREIGN_ORIGIN` for a request from another website.
- Hidden things are `null`: `messages[].claim_summary`, `links[].case_id`,
  `corrections_used[].from_case`. `language` can be `null`, and hidden messages have empty `files`.
- For another bank's account the band, score and each reason's code and points are shown. The
  reason's text, and the details of LOOKUP and ASSESSMENT steps, are replaced.
- Admins never get `message_to_caller`, and their search returns no messages.
- A bank's account search finds only its own accounts, so a guess can't be confirmed.
- `money_map` node ids are neutral (`n1`, `n2`), because two shortened numbers can look the same.
- More error codes: 409 `EMAIL_TAKEN`, 403 `FORBIDDEN`, 422 `INVALID_INPUT` and `NOT_YOUR_ACCOUNT`,
  400 `BAD_CURSOR`, 413 `TOO_LARGE`. The exact shapes are in `backend/app/api/schemas.py`.

### What a bank may see in a shared case

- A case concerns a bank when its customer wrote it, or stolen money reached its account.
- It sees its own accounts and its own customers' messages in full.
- It sees another bank's leg as bank, amount and time, with the account masked (`NB-••71`).
- It never sees another bank's customer name or message text. `hidden_reason` says so.
- Account prefixes: `BC-` BCB, `DW-` DOEL, `NB-` NEON, `OH-` OHB, `SK-` SKY.
