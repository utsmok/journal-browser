"""Licence slug display helpers, shared by the compliance and funder-fit engines."""

from __future__ import annotations

from collections.abc import Iterable

#: Licence slugs the cc_by pattern cannot render, with their display labels.
_LICENCE_LABELS: dict[str, str] = {
    "cc0": "CC0",
    "cc_public_domain": "CC public domain",
    "open_government_licence": "Open Government Licence",
}


def _licence_label(slug: str) -> str:
    """Display label for one licence slug: cc_by_nc_nd -> CC BY-NC-ND.

    Unknown slugs pass through unchanged.
    """
    slug = slug.strip().lower().replace("-", "_").replace(" ", "_")
    if slug in _LICENCE_LABELS:
        return _LICENCE_LABELS[slug]
    if slug.startswith("cc_by"):
        return f"CC BY{slug.removeprefix('cc_by').upper().replace('_', '-')}"
    return slug


def _licence_labels(slugs: Iterable[str]) -> str:
    """Comma list of display labels, e.g. 'CC BY, CC BY-ND'."""
    return ", ".join(sorted(_licence_label(s) for s in slugs))


def _join_or(labels: Iterable[str]) -> str:
    """'CC BY' / 'CC BY or CC BY-ND' / 'CC BY, CC BY-ND or CC BY-SA'."""
    parts = sorted(labels)
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return f"{parts[0]} or {parts[1]}"
    return ", ".join([*parts[:-1], f"or {parts[-1]}"])
