"""Embedding text construction and query encoding for journal similarity.

Query-time encoding uses fastembed (ONNX on CPU, no torch, so the API
image stays small); jobs/embed_journals.py backfills passages with the
same model via model.embed.
"""

import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MODEL_NAME = "BAAI/bge-small-en-v1.5"
DIMENSION = 384

#: The image downloads one fixed commit of fastembed's ONNX export of
#: MODEL_NAME here (backend/Dockerfile), so a rebuild cannot pick up a newer
#: upload and change every vector. Outside the image the folder is absent
#: and fastembed downloads the newest commit into its cache.
PINNED_MODEL_REPO = "Qdrant/bge-small-en-v1.5-onnx-Q"
PINNED_MODEL_REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
PINNED_MODEL_DIR = Path("/app/models/bge-small-en-v1.5")

_model: Any = None
_model_lock = threading.Lock()


def load_model(threads: int) -> Any:
    """The fastembed model: the pinned folder when it exists, else
    fastembed's own download. Logs which one loaded."""
    from fastembed import TextEmbedding

    if PINNED_MODEL_DIR.is_dir():
        logger.info(
            "embedding model: pinned %s@%s from %s",
            PINNED_MODEL_REPO,
            PINNED_MODEL_REVISION[:12],
            PINNED_MODEL_DIR,
        )
        return TextEmbedding(
            model_name=MODEL_NAME, threads=threads, specific_model_path=str(PINNED_MODEL_DIR)
        )
    logger.info("embedding model: %s from the fastembed cache (no pinned folder)", MODEL_NAME)
    return TextEmbedding(model_name=MODEL_NAME, threads=threads)


def model() -> Any:
    """The process-wide model, shared by query search and the mapper's
    passage embeddings (one copy in memory). Lazy: the ONNX model (~130 MB,
    pre-downloaded into the image) loads on first call."""
    global _model
    with _model_lock:
        if _model is None:
            # One inference thread per CPU this process may use: under a cpuset
            # onnxruntime defaults to one thread per host CPU and floods the log
            # with pthread_setaffinity_np failures (see jobs/embed_journals.py).
            _model = load_model(len(os.sched_getaffinity(0)))
    return _model


def encode_query(text: str) -> list[float]:
    """Encode a free-text search query. fastembed's query_embed applies the
    BGE query prompt; passages in the DB are unprefixed, matching the BGE
    recipe."""
    return [float(v) for v in next(iter(model().query_embed([text])))]


#: Journal-title boilerplate that carries no subject signal (owner request:
#: drop "journal", "of", "and", ...). Deliberately small — words like
#: "review" or "advances" are discriminative and must stay.
STOPWORDS = frozenset(
    {"a", "an", "and", "for", "in", "international", "journal", "journals", "of", "on", "the", "to"}
)


def clean_title(title: str) -> str:
    """Lowercased title words minus boilerplate; raw title as fallback when
    nothing survives (e.g. "Vaccines")."""
    words = re.findall(r"[a-z0-9]+", title.lower())
    kept = [w for w in words if w not in STOPWORDS]
    return " ".join(kept) if kept else title.strip()


def embed_text(
    title: str | None, topics: list[Any] | None, work_titles: list[str] | None
) -> str | None:
    """One text per journal: cleaned title, top topic names, then titles of
    the journal's most cited works. None when there is nothing to embed."""
    parts = []
    if title:
        parts.append(clean_title(title))
    parts.extend(t["display_name"] for t in (topics or [])[:5] if t.get("display_name"))
    parts.extend(t for t in (work_titles or [])[:3] if t)
    return " | ".join(parts) or None
