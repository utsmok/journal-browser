"""_corresponding_counts: one group_by request per institution refresh,
with the window years the buckets leave out zero-filled."""

from types import SimpleNamespace
from typing import cast

from bibliofabric.openalex import OpenAlexClient

from journal_browser.harvest.institution_stats import _corresponding_counts
from journal_browser.models import Institution


class _FakeWorks:
    def __init__(self, page):
        self.page = page
        self.calls: list[tuple[str, dict | None]] = []

    async def group_by(self, field, *, filters=None, **_kw):
        self.calls.append((field, filters))
        if isinstance(self.page, Exception):
            raise self.page
        return self.page


class _FakeClient:
    def __init__(self, page):
        self.works = _FakeWorks(page)


def _institution() -> Institution:
    return Institution(data_window_start=2020, data_window_end=2024)


async def test_one_group_by_call_zero_fills_the_window_years():
    page = SimpleNamespace(
        results=[
            SimpleNamespace(key=2021, count=5),
            SimpleNamespace(key="2023", count=7),
        ]
    )
    client = _FakeClient(page)
    counts = await _corresponding_counts(cast(OpenAlexClient, client), "I94624287", _institution())

    assert counts == {2020: 0, 2021: 5, 2022: 0, 2023: 7, 2024: 0}
    assert client.works.calls == [
        (
            "publication_year",
            {"institutions.id": "I94624287", "authorships.is_corresponding": "true"},
        )
    ]


async def test_a_failed_group_by_keeps_the_counts_empty():
    client = _FakeClient(RuntimeError("openalex down"))
    counts = await _corresponding_counts(cast(OpenAlexClient, client), "I94624287", _institution())

    assert counts == {}
