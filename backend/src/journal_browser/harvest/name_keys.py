"""Shared name match keys for source ↔ pure_* display-name matching
(org tree, persons). Every matcher folds diacritics and punctuation, so
sources that disagree on spacing, '&' vs 'and', or token order land on
one key. Leaf module: imported by the org-edges applier, the portal
persons binder and the people.utwente.nl sweep.
"""

import re
import unicodedata


def name_key(name: str | None) -> str:
    """Match key for source ↔ pure_orgs display names: fold diacritics,
    unify '&'/'+', drop everything alphanumeric-insensitive. Source and
    OAI display names agree up to these normalizations."""
    folded = (name or "").casefold().replace("&", " and ").replace("+", " plus ")
    decomposed = unicodedata.normalize("NFKD", folded)
    return re.sub(r"[^a-z0-9]+", "", "".join(c for c in decomposed if not unicodedata.combining(c)))


#: Leading unit-kind phrases the OAI tree sometimes drops from display
#: names (and the portal keeps) — stripped for the fallback match.
_ORG_PREFIXES = (
    "department of ",
    "faculty of ",
    "institute of ",
    "school of ",
    "centre for ",
    "center for ",
)


def person_name_key(name: str | None) -> str:
    """Match key for portal ↔ pure_persons display names: fold diacritics,
    drop credential suffixes after a comma ("Geert A. Folkertsma, CEng"
    and "Jan de Jong, PDEng" would otherwise never match), tokenize.
    Matchers also try the reversed token order — Pure and the portal
    disagree on first/last ordering occasionally."""
    folded = unicodedata.normalize("NFKD", name or "")
    folded = "".join(c for c in folded if not unicodedata.combining(c)).casefold()
    if "," in folded:
        folded = folded.split(",", 1)[0]
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", folded)).strip()


def person_name_keys(name: str | None) -> tuple[str, str]:
    """Both match keys for a name: as-is and reversed token order."""
    tokens = person_name_key(name).split()
    return " ".join(tokens), " ".join(reversed(tokens))


def org_bare_key(name: str | None) -> str:
    """name_key with any leading unit-kind phrase dropped, so the
    portal's "Department of Geosciences" and the OAI-treed bare
    "Geosciences" land on the same fallback key."""
    stripped = (name or "").strip()
    folded = stripped.casefold()
    for prefix in _ORG_PREFIXES:
        if folded.startswith(prefix):
            return name_key(stripped[len(prefix) :])
    return name_key(name)


def match_org_name(
    org_name: str,
    org_aliases: dict[str, str],
    org_candidates: dict[str, list[str]],
    org_candidates_bare: dict[str, list[str]],
) -> list[str]:
    """Org uuids for one portal relation name: curated alias → exact
    name_key → prefix-stripped fallback. An ambiguous exact level stays
    ambiguous (no fallback dodge); only the empty fallback level falls
    through."""
    pure_name = org_aliases.get(org_name, org_name)
    uuids = org_candidates.get(name_key(pure_name), [])
    if uuids:
        return uuids
    return org_candidates_bare.get(org_bare_key(pure_name), [])
