"""Host-organisation publisher typing for journals.

A large slice of the portfolio (17.8% of UT works 2021-2025, mostly book
series and proceedings from Springer, IEEE and Elsevier) sits on journals
the publisher registry cannot label: `publisher_id` is NULL and Jisc
Open Policy Finder has no record with a mapped publisher relationship.
Their stored OpenAlex source payloads still carry `host_organization`,
and that host resolves to a ROR organisation through the OpenAlex
publisher (or institution) entity.

For every works-referenced journal that neither Jisc nor the publisher
registry can type, this job resolves the host chain and stores three
columns on the journal: `host_ror_id` and `host_ror_types` from the ROR
record of the host publisher (its lineage root when the host itself has
no ROR id) or the host institution, and `host_wikidata_class`, a
Wikidata P31-derived class of the same organisation. The class exists to
override a wrong ROR reading on the society/commercial line: ROR types
the IEEE's duplicate record `education` (which would label the world's
largest society publisher a university press), while Wikidata P31 says
learned society. A Wikidata "publisher" (publishing house / business)
never overrides ROR — that way MIT Press stays university_press on its
education-typed ROR record.

Selection reuses the served precedence (publisher_types.py): a journal
with a Jisc label or a mappable publisher row is never asked about, and
a journal with any stored host column counts as resolved, so a finished
database makes no upstream calls at all. Journals whose host chain yields
nothing stay in the pool and are re-asked cheaply (OpenAlex caches, one
batched SPARQL query), so upstream corrections keep landing.

Every upstream call goes through bibliofabric: `publishers.batch_get` /
`institutions.batch_get` for the OpenAlex entities, the ROR client for
the records, and one VALUES-batched SPARQL query for the P31 classes.
"""

import logging
import re
from typing import Any, cast

from bibliofabric.ids import normalize_wikidata_qid
from bibliofabric.openalex import OpenAlexClient
from bibliofabric.ror import RorClient
from bibliofabric.wikidata import WikidataClient, WikidataSettings
from sqlalchemy import Table, and_, bindparam, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Journal, Publisher, SourceRecord, Work
from ..publisher_types import (
    host_publisher_type,
    jisc_publisher_types,
    publisher_type,
)
from .common import openalex_budget_ok, paced_single_gets, run_harvest
from .follow import journals_write_lock
from .openalex_journals import openalex_id_to_pk
from .wikidata_journals import plain_rows

logger = logging.getLogger(__name__)

SOURCE = "publisher_host_types"
ENTITY_TYPE = "journal"

#: Seconds one SPARQL query may take (harvest/wikidata_journals.py: the
#: client default of 30s failed a live WDQS run once).
SPARQL_TIMEOUT_S = 60.0

#: Wikidata items one P31 VALUES query carries. Direct statement lookups
#: are cheap, but WDQS cancels slow queries, so keep the batch small
#: enough to stay well under its 60-second wall.
BATCH_QIDS = 100

#: Journals updated per write chunk (ingest commit cadence).
COMMIT_EVERY = 500

#: P31 English label -> stored class. Labels missing here never override
#: the ROR reading ("organization" says too little; "nonprofit
#: organization" would only confirm one). Lowercase; labels are matched
#: after strip().lower().
WD_LABEL_CLASS: dict[str, str] = {
    "learned society": "learned_society",
    "scholarly society": "scholarly_society",
    "professional association": "professional_association",
    "trade association": "professional_association",
    "university press": "university_press",
    "publisher": "publisher",
    "publishing house": "publisher",
    "academic publisher": "publisher",
}

#: When a P31 list maps to several classes, the first in this order is
#: stored: what the organisation is for before how it trades.
WD_CLASS_ORDER = (
    "learned_society",
    "scholarly_society",
    "professional_association",
    "university_press",
    "publisher",
)

_QID_RE = re.compile(r"^Q\d+$")

#: The P31 classes the SPARQL query reads (English label service).
QUERY_TEMPLATE = """
SELECT ?item ?classLabel WHERE {
  VALUES ?item { %s }
  ?item wdt:P31 ?class .
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
"""


def wikidata_class(labels: Any) -> str | None:
    """The stored class for a P31 label list; None when nothing maps."""
    classes = {WD_LABEL_CLASS.get(str(label).strip().lower()) for label in labels or []}
    classes.discard(None)
    for class_ in WD_CLASS_ORDER:
        if class_ in classes:
            return class_
    return None


def _entity_ids(entity: Any) -> dict[str, Any]:
    """The ids block of an OpenAlex entity payload (a bibliofabric model
    or, in tests, a plain dict or namespace)."""
    ids = getattr(entity, "ids", None)
    if ids is None:
        return {}
    if isinstance(ids, dict):
        return ids
    if hasattr(ids, "model_dump"):
        return ids.model_dump()
    return vars(ids)


def entity_qid(entity: Any) -> str | None:
    """The bare Wikidata QID an OpenAlex publisher payload carries."""
    qid = normalize_wikidata_qid(str(_entity_ids(entity).get("wikidata") or ""))
    return qid if _QID_RE.fullmatch(qid or "") else None


def entity_ror(entity: Any) -> str | None:
    """The ROR record URL an OpenAlex publisher payload carries."""
    ror = _entity_ids(entity).get("ror")
    return str(ror) if ror else None


async def _pool(session: AsyncSession) -> list[Any]:
    """Journal rows still lacking a usable publisher type.

    Works-referenced so a journal no portfolio can ever reach is never
    resolved, then filtered by the served precedence in Python
    (publisher_types.py): a mappable publisher row or a Jisc label
    excludes the journal, as does any stored host column (already
    resolved, even when the result carries no label)."""
    rows = (
        await session.execute(
            select(
                Journal.issn_l,
                Journal.openalex_id,
                Publisher.ror_types,
                Journal.host_ror_id,
                Journal.host_ror_types,
                Journal.host_wikidata_class,
            )
            .outerjoin(Publisher, Publisher.id == Journal.publisher_id)
            .where(
                Journal.works_2020_plus > 0,
                Journal.host_ror_id.is_(None),
                Journal.host_wikidata_class.is_(None),
                Journal.host_ror_types.is_(None),
                select(Work.journal_issn_l).where(Work.journal_issn_l == Journal.issn_l).exists(),
            )
            .order_by(Journal.issn_l)
        )
    ).all()
    candidates = [row for row in rows if publisher_type(row.ror_types) is None]
    if not candidates:
        return []
    jisc = await jisc_publisher_types(
        session, select(Journal.issn_l).where(Journal.issn_l.in_([r.issn_l for r in candidates]))
    )
    return [row for row in candidates if row.issn_l not in jisc]


async def _hosts(session: AsyncSession, pool: list[Any]) -> dict[str, str]:
    """issn_l -> bare host id, from the journal's newest stored OpenAlex
    source payload. The join rides the (source, entity_type, source_pk,
    harvested_at DESC) index; payload JSON is read only on matched rows,
    never laterally over the works store."""
    if not pool:
        return {}
    rows = (
        await session.execute(
            select(Journal.issn_l, SourceRecord.payload["host_organization"].astext)
            .join(
                SourceRecord,
                and_(
                    SourceRecord.source == "openalex",
                    SourceRecord.entity_type == "sources",
                    SourceRecord.source_pk == Journal.openalex_id,
                ),
            )
            .where(Journal.issn_l.in_([r.issn_l for r in pool]))
            .ext(distinct_on(Journal.issn_l))
            .order_by(Journal.issn_l, SourceRecord.harvested_at.desc(), SourceRecord.id.desc())
        )
    ).all()
    hosts: dict[str, str] = {}
    for issn, host in rows:
        bare = openalex_id_to_pk(host) if host else None
        if bare:
            hosts[issn] = bare
    return hosts


def _index_entities(entities: Any, out: dict[str, Any]) -> None:
    """Index batch_get results by bare OpenAlex id, both by the requested
    key form and by the entity's own id, whichever shape returns."""
    for key, entity in (entities or {}).items():
        out[openalex_id_to_pk(str(key))] = entity
        if getattr(entity, "id", None):
            out[openalex_id_to_pk(str(entity.id))] = entity


async def _sparql_classes(wd: WikidataClient, qids: list[str]) -> dict[str, set[str]]:
    """QID -> the set of P31 English labels, in VALUES batches."""
    labels: dict[str, set[str]] = {}
    for at in range(0, len(qids), BATCH_QIDS):
        batch = qids[at : at + BATCH_QIDS]
        result = await wd.sparql.query(QUERY_TEMPLATE % " ".join(f"wd:{q}" for q in batch))
        for row in plain_rows(result.results.bindings if result.results else []):
            qid = str(row.get("item", {}).get("value", "")).rsplit("/", 1)[-1]
            label = row.get("classLabel", {}).get("value")
            if qid and label:
                labels.setdefault(qid, set()).add(label)
    return labels


async def _resolve(
    oa: OpenAlexClient,
    ror: RorClient,
    wd: WikidataClient | None,
    hosts: dict[str, str],
    stats: dict[str, Any],
) -> dict[str, tuple[str | None, list[str] | None, str | None]]:
    """issn_l -> (ror_id, ror_types, wikidata_class) for each host."""
    p_ids = sorted({h for h in hosts.values() if h.startswith("P")})
    i_ids = sorted({h for h in hosts.values() if h.startswith("I")})
    stats["p_hosts"] = len(p_ids)
    stats["i_hosts"] = len(i_ids)

    entities: dict[str, Any] = {}
    if p_ids:
        _index_entities(
            await oa.publishers.batch_get(p_ids, select=["id", "display_name", "lineage", "ids"]),
            entities,
        )
    roots = sorted(
        {
            openalex_id_to_pk(str(lineage[-1]))
            for host in p_ids
            if (entity := entities.get(host)) and not entity_ror(entity)
            for lineage in [getattr(entity, "lineage", None) or []]
            if lineage and openalex_id_to_pk(str(lineage[-1])) != host
        }
    )
    if roots:
        stats["lineage_roots"] = len(roots)
        _index_entities(
            await oa.publishers.batch_get(roots, select=["id", "display_name", "lineage", "ids"]),
            entities,
        )
    institutions: dict[str, Any] = {}
    if i_ids:
        _index_entities(
            await oa.institutions.batch_get(
                i_ids, select=["id", "display_name", "ror", "type", "ids"]
            ),
            institutions,
        )

    # The organisation each journal's typing comes from, and its ids.
    # fallback_types covers institutions without a ROR id: OpenAlex
    # derives institution.type from ROR, so the vocabulary matches.
    chosen: dict[str, tuple[str | None, str | None, list[str] | None]] = {}
    for issn, host in hosts.items():
        if host.startswith("I"):
            inst = institutions.get(host)
            if inst is None:
                stats["hosts_without_entity"] = stats.get("hosts_without_entity", 0) + 1
                continue
            ror_url = getattr(inst, "ror", None) or None
            fallback = None if ror_url else ([inst.type] if inst.type else None)
            chosen[issn] = (ror_url, entity_qid(inst), fallback)
        else:
            entity = entities.get(host)
            if entity is None:
                stats["hosts_without_entity"] = stats.get("hosts_without_entity", 0) + 1
                continue
            ror_url = entity_ror(entity)
            qid = entity_qid(entity)
            if not ror_url:
                lineage = getattr(entity, "lineage", None) or []
                root = entities.get(openalex_id_to_pk(str(lineage[-1]))) if lineage else None
                if root is not None and entity_ror(root):
                    ror_url, qid = entity_ror(root), entity_qid(root) or qid
            chosen[issn] = (ror_url, qid, None)

    ror_ids = sorted({url for url, _, _ in chosen.values() if url})
    records: dict[str, Any | None] = {}
    failed_rors: set[str] = set()
    if ror_ids:
        records, failed = await paced_single_gets(lambda url: ror.organizations.get(url), ror_ids)
        failed_rors = set(failed)
        stats["ror_resolved"] = sum(1 for r in records.values() if r is not None)
        stats["ror_missing"] = sum(1 for r in records.values() if r is None)
        if failed:
            logger.warning("publisher_host_types: %d ROR lookups failed", len(failed))

    qids = sorted({q for _, q, _ in chosen.values() if q})
    labels: dict[str, set[str]] = {}
    if wd is not None and qids:
        labels = await _sparql_classes(wd, qids)
        stats["wikidata_queried"] = len(qids)

    out: dict[str, tuple[str | None, list[str] | None, str | None]] = {}
    for issn, (ror_url, qid, fallback_types) in chosen.items():
        if ror_url and ror_url in failed_rors:
            # Leave failed ROR lookups unresolved so the next run retries them.
            continue
        record = records.get(ror_url) if ror_url else None
        types = (list(record.types or []) if record is not None else None) or fallback_types
        class_ = wikidata_class(labels.get(qid)) if qid else None
        if class_:
            stats.setdefault("wikidata_classes", {})
            stats["wikidata_classes"][class_] = stats["wikidata_classes"].get(class_, 0) + 1
        out[issn] = (ror_url, types, class_)
    return out


async def harvest_journal_host_types(
    session: AsyncSession, *, limit: int | None = None
) -> dict[str, Any]:
    """Resolve and store host typing for untyped journals; run stats."""
    stats: dict[str, Any] = {"selected": 0, "updated": 0, "typed": 0}

    async def body(ingest: Any) -> dict[str, Any]:
        pool = await _pool(session)
        if limit is not None:
            pool = pool[:limit]
        stats["selected"] = len(pool)
        if not pool:
            return stats
        hosts = await _hosts(session, pool)
        stats["with_host"] = len(hosts)
        journal_t = cast(Table, Journal.__table__)
        # OpenAlex publisher/institution batch lookups are pipe-filter
        # (list-class, priced): stop cleanly at the budget reserve.
        if hosts and not await openalex_budget_ok("publisher-host-types", stats):
            return stats
        if hosts:
            settings = get_settings()
            client_kwargs: dict[str, Any] = {}
            if settings.openalex_api_key:
                client_kwargs["api_key"] = settings.openalex_api_key
            ror_kwargs: dict[str, Any] = {"mailto": settings.contact_email or None}
            if settings.ror_client_id:
                ror_kwargs["client_id"] = settings.ror_client_id
            async with (
                OpenAlexClient(**client_kwargs) as oa,
                RorClient(**ror_kwargs) as ror,
                WikidataClient(
                    WikidataSettings(timeout=SPARQL_TIMEOUT_S),
                    mailto=settings.contact_email,
                ) as wd,
            ):
                resolved = await _resolve(oa, ror, wd, hosts, stats)
            await _write(session, ingest, journal_t, pool, resolved, stats)
        return stats

    return await run_harvest(SOURCE, ENTITY_TYPE, "missing", {"limit": limit}, body, session)


async def _write(
    session: AsyncSession,
    ingest: Any,
    journal_t: Table,
    pool: list[Any],
    resolved: dict[str, tuple[str | None, list[str] | None, str | None]],
    stats: dict[str, Any],
) -> None:
    """Stamp the resolved host columns on the pooled journals, in chunks
    under the journals write lock."""
    rows = []
    for row in pool:
        ror_url, types, class_ = resolved.get(row.issn_l, (None, None, None))
        if ror_url is None and types is None and class_ is None:
            continue
        stats["typed"] += int(host_publisher_type(types, class_) is not None)
        rows.append(
            {
                "b_issn_l": row.issn_l,
                "b_ror_id": ror_url,
                "b_ror_types": types,
                "b_wd_class": class_,
            }
        )
    for at in range(0, len(rows), COMMIT_EVERY):
        chunk = rows[at : at + COMMIT_EVERY]
        await journals_write_lock(session)
        await session.execute(
            journal_t.update()
            .where(journal_t.c.issn_l == bindparam("b_issn_l"))
            .values(
                host_ror_id=bindparam("b_ror_id"),
                host_ror_types=bindparam("b_ror_types"),
                host_wikidata_class=bindparam("b_wd_class"),
            ),
            chunk,
        )
        stats["updated"] += len(chunk)
        await ingest.commit()
