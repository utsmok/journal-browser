"""Curated org-tree edges (backend/data/org_edges/<code>.yaml): parent
edges for units the Pure OAI orgunits snapshot lists without a parent.

The OAI orgunits snapshot misses parent edges for some units (the
flat-org gap: Stochastic Operations Research, Discrete Mathematics and
Mathematical Programming — their chains never reach a faculty, so their
people resolve no faculty and are only rostered via the weak-affiliation
rung). The retired portal walk used to fill them; its one useful result,
the owner-approved edges, now lives in the tracked YAML file, and the
weekly wave stage `org-edges:<code>` (jobs/apply_org_edges.py)
re-applies it after every orgs rebuild, which deletes pure_org_parents
through the foreign-key cascade.

Apply contract:
- fill parent edges only for orgs that have none (OAI edges are never
  overridden);
- keep institutes pinned to the root (owner ruling: MESA+ Institute,
  TechMed Centre, Digital Society Institute are separate from faculties,
  whatever the file says): an institute whose edge names any parent but
  the root is skipped, not rewritten;
- cycle guard: walking up from the proposed parent must never reach the
  child;
- fail loud: a unit name that matches no org row or more than one fails
  the run; a parent name that matches no org row fails, and so does one
  that matches more than one row when the edge carries no parent_uuid
  (the UT faculty case: the OAI snapshot holds a second, parentless row
  with the faculty's name). A parent_uuid that names no org row fails
  too.

Every applied edge is recorded verbatim in source_records (entity_type
'organisations') keyed by the unit's match key, so any applied edge
stays reconstructable.
"""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from ..ingest import IngestSession
from ..models import Institution, PureOrgParent
from .common import HarvestDataError
from .name_keys import name_key
from .org_closure import MAX_DEPTH, load_org_tree


@dataclass
class PortalUnit:
    """One parent edge asserted by the org-edges file."""

    name: str
    parent_name: str
    # Set when the parent's name matches more than one org row: pins the
    # parent directly, bypassing the name match.
    parent_uuid: str | None = None

    def payload(self) -> dict:
        """Edge content for source_records."""
        return {
            "unit": self.name,
            "parent": self.parent_name,
            "parent_uuid": self.parent_uuid,
        }


def curated_unit(org_name: str, parent_name: str, parent_uuid: str | None = None) -> PortalUnit:
    """One edge from the org-edges file, for the apply pipeline."""
    return PortalUnit(name=org_name, parent_name=parent_name, parent_uuid=parent_uuid)


async def apply_portal_tree(
    session: AsyncSession,
    institution: Institution,
    units: list[PortalUnit],
    ingest: IngestSession,
    *,
    store_payloads: bool = True,
) -> dict[str, int]:
    """Apply the org-edges file to pure_org_parents per the module
    contract; returns per-step stats. Payloads land in source_records.

    Raises HarvestDataError on a name or parent_uuid that resolves to no
    org row or, without a parent_uuid, to more than one; the harvest
    fails instead of writing a partial tree.
    """
    tree = await load_org_tree(session, institution)
    by_key: dict[str, list[str]] = {}
    for uuid, org in tree.orgs.items():
        by_key.setdefault(name_key(org.name), []).append(uuid)

    root = tree.root
    parented = set(tree.parents)
    stats = {
        "units": len(units),
        "edges_added": 0,
        "already_parented": 0,
        "institute_pinned": 0,
        "cycle_skipped": 0,
    }

    def one_uuid(kind: str, name: str) -> str:
        """The single org uuid matching `name`; fail loud otherwise."""
        uuids = by_key.get(name_key(name), [])
        if not uuids:
            raise HarvestDataError(
                f"org-edges[{institution.code}]: {kind} {name!r} matches no org row"
            )
        if len(uuids) > 1:
            hint = "; pin it with parent_uuid" if kind == "parent" else ""
            msg = f"org-edges[{institution.code}]: {kind} {name!r} matches {len(uuids)} org rows"
            raise HarvestDataError(f"{msg}{hint}")
        return uuids[0]

    seen_units: set[str] = set()
    new_edges: list[PureOrgParent] = []
    payloads: list[tuple[str, dict]] = []
    for unit in units:
        if store_payloads:
            payloads.append((name_key(unit.name), unit.payload()))
        uuid = one_uuid("unit", unit.name)
        if uuid in seen_units:
            raise HarvestDataError(
                f"org-edges[{institution.code}]: duplicate unit entry {unit.name!r}"
            )
        seen_units.add(uuid)
        # Parent edge: fill the gap, never override an OAI edge.
        if uuid in parented:
            stats["already_parented"] += 1
            continue
        parent_uuid = unit.parent_uuid
        if parent_uuid is not None and parent_uuid not in tree.orgs:
            raise HarvestDataError(
                f"org-edges[{institution.code}]: parent_uuid {parent_uuid!r} "
                f"for {unit.name!r} matches no org row"
            )
        if parent_uuid is None:
            parent_uuid = one_uuid("parent", unit.parent_name)
        # Institutes stay pinned to the root, whatever the file says: an
        # edge naming any parent but the root is skipped, not rewritten.
        org = tree.orgs[uuid]
        if (org.org_type or "") == "institute" and parent_uuid != root:
            stats["institute_pinned"] += 1
            continue
        new_edges.append(
            PureOrgParent(
                institution_id=institution.id,
                org_uuid=uuid,
                parent_uuid=parent_uuid,
                parent_name=unit.parent_name,
            )
        )
        stats["edges_added"] += 1

    # Cycle guard: walking up from the proposed parent (over existing
    # parents plus edges accepted so far) must never reach the child.
    parent_of = dict(tree.parents)
    safe_edges: list[PureOrgParent] = []
    for edge in new_edges:
        cyclic = False
        current: str | None = edge.parent_uuid
        steps = 0
        while current is not None and steps <= MAX_DEPTH:
            if current == edge.org_uuid:
                cyclic = True
                break
            current = parent_of.get(current)
            steps += 1
        if cyclic:
            stats["edges_added"] -= 1
            stats["cycle_skipped"] += 1
            continue
        parent_of[edge.org_uuid] = edge.parent_uuid
        safe_edges.append(edge)

    if safe_edges:
        session.add_all(safe_edges)
    if payloads and store_payloads:
        await ingest.ingest_records(payloads)
    return stats
