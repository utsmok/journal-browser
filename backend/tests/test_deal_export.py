"""The unscoped national deals export (JSON + CSV mirror)."""

from conftest import requires_db
from journal_browser.models import Deal, DealInstitution, DealJournal, Publisher

STATUS = "current"


async def _seed_export_deals(db, institution_factory):
    inst_a = await institution_factory(code="uta")
    inst_b = await institution_factory(code="utb")
    pub = Publisher(name="Elsevier")
    db.add(pub)
    await db.flush()
    deal = Deal(
        publisher_id=pub.id,
        esac_id="esac-1",
        consortium="UNL",
        status=STATUS,
        start_year=2021,
        end_year=2026,
        duration_text="2021-2026",
        corresponding_authors_only=True,
        summary="NL deal",
        cap_text="500 per year",
        cap_numbers={"2026": 500},
        contract_url="https://example.org/contract.pdf",
        openaccess_nl_url="https://openaccess.nl/elsevier",
        jct_data_url="https://jct.example/esac-1",
        needs_curation=False,
    )
    db.add(deal)
    archive = Deal(publisher_id=pub.id, esac_id="esac-2", status="archive")
    db.add(archive)
    no_party = Deal(esac_id="esac-3", status=STATUS)
    db.add(no_party)
    await db.flush()
    for inst in (inst_a, inst_b):
        db.add(DealInstitution(deal_id=deal.id, institution_id=inst.id))
    db.add_all(
        [
            DealJournal(deal_id=deal.id, issn="1234-5678", source="jct"),
            DealJournal(deal_id=deal.id, issn="8765-4321", source="jct"),
            # Staff-excluded rows leave the coverage count.
            DealJournal(
                deal_id=deal.id,
                issn="0000-0001",
                source="jct",
                excluded=True,
            ),
        ]
    )
    # The client fixture runs its own session: the seed must be visible.
    await db.commit()
    return deal


@requires_db
async def test_deals_export_json_and_csv(db, client, institution_factory):
    await _seed_export_deals(db, institution_factory)

    r = await client.get("/api/v1/deals/export")
    assert r.status_code == 200
    rows = r.json()
    assert [row["esac_id"] for row in rows] == ["esac-1", "esac-3"]
    top = rows[0]
    assert top["publisher_name"] == "Elsevier"
    assert top["status"] == STATUS
    assert top["start_year"] == 2021 and top["end_year"] == 2026
    assert top["cap_numbers"] == {"2026": 500}
    assert top["needs_curation"] is False
    assert top["institutions"] == ["Test University 1", "Test University 2"]
    # The excluded row leaves the count: two covered journals.
    assert top["n_shared_journals"] == 2
    # A deal without a deal_institutions row exports with no institutions.
    assert rows[1]["institutions"] == []
    assert rows[1]["n_shared_journals"] == 0

    r_all = await client.get("/api/v1/deals/export", params={"status": "all"})
    assert {row["esac_id"] for row in r_all.json()} == {"esac-1", "esac-2", "esac-3"}

    r = await client.get("/api/v1/deals/export.csv")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "deals-nl.csv" in r.headers["content-disposition"]
    lines = r.text.strip().splitlines()
    assert lines[0].startswith("id,esac_id,publisher_name")
    assert len(lines) == 3  # header + the two current deals
    body = lines[1]
    assert "Elsevier" in body
    # Institution names stay one cell (the '; ' joins become ' | ').
    assert "Test University 1 | Test University 2" in body
    assert body.endswith(",2")
