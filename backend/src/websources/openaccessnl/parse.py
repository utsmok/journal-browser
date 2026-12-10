"""openaccess.nl page parsers: bytes to values, no I/O.

The functions moved verbatim from ``harvest/openaccess_nl.py`` when the
``websources`` package was created, and they still return plain dicts with
the stored field vocabulary — that is what makes the replay parity over
every landed page exact (web-sources plan 4.2 kind 4).
``OpenAccessNlClient`` wraps the dicts into the frozen models in
:mod:`websources.openaccessnl.models`.

A parse function raises :class:`SourceChangedError` when a required
element is missing (an overview or publisher page that parses to nothing);
a deal page never raises — the facts it may legitimately omit come back as
``None`` plus ``curation_reasons`` entries, which the harvest turns into
curation flags.
"""

import logging
import re
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from ..core import SourceChangedError

logger = logging.getLogger(__name__)

_DURATION_RE = re.compile(r"^(20\d{2})(?:\s*[-–/]\s*(20\d{2}))?$")
_YEAR_COUNT_RE = re.compile(r"^(19\d{2}|20\d{2})$")
_COUNT_RE = re.compile(r"\b(\d{2,5})\b")
# Pooling words between a number and its year mean the number spans several
# years ("500 in total for both 2025 and 2026") -> no per-year assignment.
_CAP_POOLING_RE = re.compile(r"\b(total|both|across|combined|shared|between)\b", re.IGNORECASE)
_ARTICLE_TYPES_RE = re.compile(
    r"article\s+types?|publication\s+types?|types?\s+of\s+(?:publications?|articles?)",
    re.IGNORECASE,
)
_CAP_SENTENCE_RE = re.compile(r"cap", re.IGNORECASE)
_MAX_SENTENCE_RE = re.compile(r"maximum", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "lxml")


def _text(el: Any) -> str:
    """Element text as lines, blank lines dropped (one line per list item)."""
    lines = [line.strip() for line in el.get_text("\n", strip=True).split("\n")]
    return "\n".join(line for line in lines if line)


def parse_duration(text: str | None) -> tuple[int | None, int | None]:
    """'2025-2027' -> (2025, 2027); '2025' -> (2025, 2025); else (None, None)."""
    if not text:
        return None, None
    m = _DURATION_RE.match(text.strip())
    if not m:
        return None, None
    start = int(m.group(1))
    return start, int(m.group(2)) if m.group(2) else start


def parse_overview(html: str) -> list[dict[str, str]]:
    """Current + archive publisher rows from the overview tabs."""
    soup = _soup(html)
    out: list[dict[str, str]] = []
    for pane in soup.select(".tab-pane"):
        status = "current" if pane.get("id") == "current" else "archive"
        for row in pane.select("tr.row-header"):
            link = row.select_one("td.views-field-title a[href]")
            dur = row.select_one("td.views-field-field-looptijd-deal")
            if link is None or dur is None:
                continue
            href = str(link["href"])
            out.append(
                {
                    "slug": href.rstrip("/").rsplit("/", 1)[-1],
                    "name": link.get_text(strip=True),
                    "duration_text": dur.get_text(strip=True),
                    "status": status,
                }
            )
    if not out:
        raise SourceChangedError(
            "openaccess.nl overview parsed to zero publishers (format change?)"
        )
    return out


def parse_publisher_page(html: str) -> list[dict[str, Any]]:
    """licence-data-item blocks -> one entry per historical deal."""
    soup = _soup(html)
    deals: list[dict[str, Any]] = []
    for item in soup.select(".licence-data-item"):
        duration_text = None
        per_year: dict[str, int] = {}
        status: str | None = None
        for tr in item.select("table tr"):
            th = tr.find("th")
            td = tr.find("td")
            if th is None or td is None:
                continue
            label = th.get_text(strip=True).rstrip(":")
            value = td.get_text(strip=True)
            if label == "Deal duration":
                duration_text = value
            elif _YEAR_COUNT_RE.match(label) and value.isdigit():
                per_year[label] = int(value)
            elif label == "Status licence" and value.lower() in ("current", "archive"):
                status = value.lower()
        link = item.select_one("a.licence-data-item__read-more[href]")
        if duration_text is None or status is None or link is None:
            logger.warning("skipping incomplete licence-data-item (duration=%s)", duration_text)
            continue
        start_year, end_year = parse_duration(duration_text)
        deals.append(
            {
                "duration_text": duration_text,
                "start_year": start_year,
                "end_year": end_year,
                "per_year_oa_counts": per_year or None,
                "status": status,
                "deal_path": link["href"],
            }
        )
    if not deals:
        raise SourceChangedError(
            "openaccess.nl publisher page has no complete licence-data-item blocks (format change?)"
        )
    return deals


def _marker_label(el: Any) -> str | None:
    """Section markers are <p><em><strong>Title</strong></em>...</p> paragraphs.

    Trailing junk after the strong text is tolerated (De Gruyter writes
    'License and conditions :'), and titles are canonicalized: AIP uses
    'Details and conditions of the licence'.
    """
    if el.name != "p":
        return None
    em = el.find("em")
    if em is None or em.find("strong") is None:
        return None
    label = em.find("strong").get_text(strip=True).rstrip(":?.! ").strip().lower()
    rest = re.sub(re.escape(label), "", el.get_text(strip=True), count=1, flags=re.IGNORECASE)
    if rest.strip(":?.! "):
        return None  # real content, not a bare marker
    if "condition" in label:
        return "license and conditions"
    if label.startswith("how does it work"):
        return "how does it work"
    return label


def _page_sections(soup: BeautifulSoup) -> tuple[str | None, dict[str, list[str]]]:
    """Flatten node content body-text children into (summary, {section: [lines]})."""
    summary: str | None = None
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for body in soup.select("div.body-text"):
        if body.parent is None or "node__content" not in (body.parent.get("class") or []):
            continue
        for child in body.find_all(["p", "ul", "ol", "table"], recursive=False):
            label = _marker_label(child)
            if label is not None:
                current = label
                continue
            text = _text(child)
            if not text:
                continue
            if current is None and child.name == "p" and summary is None:
                summary = text
            else:
                sections.setdefault(current or "", []).append(text)
    return summary, sections


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(text.replace("\n", " ")) if s.strip()]


def _pair_year(
    line: str, count: tuple[int, int, int], years: list[tuple[int, int, int]]
) -> str | None:
    """Year a count belongs to: '<count> in <year>' first, else previous year."""
    start, end, _ = count
    for ystart, _yend, value in years:
        if ystart >= end:  # nearest following year: "<count> in <year>"
            gap = line[end:ystart]
            if (
                len(gap) <= 25
                and not set(gap) & {",", ".", ";", ":"}
                and not _CAP_POOLING_RE.search(gap)
            ):
                return str(value)
            break
    for _ystart, yend, value in reversed(years):
        if yend <= start:  # nearest previous year: "In <year>, ... <count>"
            gap = line[yend:start]
            if len(gap) <= 80 and "." not in gap and not _CAP_POOLING_RE.search(gap):
                return str(value)
            break
    return None


def _extract_cap(lines: list[str]) -> tuple[dict[str, int] | None, bool, list[str]]:
    """(cap_numbers, ambiguous, cap_sentences) from cap/maximum lines.

    Pairing runs per list-item line (cap sentences may continue across
    sentence boundaries, e.g. "... of 733 articles. In 2025, ... 707 ...").
    Two different counts claiming the same year, or counts+years with no
    clean pairing, count as ambiguous -> needs_curation, no fabricated dict.
    shortcut: "week 42 in 2025"-style week numbers would pair wrongly; upgrade
    only if such phrasing ever appears on openaccess.nl.
    """
    cap_lines = [ln for ln in lines if _CAP_SENTENCE_RE.search(ln) or _MAX_SENTENCE_RE.search(ln)]
    numbers: dict[str, int] = {}
    ambiguous = False
    for line in cap_lines:
        tokens = [(m.start(), m.end(), int(m.group(1))) for m in _COUNT_RE.finditer(line)]
        years = [t for t in tokens if 1900 <= t[2] <= 2099]
        counts = [t for t in tokens if not 1900 <= t[2] <= 2099 and t[2] >= 20]
        if not years or not counts:
            continue
        pairs: dict[str, int] = {}
        for count in counts:
            year = _pair_year(line, count, years)
            if year is None:
                continue
            if pairs.get(year, count[2]) != count[2]:
                ambiguous = True
            pairs[year] = count[2]
        if not pairs:
            ambiguous = True  # counts and years present but nothing paired cleanly
        numbers.update(pairs)
    cap_sentences = [s for ln in cap_lines for s in _sentences(ln)]
    return (numbers or None), ambiguous, cap_sentences


def parse_deal_page(html: str, url: str) -> dict[str, Any]:
    """Deal page -> structured payload (collect-only; no fabrication)."""
    soup = _soup(html)
    summary, sections = _page_sections(soup)
    conditions_lines = sections.get("license and conditions", [])
    workflow_lines = sections.get("how does it work", [])
    conditions_text = "\n".join(conditions_lines) or None
    workflow_text = "\n".join(workflow_lines) or None

    sentences = _sentences(conditions_text) if conditions_text else []
    article_types_text = " ".join(s for s in sentences if _ARTICLE_TYPES_RE.search(s)) or None
    cap_numbers, cap_ambiguous, cap_sentences = _extract_cap(conditions_lines)
    cap_text = " ".join(cap_sentences) or None

    contract_url = None
    for a in soup.find_all("a", href=True):
        href = str(a["href"])
        if ".pdf" not in href.lower():
            continue
        absolute = urljoin(url, href)
        host = (urlparse(absolute).hostname or "").lower()
        if host in ("www.openaccess.nl", "openaccess.nl"):
            contract_url = absolute
            break

    reasons: list[str] = []
    if not summary:
        reasons.append("missing summary")
    if conditions_text is None:
        reasons.append("missing 'License and conditions' section")
    if workflow_text is None:
        reasons.append("missing 'How does it work?' section")
    if cap_ambiguous:
        reasons.append("ambiguous cap numbers")

    return {
        "url": url,
        "summary": summary,
        "conditions_text": conditions_text,
        "workflow_text": workflow_text,
        "article_types_text": article_types_text,
        "cap_text": cap_text,
        "cap_numbers": cap_numbers,
        "contract_url": contract_url,
        "openaccess_nl_url": url,
        "curation_reasons": reasons,
    }
