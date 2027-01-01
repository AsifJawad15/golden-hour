"""Phone numbers disappear; everything an investigation needs stays word for word."""

import json
import logging
from decimal import Decimal

import pytest

from app.observability.logging import JsonFormatter
from app.observability.redaction import RedactionFilter, mask_json, mask_phones, safe_error


@pytest.mark.parametrize(
    "phone",
    [
        "01712345678",
        "01712-345678",
        "01712 345 678",
        "017-1234-5678",
        "01712 - 345678",
        "+8801712345678",
        "+88 01712-345678",
        "+880 1712 345678",
        "8801712345678",
        "008801712345678",
        "(+880) 1712-345678",
        "+88(0)1712-345678",
        "+880 (1712) 345678",
        "01712_345678",
        "01XXX-220871",
        "01xxx220871",
        "০১৭১২৩৪৫৬৭৮",
        "০১৭১২-৩৪৫৬৭৮",
        "+৮৮০১৭১২৩৪৫৬৭৮",
        "০১XXX-২২০৮৭১",
    ],
)
def test_a_phone_number_is_masked_however_it_is_written(phone: str) -> None:
    assert mask_phones(f"call {phone} now") == "call [phone] now"
    assert mask_phones(f"number:{phone}, bhai") == "number:[phone], bhai"


def test_two_numbers_next_to_each_other_are_both_masked() -> None:
    assert mask_phones("01712345678/01812345678") == "[phone]/[phone]"
    assert mask_phones("01712345678-01812345678") == "[phone]-[phone]"


def test_a_number_glued_to_words_is_masked() -> None:
    assert mask_phones("phone01712345678te") == "phone[phone]te"
    assert mask_phones("আমার নম্বর ০১৭১২৩৪৫৬৭৮।") == "আমার নম্বর [phone]।"


@pytest.mark.parametrize(
    "text",
    [
        "TX-7043816",
        "TX-01712345678",
        "NB-4471 and DW-0090 and BC-0171",
        "MSG-909 K-1 A-12 FZ-3 ST-1 AP-2 F-3 BC-C06",
        "85000 Tk, 1,20,000 Tk, 100000000 Tk, 12345678901 Tk",
        "৮৫,০০০ টাকা",
        "2027-01-01T23:10:00+06:00",
        "2027-01-31 5000000",
        "01-12-2027 500 taka",
        "31/01/2027 11:45, 01/12/2027 500000",
        "code 569847",
        "01_12_2027 500 taka, 2027_01_31 5000000",
        "(85000) Tk and (TX-7043816)",
    ],
)
def test_ids_amounts_and_dates_stay_as_they_are(text: str) -> None:
    assert mask_phones(text) == text


def test_nested_values_are_masked_but_the_token_survives() -> None:
    event = {
        "token": "ab01712345678cd",
        "amount": 1712345678,
        "result": {"phone": "anything", "code": "569847"},
        "attachments": [{"name": "01712345678.pdf"}],
        "transfer_ref": None,
    }
    assert mask_json(event) == {
        "token": "ab01712345678cd",
        "amount": 1712345678,
        "result": {"phone": "[phone]", "code": "569847"},
        "attachments": [{"name": "[phone].pdf"}],
        "transfer_ref": None,
    }


def test_characters_the_database_refuses_are_removed() -> None:
    assert mask_json({"text": "a\x00b\ud800"}) == {"text": "ab?"}


def _log_line(name: str, message: str, *args: object, **more: object) -> dict[str, object]:
    """What one log call writes, after the filter and the formatter."""
    record = logging.LogRecord(name, logging.INFO, "x.py", 1, message, args, None)
    vars(record).update(more)
    RedactionFilter().filter(record)
    return json.loads(JsonFormatter().format(record))


def test_a_log_line_has_ids_but_no_phone_and_no_key() -> None:
    line = _log_line(
        "app",
        "called %s with Bearer abc.def and ?key=xyz",
        "01712345678",
        run="r",
        note="0171234 5678",
    )
    assert line["message"] == "called [phone] with Bearer [secret] and ?key=[secret]"
    assert line["run"] == "r"
    assert line["note"] == "[phone]"


def test_a_log_line_shows_what_a_model_call_cost() -> None:
    cost = {
        "purpose": "READ_MESSAGE",
        "model": "some-model",
        "input_tokens": 812,
        "output_tokens": 95,
        "cost_usd": Decimal("0.00012"),
        "latency_ms": 640,
        "ok": True,
    }
    line = _log_line("app", "model call", case="c", message_id="MSG-9", new_field=[1], **cost)
    assert {name: line[name] for name in cost} == cost | {"cost_usd": 0.00012}
    assert (line["case"], line["message_id"], line["new_field"]) == ("c", "MSG-9", [1])


def test_a_log_line_shows_that_something_private_was_left_out() -> None:
    line = _log_line("app", "message read", text="my private message", token="abc")
    assert (line["text"], line["token"]) == ("[hidden]", "[hidden]")


def test_an_access_log_line_has_no_query_string() -> None:
    line = _log_line(
        "uvicorn.access", '%s - "%s %s HTTP/%s" %d', "1.2.3.4", "GET", "/api/x?q=Rahima", "1.1", 200
    )
    assert line["message"] == '1.2.3.4 - "GET /api/x HTTP/1.1" 200'


def test_an_error_keeps_only_its_first_line() -> None:
    error = ValueError("insert failed for 01712345678\n[parameters: ('my private message',)]")
    assert safe_error(error) == "ValueError: insert failed for [phone]"
