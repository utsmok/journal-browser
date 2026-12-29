"""The JATS reference step: extraction on a trimmed real document, the
three row states, the edge origin, and the coverage rollup with both
sources. Everything asserts on rows read back from the database."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from bibliofabric.exceptions import (
    NotFoundError,
    RateLimitError,
    ValidationError,
    WithheldError,
)
from bibliofabric.jats import parse_jats
from bibliofabric.openalex import OpenAlexClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from conftest import requires_db
from journal_browser.harvest import cited_references_jats as jats
from journal_browser.harvest import cited_works
from journal_browser.models import (
    CitedWork,
    CitingWorkRef,
    HarvestRun,
    Institution,
    Work,
    WorkFullText,
    WorkIdentity,
    WorkReference,
)
from journal_browser.services.cited.summary import _coverage

FIXTURE = Path(__file__).parent / "fixtures" / "cited_works" / "jats_article.xml"


def _document() -> Any:
    return parse_jats(FIXTURE.read_text(encoding="utf-8"))


# ── Extraction (pure) ─────────────────────────────────────────────────


def test_reference_dois_of_a_real_article():
    article = _document()
    assert article.has_body
    assert len(article.references) == 3
    # The third reference prints no DOI, so it can become no edge.
    assert jats.reference_dois(article) == [
        "10.1126/sciimmunol.ade7652",
        "10.1074/jbc.m116.744284",
    ]
    assert jats.read_state(article) == (3, None)


def test_a_document_without_a_body_has_no_count():
    xml = FIXTURE.read_text(encoding="utf-8")
    start, end = xml.index("<body>"), xml.index("</body>")
    stub = parse_jats(xml[:start] + xml[end + len("</body>") :])
    assert not stub.has_body
    # The references it declares say nothing about the article.
    assert jats.read_state(stub) == (None, jats.NO_BODY)


# ── The step against the database ─────────────────────────────────────


class _FakeArticles:
    def __init__(self, documents: dict[str, Any], errors: dict[str, Exception] | None = None):
        self.documents = documents
        self.errors = errors or {}
        self.calls: list[str] = []

    async def full_text(self, pmcid: str) -> Any:
        self.calls.append(pmcid)
        if pmcid in self.errors:
            raise self.errors[pmcid]
        return self.documents[pmcid]


class _FakeEuropePmc:
    def __init__(self, articles: _FakeArticles) -> None:
        self.articles = articles


class _FakeOpenAlex:
    """client.works stand-in: batch_get(field='doi') answers the DOIs
    OpenAlex knows, keyed by DOI, with the work's id."""

    def __init__(self, known: dict[str, str]) -> None:
        self.known = known
        self.works = self
        self.batches: list[list[str]] = []

    async def batch_get(self, ids: list[str], *, field: str = "id", **_: Any) -> dict[str, Any]:
        assert field == "doi"
        self.batches.append(list(ids))
        return {
            doi: {"id": f"https://openalex.org/{self.known[doi]}"}
            for doi in ids
            if doi in self.known
        }


async def _work(db: AsyncSession, inst: Institution, uuid: str, w_id: str, doi: str | None) -> None:
    run = HarvestRun(
        source="pure",
        entity_type="works",
        institution_id=inst.id,
        status="completed",
        config_fingerprint="test",
    )
    db.add(run)
    await db.flush()
    db.add(
        Work(
            institution_id=inst.id,
            pure_uuid=uuid,
            title=f"Work {uuid}",
            norm_title=f"work {uuid}",
            year=2022,
            work_type="article",
            doi_normalized=doi,
            first_seen_run=run.id,
            last_seen_run=run.id,
        )
    )
    db.add(
        WorkIdentity(
            institution_id=inst.id,
            source="openalex",
            source_pk=f"https://openalex.org/{w_id}",
            work_id=uuid,
            matched_by="doi",
            status="confirmed",
        )
    )
    await db.flush()


async def _rows(db: AsyncSession, inst: Institution) -> dict[str, CitingWorkRef]:
    result = await db.execute(
        select(CitingWorkRef)
        .where(CitingWorkRef.institution_id == inst.id)
        .order_by(CitingWorkRef.w_id)
        .execution_options(populate_existing=True)
    )
    return {row.w_id: row for row in result.scalars().all()}


async def _edges(db: AsyncSession, inst: Institution) -> dict[str, str]:
    result = await db.execute(
        select(WorkReference)
        .where(WorkReference.institution_id == inst.id)
        .execution_options(populate_existing=True)
    )
    return {row.cited_w_id: row.refs_source for row in result.scalars().all()}


@requires_db
async def test_step_reads_lists_and_stamps_the_three_states(db, institution_factory):
    ut = await institution_factory(code="ut")
    # w1: the article's list, one DOI OpenAlex knows. w2: withheld.
    # w3: no open full text. w4: a stub without a body. w5: not a JATS
    # article. w6: no PMCID, so never asked. w7: OpenAlex already listed
    # its references, so not asked either.
    for n in range(1, 8):
        doi = f"10.1/w{n}" if n != 6 else None
        await _work(db, ut, f"w{n}", f"W{n}", doi)
    await cited_works.seed(db, ut, 2020)
    for n in range(1, 6):
        db.add(WorkFullText(doi=f"10.1/w{n}", pmcid=f"PMC{n}", in_epmc=True))
    db.add(WorkFullText(doi="10.1/w6", pmcid="PMC6", in_epmc=False, is_open_access=False))
    db.add(WorkFullText(doi="10.1/w7", pmcid="PMC7", in_epmc=True, is_open_access=True))
    rows = await _rows(db, ut)
    rows["W7"].status, rows["W7"].refs_count = "ok", 40
    await db.commit()

    xml = FIXTURE.read_text(encoding="utf-8")
    start, end = xml.index("<body>"), xml.index("</body>")
    europepmc = _FakeEuropePmc(
        _FakeArticles(
            documents={"PMC1": _document(), "PMC4": parse_jats(xml[:start] + xml[end + 7 :])},
            errors={
                "PMC2": WithheldError("isOpenAccess=N"),
                "PMC3": NotFoundError("404"),
                "PMC5": ValidationError(
                    "root element is 'pmc-articleset'",
                    raw="<pmc-articleset/>",
                    error=ValueError("root"),
                    model_name="JatsArticle",
                ),
            },
        )
    )
    openalex = _FakeOpenAlex(known={"10.1126/sciimmunol.ade7652": "W10"})

    stats = await jats.references(db, ut, europepmc, openalex)
    await db.commit()

    assert sorted(europepmc.articles.calls) == ["PMC1", "PMC2", "PMC3", "PMC4", "PMC5"]
    assert openalex.batches == [["10.1074/jbc.m116.744284", "10.1126/sciimmunol.ade7652"]]
    assert stats["works_due"] == 5
    assert stats["works_read"] == 1
    assert stats["edges"] == 1
    assert stats["new_cited"] == 1
    assert stats["unresolved_dois"] == 1
    assert stats["reasons"] == {"withheld": 1, "no_full_text": 1, "no_body": 1, "bad_document": 1}

    rows = await _rows(db, ut)
    # Asked: the count, and the source of the list.
    assert (rows["W1"].jats_refs_count, rows["W1"].jats_refs_reason) == (3, None)
    assert rows["W1"].refs_source == "jats" and rows["W1"].refs_count is None
    # Unparseable: no count, the reason instead.
    assert (rows["W2"].jats_refs_count, rows["W2"].jats_refs_reason) == (None, "withheld")
    assert (rows["W3"].jats_refs_count, rows["W3"].jats_refs_reason) == (None, "no_full_text")
    assert (rows["W4"].jats_refs_count, rows["W4"].jats_refs_reason) == (None, "no_body")
    assert (rows["W5"].jats_refs_count, rows["W5"].jats_refs_reason) == (None, "bad_document")
    assert all(rows[f"W{n}"].refs_source is None for n in (2, 3, 4, 5))
    # Not asked: both null.
    assert (rows["W6"].jats_refs_count, rows["W6"].jats_refs_reason) == (None, None)
    assert (rows["W7"].jats_refs_count, rows["W7"].jats_refs_reason) == (None, None)
    assert await _edges(db, ut) == {"W10": "jats"}
    assert (await db.get(CitedWork, "W10")).status == "pending"

    # Asked once: a second run finds nothing due.
    stats = await jats.references(db, ut, europepmc, openalex)
    assert stats["works_due"] == 0


@requires_db
async def test_rate_limit_stops_the_step_and_leaves_the_rows(db, institution_factory):
    ut = await institution_factory(code="ut")
    for n in (1, 2, 3):
        await _work(db, ut, f"w{n}", f"W{n}", f"10.1/w{n}")
    await cited_works.seed(db, ut, 2020)
    for n in (1, 2, 3):
        db.add(WorkFullText(doi=f"10.1/w{n}", pmcid=f"PMC{n}", in_epmc=True))
    await db.commit()
    europepmc = _FakeEuropePmc(
        _FakeArticles(documents={"PMC1": _document()}, errors={"PMC2": RateLimitError("429")})
    )

    stats = await jats.references(db, ut, europepmc, _FakeOpenAlex(known={}))
    await db.commit()

    assert stats["rate_limited"] == 1
    assert europepmc.articles.calls == ["PMC1", "PMC2"]  # the loop stops at the 429
    rows = await _rows(db, ut)
    assert rows["W1"].jats_refs_count == 3
    assert (rows["W2"].jats_refs_count, rows["W2"].jats_refs_reason) == (None, None)
    assert (rows["W3"].jats_refs_count, rows["W3"].jats_refs_reason) == (None, None)
    # The next run picks them up again.
    assert (await jats.references(db, ut, europepmc, _FakeOpenAlex(known={})))["works_due"] == 2


@requires_db
async def test_openalex_refresh_keeps_the_edges_of_the_article(db, institution_factory):
    ut = await institution_factory(code="ut")
    await _work(db, ut, "w1", "W1", "10.1/w1")
    await cited_works.seed(db, ut, 2020)
    db.add(WorkFullText(doi="10.1/w1", pmcid="PMC1", in_epmc=True))
    await db.commit()
    await jats.references(
        db,
        ut,
        _FakeEuropePmc(_FakeArticles({"PMC1": _document()})),
        _FakeOpenAlex(
            known={"10.1126/sciimmunol.ade7652": "W10", "10.1074/jbc.m116.744284": "W11"}
        ),
    )
    await db.commit()
    assert await _edges(db, ut) == {"W10": "jats", "W11": "jats"}

    class _Works:
        def __init__(self, referenced: list[str]) -> None:
            self.referenced = referenced

        async def get(self, w_id: str, *, select: Any = None) -> dict[str, Any]:
            return {
                "id": "https://openalex.org/W1",
                "referenced_works": [f"https://openalex.org/{w}" for w in self.referenced],
                "referenced_works_count": len(self.referenced),
            }

    def openalex(referenced: list[str]) -> OpenAlexClient:
        return cast(OpenAlexClient, type("Client", (), {"works": _Works(referenced)})())

    # OpenAlex lists W10 too: the edge becomes both. W11 stays the article's.
    stats = await cited_works.references(db, ut, openalex(["W10"]))
    await db.commit()
    assert await _edges(db, ut) == {"W10": "both", "W11": "jats"}
    assert stats["edges"] == 1  # the promoted edge, like an inserted one
    row = (await _rows(db, ut))["W1"]
    assert (row.refs_count, row.jats_refs_count, row.refs_source) == (1, 3, "both")

    # An empty OpenAlex list removes only its own edges (once the row is
    # due again, after the refs TTL).
    row.fetched_at = datetime.now(UTC) - timedelta(days=365)
    await db.commit()
    await cited_works.references(db, ut, openalex([]))
    await db.commit()
    assert await _edges(db, ut) == {"W10": "jats", "W11": "jats"}
    row = (await _rows(db, ut))["W1"]
    assert (row.refs_count, row.refs_source) == (0, "jats")


@requires_db
async def test_coverage_names_both_sources_and_the_states(db, institution_factory):
    ut = await institution_factory(code="ut")
    states = {
        # w_id: (refs_count, jats_refs_count, jats_refs_reason)
        "W1": (5, 3, None),  # both
        "W2": (0, 4, None),  # the article's list
        "W3": (5, None, None),  # OpenAlex only
        "W4": (0, 0, None),  # read, no references
        "W5": (0, None, "no_full_text"),  # unreadable
        "W6": (0, None, "withheld"),
        "W7": (0, None, "no_body"),
        "W8": (None, None, None),  # not asked
        "W9": (0, None, None),  # not asked
    }
    for n, w_id in enumerate(states, start=1):
        await _work(db, ut, f"w{n}", w_id, f"10.1/w{n}")
    await cited_works.seed(db, ut, 2020)
    rows = await _rows(db, ut)
    for w_id, (refs, jats_count, reason) in states.items():
        rows[w_id].status, rows[w_id].refs_count = "ok", refs
        rows[w_id].jats_refs_count, rows[w_id].jats_refs_reason = jats_count, reason
    db.add(WorkReference(institution_id=ut.id, pure_uuid="w1", cited_w_id="W100"))
    await db.commit()

    coverage = await _coverage(db, ut)
    assert coverage.lists_from_openalex == 2  # w1, w3
    assert coverage.lists_from_jats == 2  # w1, w2
    assert coverage.lists_from_both == 1  # w1
    assert coverage.citing_works_with_refs == 1  # works with a stored edge
    assert (coverage.refs_empty, coverage.refs_unreadable, coverage.refs_not_asked) == (1, 3, 2)
