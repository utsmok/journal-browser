"""Mapper key redaction in application logs."""

import io
import json
import logging
from collections.abc import Iterator

import pytest

from journal_browser.logging_setup import (
    JsonFormatter,
    RedactingFormatter,
    configure_logging,
    redact,
)


def test_mapper_keys_header_redacted() -> None:
    out = redact("X-Mapper-Keys: eyNrZXk6InYifQ ignored")
    assert "eyNrZXk6InYifQ" not in out
    assert "X-Mapper-Keys:***" in out


def test_api_key_style_secrets_redacted() -> None:
    assert redact("api_key=abc123 x") == "api_key=*** x"
    assert redact("apiKey: abc123") == "apiKey:***"
    assert redact("x-api-key: abc123") == "x-api-key:***"
    assert redact("mapper_keys=abc123") == "mapper_keys=***"


def test_json_mapper_keys_redacted() -> None:
    out = redact('{"x-mapper-keys": "eyJvIjoxfQ", "q": 1}')
    assert "eyJvIjoxfQ" not in out
    assert '"q": 1' in out


def test_bearer_tokens_redacted() -> None:
    assert "sk-admin" not in redact("Authorization: Bearer sk-admin")


def test_base64_bearer_tokens_fully_redacted() -> None:
    auth_out = redact("Authorization: Bearer abc+def/ghi=")
    bare_out = redact("Bearer abc+def/ghi=")
    json_out = redact('{"authorization": "Bearer abc+def/ghi=", "q": 1}')

    for out in (auth_out, bare_out, json_out):
        assert "abc" not in out
        assert "+def/ghi=" not in out
    assert bare_out == "Bearer ***"
    assert json.loads(json_out) == {"authorization": "***", "q": 1}


def test_normal_log_lines_survive() -> None:
    line = "mapper lookup done in 40ms doi=10.1234/x"
    assert redact(line) == line


@pytest.fixture
def isolated_loggers() -> Iterator[None]:
    """Snapshot and restore logger handlers, formatters, and filters."""
    names = ("", "uvicorn", "uvicorn.error", "uvicorn.access", "journal_browser")
    saved = {
        name: (
            list(lg.handlers),
            {h: (h.formatter, list(h.filters)) for h in lg.handlers},
            list(lg.filters),
            lg.level,
        )
        for name in names
        for lg in (logging.getLogger(name),)
    }
    try:
        yield
    finally:
        for name, (handlers, handler_state, filters, level) in saved.items():
            lg = logging.getLogger(name)
            lg.handlers[:] = handlers
            lg.filters[:] = filters
            lg.setLevel(level)
            for h, (formatter, h_filters) in handler_state.items():
                h.setFormatter(formatter)
                h.filters[:] = h_filters


def _capture_app_stream(
    monkeypatch: pytest.MonkeyPatch,
    log_format: str,
) -> io.StringIO:
    monkeypatch.setenv("JB_LOG_FORMAT", log_format)
    app_logger = logging.getLogger("journal_browser")
    app_logger.handlers.clear()
    configure_logging()
    stream = io.StringIO()
    handler = app_logger.handlers[0]
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(stream)
    return stream


def test_configure_logging_text_mode_redacts_tracebacks_and_exception_args(
    monkeypatch: pytest.MonkeyPatch,
    isolated_loggers: None,
) -> None:
    stream = _capture_app_stream(monkeypatch, "text")
    child = logging.getLogger("journal_browser.tests.redaction")

    err = RuntimeError(
        "upstream failed: https://api.example.test/works?api_key=TEST_INERT_KEY_12345"
    )
    try:
        raise err
    except RuntimeError:
        child.info("mapper openalex key check failed", exc_info=True)
        child.exception("mapper exception helper")

    child.info("core search failed for %s: %s", "10.1234/test", err)
    child.info("bearer failed: %s", ValueError("Authorization: Bearer abc+def/ghi="))
    child.info("served %d rows in %.2f s", 42, 1.25)
    child.info("named %(count)d %(doi)s", {"count": 7, "doi": "doi=10.1234/x"})
    child.info("stack check api_key=TEST_INERT_KEY_12345", stack_info=True)

    output = stream.getvalue()
    assert "TEST_INERT_KEY_12345" not in output
    assert "+def/ghi=" not in output
    assert "api_key=***" in output
    assert "INFO [-] mapper openalex key check failed" in output
    assert "INFO [-] served 42 rows in 1.25 s" in output
    assert "INFO [-] named 7 doi=10.1234/x" in output


def test_configure_logging_json_mode_redacts_tracebacks_and_exception_args(
    monkeypatch: pytest.MonkeyPatch,
    isolated_loggers: None,
) -> None:
    stream = _capture_app_stream(monkeypatch, "json")
    child = logging.getLogger("journal_browser.tests.redaction_json")

    err = RuntimeError(
        "upstream failed: https://api.example.test/works?api_key=TEST_INERT_KEY_12345"
    )
    try:
        raise err
    except RuntimeError:
        child.info("mapper openalex key check failed", exc_info=True)

    child.info("core search failed for %s: %s", "10.1234/test", err)
    child.info("served %d rows", 12)
    child.info("stack check", stack_info=True)

    raw_output = stream.getvalue()
    assert "TEST_INERT_KEY_12345" not in raw_output

    lines = [json.loads(line) for line in raw_output.strip().splitlines()]
    assert len(lines) == 4

    exc_payload = lines[0]
    assert set(exc_payload.keys()) == {"ts", "level", "logger", "message", "request_id", "exc"}
    assert "api_key=***" in exc_payload["exc"]
    assert "TEST_INERT_KEY_12345" not in exc_payload["exc"]

    arg_payload = lines[1]
    assert set(arg_payload.keys()) == {"ts", "level", "logger", "message", "request_id"}
    assert "api_key=***" in arg_payload["message"]
    assert "TEST_INERT_KEY_12345" not in arg_payload["message"]

    assert lines[2]["message"] == "served 12 rows"
    assert "stack" in lines[3]


def test_configure_logging_idempotent_and_wraps_uvicorn_handlers(
    monkeypatch: pytest.MonkeyPatch,
    isolated_loggers: None,
) -> None:
    monkeypatch.setenv("JB_LOG_FORMAT", "text")
    uv_logger = logging.getLogger("uvicorn.error")
    uv_stream = io.StringIO()
    uv_handler = logging.StreamHandler(uv_stream)
    uv_handler.setFormatter(logging.Formatter("UVICORN %(levelname)s: %(message)s"))
    uv_logger.handlers[:] = [uv_handler]

    app_logger = logging.getLogger("journal_browser")
    app_logger.handlers.clear()

    configure_logging()
    configure_logging()

    assert len(app_logger.handlers) == 1
    assert isinstance(app_logger.handlers[0].formatter, RedactingFormatter)
    assert app_logger.handlers[0].formatter._wrapped is None

    assert len(uv_logger.handlers) == 1
    uv_fmt = uv_logger.handlers[0].formatter
    assert isinstance(uv_fmt, RedactingFormatter)
    assert not isinstance(uv_fmt._wrapped, RedactingFormatter)

    err = RuntimeError("upstream api_key=TEST_INERT_KEY_12345")
    try:
        raise err
    except RuntimeError:
        uv_logger.error("request failed: %s", err, exc_info=True)

    uv_output = uv_stream.getvalue()
    assert uv_output.startswith("UVICORN ERROR: ")
    assert "TEST_INERT_KEY_12345" not in uv_output
    assert "api_key=***" in uv_output

    # Switching to JSON mode upgrades existing handlers in place without duplicating them.
    monkeypatch.setenv("JB_LOG_FORMAT", "json")
    configure_logging()
    configure_logging()
    assert len(app_logger.handlers) == 1
    assert isinstance(app_logger.handlers[0].formatter, JsonFormatter)
    assert len(uv_logger.handlers) == 1
    assert isinstance(uv_logger.handlers[0].formatter, JsonFormatter)
