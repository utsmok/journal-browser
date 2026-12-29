"""Reference lists from the article's own JATS document (Europe PMC).

OpenAlex holds no references for some works whose article does have a
reference list. For a citing row without OpenAlex references whose PMCID
Europe PMC holds full text for, this step reads the JATS document through
bibliofabric, resolves the reference DOIs to OpenAlex works, and adds the
edges with refs_source 'jats'. Every asked row ends in one of three
states: jats_refs_count (the entries of the article's own list, 0 when
the document has a body and lists none), jats_refs_reason (no open full
text, withheld, no body, or not a JATS article), or neither, which means
not asked. A row is asked once; the caller commits.
"""

import logging
from collections.abc import Callable
from typing import Any

from bibliofabric.exceptions import (
    BibliofabricError,
    NotFoundError,
    RateLimitError,
    ValidationError,
    WithheldError,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Institution
from .cited_works import _INSERT_CITED_IDS_SQL, _bare, _rowcount

logger = logging.getLogger(__name__)

#: Why the article's own list could not be read (jats_refs_reason).
NO_FULL_TEXT = "no_full_text"
WITHHELD = "withheld"
NO_BODY = "no_body"
BAD_DOCUMENT = "bad_document"

#: Citing rows without OpenAlex references that Europe PMC holds full
#: text for and that were never asked. Shortcut: asked once, so a document
#: Europe PMC opens later keeps its reason; reset jats_refs_reason to re-ask.
_DUE_SQL = text(
    """
    SELECT cr.pure_uuid, cr.w_id, f.pmcid
    FROM citing_work_refs cr
    JOIN works w
      ON w.institution_id = cr.institution_id AND w.pure_uuid = cr.pure_uuid
    JOIN work_fulltext_links f ON f.doi = w.doi_normalized
    WHERE cr.institution_id = :iid
      AND (cr.refs_count IS NULL OR cr.refs_count = 0)
      AND cr.jats_refs_count IS NULL
      AND cr.jats_refs_reason IS NULL
      AND f.in_epmc
      AND f.pmcid IS NOT NULL
    ORDER BY cr.pure_uuid, cr.w_id
    """
)

# refs_source follows the two counts: both when each list has entries,
# the one that has, or null when neither does.
_STAMP_READ_SQL = text(
    """
    UPDATE citing_work_refs SET jats_refs_count = :count,
           refs_source = CASE
               WHEN :count > 0 AND COALESCE(refs_count, 0) > 0 THEN 'both'
               WHEN :count > 0 THEN 'jats'
               WHEN COALESCE(refs_count, 0) > 0 THEN 'openalex'
               ELSE NULL
           END,
           updated_at = now()
    WHERE institution_id = :iid AND pure_uuid = :pure_uuid AND w_id = :w_id
    """
)

_STAMP_REASON_SQL = text(
    """
    UPDATE citing_work_refs SET jats_refs_reason = :reason, updated_at = now()
    WHERE institution_id = :iid AND pure_uuid = :pure_uuid AND w_id = :w_id
    """
)

# The article's list only adds edges; an edge OpenAlex also lists becomes 'both'.
_ADD_EDGES_SQL = text(
    """
    INSERT INTO work_references (institution_id, pure_uuid, cited_w_id, refs_source)
    SELECT :iid, :pure_uuid, x, 'jats'
    FROM unnest(CAST(:ids AS text[])) AS x
    ON CONFLICT (institution_id, pure_uuid, cited_w_id) DO UPDATE
      SET refs_source = 'both'
      WHERE work_references.refs_source = 'openalex'
    """
)


def reference_dois(article: Any) -> list[str]:
    """Distinct DOIs of an article's reference list, in list order."""
    return list(dict.fromkeys(ref.doi for ref in article.references if ref.doi))


def read_state(article: Any) -> tuple[int | None, str | None]:
    """(jats_refs_count, jats_refs_reason) of one parsed document. The
    count says nothing without a body: an abstract-only record and the
    stub of a withheld article declare no references either."""
    if not article.has_body:
        return None, NO_BODY
    return len(article.references), None


async def _read(europepmc: Any, pmcid: str) -> tuple[int | None, str | None, list[str]] | None:
    """The state one document gives, or None when the fetch failed in a
    way the next run should retry. A rate limit propagates: the caller
    stops the step."""
    try:
        article = await europepmc.articles.full_text(pmcid)
    except RateLimitError:
        raise
    except WithheldError:
        return None, WITHHELD, []
    except NotFoundError:
        return None, NO_FULL_TEXT, []
    except ValidationError:
        return None, BAD_DOCUMENT, []
    except BibliofabricError:
        logger.warning("cited_references_jats: full text of %s failed", pmcid, exc_info=True)
        return None
    count, reason = read_state(article)
    return count, reason, reference_dois(article) if count else []


def _work_id(work: Any) -> str | None:
    """Bare W-id of a Work model or a payload dict."""
    return _bare(work.get("id") if isinstance(work, dict) else getattr(work, "id", None))


async def references(
    session: AsyncSession,
    institution: Institution,
    europepmc: Any,
    openalex: Any,
    *,
    stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Read the article's own reference list of every due citing row of
    the institution, add the edges it resolves, queue unseen cited ids,
    and stamp each row's state. A Europe PMC rate limit stops the step;
    the rows not reached stay due for the next run. The caller commits."""
    rows = (await session.execute(_DUE_SQL, {"iid": institution.id})).all()
    stats: dict[str, Any] = {
        "works_due": len(rows),
        "works_read": 0,
        "works_no_list": 0,
        "reasons": {},
        "edges": 0,
        "new_cited": 0,
        "unresolved_dois": 0,
    }
    # One read per PMCID: two W-ids of one Pure work share the document.
    documents: dict[str, tuple[int | None, str | None, list[str]]] = {}
    read: list[tuple[str, str, tuple[int | None, str | None, list[str]]]] = []
    for pure_uuid, w_id, pmcid in rows:
        if stop is not None and stop():
            stats["stopped"] = 1
            break
        if pmcid not in documents:
            try:
                state = await _read(europepmc, pmcid)
            except RateLimitError as exc:
                logger.warning(
                    "cited_references_jats: Europe PMC rate limit on %s; stopping, "
                    "the rows not reached stay due (%s)",
                    pmcid,
                    exc,
                )
                stats["rate_limited"] = 1
                break
            if state is None:
                continue
            documents[pmcid] = state
        read.append((pure_uuid, w_id, documents[pmcid]))

    dois = sorted({doi for _, _, (_, _, listed) in read for doi in listed})
    found = await openalex.works.batch_get(dois, field="doi") if dois else {}
    resolved = {
        doi: work_id for doi, work in found.items() if (work_id := _work_id(work)) is not None
    }
    for pure_uuid, w_id, (count, reason, listed) in read:
        key = {"iid": institution.id, "pure_uuid": pure_uuid, "w_id": w_id}
        if reason is not None:
            await session.execute(_STAMP_REASON_SQL, {**key, "reason": reason})
            stats["reasons"][reason] = stats["reasons"].get(reason, 0) + 1
            continue
        stats["works_read"] += 1
        stats["works_no_list"] += int(count == 0)
        await session.execute(_STAMP_READ_SQL, {**key, "count": count})
        # Two DOIs OpenAlex merged into one work make one edge.
        ids = sorted({resolved[doi] for doi in set(listed) if doi in resolved})
        stats["unresolved_dois"] += len(set(listed) - resolved.keys())
        if ids:
            edges = await session.execute(
                _ADD_EDGES_SQL, {"iid": institution.id, "pure_uuid": pure_uuid, "ids": ids}
            )
            stats["edges"] += _rowcount(edges)
            stats["new_cited"] += _rowcount(
                await session.execute(_INSERT_CITED_IDS_SQL, {"ids": ids})
            )
    logger.info("cited_references_jats[%s]: %s", institution.code, stats)
    return stats
