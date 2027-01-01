"""The five banks as people read them, and how their account ids begin.

Account ids carry their bank in the first two letters. That is what lets us find and
shorten another bank's account id even in the middle of a sentence.
"""

from datetime import timedelta, timezone

from app.domain.models import CITY_OFFICE, Bank

BANK_NAMES = {
    Bank.BCB: "Byte City Bank",
    Bank.DOEL: "Doel Wallet",
    Bank.NEON: "Neon Bank",
    Bank.OHB: "Old Harbour Bank",
    Bank.SKY: "Skyline Bank",
}

BANK_BY_PREFIX = {
    "BC": Bank.BCB,
    "DW": Bank.DOEL,
    "NB": Bank.NEON,
    "OH": Bank.OHB,
    "SK": Bank.SKY,
}

# City Notice 1, rule 1: a document from anyone else has no force.
RULE_ISSUERS = frozenset({*BANK_NAMES, CITY_OFFICE})

CITY_ZONE = timezone(timedelta(hours=6))


def bank_name(bank: str | None) -> str:
    """The full name, or the code itself for anything that is not one of the five."""
    return BANK_NAMES.get(bank, bank or "another bank")
