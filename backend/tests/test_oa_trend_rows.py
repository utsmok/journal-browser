"""OA-over-time rows for one venue or one publisher (works_query.yearly_works)."""

from types import SimpleNamespace

from journal_browser.services.works_query import YEAR_BUCKETS, yearly_works


def _row(source: str, year: int, works_count: int, **split: int) -> SimpleNamespace:
    return SimpleNamespace(
        source=source,
        year=year,
        works_count=works_count,
        **{f"oa_{status}": split.get(status, 0) for status in YEAR_BUCKETS},
    )


def _expect(year: int, works_count: int, source: str, **split: int) -> dict:
    return {
        "year": year,
        "works_count": works_count,
        "works_count_source": source,
        **{f"oa_{status}": split.get(status, 0) for status in YEAR_BUCKETS},
    }


def test_sums_counts_and_split_over_the_journals_of_one_year():
    """A publisher passes one row per journal: the counts and each colour
    add up, so the bar's segments still equal its count. One row used to
    survive per year."""
    rows = [
        _row("pure_canon", 2021, 4, gold=1, closed=3),
        _row("pure_canon", 2021, 1, gold=1),
        _row("pure_canon", 2023, 2, green=2),
    ]
    assert yearly_works(rows) == [
        _expect(2021, 5, "pure_canon", gold=2, closed=3),
        _expect(2023, 2, "pure_canon", green=2),
    ]


def test_prefers_the_row_that_carries_a_split():
    """The chart takes the institution's own works (pure_canon) when that
    row carries a split, else OpenAlex's row, and serves a pure_canon row
    without a split as it is when there is nothing else."""
    rows = [
        _row("pure_canon", 2020, 9, closed=9),
        _row("openalex_institution_filter", 2020, 12, gold=12),
        _row("pure_canon", 2021, 40),  # split not written yet
        _row("openalex_institution_filter", 2021, 77, gold=77),
        _row("pure_canon", 2022, 3),  # no OpenAlex row
    ]
    chart = yearly_works(rows)
    assert [
        (r["year"], r["works_count"], r["works_count_source"], r["oa_gold"]) for r in chart
    ] == [
        (2020, 9, "pure_canon", 0),
        (2021, 77, "openalex_institution_filter", 77),
        (2022, 3, "pure_canon", 0),
    ]
