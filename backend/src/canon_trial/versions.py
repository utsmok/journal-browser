"""Version links and edge roll-up (trial home; the upstream shape fills
typed version links on every work adapter and rolls edges up for
display).

A preprint and its version of record stay two works joined by a
bibliocanon version link (``ClusterLink`` with ``kind=VERSION``). Edges
are stored on the version the source named; :func:`rollup_edges` maps
both ends to their group's representative, so a citation of the preprint
counts for the version of record on display without merging the works.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from bibliocanon.model import LinkKind

from .edges import MergedEdge


@dataclass(frozen=True)
class VersionGroup:
    """One version group: the representative and every member."""

    primary: str
    members: frozenset[str]


def version_groups(works: Iterable[Any]) -> dict[str, VersionGroup]:
    """Group fused works on their version links.

    A version link joins a work to a pid; the group forms when another
    work here carries that pid (``identifiers``). The representative is
    the member with the latest publication year, ties broken by the
    smaller canonical id, so a displayed group points at the version of
    record. Returns one entry per work: canonical id -> its group.
    """
    works = list(works)
    by_pid: dict[tuple[str, str], set[str]] = {}
    for work in works:
        for pid in work.identifiers or []:
            by_pid.setdefault((pid.scheme, pid.value), set()).add(work.canonical_id)

    parent: dict[str, str] = {}

    def find(node: str) -> str:
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(left: str, right: str) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[max(left_root, right_root)] = min(left_root, right_root)

    for work in works:
        for link in work.links or []:
            if getattr(link, "kind", None) != LinkKind.VERSION:
                continue
            for other in by_pid.get((link.pid.scheme, link.pid.value), ()):
                union(work.canonical_id, other)

    members: dict[str, list[Any]] = {}
    for work in works:
        members.setdefault(find(work.canonical_id), []).append(work)

    groups: dict[str, VersionGroup] = {}
    for row in members.values():
        primary = sorted(row, key=lambda work: (-(work.year or 0), work.canonical_id))[
            0
        ].canonical_id
        group = VersionGroup(primary=primary, members=frozenset(w.canonical_id for w in row))
        for canonical_id in group.members:
            groups[canonical_id] = group
    return groups


def rollup_edges(edges: Iterable[MergedEdge], groups: dict[str, VersionGroup]) -> list[MergedEdge]:
    """Map both ends of every merged edge to its group representative and
    re-merge the observations that land on the same pair. Edges inside
    one version group (a preprint citing its own record) disappear."""
    from .edges import EdgeObservation, merge_edges

    def representative(work_id: str) -> str:
        group = groups.get(work_id)
        return group.primary if group else work_id

    observations = (
        EdgeObservation(
            citing=representative(edge.citing),
            cited=representative(edge.cited),
            source=source,
            from_reference_list=edge.from_reference_list,
        )
        for edge in edges
        for source in edge.sources
    )
    return merge_edges(observations)
