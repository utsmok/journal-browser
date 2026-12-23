"""JCT /calculate second opinion (JB-15 part 2).

OJB's own four-route engine answers first (services/compliance.py);
this module adds the Journal Checker Tool's own verdict as a separate,
never-merged field. Answers are fetched through bibliofabric's
JctClient.calculate() and stored raw in jct_calculations, keyed by
(issn_l, jct funder id, ror) exactly as the query was sent. The monthly
prefill (jobs/harvest_jct_calculate.py) covers NWO and Horizon Europe
across the institution's published-in journals; on the compliance
endpoint every other mapped funder fills cache-on-miss.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from bibliofabric.jct import JctCalculation as JctAnswer
from bibliofabric.jct import JctClient
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Institution, JctCalculation, JiscFunder
from ..schemas import (
    ComplianceStatus,
    JctRouteVerdictOut,
    JctSecondOpinionOut,
)
from .compliance import ComplianceJournalInput, evaluate_compliance, load_compliance_inputs

logger = logging.getLogger(__name__)

#: OPF (jisc_funders) id -> the JCT funder id that covers it, matched by
#: name between journalcheckertool.org/funder-ids/ and jisc_funders
#: (checked 2026-12-20). Several OPF funders share one JCT id: the UKRI
#: councils and Horizon Europe with its ERC. JCT ids OPF does not list
#: (Quebec, INFN, NCN, Zambia, TDR) and OPF funders JCT does not list
#: (ZonMw, ...) are absent; an unmapped funder gets no second opinion.
JCT_FUNDER_IDS: dict[int, str] = {
    13: "austriansciencefundfwf",
    24: "howardhughesmedicalinstitutehhmi",
    25: "swissnationalsciencefoundationsnsf",
    30: "frenchnationalresearchagencyanr",
    452: "formassweden",
    455: "fortesweden",
    459: "netherlandsorganisationforscientificresearchnwo",
    695: "wellcome",
    698: "unitedkingdomresearchinnovationukri",
    705: "unitedkingdomresearchinnovationukri",
    709: "unitedkingdomresearchinnovationukri",
    716: "unitedkingdomresearchinnovationukri",
    717: "unitedkingdomresearchinnovationukri",
    722: "unitedkingdomresearchinnovationukri",
    726: "unitedkingdomresearchinnovationukri",
    763: "europeancommissionhorizoneuropeframeworkprogramme",
    903: "worldhealthorganizationwho",
    961: "billmelindagatesfoundation",
    1109: "foundationforscienceandtechnology",
    1155: "luxembourgnationalresearchfundfnr",
    1177: "unitedkingdomresearchinnovationukri",
    1248: "academyoffinlandaka",
    1267: "unitedkingdomresearchinnovationukri",
    1285: "aligningscienceacrossparkinsonsasap",
    1286: "slovenianresearchandinnovationagency",
    1287: "highercouncilforscienceandtechnologyhcstjordan",
    1291: "templetonworldcharityfoundationtwcf",
    1292: "unitedkingdomresearchinnovationukri",
    1296: "vinnovasweden",
    1361: "nationalhealthandmedicalresearchcouncil",
    1369: "southafricanmedicalresearchcouncilsamrc",
    1389: "europeancommissionhorizoneuropeframeworkprogramme",
    1390: "sciencefoundationirelandsfi",
}

#: The monthly prefill's funders (jb-15d): NWO, European Commission
#: [Horizon Europe]. Every other mapped funder fills cache-on-miss.
PREFILL_FUNDER_IDS: tuple[int, ...] = (459, 763)

#: Session-level advisory lock key for a whole prefill run
#: (cited_works.acquire_run_lock): a second run exits instead of doubling
#: JCT's request rate. 7_340_002 cited-works, _003 funder_links, _004
#: openaire links.
RUN_LOCK_KEY = 7_340_005

#: One live on-demand call at a time: the client paces itself at one
#: request per second, so page-view misses must not stack into parallel
#: request streams against JCT's undocumented limit. A miss that finds the
#: lock taken answers null at once instead of waiting, because every
#: waiting request would hold its database connection.
_FETCH_LOCK = asyncio.Lock()
#: A live call that takes longer counts as failed.
FETCH_TIMEOUT_S = 5.0
#: A failed call is not repeated for the same pair for this long, so an
#: outage at JCT does not turn every page view into a timeout.
FAILED_RETRY_AFTER_S = 3600
#: Most pairs remembered as failed; the oldest entry goes first.
_FAILED_CAP = 10_000
_failed: dict[tuple[str, str, str], float] = {}

_JCT_SITE = "https://journalcheckertool.org/"
_ROR_PREFIX = "https://ror.org/"

#: Local route keys JCT also reports; anything else in a JCT answer is
#: skipped rather than breaking the response.
_ROUTE_KEYS: set[str] = {"fully_oa", "ta", "self_archiving", "tj"}


def ror_id(ror: str | None) -> str:
    """The bare ROR id as the /calculate query carries it; "" when unset."""
    if not ror:
        return ""
    clean = ror.strip()
    return clean[len(_ROR_PREFIX) :].lstrip("/") if clean.startswith(_ROR_PREFIX) else clean


def deep_link(issn_l: str, jct_funder: str, ror: str) -> str:
    """JCT's own page with the same query prefilled: it reads
    ?issn=&funder=&ror= on load."""
    params = f"issn={issn_l}&funder={jct_funder}"
    if ror:
        params += f"&ror={ror}"
    return f"{_JCT_SITE}?{params}"


def route_status(compliant: Any) -> ComplianceStatus:
    """Map a JCT per-route verdict ("yes" / "no" / anything undetermined)."""
    if compliant == "yes":
        return "compliant"
    if compliant == "no":
        return "non-compliant"
    return "cannot tell"


def overall_verdict(compliant: bool | None) -> ComplianceStatus:
    """JCT's overall boolean as a three-state verdict; null means no
    route confirmed compliance, which is what "cannot tell" says."""
    if compliant is True:
        return "compliant"
    if compliant is False:
        return "non-compliant"
    return "cannot tell"


def cast_verdict(verdict: str) -> ComplianceStatus:
    """Guard the stored three-state string against schema drift."""
    return verdict if verdict in ("compliant", "non-compliant", "cannot tell") else "cannot tell"


async def store_calculation(
    session: AsyncSession, issn_l: str, jct_funder: str, ror: str, answer: JctAnswer
) -> None:
    """Upsert one answer, keyed by the query as it was sent."""
    stmt = pg_insert(JctCalculation).values(
        issn_l=issn_l,
        jct_funder=jct_funder,
        ror=ror,
        raw=answer.model_dump(mode="json"),
        compliant=answer.compliant,
        verdict=overall_verdict(answer.compliant),
        fetched_at=datetime.now(UTC),
    )
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=["issn_l", "jct_funder", "ror"],
            set_={
                "raw": stmt.excluded.raw,
                "compliant": stmt.excluded.compliant,
                "verdict": stmt.excluded.verdict,
                "fetched_at": stmt.excluded.fetched_at,
            },
        )
    )


def second_opinion(row: JctCalculation) -> JctSecondOpinionOut:
    """The API field for a stored row: per-route verdicts parsed from the
    raw answer, plus the deep link back to JCT's own check."""
    routes = [
        JctRouteVerdictOut(
            route=r["route"],
            status=route_status(r.get("compliant")),
        )
        for r in row.raw.get("results") or []
        if isinstance(r, dict) and isinstance(r.get("route"), str)
    ]
    return JctSecondOpinionOut(
        verdict=cast_verdict(row.verdict),
        compliant=row.compliant,
        routes=routes,
        fetched_at=row.fetched_at,
        url=deep_link(row.issn_l, row.jct_funder, row.ror),
    )


async def get_second_opinion(
    session: AsyncSession,
    institution: Institution,
    issn_l: str,
    funder_id: int,
) -> JctSecondOpinionOut | None:
    """The JCT answer for this journal and funder, for the compliance
    endpoint. A stored row answers at once. A miss is fetched live for
    the funders the monthly prefill does not cover, and answers None
    when another live call runs, when this pair failed within the last
    hour, or when the fetch fails (the endpoint's own verdict is
    unaffected)."""
    jct_funder = JCT_FUNDER_IDS.get(funder_id)
    if jct_funder is None:
        return None
    key = (issn_l, jct_funder, ror_id(institution.ror))
    row = await session.get(JctCalculation, key)
    if row is not None:
        return second_opinion(row)
    # Nothing awaits between the check and acquire, so the lock is taken
    # without ever waiting for it.
    if _FETCH_LOCK.locked() or _failed_recently(key):
        return None
    await _FETCH_LOCK.acquire()
    try:
        # The connection goes back to the pool for the network wait. The
        # rows the session loaded stay usable: the app's sessions do not
        # expire on commit.
        await session.commit()
        try:
            async with JctClient(mailto=get_settings().contact_email) as client:
                answer = await asyncio.wait_for(
                    client.calculate(issn=issn_l, funder=jct_funder, ror=key[2] or None),
                    FETCH_TIMEOUT_S,
                )
        except Exception as exc:
            logger.warning(
                "jct_calculate: live fetch failed for %s / %s: %s: %s",
                issn_l,
                jct_funder,
                type(exc).__name__,
                exc,
            )
            _remember_failure(key)
            return None
        await store_calculation(session, issn_l, jct_funder, key[2], answer)
        await session.commit()
        row = await session.get(JctCalculation, key)
        return second_opinion(row) if row is not None else None
    finally:
        _FETCH_LOCK.release()


def _failed_recently(key: tuple[str, str, str]) -> bool:
    until = _failed.get(key)
    return until is not None and until > time.monotonic()


def _remember_failure(key: tuple[str, str, str]) -> None:
    now = time.monotonic()
    for stale in [pair for pair, until in _failed.items() if until <= now]:
        del _failed[stale]
    while len(_failed) >= _FAILED_CAP:
        del _failed[next(iter(_failed))]
    _failed[key] = now + FAILED_RETRY_AFTER_S


async def compare_with_local(
    session: AsyncSession,
    institution: Institution,
    funder_ids: tuple[int, ...],
    inputs: list[ComplianceJournalInput],
) -> dict[str, Any]:
    """Cross-check every stored JCT answer of this institution against
    the local engine, overall and per route. The body of the prefill's
    report (jobs/harvest_jct_calculate.py --report)."""
    funders = list(
        (await session.execute(select(JiscFunder).where(JiscFunder.id.in_(funder_ids)))).scalars()
    )
    by_issn = {inp.issn_l: inp for inp in inputs}
    slug_of = {f.id: JCT_FUNDER_IDS[f.id] for f in funders if f.id in JCT_FUNDER_IDS}
    rows = (
        await session.execute(
            select(JctCalculation).where(
                JctCalculation.ror == ror_id(institution.ror),
                JctCalculation.jct_funder.in_(set(slug_of.values())),
            )
        )
    ).scalars()

    verdict_counts: dict[str, dict[str, int]] = {"jct": {}, "local": {}}
    route_agree: dict[str, int] = dict.fromkeys(_ROUTE_KEYS, 0)
    route_disagree: dict[str, int] = dict.fromkeys(_ROUTE_KEYS, 0)
    disagreements: list[dict[str, Any]] = []
    compared = agreed = 0
    for row in rows:
        inp = by_issn.get(row.issn_l)
        if inp is None:
            continue
        funder = next((f for f in funders if slug_of.get(f.id) == row.jct_funder), None)
        if funder is None:
            continue
        local = evaluate_compliance(funder.id, funder.name, funder.publications_policy, inp)
        jct_overall = cast_verdict(row.verdict)
        jct_routes = {
            str(r["route"]): route_status(r.get("compliant"))
            for r in row.raw.get("results") or []
            if isinstance(r, dict) and isinstance(r.get("route"), str)
        }
        local_routes = {r.route: r.status for r in local.routes}
        compared += 1
        for label, status in (("jct", jct_overall), ("local", local.overall_status)):
            verdict_counts[label][status] = verdict_counts[label].get(status, 0) + 1
        for key in sorted(_ROUTE_KEYS):
            if local_routes.get(key) == jct_routes.get(key):
                route_agree[key] += 1
            else:
                route_disagree[key] += 1
        if jct_overall != local.overall_status or any(
            local_routes.get(key) != jct_routes.get(key) for key in _ROUTE_KEYS
        ):
            disagreements.append(
                {
                    "issn_l": row.issn_l,
                    "funder_id": funder.id,
                    "jct_funder": row.jct_funder,
                    "local": {"overall": local.overall_status, "routes": local_routes},
                    "jct": {
                        "overall": jct_overall,
                        "routes": jct_routes,
                        "fetched_at": row.fetched_at.isoformat(),
                    },
                }
            )
        agreed += jct_overall == local.overall_status
    return {
        "pairs_compared": compared,
        "overall_agree": agreed,
        "agreement_rate": round(agreed / compared, 4) if compared else None,
        "verdict_counts": verdict_counts,
        "route_agree": route_agree,
        "route_disagree": route_disagree,
        "disagreements": disagreements,
    }


class CalculatesJct(Protocol):
    """What prefill_calculations needs from a client; tests stub it."""

    async def calculate(self, *, issn: str, funder: str, ror: str | None = None) -> JctAnswer: ...


async def prefill_calculations(
    session: AsyncSession,
    institution: Institution,
    client: CalculatesJct,
    *,
    funder_ids: tuple[int, ...] = PREFILL_FUNDER_IDS,
    ttl_days: int = 35,
    limit: int | None = None,
    batch_size: int = 100,
) -> dict[str, Any]:
    """Fetch and store JCT answers for the institution's published-in
    journals whose (journal, funder) rows are missing or older than the
    TTL, oldest first. Commits per batch, and fails loudly when most
    fetches error (the links-job pattern): a broken route must not grind
    through 20,000 calls. compare_with_local builds the report after.
    """
    slugs: dict[int, str] = {}
    for funder_id in funder_ids:
        slug = JCT_FUNDER_IDS.get(funder_id)
        if slug is None:
            logger.warning("jct_calculate: funder %s has no JCT id; skipped", funder_id)
        else:
            slugs[funder_id] = slug
    stats: dict[str, Any] = {
        "institution": institution.code or str(institution.id),
        "journals_universe": 0,
        "fetches_due": 0,
        "fetches_attempted": 0,
        "fetches_stored": 0,
        "fetch_errors": 0,
    }
    if not slugs:
        return stats

    ror = ror_id(institution.ror)
    inputs = await load_compliance_inputs(session, institution.id, only_inst_works=True)
    stats["journals_universe"] = len(inputs)
    issn_ls = [inp.issn_l for inp in inputs]

    stamps: dict[tuple[str, str], datetime | None] = {}
    for at in range(0, len(issn_ls), 5_000):
        rows = (
            await session.execute(
                select(
                    JctCalculation.issn_l, JctCalculation.jct_funder, JctCalculation.fetched_at
                ).where(
                    JctCalculation.ror == ror,
                    JctCalculation.jct_funder.in_(set(slugs.values())),
                    JctCalculation.issn_l.in_(issn_ls[at : at + 5_000]),
                )
            )
        ).all()
        for issn_l, slug, stamp in rows:
            stamps[(issn_l, slug)] = stamp

    cutoff = datetime.now(UTC) - timedelta(days=max(ttl_days, 0))
    due = [
        (issn_l, slug)
        for issn_l in issn_ls
        for slug in slugs.values()
        if _is_due(stamps.get((issn_l, slug)), cutoff)
    ]
    due.sort(key=lambda p: (stamps.get(p) is not None, stamps.get(p) or cutoff, p[0], p[1]))
    if limit is not None:
        due = due[:limit]
    stats["fetches_due"] = len(due)
    if not due:
        return stats

    for batch_no, at in enumerate(range(0, len(due), batch_size), start=1):
        batch = due[at : at + batch_size]
        errored = 0
        last_error = None
        for issn_l, slug in batch:
            try:
                answer = await client.calculate(issn=issn_l, funder=slug, ror=ror or None)
            except Exception as exc:
                # An unstamped journal retries on the next run.
                errored += 1
                stats["fetch_errors"] += 1
                last_error = f"{type(exc).__name__}: {exc}"[:200]
                continue
            await store_calculation(session, issn_l, slug, ror, answer)
            stats["fetches_attempted"] += 1
            stats["fetches_stored"] += 1
        await session.commit()
        if errored:
            logger.warning(
                "jct_calculate: batch %d: %d/%d fetches errored", batch_no, errored, len(batch)
            )
        if stats["fetch_errors"] > stats["fetches_attempted"]:
            # Most fetches failing is a broken route, not bad ISSNs: fail
            # the run so the scheduler alerts instead of grinding on.
            stats["error"] = last_error
            raise RuntimeError(
                f"jct_calculate: {stats['fetch_errors']} of "
                f"{stats['fetch_errors'] + stats['fetches_attempted']} fetches errored; "
                f"last: {last_error}"
            )
        if batch_no % 10 == 0:
            logger.info("jct_calculate: batch %d: %s", batch_no, stats)
    return stats


def _is_due(stamp: datetime | None, cutoff: datetime) -> bool:
    return stamp is None or stamp < cutoff
