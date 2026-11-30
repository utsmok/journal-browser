"""Copy-citation rendering: DOI content negotiation -> APA text or BibTeX.

doi.org serves the CSL JSON of a DOI's registration agency metadata;
this module renders it to one copyable citation line and caches both the
raw CSL and the rendered text in ``work_citation_cache``, so repeat
copies (and a future style) never re-fetch. The two styles render by
hand from the CSL fields — no citeproc dependency — so the output is
deterministic and testable. The APA line is approximate (registration
agencies deposit uneven metadata); the SourceNote on the copy button
says so.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from bibliofabric.doi import DoiClient
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import WorkCitationFormat

logger = logging.getLogger(__name__)

#: A cached citation older than this re-fetches from doi.org.
TTL_DAYS = 90

#: CSL types -> BibTeX entry types (unknown types become @misc).
_BIBTEX_TYPES = {
    # CSL-schema spellings (api.crossref.org answers) and doi.org
    # content-negotiation spellings (Crossref metadata-search names,
    # observed live 2026-11: "journal-article", "proceedings-article",
    # "book-chapter") both appear in cached CSL payloads.
    "article-journal": "article",
    "journal-article": "article",
    "book": "book",
    "monograph": "book",
    "chapter": "incollection",
    "book-chapter": "incollection",
    "paper-conference": "inproceedings",
    "proceedings-article": "inproceedings",
    "thesis": "phdthesis",
    "dissertation": "phdthesis",
    "report": "techreport",
    "webpage": "misc",
}

STYLES = ("apa", "bibtex")


def _field(csl: dict[str, Any], *names: str) -> Any:
    """The first present field; the model dumps declared aliases to
    python names while open-ended CSL extras keep their wire names."""
    for name in names:
        value = csl.get(name)
        if value:
            return value
    return None


def _authors(csl: dict[str, Any]) -> list[dict[str, Any]]:
    return [a for a in _field(csl, "author") or [] if isinstance(a, dict)]


def _initials(given: str) -> str:
    return " ".join(f"{part[0]}." for part in given.replace("-", " ").split() if part)


def _apa_authors(csl: dict[str, Any]) -> str:
    names: list[str] = []
    for author in _authors(csl):
        if author.get("family"):
            names.append(f"{author['family']}, {_initials(author.get('given') or '')}".rstrip())
        elif author.get("literal"):
            names.append(str(author["literal"]))
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " & " + names[-1]


def _year(csl: dict[str, Any]) -> str | None:
    issued = _field(csl, "issued")
    parts = (issued or {}).get("date-parts") or []
    for part in parts:
        for value in part:
            if value:
                return str(value)
    return None


def format_apa(csl: dict[str, Any], doi: str) -> str:
    """One APA-like reference line from a CSL item. Missing fields are
    skipped rather than left as placeholders."""
    parts: list[str] = []
    authors = _apa_authors(csl)
    year = _year(csl)
    title = _field(csl, "title")
    if authors and year:
        parts.append(f"{authors} ({year}).")
    elif authors:
        parts.append(f"{authors}.")
    elif year:
        parts.append(f"({year}).")
    if title:
        parts.append(f"{title}.")
    container = _field(csl, "container_title", "container-title")
    volume = _field(csl, "volume")
    issue = _field(csl, "issue")
    page = _field(csl, "page")
    publisher = _field(csl, "publisher")
    if container:
        segment = str(container)
        detail = ", ".join(p for p in (volume, f"({issue})" if issue else None) if p)
        if detail:
            segment = f"{segment}, {detail}"
        if page:
            segment = f"{segment}, {page}"
        parts.append(f"{segment}.")
    elif publisher:
        parts.append(f"{publisher}.")
    parts.append(f"https://doi.org/{doi}")
    return " ".join(parts)


def format_bibtex(csl: dict[str, Any], doi: str) -> str:
    """A BibTeX entry from a CSL item."""
    csl_type = csl.get("type") or ""
    entry_type = _BIBTEX_TYPES.get(csl_type, "misc")
    author = " and ".join(
        f"{a['family']}, {a.get('given') or ''}".strip(", ")
        if a.get("family")
        else str(a.get("literal") or "")
        for a in _authors(csl)
    )
    year = _year(csl) or ""
    title = str(_field(csl, "title") or "")
    family = next((a["family"] for a in _authors(csl) if a.get("family")), "unknown")
    key = f"{family.lower().replace(' ', '')}{year}{(title[:12]).strip().lower()}"
    key = "".join(ch for ch in key if ch.isalnum())
    fields: list[tuple[str, str]] = [("title", f"{{{title}}}")] if title else []
    if author:
        fields.append(("author", f"{{{author}}}"))
    if year:
        fields.append(("year", f"{{{year}}}"))
    container = _field(csl, "container_title", "container-title")
    if container:
        fields.append(("journal" if entry_type == "article" else "booktitle", f"{{{container}}}"))
    for csl_name, bibtex_name in (("volume", "volume"), ("issue", "number"), ("page", "pages")):
        if value := _field(csl, csl_name):
            fields.append((bibtex_name, f"{{{value}}}"))
    if publisher := _field(csl, "publisher"):
        fields.append(("publisher", f"{{{publisher}}}"))
    fields.append(("doi", f"{{{doi}}}"))
    if url := _field(csl, "URL", "url"):
        fields.append(("url", f"{{{url}}}"))
    body = ",\n".join(f"  {name} = {value}" for name, value in fields)
    return f"@{entry_type}{{{key},\n{body}\n}}"


async def citation_for_doi(
    session: AsyncSession, doi: str, style: str, *, ttl_days: int = TTL_DAYS
) -> str | None:
    """The rendered citation for one DOI; None when doi.org has no
    metadata for it. Fresh cache rows answer from work_citation_cache;
    otherwise doi.org is negotiated once and both the raw CSL and the
    rendered text are cached (A bibliofabric APIError propagates; the router maps it
    to 502)."""
    cutoff = datetime.now(UTC) - timedelta(days=max(ttl_days, 0))
    cached = await session.scalar(
        select(WorkCitationFormat.citation).where(
            WorkCitationFormat.doi == doi,
            WorkCitationFormat.style == style,
            WorkCitationFormat.fetched_at >= cutoff,
        )
    )
    if cached is not None:
        return cached

    async with DoiClient(mailto=get_settings().contact_email) as client:
        item = await client.csl(doi)  # NotFoundError: doi.org has no metadata
    csl = item.model_dump(mode="json")
    rendered = format_apa(csl, doi) if style == "apa" else format_bibtex(csl, doi)

    stmt = pg_insert(cast("Any", WorkCitationFormat.__table__)).values(
        {"doi": doi, "style": style, "citation": rendered, "csl": csl}
    )
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=["doi", "style"],
            set_={"citation": rendered, "csl": csl, "fetched_at": text("now()")},
        )
    )
    return rendered
