"""people.utwente.nl client, parsers and constants.

Public surface: the fetchers :func:`rpc_search`, :func:`fetch_profile`,
:func:`fetch_photo`, the parsers :func:`parse_tiles`,
:func:`parse_profile`, :func:`portal_uuid`, :func:`sniff_image`, and the
URL constants. Search and profile helpers return frozen dataclasses
(:class:`PersonTile`, :class:`PersonProfile`, :class:`PersonOrg`) with the
stored field vocabulary; matching people to authors, org resolution and
storage stay in ``journal_browser.harvest.people_utwente``.

Moved from the harvest in stage 4 of docs/plans/web-sources-apis.md.
"""

from ..core import (
    AccessBlockedError,
    RateLimitedError,
    SourceChangedError,
    TransientFetchError,
    WebsourceError,
)
from .client import MAX_AVATAR_BYTES, RPC_URL, fetch_photo, fetch_profile, rpc_search
from .models import PersonOrg, PersonProfile, PersonTile
from .parse import (
    FACULTY_ABBS,
    PEOPLE_BASE_URL,
    RESEARCH_PORTAL_URL,
    parse_profile,
    parse_tiles,
    portal_uuid,
    sniff_image,
)

__all__ = [
    "FACULTY_ABBS",
    "MAX_AVATAR_BYTES",
    "PEOPLE_BASE_URL",
    "RESEARCH_PORTAL_URL",
    "RPC_URL",
    "AccessBlockedError",
    "PersonOrg",
    "PersonProfile",
    "PersonTile",
    "RateLimitedError",
    "SourceChangedError",
    "TransientFetchError",
    "WebsourceError",
    "fetch_photo",
    "fetch_profile",
    "parse_profile",
    "parse_tiles",
    "portal_uuid",
    "rpc_search",
    "sniff_image",
]
