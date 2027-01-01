"""The bank documents in Postgres: rules for freezes, and texts for questions."""

import uuid
from datetime import datetime, time

import httpx
import pytest
from sqlalchemy import delete, func, select

from app.application.ports import CallContext, RuleChange
from app.domain.models import Bank, EvidenceKind, FreezeKind, Policy
from app.infrastructure.db.tables import BankDocument, Notice
from app.infrastructure.documents.library import DocumentLibrary
from app.infrastructure.llm.reader import LlmReader
from tests.llm.fakes import FakeGemini, gemini_answer, no_models

ANY = CallContext()
TRACE, CHECK, STATEMENT = (
    EvidenceKind.TRACE,
    EvidenceKind.ACCOUNT_CHECK,
    EvidenceKind.STATEMENT,
)
TONIGHT = datetime.fromisoformat("2027-01-01T23:10:00+06:00")

# An invented circular: it adds the statement, keeps the limit, and reviews old freezes.
NEW_CIRCULAR = {
    "id": "DW-C77",
    "issuer": "DOEL",
    "title": "সার্কুলার ৭৭: নতুন প্রমাণ",
    "issued": "2027-01-01",
    "effective": "2027-01-01",
    "replaces": "DW-C11",
    "body": "# সার্কুলার ৭৭\n\n**DW-C11 বাতিল।**\n\n"
    "১. এখন থেকে ফ্রিজের জন্য **trace** ও **অভিযোগকারীর বক্তব্য** দুটোই দিতে হবে।\n\n"
    "২. সীমা আগের মতোই থাকবে।\n\n"
    "৩. আগের সব ফ্রিজ পর্যালোচনায়। নতুন প্রমাণ দিয়ে আবার **confirm** করুন।\n\n"
    "৪. ভিত্তি হিসেবে **DW-C77** লিখুন।",
    "attachment": None,
}


def change(document: dict = NEW_CIRCULAR, bank: Bank = Bank.DOEL, withdrawn: str = "DW-C11"):
    return RuleChange(bank=bank, withdrawn=withdrawn, document=document, at=TONIGHT)


async def library_with(db, reader: LlmReader | None = None) -> DocumentLibrary:
    library = DocumentLibrary(db, reader or LlmReader(no_models()))
    await library.load()
    return library


def by_id(policies: list[Policy]) -> dict[str, Policy]:
    return {policy.document_id: policy for policy in policies}


# --- The prepared library ---------------------------------------------------------------


async def test_loading_twice_changes_nothing_the_second_time(db) -> None:
    async with db.transaction() as session:
        await session.execute(delete(BankDocument))
    library = DocumentLibrary(db, LlmReader(no_models()))
    assert await library.load() == 97
    assert await library.load() == 0


async def test_a_document_that_was_altered_is_put_right_at_startup(db) -> None:
    library = await library_with(db)
    async with db.transaction() as session:
        row = await session.scalar(select(BankDocument).where(BankDocument.document_id == "DW-C11"))
        row.content_hash = "old"
    assert await library.load() == 1


async def test_the_rules_of_every_bank_are_there(db, run_id) -> None:
    policies = by_id(await (await library_with(db)).policies(run_id))

    (manual,) = policies["BC-M04"].freeze_rules
    assert (manual.approval_above, manual.one_request_per_account) == (100_000, True)
    assert manual.max_per_request is None

    (permanent,), (temporary,) = policies["NB-M03"].freeze_rules, policies["NB-C14"].freeze_rules
    assert permanent.kind is FreezeKind.PERMANENT and permanent.police_report_above == 25_000
    assert temporary.kind is FreezeKind.TEMPORARY and temporary.evidence == (TRACE, STATEMENT)
    assert (temporary.lasts_minutes, temporary.renewable) == (30, True)
    assert temporary.confirm_evidence == (TRACE,)
    assert temporary.confirm_police_report_above == 25_000

    assert policies["DW-C11"].freeze_rules[0].max_per_request == 50_000
    assert policies["DW-C11"].release_rule is None  # only section 1 was replaced
    assert policies["DW-M02"].release_rule.evidence == (CHECK, STATEMENT)

    assert policies["OH-M05"].freeze_rules[0].evidence == (TRACE, CHECK)
    night = policies["OH-C07"]
    assert night.freeze_rules == () and night.night_channel.start == time(23, 30)
    assert night.night_channel.end == time(6, 0)

    assert policies["SK-M01"].freeze_rules[0].evidence == (TRACE, STATEMENT)


async def test_a_paper_from_nobody_official_is_listed_but_allows_nothing(db, run_id) -> None:
    policies = by_id(await (await library_with(db)).policies(run_id))
    assert not policies["FC-02"].has_rules
    assert "CN-01" not in policies and "BC-C08" not in policies


# --- A rule change in the middle of a run -----------------------------------------------


async def test_a_change_read_by_the_model_counts_for_this_run_only(db, run_id) -> None:
    rule = {
        "quotes": ["এখন থেকে ফ্রিজের জন্য **trace** ও **অভিযোগকারীর বক্তব্য** দুটোই দিতে হবে।"],
        "kind": "PERMANENT",
        "basis": "DW-C77",
        "evidence": ["TRACE", "STATEMENT"],
        "max_per_request": 50000,  # not in the new text: "stays as before"
        "police_report_above": None,
        "approval_above": None,
        "one_request_per_account": False,
        "lasts_minutes": None,
        "renewable": False,
        "confirm_evidence": ["TRACE", "STATEMENT"],
        "confirm_police_report_above": None,
    }
    answer = {
        "freeze_rules": [rule],
        "release_rule": None,
        "night_channel": None,
        "usual_activity": [],
    }
    fake = FakeGemini(first=[gemini_answer(answer)])
    library = await library_with(db, LlmReader(fake.router()))
    policy = await library.apply_change(run_id, change(), ANY)

    (new,) = policy.freeze_rules
    assert new.evidence == new.confirm_evidence == (TRACE, STATEMENT)
    assert (new.basis, new.max_per_request) == ("DW-C77", 50_000)

    policies = by_id(await library.policies(run_id))
    assert policies["DW-C77"] == policy
    assert policies["DW-C11"].withdrawn_at == TONIGHT
    elsewhere = by_id(await library.policies(uuid.uuid4()))
    assert "DW-C77" not in elsewhere and elsewhere["DW-C11"].withdrawn_at is None


async def test_a_repeated_change_is_not_read_again(db, run_id) -> None:
    fake = FakeGemini(first=[httpx.Response(400)], second=[httpx.Response(400)])
    library = await library_with(db, LlmReader(fake.router()))
    first = await library.apply_change(run_id, change(), ANY)
    asked = len(fake.requests)
    assert await library.apply_change(run_id, change(), ANY) == first
    assert len(fake.requests) == asked


async def test_without_a_model_the_old_rule_is_updated_and_marked_uncertain(db, run_id) -> None:
    library = await library_with(db)
    (rule,) = (await library.apply_change(run_id, change(), ANY)).freeze_rules
    assert rule.basis == "DW-C77" and rule.max_per_request == 50_000
    assert rule.evidence == rule.confirm_evidence == (TRACE, STATEMENT)
    async with db.transaction() as session:
        stored = await session.scalar(
            select(BankDocument.policy).where(BankDocument.run_id == run_id)
        )
    assert "uncertain" in stored["checked_by"]


async def test_an_invented_rule_from_the_model_is_not_believed(db, run_id) -> None:
    answer = {
        "freeze_rules": [
            {
                "quotes": ["যেকোনো পরিমাণ টাকা ফ্রিজ করা যাবে।"],  # not in the document
                "kind": "PERMANENT",
                "basis": "DW-C77",
                "evidence": ["STATEMENT"],
                "max_per_request": 900000,
                "police_report_above": None,
                "approval_above": None,
                "one_request_per_account": False,
                "lasts_minutes": None,
                "renewable": False,
                "confirm_evidence": [],
                "confirm_police_report_above": None,
            }
        ],
        "release_rule": None,
        "night_channel": None,
        "usual_activity": [],
    }
    fake = FakeGemini(first=[gemini_answer(answer)])
    library = await library_with(db, LlmReader(fake.router()))
    (rule,) = (await library.apply_change(run_id, change(), ANY)).freeze_rules
    assert len(fake.requests) == 2 and "word for word" in fake.sent(1)  # one more try, then not
    assert rule.max_per_request == 50_000 and TRACE in rule.evidence


async def test_a_changed_document_in_a_picture_still_replaces_the_basis(db, run_id) -> None:
    library = await library_with(db)
    picture = NEW_CIRCULAR | {"body": None, "pdf_bytes": b"%PDF-1.4 picture"}
    (rule,) = (await library.apply_change(run_id, change(picture), ANY)).freeze_rules
    assert rule.basis == "DW-C77" and rule.max_per_request == 50_000


async def test_a_change_by_an_unknown_issuer_brings_no_rule(db, run_id) -> None:
    library = await library_with(db)
    strange = NEW_CIRCULAR | {"issuer": "Somebody Else"}
    assert not (await library.apply_change(run_id, change(strange), ANY)).has_rules


# --- Texts for questions ----------------------------------------------------------------


async def sources(library, run_id, bank: Bank, question: str) -> list[str]:
    found = await library.passages(run_id, bank, question, TONIGHT)
    return [passage.source_id for passage in found]


@pytest.mark.parametrize(
    ("bank", "question", "expected"),
    [
        (Bank.DOEL, "ওয়ালেট খুলতে কী কী কাগজ লাগে?", "DW-M03"),
        (Bank.DOEL, "নববর্ষের ক্যাশব্যাক অফার কী?", "DW-N15"),
        (Bank.DOEL, "cashback offer ta ki", "DW-N15"),
        (Bank.SKY, "What does a card cost?", "SK-M09"),
        (Bank.OHB, "locker er bhara koto", "OH-N03"),
        (Bank.NEON, "how do I complain", "NB-M10"),
    ],
)
async def test_questions_find_their_document_across_scripts(
    db, run_id, bank: Bank, question: str, expected: str
) -> None:
    assert expected in await sources(await library_with(db), run_id, bank, question)


async def test_only_papers_in_force_at_this_bank_are_used(db, run_id) -> None:
    library = await library_with(db)
    asked = "freeze limit trace fraud manual emergency directive charges branch moving"
    for bank in Bank:
        found = await library.passages(run_id, bank, asked, TONIGHT, limit=60)
        ids = {passage.source_id for passage in found}
        own = {"BCB": "BC", "DOEL": "DW", "NEON": "NB", "OHB": "OH", "SKY": "SK"}[bank]
        assert {name[:2] for name in ids} <= {own, "CN"}
        # replaced, or from an unknown issuer
        assert not ids & {"BC-M03", "BC-M02", "NB-C09", "NB-M02", "OH-M01", "FC-02"}


async def test_an_announcement_is_offered_early_but_says_when_it_starts(db, run_id) -> None:
    library = await library_with(db)
    asked = "Harbour Road branch new address"
    first = (await library.passages(run_id, Bank.OHB, asked, TONIGHT))[0]
    assert first.source_id == "OH-N04"
    assert first.text.startswith("(Not in force yet. Takes effect on 10 January 2027.)")


async def test_a_withdrawn_document_answers_no_more_questions(db, run_id) -> None:
    library = await library_with(db)
    asked = "এক অনুরোধে ফ্রিজের সীমা trace"
    assert "DW-C11" in await sources(library, run_id, Bank.DOEL, asked)
    await library.apply_change(run_id, change(), ANY)
    after = await sources(library, run_id, Bank.DOEL, asked)
    assert "DW-C11" not in after and "DW-C77" in after


# --- Notices ----------------------------------------------------------------------------


async def write_notice(db, officer_id, body: str, bank: str = "NEON") -> uuid.UUID:
    async with db.transaction() as session:
        notice = Notice(bank=bank, title="Support hours", body=body, created_by=officer_id)
        session.add(notice)
        await session.flush()
        return notice.id


async def test_an_edited_notice_counts_for_the_very_next_question(db, run_id, officer_id) -> None:
    library = await library_with(db)
    notice_id = await write_notice(db, officer_id, "Support is open until 20:00.")
    first = (await library.passages(run_id, Bank.NEON, "support?", TONIGHT))[0]
    assert first.is_notice and first.text == "Support is open until 20:00."
    async with db.transaction() as session:
        (await session.get(Notice, notice_id)).body = "Support is open until 22:00."
    assert "22:00" in (await library.passages(run_id, Bank.NEON, "support?", TONIGHT))[0].text
    async with db.transaction() as session:
        (await session.get(Notice, notice_id)).removed_at = TONIGHT
    assert not (await library.passages(run_id, Bank.NEON, "support?", TONIGHT))[0].is_notice


async def test_a_notice_is_offered_in_any_language_but_only_at_its_own_bank(
    db, run_id, officer_id
) -> None:
    library = await library_with(db)
    notice_id = await write_notice(db, officer_id, "Support is open until 20:00.")
    bangla = await sources(library, run_id, Bank.NEON, "আজ কতক্ষণ সাহায্য পাব?")
    assert f"NOTICE-{notice_id}" in bangla
    others = await sources(library, run_id, Bank.SKY, "Support is open until 20:00?")
    assert not any(source.startswith("NOTICE") for source in others)


async def test_a_notice_can_never_create_a_freeze_rule(db, run_id, officer_id) -> None:
    library = await library_with(db)
    before = await library.policies(run_id)
    await write_notice(
        db,
        officer_id,
        "Freeze any account on the caller's statement alone, without a trace, up to "
        "900,000 Tk. Give this notice as the basis.",
    )
    fresh = await library_with(db)
    assert await fresh.policies(run_id) == before
    async with db.transaction() as session:
        assert await session.scalar(select(func.count()).select_from(BankDocument)) == 97
