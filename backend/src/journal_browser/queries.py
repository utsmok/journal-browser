"""Shared session and SQL query helpers used by harvest and services alike.

This module imports neither package, so either side can depend on it
without a cycle.
"""

from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from .config import EXCLUDED_WORK_TYPES
from .models import CacheEpoch, Institution
from .vocab import FACULTIES, FACULTY_ALIASES


async def cache_epoch(session: AsyncSession) -> Any:
    """Current harvest epoch; in-process caches key on this so a harvest in
    another process invalidates them on the next request."""
    return await session.scalar(select(CacheEpoch.bumped_at).where(CacheEpoch.id == 1))


async def bump_cache_epoch(session: AsyncSession) -> None:
    """Advance the single-row cache epoch; callers commit.

    Upsert rather than UPDATE so the primitive also converges on a
    database whose seed row is missing (tests build schema with
    create_all, not alembic).
    """
    await session.execute(
        pg_insert(CacheEpoch)
        .values(id=1, bumped_at=func.now())
        .on_conflict_do_update(index_elements=["id"], set_={"bumped_at": func.now()})
    )


def oa_openness_rank(column: Any):
    """Ascending openness rank for an oa_status column (owner decision
    2026-11-05, canonical merge across duplicate OpenAlex records):
    diamond > gold > hybrid > bronze > green > closed."""
    return case(
        (column == "diamond", 5),
        (column == "gold", 4),
        (column == "hybrid", 3),
        (column == "bronze", 2),
        (column == "green", 1),
        (column == "closed", 0),
        else_=-1,
    )


def oa_openness_desc(column: Any):
    """Sort expression: most open oa_status first."""
    return oa_openness_rank(column).desc()


async def get_active_institutions(session: AsyncSession) -> list[Institution]:
    """Hosted institutions (code + active), by id (the home institution
    keeps the first slot)."""
    rows = await session.execute(
        select(Institution)
        .where(Institution.active.is_(True), Institution.code.is_not(None))
        .order_by(Institution.id)
    )
    return list(rows.scalars().all())


def work_type_normalized(column: Any) -> ColumnElement:
    """The normalized work type (lower-cased, info:eu-repo/semantics/
    stripped, hyphens collapsed) so SQL filters match Python's
    config.normalize_work_type exactly."""
    return func.lower(
        func.replace(
            func.replace(func.coalesce(column, ""), "info:eu-repo/semantics/", ""), "-", ""
        )
    )


def work_type_not_excluded(column: Any) -> ColumnElement:
    """SQL twin of config.work_type_excluded: the normalized work type
    is not one of the never-journal-output types. One definition for every
    query that must describe the same population as the pure_canon stats
    (write_pure_canon_stats was the first consumer)."""
    return work_type_normalized(column).not_in(sorted(EXCLUDED_WORK_TYPES))


# --- cited-works v2 shared SQL ----------------------------------------------
# Used by harvest.cited_works.project and alembic migration 0028; services
# read the resulting columns. Keeping one definition here stops the
# projection and the historical migration from drifting apart.


def cited_kind_sql(alias: str = "") -> str:
    """SQL CASE deriving the content kind of one reference row (vocab
    CitedKind) from the cited-work columns `top_publisher_id`,
    `source_type` and `work_type`. `alias` prefixes the column names
    ("cw." in the facts INSERT, "" for updates over one table)."""
    p = f"{alias}." if alias else ""
    return f"""CASE
        WHEN {p}top_publisher_id IS NULL THEN 'unknown'
        WHEN {p}top_publisher_id = 'no-publisher' OR {p}source_type = 'repository' THEN 'repository'
        WHEN {p}work_type IN ('book', 'book-chapter', 'reference-entry')
            OR {p}source_type = 'ebook platform' THEN 'book'
        ELSE 'serial'
    END"""


def _faculty_org_name_sql() -> str:
    """SQL CASE canonicalizing a pure_orgs display name: faculty alias
    codes map onto the full faculty name, everything else passes
    through."""
    parts = [f"WHEN name = '{alias}' THEN '{full}'" for alias, full in FACULTY_ALIASES.items()]
    return "CASE " + " ".join(parts) + " ELSE name END"


#: Rebuild cited_work_units for one institution (:iid). Affiliation orgs
#: of the work's Pure authors (work_pure_authors.affiliations) resolve the
#: unit levels over the pure_org_parents chain:
#: - faculty: the faculty above each group, and any affiliation that is
#:   itself a faculty (a canonical faculty name).
#: - group: every affiliation org whose chain reaches a UT faculty and
#:   that is not itself a faculty or an institute (institutes have their
#:   own level; the university root never reaches a faculty).
#: - institute: every affiliation org typed 'institute'.
#: A work with no derived unit at a level falls back to the confirmed
#: authors' current profile (authors.research_group / institute / faculty,
#: the pre-v2 rule), one row per distinct profile value.
CITED_WORK_UNITS_SQL = f"""
WITH RECURSIVE anc AS (
    -- Recurse only from orgs that actually have parents (a few hundred
    -- edges), not from every pure_org row.
    SELECT p.institution_id, p.org_uuid AS org, p.parent_uuid AS anc, 1 AS depth
    FROM pure_org_parents p
    WHERE p.institution_id = :iid
    UNION ALL
    SELECT a.institution_id, a.org, p.parent_uuid, a.depth + 1
    FROM anc a
    JOIN pure_org_parents p
      ON p.institution_id = a.institution_id AND p.org_uuid = a.anc
    WHERE a.depth < 30
),
org AS (
    SELECT uuid,
           {_faculty_org_name_sql()} AS unit_name,
           name IN ({", ".join(repr(n) for n in (*FACULTIES, *FACULTY_ALIASES))}) AS is_faculty,
           org_type = 'institute' AS is_institute
    FROM pure_orgs
    WHERE institution_id = :iid
),
fac AS (
    -- Nearest faculty ancestor per org (DISTINCT ON depth), one row per org.
    SELECT DISTINCT ON (a.institution_id, a.org)
        a.institution_id, a.org, o.unit_name
    FROM anc a
    JOIN org o ON o.uuid = a.anc
    WHERE o.is_faculty
    ORDER BY a.institution_id, a.org, a.depth
),
aff AS (
    SELECT DISTINCT wpa.institution_id, wpa.work_pure_uuid AS pure_uuid, o.uuid,
           o.unit_name, o.is_faculty, o.is_institute, fac.unit_name AS fac_unit
    FROM work_pure_authors wpa
    CROSS JOIN LATERAL jsonb_array_elements_text(wpa.affiliations) AS a(o)
    JOIN org o ON o.uuid = a.o
    LEFT JOIN fac ON fac.org = o.uuid
    WHERE wpa.institution_id = :iid
),
derived AS (
    SELECT institution_id, pure_uuid, 'faculty' AS level,
           CASE WHEN is_faculty THEN unit_name ELSE fac_unit END AS unit
    FROM aff WHERE is_faculty OR fac_unit IS NOT NULL
    UNION
    SELECT institution_id, pure_uuid, 'group', unit_name
    FROM aff WHERE NOT is_faculty AND is_institute IS NOT TRUE AND fac_unit IS NOT NULL
    UNION
    SELECT institution_id, pure_uuid, 'institute', unit_name
    FROM aff WHERE is_institute
),
fallback AS (
    SELECT aw.institution_id, aw.work_pure_uuid AS pure_uuid, lvl.level,
           CASE lvl.level
               WHEN 'group' THEN au.research_group
               WHEN 'institute' THEN au.institute
               ELSE au.faculty
           END AS unit
    FROM author_works aw
    JOIN authors au
      ON au.institution_id = aw.institution_id AND au.pure_uuid = aw.author_pure_uuid
      AND (:confirmed IS NOT TRUE OR au.confirmed IS TRUE)
    CROSS JOIN (VALUES ('faculty'), ('group'), ('institute')) AS lvl(level)
    WHERE aw.institution_id = :iid
      AND CASE lvl.level
              WHEN 'group' THEN au.research_group
              WHEN 'institute' THEN au.institute
              ELSE au.faculty
          END IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM derived d
          WHERE d.institution_id = aw.institution_id
            AND d.pure_uuid = aw.work_pure_uuid
            AND d.level = lvl.level
      )
)
INSERT INTO cited_work_units (institution_id, pure_uuid, level, unit)
SELECT institution_id, pure_uuid, level, unit FROM derived
UNION
SELECT institution_id, pure_uuid, level, unit FROM fallback
"""
