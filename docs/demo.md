# Showing it to judges

Four minutes to present, four for questions. About five minutes before our turn an organizer starts a
problem, so cases are already there and more keep coming. Everything below is the live system.

| Time | Say | Show |
|---|---|---|
| 0:00 | A customer loses money, and within the hour it is cash at another bank. No bank can see the whole way. We can. | Bank portal, overview as BCB |
| 0:30 | This case was handled without a click. Here is what was stolen, what is frozen and what we were not sure about. | The newest theft case, top of the page |
| 1:00 | This is the way the money went, bank by bank. The shop at the end is honest, so the trail stops there. | The money map |
| 1:30 | Every account has reasons for and against. An officer can argue with each one. | Accounts, then the scored reasons |
| 2:00 | The bank's rule, and the documents we set aside, with the reason. | A rule step in the timeline |
| 2:20 | Here somebody "was robbed", but had paid the same shop before. We froze nothing. | A rejected case |
| 2:40 | Another bank sees the same case, but not the other bank's customer. | The same case, signed in as NEON |
| 3:00 | A bank didn't answer. We don't guess, we ask it before sending a freeze twice. | Admin panel, failures, or the diagram "Acting when a bank may not answer" |
| 3:25 | What it cost, per case. | Admin panel, LLM cost |
| 3:40 | We chose reasons over a black box. Next we would learn the points from officers' corrections. | The full diagram |

## If something goes wrong
- **The service is restarted by a judge:** let them. Reload the page and show that the case continues.
- **The model is limited:** the record says "read by fixed rules". Show that step, it is a feature.
- **The network is slow:** the diagrams are in the repository and work offline.

## How a judge can check the optional tasks
| Task | Where |
|---|---|
| Linked cases | A theft case, "Linked cases". Two victims whose money reached one account |
| Money map | Any theft case in the bank portal |
| Officer corrections | A case, "This was wrong", choose the account and say why. A later similar case lists it under "Corrections used" |
| Private logs | Search the Railway logs for a phone number. There is none |
