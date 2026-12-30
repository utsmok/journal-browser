"""Structured logging for the API and harvest jobs.

Three pieces, all stdlib-only:

- A request-ID context variable and filter: every log line carries the
  request that produced it (see RequestObservabilityMiddleware in main.py).
  Inbound X-Request-ID headers are honored and echoed on the response;
  anything else gets a fresh id.
- A redaction filter: password/token/secret-looking substrings never reach
  the log, in plain or JSON form.
- A JSON formatter, selected with JB_LOG_FORMAT=json, for compose log
  drivers that prefer one-line JSON. Default is human-readable text with
  the request id in brackets.

Call configure_logging() once at process start (the app factory does;
harvest entrypoints can too). Safe to call repeatedly.
"""

import json
import logging
import os
import re
import uuid
from collections.abc import Mapping
from contextvars import ContextVar
from types import TracebackType

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")

#: Header the middleware honors/echoes. Keep in sync with the CORS
#: expose_headers list in main.py.
REQUEST_ID_HEADER = "x-request-id"

DEFAULT_TEXT_FORMAT = "%(levelname)s [%(request_id)s] %(message)s"

_ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None] | tuple[None, None, None]

_SECRET_KEY_RE = re.compile(
    r"(?i)((?<![\w-])(?:[a-z0-9_-]*[_-])?"
    r"(?:password|passwd|secret|token|api[_-]?key|authorization|mapper[_-]?keys))"
    r"\s*([=:])\s*\S+"
)
_SECRET_JSON_RE = re.compile(
    r'(?i)"((?:[a-z0-9_-]*-)?(?:password|passwd|secret|token|api[_-]?key|authorization|mapper[_-]?keys))"'
    r'\s*:\s*"[^"]*"'
)
_BEARER_RE = re.compile(r'(?i)\bbearer\s+[^\s"\']+')


def redact(message: str) -> str:
    """Mask credential-looking substrings: key=value pairs, JSON fields,
    and Bearer tokens."""
    message = _BEARER_RE.sub("Bearer ***", message)
    message = _SECRET_KEY_RE.sub(r"\1\2***", message)
    return _SECRET_JSON_RE.sub(r'"\1": "***"', message)


def new_request_id() -> str:
    """Short id that is unique enough to grep a request across services."""
    return uuid.uuid4().hex[:16]


class RequestContextFilter(logging.Filter):
    """Attach the current request id (or '-') to every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_ctx.get()
        return True


class RedactionFilter(logging.Filter):
    """Scrub credential-looking substrings from the rendered message."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(str(record.msg))
        # Redact only str args; stringifying non-str args (ints for %d, etc.)
        # breaks lazy %-formatting at emit time. A mapping stored as args
        # (logging's single-dict convention) must stay a mapping, or %-style
        # rendering breaks; only its string values are redacted. Rendered
        # messages are redacted again by formatters.
        if isinstance(record.args, Mapping):
            record.args = {
                k: redact(v) if isinstance(v, str) else v for k, v in record.args.items()
            }
        elif record.args:
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


class RedactingFormatter(logging.Formatter):
    """Formatter that redacts rendered messages, exception tracebacks, and
    stack traces. Can format directly or wrap an existing Formatter."""

    def __init__(
        self,
        fmt: str | None = None,
        datefmt: str | None = None,
        wrapped: logging.Formatter | None = None,
    ) -> None:
        super().__init__(fmt=fmt, datefmt=datefmt)
        self._wrapped = wrapped

    def formatException(self, ei: _ExcInfo) -> str:
        text = (
            self._wrapped.formatException(ei)
            if self._wrapped is not None
            else super().formatException(ei)
        )
        return redact(text)

    def formatStack(self, stack_info: str) -> str:
        text = (
            self._wrapped.formatStack(stack_info)
            if self._wrapped is not None
            else super().formatStack(stack_info)
        )
        return redact(text)

    def format(self, record: logging.LogRecord) -> str:
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if self._wrapped is not None:
            rendered = self._wrapped.format(record)
            if record.exc_text:
                record.exc_text = redact(record.exc_text)
            return redact(rendered)
        return redact(super().format(record))


class JsonFormatter(logging.Formatter):
    """One JSON object per line: ts, level, logger, message, request_id."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
            "request_id": getattr(record, "request_id", "-"),
        }
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        elif record.exc_text:
            payload["exc"] = redact(record.exc_text)
        if record.stack_info:
            payload["stack"] = redact(self.formatStack(record.stack_info))
        return json.dumps(payload, ensure_ascii=False)


def _apply_redacting_formatter(handler: logging.Handler, fmt: str) -> None:
    if fmt == "json":
        if not isinstance(handler.formatter, JsonFormatter):
            handler.setFormatter(JsonFormatter())
        return
    current = handler.formatter
    if isinstance(current, RedactingFormatter):
        return
    if current is None:
        handler.setFormatter(RedactingFormatter())
    elif isinstance(current, JsonFormatter):
        handler.setFormatter(RedactingFormatter(DEFAULT_TEXT_FORMAT))
    else:
        handler.setFormatter(RedactingFormatter(wrapped=current))


def configure_logging() -> None:
    """Install the redaction + request-id filters and, when
    JB_LOG_FORMAT=json, the JSON formatter, on the app and uvicorn
    loggers. Idempotent: existing handlers are upgraded in place instead of
    duplicated."""
    fmt = os.environ.get("JB_LOG_FORMAT", "text").strip().lower()
    # uvicorn installs handlers on its own loggers only, so app records would
    # otherwise die at the root logger's lastResort WARNING handler (root has
    # no handlers) and app INFO lines would never emit in any mode.
    app_logger = logging.getLogger("journal_browser")
    if not app_logger.handlers:
        handler = logging.StreamHandler()
        if fmt == "json":
            handler.setFormatter(JsonFormatter())
        else:
            handler.setFormatter(RedactingFormatter(DEFAULT_TEXT_FORMAT))
        app_logger.addHandler(handler)
    app_logger.setLevel(logging.INFO)

    for logger_name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "journal_browser"):
        logger_obj = logging.getLogger(logger_name)
        for filter_cls in (RequestContextFilter, RedactionFilter):
            if not any(isinstance(f, filter_cls) for f in logger_obj.filters):
                logger_obj.addFilter(filter_cls())
        for handler in logger_obj.handlers:
            if not any(isinstance(f, RequestContextFilter) for f in handler.filters):
                handler.addFilter(RequestContextFilter())
            if not any(isinstance(f, RedactionFilter) for f in handler.filters):
                handler.addFilter(RedactionFilter())
            _apply_redacting_formatter(handler, fmt)
