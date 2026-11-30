"""Free-full-text sweep: Europe PMC -> work_fulltext_links.

Asks Europe PMC for every DOI of the canonical works population that
has no fresh answer stored, ``SEARCH_CHUNK`` DOIs per search request.
The corpus is PubMed/MEDLINE, so the search itself gates the sweep:
non-biomedical DOIs come back empty and get a row with ``in_epmc``
false, which keeps them out of the weekly sweep until the TTL expires.
A hit stores the PMCID, PMID, the source's own inEPMC and isOpenAccess
flags; the journal works list turns ``in_epmc`` plus a PMCID into the
"Free full text (Europe PMC)" link. Idempotent via the ``checked_at``
stamp per committing batch.
"""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from bibliofabric.europepmc import EuropePmcClient
from sqlalchemy import Integer, bindparam, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession
from ..models import WorkFullText

logger = logging.getLogger(__name__)

#: rows per upsert chunk
UPSERT_CHUNK = 2_000
#: DOIs per committing batch
BATCH_SIZE = 200
#: DOIs per search request. One request asks for many DOIs at once
#: (``DOI:"a" OR DOI:"b" ...``) and Europe PMC answers it like the single
#: queries, in the 0.2 to 6 seconds that one DOI also takes. A request
#: per DOI moved about 1,200 DOIs an hour, so a weekly run of 10,000 took
#: eight hours. The client paces the requests.
SEARCH_CHUNK = 50
#: records requested per search: every DOI of a chunk twice over
SEARCH_PAGE_SIZE = 100

#: DOIs of the canonical works population whose Europe PMC answer is
#: missing or stale.
_ELIGIBLE_SQL = text(
    """
    SELECT DISTINCT w.doi_normalized
    FROM works w
    WHERE w.doi_normalized IS NOT NULL
      AND w.retired_at IS NULL
      AND NOT EXISTS (
          SELECT 1 FROM work_fulltext_links f
          WHERE f.doi = w.doi_normalized
            AND f.checked_at >= :cutoff
      )
    ORDER BY 1
    LIMIT :max_dois
    """
).bindparams(bindparam("max_dois", type_=Integer))


def _bool(value: Any) -> bool:
    return bool(value)


async def _upsert(session: AsyncSession, rows: list[dict[str, Any]]) -> int:
    """Chunked INSERT ... ON CONFLICT DO UPDATE; checked_at re-stamps to
    now() on every rerun."""
    for at in range(0, len(rows), UPSERT_CHUNK):
        chunk = rows[at : at + UPSERT_CHUNK]
        stmt = pg_insert(cast("Any", WorkFullText.__table__)).values(chunk)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["doi"],
                set_={
                    "pmid": stmt.excluded.pmid,
                    "pmcid": stmt.excluded.pmcid,
                    "in_epmc": stmt.excluded.in_epmc,
                    "is_open_access": stmt.excluded.is_open_access,
                    "checked_at": text("now()"),
                },
            )
        )
    return len(rows)


def _doi_query(dois: Sequence[str]) -> str:
    return " OR ".join(f'DOI:"{doi}"' for doi in dois)


def _printed_doi(article: Any) -> str | None:
    """The DOI the record prints, lowercased. None for the PMC records
    Europe PMC leaves without one (one hit in eight): the DOI query
    still finds them, so the batch has to ask which asked DOI they
    answer (``_unnamed_doi``)."""
    doi = getattr(article, "doi", None)
    return doi.lower() if isinstance(doi, str) and doi else None


async def _search(client: Any, query: str, *, lite: bool = False) -> Any:
    """One page of Europe PMC search results. ``lite`` asks for the small
    records: the DOI-less lookup only counts hits."""
    return await client.articles.search(
        query=query,
        result_type="lite" if lite else "core",
        page_size=None if lite else SEARCH_PAGE_SIZE,
    )


async def _answers(client: Any, pmcid: str, dois: Sequence[str]) -> bool:
    """True when record ``pmcid`` is one of ``dois``: the Europe PMC
    index knows that DOI although the record does not print it."""
    page = await _search(client, f"PMCID:{pmcid} AND ({_doi_query(dois)})", lite=True)
    return bool(page.results)


async def _unnamed_doi(client: Any, article: Any, candidates: list[str]) -> str | None:
    """The one of ``candidates`` that the DOI-less ``article`` answers,
    found by halving: about ``log2(len(candidates))`` requests plus one
    to confirm. None when it answers none of them."""
    pmcid = article.pmcid
    if not pmcid or not candidates:
        return None
    pool = candidates
    while len(pool) > 1:
        half = len(pool) // 2
        head = pool[:half]
        pool = head if await _answers(client, pmcid, head) else pool[half:]
    return pool[0] if await _answers(client, pmcid, pool) else None


async def _one_by_one(client: Any, dois: Sequence[str]) -> dict[str, Any]:
    """The first record of each DOI's own search: the slow path a chunk
    falls back to when the batched answer cannot be mapped."""
    found: dict[str, Any] = {}
    for doi in dois:
        page = await _search(client, f'DOI:"{doi}"')
        if page.results:
            found[doi] = page.results[0]
    return found


async def _lookup_chunk(client: Any, chunk: Sequence[str]) -> dict[str, Any]:
    """Europe PMC's records for the chunk's DOIs, keyed by DOI: the
    first record per DOI, as each DOI's own search lists it. DOIs without
    a record are absent, which is the miss."""
    page = await _search(client, _doi_query(chunk))
    if (page.total or 0) > len(page.results):
        # More records than the page holds.
        return await _one_by_one(client, chunk)
    wanted = set(chunk)
    found: dict[str, Any] = {}
    unnamed: list[Any] = []
    for article in page.results:
        doi = _printed_doi(article)
        if doi is None:
            unnamed.append(article)
        elif doi not in wanted:
            # The query reached past the asked DOIs; the batch cannot say
            # which asked DOI went unanswered.
            return await _one_by_one(client, chunk)
        else:
            found.setdefault(doi, article)
    for article in unnamed:
        if not article.pmcid:
            # Nothing to ask by, and a wrong miss is not an option.
            return await _one_by_one(client, chunk)
        doi = await _unnamed_doi(client, article, [d for d in chunk if d not in found])
        if doi is not None:
            found[doi] = article
    return found


async def harvest_work_fulltext(
    session: AsyncSession, *, ttl_days: int = 90, limit: int | None = None
) -> dict[str, Any]:
    """Store Europe PMC's answer for every canonical work DOI whose
    answer is missing or stale. An empty search is an answer (the work
    is not in PubMed) and gets a row like a hit. Idempotent; stats name
    the sweep's shape. Search answers land in source_records via
    IngestSession."""
    stats: dict[str, Any] = {
        "dois_eligible": 0,
        "dois_attempted": 0,
        "hits": 0,
        "with_fulltext": 0,
        "rows_upserted": 0,
        "fetch_errors": 0,
    }

    cutoff = datetime.now(UTC) - timedelta(days=max(ttl_days, 0))
    dois = list(
        (await session.execute(_ELIGIBLE_SQL, {"cutoff": cutoff, "max_dois": limit})).scalars()
    )
    stats["dois_eligible"] = len(dois)
    ingest = IngestSession(session)
    await ingest.start_run("europepmc", "fulltext", "work_fulltext", {"via": "articles_search"})
    if not dois:
        logger.info(
            "work_fulltext harvest: every work DOI was checked within %d days",
            ttl_days,
        )
        await ingest.finish_run("completed", dict(stats))
        await session.commit()
        return stats

    batch_rows: list[dict[str, Any]] = []
    async with EuropePmcClient(mailto=get_settings().contact_email) as client:
        for batch_no, at in enumerate(range(0, len(dois), BATCH_SIZE), start=1):
            batch = dois[at : at + BATCH_SIZE]
            errored = 0
            for at_in_batch in range(0, len(batch), SEARCH_CHUNK):
                chunk = batch[at_in_batch : at_in_batch + SEARCH_CHUNK]
                try:
                    found = await _lookup_chunk(client, chunk)
                except Exception:
                    # A transient failure must not store a wrong miss;
                    # the unstamped DOIs retry on the next run.
                    errored += len(chunk)
                    continue
                for doi in chunk:
                    stats["dois_attempted"] += 1
                    article = found.get(doi)
                    payload = article.model_dump(mode="json") if article else {"hitCount": 0}
                    await ingest.ingest_record(f"doi:{doi}", payload)
                    if article is not None:
                        oa_flag: bool | None = (
                            _bool(article.is_open_access)
                            if article.is_open_access is not None
                            else None
                        )
                        row = {
                            "doi": doi,
                            "pmid": article.pmid,
                            "pmcid": article.pmcid,
                            "in_epmc": _bool(article.in_epmc),
                            "is_open_access": oa_flag,
                        }
                    else:
                        row = {
                            "doi": doi,
                            "pmid": None,
                            "pmcid": None,
                            "in_epmc": False,
                            "is_open_access": None,
                        }
                    stats["hits"] += 1 if article else 0
                    stats["with_fulltext"] += 1 if row["in_epmc"] else 0
                    batch_rows.append(row)
            try:
                stats["rows_upserted"] += await _upsert(session, batch_rows)
                await ingest.commit()
            except Exception as exc:
                raise RuntimeError(f"upsert: europepmc batch {batch_no}: {exc}") from exc
            batch_rows.clear()
            if errored:
                stats["fetch_errors"] += errored
                logger.warning(
                    "work_fulltext harvest: batch %d: %d DOIs errored, left unstamped",
                    batch_no,
                    errored,
                )
            if batch_no % 20 == 0:
                logger.info(
                    "harvest_work_fulltext: batch %d/%d rows=%d hits=%d errors=%d",
                    batch_no,
                    (len(dois) + BATCH_SIZE - 1) // BATCH_SIZE,
                    stats["rows_upserted"],
                    stats["hits"],
                    stats["fetch_errors"],
                )
    logger.info("harvest_work_fulltext: %s", stats)
    final = await ingest.finish_run("completed", dict(stats))
    await session.commit()
    return final
