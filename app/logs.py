"""Structured logs: one JSON object per line, so that they can be searched by field.

Use log_event("booking_confirmed", booking_id=...) for anything worth finding later.
Never log passwords, tokens or email addresses. Ids are enough to find the rest.
"""

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime

from pydantic.alias_generators import to_camel

logger = logging.getLogger("app.events")

# What we know about the request being handled. Like MDC in Java, but it also works
# with async code. None outside a request, for example in the worker.
request_details: ContextVar[dict | None] = ContextVar("request_details", default=None)


def add_to_request(**fields) -> None:
    """Add fields to the line that is logged when the current request finishes."""
    details = request_details.get()
    if details is not None:
        details.update(fields)


def log_event(event: str, level: int = logging.INFO, error=None, **fields) -> None:
    """Pass `error` to include where in the code an exception happened."""
    logger.log(level, event, exc_info=error, extra={"fields": fields})


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        time = datetime.fromtimestamp(record.created, UTC)
        line = {
            "time": time.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname.lower(),
        }
        fields = getattr(record, "fields", None)
        # Our own events have a fixed name. Libraries write free text.
        line["message" if fields is None else "event"] = record.getMessage()

        details = request_details.get() or {}
        for name in ("request_id", "customer_id"):
            if name in details:
                line[to_camel(name)] = details[name]
        for name, value in (fields or {}).items():
            line[to_camel(name)] = value
        if record.exc_info:
            line["exception"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False, default=str)
