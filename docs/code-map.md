# Code map

Find the code behind a question. Everything is searchable by the word in the first column.

| Question a judge may ask | File | Look for |
|---|---|---|
| How do you take an event in five seconds? | `backend/app/api/events.py`, `workers/inbox_store.py` | `receive_event`, `store` |
| What if an event comes twice, or `R-1` comes again? | `workers/inbox_store.py` | `payload_hash` |
| What if a bank doesn't answer? | `workers/outbox.py` | `UNKNOWN`, `_check_with_bank` |
| What if you are restarted? | `workers/catch_up.py`, `workers/outbox.py` | `recover` |
| How is a message understood? | `infrastructure/llm/reader.py`, `prompts.py` | `read_message` |
| What stops a caller from giving orders to the model? | `infrastructure/llm/prompts.py`, `checks.py` | `INSTRUCTION_IN_TEXT` |
| How do you group messages into cases? | `application/intake.py`, `domain/grouping.py` | `place_report`, `_same_story` |
| What if two reports share no name or id? | `application/intake.py`, `infrastructure/llm/reader.py` | `_same_matter` |
| What about tricks you have no sign for? | `domain/behaviour.py`, `application/theft_case.py` | `describe_behaviour`, `_hear_the_caller` |
| When is it a quarrel and not a theft? | `application/theft_case.py`, `domain/report_check.py` | `_may_be_a_quarrel`, `quarrel_confirmed` |
| When does a police report count? | `application/results.py` | `_fits_records` |
| How do you find the payment? | `domain/report_check.py` | `find_disputed_transfer` |
| How do you follow the money? | `domain/tracing.py` | `trace_all` |
| Why was this account suspected? | `domain/signals.py` | `POINTS`, `assess_account` |
| How are honest shops protected? | `domain/signals.py` | `HONEST` |
| Which bank rule applies, and why not the other? | `domain/rulebook.py` | `resolve_rulebook`, `set_aside` |
| How are limits, night hours and approvals handled? | `domain/rulebook.py` | `plan_freeze` |
| What happens in a theft case, in order? | `application/theft_case.py` | `look` |
| How is a freeze asked for, kept and renewed? | `application/freezing.py` | `Freezer` |
| How do you undo a wrong freeze? | `application/freezing.py` | `lift_mistakes` |
| When is a case RECOVERED, PARTIAL or LOST? | `application/closing.py` | `secured`, `theft_outcome` |
| How are officers' corrections used? | `domain/signals.py`, `application/record.py` | `PAST_CORRECTION` |
| How do you judge a release request? | `application/release_case.py`, `domain/release.py` | `assess_release` |
| What may a caller be told? | `domain/access.py`, `application/wording.py` | `may_discuss` |
| What if a rule changes in the middle of a run? | `application/rule_change.py` | `take_in_rule_change` |
| Who can see what in the portal? | `api/visibility.py` | `mask` |
| How does suspending work at once? | `api/dependencies.py` | `user_sessions` |
| What did the AI cost? | `infrastructure/llm/pricing.py`, `recorder.py` | `cost_usd` |
| Where are phone numbers removed? | `observability/redaction.py` | `mask_phones` |
| What does the database look like? | `infrastructure/db/tables.py` | class names |

All backend paths start at `backend/app/`.
