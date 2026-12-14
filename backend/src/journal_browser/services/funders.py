"""Funder list/detail support: UT-work attribution from work_funders.

The work_funders tables may not exist yet; every read checks to_regclass
first and degrades to zeros ("harvest pending") instead of 500ing. Raw
SQL for the count paths: the gates are one shared fragment, and the
canon-link reads predate the WorkFunder ORM model."""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import EXCLUDED_WORK_TYPES, get_settings
from ..identifiers import bare_openalex_id
from ..models import (
    FunderAward,
    FunderLink,
    Institution,
    JiscFunder,
    OpenaireFunder,
    OpenaireFunderStream,
    OpenalexFunder,
    WorkFunder,
)
from ..queries import cache_epoch
from .cache import SNAPSHOT_CACHE, SNAPSHOT_TTL, cache_fetch, cache_put, digest
from .works_query import YEAR_BUCKETS, empty_year_buckets


@dataclass(slots=True)
class FunderCanon:
    """Canon links for the jisc funders, resolved from funder_links.

    aliases: jisc id -> extra searchable names (OpenAlex display name,
    OpenAIRE short name); bare_ids: jisc id -> bare OpenAlex ids whose
    works count for the record (one ROR can map to several programme
    twins, see programme_ids); whole_ids: jisc id -> the ones that stand
    for the funder itself, set only where programme records share its
    ROR; openaire: jisc id -> OpenAIRE identity block."""

    aliases: dict[int, list[str]]
    bare_ids: dict[int, set[str]]
    whole_ids: dict[int, set[str]]
    openaire: dict[int, dict[str, Any]]


#: A parenthesised label that closes a Jisc funder name.
_LABEL_RE = re.compile(r"\(([^()]*)\)\s*$")


def _tokens(text: str | None) -> frozenset[str]:
    """Lower-cased tokens of a name. A run that mixes letters and digits
    also yields its letter part and its digit part ("H2020" -> h2020,
    2020), so the label "Horizon 2020" meets the OpenAlex spelling
    "H2020". Tokens of one character are dropped."""
    tokens: set[str] = set()
    for run in re.findall(r"[^\W_]+", (text or "").lower()):
        tokens.add(run)
        tokens.update(re.findall(r"\d+|[^\W\d_]+", run))
    return frozenset(token for token in tokens if len(token) > 1)


def programme_ids(
    records: Mapping[int, str | None], twins: Mapping[str, str | None]
) -> tuple[dict[int, set[str]], dict[int, set[str]]]:
    """Bare OpenAlex ids that describe each Jisc record, for records that
    share one ROR, and the ones that stand for the funder as a whole.
    `records` maps jisc id -> name, `twins` maps bare OpenAlex id ->
    display name.

    Jisc keeps one record per funding programme for some funders, all
    with the same ROR ("European Research Council", "European Research
    Council (FP7)", "... (Horizon 2020)"), and OpenAlex keeps one funder
    per programme ("FP7 Ideas: European Research Council"). Linked by ROR
    alone, every record gets every twin, and the parent shows the same
    works as each of its programmes.

    A record whose name ends in a parenthesised label is a programme
    record, and a twin whose name contains a token of that label belongs
    to it. The label counts only when some twin names it.

    The records that stand for the funder as a whole are those without
    a label. Where there is none, they are the records whose label no
    twin names: Jisc keeps one record per assessment exercise for some
    funders ("Research England (UKRI)", "(REF 2021)") and they are one
    funder. A labelled record next to an unlabelled one keeps only what
    its own Funder Registry id links to when no twin names its
    programme ("European Research Council (Horizon Europe)": OpenAlex
    has no ERC funder for it).

    Whole records get every twin, so the parent stays the sum of its
    programmes. The second result is empty until some twin is claimed;
    then it holds, per whole record, the twins no programme claimed.
    That is the funder itself, the one to link to."""
    labels: dict[int, frozenset[str]] = {}
    for fid, name in records.items():
        match = _LABEL_RE.search(name or "")
        if match and (label := _tokens(match.group(1))):
            labels[fid] = label
    names: dict[str, list[int]] = {}
    for bare, twin in twins.items():
        twin_tokens = _tokens(twin)
        names[bare] = [
            fid
            for fid, label in labels.items()
            if label <= twin_tokens
            or any(any(ch.isdigit() for ch in tok) for tok in (label & twin_tokens))
        ]
    split_off = {fid for owners in names.values() for fid in owners}
    unlabelled = [fid for fid in records if fid not in labels]
    whole = unlabelled or [fid for fid in records if fid not in split_off]
    out: dict[int, set[str]] = {fid: set() for fid in records}
    for bare, owners in names.items():
        for fid in [*whole, *owners] or list(records):
            out[fid].add(bare)
    unclaimed = {bare for bare, owners in names.items() if not owners}
    as_whole = {fid: out[fid] & unclaimed for fid in whole} if split_off else {}
    return out, as_whole


async def canon_links(session: AsyncSession) -> FunderCanon:
    """One join over funder_links (migration 0050) -> all canon data.

    funder_links may not exist yet (fresh DB before 0050): degrade to
    empty so the funders endpoints still serve names and policies. Link
    rows written before migration 0005 carry the OpenAlex id with its
    https://openalex.org/ prefix; both sides of the join are stripped.
    EXTRA_ALIASES covers official names the linked rows never carry: the
    NWO row (jisc 459) stores only the Dutch name, while its English
    name ("Dutch Research Council") and acronym never appear in any
    linked source, so searching them misses the Netherlands' main
    funder."""
    extra_aliases: dict[int, list[str]] = {
        459: ["Dutch Research Council", "NWO"],
    }
    cache_key = ("funder_canon_links", await cache_epoch(session))
    hit = await cache_fetch(SNAPSHOT_CACHE, cache_key, SNAPSHOT_TTL)
    if hit is not None:
        return hit
    exists = bool(
        await session.scalar(text("select to_regclass('public.funder_links') is not null"))
    )
    if not exists:
        return FunderCanon(aliases={}, bare_ids={}, whole_ids={}, openaire={})
    rows = (
        await session.execute(
            select(
                FunderLink.funder_id,
                FunderLink.source,
                FunderLink.source_id,
                FunderLink.via,
                JiscFunder.name.label("jisc_name"),
                JiscFunder.ror.label("jisc_ror"),
                OpenalexFunder.display_name,
                OpenaireFunder.short_name,
                OpenaireFunder.name.label("oa_name"),
                OpenaireFunder.jurisdiction,
                OpenaireFunder.website_url,
            )
            .select_from(FunderLink)
            .join(JiscFunder, JiscFunder.id == FunderLink.funder_id)
            .outerjoin(
                OpenalexFunder,
                (FunderLink.source == "openalex")
                & (
                    bare_openalex_id(OpenalexFunder.openalex_id)
                    == bare_openalex_id(FunderLink.source_id)
                ),
            )
            .outerjoin(
                OpenaireFunder,
                (FunderLink.source == "openaire")
                & (OpenaireFunder.openaire_id == FunderLink.source_id),
            )
            .order_by(FunderLink.funder_id, FunderLink.via)
        )
    ).all()
    canon = FunderCanon(aliases={}, bare_ids={}, whole_ids={}, openaire={})
    # Streams ride along keyed by openaire id; attached to the funder
    # blocks below (top funding-level-0 facets with project counts).
    stream_rows = (
        await session.execute(
            select(OpenaireFunderStream).order_by(
                OpenaireFunderStream.funder_openaire_id, OpenaireFunderStream.n_projects.desc()
            )
        )
    ).scalars()
    streams_by_id: dict[str, list[dict[str, Any]]] = {}
    for st in stream_rows:
        streams_by_id.setdefault(st.funder_openaire_id, []).append(
            {"level0_id": st.level0_id, "name": st.name, "n_projects": st.n_projects}
        )
    # OpenAlex twins: fundref links are exact per record; ror links wait
    # for the programme split, grouped by the ROR they came through. A
    # record without a ROR has nobody to share twins with, so its links
    # stay exact too.
    names: dict[int, str | None] = {}
    ror_twins: dict[str, dict[str, str | None]] = defaultdict(dict)
    ror_by_fid: dict[int, str] = {}
    ids: dict[int, set[str]] = defaultdict(set)
    twin_names: dict[str, str] = {}
    seen_alias: set[tuple[int, str]] = set()
    for (
        fid,
        source,
        sid,
        via,
        jisc_name,
        jisc_ror,
        display_name,
        short_name,
        oa_name,
        jurisdiction,
        website_url,
    ) in rows:
        if source == "openalex":
            bare = str(sid).rsplit("/", 1)[-1]
            names[fid] = jisc_name
            if via == "ror" and jisc_ror is not None:
                ror_by_fid[fid] = jisc_ror
                ror_twins[jisc_ror][bare] = display_name
            else:
                ids[fid].add(bare)
            if display_name:
                twin_names[bare] = display_name
            continue
        canon.openaire.setdefault(
            fid,
            {
                "openaire_id": sid,
                "name": oa_name,
                "short_name": short_name,
                "jurisdiction": jurisdiction,
                "website_url": website_url,
                "streams": streams_by_id.get(sid, []),
            },
        )
        if short_name and (fid, short_name) not in seen_alias:
            seen_alias.add((fid, short_name))
            canon.aliases.setdefault(fid, []).append(short_name)
    fids_by_ror: dict[str, set[int]] = defaultdict(set)
    for fid, ror in ror_by_fid.items():
        fids_by_ror[ror].add(fid)
    for ror, fids in fids_by_ror.items():
        split, as_whole = programme_ids({fid: names[fid] for fid in fids}, ror_twins[ror])
        for fid, bares in split.items():
            ids[fid].update(bares)
        canon.whole_ids.update(as_whole)
    for fid, bares in ids.items():
        canon.bare_ids[fid] = bares
        for bare in sorted(bares):
            name = twin_names.get(bare)
            if name and name not in canon.aliases.setdefault(fid, []):
                canon.aliases[fid].append(name)
    for fid, extra in extra_aliases.items():
        for name in extra:
            if name not in canon.aliases.setdefault(fid, []):
                canon.aliases[fid].append(name)
    cache_put(SNAPSHOT_CACHE, cache_key, canon)
    return canon


async def _work_funders_ready(session: AsyncSession) -> bool:
    return bool(await session.scalar(text("select to_regclass('public.work_funders') is not null")))


#: SQL twin of works_query.work_type_not_excluded for the raw work_funders
#: queries: the normalized work type must not be one of the
#: never-journal-output types, or the count leaves the works population
#: every sibling count shares.
_TYPE_NORM_SQL = (
    "lower(replace(replace(coalesce(w.work_type, ''), 'info:eu-repo/semantics/', ''), '-', ''))"
)

#: Shared works gates for every funder work count: not retired,
#: journal-output types, and inside the institution's data window (an
#: explicit clamped year range replaces the bounds). Everything rides the
#: works join so unscoped and scoped callers describe one population.
_WORKS_JOIN_SQL = (
    " join works w on w.institution_id = wf.institution_id and w.pure_uuid = wf.pure_uuid"
    " and w.retired_at is null"
    " and w.year >= :wlo and w.year <= :whi"
    f" and {_TYPE_NORM_SQL} <> all(cast(:excluded_types as text[]))"
)


def _window_bounds(institution: Institution, year_range: tuple[int, int] | None) -> tuple[int, int]:
    if year_range is not None:
        return year_range
    return (
        institution.data_window_start,
        institution.data_window_end if institution.data_window_end is not None else 9999,
    )


def _gate_params(institution_id: int, wlo: int, whi: int) -> dict[str, Any]:
    return {
        "i": institution_id,
        "wlo": wlo,
        "whi": whi,
        "excluded_types": sorted(EXCLUDED_WORK_TYPES),
    }


async def _ut_work_counts_yearly(
    session: AsyncSession, institution: Institution
) -> dict[str, dict[int, int]]:
    """Gated UT works per raw work_funders funder id per year over the
    institution's full data window. Each work has exactly one year, so
    COUNT(DISTINCT pure_uuid) is strictly additive across years and any
    range folds exactly from this one cached query."""
    cache_key = ("funder_work_counts_yearly_v1", institution.id, await cache_epoch(session))
    hit = await cache_fetch(SNAPSHOT_CACHE, cache_key, SNAPSHOT_TTL)
    if hit is not None:
        return hit
    rows = await session.execute(
        text(
            "select wf.funder_openalex_id, w.year, count(distinct wf.pure_uuid) as n"
            " from work_funders wf"
            + _WORKS_JOIN_SQL
            + " where wf.institution_id = :i group by 1, 2"
        ),
        _gate_params(institution.id, *_window_bounds(institution, None)),
    )
    out: dict[str, dict[int, int]] = {}
    for fid, year, n in rows:
        bare = str(fid).rsplit("/", 1)[-1]
        by_year = out.setdefault(bare, {})
        by_year[int(year)] = by_year.get(int(year), 0) + int(n)
    cache_put(SNAPSHOT_CACHE, cache_key, out)
    return out


async def ut_work_counts(
    session: AsyncSession, institution: Institution, year_range: tuple[int, int] | None = None
) -> dict[str, int]:
    """Gated UT works per bare funder id, folded from the per-year index
    (_ut_work_counts_yearly) over the requested years: distinct counts
    are additive across years because each work has exactly one year.
    year_range None keeps the institution's default window. Keys are bare
    OpenAlex ids (no https://openalex.org/ prefix); work_funders stores
    whatever the grants payload carried, so normalize both sides.
    The counts stay per id for the display-twin pick only — the served
    n_ut_works comes from ut_funder_work_counts, which dedupes works
    across a funder's twin-id set."""
    if not await _work_funders_ready(session):
        return {}
    yearly = await _ut_work_counts_yearly(session, institution)
    lo, hi = _window_bounds(institution, year_range)
    out: dict[str, int] = {}
    for fid, by_year in yearly.items():
        bare = str(fid).rsplit("/", 1)[-1]
        n = sum(count for year, count in by_year.items() if lo <= year <= hi)
        if n:
            out[bare] = out.get(bare, 0) + n
    return out


async def _ut_funder_work_counts_yearly(
    session: AsyncSession, institution: Institution, pairs: list[tuple[int, str]]
) -> dict[int, dict[int, int]]:
    """Distinct gated UT works per canon funder id per year across its
    twin-id set (one work crediting two twins of the same funder counts
    once per year); additive across years like _ut_work_counts_yearly."""
    cache_key = (
        "funder_union_counts_yearly_v1",
        institution.id,
        await cache_epoch(session),
        digest(pairs),
    )
    hit = await cache_fetch(SNAPSHOT_CACHE, cache_key, SNAPSHOT_TTL)
    if hit is not None:
        return hit
    params = _gate_params(institution.id, *_window_bounds(institution, None))
    params["fids"] = [fid for fid, _ in pairs]
    params["bares"] = [bare for _, bare in pairs]
    rows = await session.execute(
        text(
            "select m.fid, w.year, count(distinct wf.pure_uuid) as n"
            " from work_funders wf"
            + _WORKS_JOIN_SQL
            + " join unnest(cast(:fids as int[]), cast(:bares as text[])) as m(fid, bare)"
            " on wf.funder_openalex_id = m.bare where wf.institution_id = :i group by 1, 2"
        ),
        params,
    )
    out: dict[int, dict[int, int]] = {}
    for fid, year, n in rows:
        out.setdefault(int(fid), {})[int(year)] = int(n)
    cache_put(SNAPSHOT_CACHE, cache_key, out)
    return out


async def ut_funder_work_counts(
    session: AsyncSession,
    institution: Institution,
    bare_ids_by_funder: dict[int, set[str]],
    year_range: tuple[int, int] | None = None,
) -> dict[int, int]:
    """Distinct gated UT works per canon funder across its twin-id set,
    folded from the per-year index over the requested years: one work
    crediting two funding-stream twins of the same funder counts once
    (the per-id sum would double it — NWO's twin ids differed by 75
    works), and no work spans two years, so per-year distinct counts sum
    to the range's distinct count. Funders with no matching works stay
    out of the result; callers default to 0."""
    if not await _work_funders_ready(session):
        return {}
    pairs = [(fid, bare) for fid, ids in sorted(bare_ids_by_funder.items()) for bare in sorted(ids)]
    if not pairs:
        return {}
    yearly = await _ut_funder_work_counts_yearly(session, institution, pairs)
    lo, hi = _window_bounds(institution, year_range)
    out: dict[int, int] = {}
    for fid, by_year in yearly.items():
        n = sum(count for year, count in by_year.items() if lo <= year <= hi)
        if n:
            out[fid] = n
    return out


async def top_journals(
    session: AsyncSession,
    institution: Institution,
    openalex_funder_id: str | Iterable[str] | None,
    limit: int = 5,
    year_range: tuple[int, int] | None = None,
) -> list[dict[str, Any]]:
    """Journals with the most gated UT works crediting this funder (or
    set of twin OpenAlex funder ids), using the same works gates as
    ut_work_counts; an explicit year_range replaces the default window."""
    if openalex_funder_id is None:
        return []
    bares = (
        [openalex_funder_id]
        if isinstance(openalex_funder_id, str)
        else sorted({str(fid) for fid in openalex_funder_id if fid})
    )
    if not bares or not await _work_funders_ready(session):
        return []
    # Admin ignore-list (e.g. arXiv): an ignored journal is treated as
    # nonexistent everywhere else, so it must not top a funder's list.
    ignored = [i.upper() for i in get_settings().ignored_issns]
    params: dict[str, Any] = {
        **_gate_params(institution.id, *_window_bounds(institution, year_range)),
        "bares": bares,
        "l": limit,
    }
    ignored_clause = (
        " and (j.issn_l is null or upper(j.issn_l) != all(cast(:ignored as text[])))"
        if ignored
        else ""
    )
    if ignored:
        params["ignored"] = ignored
    sql = (
        "select j.title, j.issn_l, count(distinct wf.pure_uuid) as n"
        " from work_funders wf"
        + _WORKS_JOIN_SQL
        + " join journals j on j.issn_l = w.journal_issn_l"
        " where wf.institution_id = :i and wf.funder_openalex_id = any(cast(:bares as text[]))"
        + ignored_clause
        + " group by j.title, j.issn_l order by n desc, j.issn_l asc limit :l"
    )
    rows = await session.execute(text(sql), params)
    return [{"title": r[0], "issn_l": r[1], "n_works": int(r[2])} for r in rows]


async def works_by_year(
    session: AsyncSession,
    institution: Institution,
    bare_ids: set[str],
    year_range: tuple[int, int] | None = None,
) -> list[dict[str, Any]]:
    """Per-year OA status breakdown for distinct gated UT works crediting this funder."""
    if not await _work_funders_ready(session) or not bare_ids:
        return []
    params = {
        **_gate_params(institution.id, *_window_bounds(institution, year_range)),
        "bares": sorted(bare_ids),
    }
    sql = (
        "select w.year, w.oa_status, count(distinct wf.pure_uuid) as n"
        " from work_funders wf" + _WORKS_JOIN_SQL + " where wf.institution_id = :i"
        " and wf.funder_openalex_id = any(cast(:bares as text[]))"
        " group by w.year, w.oa_status"
    )
    rows = await session.execute(text(sql), params)
    by_year: dict[int, dict[str, int]] = {}
    for yr, oa_status, n in rows:
        if yr is None:
            continue
        year_int = int(yr)
        count = int(n or 0)
        bucket = by_year.setdefault(year_int, {"total": 0, **empty_year_buckets()})
        bucket["total"] += count
        if oa_status in YEAR_BUCKETS:
            bucket[oa_status] += count
    return [
        {
            "year": yr,
            "works_count": by_year[yr]["total"],
            "works_count_source": "pure_canon",
            **{f"oa_{status}": by_year[yr][status] for status in YEAR_BUCKETS},
        }
        for yr in sorted(by_year, reverse=True)
    ]


async def funder_awards(
    session: AsyncSession, institution: Institution, bare_ids: set[str]
) -> dict[str, Any]:
    """Grant rows for this funder across its OpenAlex twin ids, each with
    the institution's works carrying that award line. The works count is
    a plain row count over work_funders (one row per work and funder),
    not the gated population the sibling counts share: an award line
    answers "which works ran on this grant", not "how much journal
    output did the funder buy". Rows are independent of the works gates,
    so the list reads the funder_awards table directly and degrades to an
    empty response before migration 0010 or the first harvest."""
    empty: dict[str, Any] = {"items": [], "total": 0, "matched": 0, "currencies": []}
    if not bare_ids or not await session.scalar(
        text("select to_regclass('public.funder_awards') is not null")
    ):
        return empty
    rows = (
        (
            await session.execute(
                select(FunderAward).where(FunderAward.funder_openalex_id.in_(sorted(bare_ids)))
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return empty
    keys = [(r.funder_openalex_id, r.award) for r in rows]
    # Count every award line of the funder's OpenAlex ids and keep the ones
    # in the list: a row-value IN over ~1500 pairs costs seconds per scan,
    # one equality on the funder id is an index range.
    wanted = set(keys)
    counts = await session.execute(
        select(WorkFunder.funder_openalex_id, WorkFunder.award, func.count())
        .where(
            WorkFunder.institution_id == institution.id,
            WorkFunder.funder_openalex_id.in_(sorted({k[0] for k in keys})),
        )
        .group_by(WorkFunder.funder_openalex_id, WorkFunder.award)
    )
    count_map = {(r[0], r[1]): int(r[2]) for r in counts if (r[0], r[1]) in wanted}
    items: list[dict[str, Any]] = []
    for r in rows:
        n_works = count_map.get((r.funder_openalex_id, r.award), 0)
        items.append(
            {
                "award": r.award,
                "openalex_award_id": r.openalex_award_id,
                "title": r.title,
                "amount": float(r.amount) if r.amount is not None else None,
                "amount_usd": float(r.amount_usd) if r.amount_usd is not None else None,
                "currency": r.currency,
                "start_date": r.start_date,
                "end_date": r.end_date,
                "lead_investigator_name": r.lead_investigator_name,
                "lead_investigator_orcid": r.lead_investigator_orcid,
                "funded_works_count": r.funded_works_count,
                "n_ut_works": n_works,
                "harvested_at": r.harvested_at,
            }
        )
    items.sort(key=lambda r: (-int(r["n_ut_works"]), str(r["award"])))
    currencies = sorted({r["currency"] for r in items if r["currency"]})
    return {
        "items": items,
        "total": len(items),
        "matched": sum(1 for r in items if r["openalex_award_id"]),
        "currencies": currencies,
    }
