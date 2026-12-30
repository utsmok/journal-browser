"""Mapper vectorized cosine similarity against the pure-Python formula."""

import math

import numpy as np
import pytest

from journal_browser.services.mapper import similarity, vocabulary
from journal_browser.services.mapper.similarity import upper_triangle_pairs


def _reference_cosine(a: list[float], b: list[float]) -> float | None:
    """Original pure-Python cosine implementation for numerical parity checks."""
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b, strict=True):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0.0 or nb == 0.0:
        return None
    return dot / (na * nb) ** 0.5


def _reference_pairs(vectors: list[list[float]], threshold: float) -> list[tuple[int, int, float]]:
    pairs: list[tuple[int, int, float]] = []
    for i in range(len(vectors)):
        for j in range(i + 1, len(vectors)):
            cos = _reference_cosine(vectors[i], vectors[j])
            if cos is not None and cos >= threshold:
                pairs.append((i, j, cos))
    return pairs


def test_numerical_equivalence_384d() -> None:
    rng = np.random.default_rng(12345)
    # Build 60 vectors including near-duplicates so many pairs cross 0.85.
    base = rng.normal(size=(20, 384))
    noisy = base + rng.normal(scale=0.15, size=(20, 384))
    other = rng.normal(size=(20, 384))
    vectors = np.vstack([base, noisy, other]).tolist()

    ref_pairs = _reference_pairs(vectors, 0.85)
    got_pairs = upper_triangle_pairs(vectors, 0.85)
    assert [(i, j) for i, j, _ in got_pairs] == [(i, j) for i, j, _ in ref_pairs]
    for (_, _, got_cos), (_, _, ref_cos) in zip(got_pairs, ref_pairs, strict=True):
        assert abs(got_cos - ref_cos) <= 1e-12
        assert round(got_cos, 4) == round(ref_cos, 4)


def test_2d_vectors_zero_identical_and_boundary() -> None:
    # Exact angles around threshold 0.85: cos(theta) = 0.85 -> sin(theta) = sqrt(1 - 0.85^2).
    cos_below = 0.849999
    cos_exact = 0.85
    cos_above = 0.850001
    vectors = [
        [1.0, 0.0],  # 0: reference axis
        [1.0, 0.0],  # 1: identical to 0 (cos = 1.0)
        [-1.0, 0.0],  # 2: opposite to 0 (cos = -1.0)
        [0.0, 0.0],  # 3: zero vector
        [cos_below, math.sqrt(1.0 - cos_below**2)],  # 4: just below 0.85
        [cos_exact, math.sqrt(1.0 - cos_exact**2)],  # 5: right at 0.85
        [cos_above, math.sqrt(1.0 - cos_above**2)],  # 6: just above 0.85
        [0.0, 1.0],  # 7: orthogonal to 0
    ]

    assert all(i != 3 and j != 3 for i, j, _ in upper_triangle_pairs(vectors, -2.0))

    ref_pairs = _reference_pairs(vectors, 0.85)
    got_pairs = upper_triangle_pairs(vectors, 0.85)
    assert [(i, j) for i, j, _ in got_pairs] == [(i, j) for i, j, _ in ref_pairs]
    # Pair (0, 4) is strictly below 0.85; (0, 1), (0, 5), (0, 6) pass.
    pair_indices = {(i, j) for i, j, _ in got_pairs}
    assert (0, 1) in pair_indices
    assert (0, 4) not in pair_indices
    assert (0, 5) in pair_indices
    assert (0, 6) in pair_indices


def test_empty_and_single_vector_inputs() -> None:
    assert upper_triangle_pairs([], 0.85) == []
    assert upper_triangle_pairs([[1.0, 2.0]], 0.85) == []


def test_embed_groups_parity_with_zero_vectors() -> None:
    terms = ["alpha", "alpha variant", "beta", "zero term", "gamma"]
    strengths = [10, 5, 8, 9, 3]
    vectors = [
        [1.0, 0.0, 0.0],
        [0.98, 0.199, 0.0],  # cos ~ 0.98 with alpha
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0],  # zero vector stays isolated
        [0.0, 0.0, 1.0],
    ]
    groups = vocabulary._embed_groups(terms, strengths=strengths, vectors=vectors)
    assert groups[0] == {"label": "alpha", "terms": ["alpha", "alpha variant"]}
    singleton_terms = {g["label"] for g in groups[1:]}
    assert singleton_terms == {"beta", "zero term", "gamma"}


@pytest.mark.parametrize("block", [1, 7, 512])
def test_blocked_scoring_matches_reference(monkeypatch: pytest.MonkeyPatch, block: int) -> None:
    """Same pairs in the same order whatever the block size, zero vectors included."""
    monkeypatch.setattr(similarity, "_BLOCK", block)
    vectors = np.random.default_rng(99).normal(size=(25, 4)).tolist()
    vectors[3] = vectors[11] = [0.0] * 4
    got = upper_triangle_pairs(vectors, 0.2)
    ref = _reference_pairs(vectors, 0.2)
    assert [(i, j) for i, j, _ in got] == [(i, j) for i, j, _ in ref]
    assert got == sorted(got)
