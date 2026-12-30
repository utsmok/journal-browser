"""AI-policy probes per publisher-platform host (RESEARCH_FOLLOWUPS 6).

Two steps per run:

1. Host derivation (pure, deterministic): every journal contributes the
   registrable host of its homepage (DOAJ's URL wins, else the OpenAlex
   sweep's, the same precedence the page serves); a publisher's
   platform host is the most common host across its journals (ties
   break alphabetically), stamped into publishers.platform_host. A
   journal whose own host differs from its publisher's platform — it
   sits on its own platform — contributes that host directly.
2. Probe: every host not probed in the last ``max_age_days`` gets its
   robots.txt, TDMRep well-known file, homepage and ai.txt fetched
   through :func:`websources.aipolicy.probe_host` (four GETs, polite
   UA, short timeout) with a bounded worker pool, and the parsed
   result upserted into ai_policies.

Hosts are probed publisher platforms first, journal-only hosts after,
both alphabetically, so a ``--limit`` cut always covers every
publisher platform before it spends requests on single-journal hosts.
No landing-store copies: the row keeps the parsed facts, the statuses
and the error, and every file is a re-fetchable few-KB text.
"""

import asyncio
import logging
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
from sqlalchemy import bindparam, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from websources.aipolicy import probe_host
from websources.core import RawPayload
from websources.retry import request_with_retry

from ..identifiers import registrable_host
from ..models import AiPolicy, Journal, Publisher
from .common import run_harvest

logger = logging.getLogger(__name__)

SOURCE = "aipolicy"
ENTITY_TYPE = "probe"
FILTER_SET = "weekly"
PROBE_COMMIT_CHUNK = 200
#: What a probe that could not read the host changes on a stored row. The
#: verdicts and their stamp stay, so the host is still due at the next run.
_FAILURE_COLS = ("error", "http_statuses")

_TIMEOUT = httpx.Timeout(10.0, connect=5.0)


def _user_agent() -> str:
    from ..config import get_settings

    contact = get_settings().contact_email
    return f"Open Journal Browser ({contact})" if contact else "Open Journal Browser"


@dataclass
class HostUniverse:
    """The derivation's answer: one platform host per publisher id, plus
    the hosts of journals that sit outside their publisher's platform."""

    publisher_hosts: dict[int, str] = field(default_factory=dict)
    journal_hosts: set[str] = field(default_factory=set)

    def all_hosts(self) -> list[str]:
        platforms = sorted(set(self.publisher_hosts.values()))
        journal_only = sorted(self.journal_hosts - set(platforms))
        return [*platforms, *journal_only]


def derive_hosts(rows) -> HostUniverse:
    """Derive platform hosts from journal homepage rows.

    ``rows`` yields (publisher_id, homepage_url, doaj_homepage_url);
    publisher_id may be None. A host counts once per journal; the
    publisher's platform host is the most common host, ties broken by
    the alphabetically smallest host so a rerun cannot flip the answer.
    """
    universe = HostUniverse()
    counts: dict[int, Counter[str]] = {}
    for publisher_id, homepage_url, doaj_homepage_url in rows:
        host = registrable_host(doaj_homepage_url or homepage_url)
        if not host:
            continue
        if publisher_id is None:
            universe.journal_hosts.add(host)
            continue
        counts.setdefault(publisher_id, Counter())[host] += 1
    for publisher_id, counter in counts.items():
        best = min(counter.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        universe.publisher_hosts[publisher_id] = best
        for host in counter:
            if host != best:
                universe.journal_hosts.add(host)
    return universe


async def _stamp_publishers(session: AsyncSession, universe: HostUniverse) -> int:
    """Write the derived platform hosts onto publishers; returns how
    many rows changed value."""
    if not universe.publisher_hosts:
        return 0
    current = dict(
        (
            await session.execute(
                select(Publisher.id, Publisher.platform_host).where(
                    Publisher.id.in_(universe.publisher_hosts)
                )
            )
        ).all()
    )
    changed = [
        {"id": pid, "host": host}
        for pid, host in sorted(universe.publisher_hosts.items())
        if current.get(pid) != host
    ]
    if changed:
        await session.execute(
            cast("Any", Publisher.__table__)
            .update()
            .where(Publisher.id == bindparam("b_pid"))
            .values(platform_host=bindparam("b_host")),
            [{"b_pid": row["id"], "b_host": row["host"]} for row in changed],
        )
    return len(changed)


async def _load_universe(session: AsyncSession) -> HostUniverse:
    rows = await session.execute(
        select(
            Journal.publisher_id,
            Journal.homepage_url,
            Journal.doaj_homepage_url,
        ).where((Journal.homepage_url.is_not(None)) | (Journal.doaj_homepage_url.is_not(None)))
    )
    return derive_hosts(rows.all())


def _http_fetcher(client: httpx.AsyncClient):
    """Plain transport for the probe: no landing-store copies (the
    parsed row is the record; see module docstring), but response
    headers ride along for the TDMRep pair."""

    async def fetch(ref):
        response = await request_with_retry(lambda: client.get(ref.url))
        return RawPayload(
            ref=ref,
            body=response.content,
            status=response.status_code,
            content_type=response.headers.get("content-type"),
            etag=response.headers.get("etag"),
            last_modified=response.headers.get("last-modified"),
            fetched_at=datetime.now(UTC),
            headers=dict(response.headers),
        )

    return fetch


async def _probe_all(
    hosts: list[str],
    *,
    concurrency: int,
    host_delay: float,
) -> list[Any]:
    """Probe hosts with a bounded worker pool; results arrive in
    completion order, the caller re-sorts nothing (each result carries
    its host)."""
    queue: asyncio.Queue[str] = asyncio.Queue()
    for host in hosts:
        queue.put_nowait(host)
    probes: list[Any] = []
    lock = asyncio.Lock()

    async with httpx.AsyncClient(
        timeout=_TIMEOUT, follow_redirects=True, headers={"User-Agent": _user_agent()}
    ) as client:
        fetch = _http_fetcher(client)

        async def worker() -> None:
            while True:
                try:
                    host = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                try:
                    probe = await probe_host(host, fetch)
                    async with lock:
                        probes.append(probe)
                finally:
                    queue.task_done()
                await asyncio.sleep(host_delay)

        await asyncio.gather(*(worker() for _ in range(max(concurrency, 1))))

    return probes


def _clean_nul(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_clean_nul(v) for v in value]
    if isinstance(value, dict):
        return {k: _clean_nul(v) for k, v in value.items()}
    return value


def _probe_values(probe) -> dict[str, Any]:
    bots = probe.robots_bots
    now = datetime.now(UTC)
    return {
        "host": _clean_nul(probe.host),
        "gptbot": _clean_nul(bots.get("gptbot")),
        "ccbot": _clean_nul(bots.get("ccbot")),
        "google_extended": _clean_nul(bots.get("google-extended")),
        "claudebot": _clean_nul(bots.get("claudebot")),
        "star": _clean_nul(bots.get("*")),
        "content_usage": _clean_nul(probe.content_usage) or None,
        "rsl_license_url": _clean_nul(probe.rsl_license_url),
        "tdm_reservation": _clean_nul(probe.tdm_reservation),
        "tdm_policy_url": _clean_nul(probe.tdm_policy_url),
        "tdm_source": _clean_nul(probe.tdm_source),
        "ai_txt_present": probe.ai_txt_present or None,
        "ai_txt_summary": _clean_nul(probe.ai_txt_summary),
        "http_statuses": probe.http_statuses or None,
        "error": _clean_nul(probe.error),
        "fetched_at": now,
    }


async def _upsert(
    session: AsyncSession, rows: list[dict[str, Any]], *, keep: Sequence[str] = ()
) -> None:
    """Insert one row per host; a host that is already stored updates every
    column the new row carries, except those in ``keep``."""
    stmt = pg_insert(AiPolicy).values(rows)
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=[AiPolicy.host],
            set_={k: getattr(stmt.excluded, k) for k in rows[0] if k != "host" and k not in keep},
        )
    )


async def probe_ai_policies(
    session: AsyncSession,
    *,
    limit: int | None = None,
    # Each worker probes one host at a time, so more workers add no load on
    # any one host. 4 workers took about 20 hours for 23k hosts (2026-12-13).
    concurrency: int = 16,
    host_delay: float = 1.0,
    # Policies change slowly: a 28-day cycle re-probes about a quarter of the
    # hosts per weekly wave instead of all of them.
    max_age_days: int = 28,
) -> dict[str, int]:
    """Derive hosts, stamp publishers, probe every due host, upsert.

    Idempotent: a host probed within ``max_age_days`` is skipped, and a
    reprobe overwrites the row wholesale, so an answer that disappeared
    clears the columns instead of lingering. A probe that could not read
    the host changes only its error and statuses: the stored verdicts
    stay, and so does the stamp that makes the host due, so the next run
    asks again.
    """

    async def body(ingest) -> dict[str, int]:
        universe = await _load_universe(session)
        stamped = await _stamp_publishers(session, universe)

        hosts = universe.all_hosts()
        fetched: dict[str, datetime] = {}
        for start in range(0, len(hosts), 1000):
            chunk = hosts[start : start + 1000]
            fetched.update(
                dict(
                    (
                        await session.execute(
                            select(AiPolicy.host, AiPolicy.fetched_at).where(
                                AiPolicy.host.in_(chunk)
                            )
                        )
                    ).all()
                )
            )
        cutoff = datetime.now(UTC) - timedelta(days=max_age_days)
        due = [host for host in hosts if fetched.get(host) is None or fetched[host] < cutoff]
        if limit is not None:
            due = due[:limit]

        # Probe and commit per chunk: a full run takes hours, and a restart
        # (deploy, wave) must keep the hosts already probed.
        written = cleared = errors = 0
        for start in range(0, len(due), PROBE_COMMIT_CHUNK):
            probes = await _probe_all(
                due[start : start + PROBE_COMMIT_CHUNK],
                concurrency=concurrency,
                host_delay=host_delay,
            )
            answered: list[dict[str, Any]] = []
            failed: list[dict[str, Any]] = []
            for probe in sorted(probes, key=lambda p: p.host):
                values = _probe_values(probe)
                if probe.error:
                    # A stored row keeps its stamp and stays due; a new row
                    # starts with the cutoff as its stamp and is due at once.
                    values["fetched_at"] = cutoff
                    failed.append({k: values[k] for k in ("host", "fetched_at", *_FAILURE_COLS)})
                    errors += 1
                else:
                    answered.append(values)
                    if probe.has_facts:
                        written += 1
                    else:
                        cleared += 1
            if answered:
                await _upsert(session, answered)
            if failed:
                await _upsert(session, failed, keep=("fetched_at",))
            await ingest.commit()
        return {
            "hosts_total": len(hosts),
            "publishers_stamped": stamped,
            "hosts_due": len(due),
            "rows_written": written,
            "rows_cleared": cleared,
            "probe_errors": errors,
        }

    return await run_harvest(
        SOURCE,
        ENTITY_TYPE,
        FILTER_SET,
        {"limit": limit, "max_age_days": max_age_days},
        body,
        session,
    )
