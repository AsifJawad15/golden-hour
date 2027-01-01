"""Measures how well messages are read, over the invented set in tests/llm/reading_cases.json.

    .venv/Scripts/python scripts/check_reading.py                 # with the models, about a minute
    .venv/Scripts/python scripts/check_reading.py --rules         # the fallback without a model
    .venv/Scripts/python scripts/check_reading.py --only orders   # cases with this in the name

Prints every miss, then accuracy for each field, the time per call and the list price. All
calls run at once and share the limiter, so this costs one model call for each case. Run it
after changing a prompt, and before raising its version.
"""

import argparse
import asyncio
import json
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from statistics import median
from typing import Any

import httpx

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.application.ports import CallContext  # noqa: E402
from app.config import Settings  # noqa: E402
from app.domain.models import Bank, Caller, Claim  # noqa: E402
from app.infrastructure.llm.reader import LlmReader  # noqa: E402
from app.infrastructure.llm.recorder import MemoryRecorder  # noqa: E402
from app.infrastructure.llm.router import build_router  # noqa: E402

CASES = BACKEND / "tests" / "llm" / "reading_cases.json"
CALLER = Caller("C-0", "Test Caller", Bank.BCB, ("BC-0001",))
PATIENCE_SECONDS = 75.0  # longer than in the service: here the minute's limit is waited out


@dataclass(frozen=True, slots=True)
class Result:
    """One case: what was read, and for each expected field whether it was right."""

    name: str
    claim: Claim
    fields: dict[str, bool]
    expected: dict[str, Any]


def judge(claim: Claim, expected: dict[str, Any]) -> dict[str, bool]:
    """Compares only the fields a case cares about. Lists may contain more than expected."""
    right: dict[str, bool] = {}
    for field, value in expected.items():
        if field == "first_amount":
            right[field] = claim.amounts[:1] == (value,)
        elif field == "people":  # Bangla endings may hang on to a name
            right[field] = all(any(want in name for name in claim.people) for want in value)
        elif isinstance(value, list):
            right[field] = set(value) <= set(getattr(claim, field))
        else:
            right[field] = getattr(claim, field) == value
    return right


def found(claim: Claim, field: str) -> object:
    """What the reader said for a field of a case."""
    return claim.amounts if field == "first_amount" else getattr(claim, field)


async def main(use_models: bool, only: str) -> None:
    """Reads all chosen cases and prints the report."""
    settings = Settings(_env_file=BACKEND / ".env")
    if not use_models:
        settings = settings.model_copy(update={"gemini_api_key": "", "groq_api_key": ""})
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    cases = [case for case in cases if only in case["name"]]
    calls = MemoryRecorder()
    async with httpx.AsyncClient() as http:
        reader = LlmReader(build_router(settings, http, calls, total_seconds=PATIENCE_SECONDS))
        urgent = CallContext(urgent=True)
        claims = await asyncio.gather(
            *(reader.read_message(case["text"], CALLER, None, urgent) for case in cases)
        )
    results = [
        Result(case["name"], claim, judge(claim, case["expect"]), case["expect"])
        for case, claim in zip(cases, claims, strict=True)
    ]
    report(results, calls)


def report(results: Sequence[Result], calls: MemoryRecorder) -> None:
    """Misses first, because they are what one has to look at."""
    asked, right = Counter[str](), Counter[str]()
    for result in results:
        for field, is_right in result.fields.items():
            asked[field] += 1
            right[field] += is_right
            if not is_right:
                said = found(result.claim, field)
                print(f"MISS {result.name}: {field} {said!s}, expected {result.expected[field]}")
    print(f"\nread by {dict(Counter(result.claim.read_by for result in results))}")
    for field in asked:
        print(f"{field:20} {right[field]:3}/{asked[field]}")
    print(
        f"{'everything right':20} {sum(all(r.fields.values()) for r in results):3}/{len(results)}"
    )
    good = sorted(call.latency_ms for call in calls.calls if call.error is None)
    if good:
        slowest = good[ceil(0.95 * len(good)) - 1]
        print(f"latency: half under {median(good):.0f} ms, 95% under {slowest} ms")
        print(f"cost: ${calls.total_usd:f} for {len(calls.calls)} calls at list price")
    failed = Counter(f"{call.model}: {call.error}" for call in calls.calls if call.error)
    print(f"failed calls: {dict(failed) or 'none'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Measure how well messages are read.")
    parser.add_argument("--rules", action="store_true", help="measure the fallback, no model")
    parser.add_argument("--only", default="", help="only cases with this text in their name")
    arguments = parser.parse_args()
    asyncio.run(main(not arguments.rules, arguments.only))
