"""Gap verdicts, closest-work reranking, and gap quotes.

The verdict logic mirrors the Luuk `attention.ts` rules (per-group
expected counts, deficit/surplus ratios, an absolute gap flag for bench
rows) plus the calibration the Luuk follow-up added: thresholds are
checked against simulated independence matrices built from the map's own
dispersion, so the false-deficit rate is reported instead of assumed.

Quotes are verbatim sentences from open full text (Europe PMC
``fullTextXML``, CORE through slice E's helper in options.py) that match
gap cue phrases. Nothing is generated, which removes the fabricated-quote
failure mode by construction.

``sentences_from_jats`` has three outcomes for a work's full text.
``None`` means the document does not parse or is not a full article (no
body, as for a record Europe PMC withholds): the work could not be read.
``[]`` means the full text was read and holds no gap sentence. A list
holds the verbatim sentences. ``gap_quotes`` adds nothing to the map for
the first two, logs any other failure of a work as a failure of that
work, and lets a rate limit or an exhausted quota propagate, so the
client's pace holds.
"""

import asyncio
import logging
import re
import xml.etree.ElementTree as ET
from typing import Any

import numpy as np
from bibliofabric.exceptions import (
    NotFoundError,
    QuotaExhaustedError,
    RateLimitError,
    ValidationError,
    WithheldError,
)
from bibliofabric.jats import localname, parse_jats, text

logger = logging.getLogger(__name__)

#: Sentences that name a gap. Matched case-insensitively on the lowercase
#: sentence text.
GAP_CUES = (
    "remain unclear",
    "remains unclear",
    "are lacking",
    "is lacking",
    "few studies",
    "has not been",
    "have not been",
    "future studies should",
    "little is known",
    "unknown whether",
    "poorly understood",
)

_VERDICTS = ("deficit", "surplus", "as expected", "not judged")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(0-9])")
_CUE_RE = re.compile("|".join(re.escape(cue) for cue in GAP_CUES), re.IGNORECASE)


def expected_counts(
    cells: list[dict[str, Any]],
    *,
    column_kinds: dict[str, str],
    baseline_rows: set[str],
) -> dict[str, float | None]:
    """Per-cell expected count under independence, computed within each
    column-kind group (devices, organ pairs) over baseline rows only.
    The Luuk baseline: row group total x column total / group total, so
    each group's expectations sum back to the group's total."""
    row_kind: dict[tuple[str, str], float] = {}
    col_total: dict[str, float] = {}
    group_total: dict[str, float] = {}
    for cell in cells:
        row, col = cell["m"], cell["t"]
        if row not in baseline_rows:
            continue
        kind = column_kinds.get(col)
        if kind is None:
            continue
        row_kind[row, kind] = row_kind.get((row, kind), 0.0) + cell["total"]
        col_total[col] = col_total.get(col, 0.0) + cell["total"]
        group_total[kind] = group_total.get(kind, 0.0) + cell["total"]
    out: dict[str, float | None] = {}
    for cell in cells:
        row, col = cell["m"], cell["t"]
        kind = column_kinds.get(col)
        total = group_total.get(kind, 0.0)
        if row not in baseline_rows or not total:
            out[f"{row}|{col}"] = None
            continue
        expected = row_kind.get((row, kind), 0.0) * col_total.get(col, 0.0) / total
        out[f"{row}|{col}"] = round(expected, 1)
    return out


def _dispersion(cells: list[float], expected: list[float]) -> float | None:
    """Negative-binomial size from the moments of total/expected over
    judged cells; None when the counts look Poisson (var <= mean)."""
    ratios = np.array([c / e for c, e in zip(cells, expected, strict=True) if e > 0])
    if len(ratios) < 3:
        return None
    mean = float(ratios.mean())
    var = float(ratios.var())
    if var <= mean:
        return None
    return mean * mean / (var - mean)


def _negbinomial(rng: np.random.Generator, mean: float, size: float | None) -> float:
    if size is None or size <= 0 or mean <= 0:
        return float(rng.poisson(max(mean, 0.0)))
    p = size / (size + mean)
    return float(rng.negative_binomial(size, p))


def calibrate(
    expected: dict[str, float | None],
    totals: dict[str, int],
    *,
    min_expected: float,
    deficit_ratio: float,
    surplus_ratio: float,
    seed: int = 42,
    simulations: int = 2000,
) -> dict[str, Any]:
    """Simulate independence matrices with the map's measured dispersion
    and report how often the fixed rules misfire. The result goes into
    map.json so the view can show calibrated thresholds and rates."""
    judged = [
        (float(totals[k]), e) for k, e in expected.items() if e is not None and e >= min_expected
    ]
    observed_cells = [c for c, _e in judged]
    observed_expected = [e for _c, e in judged]
    phi = _dispersion(observed_cells, observed_expected)
    rng = np.random.default_rng(seed)
    deficit_hits = 0
    surplus_hits = 0
    if judged:
        expected_arr = np.array(observed_expected)
        for _ in range(simulations):
            sim = np.array([_negbinomial(rng, e, phi) for e in expected_arr])
            deficit_hits += int(np.sum(sim <= deficit_ratio * expected_arr))
            surplus_hits += int(np.sum(sim >= surplus_ratio * expected_arr))
        n = len(judged) * simulations
    else:
        n = 0
    return {
        "dispersion_size": round(phi, 2) if phi is not None else None,
        "simulated_matrices": simulations,
        "judged_cells": len(judged),
        "false_deficit_rate": round(deficit_hits / n, 4) if n else None,
        "false_surplus_rate": round(surplus_hits / n, 4) if n else None,
        "rules": {
            "min_expected": min_expected,
            "deficit_ratio": deficit_ratio,
            "surplus_ratio": surplus_ratio,
        },
    }


def verdict(
    total: int,
    expected: float | None,
    *,
    min_expected: float,
    deficit_ratio: float,
    surplus_ratio: float,
) -> str | None:
    """The Luuk judge(): None when the column comparison does not apply."""
    if expected is None:
        return None
    if expected < min_expected:
        return "not judged"
    if total <= expected * deficit_ratio:
        return "deficit"
    if total >= expected * surplus_ratio:
        return "surplus"
    return "as expected"


def is_gap(total: int, *, gap_papers: float, bench_row: bool) -> bool:
    return bench_row and total < gap_papers


def _rerank(rerank_fn: Any, statement: str, passages: list[str]) -> list[float] | None:
    """Cross-encoder scores, or None when the reranker is unavailable
    (no model on disk and no network)."""
    if not passages:
        return None
    if rerank_fn is None:
        return None
    try:
        return [float(s) for s in rerank_fn(statement, passages)]
    except Exception:
        return None


def closest_works(
    statement: str,
    candidates: list[dict[str, Any]],
    *,
    rerank_fn: Any = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """The works that come closest to a probe's gap statement, ranked by
    a cross-encoder over title plus abstract; harvest order (citations)
    without the reranker."""
    if not candidates:
        return []
    passages = [f"{c['title']}. {c.get('abstract') or ''}"[:1500] for c in candidates]
    scores = _rerank(rerank_fn, statement, passages)
    ranked = []
    for index, work in enumerate(candidates):
        score = scores[index] if scores is not None else None
        ranked.append(((-1.0 if score is None else -score), index, score, work))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [
        {
            "work_id": work["work_id"],
            "openalex_id": work.get("openalex_id"),
            "doi": work.get("doi"),
            "title": work["title"],
            "year": work.get("year"),
            "score": round(score, 4) if score is not None else None,
        }
        for _key, _index, score, work in ranked[:limit]
    ]


def sentences_from_jats(xml_text: str, source_url: str) -> list[dict[str, str]] | None:
    """Verbatim gap sentences from one JATS full text, or None when the
    document does not parse or is not a full article (no body, as for a
    withheld or abstract-only record). None says the full text could not
    be read; [] says it was read and holds no gap sentence. Each result
    names its source URL; nothing here is rewritten or generated."""
    # expat refuses a str that carries an XML declaration, so both parses read the same bytes.
    data = xml_text.encode()
    try:
        article = parse_jats(data)
    except ValidationError:
        return None
    if not article.has_body:
        return None
    paragraphs = [
        text(p) for p in ET.fromstring(data).iter() if localname(p.tag) in ("p", "sp", "list-item")
    ]
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for paragraph in paragraphs:
        for sentence in _SENTENCE_SPLIT.split(paragraph):
            if not 40 <= len(sentence) <= 400 or not _CUE_RE.search(sentence):
                continue
            if sentence in seen:
                continue
            seen.add(sentence)
            found.append({"quote": sentence, "url": source_url})
    return found


async def gap_quotes(
    works: list[dict[str, Any]],
    *,
    europepmc: Any = None,
    core_sentences: Any = None,
    statement: str = "",
    rerank_fn: Any = None,
    max_works: int = 30,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Verbatim gap sentences from the full text of the candidate works
    (Europe PMC open access, CORE through slice E's options helper when
    it has landed), ranked by the cross-encoder against the statement.

    A work without open full text, or whose document is not a full
    article, adds nothing. Any other error is logged as a failure of that
    work. A rate limit or an exhausted quota propagates, so the client's
    pace holds for whatever runs next."""
    quotes: list[dict[str, Any]] = []
    asked = 0
    for work in works:
        if asked >= max_works or len(quotes) >= limit * 3:
            break
        pmcid = work.get("pmcid")
        doi = work.get("doi")
        if pmcid and europepmc is not None:
            asked += 1
            try:
                doc = await europepmc.full_text_xml(pmcid)
                sentences = sentences_from_jats(
                    doc.xml, f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/"
                )
            except (NotFoundError, WithheldError):
                continue  # no open full text for this work
            except (RateLimitError, QuotaExhaustedError):
                raise  # the pace must hold for the next caller
            except Exception:
                logger.warning("gap quotes: full text of %s failed", pmcid, exc_info=True)
                continue
            quotes.extend(sentences or [])
        elif doi and core_sentences is not None and asked < max_works:
            asked += 1
            try:
                sentences = await core_sentences(doi)
            except (NotFoundError, WithheldError):
                continue
            except (RateLimitError, QuotaExhaustedError):
                raise
            except Exception:
                logger.warning("gap quotes: full text of %s failed", doi, exc_info=True)
                continue
            quotes.extend(
                {"quote": sentence, "url": f"https://core.ac.uk/search?q=%22{doi}%22"}
                for sentence in sentences
            )
    if not quotes:
        return []
    scores = await asyncio.to_thread(
        _rerank, rerank_fn, statement or "research gap", [q["quote"] for q in quotes]
    )
    for index, quote in enumerate(quotes):
        quote["score"] = round(scores[index], 4) if scores is not None else None
    quotes.sort(key=lambda q: -(q["score"] if q["score"] is not None else -1))
    return quotes[:limit]
