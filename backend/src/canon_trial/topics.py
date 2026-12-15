"""Generic topic-merge methods over fused works (trial home; moves
upstream into bibliocanon once proven in the mapper).

Everything here is pure: no imports beyond the standard library and
numpy-free. Embedding grouping takes vectors as plain float lists, so
the caller picks the model.

Schemes are the bibliocanon topic schemes (``openalex-topic``, ``mesh``,
``fos``, ``asjc``, ...). Terms are compared on ``(scheme,
normalize_label(name))``: the same rule bibliocanon uses to fuse topics.
"""

import itertools
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass


def normalize_label(label: str) -> str:
    """Casefolded, punctuation-free, single-spaced label.

    Diacritics fold to their base letter so ``Behçet`` and ``Behcet``
    meet. Everything else (hyphens, slashes, parentheses) drops out;
    labels are compared on letters and digits only.
    """
    text = unicodedata.normalize("NFKD", label)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.casefold()
    text = re.sub(r"[^0-9a-z]+", " ", text)
    return " ".join(text.split())


def term_key(scheme: str, name: str) -> tuple[str, str]:
    """The stable (scheme, normalized name) key of one topic row."""
    return (scheme, normalize_label(name))


@dataclass(frozen=True)
class TopicPair:
    """One unordered cross-scheme topic pair with its counts."""

    scheme_a: str
    term_a: str  # normalized
    scheme_b: str
    term_b: str  # normalized
    n_both: int
    n_a: int
    n_b: int
    n_docs: int


def coassignment_counts(
    works_topics: Iterable[Sequence[Mapping[str, str]]],
) -> list[TopicPair]:
    """Count every unordered pair of same-normalized topics from
    different schemes over works.

    ``works_topics`` yields one work's topic rows, each row a mapping
    with ``scheme`` and ``name``. A pair counts once per work that
    carries both terms.
    """
    both: Counter[tuple[str, str, str, str]] = Counter()
    per_scheme: dict[tuple[str, str], int] = Counter()  # term key -> works carrying it
    docs_by_scheme_pair: Counter[tuple[str, str]] = Counter()
    for topics in works_topics:
        keys = sorted(
            {term_key(t["scheme"], t["name"]) for t in topics if t.get("scheme") and t.get("name")}
        )
        schemes = {scheme for scheme, _ in keys}
        for scheme_a, scheme_b in itertools.combinations(sorted(schemes), 2):
            docs_by_scheme_pair[(scheme_a, scheme_b)] += 1
        for key in keys:
            per_scheme[key] += 1
        for i, key_a in enumerate(keys):
            for key_b in keys[i + 1 :]:
                if key_a[0] == key_b[0]:
                    continue
                lo, hi = sorted([key_a, key_b])
                both[(lo[0], lo[1], hi[0], hi[1])] += 1
    pairs: list[TopicPair] = []
    for (scheme_a, term_a, scheme_b, term_b), n_both in both.items():
        docs = docs_by_scheme_pair[(scheme_a, scheme_b)] or (scheme_b, scheme_a)
        n_a = per_scheme[(scheme_a, term_a)]
        n_b = per_scheme[(scheme_b, term_b)]
        pairs.append(
            TopicPair(
                scheme_a=scheme_a,
                term_a=term_a,
                scheme_b=scheme_b,
                term_b=term_b,
                n_both=n_both,
                n_a=n_a,
                n_b=n_b,
                n_docs=docs if isinstance(docs, int) else 0,
            )
        )
    return pairs


def association_measures(pair: TopicPair) -> tuple[float, float, float]:
    """(P(B|A), PMI, Jaccard) for one counted pair.

    Probabilities live on the works tagged by both schemes (the sample
    where co-assignment is observable), so PMI compares the observed
    co-assignment against what those works' marginal rates predict.
    """
    n = max(pair.n_docs, 1)
    p_a = pair.n_a / n
    p_b = pair.n_b / n
    p_ab = pair.n_both / n
    p_b_given_a = p_ab / p_a if p_a > 0 else 0.0
    pmi = math.log2(p_ab / (p_a * p_b)) if p_a > 0 and p_b > 0 and p_ab > 0 else float("-inf")
    union = pair.n_a + pair.n_b - pair.n_both
    jaccard = pair.n_both / union if union > 0 else 0.0
    return p_b_given_a, pmi, jaccard


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    """Spearman rank correlation with average ranks for ties.

    None when fewer than 3 pairs or when either side has no variance.
    """
    n = len(xs)
    if n != len(ys) or n < 3:
        return None
    rank_x = _ranks(xs)
    rank_y = _ranks(ys)
    d2 = sum((rx - ry) ** 2 for rx, ry in zip(rank_x, rank_y, strict=True))
    return 1.0 - (6.0 * d2) / (n * (n * n - 1))


def _ranks(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        average = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = average
        i = j + 1
    return ranks


def group_topics(
    topics: Sequence[Mapping[str, object]],
    *,
    crosswalk: Mapping[tuple[str, str], set[tuple[str, str]]] | None = None,
    embeddings: Sequence[Sequence[float]] | None = None,
    similar_threshold: float = 0.85,
) -> list[dict]:
    """Group one work's topic chips side by side.

    Grouping ladder: identical normalized labels, then published or
    co-assignment crosswalk hits (``crosswalk`` maps a term key to the
    term keys it links to), then embedding similarity at or above
    ``similar_threshold`` (marked ``similar``; never merged silently).
    ``topics`` rows need ``scheme``, ``name`` plus whatever the caller
    wants echoed back (score, major, trust, source); ``embeddings``
    aligns by position.
    """
    keys = [term_key(str(t.get("scheme", "")), str(t.get("name", ""))) for t in topics]
    parent = list(range(len(topics)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[max(ri, rj)] = min(ri, rj)

    methods: dict[int, str] = {}
    crosswalk = crosswalk or {}

    # 1. identical normalized labels (same scheme and label were already
    # fused by bibliocanon; here it merges across schemes).
    by_label: dict[tuple[str, str], int] = {}
    for i, key in enumerate(keys):
        scheme, term = key
        label = term
        same = [(s, t) for s, t in by_label if t == label]
        if same:
            first = by_label[same[0]]
            union(i, first)
            methods[i] = "exact"
        else:
            by_label[(scheme, label)] = i

    # 2. crosswalk hits.
    for i, key in enumerate(keys):
        linked = crosswalk.get(key, set())
        for j, other in enumerate(keys):
            if i == j:
                continue
            if other in linked:
                union(i, j)
                methods.setdefault(i, "crosswalk")

    # 3. embedding similarity.
    if embeddings is not None and len(embeddings) == len(topics):
        for i in range(len(topics)):
            for j in range(i + 1, len(topics)):
                if find(i) == find(j):
                    continue
                cos = _cosine(embeddings[i], embeddings[j])
                if cos is not None and cos >= similar_threshold:
                    union(i, j)
                    if i not in methods and j not in methods:
                        methods[i] = "similar"

    groups: dict[int, list[int]] = {}
    for i in range(len(topics)):
        groups.setdefault(find(i), []).append(i)
    out: list[dict] = []
    for members in groups.values():
        member_rows = []
        for i in members:
            row = dict(topics[i])
            row["group_method"] = methods.get(i, "exact")
            member_rows.append(row)
        member_rows.sort(key=lambda r: (-_score(r), str(r.get("scheme"))))
        out.append({"members": member_rows})
    out.sort(key=lambda g: -sum(_score(m) for m in g["members"]))
    return out


def _score(row: Mapping[str, object]) -> float:
    value = row.get("score")
    if not isinstance(value, (int, float, str)):
        return 0.0
    try:
        return float(value)
    except ValueError:
        return 0.0


def _cosine(a: Sequence[float], b: Sequence[float]) -> float | None:
    if not a or len(a) != len(b):
        return None
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b, strict=True):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0.0 or nb == 0.0:
        return None
    return dot / math.sqrt(na * nb)
