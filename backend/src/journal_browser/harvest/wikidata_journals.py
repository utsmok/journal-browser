"""Fill NULL homepage and language from Wikidata journal items.

Wikidata knows many journals by ISSN (P236) that OpenAlex leaves without a
homepage or a language: 78,290 journals (44 percent) had no homepage and
149,989 (84 percent) no language at the 2026-11-30 analysis. This pass
queries the Wikidata SPARQL service in ISSN batches and writes only into
empty columns: the UPDATE guards on homepage_url IS NULL and language IS
NULL, so an OpenAlex or DOAJ value always wins. Each filled value stamps
homepage_url_source / language_source with "wikidata", which the UI uses
to label the value.

Journals Wikidata does not know stay in the pool and come back in a later
run; the per-run cap keeps every run bounded. Rerun freely: idempotent by
construction.
"""

import logging
from collections.abc import Iterable, Mapping
from typing import Any, cast

from sqlalchemy import Table, func, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Journal
from .common import run_harvest
from .follow import journals_write_lock

logger = logging.getLogger(__name__)

SOURCE = "wikidata"
ENTITY_TYPE = "journal"

#: ISSN values (ISSN-L plus variants) one SPARQL query carries in its
#: VALUES clause. WDQS query time grows with the batch, and a wide batch
#: can cross WDQS's 60-second query wall under load: run 835 on 2026-11-30
#: timed out on a VALUES batch of ISSNs. 25 values keeps one query well
#: under the wall even when WDQS is slow; the batch also bounds per-query
#: cost.
BATCH_ISSNS = 25

#: Journals per run. Small batches answer in a few seconds each and the
#: client paces its requests, so 15,000 journals take roughly 25 minutes;
#: the stamp in journals.wikidata_checked_at moves each run on to journals
#: not yet asked, so the whole list cycles in about twelve weekly runs.
DEFAULT_LIMIT = 15_000

#: Seconds one SPARQL query may take. Small batches usually answer in a
#: few seconds but WDQS sometimes takes much longer, and the client's
#: default of 30 seconds failed a live run on 2026-11-30.
SPARQL_TIMEOUT_S = 60.0

#: Expanded bibliocanon venue query: ISSN (P236), ISSN-L (P7363), label,
#: publisher (P123), country ISO code (P495/P297), official website (P856),
#: and language ISO codes (P407/P424). Also matches by ISSN-L directly.
QUERY_TEMPLATE = (
    "SELECT ?issn ?item ?itemLabel ?issnl ?publisherLabel ?cc ?homepage"
    ' (GROUP_CONCAT(DISTINCT ?langCode; separator=" ") AS ?langCodes) WHERE {\n'
    "  VALUES ?id { %s }\n"
    "  { ?item wdt:P236 ?id . BIND(?id AS ?issn) }\n"
    "  UNION\n"
    "  { ?item wdt:P7363 ?id . OPTIONAL { ?item wdt:P236 ?issn } }\n"
    "  OPTIONAL { ?item wdt:P7363 ?issnl }\n"
    "  OPTIONAL { ?item wdt:P123 ?publisher }\n"
    "  OPTIONAL { ?item wdt:P495 ?country . ?country wdt:P297 ?cc }\n"
    "  OPTIONAL { ?item wdt:P856 ?homepage }\n"
    "  OPTIONAL { ?item wdt:P407 ?language . ?language wdt:P424 ?langCode }\n"
    '  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }\n'
    "} GROUP BY ?issn ?item ?itemLabel ?issnl ?publisherLabel ?cc ?homepage LIMIT 1000"
)


def issn_values_for(row: Any) -> list[str]:
    """Every ISSN that can match P236 for one journal row."""
    return [row.issn_l, *(i for i in (row.issns or []) if i and i != row.issn_l)]


def plain_rows(bindings: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """SPARQL result rows as plain SPARQL 1.1 JSON dicts.

    bibliofabric.wikidata returns each term as a SparqlBindingValue model,
    which neither parse_bindings nor the source_records JSON encoder can
    read. The dump keeps "type" and "value" as on the wire."""
    return [
        {
            name: term.model_dump(mode="json", by_alias=True, exclude_none=True)
            if hasattr(term, "model_dump")
            else dict(term)
            for name, term in row.items()
        }
        for row in bindings
    ]


def parse_bindings(rows: list[dict[str, Any]]) -> dict[str, tuple[str | None, str | None]]:
    """Best (website, iso_language) per ISSN string from one batch's rows.

    Multiple Wikidata items can share an ISSN and language nodes can carry
    several codes, so each column takes its alphabetically first candidate
    for a stable result. Values that do not look like an ISO 639 code
    (P424 also holds 639-3 and irregular codes longer than
    journals.language can store) are dropped.
    """
    websites: dict[str, set[str]] = {}
    codes: dict[str, set[str]] = {}
    for row in rows:
        issn = row.get("issn", {}).get("value") or row.get("issnl", {}).get("value")
        if not issn:
            continue
        website = (row.get("homepage") or row.get("website") or {}).get("value")
        if website:
            websites.setdefault(issn, set()).add(website)
        raw_codes = (row.get("langCodes") or row.get("code") or {}).get("value") or ""
        for code in raw_codes.split():
            if code and 2 <= len(code) <= 8 and code.replace("-", "").isalpha():
                codes.setdefault(issn, set()).add(code)
    return {
        issn: (
            sorted(websites.get(issn, ()))[0] if issn in websites else None,
            sorted(codes.get(issn, ()))[0] if issn in codes else None,
        )
        for issn in set(websites) | set(codes)
    }


async def harvest_wikidata_journals(
    session: AsyncSession, limit: int = DEFAULT_LIMIT
) -> dict[str, Any]:
    """Run one bounded Wikidata gap-fill sweep over journals."""

    async def body(ingest) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        from bibliofabric.exceptions import APIError, NetworkError
        from bibliofabric.exceptions import TimeoutError as BibliofabricTimeout
        from bibliofabric.wikidata import WikidataClient, WikidataSettings

        # Never-asked journals first (busiest first among them), then the
        # ones asked longest ago, so a capped run never repeats the last
        # run's journals while others wait.
        pool = (
            await session.execute(
                select(Journal.issn_l, Journal.issns)
                .where(Journal.homepage_url.is_(None) | Journal.language.is_(None))
                .order_by(
                    Journal.wikidata_checked_at.asc().nulls_first(),
                    Journal.works_2020_plus.desc(),
                    Journal.issn_l,
                )
                .limit(limit)
            )
        ).all()
        if not pool:
            return {"journals_scanned": 0, "filled_homepage": 0, "filled_language": 0}
        by_issn = {value: row.issn_l for row in pool for value in issn_values_for(row)}
        values = sorted(by_issn)
        batches = [values[at : at + BATCH_ISSNS] for at in range(0, len(values), BATCH_ISSNS)]
        filled_homepage = filled_language = sparql_rows = failed_batches = 0
        last_error: Exception | None = None
        settings = WikidataSettings(timeout=SPARQL_TIMEOUT_S)
        async with WikidataClient(settings, mailto=get_settings().contact_email) as client:
            for index, batch in enumerate(batches):
                quoted = " ".join(f'"{v}"' for v in batch)
                try:
                    result = await client.sparql.query(QUERY_TEMPLATE % quoted)
                except (BibliofabricTimeout, NetworkError, APIError) as exc:
                    # WDQS cancels or drops slow queries now and then. The
                    # batch keeps no stamp, so the next run asks again.
                    failed_batches += 1
                    last_error = exc
                    logger.warning("wikidata_journals: batch %d failed: %s", index, exc)
                    continue
                # An ASK or empty answer carries no results member.
                rows = plain_rows(result.results.bindings) if result.results else []
                sparql_rows += len(rows)
                await ingest.ingest_record(
                    f"sparql:{index:04d}",
                    {"issns": batch, "rows": rows},
                )
                # Persist per-ISSN-L rows for O(1) lookup by venue_fusion.
                seen_item_keys: set[str] = set()
                for row in rows:
                    key_issn = (row.get("issn") or row.get("issnl") or {}).get("value")
                    issn_l = by_issn.get(key_issn) if key_issn else None
                    if issn_l and issn_l not in seen_item_keys:
                        seen_item_keys.add(issn_l)
                        await ingest.ingest_record(issn_l, row)
                # Writes queue on the journals write lock; the SPARQL call
                # above stays outside it (harvest/follow.py).
                await journals_write_lock(session)
                journal_t = cast(Table, Journal.__table__)
                for issn, (website, code) in parse_bindings(rows).items():
                    issn_l = by_issn.get(issn)
                    if issn_l is None:
                        continue
                    if website:
                        res = cast(
                            CursorResult[Any],
                            await session.execute(
                                journal_t.update()
                                .where(
                                    journal_t.c.issn_l == issn_l,
                                    journal_t.c.homepage_url.is_(None),
                                )
                                .values(homepage_url=website, homepage_url_source=SOURCE)
                            ),
                        )
                        filled_homepage += res.rowcount or 0
                    if code:
                        res = cast(
                            CursorResult[Any],
                            await session.execute(
                                journal_t.update()
                                .where(
                                    journal_t.c.issn_l == issn_l,
                                    journal_t.c.language.is_(None),
                                )
                                .values(language=code, language_source=SOURCE)
                            ),
                        )
                        filled_language += res.rowcount or 0
                asked = sorted({by_issn[value] for value in batch})
                await session.execute(
                    journal_t.update()
                    .where(journal_t.c.issn_l.in_(asked))
                    .values(wikidata_checked_at=func.now())
                )
                await ingest.commit()
        if failed_batches == len(batches):
            raise RuntimeError(
                f"wikidata_journals: all {failed_batches} SPARQL batches failed "
                f"(last error: {last_error!r})"
            )
        return {
            "journals_scanned": len(pool),
            "batches": len(batches),
            "failed_batches": failed_batches,
            "sparql_rows": sparql_rows,
            "filled_homepage": filled_homepage,
            "filled_language": filled_language,
        }

    return await run_harvest(
        SOURCE,
        ENTITY_TYPE,
        "null_fill",
        {"limit": limit, "query": "bibliocanon_venue_v1"},
        body,
        session,
    )
