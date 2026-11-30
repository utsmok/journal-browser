"""Registry-id slices: the ISSN Portal deal-ISSN backfill, the publisher
ROR match, and the deal register's portal provenance count. The network
is faked; one test covers the deals endpoint contract."""

from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from conftest import journal_factory, requires_db
from journal_browser.harvest import issn_portal, publisher_ror
from journal_browser.main import app
from journal_browser.models import (
    Deal,
    DealInstitution,
    DealJournal,
    Institution,
    IssnMap,
    Journal,
    OpenalexPublisher,
    Publisher,
)

# Every test uses its own ISSN/Publisher-name space so the committed rows
# of earlier runs cannot leak in.
L = "1000-0001"  # corpus journal ISSN-L
PORTAL_ISSN = "2000-0001"  # resolves to L via the Portal
UNKNOWN_ISSN = "2000-0002"  # the Portal does not know it
NOJOURNAL_ISSN = "2000-0003"  # Portal knows it, corpus does not
CANCELLED_ISSN = "2000-0004"  # cancelled ISSN, successor knows the cluster
SUCCESSOR_ISSN = "2000-0005"
L2 = "1000-0002"  # second corpus journal for the endpoint test


def _record(issn_l=None, cancelled=False, successor=None):
    """A minimal fake IssnRecord: the fields resolve_issn reads."""
    return SimpleNamespace(
        cancelled_in_favor_of=[successor] if successor else [],
        identified_by=SimpleNamespace(status="cancelled" if cancelled else None),
        issn_l=issn_l,
        raw={"id": issn_l or "none"},
    )


class FakeIssnClient:
    """records.get / issn_l.get over a dict; 404 for missing ISSNs."""

    def __init__(self, records, clusters=None):
        self._records = records
        self._clusters = clusters or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def _resource(self, table):
        async def get(key):
            if key not in table:
                raise issn_portal.NotFoundError("404")
            return table[key]

        return SimpleNamespace(get=get)

    @property
    def records(self):
        return self._resource(self._records)

    @property
    def issn_l(self):
        return self._resource(self._clusters)


def _org(ror_id, name, types=None, country=None):
    """A minimal fake ROR Organization."""
    geonames = SimpleNamespace(country_code=country, country_name=country)
    return SimpleNamespace(
        id=f"https://ror.org/{ror_id}",
        names=[SimpleNamespace(types=["ror_display"], value=name)],
        display_name=name,
        types=types or ["company"],
        locations=[SimpleNamespace(geonames_details=geonames)],
    )


class FakeRorClient:
    """organizations.by_external_id / .get / .search over canned answers."""

    def __init__(self, by_id=None, records=None, search=None):
        self._by_id = by_id or {}
        self._records = records or {}
        self._search = search or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @property
    def organizations(self):
        client = self

        class _Orgs:
            async def by_external_id(self, value, *, id_type=None):
                return list(client._by_id.get((id_type, value), []))

            async def get(self, value):
                if value not in client._records:
                    raise publisher_ror.NotFoundError("404")
                return client._records[value]

            async def search(self, *, query=None, **kwargs):
                return SimpleNamespace(results=client._search.get(query, []))

        return _Orgs()


class FakeOpenAlexClient:
    def __init__(self, payloads=None):
        # Values are plain payload dicts; batch_get hands back objects
        # with model_dump, like bibliofabric's typed models do.
        self._payloads = {
            pid: SimpleNamespace(model_dump=lambda d=dict(payload), **kw: d)
            if isinstance(payload, dict)
            else payload
            for pid, payload in (payloads or {}).items()
        }

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @property
    def publishers(self):
        client = self

        class _Pubs:
            async def batch_get(self, ids, *, field=None):
                return {pid: client._payloads.get(pid) for pid in ids}

        return _Pubs()


async def _seed_curation_deal(db, issn):
    """One deal with one flagged, unresolved journal row."""
    deal = Deal(esac_id=f"cur_{issn}", status="current")
    db.add(deal)
    await db.flush()
    db.add(
        DealJournal(
            deal_id=deal.id,
            issn=issn,
            issn_l=None,
            source="jct",
            needs_curation=True,
            needs_curation_reason="issn could not be resolved to ISSN-L",
        )
    )
    await db.commit()
    return deal.id


def _fake_issn(monkeypatch, records, clusters=None):
    def factory(**kwargs):
        return FakeIssnClient(records, clusters)

    monkeypatch.setattr(issn_portal, "IssnClient", factory)


@requires_db
async def test_portal_resolves_and_clears_curation(db, monkeypatch):
    await _seed_curation_deal(db, PORTAL_ISSN)
    _fake_issn(monkeypatch, {PORTAL_ISSN: _record(issn_l=L)})
    db.add(journal_factory(L))
    await db.commit()

    stats = await issn_portal.harvest_issn_portal(db)

    assert stats["resolved"] == 1
    row = (
        await db.execute(select(DealJournal).where(DealJournal.issn == PORTAL_ISSN))
    ).scalar_one()
    assert row.issn_l == L
    assert row.needs_curation is False
    assert row.needs_curation_reason is None
    mapped = (await db.execute(select(IssnMap).where(IssnMap.issn == PORTAL_ISSN))).scalar_one()
    assert mapped.issn_l == L
    assert mapped.source == "issn_portal"


@requires_db
async def test_portal_resolves_a_cancelled_issn(db, monkeypatch):
    """A cancelled ISSN with no own cluster resolves through the successor
    record and clears the flag like any other ISSN."""
    await _seed_curation_deal(db, CANCELLED_ISSN)
    _fake_issn(
        monkeypatch,
        {
            CANCELLED_ISSN: _record(cancelled=True, successor=SUCCESSOR_ISSN),
            SUCCESSOR_ISSN: _record(issn_l=L),
        },
    )
    db.add(journal_factory(L))
    await db.commit()

    stats = await issn_portal.harvest_issn_portal(db)

    assert stats["cancelled_resolved"] == 1
    row = (
        await db.execute(select(DealJournal).where(DealJournal.issn == CANCELLED_ISSN))
    ).scalar_one()
    assert row.issn_l == L
    assert row.needs_curation is False


@requires_db
async def test_portal_leaves_unknown_and_journalless_issns_flagged(db, monkeypatch):
    await _seed_curation_deal(db, UNKNOWN_ISSN)
    await _seed_curation_deal(db, NOJOURNAL_ISSN)
    _fake_issn(
        monkeypatch,
        {
            UNKNOWN_ISSN: _record(issn_l=None),
            NOJOURNAL_ISSN: _record(issn_l="1000-9999"),
        },
    )

    stats = await issn_portal.harvest_issn_portal(db)

    assert stats["selected"] == 2
    unknown = (
        await db.execute(select(DealJournal).where(DealJournal.issn == UNKNOWN_ISSN))
    ).scalar_one()
    assert unknown.needs_curation is True
    assert unknown.issn_l is None
    assert unknown.needs_curation_reason == issn_portal.REASON_NO_LINK
    nojournal = (
        await db.execute(select(DealJournal).where(DealJournal.issn == NOJOURNAL_ISSN))
    ).scalar_one()
    assert nojournal.needs_curation is True
    assert nojournal.needs_curation_reason == issn_portal.REASON_NOT_A_CORPUS_JOURNAL
    # The mapping still landed: the Portal's answer is kept even when the
    # corpus has no such journal.
    mapped = (await db.execute(select(IssnMap).where(IssnMap.issn == NOJOURNAL_ISSN))).scalar_one()
    assert mapped.issn_l == "1000-9999"
    assert mapped.source == "issn_portal"


@requires_db
async def test_portal_never_overwrites_an_existing_mapping(db, monkeypatch):
    """A mapping another source wrote stays; the deal resolves against its
    ISSN-L, not the Portal's."""
    await _seed_curation_deal(db, PORTAL_ISSN)
    _fake_issn(monkeypatch, {PORTAL_ISSN: _record(issn_l=L)})
    db.add(IssnMap(issn=PORTAL_ISSN, issn_l="1000-0009", source="openalex"))
    db.add(journal_factory("1000-0009", issns=[PORTAL_ISSN]))
    await db.commit()

    stats = await issn_portal.harvest_issn_portal(db)

    assert stats["resolved"] == 1
    mapped = (await db.execute(select(IssnMap).where(IssnMap.issn == PORTAL_ISSN))).scalar_one()
    assert mapped.source == "openalex"
    row = (
        await db.execute(select(DealJournal).where(DealJournal.issn == PORTAL_ISSN))
    ).scalar_one()
    assert row.issn_l == "1000-0009"


@requires_db
async def test_portal_rerun_is_idempotent(db, monkeypatch):
    await _seed_curation_deal(db, PORTAL_ISSN)
    _fake_issn(monkeypatch, {PORTAL_ISSN: _record(issn_l=L)})
    db.add(journal_factory(L))
    await db.commit()

    first = await issn_portal.harvest_issn_portal(db)
    second = await issn_portal.harvest_issn_portal(db)

    assert first["resolved"] == 1
    assert second["selected"] == 0
    assert second["resolved"] == 0


@requires_db
async def test_publisher_ror_writes_external_id_match(db, monkeypatch):
    pub = Publisher(name="Registry Publishing 4200-0001")
    db.add(pub)
    await db.flush()
    db.add(
        OpenalexPublisher(
            openalex_id="P42000001",
            display_name=pub.name,
            canonical_id="P42000001",
            canonical_name=pub.name,
        )
    )
    await db.commit()
    org = _org("042000001", pub.name, types=["company"], country="NL")
    monkeypatch.setattr(
        publisher_ror,
        "OpenAlexClient",
        lambda **kw: FakeOpenAlexClient(
            {
                "P42000001": {
                    "ids": {
                        "openalex": "https://openalex.org/P42000001",
                        "wikidata": "https://wikidata.org/wiki/Q42000001",
                    }
                }
            }
        ),
    )
    monkeypatch.setattr(
        publisher_ror,
        "RorClient",
        lambda **kw: FakeRorClient(by_id={("wikidata", "Q42000001"): [org]}),
    )

    stats = await publisher_ror.harvest_publisher_ror(db)

    assert stats["external_id_matched"] == 1
    await db.refresh(pub)
    assert pub.ror_id == "https://ror.org/042000001"
    assert pub.ror_match_method == "external_id"
    assert pub.ror_matched_at is not None
    assert pub.ror_country_code == "NL"
    assert pub.ror_types == ["company"]


@requires_db
async def test_publisher_ror_never_writes_an_ambiguous_name(db, monkeypatch):
    """Two exact-name candidates are ambiguous and nothing is written."""
    pub = Publisher(name="Ambiguous Press 4200-0002")
    db.add(pub)
    await db.commit()
    monkeypatch.setattr(publisher_ror, "OpenAlexClient", lambda **kw: FakeOpenAlexClient())
    candidates = [_org("042000002", pub.name), _org("042000003", pub.name)]
    monkeypatch.setattr(
        publisher_ror,
        "RorClient",
        lambda **kw: FakeRorClient(search={pub.name: candidates}),
    )

    stats = await publisher_ror.harvest_publisher_ror(db)

    assert stats["ambiguous_skipped"] == 1
    await db.refresh(pub)
    assert pub.ror_id is None


@requires_db
async def test_publisher_ror_name_candidate_is_logged_not_written(db, monkeypatch):
    """One exact normalized-name hit is a review candidate: with no admin
    review flow, the row stays without a link."""
    pub = Publisher(name="Candidate Press 4200-0004")
    db.add(pub)
    await db.commit()
    monkeypatch.setattr(publisher_ror, "OpenAlexClient", lambda **kw: FakeOpenAlexClient())
    monkeypatch.setattr(
        publisher_ror,
        "RorClient",
        lambda **kw: FakeRorClient(search={pub.name: [_org("042000004", pub.name)]}),
    )

    stats = await publisher_ror.harvest_publisher_ror(db)

    assert stats["name_candidates"] == 1
    await db.refresh(pub)
    assert pub.ror_id is None


@requires_db
async def test_publisher_ror_rerun_is_idempotent(db, monkeypatch):
    """A matched publisher leaves the todo list, so the second run makes
    no ROR calls for it again."""
    pub = Publisher(name="Idempotent Press 4200-0005")
    db.add(pub)
    await db.flush()
    db.add(
        OpenalexPublisher(
            openalex_id="P42000005",
            display_name=pub.name,
            canonical_id="P42000005",
            canonical_name=pub.name,
        )
    )
    await db.commit()
    org = _org("042000005", pub.name)
    calls = []

    def ror_factory(**kw):
        calls.append(1)
        return FakeRorClient(by_id={("wikidata", "Q42000005"): [org]})

    monkeypatch.setattr(
        publisher_ror,
        "OpenAlexClient",
        lambda **kw: FakeOpenAlexClient(
            {
                "P42000005": {
                    "ids": {
                        "openalex": "https://openalex.org/P42000005",
                        "wikidata": "Q42000005",
                    }
                }
            }
        ),
    )
    monkeypatch.setattr(publisher_ror, "RorClient", ror_factory)

    first = await publisher_ror.harvest_publisher_ror(db)
    second = await publisher_ror.harvest_publisher_ror(db)

    assert first["external_id_matched"] == 1
    assert second["selected"] == 0
    assert len(calls) == 1


@requires_db
async def test_deals_register_carries_the_portal_count(client, db_engine):
    maker = async_sessionmaker(db_engine, expire_on_commit=False)
    async with maker() as session:
        home = Institution(name="University of Twente", code="ut-portal", active=True)
        session.add(home)
        await session.flush()
        deal = Deal(esac_id="portal_probe", status="current")
        session.add(deal)
        await session.flush()
        session.add(DealInstitution(deal_id=deal.id, institution_id=home.id))
        session.add(journal_factory(L))
        session.add(journal_factory(L2))
        # One row the Portal resolved, one row OpenAlex resolved, one row
        # still unresolved (two distinct ISSN-L, so journal_count is 2).
        session.add_all(
            [
                DealJournal(deal_id=deal.id, issn="2000-0101", issn_l=L, source="jct"),
                DealJournal(deal_id=deal.id, issn="2000-0102", issn_l=L2, source="jct"),
                DealJournal(
                    deal_id=deal.id,
                    issn="2000-0103",
                    issn_l=None,
                    source="jct",
                    needs_curation=True,
                ),
                IssnMap(issn="2000-0101", issn_l=L, source="issn_portal"),
                IssnMap(issn="2000-0102", issn_l=L2, source="openalex"),
            ]
        )
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as api:
        r = await api.get("/api/v1/ut-portal/deals")
    assert r.status_code == 200
    row = r.json()[0]
    assert row["journal_count"] == 2
    assert row["portal_journal_count"] == 1


@pytest.fixture(autouse=True)
async def _registry_cleanup(db_engine):
    """Remove this file's rows whether the test passed or failed; the
    harvests commit internally, so a rollback would not undo them."""
    yield
    maker = async_sessionmaker(db_engine, expire_on_commit=False)
    async with maker() as session:
        await session.execute(
            delete(DealJournal).where(
                DealJournal.issn.like("2000-%") | DealJournal.issn.in_([L, "1000-0009"])
            )
        )
        await session.execute(delete(Deal).where(Deal.esac_id.like("cur_2000-%")))
        await session.execute(delete(Deal).where(Deal.esac_id == "portal_probe"))
        await session.execute(delete(Institution).where(Institution.code == "ut-portal"))
        await session.execute(delete(IssnMap).where(IssnMap.issn.like("2000-%")))
        await session.execute(
            delete(IssnMap).where(IssnMap.issn_l.in_([L, "1000-0009", "1000-9999"]))
        )
        await session.execute(delete(Publisher).where(Publisher.name.like("%4200-000%")))
        await session.execute(
            delete(OpenalexPublisher).where(OpenalexPublisher.openalex_id.like("P420000%"))
        )
        await session.execute(
            delete(Journal).where(Journal.issn_l.in_([L, L2, "1000-0009", "1000-9999"]))
        )
        await session.commit()
