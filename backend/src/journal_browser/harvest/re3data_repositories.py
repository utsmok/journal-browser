"""re3data facts for jisc_repositories.

re3data (re3data.org, schema 4.0 API) describes research data repositories:
certificates (CoreTrustSeal and friends), PID systems, and data licences.
The green-OA panel names repositories from the Jisc policy answers; when a
named repository also exists in re3data, the panel shows those facts next
to its link.

Matching is strict: a missed match only loses the facts, a false match
would show wrong ones.

1. Exact id first. The OAI-PMH Identify pass (harvest/oai_repositories.py)
   stores each repository's Identify answer in ``source_records``; when its
   description names a re3data id (venue link scheme ``re3data``), that id
   is the match and no search runs.
2. Name search as candidate only. Otherwise the job searches re3data by
   the jisc name and keeps summaries whose name equals the jisc name after
   normalization (case, punctuation, whitespace folded). No candidate: no
   match. One candidate: accepted unless the detail record's
   repository_url host contradicts the jisc url host (when both exist).
   Several candidates: accepted only when exactly one of them sits on the
   jisc url host.

Per checked repository the job stores the full re3data record in
``source_records`` (source ``re3data``, entity ``repository``, key =
jisc_repositories.id, with ``fetched_at`` so identical answers still count
as fresh versions for the TTL) and writes ``re3data_id``,
``re3data_certificates``, ``re3data_pid_systems``, and ``re3data_licenses``
on the row. Rows checked within ``RE3DATA_TTL_DAYS`` are skipped, so a
finished corpus makes no calls.
"""

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from bibliofabric.re3data import Re3dataClient, RepositorySummary
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import JiscRepository, SourceRecord
from .common import run_harvest

logger = logging.getLogger(__name__)

SOURCE = "re3data"
SOURCE_OAI = "oai_pmh"
ENTITY_TYPE = "repository"
RE3DATA_TTL_DAYS = 90
CHUNK = 25
#: Cap on detail fetches when a name search returns several exact matches.
MAX_CANDIDATES = 5


def _client() -> Re3dataClient:
    """The re3data client; module-level so tests can inject a transport."""
    return Re3dataClient(mailto=get_settings().contact_email or None)


def normalize_name(name: str) -> str:
    """Normalized-equality key: casefold, non-alphanumerics dropped."""
    return re.sub(r"[^a-z0-9]+", "", name.casefold())


def url_host(url: str | None) -> str | None:
    """Lowercased host of ``url`` without a leading ``www.``; None when the
    url carries no parseable host."""
    if not url:
        return None
    try:
        host = urlparse(url).hostname
    except ValueError:
        return None
    if not host:
        return None
    return host.lower().rstrip(".").removeprefix("www.")


def host_agrees(jisc_url: str | None, re3data_url: str | None) -> bool:
    """False only when both hosts are known and differ; a missing host
    never contradicts."""
    a, b = url_host(jisc_url), url_host(re3data_url)
    return a is None or b is None or a == b


def name_candidates(name: str, summaries: list[RepositorySummary]) -> list[RepositorySummary]:
    """Summaries whose name equals ``name`` after normalization."""
    wanted = normalize_name(name)
    return [s for s in summaries if s.name and normalize_name(s.name) == wanted]


def certificates_of(repo: Any) -> list[dict[str, str | None]]:
    """The ``certificate`` blocks of a re3data record.

    The typed ``Repository`` model has no certificate field (schema 4.0
    keeps the element; bibliofabric carries it through ``extra="allow"``),
    so the raw extra travels as one dict or a list of dicts.
    """
    raw = (repo.model_extra or {}).get("certificate")
    items = raw if isinstance(raw, list) else [raw] if raw else []
    out: list[dict[str, str | None]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = item.get("certificateName")
        if not name:
            continue
        out.append(
            {
                "name": name,
                "url": item.get("certificateUrl"),
                "start_date": item.get("certificateStartDate"),
                "end_date": item.get("certificateEndDate"),
            }
        )
    return out


_CC_LICENSE = re.compile(r"creativecommons\.org/licenses/([a-z-]+)/(\d\.\d)")
_URL_LABELS = (
    (re.compile(r"creativecommons\.org/.*(publicdomain/zero|/cc0)"), "CC0"),
    (re.compile(r"opendatacommons\.org/licenses/odbl"), "ODbL"),
    (re.compile(r"opendatacommons\.org/licenses/by"), "ODC-By"),
    (re.compile(r"opendatacommons\.org/licenses/pddl"), "PDDL"),
    (re.compile(r"rightsstatements\.org/.*/InC/"), "Copyright"),
    (re.compile(r"(opensource\.org/licenses?/mit|spdx\.org/licenses/MIT)", re.IGNORECASE), "MIT"),
    (re.compile(r"gnu\.org/licenses/lgpl-3"), "LGPL 3.0"),
    (re.compile(r"gnu\.org/licenses/gpl-3"), "GPL 3.0"),
    (re.compile(r"apache\.org/licenses/LICENSE-2\.0"), "Apache 2.0"),
    (re.compile(r"BSD-3-Clause"), "BSD 3-Clause"),
    (re.compile(r"open-government-licence/version/3"), "OGL 3.0"),
)
#: re3data's licence vocabulary in words a reader knows.
_NAME_LABELS = {
    "CC": "Creative Commons",
    "ODC": "Open Data Commons",
    "Copyrights": "Copyright",
    "OGL": "Open Government Licence",
    "OGLC": "Open Government Licence Canada",
    "Apache License 2.0": "Apache 2.0",
}


def license_label(name: str, url: str | None) -> str:
    """One re3data data licence as a reader label: the licence the URL
    names (``CC BY-NC 4.0``) when it names one, else the vocabulary name
    in words. re3data names many licences only by family (``CC``)."""
    if url:
        if match := _CC_LICENSE.search(url):
            return f"CC {match.group(1).upper()} {match.group(2)}"
        for pattern, label in _URL_LABELS:
            if pattern.search(url):
                return label
    return _NAME_LABELS.get(name, name)


def facts_of(repo: Any) -> dict[str, Any]:
    """The stored fact lists of one matched re3data record."""
    licenses: list[str] = []
    for license in repo.data_licenses or []:
        name = (license.license_name or "").strip()
        if name:
            label = license_label(name, license.license_url)
            if label not in licenses:
                licenses.append(label)
    # A family name next to one of its licences adds nothing.
    if any(label.startswith("CC ") for label in licenses):
        licenses = [label for label in licenses if label != "Creative Commons"]
    if {"ODbL", "ODC-By", "PDDL"} & set(licenses):
        licenses = [label for label in licenses if label != "Open Data Commons"]
    return {
        "certificates": certificates_of(repo),
        "pid_systems": [str(p) for p in (repo.pid_systems or []) if p],
        "licenses": licenses,
    }


async def _recent_checks(session: AsyncSession, keys: list[str], ttl_days: int) -> set[str]:
    """jisc ids with a re3data check newer than the TTL; a failed check
    does not count, so the next run retries it."""
    if not keys:
        return set()
    cutoff = datetime.now(UTC) - timedelta(days=ttl_days)
    rows = await session.execute(
        select(SourceRecord.source_pk, SourceRecord.harvested_at)
        .ext(distinct_on(SourceRecord.source_pk))
        .where(
            SourceRecord.source == SOURCE,
            SourceRecord.entity_type == ENTITY_TYPE,
            SourceRecord.source_pk.in_(keys),
            ~SourceRecord.payload.has_key("error"),
        )
        .order_by(SourceRecord.source_pk, SourceRecord.harvested_at.desc(), SourceRecord.id.desc())
    )
    return {pk for pk, at in rows.all() if at is not None and at > cutoff}


async def _oai_re3data_ids(session: AsyncSession, keys: list[str]) -> dict[str, str]:
    """Latest OAI Identify answer per jisc id, as its re3data id when the
    description names one (venue link pid scheme ``re3data``)."""
    if not keys:
        return {}
    rows = await session.execute(
        select(SourceRecord.source_pk, SourceRecord.payload)
        .ext(distinct_on(SourceRecord.source_pk))
        .where(
            SourceRecord.source == SOURCE_OAI,
            SourceRecord.entity_type == ENTITY_TYPE,
            SourceRecord.source_pk.in_(keys),
        )
        .order_by(SourceRecord.source_pk, SourceRecord.harvested_at.desc(), SourceRecord.id.desc())
    )
    out: dict[str, str] = {}
    for pk, payload in rows.all():
        for link in (payload or {}).get("venue", {}).get("links", []) or []:
            pid = link.get("pid") or {}
            if pid.get("scheme") == "re3data" and pid.get("value"):
                out[pk] = str(pid["value"])
    return out


async def _resolve(
    client: Re3dataClient, repo: JiscRepository, oai_id: str | None, stats: dict[str, Any]
) -> tuple[str, Any] | None:
    """Decide the re3data record for one jisc repository; (id, detail) or
    None. Counts the misses on the stats dict."""
    if oai_id:
        try:
            return oai_id, await client.repository.get(oai_id)
        except Exception as exc:
            stats["failed"] += 1
            logger.warning("re3data_repositories: %s (%s) failed: %s", repo.id, oai_id, exc)
            return None
    if not repo.name:
        return None
    page = await client.repositories.search(params={"query": repo.name})
    cands = name_candidates(repo.name, page.results)
    if not cands:
        stats["no_match"] += 1
        return None
    if len(cands) == 1:
        detail = await client.repository.get(cands[0].id)
        if not host_agrees(repo.url, detail.repository_url):
            stats["host_mismatch"] += 1
            return None
        return cands[0].id, detail
    # Several same-named records: only a jisc host match decides.
    on_host: list[tuple[str, Any]] = []
    for cand in cands[:MAX_CANDIDATES]:
        detail = await client.repository.get(cand.id)
        jisc_host, re3_host = url_host(repo.url), url_host(detail.repository_url)
        if jisc_host is not None and jisc_host == re3_host:
            on_host.append((cand.id, detail))
    if len(on_host) == 1:
        return on_host[0]
    stats["ambiguous_skipped"] += 1
    return None


async def harvest_re3data_repositories(
    session: AsyncSession,
    *,
    limit: int | None = None,
    ttl_days: int = RE3DATA_TTL_DAYS,
) -> dict[str, Any]:
    """Match jisc_repositories against re3data and stamp the fact columns."""

    async def body(ingest: Any) -> dict[str, Any]:
        stmt = (
            select(JiscRepository)
            .where(
                JiscRepository.name.is_not(None),
                JiscRepository.name != "",
                JiscRepository.url.is_not(None),
                JiscRepository.url != "",
            )
            .order_by(JiscRepository.id)
        )
        repos = list((await session.execute(stmt)).scalars())
        recent = await _recent_checks(session, [str(r.id) for r in repos], ttl_days)
        todo = [r for r in repos if str(r.id) not in recent]
        if limit is not None:
            todo = todo[:limit]
        stats: dict[str, Any] = {
            "total_with_name_url": len(repos),
            "skipped_recent": len(recent),
            "selected": len(todo),
            "matched_oai": 0,
            "matched_name": 0,
            "no_match": 0,
            "ambiguous_skipped": 0,
            "host_mismatch": 0,
            "failed": 0,
        }
        if not todo:
            return stats

        oai_ids = await _oai_re3data_ids(session, [str(r.id) for r in todo])
        async with _client() as client:
            for i, repo in enumerate(todo):
                fetched_at = datetime.now(UTC)
                try:
                    resolved = await _resolve(client, repo, oai_ids.get(str(repo.id)), stats)
                except Exception as exc:
                    stats["failed"] += 1
                    logger.warning("re3data_repositories: %s failed: %s", repo.id, exc)
                    await ingest.ingest_record(
                        str(repo.id),
                        {"error": type(exc).__name__, "fetched_at": fetched_at.isoformat()},
                    )
                else:
                    if resolved is None:
                        # Checked without a match: the record keeps the TTL
                        # from re-asking until the corpus changes.
                        await ingest.ingest_record(
                            str(repo.id),
                            {"match_method": "none", "fetched_at": fetched_at.isoformat()},
                        )
                    else:
                        re3data_id, detail = resolved
                        via_oai = oai_ids.get(str(repo.id)) == re3data_id
                        if via_oai:
                            stats["matched_oai"] += 1
                            method = "oai_identify"
                        else:
                            stats["matched_name"] += 1
                            method = "name"
                        facts = facts_of(detail)
                        await session.execute(
                            update(JiscRepository)
                            .where(JiscRepository.id == repo.id)
                            .values(
                                re3data_id=re3data_id,
                                re3data_certificates=facts["certificates"],
                                re3data_pid_systems=facts["pid_systems"],
                                re3data_licenses=facts["licenses"],
                            )
                        )
                        await ingest.ingest_record(
                            str(repo.id),
                            {
                                "re3data_id": re3data_id,
                                "match_method": method,
                                "fetched_at": fetched_at.isoformat(),
                                "repository": detail.model_dump(mode="json", exclude_none=True),
                            },
                        )
                if i % CHUNK == CHUNK - 1:
                    await ingest.commit()
            await ingest.commit()
        return stats

    return await run_harvest(
        SOURCE,
        ENTITY_TYPE,
        "jisc_repositories",
        {"limit": limit, "ttl_days": ttl_days},
        body,
        session,
    )
