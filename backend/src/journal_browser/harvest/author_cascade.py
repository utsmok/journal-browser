"""Work-anchored author identity cascade — bibliocanon.person_match edition.

The deterministic rungs and aggregation are bibliocanon's
person_match module (PersonMatchPolicy.balanced()); this module adapts
JB's stores to it: the pure-side author (CERIF given/family + uuid), the
external work entries (stored compact {a, n, o} or raw OpenAlex
authorships), and the orcid-works rung (JB-specific, set after
aggregation). balanced() auto-accepts orcid-exact, name-exact and
name-joined-given matches; name-reversed (reordered Family-Given),
name-initials, mononym, family-unique and fuzzy matches queue for
review unless corroborating evidence upgrades them.

Ambiguous or unmatched stays None; no cross-work fuzzy merging —
aggregation across a person's works only ranks methods and counts
conflicting distinct external ids (most frequent stored). The pure-side
ORCID comes from the pure person record, never from the work author
entry.
"""

from collections.abc import Sequence
from typing import Any, NamedTuple

from bibliocanon.person_match import (
    DEFAULT_METHOD_RANK,
    METHOD_FAMILY_UNIQUE,
    METHOD_FUZZY,
    METHOD_GIVEN_JOINED,
    METHOD_INITIALS,
    METHOD_MONONYM,
    METHOD_NAME_EXACT,
    METHOD_NAME_REVERSED,
    METHOD_ORCID,
    PersonCandidate,
    PersonMatch,
    PersonMatchPolicy,
    aggregate_person_matches,
    bare_orcid,
    match_person,
)

#: ORCID works corroboration (harvest/author_ids.py orcid-works rung):
#: the researcher's own ORCID record claims exactly the works one
#: deterministic-rung candidate matched, and none a rival matched. Set
#: after aggregate_person_matches(), so it takes no rank here.
METHOD_ORCID_WORKS = "orcid-works"

#: public alias (the local source adapter picks each author's primary id
#: by this ranking)
METHOD_RANK = DEFAULT_METHOD_RANK

#: auto-accept + review split for the whole cascade (one instance; the
#: policy dataclass is frozen and person_match keeps no state)
POLICY = PersonMatchPolicy.balanced()


class PureAuthor(NamedTuple):
    """One pure-side author of a work (CERIF contributor entry)."""

    uuid: str
    first: str
    family: str


def openalex_entries(authorships: list[dict[str, Any]]) -> list[PersonCandidate]:
    """External entries from one work's authorships.

    Accepts both the stored compact form ({a, n, o}) and raw OpenAlex
    authorships ({author: {id, display_name, orcid}}). Entries may carry
    author.id None (known-author authorships never assigned an A-id) —
    they still match by orcid/name; the stored id stays None for them
    (nothing to collect)."""
    out: list[PersonCandidate] = []
    for sh in authorships or []:
        a = sh.get("author") or sh
        if not isinstance(a, dict):
            continue
        aid = (a.get("id") or a.get("a") or "").rsplit("/", 1)[-1] or None
        name = a.get("display_name") or a.get("name") or a.get("n")
        orcid = a.get("orcid") or a.get("o")
        if not name and not orcid:
            continue
        out.append(PersonCandidate(id=aid, name=name, orcid=bare_orcid(orcid)))
    return out


def match(
    author: PureAuthor,
    entries: Sequence[PersonCandidate],
    pure_orcid: str | None,
    peer_families: set[str],
) -> PersonMatch | None:
    """Deterministic cascade for one pure author against one work's list.

    Returns the PersonMatch (candidate + method + decision) or None when
    ambiguous or unmatched."""
    target = PersonCandidate(id=author.uuid, given=author.first, family=author.family)
    return match_person(
        target,
        entries,
        policy=POLICY,
        peer_families=peer_families,
        orcid=pure_orcid,
    )


# re-exported for the callers that tune per-arm behavior
__all__ = [
    "METHOD_FAMILY_UNIQUE",
    "METHOD_FUZZY",
    "METHOD_GIVEN_JOINED",
    "METHOD_INITIALS",
    "METHOD_MONONYM",
    "METHOD_NAME_EXACT",
    "METHOD_NAME_REVERSED",
    "METHOD_ORCID",
    "METHOD_ORCID_WORKS",
    "METHOD_RANK",
    "POLICY",
    "PersonCandidate",
    "PersonMatch",
    "PureAuthor",
    "aggregate_person_matches",
    "match",
    "openalex_entries",
]
