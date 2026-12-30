"""Journal integrity signals: the two watchlist loads and the per-journal
build.

Signals (RESEARCH_FOLLOWUPS 4), shown per journal with their source,
never combined into a score:

1. Retraction rate per 10,000 works with a per-year trend, over the
   journal's works in the local store. Numerator and denominator cover
   the same rows: the denominator counts openalex_works deduplicated by
   w_id per publication year, the numerator counts work_retractions rows
   (per DOI) joined on doi_normalized, split by agreement (Crossref
   confirmed vs openalex_only — OpenAlex is_retracted also flags
   corrections, Hauschke 2025).
2. Share of hyperprolific authors (more than 25 works in one year, per
   the stored OpenAlex author profile's counts_by_year) among the
   journal's recent store authors.
3. Hijacked-journal membership: match against hijacked_journal_entries
   (websources/hijacked) on ISSN, then on normalized title.
4. DOAJ withdrawal: the newest doaj_withdrawals row (websources/
   doaj_changelog) for any of the journal's ISSNs.
5. Metadata completeness is already stored (journals.crossref_coverage)
   and served as-is; this module does not recompute it.

The build upserts journal_integrity; serving reads only that table.
"""

import logging
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, cast

from sqlalchemy import TEXT, all_, bindparam, delete, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..ingest import IngestSession
from ..models import DoajWithdrawal, HijackedJournalEntry, JournalIntegrity
from .common import download_to_landing, run_harvest

logger = logging.getLogger(__name__)

#: Calendar years the retraction window covers (trend + rate).
RETRACTION_WINDOW_YEARS = 10
#: Calendar years the recent-author window covers.
RECENT_AUTHOR_YEARS = 5
#: A hyperprolific author published more than this many works in one year.
HYPERPROLIFIC_WORKS = 25
#: Rows per insert chunk.
UPSERT_CHUNK = 2_000

#: Retraction numerators and denominators per journal and year, over the
#: same store rows. A work without a DOI cannot have a retraction row and
#: still counts in the denominator.
_RETRACTIONS_SQL = text(
    """
    SELECT w.venue_issn_l AS issn,
           w.year AS year,
           COUNT(DISTINCT w.w_id) AS works,
           COUNT(DISTINCT r.doi) AS flagged,
           COUNT(DISTINCT r.doi) FILTER (WHERE r.agreement = 'confirmed') AS confirmed,
           COUNT(DISTINCT r.doi) FILTER (WHERE r.agreement = 'openalex_only') AS openalex_only
    FROM openalex_works w
    LEFT JOIN work_retractions r ON r.doi = w.doi_normalized
    WHERE w.venue_issn_l IS NOT NULL AND w.year >= :window_start
    GROUP BY 1, 2
    """
)

#: Per journal: recent store authors, split by whether the stored OpenAlex
#: profile shows more than HYPERPROLIFIC_WORKS works in any one year.
#: source_records keeps bare upper-cased A-ids; openalex_work_authors
#: lower-cases them.
_HYPERPROLIFIC_SQL = text(
    """
    WITH latest_authors AS (
        SELECT DISTINCT ON (sr.source_pk) sr.source_pk, sr.payload
        FROM source_records sr
        WHERE sr.source = 'openalex' AND sr.entity_type = 'authors'
        ORDER BY sr.source_pk, sr.harvested_at DESC, sr.id DESC
    ),
    prol AS (
        SELECT DISTINCT lower(la.source_pk) AS aid
        FROM latest_authors la
        CROSS JOIN LATERAL jsonb_array_elements(la.payload->'counts_by_year') e
        WHERE jsonb_typeof(la.payload->'counts_by_year') = 'array'
          AND (e->>'works_count')::int > :threshold
    )
    SELECT w.venue_issn_l AS issn,
           (p.aid IS NOT NULL) AS is_prolific,
           COUNT(DISTINCT owa.author_id) AS authors
    FROM openalex_work_authors owa
    JOIN openalex_works w
      ON w.institution_id = owa.institution_id AND w.w_id = owa.w_id
    LEFT JOIN prol p ON p.aid = owa.author_id
    WHERE w.venue_issn_l IS NOT NULL AND w.year >= :recent_start
    GROUP BY 1, 2
    """
)


def normalize_title(title: str | None) -> str:
    """Lower-cased letters-and-digits only: the conservative title match
    key for the hijacked list (clones copy the exact title)."""
    return re.sub(r"[^a-z0-9]+", "", (title or "").lower())


@dataclass(frozen=True)
class _WebFile:
    """The one plain web file a loader fetches: source name, ref, suffix."""

    source: str
    ref: Any
    suffix: str

    @property
    def kind(self) -> str:
        return self.ref.kind

    @property
    def url(self) -> str:
        return self.ref.url

    @property
    def key(self) -> str:
        return self.ref.key


async def _landing_fetch(session: AsyncSession, ingest: IngestSession, file: _WebFile) -> bytes:
    """Fetch one plain web file and land it verbatim (websources fetch
    contract: the bytes land before parsing)."""
    data, _ = await download_to_landing(
        session,
        ingest,
        file.source,
        file.kind,
        file.url,
        file.suffix,
        source_pk=file.key,
    )
    await ingest.commit()
    return data


async def load_hijacked(session: AsyncSession) -> dict[str, Any]:
    """Fetch the Hijacked Journal Checker sheet and full-replace
    hijacked_journal_entries."""
    from websources.hijacked.client import REF
    from websources.hijacked.parse import parse_hijacked_sheet

    async def _body(ingest: IngestSession) -> dict[str, Any]:
        data = await _landing_fetch(session, ingest, _WebFile("hijacked-journals", REF, ".csv"))
        entries = parse_hijacked_sheet(data)
        await session.execute(delete(HijackedJournalEntry))
        rows = [
            {
                "load_seq": seq,
                "title": entry.title,
                "url": entry.url,
                "issn": entry.issn,
                "issns": list(entry.issns),
                "original_title": entry.original_title,
                "original_issn": entry.original_issn,
                "original_issns": list(entry.original_issns),
            }
            for seq, entry in enumerate(entries)
        ]
        for at in range(0, len(rows), UPSERT_CHUNK):
            await session.execute(
                pg_insert(cast("Any", HijackedJournalEntry.__table__)).values(
                    rows[at : at + UPSERT_CHUNK]
                )
            )
        return {"entries": len(rows)}

    return await run_harvest(
        "hijacked-journals",
        "sheet",
        "load_hijacked",
        {"url": REF.url},
        _body,
        session,
    )


async def build_integrity(session: AsyncSession, only: list[str] | None = None) -> dict[str, Any]:
    """Recompute journal_integrity for every journal (or an ISSN-L slice);
    records the harvest run. The build writes journal_integrity only and
    holds no journals write lock: streaming journals under the lock
    serialized every journals writer for minutes without protecting
    anything."""
    return await run_harvest(
        "journal_integrity",
        "journal",
        "build",
        {"only": sorted(only) if only else None},
        lambda ingest: _build_integrity(session, only),
        session,
    )


async def _build_integrity(session: AsyncSession, only: list[str] | None) -> dict[str, Any]:
    """Recompute journal_integrity for every journal (or an ISSN-L slice).

    One grouped query per signal, then per-journal JSON assembled and
    chunk-upserted. Journals with no signal at all get no row."""
    only_set = set(only) if only else None
    today = date.today()
    window_start = today.year - RETRACTION_WINDOW_YEARS + 1
    recent_start = today.year - RECENT_AUTHOR_YEARS + 1
    stats: dict[str, Any] = {
        "journals_scanned": 0,
        "rows_written": 0,
        "with_retractions": 0,
        "with_hyperprolific": 0,
        "with_hijacked": 0,
        "with_doaj_withdrawal": 0,
    }

    retractions: dict[str, dict[str, Any]] = {}
    for row in (await session.execute(_RETRACTIONS_SQL, {"window_start": window_start})).mappings():
        per_year = retractions.setdefault(
            row["issn"],
            {
                "by_year": [],
                "works_total": 0,
                "flagged_total": 0,
                "confirmed_total": 0,
                "openalex_only_total": 0,
            },
        )
        per_year["by_year"].append(
            {
                "year": row["year"],
                "works": row["works"],
                "flagged": row["flagged"],
                "confirmed": row["confirmed"],
                "openalex_only": row["openalex_only"],
            }
        )
        per_year["works_total"] += row["works"]
        per_year["flagged_total"] += row["flagged"]
        per_year["confirmed_total"] += row["confirmed"]
        per_year["openalex_only_total"] += row["openalex_only"]

    authors: dict[str, dict[str, Any]] = {}
    for row in (
        await session.execute(
            _HYPERPROLIFIC_SQL, {"threshold": HYPERPROLIFIC_WORKS, "recent_start": recent_start}
        )
    ).mappings():
        per_journal = authors.setdefault(row["issn"], {"authors": 0, "hyperprolific": 0})
        per_journal["authors"] += row["authors"]
        if row["is_prolific"]:
            per_journal["hyperprolific"] += row["authors"]

    hijacked_by_issn: dict[str, dict[str, Any]] = {}
    hijacked_by_title: dict[str, dict[str, Any]] = {}
    for row in (
        await session.execute(
            HijackedJournalEntry.__table__.select().order_by(HijackedJournalEntry.load_seq)
        )
    ).mappings():
        payload = {
            "title": row["title"],
            "url": row["url"],
            "original_title": row["original_title"],
        }
        row_issns = list(row["issns"] or ())
        if row["issn"] and row["issn"] not in row_issns:
            row_issns.insert(0, row["issn"])
        for issn in row_issns:
            hijacked_by_issn.setdefault(issn, payload)
        title_key = normalize_title(row["title"])
        if title_key:
            hijacked_by_title.setdefault(title_key, payload)

    withdrawal_by_issn: dict[str, dict[str, Any]] = {}
    for row in (await session.execute(DoajWithdrawal.__table__.select())).mappings():
        current = withdrawal_by_issn.get(row["issn"])
        # ISO date strings sort chronologically.
        if current is None or row["withdrawn_on"].isoformat() > current["withdrawn_on"]:
            withdrawal_by_issn[row["issn"]] = {
                "withdrawn_on": row["withdrawn_on"].isoformat(),
                "reason": row["reason"],
            }

    buffer: list[dict[str, Any]] = []
    written_issns: set[str] = set()
    journals = await session.stream(
        text("SELECT issn_l, issns, title FROM journals ORDER BY issn_l")
    )
    async for j_issn_l, j_issns, j_title in journals:
        stats["journals_scanned"] += 1
        if only_set is not None and j_issn_l not in only_set:
            continue
        issns = (j_issn_l, *(j_issns or ()))
        retr = retractions.get(j_issn_l)
        if retr is not None:
            retr = dict(retr)
            retr["rate_per_10k"] = (
                round(retr["flagged_total"] / retr["works_total"] * 10_000, 2)
                if retr["works_total"]
                else None
            )
            retr["window_start"] = window_start
            retr["window_end"] = today.year
        prol = authors.get(j_issn_l)
        if prol is not None and prol["authors"]:
            prol = dict(prol)
            prol["share"] = round(prol["hyperprolific"] / prol["authors"], 4)
            prol["threshold_works"] = HYPERPROLIFIC_WORKS
            prol["window_start"] = recent_start
            prol["window_end"] = today.year
        hijack = next((hijacked_by_issn[i] for i in issns if i in hijacked_by_issn), None)
        if hijack is None:
            title_key = normalize_title(j_title)
            hijack = hijacked_by_title.get(title_key) if title_key else None
        if hijack is not None:
            hijack = dict(hijack)
        withdrawal = next((withdrawal_by_issn[i] for i in issns if i in withdrawal_by_issn), None)
        if withdrawal is not None:
            withdrawal = dict(withdrawal)
        if retr is None and prol is None and hijack is None and withdrawal is None:
            continue
        stats["with_retractions"] += retr is not None
        stats["with_hyperprolific"] += prol is not None
        stats["with_hijacked"] += hijack is not None
        stats["with_doaj_withdrawal"] += withdrawal is not None
        written_issns.add(j_issn_l)
        buffer.append(
            {
                "issn_l": j_issn_l,
                "retractions": retr,
                "hyperprolific": prol,
                "hijacked": hijack,
                "doaj_withdrawal": withdrawal,
                "built_at": datetime.now(UTC),
            }
        )
        if len(buffer) >= UPSERT_CHUNK:
            stats["rows_written"] += await _upsert_integrity(session, buffer)
            buffer = []
    if buffer:
        stats["rows_written"] += await _upsert_integrity(session, buffer)
    if only_set is None:
        if written_issns:
            # One array parameter: an IN list of every flagged ISSN-L can
            # exceed asyncpg's 32767 bind-parameter limit.
            await session.execute(
                delete(JournalIntegrity).where(
                    JournalIntegrity.issn_l != all_(bindparam("keep", type_=ARRAY(TEXT)))
                ),
                {"keep": list(written_issns)},
            )
        else:
            await session.execute(delete(JournalIntegrity))
    return stats


async def _upsert_integrity(session: AsyncSession, rows: list[dict[str, Any]]) -> int:
    """Chunked INSERT ... ON CONFLICT DO UPDATE over journal_integrity."""
    for at in range(0, len(rows), UPSERT_CHUNK):
        chunk = rows[at : at + UPSERT_CHUNK]
        stmt = pg_insert(cast("Any", JournalIntegrity.__table__)).values(chunk)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["issn_l"],
                set_={
                    "retractions": stmt.excluded.retractions,
                    "hyperprolific": stmt.excluded.hyperprolific,
                    "hijacked": stmt.excluded.hijacked,
                    "doaj_withdrawal": stmt.excluded.doaj_withdrawal,
                    "built_at": text("now()"),
                },
            )
        )
    return len(rows)
