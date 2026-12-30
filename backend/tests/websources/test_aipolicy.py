"""aipolicy tests: the robots agent-group parser (RFC 9309 precedence),
the aipref Content-Usage and RSL License rules, the TDMRep JSON/headers/
meta readers, ai.txt, the registrable-host derivation, and probe_host
against fixture files. Nothing here touches the network.
"""

import asyncio
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from journal_browser.harvest.ai_policies import _http_fetcher, derive_hosts
from journal_browser.identifiers import registrable_host
from websources import retry as retry_module
from websources.aipolicy import client as aipolicy_client
from websources.aipolicy import probe_host
from websources.aipolicy.parse import (
    ai_txt_summary,
    parse_robots,
    parse_tdm_headers,
    parse_tdm_meta,
    parse_tdmrep_json,
)
from websources.core import RawPayload, ResourceRef

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "websources" / "aipolicy"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text()


# ── robots.txt agent groups ────────────────────────────────────────────


def test_specific_group_beats_star_group():
    robots = "User-agent: *\nDisallow: /\n\nUser-agent: GPTBot\nAllow: /\n"
    assert parse_robots(robots)["verdicts"]["gptbot"] == "allow"
    # CCBot has no group of its own: the * group answers.
    assert parse_robots(robots)["verdicts"]["ccbot"] == "disallow"


def test_verdict_for_root_is_disallow_when_group_disallows_root():
    robots = "User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n"
    assert parse_robots(robots)["verdicts"]["gptbot"] == "disallow"


def test_agent_without_any_group_answers_none():
    robots = "User-agent: Googlebot\nDisallow: /\n"
    verdicts = parse_robots(robots)["verdicts"]
    assert verdicts["gptbot"] is None
    assert verdicts["ccbot"] is None


def test_longest_path_match_wins_and_allow_breaks_ties():
    robots = "User-agent: GPTBot\nDisallow: /\nAllow: /\n"
    assert parse_robots(robots)["verdicts"]["gptbot"] == "allow"
    robots = "User-agent: GPTBot\nAllow: /$\nDisallow: /\n"
    # "/" matches both "/$" (anchored, length 2) and "/" (length 1).
    assert parse_robots(robots)["verdicts"]["gptbot"] == "allow"


def test_wildcard_and_anchor_matching():
    robots = "User-agent: GPTBot\nDisallow: /*.pdf$\nAllow: /\n"
    # "/" is not a pdf; the root itself stays allowed.
    assert parse_robots(robots)["verdicts"]["gptbot"] == "allow"
    robots = "User-agent: GPTBot\nDisallow: /private*\nAllow: /\n"
    assert parse_robots(robots)["verdicts"]["gptbot"] == "allow"


def test_case_insensitive_tokens_and_comments():
    robots = "# note\nUser-agent: gptbot\nDISALLOW: /\n\nUser-Agent: *\nALLOW: /\n"
    assert parse_robots(robots)["verdicts"]["gptbot"] == "disallow"


def test_consecutive_user_agent_lines_share_one_group():
    robots = "User-agent: GPTBot\nUser-agent: CCBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n"
    verdicts = parse_robots(robots)["verdicts"]
    assert verdicts["gptbot"] == "disallow"
    assert verdicts["ccbot"] == "disallow"
    assert verdicts["claudebot"] == "allow"


def test_real_springer_fixture_blocks_all_four_bots():
    parsed = parse_robots(_fixture("robots-springer.txt"))
    bots = parsed["verdicts"]
    assert bots["gptbot"] == "disallow"
    assert bots["ccbot"] == "disallow"
    assert bots["google-extended"] == "disallow"
    assert bots["claudebot"] == "disallow"
    # The giant * group allows the root (Allow: /$ outranks Disallow: /).
    assert bots["*"] == "allow"


def test_real_wiley_fixture_leaves_bots_to_the_star_group():
    bots = parse_robots(_fixture("robots-wiley.txt"))["verdicts"]
    assert bots["gptbot"] == "allow"
    assert bots["claudebot"] == "allow"
    assert bots["*"] == "allow"


def test_real_elsevier_fixture_star_group_allows_root():
    bots = parse_robots(_fixture("robots-elsevier.txt"))["verdicts"]
    assert bots["gptbot"] == "allow"
    assert bots["ccbot"] == "allow"
    assert bots["*"] == "allow"


# ── aipref Content-Usage + RSL License ────────────────────────────────


def test_content_usage_lines_parse_with_optional_path():
    robots = (
        "User-agent: *\n"
        "Allow: /\n"
        "Content-Usage: train-ai=n\n"
        "Content-Usage: /open/ ai-use=y, search=y\n"
    )
    usage = parse_robots(robots)["content_usage"]
    assert usage == [
        {"path": None, "train-ai": "n"},
        {"path": "/open/", "ai-use": "y", "search": "y"},
    ]


def test_content_usage_unknown_labels_and_params_pass_through():
    robots = "User-agent: *\nContent-Usage: train-ai=n; comment=x, future-label=y\n"
    usage = parse_robots(robots)["content_usage"]
    assert usage == [{"path": None, "train-ai": "n", "future-label": "y"}]


def test_rsl_license_line_is_global():
    parsed = parse_robots(_fixture("robots-rslstandard.txt"))
    assert parsed["rsl_license_url"] == "https://rslstandard.org/license.xml"


def test_license_inside_a_group_is_still_found():
    robots = "User-agent: *\nDisallow: /\nLicense: https://example.com/license.xml\n"
    assert parse_robots(robots)["rsl_license_url"] == "https://example.com/license.xml"


# ── TDMRep ─────────────────────────────────────────────────────────────


def test_tdmrep_json_elsevier_fixture():
    reservation, policy = parse_tdmrep_json(_fixture("tdmrep-elsevier.json"))
    assert reservation == "reserved"
    assert policy == "https://www.elsevier.com/tdm/tdmrep-policy.json"


def test_tdmrep_json_first_rule_answers_when_no_root_rule():
    # The spec's example: no rule covers "/", so the first rule stands in
    # (reserved, no policy URL on that rule).
    assert parse_tdmrep_json(_fixture("tdmrep-multi.json")) == ("reserved", None)


def test_tdmrep_json_bare_object_is_accepted_leniently():
    assert parse_tdmrep_json('{"tdm-reservation": 0}') == ("open", None)


def test_tdmrep_json_garbage_is_silently_unset():
    assert parse_tdmrep_json("not json") == (None, None)
    assert parse_tdmrep_json('{"location": "/", "tdm-reservation": 9}') == (None, None)


def test_tdm_headers():
    assert parse_tdm_headers({"tdm-reservation": "1", "tdm-policy": "https://x/p"}) == (
        "reserved",
        "https://x/p",
    )
    assert parse_tdm_headers({"tdm-reservation": "0"}) == ("open", None)
    assert parse_tdm_headers({}) == (None, None)


def test_tdm_meta_tags():
    html = (
        '<head><meta name="tdm-reservation" content="1"/>'
        '<meta name="tdm-policy" content="https://m/policy"></head>'
    )
    assert parse_tdm_meta(html) == ("reserved", "https://m/policy")
    assert parse_tdm_meta('<meta name="TDM-Reservation" content="0">') == ("open", None)
    assert parse_tdm_meta("<p>no tags</p>") == (None, None)


# ── ai.txt ─────────────────────────────────────────────────────────────


def test_ai_txt_summary():
    summary = ai_txt_summary(_fixture("ai-txt-example.txt"))
    assert summary is not None
    assert summary.startswith("This site's textual content")
    assert "tdm@example.com" in summary


def test_ai_txt_summary_empty_or_comment_only():
    assert ai_txt_summary("# only comments\n\n") is None
    assert ai_txt_summary("") is None


def test_ai_txt_summary_cut_to_max_chars():
    long = "word " * 100
    summary = ai_txt_summary(long)
    assert summary is not None and len(summary) <= 200


# ── host derivation ────────────────────────────────────────────────────


def test_registrable_host():
    assert registrable_host("https://onlinelibrary.wiley.com/journal/x") == "wiley.com"
    assert registrable_host("https://www.wiley.com") == "wiley.com"
    assert registrable_host("https://journals.co.uk/path") == "journals.co.uk"
    assert registrable_host("https://www.example.co.uk/a") == "example.co.uk"
    assert registrable_host("https://192.168.0.1/") is None
    assert registrable_host("not a url") is None  # no scheme, no hostname
    assert registrable_host("") is None
    assert registrable_host(None) is None


def test_derive_hosts_majority_and_tie_break():
    rows = [
        (1, "https://onlinelibrary.wiley.com/journal/a", None),
        (1, "https://www.wiley.com/b", None),
        (1, None, "https://api.wiley.com/c"),  # DOAJ homepage wins per journal
    ]
    universe = derive_hosts(rows)
    assert universe.publisher_hosts == {1: "wiley.com"}
    assert universe.journal_hosts == set()


def test_derive_hosts_tie_breaks_alphabetically():
    rows = [(7, "https://zeta.com/j", None), (7, "https://alpha.com/j", None)]
    assert derive_hosts(rows).publisher_hosts == {7: "alpha.com"}


def test_derive_hosts_journal_on_its_own_host():
    rows = [
        (5, "https://platform.example.com/j1", None),
        (5, "https://ownjournal.org", None),
    ]
    universe = derive_hosts(rows)
    # Registrable hosts: platform.example.com reduces to example.com.
    assert universe.publisher_hosts == {5: "example.com"}
    assert universe.journal_hosts == {"ownjournal.org"}


def test_derive_hosts_without_publisher_row():
    rows = [(None, "https://solo.example.org", None)]
    universe = derive_hosts(rows)
    assert universe.publisher_hosts == {}
    assert universe.journal_hosts == {"example.org"}


def test_derive_hosts_ignores_journal_without_homepage():
    universe = derive_hosts([(None, None, None), (3, "", None)])
    assert universe.publisher_hosts == {}
    assert universe.journal_hosts == set()


# ── probe_host over fixture files ──────────────────────────────────────


class _FixtureFetcher:
    """Answers every URL from a per-path map; unknown paths 404."""

    def __init__(self, by_path: dict[str, str | bytes], fail_paths: tuple[str, ...] = ()):
        self.by_path = by_path
        self.fail_paths = fail_paths

    async def __call__(self, ref: ResourceRef) -> RawPayload:
        path = ref.url.split(".com", 1)[-1] or "/"
        if path in self.fail_paths:
            raise ConnectionError("boom")
        body = self.by_path.get(path, b"")
        from datetime import UTC, datetime

        return RawPayload(
            ref=ref,
            body=body.encode() if isinstance(body, str) else body,
            status=200 if body else 404,
            content_type="text/plain",
            etag=None,
            last_modified=None,
            fetched_at=datetime.now(UTC),
            headers={"tdm-reservation": "0"},
        )


def _run(host, fetcher):
    return asyncio.run(probe_host(host, fetcher))


def test_probe_host_parses_all_sources():
    fetcher = _FixtureFetcher(
        {
            "/robots.txt": "User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n",
            "/.well-known/tdmrep.json": _fixture("tdmrep-elsevier.json"),
            "/": "<html><body>hi</body></html>",
            "/ai.txt": _fixture("ai-txt-example.txt"),
        }
    )
    probe = _run("elsevier.com", fetcher)
    assert probe.robots_bots["gptbot"] == "disallow"
    assert probe.robots_bots["claudebot"] == "allow"
    assert probe.tdm_reservation == "reserved"
    assert probe.tdm_source == "json"
    assert probe.ai_txt_present is True
    assert probe.http_statuses == {
        "robots_txt": 200,
        "tdmrep_json": 200,
        "ai_txt": 200,
        "homepage": 200,
    }
    assert probe.error is None
    assert probe.has_facts is True


def test_probe_host_ignores_a_binary_ai_txt():
    fetcher = _FixtureFetcher(
        {"/robots.txt": "User-agent: *\nAllow: /\n", "/ai.txt": b"\x1b\x00\x8f binary"}
    )
    probe = _run("example.com", fetcher)
    assert not probe.ai_txt_present
    assert probe.ai_txt_summary is None


def test_probe_host_headers_used_when_json_missing():
    fetcher = _FixtureFetcher({"/robots.txt": "User-agent: *\nAllow: /\n", "/": "<html></html>"})
    probe = _run("wiley.com", fetcher)
    # The fixture fetcher always answers tdm-reservation: 0 on any response.
    assert probe.tdm_reservation == "open"
    assert probe.tdm_source == "headers"


def test_probe_host_meta_falls_back_from_missing_headers():
    body = '<html><head><meta name="tdm-reservation" content="1"></head></html>'
    fetcher = _FixtureFetcher({"/robots.txt": "User-agent: *\nAllow: /\n", "/": body})

    async def fetch(ref):
        payload = await fetcher(ref)
        # A transport that keeps no headers: the meta tags answer instead.
        return RawPayload(
            ref=payload.ref,
            body=payload.body,
            status=payload.status,
            content_type=payload.content_type,
            etag=None,
            last_modified=None,
            fetched_at=payload.fetched_at,
            headers=None,
        )

    probe = _run("example.com", fetch)
    assert probe.tdm_reservation == "reserved"
    assert probe.tdm_source == "meta"


def test_probe_host_records_transport_error_and_survives():
    fetcher = _FixtureFetcher({"/robots.txt": "User-agent: *\nAllow: /\n"}, fail_paths=("/ai.txt",))
    probe = _run("broken.com", fetcher)
    assert probe.http_statuses["ai_txt"] is None
    assert probe.error and "ai_txt" in probe.error
    assert probe.robots_bots["*"] == "allow"


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (200, None),
        (404, None),
        (403, "robots_txt: HTTP 403"),
        (429, "robots_txt: HTTP 429"),
        (503, "robots_txt: HTTP 503"),
    ],
)
def test_probe_host_fails_unless_robots_txt_answers_200_or_404(status, error):
    """Only 200 and 404 say something about the policy. A refusal leaves
    the verdicts unknown, so the probe carries an error and the job keeps
    the verdicts it stored before."""
    fetcher = _FixtureFetcher({"/robots.txt": "User-agent: GPTBot\nDisallow: /\n"})

    async def fetch(ref):
        payload = await fetcher(ref)
        return replace(payload, status=status) if ref.url.endswith("/robots.txt") else payload

    probe = _run("walled.com", fetch)
    assert probe.error == error
    assert probe.robots_bots["gptbot"] == ("disallow" if status == 200 else None)


def test_probe_host_nothing_answered_is_not_a_fact():
    probe = _run("empty.com", _FixtureFetcher({}))
    assert probe.has_facts is False
    assert probe.robots_bots == {
        "gptbot": None,
        "ccbot": None,
        "google-extended": None,
        "claudebot": None,
    }


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://blog.nature.org", "nature.org"),
        ("https://HAL.science/", "hal.science"),
    ],
)
def test_registrable_host_case(url, expected):
    assert registrable_host(url) == expected


@pytest.mark.parametrize(
    ("status", "expected_error"),
    [
        (200, None),
        (404, None),
        (403, "homepage: HTTP 403"),
        (429, "homepage: HTTP 429"),
        (503, "homepage: HTTP 503"),
    ],
)
async def test_probe_host_records_non_200_404_homepage_status(monkeypatch, status, expected_error):
    async def noop_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(aipolicy_client.asyncio, "sleep", noop_sleep)
    fetcher = _FixtureFetcher(
        {"/robots.txt": "User-agent: *\nAllow: /\n", "/": "<html><body>ok</body></html>"}
    )

    async def fetch(ref: ResourceRef) -> RawPayload:
        payload = await fetcher(ref)
        if ref.kind == "homepage":
            return replace(payload, status=status)
        return payload

    probe = await probe_host("journals.plos.org", fetch)
    assert probe.http_statuses["homepage"] == status
    assert probe.error == expected_error


@pytest.mark.parametrize(
    ("content_type", "body"),
    [
        ("text/html; charset=utf-8", b"Not Found"),
        ("application/xhtml+xml", b"Not Found"),
        ("text/plain", b"<!DOCTYPE html><html><body>404 Page Not Found</body></html>"),
        (None, b"  \n<html><head><title>404</title></head></html>"),
    ],
)
async def test_probe_host_rejects_html_soft_404_ai_txt(monkeypatch, content_type, body):
    async def noop_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(aipolicy_client.asyncio, "sleep", noop_sleep)
    fetcher = _FixtureFetcher({"/robots.txt": "User-agent: *\nAllow: /\n", "/ai.txt": body})

    async def fetch(ref: ResourceRef) -> RawPayload:
        payload = await fetcher(ref)
        if ref.kind == "ai_txt":
            return replace(payload, content_type=content_type)
        return payload

    probe = await probe_host("soft404.example.com", fetch)
    assert probe.http_statuses["ai_txt"] == 200
    assert probe.ai_txt_present is False
    assert probe.ai_txt_summary is None


async def test_http_fetcher_retries_429_5xx_and_timeout(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(retry_module.asyncio, "sleep", fake_sleep)

    events: list[httpx.Response | Exception] = [
        httpx.Response(429, headers={"Retry-After": "2"}),
        httpx.ReadTimeout("slow host"),
        httpx.Response(
            200, text="User-agent: *\nAllow: /\n", headers={"content-type": "text/plain"}
        ),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        item = events.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    ref = ResourceRef(url="https://example.com/robots.txt", key="example.com", kind="robots_txt")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        fetch = _http_fetcher(client)
        payload = await fetch(ref)

    assert payload.status == 200
    assert b"User-agent: *" in payload.body
    assert sleeps == [2.0, 1.0]

    # Exhausted 503 returns the final 503 RawPayload so probe_host records it.
    sleeps.clear()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(503))
    ) as client:
        fetch = _http_fetcher(client)
        payload = await fetch(ref)
    assert payload.status == 503
    assert sleeps == [0.5, 1.0]
