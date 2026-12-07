import contextvars
import copy
import json
import logging
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone

from starlette.responses import JSONResponse

# One dict per request. Handlers that run on a thread pool worker get a copy
# of the context, so they can't replace the dict, but they can still write
# into it (that's how the user id reaches the request line).
_current_request: contextvars.ContextVar[dict | None] = contextvars.ContextVar("current_request", default=None)

SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
MAX_LOGGED_PATH = 200
REQUEST_FIELDS = ("method", "path", "status", "duration_ms", "user_id")

request_log = logging.getLogger("carvault.request")
error_log = logging.getLogger("carvault.errors")

_default_record_factory = logging.getLogRecordFactory()


def _record_with_request_id(*args, **kwargs):
    record = _default_record_factory(*args, **kwargs)
    current = _current_request.get()
    record.request_id = current["id"] if current else None
    return record


logging.setLogRecordFactory(_record_with_request_id)


def set_user(user_id) -> None:
    current = _current_request.get()
    if current is not None:
        current["user_id"] = str(user_id)


def printable(text: str, limit: int = MAX_LOGGED_PATH) -> str:
    # The path arrives percent-decoded, so "%0a" is a real line break that
    # could start a fake log line. Escape it, and anything else unprintable.
    return text[:limit].encode("unicode_escape").decode("ascii")


def mask_email(email: str) -> str:
    local, at, domain = email.partition("@")
    if not at or not local:
        return "***"
    shown = local[:2] if len(local) >= 4 else local[:1]
    return f"{shown}***@{domain}"


class TextFormatter(logging.Formatter):
    def __init__(self):
        super().__init__("%(asctime)s %(levelname)-7s %(name)s [%(request_id)s] %(message)s")

    def format(self, record):
        if getattr(record, "request_id", None) is None:
            record = copy.copy(record)
            record.request_id = "-"
        return super().format(record)


class JsonFormatter(logging.Formatter):
    def format(self, record):
        line = {
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }
        for field in REQUEST_FIELDS:
            if hasattr(record, field):
                line[field] = getattr(record, field)
        if record.exc_info:
            line["exception"] = self.formatException(record.exc_info)
        return json.dumps(line, default=str)


def setup_logging() -> None:
    environment = os.getenv("ENVIRONMENT", "development")
    log_format = os.getenv("LOG_FORMAT") or ("text" if environment == "development" else "json")

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if log_format == "json" else TextFormatter())

    root = logging.getLogger()
    root.handlers = [handler]
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    root.setLevel(level if level in logging.getLevelNamesMapping() else logging.INFO)

    # Our request line replaces uvicorn's access log, which has no request id.
    logging.getLogger("uvicorn.access").disabled = True


class RequestLogMiddleware:
    """Give every request an id, send it back as X-Request-ID, and log one line when it ends."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        request_id = incoming if SAFE_REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex
        current = {"id": request_id, "user_id": None}
        token = _current_request.set(current)

        method, path = scope["method"], printable(scope["path"])
        status = 500
        response_started = False
        started = time.perf_counter()

        async def send_with_id(message):
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                headers = list(message.get("headers", [])) + [(b"x-request-id", request_id.encode())]
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            error_log.exception("unhandled error on %s %s", method, path)
            if response_started:
                raise
            # Answer here rather than letting Starlette's outer error handler do
            # it, so the 500 carries the id the user needs to report the problem.
            response = JSONResponse(
                status_code=500,
                content={
                    "error": "Internal server error",
                    "message": "Something went wrong on our end. Quote the request id if you contact support.",
                    "request_id": request_id,
                },
            )
            await response(scope, receive, send_with_id)
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 1)
            # Uptime pings hit /health every few minutes; keep them out of the normal log.
            level = logging.DEBUG if path == "/health" else logging.INFO
            user_id = current["user_id"]
            message = f"{method} {path} {status} {duration_ms}ms" + (f" user={user_id}" if user_id else "")
            request_log.log(
                level,
                message,
                extra={
                    "method": method,
                    "path": path,
                    "status": status,
                    "duration_ms": duration_ms,
                    "user_id": user_id,
                },
            )
            _current_request.reset(token)
