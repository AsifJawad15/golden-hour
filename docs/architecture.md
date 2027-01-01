# Architecture

[Illustrated system guide](diagrams/README.md) · [All 11 diagrams in one PDF](diagrams/visual/golden-hour.pdf)

Golden Hour is middleware between five banks and their customers. It reads every message,
works out what happened, follows stolen money across banks, asks the right bank to freeze it
under the right document, and records why. Nobody has to click anything.

## The system and its borders

```mermaid
flowchart LR
  subgraph City["Byte City (Test Runner or Evaluator)"]
    EV[Events]
    API[City API]
  end
  subgraph Service["Golden Hour: one FastAPI process"]
    IN[POST /events]
    IB[Inbox worker]
    WF[Case workflow]
    DM[Fraud core<br/>plain code, no I/O]
    OB[Outbox worker]
    PA[Portal API]
  end
  DB[(Postgres)]
  LLM[Language models]
  UI[Admin panel and bank portal]

  EV -->|key checked, stored, then 200| IN --> DB
  DB --> IB --> WF
  WF <--> DM
  WF -->|read, judge a story, answer| LLM
  WF -->|look up| API
  WF -->|decision + action, one transaction| DB
  DB --> OB -->|idempotency key| API
  UI <-->|session cookie| PA --> DB
```

Trust borders: everything from a caller (messages, files, payment notes) is a claim. Everything
from a language model is checked by code. Only the city's look-ups count as facts.

Two ways lead back into the city, and code decides on both:

- **Through the outbox:** everything a bank or a caller is asked for, such as a freeze, a release,
  an approval, a watch or a question. It is stored first and sent with an idempotency key.
- **Directly:** opening a case, adding a message to it, replying and closing. These move no money.
  Repeating the first two and a close is harmless, because the city answers that it is already done.
  A reply can arrive twice if we stop between sending and saving it.

## One case from start to end

```mermaid
sequenceDiagram
  participant C as Byte City
  participant I as Inbox
  participant W as Workflow
  participant F as Fraud core
  participant O as Outbox
  C->>I: MESSAGE
  I-->>C: 200 (stored first)
  I->>W: handle
  W->>W: read it (model), find the payment (records)
  W->>F: trace, score each account, pick the bank's rule
  F-->>W: evidence for and against, what is missing
  W->>O: freeze + ask for a statement + watch (same transaction as the record)
  O->>C: POST action with an idempotency key
  C->>I: ACTION_RESULT, TRANSFER_SEEN, CALLER_UPDATE, RULE_CHANGE
  I->>W: look again
  W->>C: close with an outcome, a message and a report
```

The important idea is **look again**. An event does not say which step comes next. It only says
that something changed. The workflow then compares what the facts call for with what has already
been asked, and adds only what is missing. Duplicates, late events and restarts are therefore
ordinary, not special cases.

## Layers

| Layer | Knows about | Never knows about |
|---|---|---|
| `domain` | money, evidence, bank rules | HTTP, SQL, language models |
| `application` | the order of work in a case | vendor APIs |
| `infrastructure` | Byte City, Gemini, Postgres, documents | why a case is decided |
| `workers`, `api` | when things run, who may see them | how fraud is judged |

## What we store

- **Run machinery:** `runs`, `inbox_events`, `outbox_actions`.
- **Case records:** `cases`, `case_steps` (append-only), `evidence`, `case_accounts` (scores and
  reasons), `money_hops`, `freezes`, `case_links`, `llm_calls`.
- **Product:** `bank_tenants`, `users`, `user_sessions`, `notices`, `corrections`, `audit_entries`.

The city reuses names such as `R-1`, so every record hangs on our own run id.
