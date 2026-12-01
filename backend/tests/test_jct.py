"""JCT agreement-sheet header parsing, including pandas-suffixed headers."""

from journal_browser.harvest.jct import parse_agreement

SUFFIXED_ROW = {
    "Journal Name.0": "Applied Mechanics Reviews",
    "ISSN (Print)": "0003-6900",
    "ISSN (Online)": "2379-0407",
    "Journal First Seen": "2025-01-01",
    "Journal Last Seen": "2026-01-01",
    "Institution Name": "TU Delft",
    "ROR ID": "https://ror.org/02e2c7k09",
    "Institution First Seen": "2025-01-01",
    "Institution Last Seen": "2026-01-01",
}


def test_suffixed_journal_name_header_parses():
    """asme2025delft ships 'Journal Name.0' instead of 'Journal Name'."""
    journals, institutions, skipped = parse_agreement([SUFFIXED_ROW])
    assert len(journals) == 1
    assert journals[0]["Journal Name"] == "Applied Mechanics Reviews"
    assert journals[0]["ISSN (Print)"] == "0003-6900"
    assert journals[0]["ISSN (Online)"] == "2379-0407"
    assert len(institutions) == 1
    assert institutions[0]["ROR ID"] == "https://ror.org/02e2c7k09"
    assert institutions[0]["Institution Name"] == "TU Delft"
    assert skipped == 0


def test_exact_header_wins_over_suffix():
    row = dict(SUFFIXED_ROW)
    row["Journal Name"] = "Applied Mechanics Reviews: Sections"
    row["Journal Name.0"] = "Applied Mechanics Reviews"
    journals, _, skipped = parse_agreement([row])
    assert len(journals) == 1
    assert journals[0]["Journal Name"] == "Applied Mechanics Reviews: Sections"
    assert skipped == 0


def test_unrelated_suffix_is_left_alone():
    row = dict(SUFFIXED_ROW)
    row["Extra Column.2"] = "keep me"
    journals, institutions, _ = parse_agreement([row])
    assert len(institutions) == 1
    assert len(journals) == 1
    assert journals[0]["Extra Column.2"] == "keep me"
