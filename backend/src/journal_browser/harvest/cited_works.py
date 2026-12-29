"""Cited-works harvest (docs/plans/cited-works.md): which works UT
researchers cite, measured by the reference lists of their own works.

Five steps, each idempotent and named in its errors:

seed        citing_work_refs rows for every confirmed OpenAlex identity of
            the institution's non-retired Pure works from from_year onward.
references  per Pure work: fetch every citing W-id's referenced_works
            ($0 singleton GETs), merge the ids, replace the work's
            work_references rows, queue new cited ids as pending.
cited       batches of 500 cited_works rows claimed with FOR UPDATE SKIP
            LOCKED; one metadata GET per id, the payload into
            source_records (entity cited_work, through IngestSession) and
            the projection into the row.
publishers  cache every publisher id of a stored lineage in
            openalex_publishers (cache_publishers).
project     rebuild cited_reference_facts for one institution, then bump
            the cache epoch.

The pure projection is `cited_work_row(payload)`; the caller resolves
`journal_issn_l` (journals.issn_l by source_id, else source_issn_l).
"""

import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from bibliofabric.exceptions import BibliofabricError, ValidationError
from bibliofabric.openalex import OpenAlexClient
from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from ..config import get_settings
from ..identifiers import normalize_doi
from ..ingest import IngestSession, bump_cache_epoch
from ..models import CitedWork, Institution
from ..models.cited import NO_PUBLISHER_ID
from ..queries import CITED_WORK_UNITS_SQL, cited_kind_sql
from .common import canonical_oa_status, openalex_budget_ok, paced_single_gets, run_harvest
from .publishers import cache_publishers

logger = logging.getLogger(__name__)

SOURCE = "openalex"
ENTITY_TYPE = "cited_work"
FILTER_SET = "cited-works"

#: Fields one cited-work GET asks for; the stored payload keeps exactly
#: these keys, so the reprojection reads the shape it wrote.
CITED_SELECT = [
    "id",
    "doi",
    "display_name",
    "type",
    "publication_date",
    "publication_year",
    "language",
    "primary_location",
    "best_oa_location",
    "open_access",
    "locations",
    "apc_list",
    "is_retracted",
    "is_paratext",
    "cited_by_count",
    "primary_topic",
    "parent_works",
    "indexed_in",
]

#: Fields one citing-work GET asks for; reference lists are not stored raw.
REFS_SELECT = ["id", "referenced_works", "referenced_works_count"]

# Failed cited fetches give up after this many attempts.
MAX_ATTEMPTS = 5
#: Session-level advisory lock key for the whole job (pg_try_advisory_lock):
#: a second concurrent run exits instead of splitting the rate budget,
#: superseding the other run's harvest_runs row, or racing the project
#: step's DELETE+INSERT. Distinct from follow.JOURNALS_WRITE_LOCK_KEY.
RUN_LOCK_KEY = 7_340_002
# cited_works rows claimed per batch/transaction.
BATCH_SIZE = 500
# Pure works between commits in the references step.
REFS_COMMIT_EVERY = 200
# cited_works budget checks during the backfill.
BUDGET_EVERY_BATCHES = 50
# Fetched cited works between facts projections during a long backfill.
# Each projection rewrites the whole facts table (2.3 million rows, about
# 3 GB on 2026-12-04), so a short interval saturated the live host's disk
# on 2026-12-04; the run's final projection covers everything anyway.
PROJECT_EVERY_FETCHED = 500_000
# source_records rows per reproject page.
REPROJECT_PAGE_SIZE = 500

_CITED_TABLE = str(CitedWork.__tablename__)

# The queue predicate one row must satisfy to be fetched again. Rows this
# run already marked failed are excluded: without that, the next batch
# would reclaim them (attempts < cap), fail them again, and eventually
# drain the queue down to one all-failed batch that aborts the run.
# `{scope}` is empty, or the cited works of one citing year (a phased
# backfill, --citing-year).
_SCOPE_SQL = """
      AND w_id IN (
          SELECT wr.cited_w_id
          FROM work_references wr
          JOIN citing_work_refs cr
            ON cr.institution_id = wr.institution_id AND cr.pure_uuid = wr.pure_uuid
          WHERE wr.institution_id = :iid AND cr.citing_year = :year
      )
"""
_CLAIM_SQL_TEMPLATE = f"""
    SELECT w_id, status, attempts
    FROM {_CITED_TABLE}
    WHERE w_id != ALL(:seen_failed)
      AND (status = 'pending'
           OR (status = 'failed' AND attempts < :max_attempts)
           OR (status = 'ok' AND fetched_at < CASE WHEN oa_status = 'closed'
                                                   THEN CAST(:closed_cutoff AS timestamptz)
                                                   ELSE CAST(:normal_cutoff AS timestamptz) END)
           OR (status = 'not_found' AND fetched_at < :normal_cutoff)){{scope}}
    ORDER BY w_id
    LIMIT :batch_size
    FOR UPDATE SKIP LOCKED
    """
_CLAIM_SQL = text(_CLAIM_SQL_TEMPLATE.format(scope=""))
_CLAIM_SCOPED_SQL = text(_CLAIM_SQL_TEMPLATE.format(scope=_SCOPE_SQL))

_UPDATE_OK_SQL = text(
    f"""
    UPDATE {_CITED_TABLE} SET
        status = 'ok',
        attempts = 0,
        fetched_at = :fetched_at,
        resolved_w_id = :resolved_w_id,
        doi_normalized = :doi_normalized,
        title = :title,
        work_type = :work_type,
        language = :language,
        is_retracted = :is_retracted,
        is_paratext = :is_paratext,
        publication_year = :publication_year,
        publication_date = :publication_date,
        source_id = :source_id,
        source_name = :source_name,
        source_type = :source_type,
        source_issn_l = :source_issn_l,
        journal_issn_l = :journal_issn_l,
        source_is_oa = :source_is_oa,
        source_in_doaj = :source_in_doaj,
        host_org_id = :host_org_id,
        host_org_name = :host_org_name,
        publisher_lineage = :publisher_lineage,
        publisher_lineage_names = :publisher_lineage_names,
        top_publisher_id = :top_publisher_id,
        top_publisher_name = :top_publisher_name,
        is_oa = :is_oa,
        oa_status = :oa_status,
        oa_url = :oa_url,
        any_repository_has_fulltext = :any_repository_has_fulltext,
        best_oa_host = :best_oa_host,
        best_oa_version = :best_oa_version,
        best_oa_license = :best_oa_license,
        primary_license = :primary_license,
        licenses = :licenses,
        apc_list_usd = :apc_list_usd,
        cited_by_count = :cited_by_count,
        primary_topic_id = :primary_topic_id,
        subfield = :subfield,
        field = :field,
        domain = :domain,
        parent_w_id = :parent_w_id,
        updated_at = now()
    WHERE w_id = :w_id
    """
)

# A 404 stamps fetched_at (the refresh TTL reads it); a transient error
# only counts an attempt, keeping the previous fetched_at.
_UPDATE_NOT_FOUND_SQL = text(
    f"""
    UPDATE {_CITED_TABLE} SET status = 'not_found', attempts = 0,
           fetched_at = :fetched_at, updated_at = now()
    WHERE w_id = :w_id
    """
)

_UPDATE_FAILED_SQL = text(
    f"""
    UPDATE {_CITED_TABLE} SET status = 'failed', attempts = :attempts,
           updated_at = now()
    WHERE w_id = :w_id
    """
)

# A refresh failure of an ok/not_found row keeps its status and its data
# (the row stays due by its TTL, so the next run retries it); only the
# attempt count moves, so the failing cohort stays visible.
_BUMP_ATTEMPTS_SQL = text(
    f"""
    UPDATE {_CITED_TABLE} SET attempts = :attempts, updated_at = now()
    WHERE w_id = :w_id
    """
)

# Reprojection moves only the projected columns: the queue state a row
# already carries stays.
_UPDATE_PROJECTED_SQL = text(
    f"""
    UPDATE {_CITED_TABLE} SET
        resolved_w_id = :resolved_w_id,
        doi_normalized = :doi_normalized,
        title = :title,
        work_type = :work_type,
        language = :language,
        is_retracted = :is_retracted,
        is_paratext = :is_paratext,
        publication_year = :publication_year,
        publication_date = :publication_date,
        source_id = :source_id,
        source_name = :source_name,
        source_type = :source_type,
        source_issn_l = :source_issn_l,
        journal_issn_l = :journal_issn_l,
        source_is_oa = :source_is_oa,
        source_in_doaj = :source_in_doaj,
        host_org_id = :host_org_id,
        host_org_name = :host_org_name,
        publisher_lineage = :publisher_lineage,
        publisher_lineage_names = :publisher_lineage_names,
        top_publisher_id = :top_publisher_id,
        top_publisher_name = :top_publisher_name,
        is_oa = :is_oa,
        oa_status = :oa_status,
        oa_url = :oa_url,
        any_repository_has_fulltext = :any_repository_has_fulltext,
        best_oa_host = :best_oa_host,
        best_oa_version = :best_oa_version,
        best_oa_license = :best_oa_license,
        primary_license = :primary_license,
        licenses = :licenses,
        apc_list_usd = :apc_list_usd,
        cited_by_count = :cited_by_count,
        primary_topic_id = :primary_topic_id,
        subfield = :subfield,
        field = :field,
        domain = :domain,
        parent_w_id = :parent_w_id,
        updated_at = now()
    WHERE w_id = :w_id
    """
)

_INSERT_CITED_IDS_SQL = text(
    """
    INSERT INTO cited_works (w_id, status, attempts, updated_at)
    SELECT x, 'pending', 0, now()
    FROM unnest(CAST(:ids AS text[])) AS x
    ON CONFLICT (w_id) DO NOTHING
    """
)

_REPLACE_EDGES_SQL = text(
    """
    INSERT INTO work_references (institution_id, pure_uuid, cited_w_id, refs_source)
    SELECT :iid, :pure_uuid, x, 'openalex'
    FROM unnest(CAST(:ids AS text[])) AS x
    ON CONFLICT (institution_id, pure_uuid, cited_w_id) DO UPDATE
      SET refs_source = 'both'
      WHERE work_references.refs_source = 'jats'
    """
)

# The OpenAlex list replaces only the edges it sourced: an edge the
# article's own list found stays, and drops to 'jats' when OpenAlex stops
# listing it.
_DEMOTE_UNLISTED_EDGES_SQL = text(
    """
    UPDATE work_references SET refs_source = 'jats'
    WHERE institution_id = :iid AND pure_uuid = :pure_uuid
      AND refs_source = 'both' AND cited_w_id <> ALL(coalesce(CAST(:ids AS text[]), '{}'))
    """
)

_DELETE_OPENALEX_EDGES_SQL = text(
    """
    DELETE FROM work_references
    WHERE institution_id = :iid AND pure_uuid = :pure_uuid AND refs_source = 'openalex'
    """
)

# refs_source follows the two counts: both when each list has entries,
# the one that has, or null when neither does.
_STAMP_REF_OK_SQL = text(
    """
    UPDATE citing_work_refs SET status = :status, refs_count = :refs,
           refs_source = CASE
               WHEN COALESCE(:refs, 0) > 0 THEN
                   CASE WHEN COALESCE(jats_refs_count, 0) > 0 THEN 'both' ELSE 'openalex' END
               WHEN COALESCE(jats_refs_count, 0) > 0 THEN 'jats'
               ELSE NULL
           END,
           fetched_at = :fetched_at, updated_at = now()
    WHERE institution_id = :iid AND pure_uuid = :pure_uuid AND w_id = :w_id
    """
)

_STAMP_REF_FAILED_SQL = text(
    """
    UPDATE citing_work_refs SET status = 'failed', updated_at = now()
    WHERE institution_id = :iid AND pure_uuid = :pure_uuid AND w_id = :w_id
    """
)

# The seed predicate: confirmed OpenAlex identity + live Pure work in the
# window. source_pk is stored as the full OpenAlex URL (harvest.enrich
# confirms with work.id); split_part keeps bare and URL forms equal.
_SEED_PREDICATE = """
    wi.source = 'openalex'
    AND wi.status = 'confirmed'
    AND w.retired_at IS NULL
    AND w.year >= :from_year
"""

# The works-side predicate alone: the refresh refreshes whatever rows are
# left after the insert; rows outside the citable set the delete below
# removes.
_SEED_WORKS_PREDICATE = """
    w.retired_at IS NULL
    AND w.year >= :from_year
"""

_SEED_INSERT_SQL = text(
    f"""
    INSERT INTO citing_work_refs
        (institution_id, w_id, pure_uuid, citing_year, citing_work_type, status, updated_at)
    SELECT wi.institution_id, split_part(wi.source_pk, '/', -1), wi.work_id,
           w.year, w.work_type, 'pending', now()
    FROM work_identity wi
    JOIN works w
      ON w.institution_id = wi.institution_id AND w.pure_uuid = wi.work_id
    WHERE wi.institution_id = :iid AND {_SEED_PREDICATE}
    ON CONFLICT (institution_id, w_id, pure_uuid) DO NOTHING
    """
)

_SEED_REFRESH_SQL = text(
    f"""
    UPDATE citing_work_refs cr
    SET citing_year = w.year,
        citing_work_type = w.work_type,
        updated_at = now()
    FROM works w
    WHERE w.institution_id = cr.institution_id
      AND w.pure_uuid = cr.pure_uuid
      AND cr.institution_id = :iid
      AND {_SEED_WORKS_PREDICATE}
      AND (cr.citing_year IS DISTINCT FROM w.year
           OR cr.citing_work_type IS DISTINCT FROM w.work_type)
    """
)

_SEED_DELETE_ORPHAN_EDGES_SQL = text(
    f"""
    DELETE FROM work_references wr
    WHERE wr.institution_id = :iid
      AND NOT EXISTS (
          SELECT 1
          FROM work_identity wi
          JOIN works w
            ON w.institution_id = wi.institution_id AND w.pure_uuid = wi.work_id
          WHERE wi.institution_id = wr.institution_id
            AND wi.work_id = wr.pure_uuid
            AND {_SEED_PREDICATE}
      )
    """
)

_SEED_DELETE_ORPHAN_REFS_SQL = text(
    f"""
    DELETE FROM citing_work_refs cr
    WHERE cr.institution_id = :iid
      AND NOT EXISTS (
          SELECT 1
          FROM work_identity wi
          JOIN works w
            ON w.institution_id = wi.institution_id AND w.pure_uuid = wi.work_id
          WHERE wi.institution_id = cr.institution_id
            AND wi.work_id = cr.pure_uuid
            AND split_part(wi.source_pk, '/', -1) = cr.w_id
            AND {_SEED_PREDICATE}
      )
    """
)

# Per-rule gates shared by every read_matches branch: `source_types`
# narrows the cited work's source_type, and from_year/to_year bound the
# CITED work's publication_year (a bounded rule never matches a null
# year, because the comparisons come out NULL).
_READ_RULE_GATES = """
          AND (rr.source_types IS NULL OR cw.source_type = ANY(rr.source_types))
          AND (rr.from_year IS NULL OR cw.publication_year >= rr.from_year)
          AND (rr.to_year IS NULL OR cw.publication_year <= rr.to_year)"""

_PROJECT_SQL_TEMPLATE = """
    WITH own_ids AS (
        SELECT split_part(source_pk, '/', -1) AS w_id
        FROM work_identity
        WHERE institution_id = :iid
          AND source = 'openalex'
          AND status = 'confirmed'
    ),
    citing AS (
        SELECT institution_id, pure_uuid,
               max(citing_year) AS citing_year,
               max(citing_work_type) AS citing_work_type
        FROM citing_work_refs
        WHERE institution_id = :iid
        GROUP BY institution_id, pure_uuid
    ),
    -- Read access of one institution, resolved once per distinct cited
    -- work instead of per fact. Only current read deals count (end_year
    -- IS NULL or from the current year on). Rule precedence issn,
    -- source, publisher, deal_journals; ties go to the lowest
    -- read_deals.id. The deal_journals rule reuses the publishing-deal
    -- coverage semantics of the lateral below (excluded=false, journal
    -- override honoured).
    read_live AS (
        SELECT rd.id, rd.deal_id
        FROM read_deals rd
        WHERE rd.institution_id = :iid
          AND (rd.end_year IS NULL OR rd.end_year >= EXTRACT(YEAR FROM CURRENT_DATE))
    ),
    read_rules AS (
        SELECT rr.read_deal_id, rdl.deal_id, rr.rule_type, rr.value,
               rr.source_types, rr.from_year, rr.to_year
        FROM read_deal_rules rr
        JOIN read_live rdl ON rdl.id = rr.read_deal_id
    ),
    read_deal_journals AS (
        SELECT DISTINCT di.deal_id, dj.issn_l
        FROM deal_journals dj
        JOIN deal_institutions di
          ON di.deal_id = dj.deal_id AND di.institution_id = :iid
        WHERE dj.excluded = false
          AND di.deal_id IN (SELECT deal_id FROM read_rules WHERE rule_type = 'deal_journals')
          AND (
            (di.journal_override IS TRUE AND dj.institution_id = di.institution_id)
            OR (di.journal_override IS NOT TRUE AND dj.institution_id IS NULL)
          )
    ),
    read_matches AS (
        SELECT cw.w_id, rr.read_deal_id, 1 AS prec
        FROM read_rules rr
        JOIN cited_works cw ON cw.journal_issn_l = rr.value
        WHERE rr.rule_type = 'issn'{gates}
        UNION ALL
        SELECT cw.w_id, rr.read_deal_id, 2
        FROM read_rules rr
        JOIN cited_works cw ON cw.source_id = rr.value
        WHERE rr.rule_type = 'source'{gates}
        UNION ALL
        SELECT cw.w_id, rr.read_deal_id, 3
        FROM read_rules rr
        JOIN cited_works cw ON rr.value = ANY(cw.publisher_lineage)
        WHERE rr.rule_type = 'publisher'{gates}
        UNION ALL
        SELECT cw.w_id, rr.read_deal_id, 4
        FROM read_rules rr
        JOIN cited_works cw
          ON cw.journal_issn_l IN (
              SELECT rdj.issn_l FROM read_deal_journals rdj WHERE rdj.deal_id = rr.deal_id
          )
        WHERE rr.rule_type = 'deal_journals'{gates}
    ),
    read_pick AS (
        SELECT DISTINCT ON (rm.w_id) rm.w_id, rm.read_deal_id
        FROM read_matches rm
        ORDER BY rm.w_id, rm.prec, rm.read_deal_id
    )
    INSERT INTO cited_reference_facts (
        institution_id, pure_uuid, cited_w_id, citing_year, citing_work_type,
        age_years, cited_is_own, deal_id, read_deal_id,
        publication_year, work_type, language, source_id, source_type,
        resolved_w_id, journal_issn_l, host_org_id, host_org_name,
        top_publisher_id, top_publisher_name, is_oa, oa_status, best_oa_host,
        best_oa_license, primary_topic_id, subfield, field, domain, kind,
        is_retracted, is_paratext
    )
    SELECT
        wr.institution_id,
        wr.pure_uuid,
        wr.cited_w_id,
        cr.citing_year,
        cr.citing_work_type,
        (cr.citing_year - cw.publication_year)::smallint,
        -- Two equality probes, each a hashed subplan over own_ids. One
        -- EXISTS with an OR over both ids ran an index scan of all
        -- identities per row (20 minutes and counting on 348k rows).
        EXISTS (SELECT 1 FROM own_ids o WHERE o.w_id = wr.cited_w_id)
        OR EXISTS (SELECT 1 FROM own_ids o WHERE o.w_id = cw.resolved_w_id),
        deal.deal_id,
        rp.read_deal_id,
        cw.publication_year,
        cw.work_type,
        cw.language,
        cw.source_id,
        cw.source_type,
        cw.resolved_w_id,
        cw.journal_issn_l,
        cw.host_org_id,
        cw.host_org_name,
        cw.top_publisher_id,
        cw.top_publisher_name,
        cw.is_oa,
        cw.oa_status,
        cw.best_oa_host,
        cw.best_oa_license,
        cw.primary_topic_id,
        cw.subfield,
        cw.field,
        cw.domain,
        {kind},
        cw.is_retracted,
        cw.is_paratext
    FROM work_references wr
    JOIN citing cr
      ON cr.institution_id = wr.institution_id AND cr.pure_uuid = wr.pure_uuid
    JOIN cited_works cw ON cw.w_id = wr.cited_w_id
    LEFT JOIN LATERAL (
        SELECT d.id AS deal_id
        FROM deal_journals dj
        JOIN deals d ON d.id = dj.deal_id AND d.status = 'current'
        JOIN deal_institutions di
          ON di.deal_id = d.id AND di.institution_id = wr.institution_id
        WHERE dj.issn_l = cw.journal_issn_l
          AND dj.excluded = false
          AND (
            (di.journal_override IS TRUE AND dj.institution_id = di.institution_id)
            OR (di.journal_override IS NOT TRUE AND dj.institution_id IS NULL)
          )
        ORDER BY d.end_year DESC NULLS LAST
        LIMIT 1
    ) deal ON true
    LEFT JOIN read_pick rp ON rp.w_id = cw.w_id
    WHERE wr.institution_id = :iid
    """

_PROJECT_SQL = text(_PROJECT_SQL_TEMPLATE.format(gates=_READ_RULE_GATES, kind=cited_kind_sql("cw")))


def _rowcount(result: Any) -> int:
    """Insert/update row count of an INSERT ... SELECT or executemany."""
    return cast(CursorResult[Any], result).rowcount or 0


def _bare(openalex_id: Any) -> str | None:
    """'https://openalex.org/W123' -> 'W123'; None for unusable ids."""
    if not isinstance(openalex_id, str) or not openalex_id:
        return None
    return openalex_id.rsplit("/", 1)[-1] or None


def _chunks(items: Sequence[Any], size: int) -> Iterable[list[Any]]:
    for at in range(0, len(items), size):
        yield items[at : at + size]


def _selected_payload(result: Any) -> dict[str, Any]:
    """Payload dict for one fetched entity: model_dump (bibliofabric Work)
    or a copied dict (test fakes), pruned to the select list so the stored
    payload matches what OpenAlex sent."""
    dump = getattr(result, "model_dump", None)
    data = dump(mode="json") if dump is not None else dict(result)
    return {k: data[k] for k in CITED_SELECT if k in data}


def _refs_payload(result: Any) -> dict[str, Any]:
    """The id/referenced_works/referenced_works_count view of one fetched
    citing work."""
    dump = getattr(result, "model_dump", None)
    data = dump(mode="json") if dump is not None else dict(result)
    return {k: data[k] for k in REFS_SELECT if k in data}


def _fetcher(client: OpenAlexClient, select_fields: list[str]) -> Callable[[str], Awaitable[Any]]:
    """paced_single_gets wants a one-argument get; pin the select list."""

    async def get(w_id: str) -> Any:
        return await client.works.get(w_id, select=select_fields)

    return get


def cited_work_row(payload: dict[str, Any]) -> dict[str, Any]:
    """Projected cited_works columns for one work payload (bare ids
    everywhere). `journal_issn_l` is resolved by the caller from the
    journals table; `w_id` and the queue columns are the caller's too."""
    primary = payload.get("primary_location") or {}
    source = primary.get("source") or {}
    best = payload.get("best_oa_location") or {}
    best_source = best.get("source") or {}
    oa = payload.get("open_access") or {}
    topic = payload.get("primary_topic") or {}
    apc_usd = (payload.get("apc_list") or {}).get("value_usd")
    licenses = sorted(
        {lic for loc in payload.get("locations") or [] if (lic := loc.get("license"))}
    )
    lineage = [
        bare_id
        for entry in source.get("host_organization_lineage") or []
        if (bare_id := _bare(entry))
    ]
    lineage_names = [
        name
        for entry in source.get("host_organization_lineage_names") or []
        if (name := (str(entry).strip() or None))
    ]
    if not lineage and source.get("host_organization"):
        # A host without a served lineage is its own lineage root.
        host = _bare(source.get("host_organization"))
        host_name = (source.get("host_organization_name") or "").strip() or None
        lineage = [host] if host else []
        lineage_names = [host_name] if host_name else []
    source_id = _bare(source.get("id"))
    lineage_root = lineage[-1] if lineage else None
    # A repository as the primary source, or a lineage root that is not a
    # publisher (an institution id), is no reading deal: the work joins the
    # shared "No publisher" bundle. The raw lineage stays stored; the
    # imprint level (host_org_id) moves to the primary source id so the
    # expanded bundle row lists the repositories. A work without a source
    # or without any lineage stays "unknown publisher" (metadata missing).
    no_publisher = source_id is not None and (
        source.get("type") == "repository"
        or (lineage_root is not None and not lineage_root.startswith("P"))
    )
    if no_publisher:
        host_org_id = source_id
        top_publisher_id = NO_PUBLISHER_ID
        top_publisher_name = None
    else:
        host_org_id = _bare(source.get("host_organization"))
        top_publisher_id = lineage_root
        top_publisher_name = lineage_names[-1] if lineage_names else None

    def _name(block: Any) -> str | None:
        return (block.get("display_name") or "").strip() or None

    return {
        "doi_normalized": normalize_doi(payload.get("doi")),
        "title": (payload.get("display_name") or "").strip() or None,
        "work_type": payload.get("type"),
        "language": payload.get("language"),
        "is_retracted": bool(payload.get("is_retracted")),
        "is_paratext": bool(payload.get("is_paratext")),
        "publication_year": payload.get("publication_year"),
        "publication_date": payload.get("publication_date"),
        "source_id": source_id,
        "source_name": _name(source),
        "source_type": source.get("type"),
        "source_issn_l": source.get("issn_l"),
        "source_is_oa": source.get("is_oa"),
        "source_in_doaj": source.get("is_in_doaj"),
        "host_org_id": host_org_id,
        "host_org_name": (source.get("host_organization_name") or "").strip() or None,
        "publisher_lineage": lineage or None,
        "publisher_lineage_names": lineage_names or None,
        "top_publisher_id": top_publisher_id,
        "top_publisher_name": top_publisher_name,
        "is_oa": oa.get("is_oa"),
        "oa_status": canonical_oa_status(oa.get("oa_status")),
        "oa_url": oa.get("oa_url"),
        "any_repository_has_fulltext": oa.get("any_repository_has_fulltext"),
        "best_oa_host": (
            None
            if not best
            else "repository"
            if best_source.get("type") == "repository"
            else "publisher"
        ),
        "best_oa_version": best.get("version"),
        "best_oa_license": best.get("license"),
        "primary_license": primary.get("license"),
        "licenses": licenses or None,
        "apc_list_usd": (
            Decimal(str(apc_usd))
            if isinstance(apc_usd, int | float) and not isinstance(apc_usd, bool)
            else None
        ),
        "cited_by_count": payload.get("cited_by_count"),
        "primary_topic_id": _bare(topic.get("id")),
        "subfield": _name(topic.get("subfield") or {}),
        "field": _name(topic.get("field") or {}),
        "domain": _name(topic.get("domain") or {}),
        "parent_w_id": next(
            (
                bare_id
                for entry in payload.get("parent_works") or []
                if isinstance(entry, dict) and (bare_id := _bare(entry.get("id")))
            ),
            None,
        ),
    }


async def _journal_issn_map(session: AsyncSession, source_ids: list[str]) -> dict[str, str]:
    """journals.openalex_id -> issn_l for a batch of source ids."""
    if not source_ids:
        return {}
    rows = await session.execute(
        text("SELECT openalex_id, issn_l FROM journals WHERE openalex_id = ANY(:ids)"),
        {"ids": source_ids},
    )
    return {sid: issn_l for sid, issn_l in rows.all() if issn_l}


async def seed(session: AsyncSession, institution: Institution, from_year: int) -> dict[str, int]:
    """Sync citing_work_refs with the institution's citable set: insert
    pending rows for new (w_id, pure_uuid) pairs, refresh the copied
    works columns, and drop rows (and their edges) that left the set.
    Pure SQL, idempotent; the caller commits."""
    params = {"iid": institution.id, "from_year": from_year}
    stats = {
        "seeded": _rowcount(await session.execute(_SEED_INSERT_SQL, params)),
        "refreshed": _rowcount(await session.execute(_SEED_REFRESH_SQL, params)),
        "removed_edges": _rowcount(await session.execute(_SEED_DELETE_ORPHAN_EDGES_SQL, params)),
        "removed_refs": _rowcount(await session.execute(_SEED_DELETE_ORPHAN_REFS_SQL, params)),
    }
    logger.info("cited_works seed[%s]: %s", institution.code, stats)
    return stats


async def references(
    session: AsyncSession,
    institution: Institution,
    client: OpenAlexClient,
    *,
    stop: Callable[[], bool] | None = None,
    citing_year: int | None = None,
) -> dict[str, Any]:
    """Fetch the reference lists of every due Pure work of the
    institution. Due: any citing row pending/failed, or an ok or
    not_found row older than the refs TTL (a 404 can turn into a hit when
    OpenAlex later merges a live work into the dead id);
    ``citing_year`` narrows that to one citing year, for a
    backfill in phases. One Pure work is one unit of work: its W-ids'
    reference lists merge into one edge set, replaced together with the
    row stamps. A 404 marks that row not_found, other errors failed; when
    every W-id of a work fails, its old edges stay. New cited ids queue as
    pending. The W-ids of REFS_COMMIT_EVERY works are fetched together
    ($0 singleton GETs, paced by the client's limiter) and committed in
    one transaction."""
    cutoff = datetime.now(UTC) - timedelta(days=get_settings().cited_works_refs_ttl_days)
    params: dict[str, Any] = {"iid": institution.id, "cutoff": cutoff}
    year_sql = ""
    if citing_year is not None:
        year_sql = " AND citing_year = :year"
        params["year"] = citing_year
    due = [
        row[0]
        for row in (
            await session.execute(
                text(
                    "SELECT DISTINCT pure_uuid FROM citing_work_refs "
                    "WHERE institution_id = :iid AND (status IN ('pending', 'failed') "
                    "OR (status IN ('ok', 'not_found') AND fetched_at < :cutoff))" + year_sql
                ),
                params,
            )
        ).all()
    ]
    stats: dict[str, Any] = {
        "works_due": len(due),
        "works_ok": 0,
        "works_not_found": 0,
        "works_failed": 0,
        "edges": 0,
        "new_cited": 0,
    }
    get = _fetcher(client, REFS_SELECT)
    now = datetime.now(UTC)
    for chunk in _chunks(due, REFS_COMMIT_EVERY):
        if stop is not None and stop():
            stats["stopped"] = 1
            break
        rows = (
            await session.execute(
                text(
                    "SELECT pure_uuid, w_id, status FROM citing_work_refs "
                    "WHERE institution_id = :iid AND pure_uuid = ANY(:uuids) "
                    "ORDER BY pure_uuid, w_id"
                ),
                {"iid": institution.id, "uuids": list(chunk)},
            )
        ).all()
        try:
            payloads, failed = await paced_single_gets(get, [w_id for _uuid, w_id, _ in rows])
        except RuntimeError:
            # Every W-id of the chunk failed: stamp them all failed; the
            # works keep their previous edges (the all-fail rule).
            stats["works_failed"] += len(rows)
            await session.execute(
                _STAMP_REF_FAILED_SQL,
                [
                    {"iid": institution.id, "pure_uuid": pure_uuid, "w_id": w_id}
                    for pure_uuid, w_id, _ in rows
                ],
            )
            await session.commit()
            continue
        for pure_uuid, group in _by_pure_uuid(rows):
            await _reference_one_work(
                session, institution.id, pure_uuid, group, stats, now, payloads, failed
            )
        await session.commit()
    return stats


def _by_pure_uuid(rows: Sequence[Any]) -> Iterable[tuple[str, list[tuple[str, str]]]]:
    """(pure_uuid, [(w_id, status), ...]) groups; rows are ordered by
    pure_uuid so a group is contiguous."""
    current: str | None = None
    group: list[tuple[str, str]] = []
    for pure_uuid, w_id, status in rows:
        if pure_uuid != current:
            if current is not None:
                yield current, group
            current, group = pure_uuid, []
        group.append((w_id, status))
    if current is not None:
        yield current, group


async def _reference_one_work(
    session: AsyncSession,
    institution_id: int,
    pure_uuid: str,
    work_rows: list[tuple[str, str]],
    stats: dict[str, Any],
    now: datetime,
    payloads: dict[str, Any | None],
    failed: dict[str, Exception],
) -> None:
    """One Pure work, after `references` fetched its W-ids: stamp the
    citing rows, replace the edges, queue unseen cited ids."""
    w_ids = [w_id for w_id, _ in work_rows]
    if all(w_id in failed for w_id in w_ids):
        # Every W-id of this Pure work failed: stamp the rows failed and
        # leave the previous edges untouched (the contract's all-fail rule).
        stats["works_failed"] += len(w_ids)
        await session.execute(
            _STAMP_REF_FAILED_SQL,
            [{"iid": institution_id, "pure_uuid": pure_uuid, "w_id": w_id} for w_id in w_ids],
        )
        return
    merged: set[str] = set()
    refs_count: dict[str, int | None] = {}
    any_ok = False
    for w_id in w_ids:
        if w_id in failed:
            stats["works_failed"] += 1
            continue
        if payloads[w_id] is None:
            stats["works_not_found"] += 1
            continue
        stats["works_ok"] += 1
        any_ok = True
        payload = _refs_payload(payloads[w_id])
        count = payload.get("referenced_works_count")
        refs_count[w_id] = count if isinstance(count, int) else None
        for entry in payload.get("referenced_works") or []:
            if cited := _bare(entry):
                merged.add(cited)
    ok_stamps, failed_stamps = [], []
    for w_id, _status in work_rows:
        if w_id in failed:
            failed_stamps.append({"iid": institution_id, "pure_uuid": pure_uuid, "w_id": w_id})
        elif payloads[w_id] is None:
            ok_stamps.append(
                {
                    "iid": institution_id,
                    "pure_uuid": pure_uuid,
                    "w_id": w_id,
                    "status": "not_found",
                    "refs": None,
                    "fetched_at": now,
                }
            )
        else:
            ok_stamps.append(
                {
                    "iid": institution_id,
                    "pure_uuid": pure_uuid,
                    "w_id": w_id,
                    "status": "ok",
                    "refs": refs_count.get(w_id),
                    "fetched_at": now,
                }
            )
    if ok_stamps:
        await session.execute(_STAMP_REF_OK_SQL, ok_stamps)
    if failed_stamps:
        await session.execute(_STAMP_REF_FAILED_SQL, failed_stamps)
    # At least one live W-id: the merged list replaces the OpenAlex edges;
    # an edge the article's own list (JATS) found stays. A work whose
    # every fetch failed keeps its old edges (nothing is deleted).
    if any_ok:
        edge_params = {"iid": institution_id, "pure_uuid": pure_uuid, "ids": sorted(merged)}
        await session.execute(_DEMOTE_UNLISTED_EDGES_SQL, edge_params)
        await session.execute(_DELETE_OPENALEX_EDGES_SQL, edge_params)
        if merged:
            inserted = await session.execute(_REPLACE_EDGES_SQL, edge_params)
            stats["edges"] += _rowcount(inserted)
            queued = await session.execute(_INSERT_CITED_IDS_SQL, {"ids": sorted(merged)})
            stats["new_cited"] += _rowcount(queued)


# Ids per list request in a bulk fetch. OpenAlex accepts at most 100 OR'd
# values in one filter (bibliofabric's MAX_OR_VALUES), and each list request
# bills $0.0001 against the key's $1 per day, so bulk is opt-in (--bulk),
# never the nightly default.
BULK_PAGE = 100

_CLAIM_MISSING_SQL = text(
    f"""
    SELECT w_id, status, attempts
    FROM {_CITED_TABLE}
    WHERE w_id = ANY(:ids) AND status = 'not_found'
    ORDER BY w_id
    FOR UPDATE SKIP LOCKED
    """
)


async def _bulk_fetch(
    client: OpenAlexClient, w_ids: list[str]
) -> tuple[dict[str, Any | None], int]:
    """The ``bulk`` fetch of `cited`` through bibliofabric's ``batch_get``:
    one list request per BULK_PAGE ids (``filter=openalex:W1|W2|...`` with
    ``per_page`` equal to the chunk size, the chunks in flight together).
    Returns ``w_id -> result`` for the ids OpenAlex returned (None for the
    others) and the number of list requests. A request that fails raises
    out of ``batch_get`` and fails the batch. A merged work answers under
    its new id, which no requested id equals, so it comes back as None
    here; the mop-up pass resolves it."""
    failures: list[ValidationError] = []
    found = await client.works.batch_get(
        w_ids,
        select=CITED_SELECT,
        batch_size=BULK_PAGE,
        on_error="skip",
        failures=failures,
        params={"corpus": "all"},
    )
    if failures:
        logger.warning(
            "cited_works _bulk_fetch: skipped %d invalid records for singleton mop-up",
            len(failures),
        )
    payloads: dict[str, Any | None] = dict.fromkeys(w_ids)
    for w_id, result in found.items():
        if w_id in payloads:
            payloads[w_id] = result
    return payloads, -(-len(w_ids) // BULK_PAGE)


async def cited(
    session: AsyncSession,
    client: OpenAlexClient,
    stats: dict[str, Any],
    limit: int | None,
    institution: Institution | None = None,
    *,
    stop: Callable[[], bool] | None = None,
    bulk: bool = False,
    citing_year: int | None = None,
) -> dict[str, Any]:
    """Fetch every due cited_works row in batches of 500: claim with FOR
    UPDATE SKIP LOCKED, store the selected payload into source_records
    through one run of IngestSession, and project it into the row, one
    transaction per batch, so a kill loses at most one batch. The default
    fetch is one $0 metadata GET per id; ``bulk`` asks for one list
    request per 100 ids instead, and the ids no request returned get one
    singleton GET in a mop-up pass at the end. Stops cleanly on the budget
    gate (every 50 batches), the stop flag, the limit, or an empty queue;
    rebuilds the facts table every PROJECT_EVERY_FETCHED fetched rows when an institution
    is given. When every id of a batch fails, raises with the first
    error. ``citing_year`` narrows the queue to the cited works that the
    institution's citing works of that year reference (a backfill in
    phases); it needs ``institution``. A refresh failure of an ok or
    not_found row keeps the row's status and data and only bumps attempts
    (run_stats ``refresh_failed``); the row stays due by its TTL."""
    now = datetime.now(UTC)
    normal_cutoff = now - timedelta(days=get_settings().cited_works_ttl_days)
    closed_cutoff = now - timedelta(days=get_settings().cited_works_closed_ttl_days)
    run_stats: dict[str, Any] = {
        "batches": 0,
        "fetched": 0,
        "ok": 0,
        "not_found": 0,
        "failed": 0,
        "refresh_failed": 0,
        "projected": 0,
        "bulk_requests": 0,
        "mop_up": 0,
    }
    started = time.monotonic()
    next_project = PROJECT_EVERY_FETCHED
    # Ids this run stamped failed; the claim skips them so a failed row
    # is not re-fetched within the same run.
    seen_failed: set[str] = set()
    # Ids the bulk fetch did not get back: one singleton GET each at the end.
    bulk_missing: set[str] = set()

    async def apply(
        ingest: IngestSession,
        batch: Sequence[Any],
        payloads: dict[str, Any | None],
        failed: dict[str, Exception],
        missing: set[str] | None,
        mop_up: bool,
    ) -> None:
        """Write one fetched batch and commit: payloads into source_records,
        the projections into the rows, the queue stamps."""
        nonlocal next_project

        def count(state: str) -> None:
            """Count one row's outcome in run_stats (never in the job-level
            stats dict, which only carries the budget marker). The bulk
            pass already counted a mop-up row as not_found, so only a
            change of state counts, and the run sums say how many rows
            ended in each state."""
            if mop_up:
                if state == "not_found":
                    return
                run_stats["not_found"] -= 1
            run_stats[state] += 1

        ok_rows: list[dict[str, Any]] = []
        not_found_rows: list[dict[str, Any]] = []
        failed_rows: list[dict[str, Any]] = []
        refresh_failed_rows: list[dict[str, Any]] = []
        selected = {
            w_id: _selected_payload(payloads[w_id])
            for w_id, payload in payloads.items()
            if payload is not None and w_id not in failed
        }
        issn_by_source = await _journal_issn_map(
            session,
            [
                bare_sid
                for payload in selected.values()
                if (
                    source_id := ((payload.get("primary_location") or {}).get("source") or {}).get(
                        "id"
                    )
                )
                and (bare_sid := _bare(source_id))
            ],
        )
        for w_id, row_status, row_attempts in batch:
            if w_id in failed:
                seen_failed.add(w_id)
                if row_status in ("pending", "failed"):
                    count("failed")
                    failed_rows.append({"w_id": w_id, "attempts": row_attempts + 1})
                else:
                    # A failed refresh of an ok/not_found row: keep the
                    # status and data, count the attempt so the cohort is
                    # visible and the row stays due by its TTL.
                    run_stats["refresh_failed"] += 1
                    refresh_failed_rows.append({"w_id": w_id, "attempts": row_attempts + 1})
                continue
            if payloads.get(w_id) is None:
                count("not_found")
                not_found_rows.append({"w_id": w_id, "fetched_at": now})
                if missing is not None:
                    missing.add(w_id)
                continue
            payload = selected[w_id]
            await ingest.ingest_record(w_id, payload)
            row = cited_work_row(payload)
            resolved = _bare(payload.get("id"))
            row.update(
                {
                    "w_id": w_id,
                    "fetched_at": now,
                    "resolved_w_id": resolved if resolved and resolved != w_id else None,
                    "journal_issn_l": issn_by_source.get(row["source_id"]) or row["source_issn_l"],
                }
            )
            ok_rows.append(row)
            count("ok")
        if not_found_rows:
            await session.execute(_UPDATE_NOT_FOUND_SQL, not_found_rows)
        if failed_rows:
            await session.execute(_UPDATE_FAILED_SQL, failed_rows)
        if refresh_failed_rows:
            await session.execute(_BUMP_ATTEMPTS_SQL, refresh_failed_rows)
        if ok_rows:
            await session.execute(_UPDATE_OK_SQL, ok_rows)
        if not mop_up:
            run_stats["fetched"] += len(batch)
        run_stats["batches"] += 1
        # One transaction per batch: flushes queued payloads and releases
        # the row locks.
        await ingest.commit()
        elapsed = time.monotonic() - started
        logger.info(
            "cited_works cited: batch %d rows=%d ok=%d not_found=%d failed=%d "
            "rate=%.1f rows/s elapsed=%.0fs",
            run_stats["batches"],
            len(batch),
            len(ok_rows),
            len(not_found_rows),
            len(failed_rows),
            run_stats["fetched"] / elapsed if elapsed else 0.0,
            elapsed,
        )
        if institution is not None and run_stats["fetched"] >= next_project:
            run_stats["projected"] += 1
            await project(session, institution)
            next_project += PROJECT_EVERY_FETCHED

    async def body(ingest: IngestSession) -> dict[str, Any]:
        while True:
            if stop is not None and stop():
                run_stats["stopped"] = 1
                break
            remaining = None if limit is None else limit - run_stats["fetched"]
            if remaining is not None and remaining <= 0:
                break
            claim_params: dict[str, Any] = {
                "max_attempts": MAX_ATTEMPTS,
                "normal_cutoff": normal_cutoff,
                "closed_cutoff": closed_cutoff,
                "seen_failed": sorted(seen_failed),
                "batch_size": (BATCH_SIZE if remaining is None else min(BATCH_SIZE, remaining)),
            }
            scoped = citing_year is not None and institution is not None
            if scoped:
                claim_params.update(iid=institution.id, year=citing_year)
            batch = (
                await session.execute(_CLAIM_SCOPED_SQL if scoped else _CLAIM_SQL, claim_params)
            ).all()
            if not batch:
                break
            try:
                if bulk:
                    payloads, requests = await _bulk_fetch(client, [row[0] for row in batch])
                    failed = {}
                    run_stats["bulk_requests"] += requests
                else:
                    payloads, failed = await paced_single_gets(
                        _fetcher(client, CITED_SELECT), [row[0] for row in batch]
                    )
            except (RuntimeError, BibliofabricError) as exc:
                # The whole batch failed: drop the claim transaction (locks
                # and the failed stamps) and surface the first error.
                await session.rollback()
                raise RuntimeError(f"cited_works cited: {exc}") from exc
            await apply(ingest, batch, payloads, failed, bulk_missing if bulk else None, False)
            if run_stats["batches"] % BUDGET_EVERY_BATCHES == 0 and not await openalex_budget_ok(
                "cited_works", stats
            ):
                break
        if bulk and bulk_missing:
            # Mop-up: one singleton GET ($0) per id the list requests did
            # not return, so merged works land under their new id and true
            # misses stay not_found.
            logger.info("cited_works cited: mop-up over %d ids", len(bulk_missing))
            for chunk in _chunks(sorted(bulk_missing), BATCH_SIZE):
                if stop is not None and stop():
                    run_stats["stopped"] = 1
                    break
                rows = (await session.execute(_CLAIM_MISSING_SQL, {"ids": chunk})).all()
                if not rows:
                    continue
                try:
                    payloads, failed = await paced_single_gets(
                        _fetcher(client, CITED_SELECT), [row[0] for row in rows]
                    )
                except (RuntimeError, BibliofabricError) as exc:
                    await session.rollback()
                    raise RuntimeError(f"cited_works cited mop-up: {exc}") from exc
                run_stats["mop_up"] += len(rows)
                await apply(ingest, list(rows), payloads, failed, None, True)
        run_stats["seconds"] = round(time.monotonic() - started, 1)
        return run_stats

    final = await run_harvest(SOURCE, ENTITY_TYPE, FILTER_SET, {"limit": limit}, body, session)
    final.update(run_stats)
    return final


async def publishers(
    session: AsyncSession,
    client: OpenAlexClient,
    stats: dict[str, Any] | None = None,
) -> dict[str, int]:
    """Cache every publisher id named in a stored cited-work lineage."""
    rows = await session.execute(
        text("SELECT DISTINCT x FROM cited_works, unnest(publisher_lineage) AS x")
    )
    p_ids = sorted({row[0] for row in rows.all() if row[0] and str(row[0]).startswith("P")})
    return await cache_publishers(session, client, p_ids, stats)


async def project(session: AsyncSession, institution: Institution) -> dict[str, int]:
    """Rebuild the institution's cited_reference_facts wholesale (DELETE +
    INSERT ... SELECT in one transaction), then bump the cache epoch.
    Facts carry both the publishing `deal_id` and the read `read_deal_id`
    (the current read deal covering each cited work), and the rollup
    groups by both. Commits: the caller (job or mid-run projection) owns
    no outer transaction at this point."""
    await session.execute(
        text("DELETE FROM cited_reference_facts WHERE institution_id = :iid"),
        {"iid": institution.id},
    )
    facts = _rowcount(await session.execute(_PROJECT_SQL, {"iid": institution.id}))
    await session.execute(
        text("DELETE FROM cited_reference_rollup WHERE institution_id = :iid"),
        {"iid": institution.id},
    )
    rollup = _rowcount(await session.execute(_PROJECT_ROLLUP_SQL, {"iid": institution.id}))
    await session.execute(
        text("DELETE FROM cited_work_units WHERE institution_id = :iid"),
        {"iid": institution.id},
    )
    await session.execute(
        text(CITED_WORK_UNITS_SQL),
        {"iid": institution.id, "confirmed": institution.require_confirmed_affiliation},
    )
    await bump_cache_epoch(session)
    await session.commit()
    logger.info("cited_works project[%s]: facts=%d rollup=%d", institution.code, facts, rollup)
    return {"facts": facts, "rollup": rollup}


_PROJECT_ROLLUP_SQL = text(
    """
    INSERT INTO cited_reference_rollup (
        institution_id,
        citing_year,
        citing_work_type,
        top_publisher_id,
        top_publisher_name,
        host_org_id,
        host_org_name,
        source_type,
        work_type,
        oa_status,
        best_oa_license,
        field,
        kind,
        deal_id,
        read_deal_id,
        language,
        is_retracted,
        is_paratext,
        cited_is_own,
        ref_count
    )
    SELECT
        institution_id,
        citing_year,
        citing_work_type,
        top_publisher_id,
        top_publisher_name,
        host_org_id,
        host_org_name,
        source_type,
        work_type,
        oa_status,
        best_oa_license,
        field,
        kind,
        deal_id,
        read_deal_id,
        language,
        is_retracted,
        is_paratext,
        cited_is_own,
        COUNT(*)::integer
    FROM cited_reference_facts
    WHERE institution_id = :iid
    GROUP BY
        institution_id,
        citing_year,
        citing_work_type,
        top_publisher_id,
        top_publisher_name,
        host_org_id,
        host_org_name,
        source_type,
        work_type,
        oa_status,
        best_oa_license,
        field,
        kind,
        deal_id,
        read_deal_id,
        language,
        is_retracted,
        is_paratext,
        cited_is_own
    """
)


_REPROJECT_PAGE_SQL = text(
    """
    SELECT DISTINCT ON (source_pk) source_pk, payload
    FROM source_records
    WHERE source = :source AND entity_type = :entity AND source_pk > :last
    ORDER BY source_pk, harvested_at DESC, id DESC
    LIMIT :page_size
    """
)


async def reproject(session: AsyncSession) -> int:
    """Rebuild the projected columns of cited_works from the newest stored
    cited_work payload of each work; no API calls. Queue columns stay.
    Walks source_records in keyset pages of 500 (the lookup index serves
    `source_pk > last`) with one transaction per page, so the table size
    sets the run time, not the memory. Returns the updated row count."""
    page_size = REPROJECT_PAGE_SIZE
    last = ""
    updated = 0
    while True:
        rows = (
            await session.execute(
                _REPROJECT_PAGE_SQL,
                {"source": SOURCE, "entity": ENTITY_TYPE, "last": last, "page_size": page_size},
            )
        ).all()
        if not rows:
            break
        issn_by_source = await _journal_issn_map(
            session,
            [
                bare_sid
                for _w_id, payload in rows
                if (
                    source_id := ((payload.get("primary_location") or {}).get("source") or {}).get(
                        "id"
                    )
                )
                and (bare_sid := _bare(source_id))
            ],
        )
        ok_rows = []
        for w_id, payload in rows:
            row = cited_work_row(payload)
            resolved = _bare(payload.get("id"))
            row.update(
                {
                    "w_id": w_id,
                    "resolved_w_id": resolved if resolved and resolved != w_id else None,
                    "journal_issn_l": issn_by_source.get(row["source_id"]) or row["source_issn_l"],
                }
            )
            ok_rows.append(row)
        await session.execute(_UPDATE_PROJECTED_SQL, ok_rows)
        await session.commit()
        updated += len(ok_rows)
        last = rows[-1][0]
    logger.info("cited_works reproject: %d rows", updated)
    return updated


async def acquire_run_lock(engine: AsyncEngine, key: int = RUN_LOCK_KEY) -> AsyncConnection | None:
    """A job's run lock: pg_try_advisory_lock on its own connection,
    held until release_run_lock (or until the process dies, which ends the
    session and drops the lock). None when another run holds it."""
    conn = await engine.connect()
    got = (await conn.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": key})).scalar()
    # End the implicit transaction: the session-level lock outlives it, and
    # an open transaction would pin the database's xmin (vacuum stalls) for
    # the whole multi-hour run.
    await conn.commit()
    if not got:
        await conn.close()
        return None
    return conn


async def release_run_lock(conn: AsyncConnection, key: int = RUN_LOCK_KEY) -> None:
    """Drop the run lock and return the connection to the pool."""
    await conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
    await conn.commit()
    await conn.close()
