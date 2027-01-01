# Golden Hour system diagrams

Follow a report from the first message to a bank decision. For a short walkthrough, open the [system map](visual/00-full-system.svg), the [money trail](visual/04-follow-the-money.svg) and the [shared case](visual/08-who-sees-what.svg).

**[Open the complete 11-page PDF](visual/golden-hour.pdf)**  · [Image files](visual/) · [Architecture notes](../architecture.md)

| View | Diagram | Files |
| --- | --- | --- |
| 00 | [System overview](#00-full-system) | [SVG](visual/00-full-system.svg) · [PNG](visual/00-full-system.png) · [Mermaid](00-full-system.mmd) |
| 01 | [Event intake and duplicate handling](#01-event-intake) | [SVG](visual/01-event-intake.svg) · [PNG](visual/01-event-intake.png) · [Mermaid](01-event-intake.mmd) |
| 02 | [Message and PDF interpretation](#02-understand-message) | [SVG](visual/02-understand-message.svg) · [PNG](visual/02-understand-message.png) · [Mermaid](02-understand-message.mmd) |
| 03 | [Evidence and freeze decisions](#03-theft-decision) | [SVG](visual/03-theft-decision.svg) · [PNG](visual/03-theft-decision.png) · [Mermaid](03-theft-decision.mmd) |
| 04 | [An 85,000 taka transfer across three banks](#04-follow-the-money) | [SVG](visual/04-follow-the-money.svg) · [PNG](visual/04-follow-the-money.png) · [Mermaid](04-follow-the-money.mmd) |
| 05 | [Choosing the applicable bank rule](#05-bank-rules) | [SVG](visual/05-bank-rules.svg) · [PNG](visual/05-bank-rules.png) · [Mermaid](05-bank-rules.mmd) |
| 06 | [Timeouts and safe retries](#06-act-safely) | [SVG](visual/06-act-safely.svg) · [PNG](visual/06-act-safely.png) · [Mermaid](06-act-safely.mmd) |
| 07 | [Deciding whether to release funds](#07-release-request) | [SVG](visual/07-release-request.svg) · [PNG](visual/07-release-request.png) · [Mermaid](07-release-request.mmd) |
| 08 | [Who sees a shared case](#08-who-sees-what) | [SVG](visual/08-who-sees-what.svg) · [PNG](visual/08-who-sees-what.png) · [Mermaid](08-who-sees-what.mmd) |
| 09 | [PostgreSQL records and relationships](#09-database) | [SVG](visual/09-database.svg) · [PNG](visual/09-database.png) · [Mermaid](09-database.mmd) |
| 10 | [Deployment and recovery](#10-deployment) | [SVG](visual/10-deployment.svg) · [PNG](visual/10-deployment.png) · [Mermaid](10-deployment.mmd) |

<a id="00-full-system"></a>

## 00 · System overview

[![System overview](visual/00-full-system.svg)](visual/00-full-system.png)

<details>
<summary>Detailed Mermaid diagram</summary>

```mermaid
flowchart TB
  %% The whole system on one page. Each numbered block has its own diagram in this folder.

  subgraph CITY["BYTE CITY (Test Runner or Evaluator)"]
    direction LR
    CUST["Customers<br/>Bangla, Banglish, English, PDFs"]
    BANKS["Five banks<br/>BCB, DOEL, NEON, OHB, SKY"]
    CAPI["City API<br/>look up, act, close"]
    CUST --- BANKS --- CAPI
  end

  subgraph SVC["GOLDEN HOUR: one FastAPI process"]
    direction TB

    subgraph S1["1. Event intake"]
      EVT["POST /events<br/>check key, mask phones"]
      INBOX["Inbox worker<br/>skips duplicates, retries 3 times"]
      CATCH["Catch-up<br/>finds missed events"]
    end

    subgraph S2["2. Understand the message"]
      READ["Read message<br/>intent, amount, ids"]
      PDF["Read PDF<br/>scan or photo"]
      CHECK["Check the model's answer<br/>every id must be in the source"]
    end

    subgraph S3["3. Group into cases"]
      GROUP["Same payment: same case<br/>Same suspect: linked cases"]
    end

    subgraph S4["4. Investigate and decide"]
      FIND["Find the payment"]
      TRACE["Follow the money<br/>account by account"]
      SCORE["Scorecard<br/>for and against, with reasons"]
      BAND{"How sure?"}
    end

    subgraph S5["5. Find the bank's rule"]
      RULE["Rulebook<br/>City Notice 1"]
      NEED["What is missing?<br/>statement, GD copy, approval"]
    end

    subgraph S6["6. Act safely"]
      OUTBOX["Outbox worker<br/>same key on every retry"]
      UNKNOWN["No answer?<br/>ask the bank first"]
    end

    subgraph S7["7. Close and explain"]
      CLOSE["Outcome, message to caller,<br/>report to bank"]
      RECORD["Case record<br/>steps, reasons, doubts, LLM cost"]
    end

    subgraph S8["8. Portal API"]
      AUTH["Sign-in, sessions"]
      VIS["Who may see what<br/>masks other banks' data"]
    end
  end

  LLM["Language models<br/>Gemini, then fallback, then fixed rules"]
  LIB["Bank document library<br/>97 documents, read once"]
  DB[("Postgres<br/>the only memory")]
  ADMIN["Admin panel"]
  PORTAL["Bank portal"]

  CUST -- "message" --> EVT
  BANKS -- "results, rule changes" --> EVT
  EVT --> INBOX
  CATCH --> INBOX
  INBOX --> READ
  READ <--> LLM
  PDF <--> LLM
  READ --> CHECK
  PDF --> CHECK
  CHECK --> GROUP
  CHECK -- "question or thanks" --> CLOSE
  GROUP --> FIND --> TRACE --> SCORE --> BAND
  TRACE <-- "look-ups" --> CAPI
  BAND -- "high or middle" --> RULE
  BAND -- "low: not a theft" --> CLOSE
  LIB --> RULE
  RULE --> NEED
  NEED -- "ready" --> OUTBOX
  NEED -- "ask the caller" --> OUTBOX
  OUTBOX --> CAPI
  OUTBOX --> UNKNOWN --> OUTBOX
  OUTBOX -- "all done" --> CLOSE
  CLOSE --> CAPI
  CLOSE --> RECORD
  EVT --> DB
  RECORD --> DB
  OUTBOX --> DB
  DB --> VIS
  AUTH --> VIS
  VIS --> ADMIN
  VIS --> PORTAL
  PORTAL -- "notices, corrections" --> DB

  classDef city fill:#1f2a44,stroke:#1f2a44,color:#ffffff
  classDef ai fill:#fde9c8,stroke:#b7791f,color:#3b2a06
  classDef code fill:#e3edf7,stroke:#3b6ea5,color:#10263d
  classDef store fill:#e2f1e7,stroke:#2f7d4f,color:#0f2e1c
  classDef ui fill:#f1e6f4,stroke:#7a4b8a,color:#2f1738
  class CUST,BANKS,CAPI city
  class READ,PDF,LLM ai
  class EVT,INBOX,CATCH,CHECK,GROUP,FIND,TRACE,SCORE,BAND,RULE,NEED,OUTBOX,UNKNOWN,CLOSE,AUTH,VIS code
  class DB,LIB,RECORD store
  class ADMIN,PORTAL ui
```

</details>


<a id="01-event-intake"></a>

## 01 · Event intake and duplicate handling

[![Event intake and duplicate handling](visual/01-event-intake.svg)](visual/01-event-intake.png)

<details>
<summary>Detailed Mermaid diagram</summary>

```mermaid
sequenceDiagram
  autonumber
  participant C as Byte City
  participant E as POST /events
  participant DB as Postgres inbox
  participant W as Inbox worker
  participant H as Case workflow

  C->>E: event (run id, number n)
  E->>E: check the key, mask phone numbers
  E->>DB: store it
  alt same number, same content
    DB-->>E: already there, ignore
  else same number, different content
    DB-->>E: the city reused the name R-1: start a new run of our own
  else new
    DB-->>E: stored
    E->>W: wake up
  end
  E-->>C: 200 at once (the city waits only 5 seconds)
  W->>H: handle the event
  alt it fails
    W->>W: try again, at most 3 times (10 times for BANK_JOINED,<br/>because the clock starts only when every bank is connected),<br/>then mark FAILED for the admin
  else a result whose action we don't know yet
    W->>DB: back to PENDING. Waiting up to 10 city minutes<br/>is not counted as a failed try
  else it works
    W->>DB: mark DONE
  end
  Note over W,DB: After a restart: unfinished events run again,<br/>missed events are fetched from the city's inbox.
```

</details>


<a id="02-understand-message"></a>

## 02 · Message and PDF interpretation

[![Message and PDF interpretation](visual/02-understand-message.svg)](visual/02-understand-message.png)

<details>
<summary>Detailed Mermaid diagram</summary>

```mermaid
flowchart LR
  MSG["Message in any script"] --> MODEL["Model reads it<br/>fixed answer form, no tools"]
  FILE["PDF: scan or photo"] --> MODEL
  MODEL --> SAFE{"Code checks:<br/>is every id and amount<br/>really in the source?"}
  SAFE -- "yes" --> KIND{"What does the<br/>caller want?"}
  SAFE -- "no" --> DROP["Drop it and note a warning"] --> KIND
  MODEL -. "model down or limited" .-> NEXT["Next model"] -.-> FIXED["Fixed rules<br/>lower certainty"] --> KIND
  KIND -- "stolen money, or a quarrel" --> T["Theft workflow"]
  KIND -- "wants frozen money back" --> R["Release workflow"]
  KIND -- "asks about someone else's account" --> I["Identity check"]
  KIND -- "question" --> Q["Answer from documents<br/>and today's notices"]
  KIND -- "thanks or spam" --> P["Polite fixed reply"]

  classDef ai fill:#fde9c8,stroke:#b7791f,color:#3b2a06
  classDef code fill:#e3edf7,stroke:#3b6ea5,color:#10263d
  class MODEL,NEXT ai
  class SAFE,DROP,KIND,FIXED,T,R,I,Q,P code
```

</details>


<a id="03-theft-decision"></a>

## 03 · Evidence and freeze decisions

[![Evidence and freeze decisions](visual/03-theft-decision.svg)](visual/03-theft-decision.png)

<details>
<summary>Detailed Mermaid diagram</summary>

```mermaid
flowchart TB
  A["Theft report"] --> B{"Which payment?"}
  B -- "named, or only one fits" --> C["Take it, and look for other payments<br/>of the same theft within minutes"]
  B -- "unclear" --> ASK["Ask for the transaction id"] --> B
  C --> D["Follow the money, hop by hop"]
  D --> E["Score each account"]
  E --> F["Speaks for theft<br/>first payment ever, unusual amount,<br/>passed on within the hour,<br/>several new payers, other victims"]
  E --> G["Speaks against theft<br/>paid before, honest shop,<br/>genuine agent, regular payment"]
  F --> S["Points add up, each with a reason"]
  G --> S
  S --> Q{"Sounds like a quarrel over goods,<br/>and no account is a clear suspect?"}
  Q -- "yes" --> Q2["Freeze nobody. Ask how it happened.<br/>No sign of a theft comes: reject"]
  Q -- "no" --> H{"Band"}
  H -- "HIGH, from 65" --> I["Freeze the stolen amount only"]
  H -- "MIDDLE, from 35: not sure" --> J["Freeze now, because it can be undone,<br/>ask how it happened, check again"]
  H -- "up to 12 points below" --> HEAR["Ask how it happened first.<br/>It may be a trick we have no sign for"]
  H -- "LOW" --> K["No freeze. Explain why"]
  HEAR --> L
  J --> L{"New evidence"}
  L -- "supports theft" --> I
  L -- "speaks against it" --> M["Lift our own freeze"]
  OP["Model compares story and records:<br/>15 points at most. It makes a theft a quarrel<br/>only if the caller said so too"] --> L
  I --> N["Watch the account.<br/>If money moves on, follow it"] --> D
  I --> SAFE["Tell the owner at once that the money is safe.<br/>The case stays open until 3 minutes before the end,<br/>because a bank can still change its rule"]
  RB["Message read by key words, no model had time:<br/>act now, read it again every 2 minutes, 5 times"] --> D

  classDef yes fill:#fbe3e0,stroke:#b23b2e,color:#3d100b
  classDef no fill:#e2f1e7,stroke:#2f7d4f,color:#0f2e1c
  classDef ai fill:#fde9c8,stroke:#b7791f,color:#3b2a06
  class F,I,J yes
  class G,K,M,Q2,SAFE no
  class OP,RB ai
```

</details>


<a id="04-follow-the-money"></a>

## 04 · An 85,000 taka transfer across three banks

[![An 85,000 taka transfer across three banks](visual/04-follow-the-money.svg)](visual/04-follow-the-money.png)

<details>
<summary>Detailed Mermaid diagram</summary>

```mermaid
flowchart LR
  %% An invented example. Amounts are whole Taka.
  V["Victim<br/>BCB<br/>lost 85,000"] -- "85,000" --> A["Account A<br/>BCB, score HIGH"]
  A -- "50,000" --> B["Account B<br/>NEON, score HIGH"]
  A -- "33,000" --> C["Account C<br/>DOEL, score HIGH"]
  A -. "2,000 stays behind" .-> AF["Frozen 2,000"]
  B --> BF["Frozen 50,000<br/>temporary, until the GD copy arrives"]
  C -- "20,000" --> CASH["Cash<br/>gone"]
  C --> CF["Frozen 13,000"]
  A -- "150 at a grocery" --> S["Honest shop<br/>trail ends, never frozen"]

  classDef frozen fill:#dcebfa,stroke:#2b6cb0,color:#0f2a47
  classDef lost fill:#fbe3e0,stroke:#b23b2e,color:#3d100b
  classDef ok fill:#e2f1e7,stroke:#2f7d4f,color:#0f2e1c
  class AF,BF,CF frozen
  class CASH lost
  class S ok
```

</details>


<a id="05-bank-rules"></a>

## 05 · Choosing the applicable bank rule

[![Choosing the applicable bank rule](visual/05-bank-rules.svg)](visual/05-bank-rules.png)

<details>
<summary>Detailed Mermaid diagram</summary>

```mermaid
flowchart TB
  D["Bank documents<br/>text and PDF, English and Bangla"] --> X["Model turns each into a structured rule, once"]
  X --> Q{"Is every quote<br/>word for word<br/>in the document?"}
  Q -- "no" --> N["Not used"]
  Q -- "yes" --> R["Rule library"]
  R --> F1{"Issued by one of the five banks<br/>or the City Banking Office?"}
  F1 -- "no: an invented authority" --> OUT["Set aside, with the reason"]
  F1 -- "yes" --> F2{"In force today,<br/>not replaced or withdrawn?"}
  F2 -- "no" --> OUT
  F2 -- "yes" --> F3["Circular beats manual,<br/>the later date wins"]
  F3 --> P["Plan the request"]
  P --> P1["BCB: one request per account,<br/>approval above 100,000"]
  P --> P2["DOEL: at most 50,000 in one request"]
  P --> P3["NEON: police report above 25,000,<br/>until then a temporary freeze"]
  P --> P4["OHB: account check,<br/>NIGHT channel from 23:30 to 06:00"]
  P --> P5["SKY: trace and statement,<br/>shows only basic facts"]
  CH["RULE_CHANGE during a run"] --> CHM["Model reads the new text at once"]
  CHM -- "every quote found" --> R
  CHM -- "no model has time" --> PAT["Fixed patterns read it.<br/>Marked uncertain in the case record"] --> R
  CH --> RE["Freezes under review:<br/>confirm again under the new rule"]
  P --> API{"Does the bank do<br/>what its paper says?"}
  API -- "refuses: wants more proof" --> MORE["Believe the bank.<br/>Get the proof, never repeat the same request"]
  API -- "paper says 30 minutes,<br/>the freeze ended after 20" --> LEARN["Believe the bank. Store the real time.<br/>Every temporary freeze is renewed<br/>after 30 percent of its life"]

  classDef ai fill:#fde9c8,stroke:#b7791f,color:#3b2a06
  class X,CHM ai
```

</details>


<a id="06-act-safely"></a>

## 06 · Timeouts and safe retries

[![Timeouts and safe retries](visual/06-act-safely.svg)](visual/06-act-safely.png)

<details>
<summary>Detailed Mermaid diagram</summary>

```mermaid
stateDiagram-v2
  direction LR
  [*] --> QUEUED: decision and action<br/>saved together
  QUEUED --> SENDING: mark saved<br/>before it leaves
  SENDING --> STARTED: the city took it
  SENDING --> QUEUED: 503, bank is down<br/>wait and repeat
  SENDING --> UNKNOWN: 504, silence, or we crashed<br/>it may have worked
  SENDING --> FAILED: refused for good
  UNKNOWN --> STARTED: 1. cheapest. The city's own file<br/>of the case shows exactly one<br/>action we don't know
  UNKNOWN --> STARTED: 2. not a freeze<br/>same key again is harmless
  UNKNOWN --> CHECKING: 3. a freeze<br/>ask the bank for its list
  CHECKING --> DONE: found there, adopt it
  CHECKING --> QUEUED: not there<br/>only now send it again
  UNKNOWN --> FAILED: the case or the run<br/>is over by now
  STARTED --> DONE: result event arrives,<br/>or we fetch a late one
  DONE --> [*]
  FAILED --> [*]
  note right of SENDING
    SENDING is a mark on the QUEUED row.
    CHECKING is an UNKNOWN freeze that waits for a list.
  end note
```

</details>


<a id="07-release-request"></a>

## 07 · Deciding whether to release funds

[![Deciding whether to release funds](visual/07-release-request.svg)](visual/07-release-request.png)

<details>
<summary>Detailed Mermaid diagram</summary>

```mermaid
flowchart TB
  A["'Give my frozen money back'"] --> B{"Is it the<br/>caller's own account?"}
  B -- "no" --> C["Full identity check: one-time code<br/>and recent activity.<br/>A SIM changed in the last 72 hours<br/>makes the code worthless"]
  C -- "fails" --> Z["Share nothing"]
  B -- "yes" --> D["Find the payment that is frozen"]
  D --> E["Ask where the money came from"]
  E --> W["Compare the memo with the caller's own words,<br/>not only with the model's label"]
  W --> F{"Points for and against.<br/>30 would lift the freeze"}
  F -- "regular payer +40, steady trade +45,<br/>usual amount +10, memo fits +10" --> R{"Does the bank's own<br/>release rule have all it wants?"}
  F -- "payer reported a theft -25,<br/>strong signs of theft -50" --> H["Freeze stays, say what would help"]
  F -- "only a first payment,<br/>nothing proves it" --> P["Ask for a paper, once"]
  P -- "invoice, contract or payslip with<br/>this exact amount: +50" --> R
  P -- "other amount: -30.<br/>A transfer receipt, which a thief<br/>has too: nothing" --> H
  R -- "something is missing" --> E2["Ask for it"] --> R
  R -- "yes" --> G["Lift the freeze and tell the owner"]

  classDef no fill:#fbe3e0,stroke:#b23b2e,color:#3d100b
  classDef ok fill:#e2f1e7,stroke:#2f7d4f,color:#0f2e1c
  class Z,H no
  class G ok
```

</details>


<a id="08-who-sees-what"></a>

## 08 · Who sees a shared case

[![Who sees a shared case](visual/08-who-sees-what.svg)](visual/08-who-sees-what.png)

<details>
<summary>Detailed Mermaid diagram</summary>

```mermaid
flowchart LR
  U["Officer signs in"] --> S{"Session valid?<br/>checked on every request"}
  S -- "pending or suspended" --> X["Nothing but a waiting page"]
  S -- "active" --> C{"Does the case<br/>concern this bank?"}
  C -- "no" --> N["404, as if it did not exist"]
  C -- "yes" --> V["Own accounts, own customers,<br/>every step and reason"]
  C -- "yes" --> M["Other bank's side: amount, time<br/>and bank, account masked,<br/>no names, no message text"]
  A["Admin"] --> AA["All banks, failures and LLM cost,<br/>customer names hidden"]
  NB["A suspended bank"] -. "the AI still handles its cases" .-> AI["Case workflow"]
```

</details>


<a id="09-database"></a>

## 09 · PostgreSQL records and relationships

[![PostgreSQL records and relationships](visual/09-database.svg)](visual/09-database.png)

<details>
<summary>Detailed Mermaid diagram</summary>

```mermaid
erDiagram
  RUN ||--o{ INBOX_EVENT : receives
  RUN ||--o{ CASE : has
  RUN ||--o{ MESSAGE : has
  CASE ||--o{ MESSAGE : groups
  CASE ||--o{ CASE_STEP : "records, in order"
  CASE ||--o{ EVIDENCE : holds
  CASE ||--o{ CASE_ACCOUNT : "judges, with reasons"
  CASE ||--o{ MONEY_HOP : traces
  CASE ||--o{ FREEZE : places
  CASE ||--o{ OUTBOX_ACTION : asks
  CASE ||--o{ LLM_CALL : costs
  CASE ||--o{ CASE_LINK : "linked by a suspect"
  CASE ||--o{ CASE_BANK : "visible to"
  CASE ||--o{ CORRECTION : "corrected by officers"
  BANK_TENANT ||--o{ USER : employs
  USER ||--o{ USER_SESSION : "signed in"
  USER ||--o{ NOTICE : writes
  BANK_TENANT ||--o{ NOTICE : publishes
  RUN |o--o{ BANK_DOCUMENT : "changes in this run only"
```

</details>


<a id="10-deployment"></a>

## 10 · Deployment and recovery

[![Deployment and recovery](visual/10-deployment.svg)](visual/10-deployment.png)

<details>
<summary>Detailed Mermaid diagram</summary>

```mermaid
flowchart LR
  DEV["Our laptop<br/>Test Runner in Docker"] -- "git push" --> GH["GitHub monorepo"]
  GH --> RW
  subgraph RW["Railway"]
    MIG["Start: alembic upgrade head<br/>brings the tables up to date"]
    APP["Exactly one container (numReplicas = 1)<br/>FastAPI + React build + worker loops<br/>restarts by itself"]
    PG[("Postgres<br/>survives restarts")]
    MIG --> APP
    MIG --> PG
    APP <--> PG
  end
  EVAL["Byte City Evaluator"] <-- "events and API calls" --> APP
  JUDGE["Judges and officers"] -- "HTTPS" --> APP
  APP --> GEM["Gemini API<br/>two models"]
  APP -. "only when both are busy,<br/>text only" .-> GROQ["Groq API<br/>optional"]
```

</details>

## Updating the diagrams

The `.mmd` files describe the detailed flows. The page layouts and examples are maintained separately in [visuals.py](visuals.py). Update both when a flow changes. Use Python 3.10 or newer and run these commands from the repository root. The drawing libraries are for documentation only.

```sh
python -m pip install reportlab PyMuPDF
python docs/diagrams/visuals.py
python docs/diagrams/build.py
```
