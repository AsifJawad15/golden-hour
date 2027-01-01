# What happens when something goes wrong

| What goes wrong | What the service does | Where | Proven by |
|---|---|---|---|
| The same event arrives twice | The run and event number are unique. The second one is ignored and answered 200 | `workers/inbox_store.py` | `tests/recovery/test_inbox_store.py` |
| `R-1` comes again with other content | It is a new run. We give every run our own id | `workers/inbox_store.py` | `tests/recovery/test_inbox_store.py` |
| An event is missing | A gap in the numbers is noticed and filled from the city's inbox | `workers/catch_up.py` | `tests/recovery/test_restart.py` |
| A bank is down (503) | Nothing happened there, so we wait and send the same request again | `workers/outbox.py` | `tests/recovery/test_outbox.py` |
| A bank doesn't answer (504, silence) | The action is *unknown*. Same key again. For a freeze we first ask which requests the bank has | `workers/outbox.py` | `tests/recovery/test_outbox.py` |
| A bank refuses a freeze | Each reason has its own next step: ask for proof, read the rules again, follow the money again, or stop | `domain/rulebook.py` | `tests/unit/test_rulebook.py` |
| We are stopped in the middle of a run | Half-done work is rolled back. Unfinished events and actions run again | `workers/supervisor.py` | `tests/recovery/test_restart.py` |
| The database is away for a moment | `/events` answers 500, so the city sends the event again | `api/events.py` | `tests/integration/test_reliability_events.py` |
| The model is slow, limited or down | The next model, then fixed rules with lower certainty. The record says who read the message | `infrastructure/llm/router.py` | `tests/unit/test_llm_*.py` |
| The model invents an id or an amount | Code drops everything that isn't in the source text | `infrastructure/llm/checks.py` | `tests/unit/test_llm_*.py` |
| A message was read by key words, because no model had time | We wait a little for a model. A clear theft starts at once and is read again later | `application/intake.py`, `theft_case.py` | `tests/integration/test_workflow.py` |
| A model is slow while it compares two reports | Other messages go on: the run's lock is free while the model thinks | `application/intake.py` | `tests/integration/test_workflow.py` |
| The model says "no theft" and is wrong | Its opinion costs 15 points at most. A quarrel needs the caller's own words as well | `application/theft_case.py` | `tests/integration/test_workflow.py` |
| A police report is incomplete or about another payment | It is kept but proves nothing. The freeze stays temporary and the record says why | `application/results.py` | `tests/integration/test_workflow.py` |
| A PDF has a typed cover page and a scanned page | The whole file goes to a model that can see it. Without one, the typed page still counts | `infrastructure/llm/pdf.py` | `tests/unit/test_pdf.py` |
| Stolen money is cut into many small pieces | The pieces are judged together, and each account that holds 500 Tk or more is frozen | `domain/signals.py` | `tests/integration/test_workflow.py` |
| A message contains orders for the system | The text is data and the model has no tools. A warning is noted | `infrastructure/llm/prompts.py` | `tests/unit/test_llm_*.py` |
| A rule changes in the middle of the night | The new document counts for this run. Freezes under review are confirmed again, because cases with frozen money stay open | `application/rule_change.py` | `tests/integration/test_workflow.py`, Test Runner `D12` |
| We froze an honest person's money | New evidence is weighed on every look, and we lift our own freeze. If the bank refuses, the report says that an officer must do it | `application/freezing.py` | `tests/integration/test_workflow.py` |
| A temporary freeze ends sooner than the bank's paper says | We renew early, learn the real time and say so in the record | `application/freezing.py` | `tests/integration/test_workflow.py` |
| A bank's real limits differ from its paper, and we are restarted | What we learned is stored with the run | `application/handler.py` | `tests/integration/test_workflow.py` |
| One bank doesn't answer, and the money is already at the next bank | Only the unclear account waits. The next one is frozen at once | `application/freezing.py` | `tests/integration/test_workflow.py` |
| Money leaves while the bank decides | Only stolen money that a freeze really holds counts as saved | `application/closing.py` | `tests/integration/test_workflow.py` |
| The night ends with a case open | In the last three minutes every case is closed with what is really known. The next look is never planned past that moment | `application/theft_case.py` | Test Runner runs |

## What we can't promise

- **Exactly one delivery.** Nobody can. We make every effect safe to repeat instead.
- **A reply is sent once.** If we stop between sending a reply and saving it, the customer gets it twice.
- **Two processes at once.** One process runs the loops. A second one would need leases on the tables.
