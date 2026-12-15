"""Mapper key redaction in application logs."""

from journal_browser.logging_setup import redact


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


def test_normal_log_lines_survive() -> None:
    line = "mapper lookup done in 40ms doi=10.1234/x"
    assert redact(line) == line
