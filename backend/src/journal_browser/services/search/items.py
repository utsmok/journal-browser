"""Served-row shaping shared by the search paths: the internal ranking key
drops before rows reach a response model."""

from typing import Any


def finalize_item(item: dict[str, Any]) -> dict[str, Any]:
    """Drop the internal rank key; the dict is modified in place and returned."""
    item.pop("rank", None)
    return item
