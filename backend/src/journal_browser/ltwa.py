"""ISO 4 title abbreviation from the ISSN LTWA word table.

Pure module: no imports from harvest or services, so both sides may use it.
The harvest stores a computed ``journals.short_title``; nothing recomputes
at request time.

The LTWA table maps single words (and a few phrases) to their abbreviation.
A row without an abbreviation (the table's "n.a.") means the word is kept
as written, and so does a row whose abbreviation is the word itself
("remote-" gives "remote."). Articles, prepositions and conjunctions are
not in the table; ISO 4 drops them, and STOP_WORDS lists the ones this
module drops. A word entry ending in a dash is a prefix pattern: it
abbreviates every word that starts with the prefix, so the ``interna-``
entry covers "international" and "internationale"; the longest matching
prefix wins. Plurals are matched through their singular, because the
table lists most words in the singular. The table stores most
abbreviations in lower case; ISO 4 lists capitalize every abbreviated
word, so the output does too, also for sentence-case series titles
("Palgrave studies in marketing" gives "Palgrave Stud. Mark."). A title of one word is
returned unchanged, and words the table does not know are kept, so an
unknown title degrades to the title itself rather than to a wrong
abbreviation.
"""

from collections.abc import Iterable

#: Function words ISO 4 drops. The LTWA table has no rows for them, so the
#: list carries the common English, German, French, Spanish and Italian
#: articles, prepositions and conjunctions.
STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "in",
        "on",
        "at",
        "by",
        "for",
        "from",
        "to",
        "with",
        "der",
        "die",
        "das",
        "und",
        "la",
        "le",
        "les",
        "de",
        "del",
        "della",
        "di",
        "et",
    }
)

#: Longest phrase entry the matcher considers (words in one LTWA row).
_MAX_PHRASE = 4

_STRIP_CHARS = " \t,;:()[]{}/\\'\"!?."


def _singular(word: str) -> tuple[str, ...]:
    """Candidate lookups for a plural word, singular first."""
    if word.endswith("es") and len(word) > 4:
        return (word, word[:-2], word[:-1])
    if word.endswith("s") and len(word) > 3:
        return (word, word[:-1])
    return (word,)


def tokenize(title: str) -> list[str]:
    """Split a title into abbreviation units: whitespace words with their
    edge punctuation stripped. Purely numeric units stay, so edition
    statements ("Handbook Vol 2") keep their numbers."""
    tokens = []
    for raw in title.split():
        token = raw.strip(_STRIP_CHARS)
        if token:
            tokens.append(token)
    return tokens


#: Sentinel: the table has no row for this word (keep the word).
_MISSING = object()


class LtwaTable:
    """Lookup indexes over the LTWA rows: phrases, exact words, and prefix
    patterns. Build it once per run; abbreviate() reads it per title."""

    def __init__(self, entries: Iterable[tuple[str, str | None]]) -> None:
        self.phrases: dict[tuple[str, ...], str | None] = {}
        self.exact: dict[str, str | None] = {}
        self.prefixes: dict[str, str | None] = {}
        for word, abbreviation in entries:
            clean = word.strip().strip("-")
            lowered = clean.lower()
            if not lowered:
                continue
            if " " in lowered:
                self.phrases[tuple(lowered.split())] = abbreviation
                continue
            if word.strip().endswith("-"):
                self.prefixes.setdefault(lowered, abbreviation)
                continue
            # First row wins; later language variants of the same word do
            # not overwrite the abbreviation an earlier row established.
            self.exact.setdefault(lowered, abbreviation)

    def lookup(self, word: str) -> tuple[bool, str | None]:
        """(found, abbreviation) for one lowercased word: found=False when
        the table does not know it (the word is kept). Phrases never match
        a single word; the longest matching prefix pattern wins."""
        for candidate in _singular(word):
            if candidate in self.exact:
                return True, self.exact[candidate]
        for end in range(len(word), 0, -1):
            prefix = word[:end]
            if prefix in self.prefixes:
                return True, self.prefixes[prefix]
        return False, None


def _format(abbreviation: str) -> str:
    """Normalize one table abbreviation: collapsed spacing, trailing period."""
    abbr = " ".join(abbreviation.split())
    if abbr and not abbr.endswith("."):
        abbr += "."
    return abbr


def _render(token: str, abbreviation: str | None) -> str:
    """The output for one title word (or the first word of a phrase) and
    its table abbreviation: the word itself when the table has no real
    abbreviation, else the abbreviation with a capital first letter."""
    if not abbreviation:
        return token
    abbr = _format(abbreviation)
    if abbr.rstrip(".").lower() == token.lower().strip("-"):
        return token
    return abbr[:1].upper() + abbr[1:]


def abbreviate(title: str, entries: "LtwaTable | Iterable[tuple[str, str | None]]") -> str | None:
    """Abbreviate one journal title with ISO 4 rules; None when every word
    is dropped or the title has no words.

    Multi-word table entries match token runs first (longest first), then
    single words match exact rows, then plural-to-singular rows, then
    prefix patterns. Dropped rows and STOP_WORDS leave no output token;
    unknown words stay as written. A one-word title is returned unchanged,
    with only its edge punctuation stripped. Pass a prebuilt LtwaTable when
    abbreviating many titles: building the index costs one pass over the
    whole word table.
    """
    tokens = tokenize(title)
    if not tokens:
        return None
    table = entries if isinstance(entries, LtwaTable) else LtwaTable(entries)
    out: list[str] = []
    i = 0
    while i < len(tokens):
        matched = False
        for width in range(min(_MAX_PHRASE, len(tokens) - i), 1, -1):
            run = tuple(t.lower().strip("-") for t in tokens[i : i + width])
            if run in table.phrases:
                abbreviation = table.phrases[run]
                out.append(
                    _render(tokens[i], abbreviation)
                    if abbreviation
                    else " ".join(tokens[i : i + width])
                )
                i += width
                matched = True
                break
        if matched:
            continue
        lowered = tokens[i].lower().strip("-")
        if lowered in STOP_WORDS:
            i += 1
            continue
        _found, abbreviation = table.lookup(lowered)
        out.append(_render(tokens[i], abbreviation))
        i += 1
    if not out:
        return None
    if len(tokens) == 1:
        # Single-word titles (Nature, Science) keep their exact spelling;
        # an abbreviation would hurt recognition, not help it.
        return tokens[0]
    return " ".join(out)


__all__ = ["LtwaTable", "abbreviate", "tokenize"]
