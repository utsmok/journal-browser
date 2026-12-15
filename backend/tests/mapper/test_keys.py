"""MapperKeys and the X-Mapper-Keys header."""

import json
from base64 import b64encode

from journal_browser.services.mapper.keys import (
    MapperKeys,
    credential_id,
    parse_keys_header,
)


def encode(data: dict) -> str:
    return b64encode(json.dumps(data).encode()).decode()


def test_parse_full_header() -> None:
    keys = parse_keys_header(encode({"openalex": "oa-key", "semanticscholar": "s2-key"}))
    assert keys.openalex == "oa-key"
    assert keys.semanticscholar == "s2-key"
    assert keys.pubmed is None


def test_parse_empty_and_missing() -> None:
    assert parse_keys_header(None) == MapperKeys()
    assert parse_keys_header("") == MapperKeys()
    assert parse_keys_header("   ") == MapperKeys()


def test_parse_malformed_is_empty_not_error() -> None:
    assert parse_keys_header("not-base64!!") == MapperKeys()
    assert parse_keys_header(b64encode(b"{not json").decode()) == MapperKeys()
    assert parse_keys_header(b64encode(b'{"openalex": 42}').decode()) == MapperKeys()


def test_unknown_sources_ignored() -> None:
    keys = parse_keys_header(encode({"openalex": "oa", "zedlib": "zzz"}))
    assert keys.openalex == "oa"
    assert keys.source_key("zedlib") is None


def test_credential_id_stable_and_never_key() -> None:
    assert credential_id("abc") == credential_id("abc")
    assert credential_id("abc") != credential_id("abd")
    assert len(credential_id("x")) == 16
    assert credential_id("x") != "x"


def test_source_key_and_credential() -> None:
    keys = MapperKeys(openalex="k")
    assert keys.source_key("openalex") == "k"
    assert keys.source_key("crossref") is None
    assert keys.credential_of("openalex") == credential_id("k")
    assert keys.credential_of("pubmed") is None
