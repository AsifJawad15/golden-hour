"""Sums of money as people in Byte City write them, in three scripts."""

import pytest

from app.infrastructure.llm.amounts import amounts_in, is_supported


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("20 hajar taka gese", (20_000,)),
        ("20hajar", (20_000,)),
        ("2 lakh taka lottery", (200_000,)),
        ("১২,০০০ টাকা চলে গেছে", (12_000,)),
        ("85k", (85_000,)),
        ("1.5k niyeche", (1_500,)),
        ("der lakh taka", (150_000,)),
        ("sare 12 hajar", (12_500,)),
        ("sare tin lakh", (350_000,)),
        ("arai hajar taka", (2_500,)),
        ("poune dui lakh", (175_000,)),
        ("sowa 2 lakh", (225_000,)),
        ("দেড় লাখ টাকা", (150_000,)),
        ("সাড়ে বারো হাজার", (12_500,)),
        ("পঁয়ত্রিশ হাজার টাকার মাল", (35_000,)),
        ("bish hajar", (20_000,)),
        ("pachsho taka", (500,)),
        ("পাঁচশো টাকা", (500,)),
        ("dui hajar panch sho taka", (2_500,)),
        ("1,30,000 taka", (130_000,)),
        ("130,000 Tk", (130_000,)),
        ("1 lakh 20 hajar", (120_000,)),
        ("1 lakh 20 hajar 500 taka", (120_500,)),
        ("এক লাখ বিশ হাজার", (120_000,)),
        ("twenty five thousand taka", (25_000,)),
        ("twenty-five thousand", (25_000,)),
        ("two lakh", (200_000,)),
        ("Tk 500", (500,)),
        ("৳750", (750,)),
        ("5000/- disi", (5_000,)),
        ("churi hoise, 85000. Uni kadtesen", (85_000,)),
        ("18,500 taka has been stolen", (18_500,)),
        ("2.5 lakh", (250_000,)),
        ("20-25 hajar", (25_000,)),
        ("prothome 5 hajar, pore 7 hajar", (5_000, 7_000)),
    ],
)
def test_reads_sums_in_every_script(text: str, expected: tuple[int, ...]) -> None:
    assert amounts_in(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "TX-1234567 er taka",
        "account NB-4321",
        "call me at 01712-345678",
        "code 482913 disi",
        "GD no 1234",
        "রাত 11:30 থেকে",
        "31/12/2026 tarikhe",
        "2026 shale account khulsi",
        "ami at ta kaj kori",
        "20 bar phone disi",
        "ek taka o nai",
        "1234567890123 NID",
        "hajar hajar taka",
    ],
)
def test_numbers_that_are_not_money_are_left_out(text: str) -> None:
    assert amounts_in(text) == ()


def test_a_count_after_a_sum_is_not_added_to_it() -> None:
    assert amounts_in("20 hajar 2 bar katse") == (20_000,)


def test_a_model_figure_needs_support_in_the_text() -> None:
    text = "amar 20 hajar taka gese"
    assert is_supported(text, 20_000)
    assert not is_supported(text, 25_000)
    assert not is_supported(text, 0)
