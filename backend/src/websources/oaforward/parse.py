"""OA Forward registry and agreement-page parsers: bytes to values, no I/O.

The parsers moved unchanged out of ``journal_browser.harvest.oaforward``
(web-sources plan 6.2); their outputs are plain dicts with the stored
field vocabulary, so the move changes no stored value. The registry index
is the published Google Sheet CSV; an agreement page is the WordPress
page body, read over the REST route or the public HTML page — both carry
the same HTML table, and :func:`parse_agreement_page` parses either.
"""

import json
import logging
from datetime import date, datetime
from typing import Any

from bs4 import BeautifulSoup

from ..core import SourceChangedError

logger = logging.getLogger(__name__)

# Agreement-page rows the index sheet already carries.
_IDENTITY_LABELS = {
    "publisher",
    "agreement id",
    "agreement labeling",
    "agreement period",
    "consortia / institution",
    "country",
    "request contact to the licensee",
}

# Page headings with no question under them, in sentence case.
_HEADING_LABELS = {
    "OA LICENSE": "OA license",
    "PERPETUAL ACCESS RIGHTS": "Perpetual access rights",
    "WORKFLOW ASSESSMENT": "Workflow assessment",
}


def parse_us_date(value: str | None) -> date | None:
    """'12/31/2025' -> date(2025, 12, 31); None when unparseable."""
    try:
        return datetime.strptime((value or "").strip(), "%m/%d/%Y").date()
    except ValueError:
        return None


def parse_registry(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Index sheet rows -> agreement dicts; rows without an Agreement ID are skipped."""
    _require_headers(
        rows,
        {
            "Publisher",
            "Consortium / Institution",
            "Start date",
            "End date",
            "Labeling",
            "Agreement ID",
            "Link to agreement page",
        },
        "oaforward registry",
    )
    agreements = []
    seen: set[str] = set()
    for row in rows:
        esac_id = (row.get("Agreement ID") or "").strip()
        if not esac_id or esac_id in seen:
            continue
        seen.add(esac_id)
        agreements.append(
            {
                "esac_id": esac_id,
                "publisher": (row.get("Publisher") or "").strip(),
                "institution": (row.get("Consortium / Institution") or "").strip(),
                "start": parse_us_date(row.get("Start date")),
                "end": parse_us_date(row.get("End date")),
                "labeling": (row.get("Labeling") or "").strip() or None,
                "page_url": (row.get("Link to agreement page") or "").strip() or None,
                "raw": row,
            }
        )
    return agreements


def _require_headers(rows: list[dict[str, str]], required: set[str], source: str) -> None:
    """Fail when the sheet renamed/dropped a column we read, or sent an
    empty payload — silent empty output would pass unnoticed otherwise."""
    if not rows:
        raise SourceChangedError(f"{source}: payload has no rows")
    missing = required - rows[0].keys()
    if missing:
        raise SourceChangedError(f"{source}: missing columns {sorted(missing)}")


def _lines(cell: Any) -> list[str]:
    return [s for s in (part.strip() for part in cell.get_text("\n").split("\n")) if s]


def parse_agreement_page(html: str) -> dict[str, str | None]:
    """Agreement page -> conditions_text (one "label: value" line per reported
    term) and article_types_text. Terms the index sheet carries are left out."""
    soup = BeautifulSoup(html, "lxml")
    conditions: list[str] = []
    article_types: str | None = None
    for tr in soup.select("table tr"):
        cells = tr.find_all("td")
        if len(cells) != 2:
            continue
        strong = cells[0].find("strong")
        heading = " ".join(strong.get_text(" ").split()) if strong else ""
        label_lines = _lines(cells[0])
        question = " ".join(line for line in label_lines if line != heading).strip()
        value = _lines(cells[1])
        if not value or (question or heading).casefold() in _IDENTITY_LABELS:
            continue
        if heading == "ARTICLE TYPES":
            article_types = "\n".join(value)
            continue
        label = question or _HEADING_LABELS.get(heading, heading.capitalize())
        conditions.append(f"{label}: {', '.join(value)}")
    return {
        "conditions_text": "\n".join(conditions) or None,
        "article_types_text": article_types,
    }


def parse_agreement_json(body: bytes) -> str | None:
    """REST route body -> the rendered page HTML (``content.rendered``),
    the same markup the public page shows. None when the body carries no
    rendered content — an error payload, an empty list — which sends the
    caller to the HTML page (web-sources plan 6.2)."""
    try:
        pages = json.loads(body.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    if not isinstance(pages, list) or not pages or not isinstance(pages[0], dict):
        return None
    rendered = pages[0].get("content", {})
    if not isinstance(rendered, dict):
        return None
    value = rendered.get("rendered")
    return value if isinstance(value, str) and value else None
