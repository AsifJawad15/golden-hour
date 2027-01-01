"""Small text tools shared by the reader, the answer checks and the document checks.

Everything a model returns is compared with the source text. Both sides go through the
same normalisation first, because people and models write the same thing differently:
Bangla or Latin digits, composed or decomposed letters, Markdown, curly quotes, line breaks.
"""

import re
import unicodedata

from app.domain.models import Bank, Language

BANK_PREFIXES: dict[str, Bank] = {
    "BC": Bank.BCB,
    "DW": Bank.DOEL,
    "NB": Bank.NEON,
    "OH": Bank.OHB,
    "SK": Bank.SKY,
}


def words(text: str) -> frozenset[str]:
    """A word list written as one readable string."""
    return frozenset(text.split())


_LATIN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_PLAIN_PUNCTUATION = str.maketrans(
    {"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-", "\u200c": "", "\u200d": ""}
)
_INLINE_MARKS = re.compile(r"[*`]+")  # inside a sentence: "a **trace**." is "a trace."
_BLOCK_MARKS = re.compile(r"[#|>]+")  # headings and table cells
_THOUSANDS_COMMA = re.compile(r"(?<=\d),(?=\d{2,3})")
_TRANSFER_REF = re.compile(r"(?<![A-Za-z0-9])TX[\s-]{0,2}(\d{4,})", re.IGNORECASE)
_ACCOUNT_ID = re.compile(
    rf"(?<![A-Za-z0-9])({'|'.join(BANK_PREFIXES)})[\s-]{{0,2}}(\d{{3,}})(?!\d)", re.IGNORECASE
)
_BANGLA_LETTER = re.compile(r"[\u0980-\u09ff]")
_LATIN_LETTER = re.compile(r"[A-Za-z]")

# Frequent small words. They tell Banglish from English far better than nouns do, because
# Banglish borrows English nouns freely ("account", "payment", "transfer").
BANGLISH_WORDS = words(
    "ami amar amr amake apni apnar apnara amra tumi tar tader uni oni se ke keu kar kake ki "
    "kee keno kobe kokhon kothay koto kivabe kibhabe kemne kon eta ota eita oita ei oi er "
    "theke thika thake diye die niye nite dite jonno kore korse koreche korchi korbo korben "
    "koren korte hobe hoise hoyeche hoy hoi hochhe hocche gese geche gelo chole nai nei na "
    "hoyni ache achhe ase chilo silo bole bolse bollo bolen boleche dise diyeche dilam diben "
    "din den nise niyeche pathaisi pathaise pathiyeche pathailam pathano taka takar ekta "
    "ekjon ekhon ekhoni kal aj ajke rate shokale bikale bhai vai apu sir doya please "
    "taratari kisu kichu shob sob ar o jodi kintu karon tai tahole lagbe lage parbo pari "
    "parchi jabe jay dhonnobad bhalo ebong porjonto "
    "onujayi thakbe khola bondho paben pabe apnader jehetu sathe moddhe"
)
ENGLISH_WORDS = words(
    "the a an is are was were be been have has had do does did i my me we our you your he "
    "she it his her they them this that these those of to from in on at for with without and "
    "or but not no if when what how why where who which can could will would should may must "
    "there any all some please as by about into than then so just"
)


def latin_digits(text: str) -> str:
    """Turns Bangla digits into Latin ones and leaves the rest alone."""
    return text.translate(_LATIN_DIGITS)


def plain(text: str) -> str:
    """The comparison form: same characters, no Markdown, single spaces, lower case."""
    text = unicodedata.normalize("NFKC", text).translate(_PLAIN_PUNCTUATION)
    text = _BLOCK_MARKS.sub(" ", _INLINE_MARKS.sub("", latin_digits(text)))
    text = _THOUSANDS_COMMA.sub("", text)
    return " ".join(text.casefold().split())


def contains(source: str, excerpt: str) -> bool:
    """True when the excerpt stands word for word in the source."""
    wanted = plain(excerpt)
    return bool(wanted) and wanted in plain(source)


def transfer_refs_in(text: str) -> tuple[str, ...]:
    """Every transfer id in the text, in one spelling: TX- and digits."""
    found = _TRANSFER_REF.findall(latin_digits(text))
    return tuple(dict.fromkeys(f"TX-{digits}" for digits in found))


def account_ids_in(text: str) -> tuple[str, ...]:
    """Every account id in the text, recognised by its bank's prefix."""
    found = _ACCOUNT_ID.findall(latin_digits(text))
    return tuple(dict.fromkeys(f"{bank.upper()}-{digits}" for bank, digits in found))


def is_mostly_bangla(text: str) -> bool:
    """True when a good part of the letters are Bangla."""
    bangla = len(_BANGLA_LETTER.findall(text))
    return bangla > 0 and bangla >= 0.4 * (bangla + len(_LATIN_LETTER.findall(text)))


def small_words(text: str) -> tuple[int, int]:
    """How many Banglish and how many English function words the text has."""
    found = re.findall(r"[a-z]+", text.lower())
    return sum(w in BANGLISH_WORDS for w in found), sum(w in ENGLISH_WORDS for w in found)


def detect_language(text: str) -> Language:
    """Decided by code, not by a model: the answer must come back in the same script."""
    if is_mostly_bangla(text):
        return Language.BANGLA
    banglish, english = small_words(text)
    return Language.BANGLISH if banglish > english else Language.ENGLISH


def shorten(text: str, limit: int) -> str:
    """One line of at most `limit` characters."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
