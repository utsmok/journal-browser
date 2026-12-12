"""Identifier, title and source vocabulary normalization shared by harvest,
routers and services.

Pure value and SQL-expression helpers; this module imports neither the
harvest nor the services package, so either side can use it without a
cycle.
"""

import ipaddress
import re
from typing import Any
from urllib.parse import urlsplit

from bibliofabric.ids import normalize_doi as _bf_normalize_doi
from sqlalchemy import func, literal_column

_ROR_RE = re.compile(r"ror\.org/(0[0-9a-z]{8})", re.IGNORECASE)

#: Country-code second-level suffixes where the registrable domain needs
#: three labels. A hand-picked slice of the public suffix list covering
#: the suffixes seen on publisher and journal homepages; shortcut: not
#: the full PSL, extend this set when a derivation groups the subdomains
#: of an uncovered suffix wrongly.
_CCSLDS = frozenset(
    {
        "co.uk",
        "org.uk",
        "ac.uk",
        "gov.uk",
        "me.uk",
        "net.uk",
        "co.jp",
        "ne.jp",
        "or.jp",
        "ac.jp",
        "go.jp",
        "com.au",
        "net.au",
        "org.au",
        "edu.au",
        "gov.au",
        "ac.au",
        "co.nz",
        "net.nz",
        "org.nz",
        "ac.nz",
        "govt.nz",
        "com.br",
        "com.mx",
        "com.ar",
        "com.co",
        "com.pe",
        "com.cn",
        "com.hk",
        "com.tw",
        "com.sg",
        "com.my",
        "co.in",
        "co.kr",
        "or.kr",
        "co.id",
        "com.ph",
        "com.th",
        "com.vn",
        "co.za",
        "com.tr",
        "com.pl",
        "com.pt",
        "com.es",
    }
)


def registrable_host(url: str | None) -> str | None:
    """Registrable domain of a URL's host: the last two labels, or the
    last three over a covered country-code second-level suffix (see
    _CCSLDS for the coverage). Lower-cased, a ``www<n>.`` prefix
    stripped. None when the URL has no hostname or the host is an IP
    address."""
    if not url:
        return None
    try:
        host = urlsplit(url.strip()).hostname
    except ValueError:
        return None
    if not host:
        return None
    host = re.sub(r"^www\d*\.", "", host.lower())
    if ":" in host or "*" in host:
        return None
    try:  # a bare IP address is not a registrable domain
        ipaddress.ip_address(host)
        return None
    except ValueError:
        pass
    labels = host.split(".")
    if len(labels) >= 3 and ".".join(labels[-2:]) in _CCSLDS:
        return ".".join(labels[-3:])
    if len(labels) >= 2:
        return ".".join(labels[-2:])
    return host


def normalize_doi(doi: str | None) -> str | None:
    """Lower-cased bare DOI form for cross-source dedupe ('', None -> None)."""
    if not doi:
        return None
    # bibliofabric strips its resolver URL prefixes but not a bare
    # "doi.org/" host, which OJB payloads do carry; strip that remnant.
    value = _bf_normalize_doi(doi).removeprefix("doi.org/")
    return value or None


def normalize_ror(*values: Any) -> str | None:
    """Bare lowercase ROR id from any candidate string, else None."""
    for v in values:
        if v and (m := _ROR_RE.search(str(v))):
            return m.group(1).lower()
    return None


#: FundRef number forms: the Crossref Funder Registry DOI prefix and the
#: bare 6-to-12-digit number ("100009795", "501100001834").
_FUNDREF_RE = re.compile(r"10\.13039/(\d{6,12})", re.IGNORECASE)
_BARE_FUNDREF_RE = re.compile(r"^\d{6,12}$")


def normalize_fundref(*values: Any) -> str | None:
    """Bare FundRef number ("100009795") from a DOI-prefixed or bare
    numeric string, else None."""
    for v in values:
        s = str(v).strip() if v else ""
        if _BARE_FUNDREF_RE.fullmatch(s):
            return s
        if m := _FUNDREF_RE.search(s):
            return m.group(1)
    return None


#: Requirement levels of a Jisc OPF policy, strictest first. "none" is the
#: readers' code for a policy that states no requirement.
REQUIREMENT_ORDER = ("requires", "encourages", "no_policy_for", "does_not_mention", "none")

#: Jisc OPF spells one level "does_no_mention" (its funder payloads of
#: 2026-11); the stored and served spelling is "does_not_mention".
_REQUIREMENT_SPELLINGS = {"does_no_mention": "does_not_mention"}


def normalize_requirement(value: Any) -> str | None:
    """Canonical Jisc OPF requirement level: stripped, lower-cased, the
    Jisc misspelling mapped. None for a missing or blank value."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    return _REQUIREMENT_SPELLINGS.get(cleaned, cleaned) or None


def normalize_policy_requirements(block: Any) -> Any:
    """Policy block with every `requirement` value in canonical spelling.
    Returns a new dict or list and leaves the input as is."""
    if isinstance(block, dict):
        return {
            key: normalize_requirement(value)
            if key == "requirement" and isinstance(value, str)
            else normalize_policy_requirements(value)
            for key, value in block.items()
        }
    if isinstance(block, list):
        return [normalize_policy_requirements(value) for value in block]
    return block


def bare_openalex_id(openalex_id: Any) -> Any:
    """An OpenAlex id without its https://openalex.org/ prefix; stored ids
    come in both forms."""
    # Inline literals, not bind parameters: the same expression then groups.
    return func.regexp_replace(
        openalex_id, literal_column("'^https://openalex.org/'"), literal_column("''")
    )


def norm_title(title: str) -> str:
    """Case/punctuation-folded title for fuzzy matching."""
    folded = title.casefold()
    return re.sub(r"[^0-9a-z]+", " ", folded).strip()


_ISSN_RE = re.compile(r"^(\d{4})-?(\d{3}[\dX])$")


def normalize_issn_l(value: str) -> str | None:
    """Canonical ISSN form ``XXXX-XXXX`` from a bare or hyphenated ISSN, else
    None. Case, hyphens and surrounding spaces never matter."""
    m = _ISSN_RE.match(value.strip().replace(" ", "").upper())
    return f"{m.group(1)}-{m.group(2)}" if m else None
