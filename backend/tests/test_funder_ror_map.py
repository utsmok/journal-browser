"""FundRef -> ROR funder map: dump parsing, canonical backfill, links.

build_funder_ror_map reads a local stand-in ROR dump (bare JSON, the form
harvest.ror.dump_records streams), so no test touches the network."""

import json

import pytest
from sqlalchemy import select

from conftest import requires_db
from journal_browser.harvest.funder_ror_map import (
    backfill_funder_rors,
    build_funder_ror_map,
    fundref_ids_of,
)
from journal_browser.models import FunderLink, FunderRorMap, JiscFunder, OpenalexFunder
from journal_browser.routers.journals import _funder_policy


def _org(ror: str, fundrefs: list[str], name: str = "Org") -> dict:
    return {
        "id": f"https://ror.org/{ror}",
        "names": [{"types": ["ror_display"], "value": name}],
        "external_ids": [{"type": "fundref", "all": fundrefs, "preferred": fundrefs[0]}]
        if fundrefs
        else [],
    }


def test_fundref_ids_of_prefers_and_dedupes():
    record = _org("04ad7pn51", ["100009795", "10.13039/100000002", "nope"], "NWO")
    assert fundref_ids_of(record) == ["100009795", "100000002"]
    assert fundref_ids_of(_org("0a", [])) == []


def _write_dump(path, records: list[dict]) -> None:
    path.write_text(json.dumps(records), encoding="utf-8")


@requires_db
async def test_build_funder_ror_map_backfills_and_links_via_ror(db, tmp_path):
    dump = tmp_path / "ror.json"
    _write_dump(dump, [_org("04ad7pn51", ["100009795"], "NWO"), _org("00a000000", [])])
    db.add_all(
        [
            JiscFunder(id=801, fundref="100009795", publications_policy={"a": 1}),
            # An OpenAlex twin known only by ROR.
            OpenalexFunder(openalex_id="F1", ror="04ad7pn51", fundref=None),
        ]
    )
    await db.commit()

    stats = await build_funder_ror_map(db, dump)
    assert stats["records"] == 2 and stats["mapped"] == 1
    assert stats["backfilled"]["jisc_funders"] == 1
    row = await db.get(FunderRorMap, "100009795")
    assert (row.ror, row.name) == ("04ad7pn51", "NWO")
    jisc = await db.get(JiscFunder, 801)
    assert jisc.ror == "04ad7pn51"  # backfilled through the map

    links = (
        (await db.execute(select(FunderLink).where(FunderLink.funder_id == 801))).scalars().all()
    )
    assert [(x.source, x.source_id, x.via) for x in links] == [("openalex", "F1", "ror")]

    # Rerun is idempotent and drops ids that left the dump.
    _write_dump(dump, [_org("00a000000", [])])
    stats = await build_funder_ror_map(db, dump)
    assert stats["mapped"] == 0
    assert (await db.execute(select(FunderRorMap))).scalars().all() == []
    # The stored ror column stays canonical: the backfill only fills NULLs.
    assert (await db.get(JiscFunder, 801)).ror == "04ad7pn51"


@requires_db
async def test_backfill_leaves_existing_ror_and_fundref_fallback_links(db):
    db.add_all(
        [
            JiscFunder(id=802, ror="0existing1", fundref="100009795"),
            JiscFunder(id=803, fundref="100000001"),
            OpenalexFunder(openalex_id="F2", ror=None, fundref="100000001"),
            FunderRorMap(fundref="100009795", ror="0mapped000"),
        ]
    )
    await db.commit()
    stats = await backfill_funder_rors(db)
    assert stats["jisc_funders"] == 0  # 802 keeps its own ror; 803 has no map row
    assert stats["openalex_funders"] == 0
    from journal_browser.harvest.funders import refresh_funder_links

    await refresh_funder_links(db)
    links = (await db.execute(select(FunderLink))).scalars().all()
    by_funder: dict[int, list[tuple[str, str, str]]] = {}
    for link in links:
        by_funder.setdefault(link.funder_id, []).append((link.source, link.source_id, link.via))
    # 802 links through its stored ror; 803 through fundref, which stays a
    # lookup alias when neither side has a ROR.
    assert ("openalex", "F2", "fundref") in by_funder.get(803, [])


@requires_db
async def test_funder_policy_accepts_jisc_id_fundref_and_ror(db):
    from fastapi import HTTPException

    db.add_all(
        [
            JiscFunder(id=804, fundref="100009795", ror=None, publications_policy={"p": "fundref"}),
            JiscFunder(id=805, ror="0zzz00000", publications_policy={"p": "ror"}),
        ]
    )
    await db.commit()
    assert await _funder_policy(db, None) is None
    assert await _funder_policy(db, "804") == {"p": "fundref"}
    assert await _funder_policy(db, "10.13039/100009795") == {"p": "fundref"}
    assert await _funder_policy(db, "100009795") == {"p": "fundref"}
    assert await _funder_policy(db, "https://ror.org/0zzz00000") == {"p": "ror"}
    with pytest.raises(HTTPException):
        await _funder_policy(db, "999999999")
