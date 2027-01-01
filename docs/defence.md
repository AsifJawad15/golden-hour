# Questions judges may ask

Short, honest answers, each with the place to show. Every team member should read this once.

**Why not let an AI agent do everything?**
Money needs decisions we can repeat and explain. The model reads language, which it does well. Code
checks facts and acts. Show: a case's scored reasons, then `domain/signals.py`.

**Then what is the AI for?**
Nobody can write rules for how frightened people write at night in three scripts. The model turns
that into facts, reads scanned papers, turns bank documents into rules, weighs a doubtful story and
answers questions.

**Is it only hard-coded for the practice cases?**
No. No person, account or problem is named in the code, and a test fails if one is. What is fixed is
the method: facts from the bank's records, points for and against, and the rule that is in force
tonight. Three things handle what nobody planned for. The model reads any wording, and we examined
it live with 24 situations that are in no practice problem, such as a romance scam, a fake job, a
SIM swap or a slip of the finger: 24 of 24 right. New bank rules are read from their text, each with
a quote that code finds in the document. And an account that is almost suspicious is described to
the model before we refuse. Show: `backend/scripts/check_unseen.py`.

**Why 35 and 65 points?**
We set them by hand from the practice nights. They are not percentages. From 35 we hold the money
for now and ask for proof, from 65 we treat the account as a suspect's. A bank's own conditions
always come on top.

**What if the model is wrong?**
Its opinion is worth 15 points at most, so it can tip a doubtful account but never a clear one. It
can't name an account, an amount or a document that isn't in the records. It can't turn a theft into
a quarrel over goods alone: the caller must have said so too.

**What if the model is down?**
Two Gemini models, then Groq if a key is set, then key words. A reading by key words has low
certainty, so a late parcel freezes nobody, and the message is read again when a model has time.

**How accurate is it?**
We don't know a percentage, because nobody gave us labelled cases. We know which situations we
tested and what it did in each.

**Do you do everything exactly once?**
No, and nobody can promise that. Every freeze is stored before it is sent and carries a key, so
repeating it is harmless. A reply to a customer can arrive twice if we stop at the wrong moment.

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
Each case shows one number: the list price of its model calls. Most cases need two to
five calls. We use free keys today, so it is an estimate.

**Stolen and honest money are mixed in one account. Which money moved on?**
What came in first goes out first. It is a fair rule, not a fact: nobody can tell one Taka from
another, and a real mix can be divided differently. Small ordinary spending counts as the owner's
own. When several sources merge, we count the shorter way back to the victim. We never freeze more
than was stolen, and every account is judged on its own. Show: the text at the top of
`domain/tracing.py`.

**What if the thief scatters the money over many accounts?**
We follow every piece, up to ten steps, and ask for the largest first. Each piece may look harmless,
so we look at the sender as well: four or more new payees within the hour show what is going on.
What is below 500 Tk in one account we leave, because a freeze would harm more than it saves. Cash
is gone, and a bank that hides the receiver ends the trail. The record says so.

**Does the system rest on Friday and Saturday?**
No. Freezes work the same every day, as the banks' manuals say. Branches do close, and on holidays
too, so for questions about opening the code works out the weekday and the bank's own documents and
notices say whether that day is a working day.

**Can two weak cases convince each other?**
No. Another case counts as proof only if it suspects the account without the help of other victims.

**Can a thief send a paper to get the money back?**
A transfer receipt counts for nothing, because it only shows that the money came. An invoice, a
contract or a payslip with the exact amount helps, but not against a victim's report or strong signs
of theft. We can't check whether a paper is genuine, and the record says what it rests on.

**Where are the limits of this design?**
- One process. The railway.json file pins it to one replica, because a second one would take over the
  first one's events. Two would need leases on the tables. Deploy only between runs.
- A look at a case keeps its database connection while a model thinks. With 8 events at once the pool
  of 40 is enough, and `/api/admin/health` shows how many are busy. For more, the calls would move out.
- To find out whether a payment already belongs to a case, we read all theft cases of the run. That
  is fine for hundreds. For more it needs an index on the payments in the case state.

**What would you improve first?**
Learn the points from officers' corrections once there are enough of them, add a second factor for
officers, and run two processes with leases.
