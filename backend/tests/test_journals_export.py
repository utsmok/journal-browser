"""Shortlist export: RIS and BibTeX records served for the saved-journal
set. The writers come from bibliofabric.export; the endpoint maps journal
rows to ExportVenue (ISSN-L first, publisher canonical over raw, DOAJ
homepage preferred) and skips requested ISSN-Ls with no row. Malformed or
over-cap ISSN-L lists answer 422 like the batch lookup."""

from conftest import journal_factory, requires_db

A = "1111-2222"
B = "3333-4444"


@requires_db
async def test_export_ris_and_bibtex(client, db, institution_factory):
    await institution_factory(code="ut")
    db.add_all(
        [
            journal_factory(
                A,
                publisher_name="Alpha Raw",
                publisher_canonical="Alpha Press",
                homepage_url="https://openalex.example/a",
                doaj_homepage_url="https://doaj.example/a",
                issns=[A, "1111-2223"],
            ),
            journal_factory(B),
        ]
    )
    await db.commit()

    r = await client.get(f"/api/v1/ut/journals/export?issn_l={A},{B},9999-9999&format=ris")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/x-research-info-systems")
    assert 'attachment; filename="shortlist.ris"' in r.headers["content-disposition"]
    # request order kept, unknown ISSN-L skipped, DOAJ homepage preferred
    assert r.text.index("Journal 1111-2222") < r.text.index("Journal 3333-4444")
    assert "9999-9999" not in r.text
    assert "https://doaj.example/a" in r.text
    assert "https://openalex.example/a" not in r.text

    r = await client.get(f"/api/v1/ut/journals/export?issn_l={A}&format=bibtex")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/x-bibtex")
    assert 'attachment; filename="shortlist.bib"' in r.headers["content-disposition"]
    assert "@periodical{" in r.text
    # canonical publisher wins over the raw name; ISSN-L written first
    assert "Alpha Press" in r.text
    assert "Alpha Raw" not in r.text
    assert "1111-2222 1111-2223" in r.text


@requires_db
async def test_export_rejects_bad_and_oversized_lists(client, db, institution_factory):
    await institution_factory(code="ut")
    await db.commit()
    r = await client.get("/api/v1/ut/journals/export?issn_l=nope&format=ris")
    assert r.status_code == 422
    over = ",".join(f"{i:04d}-{i:04d}" for i in range(101))
    r = await client.get(f"/api/v1/ut/journals/export?issn_l={over}&format=ris")
    assert r.status_code == 422


@requires_db
async def test_export_requires_known_format(client, db, institution_factory):
    await institution_factory(code="ut")
    await db.commit()
    r = await client.get(f"/api/v1/ut/journals/export?issn_l={A}&format=biblatex")
    assert r.status_code == 422
