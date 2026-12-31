"""Offline contract-text job (jobs/extract_contract_text.py): the sha gate
around download and conversion, error stamping, and the two serving
endpoints that expose the stored text."""

import hashlib
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import undefer

from conftest import requires_db
from journal_browser.harvest.contract_text import harvest_contract_text
from journal_browser.models import Deal, DealInstitution, HarvestRun, Institution, Publisher

A_PDF = b"%PDF-1.4 fake cambridge scan"
B_PDF = b"%PDF-1.4 fake springer agreement"
A_MD = "# Cambridge agreement\n\nFull **text** of the deal."


def _seeded_deal(db, publisher_id, **kw):
    deal = Deal(publisher_id=publisher_id, status="current", provenance=[], **kw)
    db.add(deal)
    return deal


async def _participates(db, deal, institution):
    db.add(DealInstitution(deal_id=deal.id, institution_id=institution.id))
    await db.flush()


@requires_db
async def test_new_deals_convert_and_store_all_columns(db):
    pub = Publisher(name="Elsevier")
    db.add(pub)
    await db.flush()
    _seeded_deal(db, pub.id, contract_url="https://example.com/a.pdf")
    await db.flush()

    stats = await harvest_contract_text(
        db,
        fetch=lambda url: _url_to_bytes(url),
        convert=lambda data: A_MD,
    )
    assert {k: stats[k] for k in ("scanned", "unchanged", "converted", "failed")} == {
        "scanned": 1,
        "unchanged": 0,
        "converted": 1,
        "failed": 0,
    }
    run = (
        await db.execute(select(HarvestRun).where(HarvestRun.source == "contract_text"))
    ).scalar_one()
    assert run.status == "completed"
    fresh = (await db.execute(select(Deal).options(undefer(Deal.contract_text)))).scalar_one()
    assert fresh.contract_text == A_MD
    assert fresh.contract_text_sha256 == hashlib.sha256(A_PDF).hexdigest()
    assert fresh.contract_text_at is not None
    assert fresh.contract_text_error is None


async def _url_to_bytes(url: str) -> bytes:
    if url.endswith("a.pdf"):
        return A_PDF
    return B_PDF


@requires_db
async def test_limit_bounds_the_run(db):
    pub = Publisher(name="Elsevier")
    db.add(pub)
    await db.flush()
    _seeded_deal(db, pub.id, contract_url="https://example.com/a.pdf")
    _seeded_deal(db, pub.id, contract_url="https://example.com/b.pdf")
    await db.flush()

    stats = await harvest_contract_text(db, limit=1, fetch=_url_to_bytes, convert=lambda data: A_MD)
    assert stats["scanned"] == 1
    assert stats["converted"] == 1


@requires_db
async def test_unchanged_pdf_skips_conversion(db):
    pub = Publisher(name="Elsevier")
    db.add(pub)
    await db.flush()
    converted_at = datetime(2026, 1, 1, tzinfo=UTC)
    deal = _seeded_deal(
        db,
        pub.id,
        contract_url="https://example.com/a.pdf",
        contract_text=A_MD,
        contract_text_sha256=hashlib.sha256(A_PDF).hexdigest(),
        contract_text_at=converted_at,
    )
    await db.flush()

    deal.contract_text_error = "ConnectionError: transient prior failure"
    await db.flush()

    def _fail(_data: bytes) -> str:
        raise AssertionError("converter must not run for an unchanged PDF")

    stats = await harvest_contract_text(db, fetch=_url_to_bytes, convert=_fail)
    assert {k: stats[k] for k in ("scanned", "unchanged", "converted", "failed")} == {
        "scanned": 1,
        "unchanged": 1,
        "converted": 0,
        "failed": 0,
    }
    await db.refresh(
        deal,
        attribute_names=[
            "contract_text",
            "contract_text_sha256",
            "contract_text_at",
            "contract_text_error",
        ],
    )
    assert deal.contract_text == A_MD
    assert deal.contract_text_at == converted_at
    assert deal.contract_text_error is None


@requires_db
async def test_changed_pdf_reconverts(db):
    pub = Publisher(name="Elsevier")
    db.add(pub)
    await db.flush()
    deal = _seeded_deal(
        db,
        pub.id,
        contract_url="https://example.com/b.pdf",
        contract_text="old text",
        contract_text_sha256=hashlib.sha256(b"old").hexdigest(),
        contract_text_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    await db.flush()

    stats = await harvest_contract_text(
        db, fetch=_url_to_bytes, convert=lambda data: "fresh markdown"
    )
    assert stats["converted"] == 1
    await db.refresh(
        deal,
        attribute_names=[
            "contract_text",
            "contract_text_sha256",
            "contract_text_at",
            "contract_text_error",
        ],
    )
    assert deal.contract_text == "fresh markdown"
    assert deal.contract_text_sha256 == hashlib.sha256(B_PDF).hexdigest()
    assert deal.contract_text_error is None


@requires_db
async def test_failed_conversion_leaves_old_text_and_sets_error(db):
    pub = Publisher(name="Elsevier")
    db.add(pub)
    await db.flush()
    old_sha = hashlib.sha256(b"old").hexdigest()
    deal = _seeded_deal(
        db,
        pub.id,
        contract_url="https://example.com/b.pdf",
        contract_text="old text",
        contract_text_sha256=old_sha,
        contract_text_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    await db.flush()

    def _boom(_data: bytes) -> str:
        raise ValueError("layout model exploded")

    stats = await harvest_contract_text(db, fetch=_url_to_bytes, convert=_boom)
    assert stats["failed"] == 1
    await db.refresh(
        deal,
        attribute_names=[
            "contract_text",
            "contract_text_sha256",
            "contract_text_at",
            "contract_text_error",
        ],
    )
    assert deal.contract_text == "old text"
    assert deal.contract_text_sha256 == old_sha
    assert "ValueError" in (deal.contract_text_error or "")

    # A later successful run clears the error.
    await harvest_contract_text(db, fetch=_url_to_bytes, convert=lambda data: "fresh markdown")
    await db.refresh(
        deal,
        attribute_names=[
            "contract_text",
            "contract_text_sha256",
            "contract_text_at",
            "contract_text_error",
        ],
    )
    assert deal.contract_text == "fresh markdown"
    assert deal.contract_text_error is None


@requires_db
async def test_fetch_failure_records_error_and_retries_next_run(db):
    pub = Publisher(name="Elsevier")
    db.add(pub)
    await db.flush()
    deal = _seeded_deal(db, pub.id, contract_url="https://example.com/a.pdf")
    await db.flush()

    async def _down(_url: str) -> bytes:
        raise ConnectionError("tunnel closed")

    stats = await harvest_contract_text(db, fetch=_down, convert=lambda data: A_MD)
    assert stats["failed"] == 1
    await db.refresh(
        deal,
        attribute_names=[
            "contract_text",
            "contract_text_sha256",
            "contract_text_at",
            "contract_text_error",
        ],
    )
    assert deal.contract_text is None
    assert "ConnectionError" in (deal.contract_text_error or "")

    stats = await harvest_contract_text(db, fetch=_url_to_bytes, convert=lambda data: A_MD)
    assert stats["converted"] == 1
    await db.refresh(
        deal,
        attribute_names=[
            "contract_text",
            "contract_text_sha256",
            "contract_text_at",
            "contract_text_error",
        ],
    )
    assert deal.contract_text == A_MD
    assert deal.contract_text_error is None


# ── Serving endpoints ───────────────────────────────────────────────────────


async def _seed_inst_with_text_deal(db, institution_factory, *, with_text: bool):
    inst = await institution_factory(code="ut")
    pub = Publisher(name="Elsevier")
    db.add(pub)
    await db.flush()
    deal = _seeded_deal(
        db,
        pub.id,
        contract_url="https://example.com/a.pdf",
        contract_text=A_MD if with_text else None,
        contract_text_at=datetime(2026, 12, 1, tzinfo=UTC) if with_text else None,
    )
    await db.flush()
    await _participates(db, deal, inst)
    # The client fixture runs its own session: the seed must be visible.
    await db.commit()
    return inst, deal


@pytest.mark.usefixtures("db_engine")
@requires_db
async def test_contract_text_endpoint_serves_blocks(db, client, institution_factory):
    _, deal = await _seed_inst_with_text_deal(db, institution_factory, with_text=True)

    r = await client.get("/api/v1/ut/deals")
    assert r.status_code == 200
    assert r.json()[0]["contract_text_at"] is not None

    r = await client.get(f"/api/v1/ut/deals/{deal.id}/contract-text")
    assert r.status_code == 200
    body = r.json()
    assert body["deal_id"] == deal.id
    assert body["contract_url"] == "https://example.com/a.pdf"
    assert body["publisher_name"] == "Elsevier"
    assert body["converted_at"] is not None
    assert [b["type"] for b in body["blocks"]] == ["heading", "paragraph"]
    assert body["blocks"][0]["key"] == "b000"


@requires_db
async def test_contract_text_endpoint_404s(db, client, institution_factory):
    _, deal = await _seed_inst_with_text_deal(db, institution_factory, with_text=False)
    # No text stored.
    assert (await client.get(f"/api/v1/ut/deals/{deal.id}/contract-text")).status_code == 404
    # Unknown deal.
    assert (await client.get("/api/v1/ut/deals/9999/contract-text")).status_code == 404
    # Text exists, but another institution (no participation row).
    other = await institution_factory(code="tue")
    assert (
        await client.get(f"/api/v1/{other.code}/deals/{deal.id}/contract-text")
    ).status_code == 404


@requires_db
async def test_contract_text_index_lists_only_text_deals(db, client, institution_factory):
    _, deal = await _seed_inst_with_text_deal(db, institution_factory, with_text=True)
    pub = Publisher(name="Springer")
    db.add(pub)
    await db.flush()
    bare = _seeded_deal(db, pub.id, contract_url="https://example.com/b.pdf")
    await db.flush()
    await _participates(db, bare, await _first_institution(db))

    r = await client.get("/api/v1/ut/deals/contract-text-index")
    assert r.status_code == 200
    rows = r.json()
    assert [row["deal_id"] for row in rows] == [deal.id]
    assert rows[0]["text"] == A_MD


async def _first_institution(db):
    return (await db.execute(select(Institution))).scalars().first()


def test_select_deal_defers_contract_text_column():
    """Default select(Deal) must omit deals.contract_text so public and admin
    read endpoints do not fetch and decompress large PostgreSQL TOAST blobs."""
    default_sql = str(select(Deal).compile(dialect=postgresql.dialect()))
    select_clause = default_sql.split(" FROM ", 1)[0]
    assert "deals.contract_text " not in select_clause
    assert "deals.contract_text," not in select_clause
    assert not select_clause.endswith("deals.contract_text")

    undeferred_sql = str(
        select(Deal).options(undefer(Deal.contract_text)).compile(dialect=postgresql.dialect())
    )
    undeferred_select_clause = undeferred_sql.split(" FROM ", 1)[0]
    assert "deals.contract_text" in undeferred_select_clause
