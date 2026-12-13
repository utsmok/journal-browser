"""Grant-level harvest: OpenAlex awards -> funder_awards.

work_funders stores funder-plus-award-number pairs read off work payloads,
but no amounts, titles, or investigators. This harvest matches each
distinct pair against the OpenAlex awards endpoint and stores what comes
back in funder_awards, keyed on the same (funder id, award string) so the
funder pages can join on the raw value.

Pricing, measured 2026-11-30: a singleton award GET bills $0
(x-ratelimit-cost-usd: 0), and a list request bills $0.0001. Matching an
award number needs a list request because there is no lookup by award
number, so the match phase batches up to 100 award numbers per pipe-OR
filter request and gates every chunk with openalex_budget_ok(). Pairs
OpenAlex answers keep their award id ("G..."), so later refreshes re-fetch
them one by one through the free singleton route, paced like the other $0
sweeps. Pairs OpenAlex does not answer keep a row with a NULL award id and
leave the sweep until the TTL expires, so one missing number costs one
list request per TTL window, not one per night.
"""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from bibliofabric.openalex import OpenAlexClient
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession
from ..models import FunderAward
from .common import openalex_budget_ok, paced_single_gets

logger = logging.getLogger(__name__)

#: An award string worth matching: no spaces (the rest is a label, not an
#: id, as in "714744 SAMBA"), only characters that survive an OpenAlex
#: filter value unquoted.
AWARD_RE = r"^[A-Za-z0-9][A-Za-z0-9._/-]*$"

#: award numbers per pipe-OR match request (OpenAlex caps OR lists at 100)
MATCH_CHUNK = 100
#: award ids per paced singleton refresh chunk
REFRESH_CHUNK = 500
#: rows per upsert chunk (asyncpg caps statements at 32,767 binds)
UPSERT_CHUNK = 2_000
#: log progress every N chunks
PROGRESS_EVERY = 10

#: Columns the upsert refreshes from a payload; harvested_at re-stamps on
#: every rerun, matched or not.
PAYLOAD_COLS = (
    "title",
    "funder_scheme",
    "funding_type",
    "amount",
    "amount_usd",
    "currency",
    "start_date",
    "end_date",
    "lead_investigator_name",
    "lead_investigator_orcid",
    "funded_works_count",
)

UPSERT_COLS = ("openalex_award_id", *PAYLOAD_COLS)


def _field(obj: Any, name: str) -> Any:
    """One award field: an attribute on the bibliofabric.openalex Award
    model, a key on a plain dict (tests, stored payloads)."""
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _bare_id(value: Any) -> str | None:
    """Bare OpenAlex id ("G8506002601") from a URL-shaped id."""
    if not value:
        return None
    return str(value).rsplit("/", 1)[-1] or None


def _period(start: Any, end: Any) -> tuple[str | None, str | None]:
    """(start_date, end_date) as stored. Some upstream awards end before
    they start (or carry an end coarser than the start, "2020" against
    "2020-05-01"); ck_funder_awards_period compares the stored strings, so
    an end that sorts before its start is dropped and the start kept."""
    start_s = str(start) if start else None
    end_s = str(end) if end else None
    if start_s and end_s and end_s < start_s:
        return start_s, None
    return start_s, end_s


def award_row(payload: Any) -> dict[str, Any]:
    """funder_awards columns carried by one award payload. The G-id and
    the (funder, award) key are row identity; this returns only the
    fields the payload carries."""
    lead = _field(payload, "lead_investigator")
    lead_name = None
    lead_orcid = None
    if lead is not None:
        given = _field(lead, "given_name")
        family = _field(lead, "family_name")
        parts = [p for p in (given, family) if p]
        lead_name = " ".join(str(p) for p in parts) or None
        author = _field(lead, "author")
        if author is not None and _field(author, "orcid"):
            lead_orcid = str(_field(author, "orcid")).rsplit("/", 1)[-1]
    amount = _field(payload, "amount")
    amount_usd = _field(payload, "amount_usd")
    start_date, end_date = _period(_field(payload, "start_date"), _field(payload, "end_date"))
    return {
        "title": _field(payload, "display_name"),
        "funder_scheme": _field(payload, "funder_scheme"),
        "funding_type": _field(payload, "funding_type"),
        "amount": str(amount) if amount is not None else None,
        "amount_usd": str(amount_usd) if amount_usd is not None else None,
        "currency": _field(payload, "currency"),
        "start_date": start_date,
        "end_date": end_date,
        "lead_investigator_name": lead_name,
        "lead_investigator_orcid": lead_orcid,
        "funded_works_count": _field(payload, "funded_outputs_count"),
    }


async def _select_pairs(
    session: AsyncSession, cutoff: datetime
) -> dict[tuple[str, str], str | None]:
    """Distinct (funder, award) pairs from work_funders that deserve work:
    no funder_awards row yet, or a row last checked before the cutoff.
    Values are the stored award id, so callers can split the match phase
    from the singleton refresh."""
    result = await session.execute(
        text(
            """
            select wf.funder_openalex_id, wf.award, fa.openalex_award_id
            from (
                select distinct funder_openalex_id, award
                from work_funders
                where award ~ :pattern
            ) wf
            left join funder_awards fa
                on fa.funder_openalex_id = wf.funder_openalex_id
                and fa.award = wf.award
            where fa.award is null or fa.harvested_at < :cutoff
            """
        ),
        {"pattern": AWARD_RE, "cutoff": cutoff},
    )
    return {(r.funder_openalex_id, r.award): r.openalex_award_id for r in result}


async def _upsert(session: AsyncSession, rows: list[dict[str, Any]]) -> int:
    """Chunked INSERT ... ON CONFLICT DO UPDATE; harvested_at re-stamps to
    now() on every rerun so checked pairs leave the sweep until the TTL
    expires."""
    for at in range(0, len(rows), UPSERT_CHUNK):
        chunk = rows[at : at + UPSERT_CHUNK]
        stmt = pg_insert(cast("Any", FunderAward.__table__)).values(chunk)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["funder_openalex_id", "award"],
                set_={
                    **{c: getattr(stmt.excluded, c) for c in UPSERT_COLS},
                    "harvested_at": text("now()"),
                },
            )
        )
    return len(rows)


async def _match_chunk(
    client: OpenAlexClient,
    ingest: IngestSession,
    funder_id: str,
    award_ids: Sequence[str],
    stats: dict[str, Any],
) -> dict[str, Any]:
    """Award payloads answering one funder's award-number batch, keyed by
    the bare award number as requested. One list request per chunk; the
    budget gate runs before the request, so an exhausted day stops the
    phase cleanly and the pairs it never reached stay unstamped for
    tomorrow. A batch answers at most one award per requested number, so
    the first page carries it; a cursor here means upstream changed the
    one-to-one shape and the run reports it instead of paging on."""
    if not await openalex_budget_ok("funder_awards", stats):
        return {}
    stats["match_requests"] = int(stats.get("match_requests", 0)) + 1
    page = await client.awards.search(
        {"funder.id": funder_id, "funder_award_id": "|".join(award_ids)},
        page_size=MATCH_CHUNK,
    )
    if page.next_cursor:
        stats["match_overflows"] = int(stats.get("match_overflows", 0)) + 1
        logger.warning(
            "funder_awards match: funder %s batch of %d numbers returned a cursor; "
            "keeping the first page",
            funder_id,
            len(award_ids),
        )
    out: dict[str, Any] = {}
    for payload in page.results:
        gid = _bare_id(_field(payload, "id"))
        if gid:
            await ingest.ingest_record(gid, payload.model_dump(mode="json"))
        key = _field(payload, "funder_award_id")
        if key:
            out[str(key).strip()] = payload
    return out


async def _refresh_chunk(
    client: OpenAlexClient,
    ingest: IngestSession,
    gids: Sequence[str],
    stats: dict[str, Any],
) -> dict[str, Any]:
    """Fresh payloads for stored award ids, one $0 singleton GET per id.
    A cost header above $0 means upstream pricing drifted from the
    measured $0; the sweep then gates on the daily budget like the
    credit-priced match phase. Misses (NotFoundError) return None and are
    counted; other per-id failures isolate into refresh_errors."""
    found, failed = await paced_single_gets(client.awards.get, list(gids))
    if failed:
        stats["refresh_errors"] = int(stats.get("refresh_errors", 0)) + len(failed)
    headers = getattr(client, "_last_rate_limit_headers", None) or {}
    if str(headers.get("x-ratelimit-cost-usd", "0")) not in ("", "0"):
        stats["unexpected_singleton_cost"] = int(stats.get("unexpected_singleton_cost", 0)) + 1
        if not await openalex_budget_ok("funder_awards", stats):
            return {}
    out: dict[str, Any] = {}
    for gid, payload in found.items():
        if payload is None:
            stats["refresh_misses"] = int(stats.get("refresh_misses", 0)) + 1
            continue
        await ingest.ingest_record(gid, payload.model_dump(mode="json"))
        out[gid] = payload
    return out


async def harvest_funder_awards(session: AsyncSession, *, ttl_days: int = 90) -> dict[str, Any]:
    """Upsert funder_awards for the distinct (funder, award) pairs in
    work_funders whose stored row is missing or older than the TTL. Pairs
    with a stored award id are refreshed through $0 singleton GETs; pairs
    without one go through the credit-priced pipe-OR match phase, gated by
    openalex_budget_ok() before every request. Only attempted pairs are
    stamped: a match pair the budget gate never reached stays unstamped
    and retries next night, instead of a NULL-payload row hiding it for
    the TTL. Every attempted pair (matched or not) re-stamps
    harvested_at, so reruns within the TTL window fetch nothing; pairs
    whose requests errored keep their old stamp and retry next run.
    Idempotent; raw payloads land in source_records via IngestSession.
    Stats name the sweep's shape."""
    stats: dict[str, Any] = {
        "pairs_total": 0,
        "refresh_targets": 0,
        "refreshed": 0,
        "match_targets": 0,
        "matched": 0,
        "unmatched": 0,
        "match_requests": 0,
        "rows_upserted": 0,
    }

    eligible = await session.scalar(
        text(
            "select count(*) from (select distinct funder_openalex_id, award "
            "from work_funders where award ~ :pattern) d"
        ),
        {"pattern": AWARD_RE},
    )
    stats["pairs_total"] = int(eligible or 0)
    if not stats["pairs_total"]:
        raise RuntimeError("funder_awards harvest: zero eligible award pairs in work_funders")

    ingest = IngestSession(session)
    await ingest.start_run("openalex", "award", "funder_awards", {"via": "funder_award_id"})
    cutoff = datetime.now(UTC) - timedelta(days=max(ttl_days, 0))
    pairs = await _select_pairs(session, cutoff)
    if not pairs:
        # Quiet night: the run still closes completed, so the freshness
        # table never ages the source past its nightly promise.
        logger.info("funder_awards harvest: every stored pair was checked within %d days", ttl_days)
        final = await ingest.finish_run("completed", dict(stats))
        await session.commit()
        return final

    client_kwargs: dict[str, Any] = {}
    if api_key := get_settings().openalex_api_key:
        client_kwargs["api_key"] = api_key
    if contact := get_settings().contact_email:
        client_kwargs["mailto"] = contact

    refreshed: dict[tuple[str, str], Any] = {}
    matched: dict[tuple[str, str], Any] = {}
    # Match pairs whose list request actually ran (the budget gate passed
    # for their chunk): only these may land a checked-and-missing row.
    attempted_match: set[tuple[str, str]] = set()

    async with OpenAlexClient(**client_kwargs) as client:
        # Refresh: pairs with a stored G-id, free singleton GETs.
        known = [(key, gid) for key, gid in pairs.items() if gid]
        stats["refresh_targets"] = len(known)
        gid_to_key = {gid: key for key, gid in known}
        for at in range(0, len(known), REFRESH_CHUNK):
            chunk_no = at // REFRESH_CHUNK + 1
            try:
                payloads = await _refresh_chunk(
                    client, ingest, [gid for _, gid in known[at : at + REFRESH_CHUNK]], stats
                )
                for gid, payload in payloads.items():
                    if (key := gid_to_key.get(gid)) is not None:
                        refreshed[key] = payload
            except Exception as exc:
                raise RuntimeError(f"refresh: chunk {chunk_no}: {exc}") from exc
            if chunk_no % PROGRESS_EVERY == 0:
                logger.info(
                    "harvest_funder_awards: refresh chunk %d refreshed=%d errors=%d",
                    chunk_no,
                    len(refreshed),
                    stats.get("refresh_errors", 0),
                )

        # Match: pairs without a G-id, one credit-priced list request per
        # 100 award numbers of one funder.
        unknown = [key for key, gid in pairs.items() if not gid]
        stats["match_targets"] = len(unknown)
        by_funder: dict[str, list[str]] = {}
        for funder_id, award in unknown:
            by_funder.setdefault(funder_id, []).append(award)
        for funder_id, award_ids in sorted(by_funder.items()):
            if stats.get("openalex_reserve_stop"):
                break
            for no, at in enumerate(range(0, len(award_ids), MATCH_CHUNK), start=1):
                if stats.get("openalex_reserve_stop"):
                    break
                chunk = award_ids[at : at + MATCH_CHUNK]
                requests_before = int(stats.get("match_requests", 0))
                try:
                    payloads = await _match_chunk(client, ingest, funder_id, chunk, stats)
                except Exception as exc:
                    raise RuntimeError(f"match: funder {funder_id} chunk {no}: {exc}") from exc
                if int(stats.get("match_requests", 0)) > requests_before:
                    # The gate passed and the request ran: every number in
                    # the batch was checked, answered or not.
                    attempted_match.update((funder_id, award) for award in chunk)
                for award in chunk:
                    if (payload := payloads.get(award)) is not None:
                        matched[(funder_id, award)] = payload
                if no % PROGRESS_EVERY == 0:
                    logger.info(
                        "harvest_funder_awards: funder %s chunk %d/%d matched=%d",
                        funder_id,
                        no,
                        (len(award_ids) + MATCH_CHUNK - 1) // MATCH_CHUNK,
                        len(matched),
                    )

    stats["refreshed"] = len(refreshed)
    stats["matched"] = len(matched)
    stats["unmatched"] = len(unknown) - len(matched)

    rows: list[dict[str, Any]] = []
    stats["gate_skipped"] = 0
    for key in pairs:
        funder_id, award = key
        payload = refreshed.get(key) or matched.get(key)
        row = dict.fromkeys(PAYLOAD_COLS)
        if payload:
            row.update(award_row(payload))
        elif key in attempted_match:
            # Checked-and-missing: the request ran and no award carries
            # this number. The NULL-payload row records the check so the
            # pair leaves the sweep until the TTL expires.
            pass
        elif pairs[key]:
            # A refresh target whose GET errored (or 404ed): leave the
            # stored row and its stamp alone so it retries next run
            # instead of wiping its fields and stalling for the TTL.
            stats["refresh_skipped"] = int(stats.get("refresh_skipped", 0)) + 1
            continue
        else:
            # Budget gate never reached this match pair: no row, so it is
            # selected again next night (C1: an unstamped pair must not
            # be hidden behind a fresh harvested_at).
            stats["gate_skipped"] += 1
            continue
        # Every row carries every column: a multi-row INSERT renders a
        # placeholder (not NULL) for keys a sibling dict omits.
        rows.append(
            {
                "funder_openalex_id": funder_id,
                "award": award,
                **row,
                "openalex_award_id": _bare_id(_field(payload, "id")) if payload else pairs[key],
            }
        )
    try:
        stats["rows_upserted"] = await _upsert(session, rows)
        await ingest.commit()
    except Exception as exc:
        raise RuntimeError(f"upsert: {len(rows)} rows: {exc}") from exc

    top = (
        await session.execute(
            text(
                """
                select f.funder_openalex_id, count(*) as awards,
                       count(*) filter (where f.amount is not null) as with_amounts
                from funder_awards f
                group by 1 order by with_amounts desc limit 5
                """
            )
        )
    ).all()
    stats["top_funders"] = [
        {
            "funder_openalex_id": r.funder_openalex_id,
            "awards": int(r.awards),
            "with_amounts": int(r.with_amounts),
        }
        for r in top
    ]
    logger.info("harvest_funder_awards: %s", stats)
    # Finalize after the upsert so a mid-run crash cannot leave a
    # "completed" run whose rows rolled back.
    final = await ingest.finish_run("completed", dict(stats))
    await session.commit()
    return final
