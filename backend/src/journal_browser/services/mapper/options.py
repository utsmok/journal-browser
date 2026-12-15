"""Optional server-side models and the shared CORE full-text fetch.

SapBERT synonym suggestions run here: a fastembed custom model over the
int8 ONNX export of SapBERT (PubMedBERT base, 768 dims, CLS pooling,
normalized cosine space). The UMLS-trained weights carry a license
question, so the model stays off until a project opts in
(``settings.sapbert: true``).

GLiNER is not available server side; ``entities.py`` documents the
reason. ``core_fulltext`` is shared with the map stage (slice D imports
it for gap quotes).
"""

import asyncio
import json
import logging
import shutil
from pathlib import Path
from typing import Any

from . import clients
from .context import current_project

logger = logging.getLogger(__name__)

SAPBERT_REPO = "MaunikG/SapBERT-from-PubMedBERT-fulltext-ONNX"
SAPBERT_BASE_URL = f"https://huggingface.co/{SAPBERT_REPO}/resolve/main/"
SAPBERT_NAME = "mapper/sapbert"
SAPBERT_DIM = 768
SAPBERT_FILE = "onnx/model_int8.onnx"
# The repo ships a transformers.js tokenizer_config without a usable
# model_max_length (1e30); BERT caps at 512.
SAPBERT_MAX_LENGTH = 512
_SAPBERT_FILES = (
    "config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "vocab.txt",
    SAPBERT_FILE,
)


#: Raised when the ONNX model cannot be downloaded or loaded.
class SapbertUnavailable(Exception):
    pass


_sapbert_lock = asyncio.Lock()
_sapbert_model: Any = None


def sapbert_dir() -> Path:
    """Local copy of the ONNX model (downloaded once, kept in landing)."""
    from ...config import get_settings

    return Path(get_settings().landing_dir) / "mapper" / "models" / "sapbert"


def sapbert_downloaded() -> bool:
    directory = sapbert_dir()
    return (directory / SAPBERT_FILE).is_file() and (directory / "tokenizer.json").is_file()


def _download_sapbert() -> None:
    """Fetch the pinned ONNX files into landing (blocking; runs in a
    thread). Files of a tagged revision are immutable, so an existing
    complete copy is never refetched."""
    import httpx

    directory = sapbert_dir()
    if sapbert_downloaded():
        return
    tmp = directory.parent / f".{directory.name}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        with httpx.Client(follow_redirects=True, timeout=120.0) as http:
            for name in _SAPBERT_FILES:
                target = tmp / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with http.stream("GET", SAPBERT_BASE_URL + name) as response:
                    response.raise_for_status()
                    with target.open("wb") as file:
                        for chunk in response.iter_bytes(1 << 20):
                            file.write(chunk)
    except Exception as error:
        logger.info("sapbert download failed: %s", error)
        raise SapbertUnavailable(f"sapbert download failed: {error}") from error
    shutil.rmtree(directory, ignore_errors=True)
    tmp.rename(directory)


def _prepare_sapbert() -> Path:
    """Download the model if needed and fix the tokenizer config.
    Idempotent; safe to call again after a partial download."""
    directory = sapbert_dir()
    if not sapbert_downloaded():
        _download_sapbert()
    config_path = directory / "tokenizer_config.json"
    try:
        config = json.loads(config_path.read_text())
    except Exception as error:
        raise SapbertUnavailable(f"sapbert tokenizer config unreadable: {error}") from error
    max_length = config.get("model_max_length")
    if not isinstance(max_length, int) or not 0 < max_length <= 4096:
        config["model_max_length"] = SAPBERT_MAX_LENGTH
        config_path.write_text(json.dumps(config))
    return directory


def _sapbert_model_instance() -> Any:
    """The loaded fastembed model (built once per process, serialized so
    two concurrent requests cannot race the download)."""
    global _sapbert_model
    if _sapbert_model is None:
        from fastembed import TextEmbedding
        from fastembed.common.model_description import ModelSource, PoolingType

        directory = _prepare_sapbert()
        # add_custom_model is process-global; registering twice would
        # duplicate the description entry. list_supported_models returns
        # dicts in fastembed 0.9.
        registered = [
            d["model"] if isinstance(d, dict) else d.model
            for d in TextEmbedding.list_supported_models()
        ]
        if SAPBERT_NAME not in registered:
            TextEmbedding.add_custom_model(
                SAPBERT_NAME,
                pooling=PoolingType.CLS,
                normalization=True,
                sources=ModelSource(hf=SAPBERT_REPO),
                dim=SAPBERT_DIM,
                model_file=SAPBERT_FILE,
                description="SapBERT (PubMedBERT) int8 ONNX for biomedical synonyms",
                license="apache-2.0",
                size_in_gb=0.12,
            )
        _sapbert_model = TextEmbedding(
            SAPBERT_NAME, specific_model_path=str(directory), cache_dir=str(sapbert_dir().parent)
        )
    return _sapbert_model


async def synonyms(
    terms: list[str],
    candidates: list[str],
    *,
    threshold: float = 0.6,
    top_k: int = 8,
) -> dict[str, list[dict[str, Any]]]:
    """Nearest candidates for each term in SapBERT space. Candidates at or
    above ``threshold`` cosine, the term itself excluded."""
    unique_terms = list(dict.fromkeys(t.strip() for t in terms if t.strip()))
    unique_candidates = list(dict.fromkeys(c.strip() for c in candidates if c.strip()))
    if not unique_terms or not unique_candidates:
        return {}
    texts = unique_terms + unique_candidates

    async with _sapbert_lock:

        def _embed() -> list[Any]:
            model = _sapbert_model_instance()
            return list(model.embed(texts))

        vectors = await asyncio.to_thread(_embed)
    import numpy as np

    matrix = np.asarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    matrix = matrix / np.maximum(norms, 1e-9)
    n_terms = len(unique_terms)
    candidate_matrix = matrix[n_terms:]
    out: dict[str, list[dict[str, Any]]] = {}
    for i, term in enumerate(unique_terms):
        scores = candidate_matrix @ matrix[i]
        order = np.argsort(-scores)
        hits = []
        lowered = term.lower()
        for j in order:
            text = unique_candidates[int(j)]
            score = float(scores[int(j)])
            if score < threshold or text.lower() == lowered:
                continue
            hits.append({"text": text, "score": round(score, 4)})
            if len(hits) >= top_k:
                break
        out[term] = hits
    return out


async def core_fulltext(
    doi: str | None,
    *,
    title: str | None = None,
    client: Any = None,
    max_chars: int = 20000,
) -> dict[str, Any] | None:
    """Full text of one work from CORE, matched by DOI (or title when no
    DOI is known). ``None`` when CORE has nothing (no hit, no full text,
    or CORE unreachable: the caller degrades instead of failing)."""
    query = f'"{doi}"' if doi else (f'"{title}"' if title else None)
    if query is None:
        return None
    if client is None:
        try:
            client = await clients.core()
        except Exception as error:
            logger.info("core client unavailable: %s", error)
            return None
    project = current_project.get()
    try:
        page = await client.works.search_post(query=query, page_size=5)
    except Exception as error:
        logger.info("core search failed for %s: %s", doi or title, error)
        return None
    for work in page.results:
        if work.full_text:
            return {
                "core_id": work.id,
                "text": work.full_text[:max_chars],
                "url": work.download_url,
                "project_id": project,
            }
    return None
