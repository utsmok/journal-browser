"""Shared vectorized cosine similarity helpers for mapper services."""

from collections.abc import Sequence

import numpy as np


def cosine_similarity_matrix(vectors: Sequence[Sequence[float]]) -> np.ndarray:
    """Compute the all-pairs float64 cosine similarity matrix.

    Rows and columns corresponding to zero-norm vectors are filled with
    ``NaN`` so pairs involving a zero vector never satisfy any threshold
    comparison (preserving the ``None`` guard of the pure-Python helper).
    """
    if len(vectors) == 0:
        return np.empty((0, 0), dtype=np.float64)
    mat = np.asarray(vectors, dtype=np.float64)
    norms = np.linalg.norm(mat, axis=1)
    nonzero = norms > 0.0
    safe_norms = np.where(nonzero, norms, 1.0)
    unit = mat / safe_norms[:, np.newaxis]
    sims = unit @ unit.T
    if not np.all(nonzero):
        zero_mask = ~nonzero
        sims[zero_mask, :] = np.nan
        sims[:, zero_mask] = np.nan
    return sims


def upper_triangle_pairs(
    vectors: Sequence[Sequence[float]],
    threshold: float,
) -> list[tuple[int, int, float]]:
    """Return ``(i, j, cosine)`` for all ``i < j`` with ``cosine >= threshold``.

    Results are ordered deterministically in ascending ``(i, j)`` order.
    Pairs involving any zero-norm vector are excluded.
    """
    if len(vectors) < 2:
        return []
    sims = cosine_similarity_matrix(vectors)
    rows, cols = np.nonzero(np.triu(sims >= threshold, k=1))
    return [(int(i), int(j), float(sims[i, j])) for i, j in zip(rows, cols, strict=True)]


__all__ = ["cosine_similarity_matrix", "upper_triangle_pairs"]
