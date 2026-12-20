"""re3data repository facts: matcher strictness and the harvest write path.

The client is a real bibliofabric Re3dataClient over a mock transport, so
the XML parsing and extra-field handling run for real; only the network is
canned.
"""

import httpx
from bibliofabric.re3data import (
    License,
    Re3dataClient,
    Re3dataSettings,
    Repository,
    RepositorySummary,
)
from sqlalchemy import func, select

from conftest import requires_db
from journal_browser.harvest import re3data_repositories as r3
from journal_browser.ingest import content_hash
from journal_browser.models import HarvestRun, JiscRepository, SourceRecord
from journal_browser.services import repo_links

DETAILS = {
    # Certified, one certificate, duplicate data licences (dedupe check).
    "r3d100011903": """<?xml version="1.0"?>
<r3d:re3data xmlns:r3d="http://www.re3data.org/schema/4-0">
 <r3d:repository>
  <r3d:identifiers><r3d:re3data>r3d100011903</r3d:re3data></r3d:identifiers>
  <r3d:repositoryName language="eng">RepOD</r3d:repositoryName>
  <r3d:repositoryUrl>https://repod.icm.edu.pl/</r3d:repositoryUrl>
  <r3d:certificate>
   <r3d:certificateName>CoreTrustSeal</r3d:certificateName>
   <r3d:certificateStartDate>2025-05-20</r3d:certificateStartDate>
   <r3d:certificateEndDate>2028-05-19</r3d:certificateEndDate>
   <r3d:certificateUrl>https://doi.org/10.34894/DM5KNA</r3d:certificateUrl>
  </r3d:certificate>
  <r3d:pidSystem>DOI</r3d:pidSystem>
  <r3d:dataLicense><r3d:dataLicenseName>CC0</r3d:dataLicenseName></r3d:dataLicense>
  <r3d:dataLicense><r3d:dataLicenseName>CC0</r3d:dataLicenseName></r3d:dataLicense>
  <r3d:entryDate>2015-01-30</r3d:entryDate>
  <r3d:lastUpdate>2025-05-20</r3d:lastUpdate>
 </r3d:repository>
</r3d:re3data>""",
    # Uncertified, two PID systems, mixed licences.
    "r3d100010468": """<?xml version="1.0"?>
<r3d:re3data xmlns:r3d="http://www.re3data.org/schema/4-0">
 <r3d:repository>
  <r3d:identifiers><r3d:re3data>r3d100010468</r3d:re3data></r3d:identifiers>
  <r3d:repositoryName language="eng">Zenodo</r3d:repositoryName>
  <r3d:repositoryUrl>https://zenodo.org/</r3d:repositoryUrl>
  <r3d:pidSystem>DOI</r3d:pidSystem>
  <r3d:pidSystem>Handle</r3d:pidSystem>
  <r3d:dataLicense><r3d:dataLicenseName>CC0</r3d:dataLicenseName></r3d:dataLicense>
  <r3d:dataLicense><r3d:dataLicenseName>BSD</r3d:dataLicenseName></r3d:dataLicense>
  <r3d:entryDate>2013-05-08</r3d:entryDate>
  <r3d:lastUpdate>2025-05-01</r3d:lastUpdate>
 </r3d:repository>
</r3d:re3data>""",
    # Same-named decoy record on a different host.
    "r3d100000099": """<?xml version="1.0"?>
<r3d:re3data xmlns:r3d="http://www.re3data.org/schema/4-0">
 <r3d:repository>
  <r3d:identifiers><r3d:re3data>r3d100000099</r3d:re3data></r3d:identifiers>
  <r3d:repositoryName language="eng">Zenodo</r3d:repositoryName>
  <r3d:repositoryUrl>https://zenodo-depot.example.org/</r3d:repositoryUrl>
  <r3d:entryDate>2014-01-01</r3d:entryDate>
  <r3d:lastUpdate>2024-01-01</r3d:lastUpdate>
 </r3d:repository>
</r3d:re3data>""",
}

LISTS = {
    "RepOD": """<list>
 <repository><id>r3d100011903</id><name>RepOD</name></repository>
</list>""",
    "Zenodo": """<list>
 <repository><id>r3d100010468</id><name>Zenodo</name></repository>
 <repository><id>r3d100000099</id><name>Zenodo</name></repository>
</list>""",
}


def _serve_details(calls: list[str]):
    """A re3data client over a canned transport; counts request paths."""

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/repositories"):
            query = request.url.params.get("query", "")
            return httpx.Response(200, content=LISTS.get(query, "<list></list>").encode())
        re3data_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, content=DETAILS[re3data_id].encode())

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    # Unpaced so the test makes its dozen requests in milliseconds.
    settings = Re3dataSettings(max_requests_per_second=None, max_concurrency=8)
    return Re3dataClient(settings=settings, http_client=http), http


def _summary(id: str, name: str) -> RepositorySummary:
    return RepositorySummary(id=id, name=name)


def test_host_helpers():
    assert (
        r3.normalize_name("RePEc: Research Papers in Economics") == "repecresearchpapersineconomics"
    )
    assert r3.url_host("https://WWW.Zenodo.org/OAI") == "zenodo.org"
    assert r3.url_host("not a url") is None
    assert r3.url_host(None) is None
    # A missing host never contradicts; different hosts do.
    assert r3.host_agrees(None, "https://zenodo.org/") is True
    assert r3.host_agrees("https://zenodo.org/", None) is True
    assert r3.host_agrees("https://zenodo.org/", "https://zenodo.org/oai") is True
    assert r3.host_agrees("https://zenodo.org/", "https://zenodo-depot.example/") is False


def test_name_candidates_reject_near_names():
    summaries = [_summary("r3d100010468", "Zenodo"), _summary("r3d100000099", "ZENODO!")]
    # Case and punctuation fold away: both are exact matches.
    found = r3.name_candidates("zenodo", summaries)
    assert [s.id for s in found] == ["r3d100010468", "r3d100000099"]
    # A longer name is a near-name, never a match.
    assert r3.name_candidates("Zenodo Test Copy", summaries) == []
    assert r3.name_candidates("ZenodoHub", summaries) == []


def test_certificates_accept_dict_and_list_extras():
    single = Repository(
        entry_date="2026-01-01",
        data_licenses=[License(license_name="CC0"), License(license_name="CC0")],
        pid_systems=["DOI"],
        certificate={"certificateName": "CoreTrustSeal", "certificateUrl": "https://cts.example/"},
    )
    assert r3.certificates_of(single) == [
        {
            "name": "CoreTrustSeal",
            "url": "https://cts.example/",
            "start_date": None,
            "end_date": None,
        }
    ]
    facts = r3.facts_of(single)
    assert facts["licenses"] == ["CC0"]  # deduplicated, order kept
    assert facts["pid_systems"] == ["DOI"]

    labelled = Repository(
        entry_date="2026-01-01",
        data_licenses=[
            License(
                license_name="CC", license_url="https://creativecommons.org/licenses/by-nc/4.0/"
            ),
            License(license_name="CC", license_url="https://creativecommons.org/"),
            License(
                license_name="CC0",
                license_url="https://creativecommons.org/publicdomain/zero/1.0/legalcode",
            ),
            License(license_name="other", license_url="https://opensource.org/license/MIT"),
            License(license_name="Copyrights", license_url="https://www.ou.nl/en/disclaimer"),
            License(license_name="CC", license_url="https://creativecommons.org/licenses/"),
        ],
    )
    # "Creative Commons" alone says less than the CC BY-NC 4.0 beside it.
    assert r3.facts_of(labelled)["licenses"] == ["CC BY-NC 4.0", "CC0", "MIT", "Copyright"]
    family_only = Repository(
        entry_date="2026-01-01",
        data_licenses=[License(license_name="CC", license_url="https://creativecommons.org/")],
    )
    assert r3.facts_of(family_only)["licenses"] == ["Creative Commons"]

    multiple = Repository(
        entry_date="2026-01-01",
        certificate=[
            {"certificateName": "CoreTrustSeal"},
            {"certificateName": "DINI", "certificateStartDate": "2020-01-01"},
        ],
    )
    assert [c["name"] for c in r3.certificates_of(multiple)] == ["CoreTrustSeal", "DINI"]

    assert r3.certificates_of(Repository(entry_date="2026-01-01")) == []


async def _add_oai_record(db, repo_id: int, re3data_id: str) -> None:
    run = HarvestRun(source="oai_pmh", entity_type="repository", config_fingerprint="t")
    db.add(run)
    await db.flush()
    payload = {
        "venue": {"links": [{"kind": "same", "pid": {"scheme": "re3data", "value": re3data_id}}]}
    }
    db.add(
        SourceRecord(
            source="oai_pmh",
            entity_type="repository",
            source_pk=str(repo_id),
            payload=payload,
            content_hash=content_hash(payload),
            harvest_run_id=run.id,
        )
    )


@requires_db
async def test_harvest_write_path_and_ttl(db, monkeypatch):
    rows = [
        JiscRepository(id=1, name="RepOD", url="https://repod.icm.edu.pl/"),
        JiscRepository(id=2, name="Zenodo Test Copy", url="https://copy.example/"),
        JiscRepository(id=3, name="Zenodo", url="https://zenodo.org/"),
        JiscRepository(id=4, name="Zenodo Alt Name", url="https://alt.example/"),
        JiscRepository(id=5, name="RepOD", url="https://other.example/"),
    ]
    db.add_all(rows)
    await db.commit()
    await _add_oai_record(db, 4, "r3d100010468")
    await db.commit()

    calls: list[str] = []
    client, http = _serve_details(calls)
    monkeypatch.setattr(r3, "_client", lambda: client)
    try:
        stats = await r3.harvest_re3data_repositories(db)
    finally:
        await http.aclose()
    assert stats["selected"] == 5
    assert stats["matched_oai"] == 1  # row 4, id straight from OAI Identify
    assert stats["matched_name"] == 2  # rows 1 and 3
    assert stats["no_match"] == 1  # row 2, near-name
    assert stats["host_mismatch"] == 1  # row 5, same name on another host
    assert stats["failed"] == 0

    by_id = {row.id: row for row in (await db.scalars(select(JiscRepository))).all()}
    certified = by_id[1]
    assert certified.re3data_id == "r3d100011903"
    assert certified.re3data_certificates == [
        {
            "name": "CoreTrustSeal",
            "url": "https://doi.org/10.34894/DM5KNA",
            "start_date": "2025-05-20",
            "end_date": "2028-05-19",
        }
    ]
    assert certified.re3data_pid_systems == ["DOI"]
    assert certified.re3data_licenses == ["CC0"]
    assert by_id[3].re3data_id == "r3d100010468"  # host picked the real Zenodo
    assert by_id[3].re3data_pid_systems == ["DOI", "Handle"]
    assert by_id[3].re3data_licenses == ["CC0", "BSD"]
    assert by_id[4].re3data_id == "r3d100010468"
    for unmatched in (2, 5):
        assert by_id[unmatched].re3data_id is None

    stored = {
        record.source_pk: record.payload
        for record in (
            await db.scalars(select(SourceRecord).where(SourceRecord.source == "re3data"))
        ).all()
    }
    assert set(stored) == {"1", "2", "3", "4", "5"}
    assert stored["4"]["match_method"] == "oai_identify"
    assert stored["1"]["match_method"] == "name"
    assert stored["2"] == {**stored["2"], "match_method": "none"}
    assert stored["1"]["repository"]["repository_name"]["name"] == "RepOD"

    # Within the TTL a second run asks nothing at all.
    calls.clear()
    client, http = _serve_details(calls)
    monkeypatch.setattr(r3, "_client", lambda: client)
    try:
        again = await r3.harvest_re3data_repositories(db)
    finally:
        await http.aclose()
    assert again["selected"] == 0 and again["skipped_recent"] == 5
    assert calls == []
    assert (
        await db.scalar(
            select(func.count()).select_from(SourceRecord).where(SourceRecord.source == "re3data")
        )
    ) == 5


@requires_db
async def test_failed_check_is_retried_next_run(db, monkeypatch):
    db.add(JiscRepository(id=1, name="RepOD", url="https://repod.icm.edu.pl/"))
    await db.commit()

    async def broken(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/repositories"):
            return httpx.Response(200, content=LISTS["RepOD"].encode())
        return httpx.Response(200, content=b"<not-re3data/>")

    http = httpx.AsyncClient(transport=httpx.MockTransport(broken))
    settings = Re3dataSettings(max_requests_per_second=None, max_concurrency=8)
    monkeypatch.setattr(r3, "_client", lambda: Re3dataClient(settings=settings, http_client=http))
    try:
        first = await r3.harvest_re3data_repositories(db)
    finally:
        await http.aclose()
    assert first["failed"] == 1

    calls: list[str] = []
    client, http = _serve_details(calls)
    monkeypatch.setattr(r3, "_client", lambda: client)
    try:
        again = await r3.harvest_re3data_repositories(db)
    finally:
        await http.aclose()
    assert again["skipped_recent"] == 0
    assert again["matched_name"] == 1
    repo = await db.get(JiscRepository, 1)
    assert repo is not None and repo.re3data_id == "r3d100011903"


@requires_db
async def test_repository_facts_serving(db):
    db.add_all(
        [
            JiscRepository(
                id=1,
                name="Zenodo",
                url="https://zenodo.org/",
                re3data_id="r3d100010468",
                re3data_certificates=[
                    {"name": "CoreTrustSeal", "url": "https://cts.example/"},
                    {"name": "other", "url": None},
                ],
                # re3data's "other" and "none" entries carry no fact and stay off the panel.
                re3data_pid_systems=["DOI", "none"],
                re3data_licenses=["CC0", "other"],
            ),
            # Matched canon row without a re3data twin.
            JiscRepository(id=2, name="RepOD", url="https://repod.icm.edu.pl/"),
        ]
    )
    await db.commit()
    links = await repo_links.repository_links(db, ["Zenodo", "RepOD", "Nowhere"])
    assert links == {
        "Zenodo": "https://zenodo.org/",
        "RepOD": "https://repod.icm.edu.pl/",
    }
    facts = await repo_links.repository_facts(db, ["Zenodo", "RepOD", "Nowhere"])
    assert facts == {
        "Zenodo": {
            "re3data_url": "https://www.re3data.org/repository/r3d100010468",
            "certificates": ["CoreTrustSeal"],
            "pid_systems": ["DOI"],
            "licenses": ["CC0"],
        }
    }
