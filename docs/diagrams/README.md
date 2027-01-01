# Diagrams

Start with the whole system, then open the part you want to understand.

## The whole system

Everything on one page. The numbers 1 to 8 match the diagrams below. Orange is work done by a language model, blue is plain code, green is stored data.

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

## 1. Taking an event in

We store first and answer at once. The same event twice does nothing, and a restart loses nothing.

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
    W->>W: try again, at most 3 times, then mark FAILED for the admin
  else it works
    W->>DB: mark DONE
  end
  Note over W,DB: After a restart: unfinished events run again,<br/>missed events are fetched from the city's inbox.
```

## 2. Understanding a message

The model only reads. Code checks that every id and amount really stands in the message.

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

## 3 and 4. Deciding about a theft

Evidence for and against adds up. When unsure we freeze first, because a freeze can be undone and lost money can't.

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
  S --> H{"Band"}
  H -- "HIGH" --> I["Freeze the stolen amount only"]
  H -- "MIDDLE: not sure" --> J["Freeze now, because it can be undone,<br/>ask how it happened, check again"]
  H -- "LOW" --> K["No freeze. Explain why"]
  J --> L{"New evidence"}
  L -- "supports theft" --> I
  L -- "speaks against it" --> M["Lift our own freeze"]
  I --> N["Watch the account.<br/>If money moves on, follow it"] --> D

  classDef yes fill:#fbe3e0,stroke:#b23b2e,color:#3d100b
  classDef no fill:#e2f1e7,stroke:#2f7d4f,color:#0f2e1c
  class F,I,J yes
  class G,K,M no
```

## 4. Following the money: an example

Only stolen money is frozen, never a whole account. At an honest shop the trail ends.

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

## 5. Finding the right bank rule

Old, replaced and invented documents are set aside, each with a reason.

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
  P --> P3["NEON: police report above 25,000,<br/>else a 30-minute temporary freeze"]
  P --> P4["OHB: account check,<br/>NIGHT channel from 23:30 to 06:00"]
  P --> P5["SKY: trace and statement,<br/>shows only basic facts"]
  CH["RULE_CHANGE during a run"] --> R
  CH --> RE["Freezes under review:<br/>confirm again under the new rule"]

  classDef ai fill:#fde9c8,stroke:#b7791f,color:#3b2a06
  class X ai
```

## 6. Acting when a bank may not answer

No answer is neither yes nor no. We ask the bank before sending a freeze twice.

```mermaid
stateDiagram-v2
  direction LR
  [*] --> QUEUED: decision and action<br/>saved together
  QUEUED --> STARTED: the city took it
  QUEUED --> QUEUED: 503, bank is down<br/>wait and repeat
  QUEUED --> UNKNOWN: 504 or silence<br/>it may have worked
  UNKNOWN --> STARTED: same key again<br/>bank knows the first request
  UNKNOWN --> CHECKING: freeze only<br/>ask the bank for its list
  CHECKING --> DONE: found there, adopt it
  CHECKING --> QUEUED: not there<br/>safe to send again
  STARTED --> DONE: result event arrives
  QUEUED --> FAILED: refused for good
  DONE --> [*]
  FAILED --> [*]
```

## Giving frozen money back

Owning the account is not enough. The records must support the story.

```mermaid
flowchart TB
  A["'Give my frozen money back'"] --> B{"Is it the<br/>caller's own account?"}
  B -- "no" --> C["Full identity check: one-time code<br/>and recent activity.<br/>A SIM changed in the last 72 hours<br/>makes the code worthless"]
  C -- "fails" --> Z["Share nothing"]
  B -- "yes" --> D["Find the payment that is frozen"]
  D --> E["Ask where the money came from"]
  E --> F{"Do the bank records<br/>support the story?"}
  F -- "same payer as in earlier months,<br/>fits salary, tuition or sales" --> G["Lift the freeze, say sorry"]
  F -- "never paid before,<br/>wrong employer, signs of theft" --> H["Freeze stays, say what would help"]

  classDef no fill:#fbe3e0,stroke:#b23b2e,color:#3d100b
  classDef ok fill:#e2f1e7,stroke:#2f7d4f,color:#0f2e1c
  class Z,H no
  class G ok
```

## 8. Who sees what

Checked on the server at every request, so suspending a bank works at once.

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

## What we store

Postgres is the only memory. Everything needed to explain a case is here.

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

## Where it runs

One container and one database.

```mermaid
flowchart LR
  DEV["Our laptop<br/>Test Runner in Docker"] -- "git push" --> GH["GitHub monorepo"]
  GH --> RW
  subgraph RW["Railway"]
    APP["One container<br/>FastAPI + React build<br/>restarts by itself"]
    PG[("Postgres<br/>survives restarts")]
    APP <--> PG
  end
  EVAL["Byte City Evaluator"] <-- "events and API calls" --> APP
  JUDGE["Judges and officers"] -- "HTTPS" --> APP
  APP --> GEM["Gemini API"]
```
