"""The one-line "why this journal ranks" builder
(services/search/explain.py): recommend-vocabulary topic clauses, query
term matching, and the strongest-access-signal selection."""

from journal_browser.services.search.explain import explain_row


def _row(**kw):
    base = {
        "issn_l": "1234-5678",
        "title": "Journal of Hydrometeorology",
        "primary_topic": "Hydrology",
    }
    base.update(kw)
    return base


def test_close_and_plain_topic_match_use_recommend_thresholds():
    assert explain_row(_row(), similarity=0.85) == "Close topic match (85%)"
    assert explain_row(_row(), similarity=0.7199) == "Topic match (72%)"


def test_shared_topic_fallback_wording():
    assert explain_row(_row(), shared_topics=3) == "Shares 3 subjects with this journal"
    assert explain_row(_row(), shared_topics=1) == "Shares 1 subject with this journal"


def test_query_terms_matched_whole_word_against_title_and_topic():
    why = explain_row(_row(), similarity=0.9, query="hydrology models for rivers")
    assert why == "Close topic match (90%); matches your terms hydrology"
    # "for" is boilerplate, "mod" never whole-word matches "models".
    assert explain_row(_row(), query="mod for") is None


def test_access_clause_picks_the_strongest_signal():
    assert explain_row(_row(oa_type="subscription", quartile="Q1")) == "Scimago Q1"
    assert (
        explain_row(_row(oa_type="gold", green_oa="accepted", quartile="Q2")) == "gold open access"
    )
    assert explain_row(_row(oa_type="gold", green_oa=None, quartile=None)) == "gold open access"
    assert (
        explain_row(_row(oa_type="subscription", green_oa="accepted"))
        == "green open access (accepted version)"
    )
    assert explain_row(_row(oa_type="diamond", green_oa="published")) == "diamond open access (€0)"


def test_deal_beats_every_access_signal_and_uses_the_institution_label():
    why = explain_row(_row(oa_type="diamond", deal_covered=True), inst_label="UT")
    assert why == "covered by a UT open access deal"
    assert explain_row(_row(deal_covered=True)) == "covered by an institutional open access deal"


def test_no_signal_row_explains_nothing():
    assert explain_row(_row(title="", primary_topic=None)) is None
