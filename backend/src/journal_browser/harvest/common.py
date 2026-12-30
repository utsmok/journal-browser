"""Shared harvest helpers: HTTP fetching, ISSN normalization, run wrapper."""

import asyncio
import csv
import hashlib
import io
import logging
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import httpx
from bibliofabric import BaseApiClient, BaseApiSettings
from bibliofabric.exceptions import (
    APIError,
    NetworkError,
    NotFoundError,
    RateLimitError,
    ValidationError,
)
from bibliofabric.ids import normalize_issn as _bf_normalize_issn
from bibliofabric.openaire import OpenAireClient
from bibliofabric.openalex import OpenAlexClient, OpenAlexSettings
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession, store_raw_file
from ..models import HarvestRun, Institution, IssnMap
from .follow import record_plan_pause

logger = logging.getLogger(__name__)


ISSN_RE = re.compile(r"^\d{4}-?\d{3}[\dXx]$")

# Transient HTTP failures worth one retry; everything else fails loudly.
RETRY_STATUS = {429, 500, 502, 503, 504}

HTTP_RETRY_SLEEP = 5.0
HTTP_RETRY_MAX_SLEEP = 60.0


def openalex_work_payload(work: Any) -> dict[str, Any]:
    """Stored JSON payload for one bibliofabric.openalex Work.

    ``rerank_score`` is a search-only field (always null outside semantic
    search) that bibliofabric 0.10 added to the model. Leaving it out keeps
    the payload, and so the source_records content hash, identical to the
    pre-0.10 dumps: an extra null key would store a new version of every
    work on the next refresh."""
    try:
        return work.model_dump(mode="json", exclude={"rerank_score"})
    except TypeError:
        dumped = work.model_dump(mode="json")
        return {k: v for k, v in dumped.items() if k != "rerank_score"}


async def record_validation_failures(
    ingest: IngestSession, failures: list[ValidationError]
) -> None:
    """Record the records an ``on_error="skip"`` sweep collected as parse
    failures, keyed by the raw record's id when it has one."""
    for exc in failures:
        raw = exc.raw if isinstance(exc.raw, dict) else {}
        await ingest.record_parse_failure({"source_pk": raw.get("id"), "reason": str(exc)})


def retry_delay(attempt: int, retry_after: str) -> float:
    """Retry-After seconds when numeric, else capped exponential backoff."""
    if retry_after.isdigit():
        return float(retry_after)
    return min(HTTP_RETRY_SLEEP * 2 ** (attempt - 1), HTTP_RETRY_MAX_SLEEP)


def normalize_issn(raw: str | None) -> str | None:
    """Normalize to XXXX-XXXX form; None when not ISSN-shaped.

    The parsing delegates to ``bibliofabric.ids.normalize_issn`` (which also
    accepts ISSN Portal URLs), but unlike the bibliofabric helper this keeps
    OJB's contract of returning None for anything that is not an ISSN.
    """
    if not raw:
        return None
    issn = _bf_normalize_issn(raw)
    return issn if ISSN_RE.fullmatch(issn) else None


def issn_checksum_ok(issn: str | None) -> bool:
    """Mod-11 ISSN check digit ('X' = 10). Shape-only normalize_issn callers
    that write normalized columns gate on this."""
    if not issn:
        return False
    core = issn.replace("-", "")
    if not re.fullmatch(r"\d{7}[\dX]", core):
        return False
    total = sum(int(d) * (8 - i) for i, d in enumerate(core[:7]))
    check = (11 - total % 11) % 11
    return core[7] == ("X" if check == 10 else str(check))


# Closed OA-status vocabulary for works.oa_status: OpenAlex's set, per the
# limitations registry row "openalex-oa-status". Every writer maps onto this.
OA_STATUSES = frozenset({"gold", "hybrid", "green", "bronze", "diamond", "closed"})


def canonical_oa_status(raw: str | None) -> str | None:
    """OpenAlex oa_status literal -> OA_STATUSES; empty/None stays None,
    anything outside the vocabulary maps to "closed"."""
    if not raw:
        return None
    return raw if raw in OA_STATUSES else "closed"


def _polite_user_agent() -> str:
    """The User-Agent one-shot file fetches send; the contact email puts
    the requests in upstream polite pools."""
    contact = get_settings().contact_email
    return f"journal-browser ({contact})" if contact else "journal-browser"


def _download_client(*, retries: int, timeout: float = 120.0) -> BaseApiClient:
    """A generic bibliofabric client for one-shot file fetches.

    Every URL fetch_bytes and download_to_landing see is absolute, so the
    base URL is never used. Tests swap this factory to inject a client with
    a mocked transport.
    """
    return BaseApiClient(
        base_url="https://localhost.invalid",
        settings=BaseApiSettings(
            timeout=timeout,
            # bibliofabric counts retries after the first attempt; OJB's
            # `retries` was the total attempt count.
            max_retries=max(retries - 1, 0),
            max_retry_wait=30.0,
            follow_redirects=True,
            user_agent=_polite_user_agent(),
        ),
    )


async def fetch_bytes(
    url: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    retries: int = 3,
    timeout: float = 120.0,
) -> bytes:
    """Fetch a URL with retry/backoff; raises on final failure.

    bibliofabric's request() owns the retry loop: transient statuses
    (429, 500, 502, 503, 504), network errors and timeouts are retried,
    with a Retry-After header (seconds or HTTP date) honored up to a 30 s
    wait, and jittered exponential backoff otherwise. Any failure left
    after `retries` attempts raises the mapped bibliofabric error."""
    async with _download_client(retries=retries, timeout=timeout) as client:
        response = await client.request(method, url, content=data, headers=headers, retry=True)
        return response.content


def _is_retryable_download_error(exc: Exception) -> bool:
    if isinstance(
        exc, (httpx.TransportError, httpx.TimeoutException, NetworkError, RateLimitError)
    ):
        return True
    if isinstance(exc, APIError) and exc.response is not None:
        return exc.response.status_code in RETRY_STATUS
    return False


async def download_with_retry(
    fn: Callable[[], Awaitable[Any]],
    dest: Path | None = None,
    *,
    retries: int = 3,
    backoff_s: float = 1.0,
    label: str = "download",
) -> Any:
    """Run an async download call with retries on transient transport,
    timeout, 429, or 5xx errors, removing partial `dest` between attempts."""
    attempts = max(1, retries)
    for attempt in range(1, attempts + 1):
        try:
            return await fn()
        except Exception as exc:
            if attempt >= attempts or not _is_retryable_download_error(exc):
                raise
            if dest is not None:
                dest.unlink(missing_ok=True)
            wait = (
                retry_delay(attempt, "") if backoff_s >= HTTP_RETRY_SLEEP else backoff_s * attempt
            )
            if isinstance(exc, RateLimitError) and exc.response is not None:
                ra = exc.response.headers.get("Retry-After", "")
                if ra:
                    wait = retry_delay(attempt, ra)
            logger.warning(
                "%s failed (%s, attempt %d/%d); retrying in %.1fs",
                label,
                type(exc).__name__,
                attempt,
                attempts,
                wait,
            )
            if wait > 0:
                await asyncio.sleep(wait)
    return None


async def download_to_landing(
    session: AsyncSession,
    ingest: IngestSession,
    source: str,
    entity_type: str,
    url: str,
    suffix: str,
    source_pk: str = "",
    headers: dict[str, str] | None = None,
    retries: int = 3,
) -> tuple[bytes, bool]:
    """Fetch a URL, store the raw bytes in the landing dir, record the file.

    Returns (data, is_new_version). The download streams to a temporary
    file and lands atomically: an interrupted fetch leaves no partial file.
    Call BEFORE any normalization so a crash never loses a fetched copy.
    """
    landing = Path(get_settings().landing_dir) / "downloads"
    landing.mkdir(parents=True, exist_ok=True)
    tmp = landing / f"download-{uuid4().hex}{suffix}"
    try:
        async with _download_client(retries=retries) as client:
            await download_with_retry(
                lambda: client.download(url, tmp, headers=headers),
                tmp,
                retries=retries,
                label=f"{source}/{entity_type}",
            )
        data = tmp.read_bytes()
    finally:
        tmp.unlink(missing_ok=True)
    _, _, is_new = await store_raw_file(
        session,
        source,
        entity_type,
        url,
        data,
        suffix,
        source_pk=source_pk,
        harvest_run_id=ingest.run_id,
    )
    return data, is_new


async def store_landing_file(
    session: AsyncSession,
    *,
    source: str,
    entity_type: str,
    source_pk: str,
    url: str,
    path: Path,
    harvest_run_id: int | None = None,
) -> tuple[Path, str]:
    """Register an already-downloaded landing file in raw_files.

    For artifacts too large to buffer (the ROR data dump): the sha256 is
    streamed from disk and the file stays where the caller put it under the
    landing dir. Returns (path, sha256). The row carries the caller's
    source_pk, so a rerun can look the release up and skip re-fetching it.
    """
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    h = digest.hexdigest()
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from ..models import RawFile

    await session.execute(
        pg_insert(RawFile)
        .values(
            source=source,
            entity_type=entity_type,
            source_pk=source_pk,
            url=url,
            content_hash=h,
            path=str(path),
            size_bytes=path.stat().st_size,
            harvest_run_id=harvest_run_id,
        )
        .on_conflict_do_nothing(
            index_elements=["source", "entity_type", "source_pk", "content_hash"]
        )
    )
    return path, h


def parse_csv_rows(data: bytes, delimiter: str = ",") -> list[dict[str, str]]:
    """Decode + parse a CSV into dicts; strips BOM and stray whitespace."""
    text = data.decode("utf-8-sig", errors="replace")
    return list(csv.DictReader(io.StringIO(text), delimiter=delimiter))


class HarvestDataError(RuntimeError):
    """Upstream payload shape broke; the harvest must fail, not produce empties."""


def require_headers(rows: list[dict[str, str]], required: set[str], source: str) -> None:
    """Fail the run when upstream renamed/dropped a column we read, or sent
    an empty payload — silent empty output would pass unnoticed otherwise."""
    if not rows:
        raise HarvestDataError(f"{source}: payload has no rows")
    missing = required - rows[0].keys()
    if missing:
        raise HarvestDataError(f"{source}: missing columns {sorted(missing)}")


async def resolve_issn_l(session: AsyncSession, issn: str | None) -> str | None:
    """ISSN → ISSN-L via the harvested issn_map; normalized input passthrough
    when no mapping exists (the input may already be the linking ISSN)."""
    issn = normalize_issn(issn)
    if issn is None:
        return None
    row = await session.get(IssnMap, issn)
    return row.issn_l if row else issn


async def lookup_issn_l(session: AsyncSession, issn: str | None) -> str | None:
    """Strict ISSN → ISSN-L via issn_map only; None when unmapped.

    Use for third-party data (scimagojr, OpenAPC fallback) where the input
    ISSN is not known to be a linking ISSN.
    """
    issn = normalize_issn(issn)
    if issn is None:
        return None
    row = await session.get(IssnMap, issn)
    return row.issn_l if row else None


async def upsert_issn_map(
    session: AsyncSession, issns: list[str] | None, issn_l: str | None, source: str
) -> None:
    """Index every variant ISSN of a journal to its linking ISSN."""
    if not issn_l:
        return
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    for issn in {normalize_issn(i) for i in (issns or []) if normalize_issn(i)} | {issn_l}:
        await session.execute(
            pg_insert(IssnMap)
            .values(issn=issn, issn_l=issn_l, source=source)  # type: ignore[arg-type]
            .on_conflict_do_update(
                index_elements=["issn"], set_={"issn_l": issn_l, "source": source}
            )
        )


async def get_home_institution(session: AsyncSession) -> Institution | None:
    """The env-configured home institution, if present."""
    ror = get_settings().institution_ror
    return await session.scalar(select(Institution).where(Institution.ror == ror))


async def ensure_home_institution(session: AsyncSession) -> Institution:
    """The home institution row, seeded from env on first call."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    settings = get_settings()
    existing = await get_home_institution(session)
    if existing is not None:
        return existing
    inst = await session.scalar(
        select(Institution).where(Institution.ror == settings.institution_ror)
    )
    if inst is not None:
        # Env-seed onto an existing participation-only row (e.g. created by
        # a JCT ingest that listed this institution in some deal sheet).
        inst.code = settings.institution_code
        inst.short_name = settings.institution_short
        inst.pure_oai_base_url = settings.pure_oai_base_url
        inst.openaire_org_id = settings.openaire_org_id
        inst.external_works_dsn = settings.ut_metadata_dsn or None
        inst.data_window_start = settings.data_window_start
        inst.data_window_end = settings.data_window_end
        inst.library_url = settings.library_url
        inst.oa_guide_url = settings.oa_guide_url
        inst.support_email = settings.support_email
        inst.admin_contact = settings.admin_contact
        inst.research_portal_url = settings.research_portal_url
        inst.active = True
        await session.flush()
        return inst
    code = settings.institution_code.strip().lower()
    await session.execute(
        pg_insert(Institution)
        .values(
            code=code,
            name=settings.institution_name,
            short_name=settings.institution_short,
            ror=settings.institution_ror,
            pure_oai_base_url=settings.pure_oai_base_url,
            openaire_org_id=settings.openaire_org_id,
            external_works_dsn=settings.ut_metadata_dsn or None,
            data_window_start=settings.data_window_start,
            data_window_end=settings.data_window_end,
            library_url=settings.library_url,
            oa_guide_url=settings.oa_guide_url,
            support_email=settings.support_email,
            admin_contact=settings.admin_contact,
            research_portal_url=settings.research_portal_url,
            active=True,
        )
        .on_conflict_do_nothing(index_elements=["ror"])
    )
    inst = await session.scalar(
        select(Institution).where(Institution.ror == settings.institution_ror)
    )
    assert inst is not None
    await session.flush()
    return inst


async def get_institution_by_code(session: AsyncSession, code: str) -> Institution | None:
    """One hosted institution by its path code."""
    return await session.scalar(
        select(Institution).where(Institution.code == code, Institution.active.is_(True))
    )


async def resolve_institution(session: AsyncSession, code: str | None) -> Institution:
    """Institution for a job's --institution flag: by code, or the env home."""
    if code is None:
        return await ensure_home_institution(session)
    inst = await get_institution_by_code(session, code)
    if inst is None:
        raise SystemExit(f"unknown or inactive institution code: {code!r}")
    return inst


async def run_harvest(
    source: str,
    entity_type: str,
    filter_set: str,
    config: dict[str, Any],
    body: Callable[[IngestSession], Awaitable[dict[str, Any] | None]],
    session: AsyncSession,
    institution_id: int | None = None,
    *,
    drop_guard_keys: list[str] | None = None,
    allow_drop: bool = False,
) -> dict[str, Any]:
    """Standard run wrapper: start run, execute body, commit, close run.

    The body receives the IngestSession and is responsible for per-page
    commits; any exception marks the run failed after committing what
    landed (per-page commits make that safe).

    Drop guard (web-sources plan 4.3): when ``drop_guard_keys`` names
    count keys, the run's stats are compared with the last completed full
    run of the same source, entity type and institution before the run is
    closed as completed. A drop of more than 30 percent fails the run
    unless ``allow_drop``; the error names the key, both counts and the
    flag. This is the only check that catches a page-built-for-people
    source that still parses but silently states fewer rows. A first run
    passes (no reference), and a run whose config carries a ``limit``
    neither checks nor counts as the reference — the cap lands in its
    stats so later runs skip it.
    """
    ingest = IngestSession(session)
    await ingest.start_run(source, entity_type, filter_set, config, institution_id)
    await session.commit()
    try:
        stats = await body(ingest) or {}
        if drop_guard_keys:
            if config.get("limit") is not None:
                stats["limit"] = config["limit"]
            else:
                await check_drop_guard(
                    session,
                    ingest,
                    source=source,
                    entity_type=entity_type,
                    institution_id=institution_id,
                    keys=drop_guard_keys,
                    stats=stats,
                    allow_drop=allow_drop,
                )
        final = await ingest.finish_run("completed", stats)
        await session.commit()
        return final
    except Exception as exc:
        logger.exception("Harvest %s/%s failed", source, entity_type)
        await session.rollback()
        await ingest.finish_run("failed", {"error": f"{type(exc).__name__}: {exc}"[:200]})
        await session.commit()
        raise


# A drop of more than this fraction against the reference run fails the
# step (web-sources plan 4.3, owner decision).
DROP_GUARD_THRESHOLD = 0.30


async def _drop_guard_reference(
    session: AsyncSession,
    ingest: IngestSession,
    *,
    source: str,
    entity_type: str,
    institution_id: int | None,
) -> dict[str, Any] | None:
    """Stats of the last completed full run of the same
    (source, entity_type, institution), or None on a first run. Full
    means its stats carry no ``limit`` key: runs without the key (older
    completed runs included) qualify, capped runs never do."""
    run = await session.scalar(
        select(HarvestRun)
        .where(
            HarvestRun.source == source,
            HarvestRun.entity_type == entity_type,
            HarvestRun.status == "completed",
            HarvestRun.id != ingest.run_id,
            (
                HarvestRun.institution_id.is_(None)
                if institution_id is None
                else HarvestRun.institution_id == institution_id
            ),
            HarvestRun.stats["limit"].astext.is_(None),
        )
        .order_by(HarvestRun.finished_at.desc(), HarvestRun.id.desc())
        .limit(1)
    )
    return run.stats if run is not None else None


async def check_drop_guard(
    session: AsyncSession,
    ingest: IngestSession,
    *,
    source: str,
    entity_type: str,
    institution_id: int | None,
    keys: list[str] | tuple[str, ...],
    stats: dict[str, Any],
    allow_drop: bool,
) -> None:
    """Fail the run when a guarded count fell more than 30 percent below
    the reference run. Keys missing on either side (a guard added after
    the reference run) and non-count values are not comparable and skip."""
    reference = await _drop_guard_reference(
        session, ingest, source=source, entity_type=entity_type, institution_id=institution_id
    )
    if reference is None:
        return  # first run: nothing to compare with
    for key in keys:
        old, new = reference.get(key), stats.get(key)
        if (
            not isinstance(old, int)
            or isinstance(old, bool)
            or not isinstance(new, int)
            or isinstance(new, bool)
        ):
            continue
        if old <= 0 or new >= old:
            continue
        drop = (old - new) / old
        if drop <= DROP_GUARD_THRESHOLD:
            continue
        message = (
            f"{source}: {key} fell from {old} to {new} "
            f"(-{drop:.0%}, more than the 30% drop guard); "
            "rerun with --allow-drop to accept"
        )
        if allow_drop:
            logger.warning("%s — accepted (--allow-drop)", message)
            continue
        raise HarvestDataError(message)


def openaire_client(
    *,
    api_version: Literal["v3", "v4"] | None = None,
    client_cls: type[OpenAireClient] | None = None,
) -> OpenAireClient:
    """Build an OpenAireClient wired with configured OAuth credentials and API version.

    Reads ``contact_email``, ``openaire_client_id``, ``openaire_client_secret``,
    ``openaire_refresh_token``, and ``openaire_api_version`` from
    ``get_settings()``. Unpacks ``SecretStr`` values only at the constructor
    boundary so secrets stay out of logs and settings dumps.
    """
    settings = get_settings()
    kwargs: dict[str, Any] = {"mailto": settings.contact_email or None}
    if settings.openaire_client_id:
        kwargs["client_id"] = settings.openaire_client_id
    if settings.openaire_client_secret is not None:
        secret = settings.openaire_client_secret.get_secret_value()
        if secret:
            kwargs["client_secret"] = secret
    if settings.openaire_refresh_token is not None:
        token = settings.openaire_refresh_token.get_secret_value()
        if token:
            kwargs["refresh_token"] = token
    effective_version = api_version if api_version is not None else settings.openaire_api_version
    if effective_version != "v4" or settings.openaire_api_version != "v4":
        kwargs["api_version"] = effective_version
    cls = client_cls or OpenAireClient
    return cls(**kwargs)


def require_openalex_key(step: str) -> str:
    """Return the OpenAlex API key, raising when it is unset.

    Keyless requests serve only the first cursor page (and 10k results),
    so a listing/cursor sweep without a key would harvest one page and
    finish 'completed' with silently partial data. Sweeps call this
    before starting a run and fail with a message naming the step."""
    key = get_settings().openalex_api_key
    if not key:
        raise RuntimeError(
            f"{step}: OPENALEX_API_KEY/JB_OPENALEX_API_KEY is not set; "
            "a keyless listing sweep would harvest only the first page"
        )
    return key


async def openalex_credits_remaining() -> float | None:
    """Remaining daily USD credit budget from OpenAlex's rate-limit
    endpoint; None when the check fails or no key is set (gate stays
    open: a keyless install has no per-key budget to check, so no HTTP)."""
    api_key = get_settings().openalex_api_key
    if not api_key:
        return None
    try:
        async with OpenAlexClient(OpenAlexSettings(api_key=api_key, timeout=10.0)) as client:
            status = await client.rate_limit()
        remaining = status.rate_limit.daily_remaining_usd if status.rate_limit else None
        return float(remaining) if remaining is not None else None
    except Exception:
        return None


async def openalex_budget_ok(stage: str, stats: dict[str, Any] | None = None) -> bool:
    """True while the daily OpenAlex budget clears the reserve.

    OpenAlex-spending stages call this before each chunk and stop cleanly
    when the remaining budget falls below JB_OPENALEX_RESERVE_USD (default
    0.25): the reserve keeps the /rate-limit endpoint itself answerable and
    leaves headroom instead of draining the day to zero. A failed check
    (openalex_credits_remaining returns None) keeps the gate open, as with
    a keyless install. Singleton GETs bill $0 (measured 2026-11-20); the
    budget is drawn by list pages ($0.0001) and searches ($0.001), so the
    gate mainly protects the priced stages and catches pricing drift.
    Trips log a warning, set stats["openalex_reserve_stop"] = 1 and, inside a
    bootstrap step, register that step as paused so jobs/resume_paused.py
    reruns it after the 00:00 UTC reset (harvest/follow.py)."""
    remaining = await openalex_credits_remaining()
    if remaining is None:
        return True
    reserve = get_settings().openalex_reserve_usd
    if remaining >= reserve:
        return True
    logger.warning(
        "openalex budget reserve hit: %s stops cleanly (remaining $%.4f "
        "below the $%.2f reserve; budget resets 00:00 UTC)",
        stage,
        remaining,
        reserve,
    )
    if stats is not None:
        stats["openalex_reserve_stop"] = 1
    await record_plan_pause(f"OpenAlex daily budget reserve ({stage})")
    return False


async def paced_single_gets(
    get: Callable[[str], Awaitable[Any]],
    ids: list[str],
    *,
    concurrency: int = 10,
    min_interval_s: float | None = None,
) -> tuple[dict[str, Any | None], dict[str, Exception]]:
    """Free single-entity GETs with per-id failure isolation.

    Singleton lookups bill $0 on OpenAlex (measured 2026-11-20,
    x-ratelimit-cost-usd: 0), so they work even with the credit budget at
    zero and gap-filling (journals, funders) never needs a listing sweep;
    list pages cost $0.0001 and searches $0.001 against the $1/day key
    budget. Request pacing lives in the bibliofabric client's Limiter
    (OpenAlexSettings rate limits, mapped from JB_OPENALEX_MIN_INTERVAL_S in
    config.get_settings), not here. The ``concurrency`` and
    ``min_interval_s`` arguments predate that move; they are kept so
    callers need no change, and no longer pace anything.

    404s and per-id failures isolate: misses map to None, other exceptions
    land in the failed dict; only every id failing raises, so systemic
    breakage never masquerades as an empty sweep.
    """
    if not ids:
        return {}, {}

    async def one(iid: str) -> tuple[str, Any | None, Exception | None]:
        try:
            return iid, await get(iid), None
        except NotFoundError:
            return iid, None, None
        except Exception as exc:
            return iid, None, exc

    out: dict[str, Any | None] = {}
    failed: dict[str, Exception] = {}
    for iid, payload, exc in await asyncio.gather(*(one(i) for i in ids)):
        out[iid] = payload
        if exc is not None:
            failed[iid] = exc
    if len(failed) == len(ids):
        first = next(iter(failed.values()))
        raise RuntimeError(
            f"paced_single_gets: all {len(ids)} lookups failed (first: {first!r})"
        ) from first
    return out, failed
