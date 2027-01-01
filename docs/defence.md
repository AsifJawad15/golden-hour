# Questions judges may ask

Short, honest answers, each with the place to show. Every team member should read this once.

**Why not let an AI agent do everything?**
Money needs decisions we can repeat and explain. The model reads language, which it does well. Code
checks facts and acts. Show: a case's scored reasons, then `domain/signals.py`.

**Then what is the AI for?**
Nobody can write rules for how frightened people write at night in three scripts. The model turns
that into facts, reads scanned papers, turns bank documents into rules, weighs a doubtful story and
answers questions.

**How do you know an account is a thief's?**
We don't know, we weigh. No single sign is enough. The strongest are a first payment ever, money that
leaves within the hour and several victims at once. Paying the same shop before speaks against it.

**What if you are wrong?**
We freeze only the stolen amount, never an account. We look again at every new fact and lift our own
freeze. An officer can correct a decision, and later similar cases show that correction.

**Why freeze when you are not sure?**
City Notice 2 says it: waiting can lose the money, and a freeze can be undone. The record says "not
sure" in those cases.

**A bank didn't answer. Did the freeze work?**
We don't guess. The action is *unknown*. We send the same key again, and ask the bank for its list
before a second freeze. Show: `workers/outbox.py`, the text at the top.

**What if you are restarted now?**
Try it. Events and actions are in Postgres, and the city's inbox fills any gap.

**Why did you ignore the emergency directive?**
Its issuer isn't one of the five banks or the City Banking Office. City Notice 1 gives it no force.

**Why does a case stay open after the money is frozen?**
A bank can change its rule and put the freeze under review. Only an open case can confirm it again.
We learned it in a test run: we had closed after 15 minutes and lost 22,000 Tk. The caller is told
at once that the money is safe.

**What does it cost?**
Each case shows one number: the list price of its model calls. Clear cases need two calls, doubtful
ones three. We use free keys today, so it is an estimate.

**What would you improve first?**
Learn the points from officers' corrections once there are enough of them, add a second factor for
officers, and run two processes with leases.
