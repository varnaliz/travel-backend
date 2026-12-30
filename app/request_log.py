"""Logs one line for every request, and gives each request an id."""

import logging
import time
from uuid import uuid4

from starlette.datastructures import MutableHeaders

from app.errors import error_response
from app.logs import log_event, request_details


class RequestLogMiddleware:
    """Like a servlet Filter in Java: it wraps every request."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid4().hex
        details = {"request_id": request_id}
        token = request_details.set(details)
        status, started = None, time.perf_counter()

        async def send_with_id(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        error = None
        try:
            await self.app(scope, receive, send_with_id)
        except Exception as unexpected:
            error = unexpected
            if status is not None:
                raise  # the reply has already started, so it cannot be replaced
            reply = error_response(500, "internal_error", "Something went wrong.")
            await reply(scope, receive, send_with_id)
        finally:
            # Docker checks /health every few seconds. Log it only when it fails.
            if scope["path"] != "/health" or status != 200:
                log_request(scope, details, status, started, error)
            request_details.reset(token)


def log_request(scope, details: dict, status: int | None, started: float, error) -> None:
    failed = error is not None or status is None or status >= 500
    log_event(
        "request_finished",
        logging.ERROR if failed else logging.INFO,
        error=error,
        method=scope["method"],
        path=scope["path"][:200],
        status=status,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
        **details,
    )
