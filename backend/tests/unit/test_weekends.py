"""Friday and Saturday are days off. Customers ask about "tomorrow", and nobody may miscount."""

import json
from datetime import datetime

import pytest

from app.domain.city_calendar import days_around
from app.infrastructure.documents.library import PREPARED_LIBRARY
from app.infrastructure.documents.search import make_chunk, split_into_chunks, working_week
from app.infrastructure.llm.reader import prompts

FRIDAY = datetime(2027, 1, 1, 23, 0)
WEEK = make_chunk("M", "Terms", "1. Working days are Sunday to Thursday.")
OTHER = make_chunk("C", "Cards", "1. A new card costs 250 Tk and is sent by courier.")


def test_every_day_around_now_has_its_name_and_date() -> None:
    lines = days_around(FRIDAY).splitlines()
    assert lines[:4] == [
        "Yesterday: Thursday 31 December 2026",
        "Today: Friday 1 January 2027",
        "Tomorrow: Saturday 2 January 2027",
        "The day after tomorrow: Sunday 3 January 2027",
    ]
    assert lines[-1] == "In 8 days: Saturday 9 January 2027"


@pytest.mark.parametrize(
    "question",
    [
        "Is it open the day after tomorrow?",
        "Porshu branch khola?",
        "কাল কি ব্যাংক খোলা থাকবে?",
        "Can I visit a branch tomorrow?",
        "What are the banking timings tomorrow?",
        "Agamikal ki shakha te kaj hobe?",
        "পরশু কি শাখায় লেনদেন হবে?",
    ],
)
def test_a_question_about_opening_finds_the_working_week(question: str) -> None:
    """It shares hardly a word with the sentence that answers it."""
    assert [c.source_id for c in working_week(question, [OTHER, WEEK])] == ["M"]


@pytest.mark.parametrize("bank", ["BCB", "DOEL", "NEON", "OHB", "SKY"])
def test_every_banks_own_papers_tell_its_working_week(bank: str) -> None:
    """With the real library: the chosen passage really names the days."""
    papers = json.loads(PREPARED_LIBRARY.read_text("utf-8"))["documents"]
    own = [
        chunk
        for paper in papers
        if paper["issuer"] == bank and paper.get("body")
        for chunk in split_into_chunks(paper["document_id"], paper["title"], paper["body"])
    ]
    found = " ".join(chunk.text for chunk in working_week("Is it open on Sunday?", own))
    assert "Sunday to Thursday" in " ".join(found.split()) or "রবি থেকে বৃহস্পতিবার" in found


@pytest.mark.parametrize("days", ["Sunday-Thursday", "Sunday \u2013 Thursday", "রবি থেকে বৃহস্পতিবার"])
def test_the_working_week_is_known_however_it_is_written(days: str) -> None:
    paper = make_chunk("M", "Terms", f"1. Working days: {days}.")
    assert working_week("Is it open on Sunday?", [OTHER, paper]) == [paper]


def test_other_questions_do_not_bring_the_working_week() -> None:
    for question in ("What does a new card cost?", "My card was lost today, what now?"):
        assert working_week(question, [OTHER, WEEK]) == []


def test_the_model_is_told_that_a_notice_beats_the_usual_week() -> None:
    assert "A notice about that very date beats the usual week" in prompts.ANSWER
