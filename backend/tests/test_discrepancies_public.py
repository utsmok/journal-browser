"""The public discrepancies page data (routers/discrepancies_public.py):
only verified rows list, the summary counts the withheld rows, and
corrections render read-only text for confirmed rows. Plus the /dumps
file serving (routers/dumps_public.py): the latest dump's listing, file
content types, the noindex header on every response, and the traversal
guard."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from jobs.verify_discrepancies import main

from conftest import requires_db
from journal_browser.config import get_settings
from journal_browser.models import HomepageCheck
from journal_browser.schemas import DiscrepancyVerificationOut
from journal_browser.services.discrepancy_verification import verification_path
from test_verify_discrepancies import _seed_verified_journal

NOW = datetime(2026, 12, 20, tzinfo=UTC)


def _write_artifact(rows: list[dict]) -> None:
    """A hand-written re-check artifact, so endpoint tests need no fusion
    fixtures; row dicts are VerifiedDiscrepancyOut-shaped."""
    summary = {
        "generated_at": NOW.isoformat(),
        "rows_total": len(rows),
        "confirmed": sum(r["verification"]["status"] == "confirmed" for r in rows),
        "confirmed_absent": sum(r["verification"]["status"] == "confirmed_absent" for r in rows),
        "mismatched": sum(r["verification"]["status"] == "mismatched" for r in rows),
        "payload_missing": sum(r["verification"]["status"] == "payload_missing" for r in rows),
    }
    artifact = DiscrepancyVerificationOut.model_validate({"summary": summary, "rows": rows})
    path = verification_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(artifact.model_dump_json())


def _row(issn_l: str, field: str, level: str, status: str, **verification) -> dict:
    return {
        "issn_l": issn_l,
        "title": f"Journal {issn_l}",
        "openalex_id": "S123456789",
        "field": field,
        "level": level,
        "chosen": ["doaj"],
        "values": {"doaj": True, "openalex": False},
        "dissent": ["openalex"],
        "verification": {"status": status, **verification},
    }


@pytest.fixture(autouse=True)
def _clean_verification_artifacts():
    verification_path().parent.mkdir(parents=True, exist_ok=True)
    for path in verification_path().parent.glob("*"):
        path.unlink()
    yield


@requires_db
async def test_public_page_lists_verified_rows_only(client):
    """The confirmed in_doaj row lists; the mismatched and payload-missing
    ones stay off the page, and the summary says how many are withheld."""
    _write_artifact(
        [
            _row("1234-5679", "in_doaj", "conflict", "confirmed"),
            _row(
                "2345-6781",
                "in_doaj",
                "conflict",
                "mismatched",
                reasons=["openalex's payload now yields a different value"],
            ),
            _row("3456-7892", "in_doaj", "conflict", "payload_missing", missing=["doaj"]),
            _row("4567-8903", "apc", "minor", "confirmed"),
            _row(
                "5678-9012",
                "in_doaj",
                "conflict",
                "confirmed_absent",
                evidence="Checked against the DOAJ journal list of 2026-11-19, which lists "
                "this journal with the kept value. The full DOAJ record is not stored.",
                missing=["doaj"],
            ),
        ]
    )
    page = (await client.get("/api/v1/public/discrepancies")).json()
    assert page["total"] == 2
    assert [(item["issn_l"], item["field"]) for item in page["items"]] == [
        ("1234-5679", "in_doaj"),
        ("5678-9012", "in_doaj"),
    ]
    assert "DOAJ journal list" in page["items"][1]["evidence"]
    assert page["summary"]["mismatched"] == 1
    assert page["summary"]["payload_missing"] == 1
    assert page["groups"] == [
        {"source": "openalex", "field": "in_doaj", "level": "conflict", "count": 2}
    ]

    # Minors hide behind include_minor, like on the admin listing.
    assert (await client.get("/api/v1/public/discrepancies?include_minor=true")).json()[
        "total"
    ] == 3
    filtered = (
        await client.get("/api/v1/public/discrepancies?include_minor=true&field=apc")
    ).json()
    assert filtered["total"] == 1 and filtered["items"][0]["level"] == "minor"
    assert (await client.get("/api/v1/public/discrepancies?source=doaj")).json()["total"] == 0


@requires_db
async def test_public_rows_carry_the_current_correction_channels(client):
    """The re-check artifact stores no channels; the page adds bibliocanon's
    current ones, so a JUFO dissent links to the JUFO change proposal."""
    row = _row("1234-5679", "homepage", "conflict", "confirmed")
    row["values"] = {"doaj": "https://journal.example/", "jufo": "https://old.example/"}
    row["dissent"] = ["jufo"]
    _write_artifact([row])
    [item] = (await client.get("/api/v1/public/discrepancies")).json()["items"]
    assert list(item["fix_at"]) == ["jufo"]
    assert "propose-a-change" in item["fix_at"]["jufo"]["url"]


@requires_db
async def test_public_homepage_rows_say_which_link_is_broken(client, db):
    """A homepage row names the dissenting link the last check found dead."""
    row = _row("1234-5679", "homepage", "conflict", "confirmed")
    row["values"] = {"doaj": "https://journal.example/", "jufo": "https://old.example/"}
    row["dissent"] = ["jufo"]
    _write_artifact([row])
    checked = datetime(2026, 12, 20, tzinfo=UTC)
    db.add(HomepageCheck(url="https://old.example/", status=404, checked_at=checked))
    db.add(HomepageCheck(url="https://journal.example/", status=200, checked_at=checked))
    await db.commit()
    [item] = (await client.get("/api/v1/public/discrepancies")).json()["items"]
    assert item["links"] == {
        "jufo": {
            "state": "dead",
            "status": 404,
            "moved_to": None,
            "checked_at": "2026-12-20T00:00:00Z",
        }
    }


@requires_db
async def test_data_issues_count_each_kind_per_source(client, db):
    """The register feed counts verified conflict rows per field, source,
    and kind: a rejected value, a dead homepage, or a plain difference.
    Unverified and minor rows stay out."""
    rejected = _row("1234-5679", "country", "conflict", "confirmed")
    rejected.update(
        values={"openalex": "AR", "issn": "II"},
        chosen=["openalex"],
        dissent=["issn"],
        rejected={"issn": "II is not an ISO 3166-1 country code."},
    )
    dead = _row("2345-6781", "homepage", "conflict", "confirmed")
    dead.update(values={"doaj": "https://journal.example/", "jufo": "https://old.example/"})
    dead["dissent"] = ["jufo"]
    _write_artifact(
        [
            rejected,
            dead,
            _row("3456-7892", "in_doaj", "conflict", "confirmed"),
            _row("4567-8903", "in_doaj", "conflict", "mismatched"),
            _row("5678-9012", "in_doaj", "minor", "confirmed"),
        ]
    )
    db.add(HomepageCheck(url="https://old.example/", status=404, checked_at=NOW))
    await db.commit()
    body = (await client.get("/api/v1/public/data-issues")).json()
    journal = {i["id"]: i for i in body["issues"] if i["entity"] == "journal"}
    assert {key: issue["count"] for key, issue in journal.items()} == {
        "journal-country-issn-rejected": 1,
        "journal-homepage-jufo-dead": 1,
        "journal-in_doaj-openalex-differs": 1,
    }
    [example] = journal["journal-country-issn-rejected"]["examples"]
    assert (example["key"], example["value"], example["kept"]) == (
        "1234-5679",
        "II",
        {"openalex": "AR"},
    )
    assert example["note"] == "II is not an ISO 3166-1 country code."


async def test_public_page_answers_404_before_the_first_verification(client):
    assert (await client.get("/api/v1/public/discrepancies")).status_code == 404
    assert (
        await client.get("/api/v1/public/discrepancies/1234-5679/in_doaj/corrections")
    ).status_code == 404


@requires_db
async def test_public_corrections_render_only_for_verified_rows(client, db):
    """The read-only report text for a confirmed row; once the re-check
    no longer confirms a row, the same URL answers 404."""
    await _seed_verified_journal(db, "1234-5679", "S123456789")
    assert await main([]) == 0

    ok = await client.get("/api/v1/public/discrepancies/1234-5679/in_doaj/corrections")
    assert ok.status_code == 200
    drafts = ok.json()["drafts"]
    assert list(drafts) == ["openalex"]
    assert "Where: https://openalex.org/S123456789" in drafts["openalex"]
    # A field without a listed disagreement, and an unknown journal, stay 404.
    assert (
        await client.get("/api/v1/public/discrepancies/1234-5679/apc/corrections")
    ).status_code == 404
    assert (
        await client.get("/api/v1/public/discrepancies/9999-999X/in_doaj/corrections")
    ).status_code == 404


# ── /dumps ────────────────────────────────────────────────────────────────

DUMP_DATE = "2026-12-19"


@pytest.fixture
def dump_tree() -> Path:
    root = Path(get_settings().landing_dir) / "dumps"
    day = root / DUMP_DATE
    day.mkdir(parents=True, exist_ok=True)
    (day / "manifest.json").write_text(f'{{"dump_date": "{DUMP_DATE}"}}\n')
    (day / "LICENSE").write_text("CC BY-SA 4.0\n")
    (day / "journals.parquet").write_bytes(b"PAR1-fake")
    (day / f"OpenJournalBrowser_NL_AllJournals_{DUMP_DATE}.txt").write_text("kbart\n")
    older = root / "2026-12-01"
    older.mkdir(parents=True, exist_ok=True)
    (older / "manifest.json").write_text('{"dump_date": "2026-12-01"}\n')
    return root


async def test_dump_listing_names_the_latest_files(client, dump_tree):
    res = await client.get("/api/v1/dumps")
    assert res.status_code == 200
    assert res.headers["x-robots-tag"] == "noindex, nofollow"
    assert res.headers["content-type"].startswith("text/html")
    body = res.text
    assert DUMP_DATE in body
    assert "manifest.json" in body and "journals.parquet" in body
    # Earlier dumps stay off the listing but fetchable by path.
    assert "2026-12-01" not in body
    old = await client.get("/api/v1/dumps/2026-12-01/manifest.json")
    assert old.status_code == 200


async def test_dump_files_carry_content_types_and_noindex(client, dump_tree):
    manifest = await client.get(f"/api/v1/dumps/{DUMP_DATE}/manifest.json")
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/json")
    assert manifest.headers["x-robots-tag"] == "noindex, nofollow"
    parquet = await client.get(f"/api/v1/dumps/{DUMP_DATE}/journals.parquet")
    assert parquet.headers["content-type"] == "application/vnd.apache.parquet"
    license = await client.get(f"/api/v1/dumps/{DUMP_DATE}/LICENSE")
    assert license.headers["content-type"].startswith("text/plain")
    kbart = await client.get(
        f"/api/v1/dumps/{DUMP_DATE}/OpenJournalBrowser_NL_AllJournals_{DUMP_DATE}.txt"
    )
    assert kbart.headers["content-type"].startswith("text/tab-separated-values")


async def test_dump_traversal_and_bad_paths_are_rejected(client, dump_tree):
    escapes = [
        f"/api/v1/dumps/{DUMP_DATE}/..%2F..%2F.env",
        f"/api/v1/dumps/{DUMP_DATE}/%2e%2e%2fmanifest.json",
        f"/api/v1/dumps/{DUMP_DATE}/..%5Csecret.txt",
        f"/api/v1/dumps/{DUMP_DATE}/sub%2Fmanifest.json",
        "/api/v1/dumps/not-a-date/manifest.json",
        f"/api/v1/dumps/{DUMP_DATE}/missing.json",
        f"/api/v1/dumps/{DUMP_DATE}/.hidden",
    ]
    for path in escapes:
        res = await client.get(path)
        assert res.status_code == 404, path
