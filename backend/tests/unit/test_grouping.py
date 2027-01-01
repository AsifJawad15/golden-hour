"""Which messages belong in one case, and which cases belong together."""

from app.domain.grouping import OpenCase, PlacementKind, place_release, place_report

NOBODY: frozenset[str] = frozenset()


def case(key="case-1", **more) -> OpenCase:
    """An open theft case: mother's money went to the mule."""
    defaults = dict(
        closed=False,
        kind="THEFT",
        disputed_transfer="theft",
        victim_account="victim",
        suspect_accounts=frozenset({"mule"}),
        frozen_accounts=NOBODY,
        customer_ids=frozenset({"mother"}),
    )
    return OpenCase(key=key, **{**defaults, **more})


def test_a_first_report_opens_a_case():
    placed = place_report("theft", "mule", "mother", [])
    assert placed.kind == PlacementKind.NEW and placed.linked_to == ()


def test_a_son_and_his_mother_report_the_same_transfer_into_one_case():
    placed = place_report("theft", "mule", "son", [case()])
    assert (placed.kind, placed.case_key) == (PlacementKind.SAME, "case-1")


def test_another_payment_of_the_same_theft_joins_the_case():
    """A victim loses money in two payments and writes about each of them."""
    both = case(related_transfers=frozenset({"second-payment"}))
    assert place_report("second-payment", "mule2", "mother", [both]).case_key == "case-1"


def test_another_victim_of_the_same_suspect_gets_a_linked_case():
    """Each victim has a matter of their own, but the officer must see the connection."""
    placed = place_report("other-theft", "mule", "stranger", [case()])
    assert placed.kind == PlacementKind.NEW
    assert placed.linked_to == (("case-1", "mule"),)


def test_closed_cases_are_linked_too():
    placed = place_report("other-theft", "mule", "stranger", [case(closed=True)])
    assert placed.linked_to == (("case-1", "mule"),)


def test_a_matter_that_was_already_closed_is_a_duplicate():
    placed = place_report("theft", "mule", "mother", [case(closed=True)])
    assert placed.kind == PlacementKind.NEW
    assert placed.duplicate_of == "case-1"


def test_an_open_case_is_preferred_to_a_closed_one():
    cases = [case("old", closed=True), case("new")]
    placed = place_report("theft", "mule", "mother", cases)
    assert (placed.kind, placed.case_key) == (PlacementKind.SAME, "new")


def test_a_follow_up_without_a_transfer_joins_the_callers_only_open_case():
    assert place_report(None, None, "mother", [case()]).case_key == "case-1"


def test_a_follow_up_is_not_guessed_when_the_caller_has_two_open_cases():
    cases = [case("a"), case("b", disputed_transfer="other")]
    assert place_report(None, None, "mother", cases).kind == PlacementKind.NEW


def test_a_stranger_without_a_transfer_never_lands_in_somebodys_case():
    assert place_report(None, None, "stranger", [case()]).kind == PlacementKind.NEW


def test_unrelated_reports_stay_apart():
    placed = place_report("other-theft", "other-mule", "stranger", [case()])
    assert placed.kind == PlacementKind.NEW and placed.linked_to == ()


def test_an_account_with_no_payee_is_never_a_link():
    placed = place_report("x", "CASH", "stranger", [case(suspect_accounts=frozenset({"CASH"}))])
    assert placed.linked_to == ()


# --- Requests to lift a freeze -------------------------------------------------------------

RELEASE = dict(kind="RELEASE", disputed_transfer=None, victim_account=None)


def test_a_release_request_is_linked_to_the_theft_case_that_froze_the_account():
    theft = case(frozen_accounts=frozenset({"mule"}))
    placed = place_release("mule", "owner", [theft])
    assert placed.kind == PlacementKind.NEW
    assert placed.linked_to == (("case-1", "mule"),)


def test_asking_twice_for_the_same_release_is_one_case():
    asked = case(
        suspect_accounts=NOBODY,
        frozen_accounts=frozenset({"mine"}),
        customer_ids=frozenset({"owner"}),
        **RELEASE,
    )
    assert place_release("mine", "owner", [asked]).case_key == "case-1"
    assert place_release(None, "owner", [asked]).case_key == "case-1"


def test_somebody_else_asking_about_the_same_account_gets_an_own_linked_case():
    """Otherwise a stranger could slip into the owner's file."""
    asked = case(frozen_accounts=frozenset({"mine"}), customer_ids=frozenset({"owner"}), **RELEASE)
    placed = place_release("mine", "stranger", [asked])
    assert placed.kind == PlacementKind.NEW
    assert placed.linked_to == (("case-1", "mine"),)


def test_a_release_that_was_already_decided_is_a_duplicate():
    decided = case(
        closed=True,
        frozen_accounts=frozenset({"mine"}),
        customer_ids=frozenset({"owner"}),
        **RELEASE,
    )
    assert place_release("mine", "owner", [decided]).duplicate_of == "case-1"
