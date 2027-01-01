# Decisions

Each one: what we chose, what we rejected, and what would change our mind.

### 1. The model reads, code decides and acts
**Chosen:** the model turns a message or a PDF into fields, gives a capped opinion on a story, and
answers questions. Plain code checks facts, scores accounts, picks the rule and sends requests.
**Rejected:** an agent with a `freeze` tool. A caller's text could steer it, its choices can't be
replayed, and every step costs money and seconds.
**Limit:** a fraud pattern that no signal describes is missed until we add one.
**Would change our mind:** labelled cases showing the scorecard loses to a model on the same data.

### 2. A scorecard with named reasons, not a trained model
**Chosen:** points for and against, all in one table, three bands.
**Rejected:** machine learning. There are no labels, and an officer can't argue with a probability.
**Limit:** the points are our judgement, tuned on practice cases. We report outcomes, not accuracy.

### 3. When unsure, freeze first and keep checking
**Chosen:** in the middle band we freeze the traced amount, ask the caller, and lift the freeze
ourselves when the evidence turns. City Notice 2 asks for light checking before a freeze because
waiting can lose the money and a freeze can be undone.
**Rejected:** waiting for proof (the money leaves within the hour), and freezing whole accounts.
**Limit:** an innocent person can be held for some minutes. Honest shops and people the caller
has paid before are protected from this, whatever the other signs say.

### 4. Inbox and outbox in Postgres, not a message broker
**Chosen:** store the event, answer 200, work afterwards. Store the action with the decision, send
it afterwards with an idempotency key.
**Rejected:** Kafka or Redis. They add a service to keep alive and don't remove the hard part,
which is a bank that doesn't answer.

### 5. "No answer" is its own state
**Chosen:** after a timeout an action is *unknown*. We repeat it with the same key, and before ever
sending a freeze again we ask the bank which requests it has received.
**Rejected:** treating a timeout as failure (freezes twice) or as success (freezes nothing).

### 6. Rules are found by filtering, not by similarity search
**Chosen:** each document becomes a structured rule once, with quotes that code finds word for word
in the source. The rule in force follows from issuer, date, replacement and "circular beats manual"
(City Notice 1).
**Rejected:** vector search for rules. The old manual looks just as similar as the new one, and a
document from an invented authority looks the most urgent of all.

### 7. One process and one database
**Chosen:** a modular monolith. A run has a handful of cases and a limit of 10 requests a second.
**Rejected:** microservices and replicas.
**Would change our mind:** several cities at once. The inbox and outbox tables are already the seam.

### 8. Sessions in the database, not JWT
**Chosen:** suspending a bank works on its next click.
**Rejected:** signed tokens, which stay valid until they expire.

### 9. In a shared case a bank sees the route, not the other bank's customer
**Chosen:** amount, time and bank of every hop, with other accounts masked and other customers'
names and messages hidden. An officer needs the route to act, not the identity.
**Rejected:** hiding the other half (the case makes no sense) and showing all of it (City Notice 2).

### 10. A case with frozen money stays open until the night ends
**Chosen:** the caller hears at once that the money is frozen, and the case closes in the last three
minutes. A bank can change its rule at any time and put freezes under review, and only an open
case can confirm them again.
**Rejected:** closing at once, and closing after 15 minutes. We tried the second in a full run: the
bank changed its rule nine minutes after we had closed, and 22,000 Tk could not be confirmed.
**Limit:** the final message comes late. That is why there is an early one.
