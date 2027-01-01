"""Following stolen money. The rule behind every test: no Taka appears or disappears."""

import random
from collections import defaultdict
from dataclasses import replace
from datetime import timedelta

import pytest

from app.domain.models import CASH, Trace, Transfer
from app.domain.tracing import trace_all, trace_money, unresolved_transfers
from tests.unit.builders import at, money_in, money_out, seen_by, transfer

THEFT = transfer("theft", "victim", "mule", 85_000, "22:50")


def views(transfers, *accounts):
    """What the banks show for the accounts we have read so far."""
    return {a: seen_by(a, transfers) for a in accounts}


def assert_conserved(trace: Trace, stolen: int) -> None:
    """Per account: stolen in = stolen out + stolen resting. Overall: nothing is lost."""
    came_in, went_out = defaultdict(int), defaultdict(int)
    for h in trace.hops:
        assert 0 < h.stolen_amount <= h.transfer.amount
        went_out[h.transfer.from_account] += h.stolen_amount
        came_in[h.transfer.to_account] += h.stolen_amount
    assert sum(trace.resting.values()) + trace.cashed_out == stolen
    assert came_in[CASH] == trace.cashed_out
    for account in set(came_in) - {CASH}:
        sources = {h.transfer.from_account for h in trace.hops if h.depth == 1}
        if account not in sources:
            assert came_in[account] == went_out[account] + trace.resting.get(account, 0)


def test_an_unread_account_is_reported_as_unexplored():
    trace = trace_money(THEFT, {})
    assert trace.resting == {"mule": 85_000}
    assert trace.unexplored == ("mule",)
    assert [h.depth for h in trace.hops] == [1]


def test_money_that_has_not_moved_rests_where_it_arrived():
    trace = trace_money(THEFT, views([THEFT], "mule"))
    assert trace.resting == {"mule": 85_000}
    assert trace.unexplored == ()


def test_a_split_is_followed_into_both_accounts():
    moves = [
        THEFT,
        transfer("a", "mule", "second", 50_000, "22:53"),
        transfer("b", "mule", "third", 35_000, "22:54"),
    ]
    trace = trace_money(THEFT, views(moves, "mule"))
    assert trace.resting == {"second": 50_000, "third": 35_000}
    assert set(trace.unexplored) == {"second", "third"}
    assert [(h.transfer.ref, h.depth) for h in trace.hops] == [("theft", 1), ("a", 2), ("b", 2)]


def test_cash_is_gone_and_a_small_cut_stays():
    moves = [THEFT, transfer("atm", "mule", CASH, 80_000, "23:20")]
    trace = trace_money(THEFT, views(moves, "mule"))
    assert trace.cashed_out == 80_000
    assert trace.resting == {"mule": 5_000}


def test_money_spent_before_the_theft_is_not_stolen():
    moves = [transfer("rent", "mule", "landlord", 40_000, "22:40"), THEFT]
    trace = trace_money(THEFT, views(moves, "mule"))
    assert trace.resting == {"mule": 85_000}


def test_money_that_leaves_in_the_same_minute_is_followed():
    """Bank times have no seconds. Mules are fast, so the arrival is taken to come first."""
    moves = [
        transfer("b", "second", "third", 85_000, "22:50"),
        transfer("a", "mule", "second", 85_000, "22:50"),
        THEFT,
    ]
    trace = trace_money(THEFT, views(moves, "mule", "second", "third"))
    assert trace.resting == {"third": 85_000}
    assert [h.depth for h in trace.hops] == [1, 2, 3]


def test_two_paths_that_meet_again_are_added_up():
    moves = [
        THEFT,
        transfer("a", "mule", "left", 50_000, "22:53"),
        transfer("b", "mule", "right", 35_000, "22:53"),
        transfer("c", "left", "collector", 50_000, "22:57"),
        transfer("d", "right", "collector", 35_000, "22:58"),
        transfer("e", "collector", CASH, 60_000, "23:30"),
    ]
    trace = trace_money(THEFT, views(moves, "mule", "left", "right", "collector"))
    assert trace.cashed_out == 60_000
    assert trace.resting == {"collector": 25_000}
    assert_conserved(trace, 85_000)


def test_money_sent_in_a_circle_is_counted_once():
    moves = [
        THEFT,
        transfer("a", "mule", "friend", 85_000, "22:55"),
        transfer("b", "friend", "mule", 80_000, "23:00"),
        transfer("c", "mule", "friend", 80_000, "23:05"),
    ]
    trace = trace_money(THEFT, views(moves, "mule", "friend"))
    assert trace.resting == {"friend": 85_000}
    assert_conserved(trace, 85_000)


def test_small_shopping_is_the_mules_own_money():
    moves = [
        THEFT,
        transfer("tea", "mule", "grocer", 180, "22:55"),
        transfer("bus", "mule", "ticket", 640, "23:10"),
    ]
    trace = trace_money(THEFT, views(moves, "mule"))
    assert trace.resting == {"mule": 85_000}
    assert len(trace.hops) == 1


def test_many_small_payments_cannot_hide_a_theft():
    moves = [THEFT] + [
        transfer(f"s{i:02}", "mule", f"helper{i}", 2_000, f"23:{i:02}") for i in range(30)
    ]
    trace = trace_money(THEFT, views(moves, "mule"))
    assert trace.resting["mule"] < 30_000
    assert_conserved(trace, 85_000)


@pytest.mark.parametrize("savings", [0, 10_000, 45_000, 200_000])
def test_scattered_pieces_are_followed_whatever_the_owner_had_saved(savings):
    """A sold account can have a real past. Its old salary must not hide the stolen money."""
    theft = transfer("theft", "victim", "mule", 40_000, "20:00")
    rows = [money_in("theft", "victim", 40_000, "20:00")]
    if savings:
        rows.append(money_in("salary", "employer", savings, "09:00", days_ago=20))
    rows += [money_out(f"s{n}", f"piece{n}", 1_000, f"20:{5 + n}") for n in range(40)]
    trace = trace_money(theft, {"mule": rows})
    assert_conserved(trace, 40_000)
    assert sum(amount for a, amount in trace.resting.items() if a != "mule") == 40_000


@pytest.mark.parametrize("clock", ["20:10", "20:40", "21:30"])
@pytest.mark.parametrize("deposit", [0, 17_000, 18_000, 40_000, 70_000])
def test_another_deposit_does_not_hide_scattered_pieces(deposit, clock):
    """Found by an audit: a later deposit turned the whole decision around."""
    theft = transfer("theft", "victim", "mule", 40_000, "20:00")
    rows = [
        money_in("salary", "employer", 45_000, "09:00", days_ago=20),
        money_in("theft", "victim", 40_000, "20:00"),
        *(money_out(f"s{n}", f"piece{n}", 2_000, f"20:{5 + n:02}") for n in range(20)),
    ]
    if deposit:
        rows.append(money_in("other", "friend", deposit, clock))
    trace = trace_money(theft, {"mule": rows})
    assert_conserved(trace, 40_000)
    pieces = sum(amount for a, amount in trace.resting.items() if a != "mule")
    # The last 15% may count as the mule's cut that stays behind (SETTLED_SHARE).
    assert pieces >= 34_000


def test_a_small_deposit_does_not_turn_shopping_into_scattering():
    """5,000 Tk from a friend and four small purchases, next to a large sale."""
    theft = transfer("theft", "victim", "seller", 40_000, "20:00")
    rows = [
        money_in("salary", "employer", 30_000, "09:00", days_ago=20),
        money_in("theft", "victim", 40_000, "20:00"),
        money_in("friend", "friend", 5_000, "20:02"),
        *(money_out(f"s{n}", f"shop{n}", 900, f"20:{5 + n:02}") for n in range(5)),
    ]
    assert trace_money(theft, {"seller": rows}).resting == {"seller": 40_000}


def test_a_few_small_payments_stay_the_owners_own():
    """Paid for something, he buys five small things from new people. Nothing is passed on."""
    theft = transfer("theft", "victim", "seller", 40_000, "20:00")
    rows = [
        money_in("theft", "victim", 40_000, "20:00"),
        money_in("salary", "employer", 30_000, "09:00", days_ago=20),
        *(money_out(f"s{n}", f"shop{n}", 800, f"20:{5 + n}") for n in range(5)),
    ]
    assert trace_money(theft, {"seller": rows}).resting == {"seller": 40_000}


def test_another_victims_waiting_money_leaves_first():
    moves = [
        transfer("other", "victim2", "mule", 20_000, "22:40"),
        THEFT,
        transfer("out", "mule", CASH, 30_000, "23:00"),
    ]
    trace = trace_money(THEFT, views(moves, "mule"))
    assert trace.cashed_out == 10_000
    assert trace.resting == {"mule": 75_000}


def test_a_leftover_cut_of_an_earlier_victim_does_not_stand_in_line():
    """The mule took 9,500, paid on 9,000 and kept 500. That matter is settled."""
    moves = [
        transfer("other", "victim2", "mule", 9_500, "21:47"),
        transfer("other-out", "mule", CASH, 9_000, "22:03"),
        THEFT,
        transfer("out", "mule", CASH, 85_000, "23:20"),
    ]
    trace = trace_money(THEFT, views(moves, "mule"))
    assert trace.cashed_out == 85_000
    assert trace.resting == {}


def test_old_savings_do_not_stand_in_line():
    """A salary that came weeks ago is no reason to call tonight's payout honest."""
    moves = [
        transfer("salary", "employer", "mule", 40_000, "10:00", days_ago=20),
        THEFT,
        transfer("out", "mule", CASH, 85_000, "23:20"),
    ]
    assert trace_money(THEFT, views(moves, "mule")).cashed_out == 85_000


def test_stolen_money_mixed_into_a_larger_payment_keeps_its_size():
    moves = [THEFT, transfer("big", "mule", "second", 100_000, "23:00")]
    trace = trace_money(THEFT, views(moves, "mule"))
    assert trace.hops[-1].stolen_amount == 85_000
    assert trace.hops[-1].transfer.amount == 100_000


def test_an_unknown_receiver_keeps_its_bank_and_can_be_looked_up():
    histories = {"mule": [money_out("hidden", None, 85_000, "23:00", memo=None, bank="SKY")]}
    trace = trace_money(THEFT, histories)
    last = trace.hops[-1].transfer
    assert last.to_bank == "SKY"
    assert unresolved_transfers(trace) == ("hidden",)
    assert trace.unexplored == ()  # nothing to fetch by account id
    assert trace.resting == {last.to_account: 85_000}


def test_a_receiver_that_one_bank_hides_is_learned_from_the_other_side():
    histories = {
        "mule": [money_out("hidden", None, 85_000, "23:00", memo=None, bank="NEON")],
        "second": [money_in("hidden", "mule", 85_000, "23:00", bank="SKY")],
    }
    trace = trace_money(THEFT, histories)
    assert trace.resting == {"second": 85_000}
    assert unresolved_transfers(trace) == ()


def test_the_chase_stops_at_the_given_depth():
    chain = [THEFT] + [
        transfer(f"h{i}", ["mule", "a", "b", "c"][i], ["a", "b", "c", "d"][i], 85_000, f"23:0{i}")
        for i in range(4)
    ]
    trace = trace_money(THEFT, views(chain, "mule", "a", "b"), max_depth=3)
    assert trace.resting == {"b": 85_000}
    assert trace.unexplored == ()
    assert max(h.depth for h in trace.hops) == 3


def test_repeated_rows_do_not_repeat_the_money():
    out = money_out("a", "second", 85_000, "23:00")
    trace = trace_money(THEFT, {"mule": [out, out, out]})
    assert trace.resting == {"second": 85_000}
    assert len(trace.hops) == 2


def test_several_stolen_payments_that_merge_are_added_up():
    first = transfer("p1", "victim", "left", 25_000, "23:19")
    second = transfer("p2", "victim", "right", 25_000, "23:20")
    moves = [
        first,
        second,
        transfer("a", "left", "collector", 25_000, "23:22"),
        transfer("b", "right", "collector", 25_000, "23:24"),
    ]
    known = views(moves, "left", "right", "collector")
    trace = trace_all([first, second, first], known)  # naming one twice changes nothing
    assert trace.resting == {"collector": 50_000}
    assert sorted(h.transfer.ref for h in trace.hops) == ["a", "b", "p1", "p2"]

    moves.append(transfer("atm", "collector", CASH, 50_000, "23:50"))
    trace = trace_all([first, second], views(moves, "left", "right", "collector"))
    assert trace.cashed_out == 50_000
    assert [h.transfer.ref for h in trace.hops].count("atm") == 1


def test_a_reported_onward_payment_is_not_counted_twice():
    """If somebody also reports the mule's payment onward, it is still the same money."""
    onward = transfer("a", "mule", "second", 85_000, "23:00")
    trace = trace_all([THEFT, onward], views([THEFT, onward], "mule", "second"))
    assert trace.resting == {"second": 85_000}


def test_tracing_nothing_gives_an_empty_trace():
    assert trace_all([], {}) == Trace(hops=())


# --- Money that a freeze holds cannot leave -----------------------------------------------


def after_freezes(*holds, outflow=2_600, out_at="23:30", stolen=35_000):
    """35,000 stolen in at 22:54, freezes as given, then a cash withdrawal."""
    theft = transfer("theft", "victim", "mule", stolen, "22:54")
    moves = [theft, transfer("atm", "mule", CASH, outflow, out_at)]
    frozen = {"mule": [(at(clock), amount) for clock, amount in holds]}
    trace = trace_money(theft, views(moves, "mule"), holds=frozen)
    assert_conserved(trace, stolen)
    return trace


def test_what_leaves_a_fully_frozen_account_is_not_the_stolen_money():
    trace = after_freezes(("23:21", 35_000))
    assert trace.resting == {"mule": 35_000}
    assert trace.cashed_out == 0
    assert [h.transfer.ref for h in trace.hops] == ["theft"]


def test_money_that_left_before_the_freeze_is_gone():
    trace = after_freezes(("23:31", 32_400))
    assert trace.cashed_out == 2_600
    assert trace.resting == {"mule": 32_400}


def test_money_that_left_in_the_minute_of_the_freeze_left_first():
    """Had the freeze come first, we could not tell. We don't claim money that may be gone."""
    trace = after_freezes(("23:30", 35_000))
    assert trace.cashed_out == 2_600


def test_a_partial_freeze_protects_only_its_amount():
    trace = after_freezes(("23:21", 20_000), outflow=30_000)
    assert trace.cashed_out == 15_000  # the other 15,000 Tk must have been the owner's own
    assert trace.resting == {"mule": 20_000}


def test_two_freezes_add_up():
    trace = after_freezes(("23:10", 10_000), ("23:20", 15_000), outflow=30_000)
    assert trace.resting == {"mule": 25_000}
    assert trace.cashed_out == 10_000


def test_each_freeze_counts_only_from_its_own_start():
    trace = after_freezes(("23:10", 10_000), ("23:40", 15_000), outflow=30_000)
    assert trace.resting == {"mule": 10_000}


def test_a_freeze_larger_than_the_stolen_money_changes_nothing_else():
    assert after_freezes(("23:21", 90_000), outflow=50_000).resting == {"mule": 35_000}


def test_a_freeze_does_not_protect_money_that_arrives_later():
    """It holds what is there. A second stolen payment can still run through the account."""
    first = transfer("p1", "victim", "mule", 35_000, "22:54")
    second = transfer("p2", "victim", "mule", 20_000, "23:25")
    moves = [first, second, transfer("atm", "mule", CASH, 20_000, "23:40")]
    frozen = {"mule": [(at("23:21"), 50_000)]}
    trace = trace_all([first, second], views(moves, "mule"), holds=frozen)
    assert trace.cashed_out == 20_000
    assert trace.resting == {"mule": 35_000}


def test_a_freeze_further_down_the_chain_holds_there():
    moves = [
        THEFT,
        transfer("a", "mule", "second", 85_000, "22:55"),
        transfer("atm", "second", CASH, 40_000, "23:30"),
    ]
    frozen = {"second": [(at("23:10"), 60_000)]}
    trace = trace_money(THEFT, views(moves, "mule", "second"), holds=frozen)
    assert trace.resting == {"second": 60_000}
    assert trace.cashed_out == 25_000


def _random_city(seed: int) -> tuple[list[Transfer], list[Transfer]]:
    """A few accounts with busy, tangled, often same-minute transfers."""
    dice = random.Random(seed)
    names = [f"acc{i}" for i in range(8)]
    start = at("20:00")
    moves = []
    for i in range(dice.randint(5, 90)):
        source, target = dice.sample([*names, CASH], 2)
        moves.append(
            replace(
                transfer(f"t{i:03}", source, target, dice.choice([90, 700, 3_000, 20_000, 51_234])),
                at=start + timedelta(minutes=dice.randint(0, 40)),
            )
        )
    reported = [t for t in moves if CASH not in (t.from_account, t.to_account)]
    return moves, dice.sample(reported, min(len(reported), dice.randint(1, 3)))


def test_no_taka_appears_or_disappears_in_three_hundred_random_cities():
    for seed in range(300):
        moves, disputed = _random_city(seed)
        histories = {f"acc{i}": seen_by(f"acc{i}", moves) for i in range(8)}
        trace = trace_all(disputed, histories, max_depth=5)
        total = sum(trace.resting.values()) + trace.cashed_out
        assert total <= sum(t.amount for t in disputed), seed
        refs = [h.transfer.ref for h in trace.hops]
        assert len(refs) == len(set(refs)), seed
        assert all(h.depth <= 5 for h in trace.hops), seed
        if len(disputed) == 1:
            source = disputed[0].from_account
            returned = any(h.transfer.to_account == source for h in trace.hops)
            assert total == disputed[0].amount, seed
            if not returned:
                assert_conserved(trace, disputed[0].amount)


def test_reading_accounts_one_by_one_always_comes_to_an_end():
    """This is how the workflow uses it: fetch what is unexplored and ask again."""
    for seed in range(50):
        moves, disputed = _random_city(seed)
        known: dict = {}
        for _ in range(10):  # there are only eight accounts to read
            trace = trace_all(disputed, known)
            if not trace.unexplored:
                break
            known |= {a: seen_by(a, moves) for a in trace.unexplored}
        assert trace.unexplored == (), seed


def test_frozen_money_stays_and_nothing_gets_lost_in_random_cities():
    """Whatever the city does, a freeze keeps what it caught, and the sum still fits."""
    for seed in range(150):
        moves, disputed = _random_city(seed)
        dice = random.Random(seed)
        since = at("20:00") + timedelta(minutes=dice.randint(0, 40))
        account, amount = f"acc{dice.randrange(8)}", dice.choice([1_000, 15_000, 60_000])
        known = {f"acc{i}": seen_by(f"acc{i}", moves) for i in range(8)}
        so_far = {a: [t for t in rows if t.at <= since] for a, rows in known.items()}
        reported = [t for t in disputed if t.at <= since]

        caught = min(amount, trace_all(reported, so_far).resting.get(account, 0))
        trace = trace_all(disputed, known, holds={account: [(since, amount)]})
        assert trace.resting.get(account, 0) >= caught, seed
        assert sum(trace.resting.values()) + trace.cashed_out <= sum(t.amount for t in disputed), (
            seed
        )
