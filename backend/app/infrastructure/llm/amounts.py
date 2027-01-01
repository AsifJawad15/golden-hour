"""Finds sums of money in Bangla, Banglish and English text, without a model.

People write the same sum as "20 hajar", "২০,০০০", "20k", "bish hajar" or "twenty thousand",
and Bangla adds its own fractions: "der lakh" is 150,000 and "sare 12 hajar" is 12,500.
An amount decides which transfer a caller means, so a model's figure is only kept when this
parser, or the digits themselves, support it.

Numbers that are not money (ids, phone numbers, codes, dates, times, years) are left out.
"""

import re
import unicodedata
from dataclasses import dataclass

from app.infrastructure.llm.text import latin_digits, words
from app.observability.redaction import mask_phones


def _in_order(text: str) -> list[str]:
    """A list written as one readable string."""
    return text.split()


_BANGLA_ONE_TO_99 = _in_order(
    "এক দুই তিন চার পাঁচ ছয় সাত আট নয় দশ এগারো বারো তেরো চৌদ্দ পনেরো ষোলো সতেরো আঠারো উনিশ "
    "বিশ একুশ বাইশ তেইশ চব্বিশ পঁচিশ ছাব্বিশ সাতাশ আটাশ ঊনত্রিশ ত্রিশ একত্রিশ বত্রিশ তেত্রিশ "
    "চৌত্রিশ পঁয়ত্রিশ ছত্রিশ সাঁইত্রিশ আটত্রিশ ঊনচল্লিশ চল্লিশ একচল্লিশ বিয়াল্লিশ "
    "তেতাল্লিশ চুয়াল্লিশ পঁয়তাল্লিশ ছেচল্লিশ সাতচল্লিশ আটচল্লিশ ঊনপঞ্চাশ পঞ্চাশ একান্ন "
    "বাহান্ন তিপ্পান্ন চুয়ান্ন পঞ্চান্ন ছাপ্পান্ন সাতান্ন আটান্ন ঊনষাট ষাট একষট্টি বাষট্টি "
    "তেষট্টি চৌষট্টি পঁয়ষট্টি ছেষট্টি সাতষট্টি আটষট্টি ঊনসত্তর সত্তর একাত্তর বাহাত্তর "
    "তিয়াত্তর চুয়াত্তর পঁচাত্তর ছিয়াত্তর সাতাত্তর আটাত্তর ঊনআশি আশি একাশি বিরাশি তিরাশি "
    "চুরাশি পঁচাশি ছিয়াশি সাতাশি আটাশি ঊননব্বই নব্বই একানব্বই বিরানব্বই তিরানব্বই চুরানব্বই "
    "পঁচানব্বই ছিয়ানব্বই সাতানব্বই আটানব্বই নিরানব্বই"
)

# Banglish has no fixed spelling, so each number lists the common ones.
_BANGLISH: dict[int, str] = {
    1: "ek",
    2: "dui du",
    3: "tin teen",
    4: "char chaar",
    5: "pach panch pas paach",
    6: "choy chhoy choi soy chhoi",
    7: "sat saat shat",
    8: "at aat",
    9: "noy noi",
    10: "dosh dos doshh",
    11: "egaro",
    12: "baro",
    13: "tero",
    14: "choddo chouddo",
    15: "ponero ponro panero",
    16: "sholo solo",
    17: "sotero shotero",
    18: "atharo",
    19: "unish",
    20: "bish bis kuri",
    21: "ekush",
    22: "baish",
    25: "pochish pochis pocish pachish",
    30: "trish tris tirish",
    35: "poytrish pointrish poitrish",
    40: "chollish chollis challish",
    45: "poytallish poitallish",
    50: "ponchash ponchas panchash",
    55: "ponchanno",
    60: "shaat shait",
    65: "poyshotti",
    70: "shottor sottor",
    75: "pochattor pochattur",
    80: "ashi asi",
    85: "pochashi panchashi",
    90: "nobboi nobbui",
    95: "ponchanobboi",
}
_ENGLISH_ONES = _in_order(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
)
_ENGLISH_TENS = _in_order("twenty thirty forty fifty sixty seventy eighty ninety")


def _nfkc(text: str) -> str:
    """One spelling for letters that Unicode can write in two ways, such as ড়."""
    return unicodedata.normalize("NFKC", text)


_WORDS: dict[str, float] = (
    {_nfkc(word): value for value, word in enumerate(_BANGLA_ONE_TO_99, start=1)}
    | {word: value for value, group in _BANGLISH.items() for word in group.split()}
    | {word: value for value, word in enumerate(_ENGLISH_ONES, start=1)}
    | {word: 10 * value for value, word in enumerate(_ENGLISH_TENS, start=2)}
    | {_nfkc(word): 2 for word in ("দু",)}
)
# "der lakh": the fraction is the number.
_FRACTIONS: dict[str, float] = {
    _nfkc(word): value
    for value, group in {
        1.5: "der derh ded দেড়",
        2.5: "arai aray arhai adhai aarai আড়াই",
        0.5: "adha half আধা",
    }.items()
    for word in group.split()
}
# "sare 12 hajar": the fraction is added to the number that follows.
_ADDED: dict[str, float] = {
    _nfkc(word): value
    for value, group in {
        0.5: "sare share saare sarhe shaare সাড়ে",
        0.25: "sowa shoa shoya sowaa সোয়া",
        -0.25: "poune pone পৌনে",
    }.items()
    for word in group.split()
}
_UNITS: tuple[tuple[int, re.Pattern[str]], ...] = (
    (10_000_000, re.compile(r"(koti|crores?|কোটি)(r|er|র|ির)?")),
    (100_000, re.compile(r"(lakhs?|lacs?|lak|lokkho|লাখ|লক্ষ)(er|ta|ের|টা)?")),
    (1_000, re.compile(r"(ha[jz]a+r|ha[jz]r|thousands?|হাজার)(er|ta|ের|টা)?")),
    (100, re.compile(r"(sho|shoo|shoto|hundred|শ|শো|শত)")),
)
_CURRENCY = re.compile(r"(taka+(r|ta|gula|guli)?|tk|bdt|৳|টাকা(র|টা|গুলো|টার)?)")
_CURRENCY_BEFORE = re.compile(r"(tk|bdt|৳)")
_FUSED_HUNDREDS = re.compile(r"(.+?)(sho|shoo|শো|শত|শ)")

_GROUPED = r"\d{1,3}(?:,\d{2,3})*,\d{3}"
_NUMBER = rf"(?:{_GROUPED}|\d+)(?:\.\d+)?"
_TOKEN = re.compile(
    rf"(?P<number>{_NUMBER})(?P<k>k\b)?|(?P<word>[a-z]+|[\u0980-\u09ff]+|৳)|(?P<break>\S)"
)
# Digits that are never money. Replaced by a full stop, which ends any phrase around them.
_NOT_MONEY = re.compile(
    r"""
      [a-z]{1,5}-\d+                        # ids such as a transfer reference
    | \d{4}-\d{1,2}-\d{1,2}                 # dates
    | \d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}
    | \d{1,2}:\d{2}(?::\d{2})?              # times
    | \d+(?:\.\d+)?\s*%
    """,
    re.VERBOSE,
)
_LABEL_BEFORE = words(
    "code otp pin number no nombor nambar nid gd card ref id account acc ac helpline কোড পিন "
    "নম্বর নং নাম্বার জিডি কার্ড হিসাব"
)
_COUNTED_AFTER = words(
    "bar times time din days day ghonta hours hour minute minutes min jon people bochor "
    "years year tarikh tarik tar tay বার দিন ঘণ্টা মিনিট জন বছর তারিখ টার টায়"
)
_LARGEST_PLAIN = 9_999_999  # a longer row of digits without commas is an id, not a sum


@dataclass(frozen=True, slots=True)
class _Token:
    """A number, a word or a break in the text."""

    kind: str  # NUMBER | WORD | BREAK
    text: str
    value: float = 0.0
    grouped: bool = False


def amounts_in(text: str) -> tuple[int, ...]:
    """Every sum in the text, in the order it is written, without repeats."""
    tokens = _tokens(text)
    found: list[int] = []
    at = 0
    while at < len(tokens):
        value, after = _with_units(tokens, at) or _without_units(tokens, at) or (0, at + 1)
        if value > 0:
            found.append(value)
        at = after
    return tuple(dict.fromkeys(found))


def is_supported(text: str, amount: int) -> bool:
    """True when the text states this amount, in words, with a unit or as plain digits."""
    if amount <= 0:
        return False
    digits = (token.value for token in _tokens(text) if token.kind == "NUMBER")
    return amount in amounts_in(text) or amount in digits


def _tokens(text: str) -> list[_Token]:
    """Cuts the text into numbers and words, without digits that are not money."""
    clean = _nfkc(latin_digits(mask_phones(text))).lower()
    clean = _NOT_MONEY.sub(" . ", clean)
    tokens: list[_Token] = []
    for match in _TOKEN.finditer(clean):
        if number := match["number"]:
            value = float(number.replace(",", ""))
            tokens.append(_Token("NUMBER", number, value, grouped="," in number))
            if match["k"]:
                tokens.append(_Token("WORD", "thousand"))
        elif word := match["word"]:
            fused = _FUSED_HUNDREDS.fullmatch(word)
            if fused and fused[1] in _WORDS:  # "pachsho" is "pach" + "sho"
                tokens += [_Token("WORD", fused[1]), _Token("WORD", "sho")]
            else:
                tokens.append(_Token("WORD", word))
        elif match["break"] != "-":  # "twenty-five thousand" is one number
            tokens.append(_Token("BREAK", match["break"]))
    return tokens


def _with_units(tokens: list[_Token], at: int) -> tuple[int, int] | None:
    """Reads "1 lakh 20 hajar 500": parts with ever smaller units, added together."""
    total, smallest_unit = 0.0, float("inf")
    while quantity := _quantity(tokens, at):
        value, after = quantity
        unit = _unit(tokens, after)
        if unit is None or unit >= smallest_unit:
            if total and unit is None and _is_remainder(tokens, at, after, value, smallest_unit):
                total, at = total + value, after
            break
        total, smallest_unit, at = total + value * unit, unit, after + 1
    return (round(total), at) if total else None


def _quantity(tokens: list[_Token], at: int) -> tuple[float, int] | None:
    """A number in digits or words, with a Bangla fraction if there is one."""
    word = _word(tokens, at)
    if word in _FRACTIONS:
        return _FRACTIONS[word], at + 1
    added = _ADDED.get(word, 0.0)
    if added:
        at += 1
    if at >= len(tokens):
        return None
    token = tokens[at]
    if token.kind == "NUMBER":
        return token.value + added, at + 1
    value = _WORDS.get(token.text)
    if value is None or token.kind != "WORD":
        return None
    following = _word(tokens, at + 1)
    if token.text in _ENGLISH_TENS and following in _ENGLISH_ONES[:9]:  # "twenty five"
        return value + _WORDS[following] + added, at + 2
    return value + added, at + 1


def _is_remainder(
    tokens: list[_Token], at: int, after: int, value: float, smallest_unit: float
) -> bool:
    """The 500 in "20 hajar 500 taka", but not the 2 in "20 hajar 2 bar"."""
    if tokens[at].kind != "NUMBER" or value >= smallest_unit:
        return False
    return _is_currency(tokens, after) or (value >= 100 and not _is_counted(tokens, after))


def _without_units(tokens: list[_Token], at: int) -> tuple[int, int] | None:
    """A bare number. Needs the word taka next to it, or must look like a sum by itself."""
    quantity = _quantity(tokens, at)
    if quantity is None:
        return None
    value, after = quantity
    spelled = tokens[at].kind == "WORD"
    if value != int(value) or _is_counted(tokens, after):
        return None
    if _is_currency(tokens, after) and (value >= 10 or not spelled):
        return int(value), after + 1
    if spelled:
        return None
    before = _word(tokens, at - 1)
    if _CURRENCY_BEFORE.fullmatch(before):
        return int(value), after
    looks_like_a_sum = 1_000 <= value <= _LARGEST_PLAIN and not _is_year(tokens[at])
    if tokens[at].grouped or (looks_like_a_sum and before not in _LABEL_BEFORE):
        return int(value), after
    return None


def _is_year(token: _Token) -> bool:
    """2026 is a year unless it is written as 2,026."""
    return not token.grouped and 1950 <= token.value <= 2050


def _word(tokens: list[_Token], at: int) -> str:
    """The word at a position, or "" when there is a number, a break or nothing."""
    return tokens[at].text if 0 <= at < len(tokens) and tokens[at].kind == "WORD" else ""


def _unit(tokens: list[_Token], at: int) -> int | None:
    """The value of a word such as hajar or lakh, if it is one."""
    word = _word(tokens, at)
    return next((value for value, pattern in _UNITS if word and pattern.fullmatch(word)), None)


def _is_currency(tokens: list[_Token], at: int) -> bool:
    """True for taka and its other spellings."""
    return bool(_CURRENCY.fullmatch(_word(tokens, at)))


def _is_counted(tokens: list[_Token], at: int) -> bool:
    """True when the number counts times, days or people."""
    return _word(tokens, at) in _COUNTED_AFTER


_MINUTE = re.compile(r"minutes?|mins?|মিনিট(ের|ে)?")
_HOUR = re.compile(r"hours?|ghontar?|ঘণ্টা(র|য়)?|ঘন্টা(র|য়)?")
_ARTICLES = ("a", "an")  # "half an hour"


def numbers_in(text: str) -> set[int]:
    """Every whole number the text states, in digits or words. Used to check rules."""
    tokens = _tokens(text)
    stated = {token.value for token in tokens if token.kind == "NUMBER"}
    spelled = {_WORDS[token.text] for token in tokens if token.text in _WORDS}
    return {int(v) for v in stated | spelled if v == int(v)} | set(amounts_in(text))


def minutes_in(text: str) -> tuple[int, ...]:
    """Lengths of time in minutes: "30 minutes", "2 hours", "half an hour", "আধা ঘণ্টা"."""
    tokens = _tokens(text)
    found = []
    for at in range(len(tokens)):
        if (quantity := _quantity(tokens, at)) is None:
            continue
        value, after = quantity
        unit = _word(tokens, after + 1 if _word(tokens, after) in _ARTICLES else after)
        if _MINUTE.fullmatch(unit):
            found.append(round(value))
        elif _HOUR.fullmatch(unit):
            found.append(round(value * 60))
    return tuple(dict.fromkeys(found))
