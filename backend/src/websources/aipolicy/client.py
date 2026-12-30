"""aipolicy client: fetch one host's policy files and parse them.

The caller injects a ``Fetcher`` (websources contract, core.py): the
client never opens a connection itself, and the injected transport
decides politeness (User-Agent, timeouts). The job passes a transport
with a 10 s timeout and an Open Journal Browser User-Agent; tests pass
one that answers from fixture files.

One host costs four GETs, sequential with a small delay between them
(robots.txt, /.well-known/tdmrep.json, /ai.txt, and the homepage for
the TDMRep headers and meta tags). Every failure is recorded on the
probe (status or error field), never raised: a host with no policy
files is a valid answer, not an error. A robots.txt status other than
200 or 404 goes into the error field, because it leaves the verdicts
unknown.
"""

import asyncio
import re

from ..core import Fetcher, RawPayload, ResourceRef
from .models import BOT_AGENTS, HostProbe
from .parse import (
    ai_txt_summary,
    parse_robots,
    parse_tdm_headers,
    parse_tdm_meta,
    parse_tdmrep_json,
)

# Delay between the four requests against one host (seconds).
WITHIN_HOST_DELAY = 1.0

# Bytes of homepage HTML scanned for the TDMRep meta tags; the tags sit
# in <head>, so this stays cheap.
HOMEPAGE_SCAN_BYTES = 65536

_HTML_CONTENT_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_HTML_LEADING_RE = re.compile(
    rb"^(?:<!doctype\b|<html\b|<head\b|<body\b|<meta\b|<title\b|<script\b|<div\b|<!--)",
    re.IGNORECASE,
)


def _looks_like_html(payload: RawPayload) -> bool:
    """Return True when a payload's content type or leading markup indicates HTML."""
    ct = (payload.content_type or "").split(";", 1)[0].strip().lower()
    if ct in _HTML_CONTENT_TYPES:
        return True
    head = payload.body[:1024].lstrip(b" \t\r\n\xef\xbb\xbf")
    return bool(_HTML_LEADING_RE.match(head))


def _decode(payload: RawPayload) -> str:
    # Postgres text columns reject NUL; some hosts answer with binary bodies.
    return payload.body.decode("utf-8", errors="replace").replace("\x00", "")


async def probe_host(host: str, fetch: Fetcher) -> HostProbe:
    """Fetch and parse the four policy documents of one host."""
    probe = HostProbe(host=host)
    probe.robots_bots = dict.fromkeys(BOT_AGENTS)
    probe.http_statuses = {
        "robots_txt": None,
        "tdmrep_json": None,
        "ai_txt": None,
        "homepage": None,
    }

    async def get(kind: str, path: str) -> RawPayload | None:
        ref = ResourceRef(url=f"https://{host}{path}", key=host, kind=kind)
        try:
            payload = await fetch(ref)
        except Exception as exc:  # every transport error is a recorded miss
            probe.error = probe.error or f"{kind}: {type(exc).__name__}: {exc}"
            return None
        probe.http_statuses[kind] = payload.status
        return payload

    robots = await get("robots_txt", "/robots.txt")
    if robots is not None and robots.status not in (200, 404):
        # 404 is an answer (no robots.txt); a 403, a 429 or a 5xx is not.
        probe.error = f"robots_txt: HTTP {robots.status}"
    if robots is not None and robots.status == 200 and robots.body.strip():
        parsed = parse_robots(_decode(robots))
        probe.robots_bots = parsed["verdicts"]
        probe.content_usage = parsed["content_usage"]
        probe.rsl_license_url = parsed["rsl_license_url"]
    await asyncio.sleep(WITHIN_HOST_DELAY)

    tdm = await get("tdmrep_json", "/.well-known/tdmrep.json")
    if tdm is not None and tdm.status == 200 and tdm.body.strip():
        reservation, policy = parse_tdmrep_json(tdm.body)
        if reservation is not None:
            probe.tdm_reservation, probe.tdm_policy_url = reservation, policy
            probe.tdm_source = "json"
    await asyncio.sleep(WITHIN_HOST_DELAY)

    homepage = await get("homepage", "/")
    # A rate limit or outage hides the TDM headers: do not overwrite stored ones.
    if homepage is not None and (homepage.status == 429 or homepage.status >= 500):
        probe.error = probe.error or f"homepage: HTTP {homepage.status}"
    if homepage is not None and homepage.status == 200:
        reservation, policy = parse_tdm_headers(homepage.headers)
        if reservation is not None and probe.tdm_reservation is None:
            probe.tdm_reservation, probe.tdm_policy_url = reservation, policy
            probe.tdm_source = "headers"
        elif policy and not probe.tdm_policy_url:
            probe.tdm_policy_url = policy
        if probe.tdm_reservation is None:
            html_head = (
                homepage.body[:HOMEPAGE_SCAN_BYTES]
                .decode("utf-8", errors="replace")
                .replace("\x00", "")
            )
            reservation, policy = parse_tdm_meta(html_head)
            if reservation is not None:
                probe.tdm_reservation, probe.tdm_policy_url = reservation, policy
                probe.tdm_source = "meta"
            elif policy and not probe.tdm_policy_url:
                probe.tdm_policy_url = policy
    await asyncio.sleep(WITHIN_HOST_DELAY)

    ai_txt = await get("ai_txt", "/ai.txt")
    # A NUL byte marks a binary body (an image or an undeclared archive), not an ai.txt.
    # An HTML content type or leading HTML markup marks a soft-404 page, not an ai.txt.
    if (
        ai_txt is not None
        and ai_txt.status == 200
        and ai_txt.body.strip()
        and b"\x00" not in ai_txt.body
        and not _looks_like_html(ai_txt)
    ):
        probe.ai_txt_present = True
        probe.ai_txt_summary = ai_txt_summary(_decode(ai_txt))
    return probe
