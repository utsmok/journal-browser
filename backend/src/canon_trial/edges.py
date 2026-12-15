"""Citation-edge merge across sources (trial home; the upstream shape is
a citation-edge claim ``(citing, cited, source, observed_at)`` merged
with union-with-dedup, next to the per-work reference lists).

Rules from DESIGN.md, "Citations from several sources":

- One edge per citing work, cited work and source. The same pair
  reported by several sources keeps one observation per source, and the
  count of sources is the edge's confidence ("found by 2 of 4 sources").
- An edge read from the citing work's own reference list outranks one
  inferred from a citation list.
- A preprint and its version of record stay two works
  (:mod:`canon_trial.versions` rolls edges up for display).
"""

from collections.abc import Iterable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class EdgeObservation:
    """One source saying one work cites another."""

    citing: str
    cited: str
    source: str
    #: True when the source read the citing work's own reference list.
    from_reference_list: bool = False


@dataclass(frozen=True)
class MergedEdge:
    """One work-to-work citation with every source that reported it."""

    citing: str
    cited: str
    sources: tuple[str, ...] = field(default=())
    from_reference_list: bool = False

    @property
    def confidence(self) -> int:
        """How many sources report this edge."""
        return len(self.sources)


def merge_edges(observations: Iterable[EdgeObservation]) -> list[MergedEdge]:
    """Merge per-source observations into one edge per work pair.

    Observations whose ends are the same work are dropped (a work citing
    itself is upstream noise, not signal). The result is ordered by
    (citing, cited) so callers get a stable list.
    """
    grouped: dict[tuple[str, str], list[str]] = {}
    reference_list: dict[tuple[str, str], bool] = {}
    for obs in observations:
        if obs.citing == obs.cited:
            continue
        key = (obs.citing, obs.cited)
        sources = grouped.setdefault(key, [])
        if obs.source not in sources:
            sources.append(obs.source)
        reference_list[key] = reference_list.get(key, False) or obs.from_reference_list
    return [
        MergedEdge(
            citing=key[0],
            cited=key[1],
            sources=tuple(sorted(sources)),
            from_reference_list=reference_list[key],
        )
        for key, sources in sorted(grouped.items())
    ]
