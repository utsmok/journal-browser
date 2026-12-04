"""Cited-works v2: content kind on facts and rollup, cited_work_units.

kind (unknown | repository | book | serial, docs/plans/cited-works-v2.md)
derives from the cited-work columns; facts are stamped with one UPDATE,
the rollup is rebuilt because pre-kind rows group across kinds.
cited_work_units holds the work-level organisational units (faculty |
group | institute) derived from work_pure_authors.affiliations over the
pure_org_parents chain, with the confirmed-authors' profile units as the
fallback. The derivation SQL mirrors journal_browser.queries
(CITED_WORK_UNITS_SQL / cited_kind_sql); it is inlined here so this
migration stays frozen against later changes to the shared definitions.

Revision ID: 0028_cited_kind_and_work_units
Revises: 0027_cited_facts_source_index
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028_cited_kind_and_work_units"
down_revision: str | None = "0027_cited_facts_source_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KIND_CONSTRAINT = "kind IN ('unknown', 'repository', 'book', 'serial')"

_KIND_CASE = """
CASE
    WHEN top_publisher_id IS NULL THEN 'unknown'
    WHEN top_publisher_id = 'no-publisher' OR source_type = 'repository' THEN 'repository'
    WHEN work_type IN ('book', 'book-chapter', 'reference-entry')
        OR source_type = 'ebook platform' THEN 'book'
    ELSE 'serial'
END"""

_FACULTIES = (
    "Faculty of Science and Technology",
    "Faculty of Engineering Technology",
    "Faculty of Behavioural, Management and Social Sciences",
    "Faculty of Geo-Information Science and Earth Observation",
    "Faculty of Electrical Engineering, Mathematics and Computer Science",
)
_FACULTY_ALIASES = {
    "TNW": _FACULTIES[0],
    "ET": _FACULTIES[1],
    "BMS": _FACULTIES[2],
    "ITC": _FACULTIES[3],
    "EEMCS": _FACULTIES[4],
}

_FACULTY_NAME_CASE = (
    "CASE "
    + " ".join(f"WHEN name = '{a}' THEN '{f}'" for a, f in _FACULTY_ALIASES.items())
    + " ELSE name END"
)

# Same derivation as journal_browser.queries.CITED_WORK_UNITS_SQL, minus
# the :iid/:confirmed parameters (this copy covers every institution and
# gates the fallback on confirmed profiles, the require_confirmed_
# affiliation default).
_UNITS_SQL = f"""
WITH RECURSIVE inst AS (
    SELECT id, require_confirmed_affiliation FROM institutions
),
anc AS (
    -- Recurse only from orgs that actually have parents (a few hundred
    -- edges), not from every pure_org row.
    SELECT p.institution_id, p.org_uuid AS org, p.parent_uuid AS anc, 1 AS depth
    FROM pure_org_parents p
    UNION ALL
    SELECT a.institution_id, a.org, p.parent_uuid, a.depth + 1
    FROM anc a
    JOIN pure_org_parents p
      ON p.institution_id = a.institution_id AND p.org_uuid = a.anc
    WHERE a.depth < 30
),
org AS (
    SELECT institution_id, uuid,
           {_FACULTY_NAME_CASE} AS unit_name,
           name IN ({", ".join(repr(n) for n in (*_FACULTIES, *_FACULTY_ALIASES))}) AS is_faculty,
           org_type = 'institute' AS is_institute
    FROM pure_orgs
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
    JOIN org o ON o.institution_id = wpa.institution_id AND o.uuid = a.o
    LEFT JOIN fac ON fac.institution_id = wpa.institution_id AND fac.org = o.uuid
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
    JOIN inst i ON i.id = aw.institution_id
      AND (i.require_confirmed_affiliation IS NOT TRUE OR au.confirmed IS TRUE)
    CROSS JOIN (VALUES ('faculty'), ('group'), ('institute')) AS lvl(level)
    WHERE CASE lvl.level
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

# The pre-kind rollup key set: downgrade restores exactly these rows.
_ROLLUP_REBUILD = """
INSERT INTO cited_reference_rollup (
    institution_id, citing_year, citing_work_type, top_publisher_id,
    top_publisher_name, host_org_id, host_org_name, source_type,
    work_type, oa_status, best_oa_license, field, deal_id, read_deal_id,
    language, is_retracted, is_paratext, cited_is_own, ref_count
)
SELECT
    institution_id, citing_year, citing_work_type, top_publisher_id,
    top_publisher_name, host_org_id, host_org_name, source_type,
    work_type, oa_status, best_oa_license, field, deal_id, read_deal_id,
    language, is_retracted, is_paratext, cited_is_own, COUNT(*)::integer
FROM cited_reference_facts
GROUP BY
    institution_id, citing_year, citing_work_type, top_publisher_id,
    top_publisher_name, host_org_id, host_org_name, source_type,
    work_type, oa_status, best_oa_license, field, deal_id, read_deal_id,
    language, is_retracted, is_paratext, cited_is_own
"""


def upgrade() -> None:
    op.add_column("cited_reference_facts", sa.Column("kind", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_cited_reference_facts_kind", "cited_reference_facts", _KIND_CONSTRAINT
    )
    op.add_column("cited_reference_rollup", sa.Column("kind", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_cited_reference_rollup_kind", "cited_reference_rollup", _KIND_CONSTRAINT
    )
    op.execute(f"UPDATE cited_reference_facts SET kind = {_KIND_CASE}")
    # Rollup rows grouped before kind could span kinds; rebuild.
    op.execute("DELETE FROM cited_reference_rollup")
    op.execute(
        """
        INSERT INTO cited_reference_rollup (
            institution_id, citing_year, citing_work_type, top_publisher_id,
            top_publisher_name, host_org_id, host_org_name, source_type,
            work_type, oa_status, best_oa_license, field, kind, deal_id,
            read_deal_id, language, is_retracted, is_paratext, cited_is_own,
            ref_count
        )
        SELECT
            institution_id, citing_year, citing_work_type, top_publisher_id,
            top_publisher_name, host_org_id, host_org_name, source_type,
            work_type, oa_status, best_oa_license, field, kind, deal_id,
            read_deal_id, language, is_retracted, is_paratext, cited_is_own,
            COUNT(*)::integer
        FROM cited_reference_facts
        GROUP BY
            institution_id, citing_year, citing_work_type, top_publisher_id,
            top_publisher_name, host_org_id, host_org_name, source_type,
            work_type, oa_status, best_oa_license, field, kind, deal_id,
            read_deal_id, language, is_retracted, is_paratext, cited_is_own
        """
    )
    op.create_table(
        "cited_work_units",
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("pure_uuid", sa.Text(), nullable=False),
        sa.Column("level", sa.Text(), nullable=False),
        sa.Column("unit", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("institution_id", "pure_uuid", "level", "unit"),
        sa.CheckConstraint(
            "level IN ('faculty', 'group', 'institute')", name="ck_cited_work_units_level"
        ),
    )
    op.create_index(
        "ix_cited_work_units_inst_level_unit",
        "cited_work_units",
        ["institution_id", "level", "unit"],
    )
    op.execute(_UNITS_SQL)


def downgrade() -> None:
    op.drop_index("ix_cited_work_units_inst_level_unit", table_name="cited_work_units")
    op.drop_table("cited_work_units")
    # Restore the pre-kind rollup shape: one row per old group-by key.
    op.execute("DELETE FROM cited_reference_rollup")
    op.execute(_ROLLUP_REBUILD)
    op.drop_constraint("ck_cited_reference_rollup_kind", "cited_reference_rollup", type_="check")
    op.drop_column("cited_reference_rollup", "kind")
    op.drop_constraint("ck_cited_reference_facts_kind", "cited_reference_facts", type_="check")
    op.drop_column("cited_reference_facts", "kind")
