"""Candidate phrases for the vocabulary stage: RAKE extraction, the
S-stemmer for plural-only deduplication, Schwartz-Hearst abbreviation
pairs, and MMR ranking over bge embeddings.

Runs on the brief and the core papers' titles and abstracts. Pure text
processing plus embeddings passed in by the caller (works.embed_texts),
so the tests need no models and no network.
"""

import math
import re
from dataclasses import dataclass

#: Compact English stopword list (RAKE's delimiter words) plus the
#: boilerplate that opens abstracts.
STOPWORDS = frozenset(
    """a about above after again against all also am an and any are as at be
    because been before being below between both but by can cannot could did
    do does doing down during each few for from further had has have having he
    her here hers him his how however i if in into is it its itself just me
    more most my neither no nor not of off on once only or other our ours
    ourselves out over own same she should so some such than that the their
    theirs them then there these they this those though through to too under
    until up very was we were what when where which while who whom why will
    with within would you your yours yourself use used uses using show shows
    shown drives drive driven demonstrates demonstrated observed observed
    aim aims objective objectives purpose background method methods result
    results conclusion conclusions discuss discusses described describes
    describe present presents presented report reports reported""".split()  # noqa: SIM905
)

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-'&][A-Za-z0-9]+)*")
_SPLIT_RE = re.compile(r"[^A-Za-z0-9&'-]+")
#: Candidates never span a sentence.
_SENT_RE = re.compile(r"[.!?;]")
_PHRASE_MAX_WORDS = 6
#: Any token with a digit ("presentation 38", "420-nm") is abstract
#: bookkeeping, not search vocabulary.
_NUMERAL = re.compile(r"\d")


def phrase_ok(phrase: str) -> bool:
    """Usable search vocabulary: no numerals, no stop-word edges.

    One-off n-grams from seed abstracts ("presentation 38", "aims acne
    vulgaris") fail one of the two; the eval found they dominated the
    proposals otherwise.
    """
    words = phrase.split()
    if not words:
        return False
    if any(_NUMERAL.search(word) for word in words):
        return False
    return words[0] not in STOPWORDS and words[-1] not in STOPWORDS


def min_core_papers(n_core: int) -> int:
    """How many core papers must contain a phrase for it to be a
    proposal: 2, relaxed to a share (1) when the core is 2 papers or
    fewer, and no filter at 0."""
    if n_core <= 0:
        return 0
    if n_core <= 2:
        return 1
    return 2


def tokenize(text: str) -> list[str]:
    """Lowercase word tokens, keeping internal hyphens and apostrophes."""
    return [m.group(0).lower() for m in _WORD_RE.finditer(text)]


def s_stem(word: str) -> str:
    """The S-stemmer (Harman 1991): plural rules only, no Porter cuts.

    ``studies`` -> ``study``, ``loops`` -> ``loop``, ``gas`` stays
    ``gas``. Scientific words keep their tails, which is the point: the
    mapper never pre-stems what it sends to OpenAlex.
    """
    w = word.lower()
    if len(w) <= 3 or not w.endswith("s"):
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("sses"):
        return w[:-2]
    if w.endswith("ss"):
        return w
    if w.endswith("s"):
        return w[:-1]
    return w


def rake(text: str, *, min_freq: int = 1) -> list[tuple[str, float]]:
    """Noun-phrase-like candidates with RAKE scores, best first.

    Adjacent non-stopword runs are the candidates; each scores the sum
    of its words' degree/frequency ratios. Recurring single words
    (frequency >= ``min_freq``, default on: 3 when called through
    :func:`candidates_from_texts`) come along as one-word candidates.
    Candidates break at stopwords and never cross a sentence boundary.
    """
    freq: dict[str, int] = {}
    degree: dict[str, int] = {}
    candidates: list[list[str]] = []
    for sentence in _SENT_RE.split(text):
        current: list[str] = []
        for raw in _SPLIT_RE.split(sentence):
            if not raw:
                continue
            word = raw.lower()
            if word in STOPWORDS or len(word) < 2:
                if current:
                    candidates.append(current)
                current = []
                continue
            current.append(word)
            freq[word] = freq.get(word, 0) + 1
            degree[word] = degree.get(word, 0) + 1
        if current:
            candidates.append(current)
    # Co-occurrence degrees: one word in a candidate co-occurs with the rest.
    for candidate in candidates:
        for word in candidate:
            degree[word] += len(candidate) - 1

    def score(candidate: list[str]) -> float:
        return sum(degree[w] / freq[w] for w in candidate if freq.get(w))

    scored: dict[str, float] = {}
    for candidate in candidates:
        if len(candidate) > _PHRASE_MAX_WORDS:
            continue
        if len(candidate) == 1 and freq[candidate[0]] < min_freq:
            continue
        phrase = " ".join(candidate)
        value = score(candidate)
        if scored.get(phrase, 0.0) < value:
            scored[phrase] = value
    return sorted(scored.items(), key=lambda kv: -kv[1])


def candidates_from_texts(texts: list[str], *, top: int = 200) -> list[str]:
    """Deduplicated candidates over all texts, RAKE order.

    Multi-word runs plus single words seen at least three times.
    Deduplication runs through the S-stemmer so ``loop`` and ``loops``
    collapse to the first seen form; order is preserved. Phrases with
    numerals or stop-word edges never become candidates.
    """
    seen: dict[str, str] = {}
    ranked: list[tuple[str, float]] = []
    for text in texts:
        ranked.extend(rake(text, min_freq=3))
    ranked.sort(key=lambda kv: -kv[1])
    out: list[str] = []
    for phrase, _score in ranked:
        if not phrase_ok(phrase):
            continue
        key = " ".join(s_stem(w) for w in phrase.split())
        if key in seen:
            continue
        seen[key] = phrase
        out.append(phrase)
        if len(out) >= top:
            break
    return out


def plural_of(term: str) -> str:
    """One naive plural form for the under-match check."""
    words = term.split()
    if not words:
        return term
    last = words[-1]
    if re.search(r"[bcdfghjklmnpqrstvwxz]y$", last):
        plural = last[:-1] + "ies"
    elif re.search(r"(s|x|z|ch|sh)$", last):
        plural = last + "es"
    elif last.endswith("s"):
        plural = last
    else:
        plural = last + "s"
    return " ".join([*words[:-1], plural])


@dataclass
class Abbreviation:
    """One Schwartz-Hearst pair with its evidence sentence."""

    short: str
    long: str
    sentence: str = ""


_ABBR_IN_PARENS = re.compile(r"\(([^()]{2,40})\)")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
#: Words allowed inside a long form without carrying an abbreviation letter.
_FUNCTION_WORDS = frozenset(
    [
        "a",
        "an",
        "the",
        "of",
        "for",
        "in",
        "and",
        "or",
        "on",
        "to",
        "with",
        "by",
        "at",
        "from",
        "as",
        "into",
        "over",
        "under",
    ]
)


def abbreviations(texts: list[str]) -> list[Abbreviation]:
    """Schwartz-Hearst ``long form (ABBR)`` pairs from the given texts.

    Only the common order (definition before the parentheses) is
    matched: that covers nearly every abstract usage and keeps the
    matcher at a readable size.
    """
    pairs: dict[str, Abbreviation] = {}
    for text in texts:
        for sentence in _SENTENCE_SPLIT.split(text):
            if "(" not in sentence:
                continue
            for match in _ABBR_IN_PARENS.finditer(sentence):
                candidate = match.group(1)
                if not re.fullmatch(r"[A-Z][A-Za-z0-9&-]{1,19}", candidate):
                    continue
                if not any(ch.isupper() for ch in candidate[1:] + candidate[0]):
                    continue
                before = sentence[: match.start()].rstrip()
                long_form = _long_form(before, candidate)
                if long_form is None:
                    continue
                record = Abbreviation(
                    short=candidate, long=long_form.strip(), sentence=sentence.strip()
                )
                # First definition wins; later repeats add no evidence.
                pairs.setdefault(candidate.lower(), record)
    return sorted(pairs.values(), key=lambda a: a.short.lower())


def _long_form(before: str, candidate: str) -> str | None:
    """The word run immediately before the parentheses that matches the
    abbreviation's letters, or None.

    The abbreviation's last letter anchors the final word's initial;
    the remaining letters are consumed word by word in order, with a
    word allowed to carry several letters (``ECMO``: ``extracorporeal``
    supplies E and C). An extra leading word must be a function word.
    """
    words = _WORD_RE.findall(before)
    letters = [ch for ch in candidate if ch.isalpha()]
    if len(words) < 2 or not letters:
        return None
    if words[-1][0].lower() != letters[-1].lower():
        return None
    for length in (len(letters), len(letters) + 1):
        window = words[len(words) - length :]
        if _aligns_in_order(window, letters):
            return " ".join(window)
    return None


def _aligns_in_order(window: list[str], letters: list[str]) -> bool:
    """The letters appear in order across the window's words (a word may
    carry several); every non-function word carries at least one."""
    if len(window) < 2 or window[-1][0].lower() != letters[-1].lower():
        return False
    rest = letters[:-1]
    for word in window[:-1]:
        if word.lower() in _FUNCTION_WORDS:
            continue
        words_after = len(window) - 1 - window.index(word) - 1
        allowed = len(rest) - words_after
        carried = 0
        wl = word.lower()
        pos = 0
        while rest and carried < allowed and pos < len(wl):
            if wl[pos] == rest[0].lower():
                rest = rest[1:]
                carried += 1
            pos += 1
        if carried == 0:
            return False
    return True


def mmr(
    candidates: list[str],
    query_vec: list[float],
    candidate_vecs: list[list[float]],
    *,
    k: int = 40,
    lambda_: float = 0.7,
) -> list[dict]:
    """Maximal marginal relevance over cosine similarities to the brief.

    Returns ``[{"text", "score", "relevance"}]`` best first; ``score`` is
    the MMR objective of the pick, ``relevance`` the raw cosine to the
    brief.
    """
    if not candidates:
        return []
    relevance = [_cosine(vec, query_vec) or 0.0 for vec in candidate_vecs]
    sims: list[list[float]] = []
    for vec in candidate_vecs:
        sims.append([_cosine(vec, other) or 0.0 for other in candidate_vecs])
    remaining = set(range(len(candidates)))
    picked: list[int] = []
    out: list[dict] = []
    while remaining and len(picked) < k:
        best = None
        best_value = -math.inf
        for i in sorted(remaining):
            max_sim = max((sims[i][j] for j in picked), default=0.0)
            value = lambda_ * relevance[i] - (1 - lambda_) * max_sim
            if value > best_value:
                best_value = value
                best = i
        assert best is not None
        picked.append(best)
        remaining.discard(best)
        out.append(
            {
                "text": candidates[best],
                "score": round(best_value, 4),
                "relevance": round(relevance[best], 4),
            }
        )
    return out


def _cosine(a: list[float], b: list[float]) -> float | None:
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
