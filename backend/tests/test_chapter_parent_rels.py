"""Regression tests for matching both post-2026-12-07 `subwork` and legacy
`volume` parent-work links across SQL predicates, primary parent selection,
gap part counts, and chapter rollups."""

from types import SimpleNamespace
from typing import Any

from sqlalchemy.dialects import postgresql

from conftest import journal_factory, requires_db
from journal_browser.models import OpenalexWork
from journal_browser.services.authorship import (
    CHAPTER_PARENT_RELS,
    PART_KIND_PREDICATES,
    chapter_rollup,
    primary_parent,
    venue_openalex_only,
)
from journal_browser.services.orgunits import (
    _chapter_rollup_from_stubs,
    _gap_parts_counts,
    _has_volume_parent,
)


def _stub(
    *,
    is_part: bool,
    parent_works: list[dict[str, Any]],
    title: str = "Untitled",
) -> SimpleNamespace:
    return SimpleNamespace(is_part=is_part, parent_works=parent_works, title=title)


def test_chapter_parent_rels_constant_and_sql_predicates():
    assert set(CHAPTER_PARENT_RELS) == {"subwork", "volume"}

    dialect = postgresql.dialect()
    chapter_compiled = PART_KIND_PREDICATES["chapter"].compile(dialect=dialect)
    part_compiled = PART_KIND_PREDICATES["part"].compile(dialect=dialect)

    chapter_sql = str(chapter_compiled)
    part_sql = str(part_compiled)

    assert " @> " in chapter_sql
    assert " OR " in chapter_sql
    assert [{"rel": "subwork"}] in chapter_compiled.params.values()
    assert [{"rel": "volume"}] in chapter_compiled.params.values()

    assert " @> " in part_sql
    assert "NOT (" in part_sql
    assert [{"rel": "subwork"}] in part_compiled.params.values()
    assert [{"rel": "volume"}] in part_compiled.params.values()


def test_primary_parent_prefers_subwork_and_volume_over_component():
    subwork = {"id": "W-book-1", "name": "New Book", "rel": "subwork"}
    volume = {"id": "W-book-2", "name": "Legacy Book", "rel": "volume"}
    component = {"id": "W-comp-1", "name": "Parent Paper", "rel": "component"}

    assert primary_parent([subwork]) == subwork
    assert primary_parent([volume]) == volume
    assert primary_parent([component]) == component
    assert primary_parent([component, subwork]) == subwork
    assert primary_parent([component, volume]) == volume
    assert primary_parent([]) is None
    assert primary_parent(None) is None


def test_orgunits_python_helpers_match_subwork_volume_and_component():
    assert _has_volume_parent([{"id": "W1", "name": "Book", "rel": "subwork"}]) is True
    assert _has_volume_parent([{"id": "W1", "name": "Book", "rel": "volume"}]) is True
    assert _has_volume_parent([{"id": "W1", "name": "Paper", "rel": "component"}]) is False
    assert (
        _has_volume_parent(
            [
                {"id": "W2", "name": "Paper", "rel": "component"},
                {"id": "W1", "name": "Book", "rel": "subwork"},
            ]
        )
        is True
    )
    assert _has_volume_parent([]) is False
    assert _has_volume_parent(None) is False

    stubs = [
        _stub(is_part=False, parent_works=[], title="Standalone"),
        _stub(
            is_part=True,
            parent_works=[{"id": "W-book", "name": "Edited Book", "rel": "subwork"}],
            title="Subwork Chapter",
        ),
        _stub(
            is_part=True,
            parent_works=[{"id": "W-book", "name": "Edited Book", "rel": "volume"}],
            title="Legacy Volume Chapter",
        ),
        _stub(
            is_part=True,
            parent_works=[{"id": "W-paper", "name": "Host Paper", "rel": "component"}],
            title="Figure Component",
        ),
        _stub(
            is_part=True,
            parent_works=[
                {"id": "W-paper", "name": "Host Paper", "rel": "component"},
                {"id": "W-book-2", "name": "Second Book", "rel": "subwork"},
            ],
            title="Multi-parent Chapter",
        ),
    ]

    assert _gap_parts_counts(stubs) == {
        "all": 5,
        "standalone": 1,
        "chapter": 3,
        "part": 1,
    }

    rollup = _chapter_rollup_from_stubs(stubs)
    assert rollup["chapters_total"] == 3
    assert rollup["books_total"] == 2
    assert rollup["books"] == [
        {
            "parent_id": "W-book",
            "name": "Edited Book",
            "chapters": 2,
            "sample": ["Legacy Volume Chapter", "Subwork Chapter"],
        },
        {
            "parent_id": "W-book-2",
            "name": "Second Book",
            "chapters": 1,
            "sample": ["Multi-parent Chapter"],
        },
    ]


@requires_db
async def test_sql_and_python_parity_for_mixed_subwork_and_volume_rows(db, institution_factory):
    """Mixed databases holding pre-rename `volume` rows and post-rename
    `subwork` rows produce identical counts and rollups between SQL and
    Python helpers."""
    inst = await institution_factory(code="ut")
    j = journal_factory("1111-2222", title="Mixed Parts Journal", publisher_name="Mixed Press")
    db.add(j)

    rows = [
        OpenalexWork(
            institution_id=inst.id,
            w_id="W200",
            doi_normalized="10.1234/standalone",
            title="Standalone Work",
            year=2024,
            work_type="article",
            venue_issn_l=j.issn_l,
            venue_name=j.title,
            source="works_stats",
            is_part=False,
            parent_works=[],
        ),
        OpenalexWork(
            institution_id=inst.id,
            w_id="W201",
            doi_normalized="10.1234/subwork-ch",
            title="Subwork Chapter",
            year=2024,
            work_type="book-chapter",
            venue_issn_l=j.issn_l,
            venue_name=j.title,
            source="works_stats",
            is_part=True,
            parent_works=[{"id": "W-book", "name": "Edited Book", "rel": "subwork"}],
        ),
        OpenalexWork(
            institution_id=inst.id,
            w_id="W202",
            doi_normalized="10.1234/volume-ch",
            title="Legacy Volume Chapter",
            year=2024,
            work_type="book-chapter",
            venue_issn_l=j.issn_l,
            venue_name=j.title,
            source="works_stats",
            is_part=True,
            parent_works=[{"id": "W-book", "name": "Edited Book", "rel": "volume"}],
        ),
        OpenalexWork(
            institution_id=inst.id,
            w_id="W203",
            doi_normalized="10.1234/component-part",
            title="Figure Component",
            year=2024,
            work_type="article",
            venue_issn_l=j.issn_l,
            venue_name=j.title,
            source="works_stats",
            is_part=True,
            parent_works=[{"id": "W-paper", "name": "Host Paper", "rel": "component"}],
        ),
        OpenalexWork(
            institution_id=inst.id,
            w_id="W204",
            doi_normalized="10.1234/multi-parent-ch",
            title="Multi-parent Chapter",
            year=2024,
            work_type="book-chapter",
            venue_issn_l=j.issn_l,
            venue_name=j.title,
            source="works_stats",
            is_part=True,
            parent_works=[
                {"id": "W-paper", "name": "Host Paper", "rel": "component"},
                {"id": "W-book-2", "name": "Second Book", "rel": "subwork"},
            ],
        ),
    ]
    db.add_all(rows)
    await db.commit()

    all_gaps = await venue_openalex_only(db, inst, issn_l=j.issn_l)
    chapter_gaps = await venue_openalex_only(db, inst, issn_l=j.issn_l, parts=["chapter"])
    part_gaps = await venue_openalex_only(db, inst, issn_l=j.issn_l, parts=["part"])

    expected_counts = _gap_parts_counts(rows)
    assert all_gaps["parts_counts"] == expected_counts
    assert expected_counts == {"all": 5, "standalone": 1, "chapter": 3, "part": 1}
    assert chapter_gaps["total"] == 3
    assert part_gaps["total"] == 1

    sql_rollup = await chapter_rollup(db, inst, [OpenalexWork.venue_issn_l == j.issn_l])
    py_rollup = _chapter_rollup_from_stubs(rows)
    assert sql_rollup == py_rollup
    assert sql_rollup["chapters_total"] == 3
    assert sql_rollup["books_total"] == 2
