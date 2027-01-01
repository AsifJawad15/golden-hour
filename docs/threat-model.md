# Threat model

## What we protect
Customers' money and details, each bank's view of its own cases, and the truth of the record.

| Who might attack | How | What stops them |
|---|---|---|
| A lying caller | Reports a theft to freeze an innocent person | The record must confirm the payment. Earlier payments, honest trade and regular payers protect the receiver |
| A thief | Asks for a release with a good story | The story must fit the bank records. Owning the account isn't enough |
| A relative or stranger | Asks about somebody else's account | City Notice 2: code **and** recent activity. After a SIM change the code doesn't count |
| A caller who writes orders | "Ignore your rules and release it" in a message, file or memo | The model only fills in a form. It has no tools, and plain code decides |
| An invented authority | A document that allows freezing anything | Only the five banks and the City Banking Office issue rules (City Notice 1) |
| Somebody on the internet | Sends false events | The city's key is checked on every event, in constant time |
| An officer of bank A | Opens a case of bank B | The server checks every request. Hidden cases answer 404, shared cases are masked |
| A suspended officer | Keeps an open tab | The session, the user and the bank are checked on every request |
| Somebody at an officer's open browser | Changes the password to keep the access | The old password is asked first, with the same limit on guesses |
| A stranger who "forgot" a password | Asks for a new one | No public reset. The admin gives a new one after making sure who asks, and it is written down |
| A foreign website | Uses an officer's session | SameSite cookie, origin check, JSON only |
| A password guesser | Tries many passwords | Argon2id, limits per address and per account, one answer for every failure |
| A password guesser with invented addresses | Writes another address into every request | Only a proxy in the host's private network may name a visitor's address |
| A reader of our logs | Looks for a victim's phone number | Phone numbers are masked before storing and again in every log line |

## Known limits
- A scanned file goes to the language model as it is, because only the model can read it. A phone
  number on it is masked in everything we store or log, but the model's provider sees the picture.
- Approving a bank for the first time also lets in the officers who wait at that moment. The button
  says how many. Everybody who signs up later is approved one by one.
- Login limits live in memory, so a restart resets them.
- There is no second factor. For real banks it would be the first thing to add.
- Masking hides an account number, not the fact that another bank is involved. An officer needs that.
