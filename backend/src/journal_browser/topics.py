"""Works-weighted topic mass over venue ISSN counts.

Shared by harvest/authors and services/authors; imports neither package.
"""

from typing import Any


def topic_shares(topics: list[Any] | None) -> dict[str, float] | None:
    """Label -> share over one venue's OpenAlex topic list
    (`journals.topics`), in proportion to the entries' per-source `count`
    (a venue split 40/30/20/10 shares its works exactly that way).

    Labels follow the house convention: the subfield when OpenAlex
    serves one, else the topic name — coarser and stabler than topic
    names, whose hyper-specific fragments made "most common topic"
    nearly meaningless. Venues without counts (rows stored before the
    field was persisted) put their whole mass on the primary topic;
    None without any labeled entry."""
    entries = [t for t in topics or [] if isinstance(t, dict) and t.get("display_name")]
    if not entries:
        return None
    counts = [int(t.get("count") or 0) for t in entries]
    total = sum(counts)
    if total <= 0:
        return {entries[0].get("subfield") or entries[0]["display_name"]: 1.0}
    shares: dict[str, float] = {}
    for t, c in zip(entries, counts, strict=False):
        sub = t.get("subfield")
        if isinstance(sub, dict):  # raw source payloads keep the object
            sub = sub.get("display_name")
        name = sub or t["display_name"]
        shares[name] = shares.get(name, 0.0) + c / total
    return shares


def topic_mass(venues: dict[str, int], topics_by_issn: dict[str, list[Any]]) -> dict[str, float]:
    """Works-weighted topic mass across venues.

    Each venue's works are spread over its OpenAlex topic list by
    topic_shares; labels carry the topics' subfield."""
    mass: dict[str, float] = {}
    for issn, n in venues.items():
        shares = topic_shares(topics_by_issn.get(issn))
        if not shares:
            continue
        for name, share in shares.items():
            mass[name] = mass.get(name, 0.0) + n * share
    return mass
