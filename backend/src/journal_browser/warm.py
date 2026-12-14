"""Warm pass for the response caches: the requests behind a visitor's
first load of each default page, sent to the app in this process, so the
entries are built before anyone asks for them.

main.py runs a pass after boot and again whenever a harvest run has
bumped cache_epoch (nearly every cache key carries it) and the bump has
stopped moving; WarmSchedule decides when. The requests are the
frontend's own default requests, so a pass exercises the real routes,
cache keys and build-once guard (services/cache.py, cache_build). One
failing step never stops the next. Nothing here writes: GET requests and
cache builds only.

When a default request changes in the frontend, change the list here with
it. A pass that misses a request is not an error: that view is built by
its first visitor."""

import logging
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.types import ASGIApp

from .config import get_settings
from .db import get_engine
from .logging_setup import REQUEST_ID_HEADER, new_request_id
from .models import Author, Institution
from .routers.cited import cited_filters
from .services import orgunits, publishers
from .services.cache import inserted, revalidating_scope
from .services.cited.cocitation import cocitation_sources
from .services.cited.filters import last_complete_citing_year
from .services.search import semantic_index
from .services.works_query import clamped_year_range

logger = logging.getLogger(__name__)

#: Publishers whose detail page a pass builds, most institution works first.
DETAIL_PUBLISHERS = 10

#: Journals whose page a pass builds, most institution works first.
DETAIL_JOURNALS = 10

#: The journals page as it opens, whose first rows name those journals.
JOURNALS_PAGE = "journals?sort=institution_works&limit=40&include_facets=false"

_UNSET = object()


def _cited_requests(recent: str) -> list[str]:
    """Requests of the /cited page: the summary every tab renders with,
    then each tab's own requests the first time it opens, in the order
    visitors reach them, for both counting units (the References and
    Cited works buttons). `recent` is the default citing-year window of
    the overview, gaps and agreements tabs (defaultCitingWindow in
    frontend/components/cited/cited-params.ts). The query strings are
    the ones the page sends for an unfiltered view, with the year lens
    off."""
    per_unit = [
        # The summary without a citing-year window: the server renders
        # /cited with it, and the units, open access and explore tabs
        # read it.
        "cited?unit={unit}",
        "cited?cy={recent}&unit={unit}",
        # Gaps
        "cited/publishers?cy={recent}&read=no&kind=serial&unit={unit}&sort=uncovered&dir=desc",
        "cited/scenario?cy={recent}&unit={unit}",
        "cited/agreements?cy={recent}&unit={unit}&dir=desc",
        # Explore: the publishers table and the journals table
        "cited/publishers?unit={unit}&sort=uncovered&offset=0&limit=50",
        "cited/journals?unit={unit}&sort=uncovered&dir=desc&offset=0&limit=50",
        # Yearly trend
        "cited/trend?unit={unit}&series=top:5&measure=references",
        "cited/scenario?unit={unit}",
        # Age of cited works
        "cited/age?unit={unit}",
    ]
    shared = [
        # Open access
        "cited/oa-trend?axis=citing&rows=faculty",
        "cited/oa-trend?axis=citing&rows=institute",
        # Citing works
        "cited/coverage",
        "cited/citing-journals",
        "cited/citing?sort=year&dir=desc&offset=0&limit=50",
    ]
    # Explore: the cited works table. Its build is the slowest request
    # of the page, so it goes last.
    works = "cited/works?unit=references&sort=citing_works&dir=desc&offset=0&limit=50&fetched=true"

    def unit_requests(unit: str) -> list[str]:
        return [request.format(recent=recent, unit=unit) for request in per_unit]

    return [*unit_requests("references"), *shared, *unit_requests("cited"), works]


def _browse_requests(last5: tuple[int, int] | None) -> list[str]:
    """Requests of the journal, publisher, faculty, funder, collaboration
    and deal pages as they open, and of the "last 5 years" year filter."""
    years = "" if last5 is None else f"year_from={last5[0]}&year_to={last5[1]}"
    return [
        "journals?include_facets=true&limit=1",
        JOURNALS_PAGE,
        "publishers?include_facets=true",
        "orgunits?level=faculty&include_facets=true",
        "funders?offset=0&limit=50",
        "collaborations?offset=0&limit=25&include_credits=false",
        "collaborations/map",
        "deals?status=current",
        "deals?status=archive",
        "deals/read",
        "authors",
        *(
            []
            if last5 is None
            else [
                f"journals?{years}&include_facets=true&limit=1",
                f"journals?{years}&sort=institution_works&limit=40&include_facets=false",
                f"publishers?include_facets=true&{years}",
                f"orgunits?level=faculty&include_facets=true&{years}",
                f"authors?{years}",
                f"funders?offset=0&limit=50&{years}",
                f"collaborations?offset=0&limit=25&include_credits=false&{years}",
                f"collaborations/map?{years}",
            ]
        ),
    ]


def _last5(institution: Institution, year: int) -> tuple[int, int] | None:
    """The last-5-years preset of frontend/components/year-filter.tsx for
    this institution: five calendar years ending at its data window."""
    end = min(institution.data_window_end or year, year)
    return clamped_year_range(institution, max(institution.data_window_start, end - 4), end)


@dataclass
class WarmReport:
    """What one pass did, for its summary log line."""

    institutions: list[str] = field(default_factory=list)
    steps: int = 0
    failures: list[str] = field(default_factory=list)
    slowest: str = ""
    slowest_s: float = 0.0
    duration_s: float = 0.0
    #: (entries, estimated bytes) the pass wrote into the memory caches.
    #: More bytes than JB_CACHE_MAX_MB means the budget cannot hold what
    #: a pass builds.
    built: tuple[int, int] = (0, 0)


async def _step(report: WarmReport, name: str, run: Callable[[], Awaitable[Any]]) -> None:
    """One step of a pass. A 4xx or 5xx answer is a warning without a
    traceback (a request the app refuses, such as an unknown route); an
    exception is logged with it. The pass goes on either way."""
    started = time.monotonic()
    try:
        await run()
    except httpx.HTTPStatusError as exc:
        report.failures.append(f"{name} ({exc.response.status_code})")
        logger.warning("snapshot warm: %s answered %s", name, exc.response.status_code)
    except Exception:
        report.failures.append(name)
        logger.exception("snapshot warm: %s failed", name)
    finally:
        elapsed = time.monotonic() - started
        report.steps += 1
        if elapsed > report.slowest_s:
            report.slowest, report.slowest_s = name, elapsed


async def _get(client: httpx.AsyncClient, url: str) -> httpx.Response:
    """`url` through the app. The request id starts with "warm-", so the
    access log lines of a pass can be told from visitors' requests."""
    response = await client.get(url, headers={REQUEST_ID_HEADER: f"warm-{new_request_id()}"})
    response.raise_for_status()
    return response


def _request(client: httpx.AsyncClient, url: str) -> Callable[[], Awaitable[Any]]:
    """The step that sends `url`."""
    return lambda: _get(client, url)


def _in_session(
    maker: async_sessionmaker[AsyncSession],
    service: Callable[..., Awaitable[Any]],
    /,
    *args: Any,
    **kwargs: Any,
) -> Callable[[], Awaitable[Any]]:
    """`service(session, *args, **kwargs)` on a session of its own, so a
    failed step leaves no failed transaction for the next one."""

    async def _run() -> Any:
        async with maker() as session:
            return await service(session, *args, **kwargs)

    return _run


async def _faculty_detail(session: AsyncSession, institution: Institution, name: str) -> Any:
    return await orgunits.orgunit_detail(session, institution, "faculty", name, include_gaps=False)


async def _publisher_detail(session: AsyncSession, institution: Institution, name: str) -> Any:
    return await publishers.publisher_detail(session, institution, name, include_gaps=False)


async def _detail_names(
    session: AsyncSession, institution: Institution, names: list[tuple[str, str]]
) -> None:
    """(kind, name) of every faculty and of the largest publishers."""
    faculties = await orgunits.search_orgunits(session, institution=institution, level="faculty")
    largest = await publishers.search_publishers(session, institution_id=institution.id)
    names.extend(
        ("faculty", unit["name"]) for unit in faculties.get("items", []) if unit.get("name")
    )
    names.extend(
        ("publisher", pub["name"])
        for pub in largest.get("items", [])[:DETAIL_PUBLISHERS]
        if pub.get("name")
    )


async def _warm_institution(
    client: httpx.AsyncClient,
    report: WarmReport,
    institution: Institution,
    maker: async_sessionmaker[AsyncSession],
) -> None:
    base = f"/api/v1/{institution.code}"
    year = datetime.now(UTC).year
    cited_on = get_settings().enable_cited_works

    # Warm browse pages + details first so heavy publishers_snap(None) is
    # reused while hot in RAM, and /cited entries stay resident afterward.
    issns: list[str] = []
    for path in _browse_requests(_last5(institution, year)):
        url = f"{base}/{path}"
        if path == JOURNALS_PAGE:

            async def _first_journals(u: str = url) -> None:
                response = await _get(client, u)
                issns.extend(
                    row["issn_l"] for row in response.json().get("items", []) if row.get("issn_l")
                )

            await _step(report, url, _first_journals)
        else:
            await _step(report, url, _request(client, url))

    # Semantic search ranks this corpus in memory.
    await _step(
        report,
        f"{base}/semantic-search corpus",
        _in_session(
            maker,
            semantic_index.get_corpus,
            institution_id=institution.id,
            active=True,
            vouched=True,
        ),
    )

    # Pages one click from the lists, without their gap tables (the
    # first view a visitor gets): the first journals of the list, every
    # faculty and the largest publishers.
    for issn in issns[:DETAIL_JOURNALS]:
        page = f"{base}/journals/{quote(issn, safe='')}"
        await _step(
            report, f"{page}?include_gaps=false", _request(client, f"{page}?include_gaps=false")
        )
        await _step(report, f"{page}/similar", _request(client, f"{page}/similar"))

    names: list[tuple[str, str]] = []
    await _step(
        report,
        f"{base}/orgunits and publishers (names)",
        _in_session(maker, _detail_names, institution, names),
    )
    build = {"faculty": _faculty_detail, "publisher": _publisher_detail}
    for kind, name in names:
        await _step(
            report,
            f"{base}/{kind}s/{name}",
            _in_session(maker, build[kind], institution, name),
        )

    if cited_on:
        complete = last_complete_citing_year()
        for path in _cited_requests(f"{complete - 2}-{complete}"):
            url = f"{base}/{path}"
            await _step(report, url, _request(client, url))
        # The cocitation tab's journal picker searches a typed name, and
        # every search reads the same list of cited sources.
        filters = cited_filters(institution=institution, cy=None)
        await _step(
            report,
            f"{base}/cited/cocitation sources",
            _in_session(maker, cocitation_sources, institution, filters),
        )


async def warm_pass(app: ASGIApp, *, max_age_s: float | None = None) -> WarmReport:
    """Build the default views of every active institution that has
    authors. Raises only when the institution list cannot be read."""
    started = time.monotonic()
    written = inserted()
    report = WarmReport()
    maker = async_sessionmaker(get_engine(), expire_on_commit=False)
    async with maker() as session:
        with_authors = select(Author.institution_id).distinct()
        institutions = (
            await session.scalars(
                select(Institution).where(
                    Institution.id.in_(with_authors),
                    Institution.active.is_(True),
                    Institution.code.is_not(None),
                )
            )
        ).all()
    report.institutions = [institution.code or "" for institution in institutions]
    # A pass builds with the running code. Entries the previous
    # deployment built are otherwise served and rebuilt in the background.
    # No timeout: a cold build is the work.
    transport = httpx.ASGITransport(app=app)
    with revalidating_scope(max_age_s=max_age_s):
        async with httpx.AsyncClient(
            transport=transport, base_url="http://warm", timeout=None
        ) as client:
            await _step(
                report,
                "/api/v1/institutions",
                lambda: _get(client, "/api/v1/institutions"),
            )
            for institution in institutions:
                await _warm_institution(client, report, institution, maker)
    report.duration_s = time.monotonic() - started
    entries, size = inserted()
    report.built = (entries - written[0], size - written[1])
    logger.info(
        "snapshot warm: %s; %d step(s), %d failed, slowest %s (%.1fs), %.0fs; "
        "cache entries built: %d (%.0f MB)",
        ", ".join(report.institutions) or "no institution",
        report.steps,
        len(report.failures),
        report.slowest,
        report.slowest_s,
        report.duration_s,
        report.built[0],
        report.built[1] / 1024 / 1024,
    )
    return report


class WarmSchedule:
    """Decides when a warm pass is due. It has no clock or asyncio of its
        own: the caller passes `now` in seconds.

        Every harvest run closes with a cache-epoch bump, and a nightly wave
    makes several in a row. A pass is due once the epoch has stayed the
    same for `settle_s` and differs from the one the last pass built. A
    pass on a fixed six-hour clock used to end before the last bump of
    the night, so every morning started cold. A pass is also due when
    the last one is `refresh_s` old, since entries live for a day at
    most."""

    def __init__(self, *, settle_s: float, refresh_s: float) -> None:
        self.settle_s = settle_s
        self.refresh_s = refresh_s
        self._seen: Any = _UNSET
        self._changed_at = 0.0
        self._built: Any = _UNSET
        self._last_pass: float | None = None

    def is_periodic_refresh(self, epoch: Any) -> bool:
        """True when the next due pass is a timed refresh of an already
        warmed epoch rather than a boot or harvest-bump pass."""
        return self._built is not _UNSET and epoch == self._built

    def due(self, now: float, epoch: Any) -> bool:
        if epoch != self._seen:
            first = self._seen is _UNSET
            self._seen = epoch
            # The first epoch ever read counts as long settled: the first
            # pass is due at once.
            self._changed_at = -math.inf if first else now
        settled = now - self._changed_at >= self.settle_s
        if settled and epoch != self._built:
            return True
        return self._last_pass is not None and now - self._last_pass >= self.refresh_s

    def done(self, now: float, epoch: Any) -> None:
        """A pass that built `epoch` finished."""
        self._built = epoch
        self._last_pass = now
