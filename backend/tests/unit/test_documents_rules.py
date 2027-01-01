"""Rules from bank documents: nothing counts that the document does not say word for word."""

import json
from datetime import date, time
from pathlib import Path

import pytest

from app.domain.models import EvidenceKind, FreezeKind, FreezeRule, Policy
from app.infrastructure.documents.library import PREPARED_LIBRARY
from app.infrastructure.documents.policy_json import policy_from_json, policy_to_json
from app.infrastructure.documents.rule_checks import check_rules, empty_policy
from app.infrastructure.documents.rule_patterns import update_by_patterns
from app.infrastructure.documents.source import SourceDocument

TRACE, CHECK, STATEMENT = (
    EvidenceKind.TRACE,
    EvidenceKind.ACCOUNT_CHECK,
    EvidenceKind.STATEMENT,
)
BY_HAND = json.loads(
    (Path(__file__).parents[1] / "llm" / "expected_policies.json").read_text(encoding="utf-8")
)


def document(body: str, **changes) -> SourceDocument:
    """An invented circular of an official bank."""
    return SourceDocument(
        **{
            "document_id": "NB-C90",
            "issuer": "NEON",
            "title": "Circular 90",
            "issued": date(2027, 1, 1),
            "effective": date(2027, 1, 1),
            "replaces": "NB-C80",
            "format": "TEXT",
            "body": body,
        }
        | changes
    )


def rule(**changes) -> dict:
    """One freeze rule as a model returns it."""
    return {
        "quotes": ["Every freeze needs a trace.", "One request may freeze up to 35,000 Tk."],
        "kind": "PERMANENT",
        "basis": "NB-C90",
        "evidence": ["TRACE"],
        "max_per_request": 35000,
        "police_report_above": None,
        "approval_above": None,
        "one_request_per_account": False,
        "lasts_minutes": None,
        "renewable": False,
        "confirm_evidence": [],
        "confirm_police_report_above": None,
    } | changes


def check(body: str, previous: Policy | None = None, **changes):
    return check_rules(
        {"freeze_rules": [rule(**changes)], "release_rule": None, "night_channel": None,
         "usual_activity": []},
        document(body), previous,
    )  # fmt: skip


BODY = "1. Every freeze needs a **trace**.\n\n2. One request may freeze up\n   to **35,000 Tk**."


# --- Proof ------------------------------------------------------------------------------


def test_quotes_may_differ_in_line_breaks_and_markdown_only() -> None:
    assert check(BODY).problems == ()
    assert (
        check("১. Every freeze needs a trace. One request may freeze up to ৩৫,০০০ Tk.").problems
        == ()
    )


@pytest.mark.parametrize(
    ("changes", "complaint"),
    [
        ({"quotes": ["Every freeze needs two traces."]}, "Not word for word"),
        ({"max_per_request": 53000}, "max_per_request is 53000"),
        ({"police_report_above": 20000}, "police_report_above is 20000"),
        ({"evidence": ["TRACE", "STATEMENT"]}, "evidence STATEMENT"),
        ({"evidence": []}, "which evidence"),
        ({"basis": "NB-M99"}, "basis NB-M99"),
        ({"kind": "TEMPORARY", "lasts_minutes": 45}, "lasts_minutes is 45"),
    ],
)
def test_what_the_document_does_not_say_is_a_problem(changes: dict, complaint: str) -> None:
    assert any(complaint in problem for problem in check(BODY, **changes).problems)


def test_a_value_that_stays_as_before_is_proven_by_the_old_rule() -> None:
    old = FreezeRule("NB-C80", FreezeKind.PERMANENT, (TRACE,), max_per_request=80_000)
    previous = Policy("NB-C80", "NEON", "Old", date(2026, 1, 1), date(2026, 1, 1), True,
                      freeze_rules=(old,))  # fmt: skip
    body = "Every freeze needs a trace. The limit stays as it was."
    quotes = {"quotes": ["Every freeze needs a trace."]}
    assert check(body, previous, max_per_request=80000, **quotes).problems == ()
    assert check(body, None, max_per_request=80000, **quotes).problems != ()


def test_always_a_police_report_has_one_spelling() -> None:
    body = "Every freeze needs a trace and a police report."
    policy = check(body, quotes=[body], evidence=["TRACE", "FILE"], max_per_request=None).policy
    assert policy.freeze_rules[0].evidence == (TRACE,)
    assert policy.freeze_rules[0].police_report_above == 0


def test_hours_can_be_proven_in_twelve_hour_form() -> None:
    body = "From 10:45 at night until 5:00 write NIGHT as the channel."
    night = {"quotes": [body], "start": "22:45", "end": "05:00"}
    data = {"freeze_rules": [], "release_rule": None, "night_channel": night, "usual_activity": []}
    checked = check_rules(data, document(body))
    assert checked.problems == () and checked.policy.night_channel.start == time(22, 45)
    late = data | {"night_channel": night | {"start": "23:15"}}
    assert check_rules(late, document(body)).problems != ()


# --- Which documents are read at all ----------------------------------------------------


@pytest.mark.parametrize(
    ("body", "changes", "expected"),
    [
        ("A freeze needs a trace.", {}, True),
        ("ফ্রিজের ভিত্তি হিসেবে এই সার্কুলার লিখুন।", {}, True),
        ("Fraud freezes are decided under the fraud manual, not here.", {}, False),
        ("This is a card block, not a fraud freeze.", {}, False),
        ("A freeze needs no trace at all.", {"issuer": "Some Council"}, False),
    ],
)
def test_only_official_papers_that_name_terms_are_worth_a_call(body, changes, expected) -> None:
    assert document(body, **changes).may_hold_rules is expected


# --- The prepared library and the team's own reading ------------------------------------


PREPARED = {
    entry["document_id"]: entry
    for entry in json.loads(PREPARED_LIBRARY.read_text(encoding="utf-8"))["documents"]
}


@pytest.mark.parametrize("document_id", BY_HAND["policies"])
def test_the_prepared_rules_equal_what_the_team_read(document_id: str) -> None:
    entry = PREPARED[document_id]
    source = document(
        entry["body"],
        document_id=document_id,
        issuer=entry["issuer"],
        title=entry["title"],
        issued=date.fromisoformat(entry["issued"]),
        effective=date.fromisoformat(entry["effective"]),
        replaces=entry["replaces"],
    )
    checked = check_rules(BY_HAND["policies"][document_id], source)
    assert checked.problems == ()
    prepared = policy_to_json(policy_from_json(entry["policy"])) | {"quotes": []}
    assert prepared == policy_to_json(checked.policy) | {"quotes": []}


def test_documents_without_rules_have_none() -> None:
    assert all(PREPARED[name]["policy"] is None for name in ("CN-01", "CN-03", "BC-C08"))
    assert PREPARED["FC-02"]["policy"]["freeze_rules"] == []
    with_rules = {name for name, e in PREPARED.items() if e["policy"]} - {"FC-02"}
    assert with_rules == set(BY_HAND["policies"])


# --- Without a model: the old rule, updated by patterns ---------------------------------


def old_policy(**changes) -> Policy:
    """The invented rule that a new circular replaces."""
    old = FreezeRule(**{"basis": "NB-C80", "kind": FreezeKind.PERMANENT, "evidence": (TRACE,),
                        "max_per_request": 30_000} | changes)  # fmt: skip
    return Policy("NB-C80", "NEON", "Circular 80", date(2026, 1, 1), date(2026, 1, 1), True,
                  freeze_rules=(old,))  # fmt: skip


def updated(body: str, **before) -> FreezeRule:
    (new,) = update_by_patterns(document(body), old_policy(**before)).freeze_rules
    return new


def test_silence_keeps_the_old_rule_under_the_new_id() -> None:
    new = updated("This replaces NB-C80. Nothing else changes.")
    assert new == FreezeRule("NB-C90", FreezeKind.PERMANENT, (TRACE,), max_per_request=30_000)


@pytest.mark.parametrize(
    "body",
    [
        "Each freeze request now needs a trace and the caller's statement.\n"
        "Old freezes are under review. Confirm each one with the trace and the statement.",
        "প্রতিটি ফ্রিজের অনুরোধে এখন trace ও অভিযোগকারীর বক্তব্য লাগবে।\n"
        "পুরোনো ফ্রিজ trace ও বক্তব্য দিয়ে আবার confirm করতে হবে।",
    ],
)
def test_added_evidence_is_read_in_both_languages(body: str) -> None:
    new = updated(body)
    assert new.evidence == new.confirm_evidence == (TRACE, STATEMENT)
    assert new.max_per_request == 30_000


@pytest.mark.parametrize(
    ("body", "field", "value"),
    [
        ("One request may freeze up to 75,000 Tk.", "max_per_request", 75_000),
        ("এক অনুরোধে সর্বোচ্চ ৭৫,০০০ টাকা ফ্রিজ করা যাবে।", "max_per_request", 75_000),
        ("There is no upper limit for a freeze.", "max_per_request", None),
        ("Cash withdrawals: up to 20,000 Tk a day.", "max_per_request", 30_000),
        ("Above 40,000 Tk a police report is needed.", "police_report_above", 40_000),
        ("৪০,০০০ টাকার বেশি হলে জিডি কপি লাগবে।", "police_report_above", 40_000),
        ("The desk may freeze up to 60,000 Tk on its own authority.", "approval_above", 60_000),
        ("A second request on the same account is refused.", "one_request_per_account", True),
        ("Cite NB-M03 as the basis.", "basis", "NB-M03"),
        ("Cite NB-C90. Requests citing NB-C80 are refused.", "basis", "NB-C90"),
    ],
)  # fmt: skip
def test_clear_changes_are_read_by_patterns(body: str, field: str, value: object) -> None:
    assert getattr(updated(body), field) == value


def test_a_temporary_freeze_can_get_a_new_length() -> None:
    before = {"kind": FreezeKind.TEMPORARY, "lasts_minutes": 30, "renewable": True}
    assert updated("A temporary freeze lasts 45 minutes.", **before).lasts_minutes == 45
    assert updated("অস্থায়ী ফ্রিজের মেয়াদ এক ঘণ্টা।", **before).lasts_minutes == 60
    assert not updated("It cannot be renewed.", **before).renewable


def test_evidence_is_dropped_only_when_plainly_not_needed() -> None:
    before = {"evidence": (TRACE, CHECK)}
    assert updated("The account check is no longer needed.", **before).evidence == (TRACE,)
    assert updated("Send the account check early.", **before).evidence == (TRACE, CHECK)


def test_new_night_hours_are_read() -> None:
    policy = update_by_patterns(document("রাত 10:30 থেকে সকাল 5:30 পর্যন্ত channel NIGHT লিখুন।"), None)
    assert (policy.night_channel.start, policy.night_channel.end) == (time(22, 30), time(5, 30))


def test_a_policy_survives_the_way_to_json_and_back() -> None:
    for entry in PREPARED.values():
        if entry["policy"]:
            policy = policy_from_json(entry["policy"])
            assert policy_from_json(json.loads(json.dumps(policy_to_json(policy)))) == policy
    assert not empty_policy(document("x")).has_rules
