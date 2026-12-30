"""Query-stage logic: live counts, local core coverage and the
missed-core panel, refinement flags, RM3-lite term suggestions, and
price previews.

Everything network-facing uses the pooled mapper OpenAlex client, so
the HTTP cache and the request log apply. Counts are filter-only calls
($0.0001 each); suggestions add one search call ($0.001). Core coverage
and the NOT-block candidates are computed locally from ``mapper_works``
text, no network.
"""

import asyncio
import copy
import math
import re
from collections import Counter
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from ...models import MapperProject, MapperWork
from . import clients as mapper_clients
from . import compile as compile_mod
from . import costs, projects

#: Page size for harvest runs and suggestion result pages (the
#: OpenAlex dialect caps per-page at 100).
PAGE_SIZE = 100

#: Refinement rule: a block with no core papers and at least this many
#: hits is offered for disabling.
REFINE_MIN_HITS = 100

_TOKEN_RE = re.compile(r"[a-z0-9]+")

STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "but",
        "by",
        "can",
        "could",
        "for",
        "from",
        "has",
        "have",
        "how",
        "in",
        "into",
        "is",
        "it",
        "its",
        "may",
        "might",
        "of",
        "on",
        "or",
        "our",
        "per",
        "s",
        "t",
        "than",
        "that",
        "the",
        "their",
        "then",
        "there",
        "these",
        "this",
        "those",
        "to",
        "under",
        "up",
        "was",
        "we",
        "were",
        "what",
        "when",
        "which",
        "who",
        "whose",
        "why",
        "will",
        "with",
        "within",
        "without",
        "using",
        "used",
        "use",
        "study",
        "studies",
        "paper",
        "papers",
        "article",
        "articles",
        "results",
        "result",
        "methods",
        "method",
        "approach",
        "approaches",
        "based",
        "analysis",
        "effect",
        "effects",
        "new",
        "novel",
        "propose",
        "proposed",
        "shows",
        "show",
        "also",
        "however",
        "thus",
    }
)


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in STOPWORDS]


def _grams(tokens: list[str]) -> set[str]:
    """One- and two-word grams, the candidate unit for RM3 terms and
    missed-core repair terms."""
    return {" ".join(tokens[i : i + n]) for n in (1, 2) for i in range(len(tokens) - n + 1)}


def _term_tokens(term: dict[str, Any]) -> list[str]:
    return _tokens(compile_mod.normalize_term(term)["text"])


def _stem_matches(word: str, token: str) -> bool:
    """Approximation of OpenAlex's dictionary stemmer: exact match, or a
    shared prefix of at least four characters (``teen`` matches
    ``teens``). Exact quotes are the only stable anchor; this is good
    enough to explain why a core paper misses a block."""
    return token == word or (len(word) >= 4 and token.startswith(word))


def _match_tokens(text_tokens: list[str], words: list[str]) -> bool:
    """All words appear as a consecutive run, with prefix matching per
    word (stem terms, which is how OpenAlex matches bare words)."""
    if not words:
        return False
    for start in range(0, len(text_tokens) - len(words) + 1):
        if all(_stem_matches(w, text_tokens[start + i]) for i, w in enumerate(words)):
            return True
    return False


def terms_of(tree: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Every enabled term of a tree with its normalized text, mode, ids
    and compiled clause: ``{id, block_id, text, field, mode, key,
    value}``. ``block_id`` is ``None`` for NOT-block terms."""
    out: list[dict[str, Any]] = []
    tree = tree or {}
    blocks = [b for b in (tree.get("concepts") or []) if b.get("enabled", True)]
    for block in blocks:
        block_id = str(block.get("id") or "")
        for term in block.get("terms") or []:
            if not term.get("enabled", True):
                continue
            norm = compile_mod.normalize_term(term)
            if not norm["text"]:
                continue
            out.append(
                {
                    "id": str(term.get("id") or ""),
                    "block_id": block_id,
                    "text": norm["text"],
                    "field": norm["field"],
                    "mode": norm["mode"],
                    "key": compile_mod.term_filter_key(norm),
                    "value": compile_mod.term_clause(norm),
                }
            )
    not_raw = tree.get("not")
    if isinstance(not_raw, dict):
        not_raw = not_raw.get("terms")
    for term in not_raw or []:
        if not term.get("enabled", True):
            continue
        norm = compile_mod.normalize_term(term)
        if not norm["text"]:
            continue
        out.append(
            {
                "id": str(term.get("id") or ""),
                "block_id": None,
                "text": norm["text"],
                "field": norm["field"],
                "mode": norm["mode"],
                "key": compile_mod.term_filter_key(norm),
                "value": compile_mod.term_clause(norm),
            }
        )
    return out


def core_coverage(
    works: list[MapperWork],
    terms: list[dict[str, Any]],
    background: list[MapperWork] | None = None,
    *,
    background_counts: bool = True,
) -> dict[str, Any]:
    """Which core papers match which term and block, computed locally
    against title and abstract. Returns ``per_term`` and ``per_block``
    maps of term/block id -> matched work ids, ``missed`` (one entry
    per core paper that misses at least one block, with its present
    terms and ranked repair candidates), ``unique_term`` (per term: the
    stored papers the term alone keeps in the query) and
    ``expand_block`` (per block: the stored papers disabling the block
    would add). The last two need ``background`` (every stored paper)
    and ``background_counts``; otherwise they stay empty and the
    background only ranks the repair candidates."""
    block_ids = sorted({t["block_id"] for t in terms if t["block_id"] is not None})
    prepared = [(term, _term_tokens(term)) for term in terms]
    per_term: dict[str, list[int]] = {}
    per_block: dict[str, set[int]] = {}
    missed: list[dict[str, Any]] = []
    unique_term: dict[str, int] = {}
    expand_block: dict[str, int] = {}
    background_df: Counter[str] = Counter()

    for work in background or []:
        text_tokens = _tokens(f"{work.title or ''} {work.abstract or ''}")
        background_df.update(_grams(text_tokens))
        if not block_ids or not background_counts:
            continue
        matched = [term for term, words in prepared if _match_tokens(text_tokens, words)]
        matched_blocks = {t["block_id"] for t in matched}
        for term in matched:
            same_block = [t for t in matched if t["block_id"] == term["block_id"]]
            if len(same_block) == 1:
                unique_term[term["id"]] = unique_term.get(term["id"], 0) + 1
        for block_id in block_ids:
            if block_id not in matched_blocks and matched_blocks >= set(block_ids) - {block_id}:
                expand_block[block_id] = expand_block.get(block_id, 0) + 1

    for work in works:
        text_tokens = _tokens(f"{work.title or ''} {work.abstract or ''}")
        present: list[str] = []
        matched_blocks: set[str] = set()
        for term, words in prepared:
            if _match_tokens(text_tokens, words):
                per_term.setdefault(term["id"], []).append(work.id)
                present.append(term["id"])
                if term["block_id"] is not None:
                    per_block.setdefault(term["block_id"], set()).add(work.id)
                    matched_blocks.add(term["block_id"])
        missing = [block_id for block_id in block_ids if block_id not in matched_blocks]
        if missing:
            missed.append(
                {
                    "work_id": work.id,
                    "title": work.title,
                    "year": work.year,
                    "missing_blocks": missing,
                    "present_terms": present,
                    "candidates": _repair_candidates(work, prepared, background_df),
                }
            )
    return {
        "per_term": per_term,
        "per_block": {k: sorted(v) for k, v in per_block.items()},
        "missed": missed,
        "unique_term": unique_term,
        "expand_block": expand_block,
    }


def _contained_in_query(text: str, prepared: list[tuple[dict[str, Any], list[str]]]) -> bool:
    """True when any query term matches inside ``text``, so the text is
    already covered by a clause."""
    words = _tokens(text)
    if not words:
        return True
    return any(_match_tokens(words, term_words) for _, term_words in prepared)


def _repair_candidates(
    work: MapperWork,
    prepared: list[tuple[dict[str, Any], list[str]]],
    background_df: Counter[str],
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Repair terms for one missed core paper: its title/abstract grams
    plus its stored MeSH headings, keywords and topics that no query
    clause contains, ranked by background rarity (document frequency
    over the stored papers, rarest first)."""
    rows: dict[str, dict[str, Any]] = {}
    text = f"{work.title or ''} {work.abstract or ''}"
    for gram in _grams(_tokens(text)):
        if _contained_in_query(gram, prepared):
            continue
        rows[gram] = {"text": gram, "source": "term", "works": background_df.get(gram, 0)}
    for topic in getattr(work, "topics", None) or []:
        if not isinstance(topic, dict):
            continue
        name = " ".join(str(topic.get("name") or "").split()).strip().lower()
        if not name or _contained_in_query(name, prepared):
            continue
        scheme = str(topic.get("scheme") or "")
        entry: dict[str, Any] = {
            "text": name,
            "source": {"mesh": "mesh", "keyword": "keyword"}.get(scheme, "topic"),
            "works": background_df.get(name, 0),
        }
        if scheme == "mesh" and topic.get("id"):
            entry["mesh"] = compile_mod.short_id(str(topic["id"]))
        rows[name] = entry
    ranked = sorted(
        rows.values(), key=lambda row: (row["works"], -len(row["text"].split()), row["text"])
    )
    return ranked[:limit]


def _tree_without(tree: dict[str, Any] | None, node_id: str) -> dict[str, Any]:
    """A copy of the tree with one term or block disabled, for the
    minus-node unique-yield counts."""
    clone = copy.deepcopy(tree or {})
    for block in clone.get("concepts") or []:
        if str(block.get("id") or "") == node_id:
            block["enabled"] = False
            return clone
        for term in block.get("terms") or []:
            if str(term.get("id") or "") == node_id:
                term["enabled"] = False
                return clone
    return clone


async def _gather_counts(client: Any, filters_list: list[dict[str, Any]]) -> list[int]:
    """Counts for several filter dicts, throttled to the client's
    concurrency (5)."""
    sem = asyncio.Semaphore(5)

    async def one(filters: dict[str, Any]) -> int:
        async with sem:
            return int(await client.works.count(filters=filters))

    return list(await asyncio.gather(*(one(f) for f in filters_list)))


async def counts(
    session: AsyncSession, project: MapperProject, tree: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Live OpenAlex counts for a tree: per term, per block, total, plus
    the year histogram (one group_by), local core coverage with the
    missed-core panel and repair candidates, refinement flags, and
    unique yields. ``tree`` defaults to the stored tree.

    Unique yield per node: per term, the hits only that term keeps in
    the query (``total - count(query without the term)``); per block,
    the hits disabling the block would add (``count(query without the
    block) - total`` — in an AND-of-OR tree no hit ever depends on one
    block alone). Each node therefore costs one extra count call, and
    stored papers give the same numbers locally for free."""
    tree = tree if tree is not None else (project.query_tree or {})
    scope = compile_mod.scope_filters(project)
    result = compile_mod.compile(tree, scope=scope)
    all_terms = terms_of(tree)
    blocks = result["blocks"]
    pairs = await projects.papers(
        session,
        project.id,
        work_options=(
            load_only(
                MapperWork.id,
                MapperWork.title,
                MapperWork.abstract,
                MapperWork.year,
                MapperWork.topics,
            ),
        ),
    )
    core = [work for paper, work in pairs if paper.state == "core"]
    stored = [work for _, work in pairs]
    coverage = core_coverage(core, [t for t in all_terms if t["block_id"]], background=stored)

    if result["n_terms"] == 0:  # scope alone is not a query
        return {
            "empty": True,
            "warnings": result["warnings"],
            "query_string": "",
            "filter": {},
            "n_terms": 0,
            "n_blocks": 0,
            "per_term": [],
            "per_block": [],
            "total": 0,
            "years": [],
            "core": coverage,
            "refine": [],
        }

    client = await mapper_clients.openalex()
    query_terms = result["terms"]
    minus_ids = [t["id"] for t in query_terms] + [b["id"] for b in blocks]
    minus_filters = [
        compile_mod.compile(_tree_without(tree, node_id), scope=scope)["filter"]
        for node_id in minus_ids
    ]
    term_counts, block_counts, total, minus_counts, year_page = await asyncio.gather(
        _gather_counts(client, [{**scope, t["key"]: t["value"]} for t in query_terms]),
        _gather_counts(client, [{**scope, **b["filter"]} for b in blocks]),
        client.works.count(filters=result["filter"]),
        _gather_counts(client, minus_filters),
        client.works.group_by("publication_year", filters=result["filter"]),
    )
    minus_by_id = dict(zip(minus_ids, minus_counts, strict=True))
    calls = counts_call_mix(result)
    await projects.log_event(
        session,
        project.id,
        "query.counts",
        {
            "queries": {
                "openalex": result["query_string"],
                **{name: out["query"] for name, out in compile_mod.dialects(tree).items()},
            },
            "total": int(total),
            "per_term": {t["id"]: count for t, count in zip(query_terms, term_counts, strict=True)},
            "per_block": {b["id"]: count for b, count in zip(blocks, block_counts, strict=True)},
            "calls": calls,
            "usd": costs.price(calls),
        },
    )

    per_term_out = [
        {
            "id": t["id"],
            "block_id": t["block_id"],
            "count": count,
            "core": len(coverage["per_term"].get(t["id"], [])),
            "unique": max(0, total - minus_by_id[t["id"]]),
            "unique_local": coverage["unique_term"].get(t["id"], 0),
        }
        for t, count in zip(query_terms, term_counts, strict=True)
    ]
    per_block_out = [
        {
            "id": b["id"],
            "count": count,
            "core": len(coverage["per_block"].get(b["id"], [])),
            "refine": count >= REFINE_MIN_HITS and not coverage["per_block"].get(b["id"]),
            "unique": max(0, total - minus_by_id[b["id"]]),
            "expand": max(0, minus_by_id[b["id"]] - total),
            "expand_local": coverage["expand_block"].get(b["id"], 0),
        }
        for b, count in zip(blocks, block_counts, strict=True)
    ]
    years = [
        {
            "year": int(bucket.key) if bucket.key and bucket.key.isdigit() else None,
            "count": bucket.count,
        }
        for bucket in year_page.results
    ]
    years.sort(key=lambda row: (row["year"] is None, -(row["year"] or 0)))

    return {
        "empty": False,
        "warnings": result["warnings"],
        "query_string": result["query_string"],
        "filter": result["filter"],
        "n_terms": result["n_terms"],
        "n_blocks": result["n_blocks"],
        "per_term": per_term_out,
        "per_block": per_block_out,
        "total": int(total),
        "years": years,
        "core": coverage,
        "refine": [row for row in per_block_out if row["refine"]],
    }


def _abstract_text(work: Any) -> str:
    """Rebuild the abstract string from OpenAlex's inverted index."""
    inverted = getattr(work, "abstract_inverted_index", None)
    if not inverted:
        return ""
    positions: list[tuple[int, str]] = []
    for word, idxs in inverted.items():
        positions.extend((i, word) for i in idxs)
    return " ".join(w for _, w in sorted(positions))


async def suggestions(
    session: AsyncSession, project: MapperProject, tree: dict[str, Any] | None = None
) -> dict[str, Any]:
    """RM3-lite expansion terms from the current query's top 50 results,
    plus NOT-block candidates from papers the user excluded (terms that
    occur mostly in excluded papers). One search call; the rest is
    local. Single-word proposals must clear a specificity check against
    the stored papers (the background sample): a word that shows up in
    a third of them, or is under three times as concentrated in the
    top results as in the background, is too generic to propose — the
    eval found single quoted generic words opening the query's blocks
    (docs/dev/lit-wizard/eval/EvalBench/RESULTS.md, test 1). Single
    words are proposed stemmed, not quoted."""
    tree = tree if tree is not None else (project.query_tree or {})
    scope = compile_mod.scope_filters(project)
    result = compile_mod.compile(tree, scope=scope)
    if result["n_terms"] == 0:  # scope alone is not a query
        return {"rm3": [], "not_candidates": [], "warnings": result["warnings"]}

    existing = {compile_mod.normalize_term(t)["text"].lower() for t in terms_of(tree)}
    pairs = await projects.papers(
        session,
        project.id,
        work_options=(load_only(MapperWork.id, MapperWork.title, MapperWork.abstract),),
    )
    background_df: Counter[str] = Counter()
    for _, work in pairs:
        background_df.update(_grams(_tokens(f"{work.title or ''} {work.abstract or ''}")))
    n_background = len(pairs)

    client = await mapper_clients.openalex()
    page = await client.works.search(filters=result["filter"], page_size=50)

    df: Counter[str] = Counter()
    for work in page.results:
        grams = _grams(_tokens(f"{work.title or ''} {_abstract_text(work)}"))
        df.update(grams)
    n_results = max(1, len(page.results))

    rm3: list[dict[str, Any]] = []
    for gram, count in sorted(df.items(), key=lambda kv: (-kv[1], kv[0])):
        if count < 2 or gram in existing:
            continue
        mode = "phrase" if " " in gram else "stem"
        if mode == "stem" and n_background >= 5:
            in_background = background_df.get(gram, 0)
            concentration = (count / n_results) / max(in_background / n_background, 1e-9)
            if in_background >= 0.3 * n_background or concentration < 3:
                continue
        rm3.append({"text": gram, "works": count, "source": "rm3", "mode": mode})
        if len(rm3) >= 10:
            break

    # NOT candidates: tokens overrepresented in excluded papers versus
    # everything else, with their counts so the user sees what a NOT
    # removes. Needs at least three papers on each side to say anything.
    excl_df: Counter[str] = Counter()
    rest_df: Counter[str] = Counter()
    n_excl = n_rest = 0
    for paper, work in pairs:
        tokens = set(_tokens(f"{work.title or ''} {work.abstract or ''}"))
        if paper.state == "excluded":
            excl_df.update(tokens)
            n_excl += 1
        else:
            rest_df.update(tokens)
            n_rest += 1
    not_candidates: list[dict[str, Any]] = []
    if n_excl >= 3 and n_rest >= 3:
        for token, count in excl_df.most_common():
            share_excl = count / n_excl
            share_rest = rest_df.get(token, 0) / n_rest
            if share_excl >= 0.3 and share_excl >= 3 * max(share_rest, 1e-9):
                not_candidates.append(
                    {
                        "text": token,
                        "works": count,
                        "source": "excluded",
                        "mode": "stem",
                    }
                )
            if len(not_candidates) >= 5:
                break

    return {"rm3": rm3, "not_candidates": not_candidates, "warnings": result["warnings"]}


def counts_call_mix(result: dict[str, Any]) -> dict[str, int]:
    """The OpenAlex call mix of one counts run: the per-term and
    per-block counts, the total, the year group_by, and the minus-node
    count per term and block that backs the unique yields. Empty for an
    empty tree."""
    if not result["n_terms"]:
        return {}
    nodes = result["n_terms"] + result["n_blocks"]
    return {"search": 2 * nodes + 2}


def price_counts(
    tree: dict[str, Any] | None, project: MapperProject | None = None
) -> dict[str, Any]:
    """Call mix and USD for a counts run over a tree."""
    scope = compile_mod.scope_filters(project) if project is not None else None
    result = compile_mod.compile(tree, scope=scope)
    calls = counts_call_mix(result)
    return {"calls": calls, "usd": costs.price(calls), "action": "counts"}


def price_harvest(total: int | None) -> dict[str, Any]:
    """Call mix and USD for a harvest that pages ``total`` hits at
    :data:`PAGE_SIZE`; without a total, one page."""
    pages = max(1, math.ceil(total / PAGE_SIZE)) if total else 1
    calls = {"search": pages}
    return {"calls": calls, "usd": costs.price(calls), "action": "harvest", "pages": pages}
