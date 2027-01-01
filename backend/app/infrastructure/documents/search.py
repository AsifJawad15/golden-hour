"""Finds the passages that may answer a question: a small BM25 search, in this process.

A hundred documents do not need a search service. Each document is cut at its headings, and
the pieces are ranked by the words they share with the question. Three things make it work
for our three scripts:

- light stemming for English and Bangla endings ("branches", "শাখার"),
- a small glossary, so "khulte", "open" and "খোলা" find each other,
- the title and the heading count extra, because they say what a piece is about.
"""

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.infrastructure.llm.text import BANGLISH_WORDS, ENGLISH_WORDS, plain, words

LONGEST_CHUNK = 1_200  # characters
TITLE_WEIGHT = 2  # the document's title and the heading of the piece
GLOSSARY_WEIGHT = 0.6  # a translated word is a weaker hint than the word itself
MOST_PER_DOCUMENT = 3
K1, B = 1.4, 0.6  # BM25: how fast repeats stop counting, and how much length matters

_HEADING = re.compile(r"^\s{0,3}(?:#{1,4}\s+.+|\d{1,2}\.\s+[A-Z][^.]{2,70})$")
_TOKEN = re.compile(r"[a-z0-9]+|[\u0980-\u09ff]+")
_ENGLISH_ENDINGS = ("ings", "ing", "ies", "ed", "es", "s", "e")
_BANGLA_ENDINGS = tuple(
    plain(ending)
    for ending in (
        "বেন", "বে", "গুলোর", "গুলো", "গুলির", "গুলি", "টিতে", "টাতে", "টির", "টার", "দের",
        "টি", "টা", "কে", "তে", "ের", "রা", "র", "ে",
    )
)  # fmt: skip
_SHORTEST_STEM = 3
_BANGLA_SMALL_WORDS = words(
    "আমি আমার আমাকে আপনি আপনার কি কী কে এই ও এর এবং বা না হয় হবে আছে করে করা করতে জন্য থেকে একটি "
    "যে তা সে তার কোনো কত যদি হলে আর দিয়ে নিয়ে"
)

# Everyday banking words in English, Bangla and Banglish. Words on one line mean the same.
_GLOSSARY = """
fee fees charge charges cost চার্জ ফি খরচ মাশুল khoroch
card cards কার্ড kard
lost lose stolen হারানো হারিয়ে hariye harai haraise
limit maximum সীমা সর্বোচ্চ shima sima
withdraw withdrawal cash তোলা উত্তোলন নগদ tola tulte tulbo
deposit জমা joma
open opening খোলা খুলতে khola khulte khulbo khulbe
close closed closing বন্ধ bondho
branch branches শাখা shakha
hours time schedule সময় সময়সূচি somoy shomoy koyta kokhon
holiday eid ছুটি ঈদ chuti
year নববর্ষ বছর noboborsho bochor
loan borrow borrowing ঋণ লোন rin dhar
complaint complain অভিযোগ obhijog ovijog
document documents paper papers কাগজ কাগজপত্র নথি kagoj kagojpotro
identity nid passport পরিচয়পত্র এনআইডি porichoypotro
agent এজেন্ট ejent
offer cashback অফার ক্যাশব্যাক
interest profit সুদ মুনাফা sud munafa
statement certificate সনদ স্টেটমেন্ট sonod
address move moving ঠিকানা thikana shore
app version update অ্যাপ সংস্করণ songskoron
pin password পিন পাসওয়ার্ড
salary payroll বেতন beton
shop merchant business দোকান ব্যবসা dokan bebsha
insurance cover claim বীমা bima
locker লকার
dead died deceased death মৃত মারা mrito mara
dormant inactive নিষ্ক্রিয় nishkriyo
student শিক্ষার্থী ছাত্র chatro chhatro
child children kid son daughter minor junior নাবালক শিশু ছেলে মেয়ে baccha shishu chele meye
send transfer payment পাঠানো লেনদেন pathano pathate lenden
balance ব্যালেন্স
delivery deliver ডেলিভারি
privacy information তথ্য গোপনীয়তা tottho
friday শুক্রবার shukrobar jumma
saturday শনিবার shonibar
sunday রবিবার robibar
monday সোমবার shombar
closed close বন্ধ bondho bandho
working কার্যদিবস karjodibosh
number নম্বর nombor
new নতুন notun
account wallet অ্যাকাউন্ট একাউন্ট হিসাব ওয়ালেট hishab
"""


@dataclass(frozen=True, slots=True)
class Chunk:
    """One piece of a document or a notice, ready to be ranked."""

    source_id: str
    title: str
    text: str
    words: Counter[str]  # stem -> how often, the title included
    length: int


# Words of a question about when a place is open. Too many is harmless: it only adds a passage.
_OPENING = {
    plain(word)
    for word in words(
        "open opens opened closed hours timing timings holiday weekend working counter "
        "friday saturday sunday khola "
        "bondho bandho chuti shukrobar shonibar robibar খোলা খুলবে বন্ধ ছুটি শুক্রবার শনিবার রবিবার কাউন্টার"
    )
}
# "Can I visit a branch tomorrow?" has no word for open, but names a day and a place.
_SOME_DAY = {
    plain(word)
    for word in words(
        "today tomorrow kal kalke agamikal porshu parshu aj ajke আজ আজকে কাল কালকে আগামীকাল পরশু"
    )
}
_PLACES = {
    plain(word)
    for word in words(
        "branch bank banking office shakha shakhay shakhate শাখা শাখায় শাখাতে ব্যাংক ব্যাংকে অফিস অফিসে"
    )
}
_DAY = (
    r"(?:(?:sun|mon|tues|wednes|thurs|fri|satur)day|"
    r"(?:রবি|সোম|মঙ্গল|বুধ|বৃহস্পতি|শুক্র|শনি)(?:বার)?)"
)
_WORKING_WEEK = re.compile(
    rf"{_DAY}\s*(?:to|till|until|থেকে|[-\u2013\u2014])\s*{_DAY}", re.IGNORECASE
)
_PLACE = "branch counter open hours working days শাখা কাউন্টার খোলা কার্যদিবস"


def working_week(question: str, own_chunks: Sequence[Chunk]) -> list[Chunk]:
    """Where the customer's own bank says on which days it works, if the question needs it.

    "Is it open the day after tomorrow?" shares hardly a word with "Working days are Sunday to
    Thursday", so the ordinary search misses it. Here only pieces that name such days count.
    """
    asked = set(_TOKEN.findall(plain(question)))
    if not (asked & _OPENING or (asked & _SOME_DAY and asked & _PLACES)):
        return []
    stating = [chunk for chunk in own_chunks if _WORKING_WEEK.search(chunk.text)]
    return best_chunks(_PLACE, stating, 2) or stating[:1]


def split_into_chunks(source_id: str, title: str, body: str) -> list[Chunk]:
    """Cuts one document into pieces that can be ranked."""
    return [make_chunk(source_id, title, piece) for piece in _pieces(body)]


def make_chunk(source_id: str, title: str, text: str) -> Chunk:
    """Counts the words of one piece, with extra weight for its title and heading."""
    counted = Counter(_stems(text))
    length = sum(counted.values())
    first_line = text.split("\n", 1)[0]
    heading = first_line if _HEADING.match(first_line) else ""
    for stem in _stems(f"{title}\n{heading}"):
        counted[stem] += TITLE_WEIGHT
    return Chunk(source_id, title, text, counted, length)


def best_chunks(question: str, chunks: Sequence[Chunk], limit: int) -> list[Chunk]:
    """The best matches first. Chunks without a single shared word are left out."""
    ranked = sorted(
        zip(scores(question, chunks), chunks, strict=True), key=lambda pair: pair[0], reverse=True
    )
    found: list[Chunk] = []
    per_source: Counter[str] = Counter()
    for score, chunk in ranked:
        if score <= 0 or len(found) == limit:
            break
        if per_source[chunk.source_id] < MOST_PER_DOCUMENT:
            per_source[chunk.source_id] += 1
            found.append(chunk)
    return found


def scores(question: str, chunks: Sequence[Chunk]) -> list[float]:
    """The BM25 score of each chunk: rare shared words count more, long chunks count less.

    Each asked word counts once, at its best match. Otherwise a paper that says the same
    thing in two languages would beat one that says it once.
    """
    asked = _query(question)
    if not chunks or not asked:
        return [0.0] * len(chunks)
    average = sum(chunk.length for chunk in chunks) / len(chunks) or 1.0
    rarity = {
        stem: math.log(1 + len(chunks) / (1 + sum(stem in chunk.words for chunk in chunks)))
        for spellings in asked
        for stem in spellings
    }
    return [
        sum(
            max(
                weight * rarity[stem] * _saturated(chunk.words[stem], chunk.length, average)
                for stem, weight in spellings.items()
            )
            for spellings in asked
        )
        for chunk in chunks
    ]


def _saturated(count: int, length: int, average: float) -> float:
    """BM25's damping: the tenth repeat of a word adds far less than the second."""
    return count * (K1 + 1) / (count + K1 * (1 - B + B * length / average))


def _query(question: str) -> list[dict[str, float]]:
    """For each asked word, its spellings in all three scripts and what each is worth.

    A word that only repeats an earlier one in another language joins that one.
    """
    asked: list[dict[str, float]] = []
    for stem in dict.fromkeys(_stems(question)):
        known = next((spellings for spellings in asked if stem in spellings), None)
        if known is None:
            known = dict.fromkeys(_RELATED.get(stem, ()), GLOSSARY_WEIGHT)
            asked.append(known)
        known[stem] = 1.0
    return asked


def _stems(text: str) -> list[str]:
    """The words that carry meaning, without small words and endings."""
    return [
        _stem(token)
        for token in _TOKEN.findall(plain(text))
        if token not in ENGLISH_WORDS
        and token not in BANGLISH_WORDS
        and token not in _BANGLA_SMALL_WORDS
    ]


def _stem(token: str) -> str:
    """Cuts one common ending, so "branches" and "branch" count as the same word."""
    endings: Iterable[str] = _ENGLISH_ENDINGS if token.isascii() else _BANGLA_ENDINGS
    for ending in endings:
        if token.endswith(ending) and len(token) - len(ending) >= _SHORTEST_STEM:
            return token[: -len(ending)]
    return token


def _related_words() -> dict[str, tuple[str, ...]]:
    """Turns the glossary into: word -> all words that mean the same."""
    related: dict[str, tuple[str, ...]] = {}
    for line in _GLOSSARY.strip().splitlines():
        group = tuple(dict.fromkeys(_stem(token) for token in _TOKEN.findall(plain(line))))
        for stem in group:
            related[stem] = (*related.get(stem, ()), *group)
    return related


_RELATED = _related_words()


def _pieces(body: str) -> list[str]:
    """Cuts at headings, then cuts long sections between lines, repeating the heading."""
    sections: list[list[str]] = [[]]
    for line in body.splitlines():
        if _HEADING.match(line) and any(part.strip() for part in sections[-1]):
            sections.append([])
        sections[-1].append(line)
    pieces: list[str] = []
    for section in sections:
        heading = section[0].strip() if section and _HEADING.match(section[0]) else ""
        piece = ""
        for line in section:
            if len(piece) + len(line) > LONGEST_CHUNK and piece.strip():
                pieces.append(piece)
                piece = f"{heading}\n" if heading else ""
            piece += f"{line.rstrip()}\n"
        pieces.append(piece)
    return [piece.strip() for piece in pieces if piece.strip()]
