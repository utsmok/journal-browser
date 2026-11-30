"""Golden-case tests for the ISO 4 LTWA abbreviation (journal_browser.ltwa).

The fixture rows stand in for the real LTWA table (the harvest downloads
it live); the abbreviation rules are what these tests pin down."""

from journal_browser.ltwa import abbreviate, tokenize

# (word, abbreviation); None = drop the word.
ENTRIES = [
    ("journal", "J."),
    ("of", None),
    ("the", None),
    ("and", None),
    ("american", "Am."),
    ("chemical", "Chem."),
    ("society", "Soc."),
    ("physical", "Phys."),
    ("review", "Rev."),
    ("letter", "Lett."),
    ("international", "Int."),
    ("interna-", "Int."),  # prefix pattern: words starting with "interna"
    ("annual", "Annu."),
    ("agriculture", "Agric."),
    ("biology", "Biol."),
    ("science", "Sci."),
    ("sciences", "Sci."),
    ("chemistry", "Chem."),
    ("acta", "Acta"),
    (" Zeitschrift ", "Z."),  # table rows carry stray spacing
    ("annual review", "Annu. Rev."),  # multi-word entry
    ("quarterly", "q"),
]


def test_physical_review_letters() -> None:
    assert abbreviate("Physical Review Letters", ENTRIES) == "Phys. Rev. Lett."


def test_journal_of_the_american_chemical_society() -> None:
    assert abbreviate("Journal of the American Chemical Society", ENTRIES) == "J. Am. Chem. Soc."


def test_single_word_title_unchanged() -> None:
    assert abbreviate("Nature", ENTRIES) == "Nature"
    assert abbreviate("Science", ENTRIES) == "Science"  # one word: kept even when known


def test_prefix_pattern() -> None:
    assert abbreviate("International Journal of Biology", ENTRIES) == "Int. J. Biol."
    assert abbreviate("Internationale Zeitschrift", ENTRIES) == "Int. Z."


def test_plural_via_singular() -> None:
    assert abbreviate("Annual Review of Physical Sciences", ENTRIES) == "Annu. Rev. Phys. Sci."


def test_multi_word_entry() -> None:
    assert abbreviate("Annual Review of Agriculture", ENTRIES) == "Annu. Rev. Agric."


def test_unknown_words_kept() -> None:
    assert abbreviate("Nordic Journal of Music Therapy", ENTRIES) == "Nordic J. Music Therapy"


def test_all_words_dropped() -> None:
    assert abbreviate("of the and", ENTRIES) is None


def test_empty_title() -> None:
    assert abbreviate("", ENTRIES) is None
    assert abbreviate("  , ; ", ENTRIES) is None


def test_numbers_kept() -> None:
    assert abbreviate("Handbook of Chemistry Vol 2", ENTRIES) == "Handbook Chem. Vol 2"


def test_missing_abbreviation_gets_period() -> None:
    assert abbreviate("Quarterly Review", ENTRIES) == "q. Rev."  # table casing kept


def test_tokenize_strips_edge_punctuation() -> None:
    assert tokenize("Acta, Sociologica (Review).") == ["Acta", "Sociologica", "Review"]
