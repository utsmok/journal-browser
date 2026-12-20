"""DOAJ journal canon: the authoritative OA-model registry, via the CSV.

DOAJ publishes the full journal set as one CSV (the search API caps
pagination at 1,000 records). The file lands verbatim in the landing store,
then every row denormalizes onto journals by ISSN match (print/eISSN
against journals.issn_l and journals.issns). DOAJ's own APC declaration
becomes the gold/diamond canon, and its journal URL the canon homepage.
Each matched row also lands in source_records as a DOAJ journal record
(``doaj``/``journal``, keyed by ISSN-L) in the shape DOAJ's API serves,
so harvest/venue_fusion.py runs bibliocanon's own DOAJ adapter on it.

OA candidates that the CSV does not list stamp doaj_in_doaj=false, so NULL
means "never swept" and classification only trusts swept rows. A journal
the CSV no longer lists (DOAJ withdrew it or it ceased) loses its DOAJ
flag and DOAJ values the same way.

A full run downloads the CSV and matches every journal. A follow run
(harvest/follow.py) matches only the journals stamped since the last run
and reuses a CSV fetched in the last FOLLOW_CSV_MAX_AGE, so the bootstrap
can run it every few thousand journals while the sweep lands pages.
"""

import logging
import re
import time
from datetime import UTC, datetime
from itertools import zip_longest
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from bibliocanon.vocab import country_of
from bibliofabric.doaj import DoajClient, DoajSettings
from sqlalchemy import Table, bindparam, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession, store_raw_file
from ..models import Journal, RawFile
from .common import (
    HarvestDataError,
    _polite_user_agent,
    download_with_retry,
    issn_checksum_ok,
    normalize_issn,
    parse_csv_rows,
    require_headers,
    run_harvest,
)
from .denorm import refresh_apcs
from .follow import follow_batches, journals_write_lock, latest_seq, set_watermark, watermark

logger = logging.getLogger(__name__)

SOURCE = "doaj"
ENTITY_TYPE = "journal"
CSV_URL = "https://doaj.org/csv"
#: Watermark key (harvest/follow.py); the bootstrap step of the same name.
FOLLOW_STEP = "doaj"
#: Journals matched per transaction.
BATCH = 5_000
#: A follow run reuses a landed CSV fetched within this many seconds.
FOLLOW_CSV_MAX_AGE = 24 * 3600

_C = {
    "title": "Journal title",
    "homepage_url": "Journal URL",
    "pissn": "Journal ISSN (print version)",
    "eissn": "Journal EISSN (online version)",
    "publisher": "Publisher",
    "country": "Country of publisher",
    "apc": "APC",
    "apc_amount": "APC amount",
    "licenses": "Journal license",
    "languages": "Languages in which the journal accepts manuscripts",
    "persistence": "Preservation Services",
    "persistence_natlib": "Preservation Service: national library",
    "subjects": "Subjects",
    "keywords": "Keywords",
    "oa_start": "When did the journal start to publish all content using an open license?",
    "boai": "Does the journal comply to DOAJ's definition of open access?",
    "review": "Review process",
}

#: Principles of Transparency fields (COPE/DOAJ/OASPA/WAME v5.0) the CSV
#: carries; stored as one dict in journals.doaj_principles. The v5.0 AI
#: policy has no CSV column (checked against the live CSV header on
#: 2026-12-12); waiver policy, editorial board, plagiarism screening,
#: deposit policy and aims & scope do.
_PRINCIPLES_C = {
    "waiver_policy": "Journal waiver policy (for developing country authors etc)",
    "waiver_policy_url": "Waiver policy information URL",
    "editorial_board_url": "URL for the Editorial Board page",
    "plagiarism_policy": "Journal plagiarism screening policy",
    "deposit_policy": "Deposit policy directory",
    "deposit_policy_url": "URL for deposit policy",
    "aims_scope_url": "URL for journal's aims & scope",
    "record_url": "URL in DOAJ",
}

#: Columns of the stored DOAJ record that the journals row does not keep.
_PAYLOAD_C = {"id": "URL in DOAJ", "alternative_title": "Alternative title", "lcc": "LCC Codes"}

#: The DOAJ CSV joins the values of a multi-value cell with ", " (licenses,
#: languages, preservation services, keywords) or with " | " (subjects,
#: whose labels contain commas, e.g. "Geography. Anthropology. Recreation:
#: Environmental sciences"). Checked against the live CSV on 2026-11-30.
_COMMA_LIST = re.compile(r",")
_PIPE_LIST = re.compile(r"\|")


def _split_cell(raw: str | None, separator: re.Pattern[str] = _COMMA_LIST) -> list[str]:
    """Non-empty parts of one multi-value CSV cell, order kept."""
    return [part.strip() for part in separator.split(raw or "") if part.strip()]


def _single_cell(raw: str | None) -> list[str]:
    """One free-text value as a list. The national-library preservation
    cell names one service, and that name can contain a comma ("National
    Digital Preservation Program, China"), so it is never split."""
    value = (raw or "").strip()
    return [value] if value else []


def _medium_issns(row: dict[str, str]) -> dict[str, str]:
    """``pissn``/``eissn`` as DOAJ's API names them, checksum-valid only."""
    found: dict[str, str] = {}
    for key in ("pissn", "eissn"):
        value = normalize_issn(row.get(_C[key]))
        if value and issn_checksum_ok(value):
            found[key] = value
    return found


def journal_payload(row: dict[str, str], fields: dict[str, Any]) -> dict[str, Any]:
    """One CSV row as the DOAJ record its API serves (the ``bibjson``
    shape), the form bibliocanon's DOAJ adapter reads. The CSV names the
    publisher country where the API gives its ISO code, so the name is
    mapped to the code."""
    prices = []
    for amount in (row.get(_C["apc_amount"]) or "").split(";"):
        parts = amount.strip().split()
        if len(parts) == 2 and parts[0].replace(".", "", 1).isdigit():
            prices.append({"price": float(parts[0]), "currency": parts[1][:3].upper()})
    subjects = _split_cell(row.get(_C["subjects"]), _PIPE_LIST)
    codes = [code.strip() for code in (row.get(_PAYLOAD_C["lcc"]) or "").split("|")]
    return {
        "id": (row.get(_PAYLOAD_C["id"]) or "").rstrip("/").rsplit("/", 1)[-1] or None,
        "bibjson": {
            "title": (row.get(_C["title"]) or "").strip() or None,
            "alternative_title": (row.get(_PAYLOAD_C["alternative_title"]) or "").strip() or None,
            **_medium_issns(row),
            "publisher": {
                "name": (row.get(_C["publisher"]) or "").strip() or None,
                "country": country_of(row.get(_C["country"])),
            },
            "license": [{"type": value} for value in fields["licenses"] or []],
            "language": fields["languages"],
            "subject": [
                {"scheme": "LCC", "term": term, "code": code}
                for term, code in zip_longest(subjects, codes, fillvalue=None)
            ],
            "keywords": _split_cell(row.get(_C["keywords"])),
            "oa_start": fields["oa_start"],
            "boai": fields["boai"],
            "apc": {"has_apc": fields["has_apc"], "max": prices},
            "preservation": {"has_preservation": True, "service": fields["persistence"]}
            if fields["persistence"]
            else None,
            "editorial": {"review_process": _split_cell(row.get(_C["review"]))},
            "ref": {"journal": fields["homepage_url"]},
        },
        "admin": {"in_doaj": True},
    }


def journal_fields(row: dict[str, str]) -> dict[str, Any] | None:
    """Normalize one CSV row into journals column values; None without any
    checksum-valid ISSN (nothing to match on)."""
    issns = list(_medium_issns(row).values())
    if not issns:
        return None
    has_apc = (row.get(_C["apc"]) or "").strip().lower() == "yes"
    apc_max = apc_currency = None
    if has_apc:
        # "<amount> <CURRENCY>", occasionally several joined by ';'; the
        # first declaration is the display charge.
        parts = (row.get(_C["apc_amount"]) or "").split(";")[0].split()
        if len(parts) == 2 and parts[0].replace(".", "", 1).isdigit():
            apc_max, apc_currency = float(parts[0]), parts[1][:3].upper()
    # "2019" for most rows; a stray "2019-01-01" or "" parses to the year
    # or stays None.
    oa_start_raw = (row.get(_C["oa_start"]) or "").strip()
    oa_start = int(oa_start_raw[:4]) if oa_start_raw[:4].isdigit() else None
    boai_raw = (row.get(_C["boai"]) or "").strip().lower()
    boai = True if boai_raw == "yes" else False if boai_raw == "no" else None
    review = "; ".join(_split_cell(row.get(_C["review"]), _PIPE_LIST)) or None
    principles = {
        key: value.strip()
        for key, col in _PRINCIPLES_C.items()
        if (value := (row.get(col) or "").strip())
    }
    return {
        "homepage_url": (row.get(_C["homepage_url"]) or "").strip() or None,
        "has_apc": has_apc,
        "apc_max": apc_max,
        "apc_currency": apc_currency,
        "issns": issns,
        "licenses": _split_cell(row.get(_C["licenses"])) or None,
        "persistence": _split_cell(row.get(_C["persistence"]))
        + _single_cell(row.get(_C["persistence_natlib"])),
        "languages": _split_cell(row.get(_C["languages"])) or None,
        "subjects": _split_cell(row.get(_C["subjects"]), _PIPE_LIST)
        + _split_cell(row.get(_C["keywords"])),
        "oa_start": oa_start,
        "boai": boai,
        "review_process": review,
        "principles": principles or None,
    }


def issn_index(
    records: list[tuple[dict[str, Any], dict[str, Any]]],
) -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    """ISSN -> the first CSV record listing it (CSV order, as before)."""
    index: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for record in records:
        for issn in record[0]["issns"]:
            index.setdefault(issn, record)
    return index


async def _apply_batch(
    session: AsyncSession,
    index: dict[str, tuple[dict[str, Any], dict[str, Any]]],
    journals: list[Any],
    ingest: IngestSession | None = None,
) -> tuple[int, int, int]:
    """Denormalize the CSV onto one batch of journals (rows with issn_l,
    issns, is_oa, is_in_doaj, doaj_in_doaj and the doaj_* value columns).
    Returns (matched, stamped, changed): a journal matches via its issn_l
    or any variant ISSN; an unmatched OA candidate never swept before, or
    an unmatched journal still flagged as listed, is stamped as not listed.
    A matched journal is rewritten, and
    doaj_harvested_at re-stamped, only when a doaj value differs from the
    stored row — an unchanged CSV produces zero row versions, and
    venue-fusion (which re-fuses rows whose doaj_harvested_at or
    harvested_at moved) keeps skipping unchanged journals. With ``ingest``,
    every matched journal's DOAJ record also lands in source_records
    (``journal_payload``), and a journal whose stored record is new is
    re-stamped like one with a changed column."""
    matched: dict[str, tuple[Any, dict[str, Any], dict[str, Any]]] = {}
    not_listed: list[str] = []
    delisted: list[str] = []
    for row in journals:
        record = next((index[i] for i in (row.issn_l, *(row.issns or ())) if i in index), None)
        if record is not None:
            matched[row.issn_l] = (row, *record)
        elif row.doaj_in_doaj is True:
            delisted.append(row.issn_l)
        elif row.doaj_in_doaj is None and (row.is_oa or row.is_in_doaj):
            not_listed.append(row.issn_l)
    if not matched and not not_listed and not delisted:
        return 0, 0, 0
    now = datetime.now(UTC)

    def _value(fields: dict[str, Any], key: str) -> Any:
        # persistence and subjects pass through `or None` in the params.
        return fields[key] or None if key in ("persistence", "subjects") else fields[key]

    params = [
        {
            "b_issn_l": issn_l,
            "b_has_apc": f["has_apc"],
            "b_apc_max": f["apc_max"],
            "b_apc_currency": f["apc_currency"],
            "b_homepage": f["homepage_url"],
            "b_licenses": f["licenses"],
            "b_persistence": f["persistence"] or None,
            "b_languages": f["languages"],
            "b_subjects": f["subjects"] or None,
            "b_oa_start": f["oa_start"],
            "b_boai": f["boai"],
            "b_review": f["review_process"],
            "b_principles": f["principles"],
            "b_now": now,
        }
        for issn_l, (row, f, _payload) in sorted(matched.items())
        # Change guard: skip rows whose stored doaj columns already hold
        # exactly these values (including doaj_in_doaj=True).
        if row.doaj_in_doaj is not True
        or any(getattr(row, col) != _value(f, key) for col, key in _APPLY_COLUMNS.items())
    ]
    table = cast(Table, Journal.__table__)
    await journals_write_lock(session)
    if params:
        await session.execute(
            table.update()
            .where(table.c.issn_l == bindparam("b_issn_l"))
            .values(
                doaj_in_doaj=True,
                doaj_has_apc=bindparam("b_has_apc"),
                doaj_apc_max=bindparam("b_apc_max"),
                doaj_apc_currency=bindparam("b_apc_currency"),
                doaj_homepage_url=bindparam("b_homepage"),
                doaj_licenses=bindparam("b_licenses"),
                doaj_persistence=bindparam("b_persistence"),
                doaj_languages=bindparam("b_languages"),
                doaj_subjects=bindparam("b_subjects"),
                doaj_oa_start=bindparam("b_oa_start"),
                doaj_boai=bindparam("b_boai"),
                doaj_review_process=bindparam("b_review"),
                doaj_principles=bindparam("b_principles"),
                doaj_harvested_at=bindparam("b_now"),
            ),
            params,
        )
    if ingest is not None and matched:
        # The stored record feeds venue fusion (harvest/venue_fusion.py):
        # a new payload version re-stamps its journal like a changed
        # column, so the next fusion pass takes it up.
        stored = []
        for issn_l, (_row, _f, payload) in sorted(matched.items()):
            kind, _hash = await ingest.ingest_record(issn_l, payload)
            if kind == "new" and not any(p["b_issn_l"] == issn_l for p in params):
                stored.append(issn_l)
        if stored:
            await session.execute(
                table.update().where(table.c.issn_l.in_(stored)).values(doaj_harvested_at=now)
            )
    if not_listed:
        await session.execute(
            table.update()
            .where(table.c.issn_l.in_(sorted(not_listed)), table.c.doaj_in_doaj.is_(None))
            .values(doaj_in_doaj=False)
        )
    if delisted:
        # The doaj_harvested_at stamp makes venue fusion re-fuse the
        # journal without its DOAJ side.
        await session.execute(
            table.update()
            .where(table.c.issn_l.in_(sorted(delisted)))
            .values(
                doaj_in_doaj=False,
                doaj_harvested_at=now,
                **dict.fromkeys(_APPLY_COLUMNS),
            )
        )
    if matched or delisted:
        # doaj_apc_max feeds the list price columns; refreshing only this
        # batch keeps the journals write lock short beside the sweep.
        await refresh_apcs(session, sorted([*matched, *delisted]))
    return len(matched), len(not_listed) + len(delisted), len(params) + len(delisted)


#: journals.doaj_* column -> journal_fields key: the values one matched
#: row writes and the change guard compares before writing.
_APPLY_COLUMNS = {
    "doaj_has_apc": "has_apc",
    "doaj_apc_max": "apc_max",
    "doaj_apc_currency": "apc_currency",
    "doaj_homepage_url": "homepage_url",
    "doaj_licenses": "licenses",
    "doaj_persistence": "persistence",
    "doaj_languages": "languages",
    "doaj_subjects": "subjects",
    "doaj_oa_start": "oa_start",
    "doaj_boai": "boai",
    "doaj_review_process": "review_process",
    "doaj_principles": "principles",
}


_BATCH_COLUMNS = (
    Journal.issn_l,
    Journal.issns,
    Journal.is_oa,
    Journal.is_in_doaj,
    Journal.doaj_in_doaj,
    *(getattr(Journal, col) for col in _APPLY_COLUMNS),
)


def _doaj_client() -> DoajClient:
    """The bibliofabric DOAJ client for the CSV download. Tests swap this
    factory to inject a client with a mocked transport."""
    return DoajClient(
        DoajSettings(
            timeout=120.0,
            # bibliofabric counts retries after the first attempt; the
            # one-shot fetch this replaces made three attempts in total.
            max_retries=2,
            max_retry_wait=30.0,
            # The CSV route redirects to a file on Amazon S3.
            follow_redirects=True,
            user_agent=_polite_user_agent(),
        )
    )


async def _download_csv(session: AsyncSession, ingest: IngestSession) -> bytes:
    """Fetch the DOAJ journal CSV through the library and land it verbatim:
    same source, entity type and source pk (`doaj`/`journal`/`journals`)
    and the same content-addressed file `_recent_landed_csv` reuses."""
    landing = Path(get_settings().landing_dir) / "downloads"
    landing.mkdir(parents=True, exist_ok=True)
    tmp = landing / f"doaj-{uuid4().hex}.csv"
    try:
        async with _doaj_client() as client:
            await download_with_retry(
                lambda: client.journals.download_csv(tmp),
                tmp,
                retries=3,
                label="doaj/csv",
            )
        data = tmp.read_bytes()
    finally:
        tmp.unlink(missing_ok=True)
    await store_raw_file(
        session,
        SOURCE,
        ENTITY_TYPE,
        CSV_URL,
        data,
        ".csv",
        source_pk="journals",
        harvest_run_id=ingest.run_id,
    )
    return data


async def _recent_landed_csv(session: AsyncSession) -> bytes | None:
    """The newest landed DOAJ CSV when it was fetched within
    FOLLOW_CSV_MAX_AGE (store_raw_file touches a re-fetched file)."""
    paths = (
        await session.execute(
            select(RawFile.path).where(RawFile.source == SOURCE, RawFile.entity_type == ENTITY_TYPE)
        )
    ).scalars()
    files = [p for p in map(Path, paths) if p.exists()]
    if not files:
        return None
    newest = max(files, key=lambda p: p.stat().st_mtime)
    if time.time() - newest.stat().st_mtime > FOLLOW_CSV_MAX_AGE:
        return None
    return newest.read_bytes()


async def harvest_doaj(
    session: AsyncSession, follow: bool = False, upto: int | None = None
) -> dict[str, Any]:
    """Denormalize the DOAJ journal CSV onto journals: every journal, or
    with follow=True only those stamped since the last run (up to `upto`)."""

    async def body(ingest) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        data = await _recent_landed_csv(session) if follow else None
        reused = data is not None
        if data is None:
            data = await _download_csv(session, ingest)
        rows = parse_csv_rows(data)
        require_headers(rows, set(_C.values()), "doaj journals")
        records = [(f, journal_payload(row, f)) for row in rows if (f := journal_fields(row))]
        if not records:
            raise HarvestDataError("DOAJ CSV parsed to zero ISSN-bearing rows")
        index = issn_index(records)
        matched = stamped = changed = 0
        if follow:
            async for batch in follow_batches(session, FOLLOW_STEP, _BATCH_COLUMNS, BATCH, upto):
                m, s, c = await _apply_batch(session, index, batch, ingest)
                matched, stamped, changed = matched + m, stamped + s, changed + c
                await ingest.commit()
        else:
            newest = await latest_seq(session)
            after = ""
            while True:
                batch = (
                    await session.execute(
                        select(*_BATCH_COLUMNS)
                        .where(Journal.issn_l > after)
                        .order_by(Journal.issn_l)
                        .limit(BATCH)
                    )
                ).all()
                if not batch:
                    break
                m, s, c = await _apply_batch(session, index, list(batch), ingest)
                matched, stamped, changed = matched + m, stamped + s, changed + c
                await ingest.commit()
                after = batch[-1].issn_l
            if newest > await watermark(session, FOLLOW_STEP):
                await set_watermark(session, FOLLOW_STEP, newest)
        return {
            "rows": len(rows),
            "issn_rows": len(records),
            "journals_matched": matched,
            "journals_changed": changed,
            "stamped_not_listed": stamped,
            "csv_reused": reused,
        }

    filter_set = "follow" if follow else "all"
    stats = await run_harvest(SOURCE, ENTITY_TYPE, filter_set, {"csv": CSV_URL}, body, session)
    await session.commit()
    return stats
