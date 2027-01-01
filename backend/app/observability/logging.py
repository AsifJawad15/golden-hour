"""One JSON object per line on standard output, with the ids needed to follow a case.

Write `log.info("freeze requested", extra={"run": ..., "case": ..., "event": ...})`.
Everything in `extra` becomes a field, so nothing disappears silently. That includes what a
language model call cost: purpose, model, input_tokens, output_tokens, cost_usd, latency_ms,
ok, and llm_calls and outcome for a finished case.

Never put a customer's message, a name, a token or a key there. As a second line of defence,
phone numbers are masked here and fields with such names show `[hidden]`.
"""

import json
import logging
import sys
import traceback
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from app.observability.redaction import RedactionFilter, mask_json, safe_error

_STANDARD_FIELDS = frozenset(vars(logging.makeLogRecord({}))) | {
    "message",
    "asctime",
    "color_message",
}


# The ids to follow and what it cost come first and in this order, so lines are easy to compare.
_FIRST = (
    *("run", "case", "message_id", "event", "action"),
    *("purpose", "model", "input_tokens", "output_tokens", "cost_usd", "latency_ms", "ok"),
    *("llm_calls", "outcome"),
)
_PRIVATE = frozenset(
    {"text", "payload", "body", "prompt", "customer_name", "token", "key", "api_key", "password"}
)
HIDDEN = "[hidden]"


class JsonFormatter(logging.Formatter):
    """Turns a log record into one line of JSON."""

    def format(self, record: logging.LogRecord) -> str:
        """Standard fields, then ids and cost, then everything else from `extra`."""
        line: dict[str, Any] = {
            "at": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra = {k: v for k, v in vars(record).items() if k not in _STANDARD_FIELDS}
        extra = {name: extra[name] for name in _FIRST if name in extra} | extra
        line |= mask_json({k: HIDDEN if k in _PRIVATE else v for k, v in extra.items()})
        if record.exc_info and record.exc_info[1]:
            error = record.exc_info[1]
            line["error"] = safe_error(error)
            # Where it happened, without the error's own text, which may quote a message.
            line["trace"] = [
                f"{frame.filename}:{frame.lineno} {frame.name}"
                for frame in traceback.extract_tb(error.__traceback__)
            ]
        return json.dumps(line, ensure_ascii=False, default=_as_json)


def _as_json(value: Any) -> Any:
    """Costs are Decimals; as numbers they can be added up by whatever reads the log."""
    return float(value) if isinstance(value, Decimal) else str(value)


def configure_logging(level: int = logging.INFO) -> None:
    """Call once when the app starts. Takes over the loggers uvicorn has set up for itself."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactionFilter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
    # At INFO these write every URL, and a language model's URL can hold its key.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
