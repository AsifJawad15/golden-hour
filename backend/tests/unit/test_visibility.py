"""The rules about who may read what, without a database."""

from datetime import UTC, date, datetime, timedelta

import pytest

from app.api.document_status import DocumentFacts, city_today, replacements, status_of
from app.api.visibility import (
    NAME_HIDDEN,
    WORDS_HIDDEN,
    Redactor,
    Viewer,
    portal_access,
    shorten_account,
    visibility_note,
    why_step_details_hidden,
)
from app.infrastructure.db.tables import Run

BCB = Viewer(bank="BCB")
NEON = Viewer(bank="NEON")
ADMIN = Viewer(is_admin=True)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("sent to NB-9071.", "sent to NB-••71."),
        ("NB-9071, DW-9090 and BC-9001", "NB-••71, DW-••90 and BC-9001"),
        ("nb-9071 or NB 9071 or NB9071", "NB-••71 or NB-••71 or NB-••71"),
        ("NB\u20139071 with a long dash", "NB-••71 with a long dash"),
        ("NB-৯০৭১ নম্বরে", "NB-••৭১ নম্বরে"),
        ("(OH-9021)", "(OH-••21)"),
        ("SK-7", "SK-••"),
    ],
)
def test_other_banks_accounts_are_shortened_in_any_sentence(text: str, expected: str) -> None:
    """However somebody wrote the account id, and next to any punctuation."""
    assert Redactor(BCB).text(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "TX-9000001 under BC-M92 and NB-C92, freeze FZ-9001",
        "85,000 Taka on 2027-01-01 at 22:50",
        "The task list OB-1234 and ABC-123",
        "NB 2 of 3 steps",
    ],
)
def test_documents_references_and_numbers_stay_readable(text: str) -> None:
    """A record full of holes would be as useless as one that leaks."""
    assert Redactor(NEON).text(text) == text


def test_shortening_twice_changes_nothing() -> None:
    """Some texts pass through more than one place."""
    once = Redactor(BCB).text("NB-9071")
    assert Redactor(BCB).text(once) == once


def test_a_bank_reads_its_own_accounts_and_the_admin_reads_all() -> None:
    """Only another bank's accounts are hidden, and only from banks."""
    assert Redactor(NEON).text("NB-9071 and BC-9001") == "NB-9071 and BC-••01"
    assert Redactor(ADMIN).text("NB-9071 and BC-9001") == "NB-9071 and BC-9001"


def test_an_account_column_is_hidden_even_with_an_unknown_id() -> None:
    """Here the bank is known, so we don't depend on recognising the id."""
    assert Redactor(BCB).account("strange-77812", "NEON") == "??-••12"
    assert Redactor(BCB).account("CASH", "CASH") == "CASH"
    assert shorten_account("DW-9090") == "DW-••90"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Salma Sample filed a police report", "the customer filed a police report"),
        ("SALMA  sample wrote", "the customer wrote"),
        ("Ms Sample's card, says salma", "Ms the customer's card, says the customer"),
        ("salma_sample.pdf", "the customer.pdf"),
        ("করিমের টাকা", "the customerের টাকা"),
        ("Salmander Samples and Md arrived", "Salmander Samples and Md arrived"),
    ],
)
def test_names_are_replaced_in_full_and_in_part(text: str, expected: str) -> None:
    """In any capitals, but whole words only, and never parts of one or two letters."""
    clean = Redactor(NEON, names=("Md Salma Sample", "Salma Sample", "করিম"))
    assert clean.text(text) == expected


def test_ordinary_words_in_a_shops_name_stay() -> None:
    """Otherwise a customer called "The City Store" would empty the whole record."""
    clean = Redactor(ADMIN, names=("The Rahman City Store",))
    assert clean.text("The bank froze the store") == "The bank froze the store"
    assert clean.text("Paid to The Rahman City Store") == f"Paid to {NAME_HIDDEN}"
    assert clean.text("Rahman called") == f"{NAME_HIDDEN} called"


def test_a_quote_is_removed_even_if_only_its_beginning_was_copied() -> None:
    """Steps often quote the first part of a long message."""
    message = "They said my card would be blocked, so I gave them the code."
    clean = Redactor(NEON, quotes=(message,))
    assert clean.text(f'Wrote: "{message}"') == f'Wrote: "{WORDS_HIDDEN}"'
    assert clean.text(f'Wrote: "{message[:40]}..."') == f'Wrote: "{WORDS_HIDDEN}..."'
    assert clean.text("They said nothing.") == "They said nothing."


def test_a_viewer_without_a_bank_is_nobody() -> None:
    """A missing bank must never be mistaken for the admin."""
    nobody = Viewer()
    assert not nobody.is_admin
    assert not nobody.owns(None)
    assert Redactor(nobody).text("BC-9001") == "BC-••01"


def test_steps_about_an_account_keep_their_details_at_its_bank() -> None:
    """What we did with the money is shared, what the account looks like is not."""
    assert why_step_details_hidden(NEON, "LOOKUP", "NEON") is None
    assert "Neon Bank" in why_step_details_hidden(BCB, "LOOKUP", "NEON")
    assert why_step_details_hidden(BCB, "ACTION", "NEON") is None
    assert why_step_details_hidden(ADMIN, "ASSESSMENT", "NEON") is None
    assert why_step_details_hidden(ADMIN, "MESSAGE", "NEON") is not None


@pytest.mark.parametrize(
    ("role", "user", "bank", "expected"),
    [
        ("ADMIN", "APPROVED", None, "ACTIVE"),
        ("OFFICER", "APPROVED", "APPROVED", "ACTIVE"),
        ("OFFICER", "PENDING", "APPROVED", "PENDING"),
        ("OFFICER", "APPROVED", "PENDING", "PENDING"),
        ("OFFICER", "APPROVED", "NONE", "PENDING"),
        ("OFFICER", "APPROVED", None, "PENDING"),
        ("OFFICER", "APPROVED", "SUSPENDED", "SUSPENDED"),
        ("OFFICER", "SUSPENDED", "APPROVED", "SUSPENDED"),
        ("OFFICER", "PENDING", "SUSPENDED", "SUSPENDED"),
    ],
)
def test_an_officer_needs_two_approvals(
    role: str, user: str, bank: str | None, expected: str
) -> None:
    """Their own and their bank's. A suspension of either closes the portal."""
    assert portal_access(role, user, bank) == expected


def test_the_note_is_short_when_no_other_bank_is_involved() -> None:
    """There is nothing hidden to explain then."""
    note = visibility_note(BCB, {"BCB"}, {"BCB"})
    assert note.endswith("your customer wrote about it. No other bank is involved.")


# --- Documents ------------------------------------------------------------------------------


TODAY = date(2027, 1, 1)
OLD = DocumentFacts("BC-M91", "BCB", "Old", date(2024, 1, 1), None)
NEW = DocumentFacts("BC-M92", "BCB", "New", date(2026, 3, 1), "BC-M91")
FUTURE = DocumentFacts("BC-M93", "BCB", "Future", date(2027, 6, 1), "BC-M92")
COUNCIL = DocumentFacts("XX-01", "Sample Council", "Directive", date(2026, 1, 1), "BC-M92")


def in_force(document: DocumentFacts, withdrawn: tuple[str, ...] = ()) -> bool:
    """Whether the document counts today among the four above."""
    documents = [OLD, NEW, FUTURE, COUNCIL]
    return status_of(document, TODAY, replacements(documents, TODAY), withdrawn)[0]


def test_only_the_current_edition_counts() -> None:
    """A future edition replaces nothing yet, and a stranger's paper never does."""
    assert [in_force(d) for d in (OLD, NEW, FUTURE, COUNCIL)] == [False, True, False, False]


def test_a_withdrawn_document_stops_counting() -> None:
    """A bank can change a rule in the middle of a run."""
    assert not in_force(NEW, withdrawn=("BC-M92",))


def test_today_is_the_citys_date_and_stops_with_the_run() -> None:
    """One real minute can be many minutes in the city, and its night can pass midnight."""
    started = datetime(2026, 12, 31, 17, 50, tzinfo=UTC)  # 23:50 in the city
    run = Run(
        starts_at=started,
        ends_at=started + timedelta(minutes=30),
        clock_started_at=datetime(2026, 12, 31, 9, 0, tzinfo=UTC),
        seconds_per_minute=6,
    )
    soon = datetime(2026, 12, 31, 9, 0, 30, tzinfo=UTC)
    much_later = datetime(2027, 3, 1, tzinfo=UTC)
    assert city_today(run, soon) == date(2026, 12, 31)
    assert city_today(run, much_later) == date(2027, 1, 1)
    assert city_today(None, much_later) == date(2027, 3, 1)
