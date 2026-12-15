"""Mapper key header: the browser sends its own API keys per source.

`X-Mapper-Keys: <base64 of JSON>` with a JSON object of
``{"openalex": "...", "semanticscholar": "...", ...}``. Keys live in the
browser only: the server never stores them, and nothing that holds one is
logged (logging_setup redacts the header and key-shaped values). Clients
are pooled per (source, credential_id), where credential_id hashes the
key, so one key string is never compared or persisted.
"""

import base64
import binascii
import hashlib
import json
from dataclasses import dataclass

#: Header carrying the browser keys. Keep in sync with lib/mapper/keys.ts.
KEY_HEADER = "x-mapper-keys"

#: Sources the browser may send keys for, in MapperKeys field order.
KEY_SOURCES = ("openalex", "semanticscholar", "pubmed", "opencitations", "core")


@dataclass(frozen=True)
class MapperKeys:
    """One browser key per source; None when the source has no key."""

    openalex: str | None = None
    semanticscholar: str | None = None
    pubmed: str | None = None
    opencitations: str | None = None
    core: str | None = None

    def source_key(self, source: str) -> str | None:
        """The key for `source`, or None. Unknown sources have no key."""
        if source not in KEY_SOURCES:
            return None
        return getattr(self, source)

    def credential_of(self, source: str) -> str | None:
        """Pool key for `source`: the hashed credential id, None without a
        key, "anonymous" for a keyless source."""
        key = self.source_key(source)
        return credential_id(key) if key else None


def parse_keys_header(value: str | None) -> MapperKeys:
    """Read the X-Mapper-Keys header. Malformed values parse as no keys:
    a bad header must never 500 a request, and keys never end up in an
    error message."""
    fields: dict[str, str | None] = {}
    if value and value.strip():
        try:
            decoded = base64.b64decode(value.strip(), validate=True).decode("utf-8")
            data = json.loads(decoded)
        except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError, ValueError):
            return MapperKeys()
        if isinstance(data, dict):
            for source in KEY_SOURCES:
                raw = data.get(source)
                fields[source] = raw.strip() if isinstance(raw, str) and raw.strip() else None
    return MapperKeys(**fields)


def credential_id(key: str) -> str:
    """Stable pool id for one key string (never the key itself)."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
