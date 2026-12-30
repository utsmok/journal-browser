"""Shared vectorized cosine similarity helpers for mapper services."""

from collections.abc import Sequence

import numpy as np

#: Rows scored per matrix product. The full N x N matrix of a large project
#: (7,000 topic names in production) would take 400 MB.
_BLOCK = 512


def upper_triangle_pairs(
    vectors: Sequence[Sequence[float]],
    threshold: float,
) -> list[tuple[int, int, float]]:
    """``(i, j, cosine)`` for all ``i < j`` with ``cosine >= threshold``, in
    ascending ``(i, j)`` order. A zero vector matches nothing."""
    if len(vectors) < 2:
        return []
    mat = np.asarray(vectors, dtype=np.float64)
    norms = np.linalg.norm(mat, axis=1)
    keep = np.flatnonzero(norms > 0.0)
    unit = mat[keep] / norms[keep, np.newaxis]
    pairs: list[tuple[int, int, float]] = []
    for start in range(0, len(keep), _BLOCK):
        sims = unit[start : start + _BLOCK] @ unit[start:].T
        rows, cols = np.nonzero(np.triu(sims >= threshold, k=1))
        pairs.extend(
            (int(keep[start + i]), int(keep[start + j]), float(sims[i, j]))
            for i, j in zip(rows, cols, strict=True)
        )
    return pairs


__all__ = ["upper_triangle_pairs"]
