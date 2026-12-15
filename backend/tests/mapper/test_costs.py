"""Cost classification against the OpenAlex price list."""

import pytest

from journal_browser.services.mapper import costs


@pytest.mark.parametrize(
    ("url", "expected_class", "expected_cost"),
    [
        # Singletons are free.
        ("https://api.openalex.org/works/W1234567890", "single", 0.0),
        (
            "https://api.openalex.org/works/doi:10.1234/x",
            "single",
            0.0,
        ),
        (
            "https://api.openalex.org/works/https%3A%2F%2Fdoi.org%2F10.1234%2Fx",
            "single",
            0.0,
        ),
        ("https://api.openalex.org/authors/A5089252066", "single", 0.0),
        # Filter-only lists are cheap, search costs the most.
        (
            "https://api.openalex.org/works?filter=cites:W123",
            "filter",
            0.0001,
        ),
        (
            "https://api.openalex.org/works?filter=ids.openalex:W1|W2&per-page=200",
            "filter",
            0.0001,
        ),
        ("https://api.openalex.org/works?search=crispr", "search", 0.001),
        # Search filters are billed as searches (checked against rate_limit()).
        (
            "https://api.openalex.org/works?filter=title_and_abstract.search:oxygenator",
            "search",
            0.001,
        ),
        (
            "https://api.openalex.org/works?filter=title.search:a,publication_year:2020"
            "&group_by=publication_year",
            "search",
            0.001,
        ),
        (
            "https://api.openalex.org/works?search=crispr&rerank=true",
            "search",
            0.002,
        ),
        (
            "https://api.openalex.org/works?search.semantic=mrna%20vaccines",
            "semantic",
            0.001,
        ),
        ("https://api.openalex.org/works?group_by=year", "group_by", 0.0001),
        (
            "https://api.openalex.org/autocomplete?q=uni",
            "autocomplete",
            0.0,
        ),
        ("https://api.openalex.org/works?mailto=x@y.z&search=a", "search", 0.001),
        ("https://api.openalex.org/works", "other", 0.0),
    ],
)
def test_classify_openalex(url: str, expected_class: str, expected_cost: float) -> None:
    assert costs.classify("openalex", "GET", url) == (expected_class, expected_cost)


def test_classify_other_sources_are_free() -> None:
    assert costs.classify("crossref", "GET", "https://api.crossref.org/works?query=a") == (
        "other",
        0.0,
    )
    assert costs.classify("openaire", "GET", "https://api.openaire.eu/search/v2/api/results") == (
        "other",
        0.0,
    )


def test_price_preview() -> None:
    assert costs.price({"search": 3, "filter": 2, "single": 10}) == pytest.approx(0.0032)
    assert costs.price({}) == 0.0


def test_update_prices_adopts_rate_limit_shape() -> None:
    old = dict(costs.PRICES)
    try:
        costs.update_prices({"list": 0.0002, "search": 0.002, "rerank_extra": 0.002})
        assert costs.PRICES["filter"] == 0.0002
        assert costs.PRICES["search"] == 0.002
        assert (
            costs.classify(
                "openalex", "GET", "https://api.openalex.org/works?search=a&rerank=true"
            )[1]
            == 0.004
        )
    finally:
        costs.PRICES.clear()
        costs.PRICES.update(old)
        import journal_browser.services.mapper.costs as c

        c.RERANK_EXTRA_USD = 0.001


async def test_spent_today_excludes_user_key(db) -> None:
    from journal_browser.models import MapperProject, MapperRequest
    from journal_browser.services.mapper.costs import spent_today

    db.add(MapperProject(id="p1", name="P"))
    await db.commit()
    session = db
    session.add_all(
        [
            MapperRequest(
                project_id="p1",
                source="openalex",
                endpoint="/works",
                credential="server",
                cost_usd=0.001,
            ),
            MapperRequest(
                project_id="p1",
                source="openalex",
                endpoint="/works",
                credential="user",
                cost_usd=5.0,
            ),
        ]
    )
    await session.commit()
    spent = await spent_today(session, "p1")
    assert spent == pytest.approx(0.001)
    assert await spent_today(session, "other") == 0.0
