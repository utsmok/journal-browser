"""Availability of the optional extraction models.

Two optional models sit on build stage 5; this module is the single
place that reports whether each can run, for the options status endpoint.

SapBERT runs here (see ``options.py``). GLiNER does not: the int8 ONNX
export (``onnx-community/gliner_small-v2.1``) is laid out for
transformers.js, and no shipped transformers.js branch carries a GLiNER
pipeline or post-processing to copy. A server-side runner would need the
``gliner`` package (torch) or a from-scratch span-enumeration pipeline
against an undocumented graph, so it is skipped; the design positions
the model in the browser, where transformers.js can pick it up once a
pipeline ships.
"""

from typing import Any

from . import options

GLINER_REASON = (
    "no server-side runner exists: the ONNX export targets transformers.js, which "
    "ships no GLiNER pipeline, and the gliner package would pull torch"
)


def availability() -> dict[str, Any]:
    """What the options status endpoint reports per model."""
    sapbert_ok = True
    reason = None
    try:
        import fastembed  # noqa: F401
    except Exception as error:
        sapbert_ok = False
        reason = f"fastembed unavailable: {error}"
    return {
        "sapbert": {
            "available": sapbert_ok,
            "reason": reason,
            "downloaded": options.sapbert_downloaded(),
            "needs_opt_in": True,
        },
        "gliner": {"available": False, "reason": GLINER_REASON},
    }
