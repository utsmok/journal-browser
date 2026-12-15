"""phrases.py: RAKE extraction, S-stemmer, Schwartz-Hearst pairs, MMR."""

from journal_browser.services.mapper import phrases


def test_s_stemmer_plural_rules() -> None:
    assert phrases.s_stem("loops") == "loop"
    assert phrases.s_stem("studies") == "study"
    assert phrases.s_stem("gasses") == "gass"
    assert phrases.s_stem("gas") == "gas"


def test_rake_finds_phrases_and_recurring_singles() -> None:
    text = (
        "The mock circulatory loop drives flow through the membrane oxygenator. "
        "The mock circulatory loop mimics the pulmonary circulation. "
        "Hemolysis increased. Hemolysis increased further. Hemolysis is a marker."
    )
    ranked = phrases.rake(text, min_freq=3)
    texts = [p for p, _ in ranked]
    assert "mock circulatory loop" in texts
    assert "membrane oxygenator" in texts
    assert "hemolysis" in texts  # recurring single word
    assert "pulmonary circulation" in texts


def test_candidates_dedupe_through_s_stem() -> None:
    texts = [
        "Ventricular assist devices pump blood.",
        "The ventricular assist device pumps blood.",
    ]
    out = phrases.candidates_from_texts(texts, top=10)
    stem_forms = [" ".join(phrases.s_stem(w) for w in c.split()) for c in out if "ventricular" in c]
    # `devices` and `device` collapse onto the first-seen surface form.
    assert stem_forms.count("ventricular assist device pump blood") == 1


def test_plural_of() -> None:
    assert phrases.plural_of("oxygenator") == "oxygenators"
    assert phrases.plural_of("study") == "studies"
    assert phrases.plural_of("blood damage") == "blood damages"
    assert phrases.plural_of("class") == "classes"


def test_abbreviations_schwartz_hearst() -> None:
    texts = [
        "A mock circulatory loop (MCL) reproduced the afterload of the systemic "
        "circulation. The MCL was primed with heparinized bovine blood."
    ]
    pairs = phrases.abbreviations(texts)
    assert len(pairs) == 1
    assert pairs[0].short == "MCL"
    assert pairs[0].long == "mock circulatory loop"
    assert "MCL" in pairs[0].sentence


def test_abbreviations_ignores_citations_and_lowercase() -> None:
    texts = ["As shown elsewhere (Smith et al., 2020), flow was laminar."]
    assert phrases.abbreviations(texts) == []


def test_mmr_prefers_relevant_and_diverse() -> None:
    query = [1.0, 0.0, 0.0]
    vecs = {
        "a1": [0.9, 0.1, 0.0],
        "a2": [0.85, 0.15, 0.0],  # near-duplicate of a1
        "b": [0.5, 0.5, 0.0],
    }
    candidates = list(vecs)
    out = phrases.mmr(candidates, query, list(vecs.values()), k=3, lambda_=0.7)
    assert out[0]["text"] in ("a1", "a2")
    picked = [row["text"] for row in out]
    assert "b" in picked  # diversity keeps the distinct phrase


def test_phrase_shape_filter() -> None:
    # The benchmark's bad proposals: numeral tail, boilerplate edge.
    assert not phrases.phrase_ok("presentation 38")
    assert not phrases.phrase_ok("aims acne vulgaris")
    assert phrases.phrase_ok("mock circulatory loop")
    assert phrases.phrase_ok("acne vulgaris")
    assert not phrases.phrase_ok("")
    assert not phrases.phrase_ok("420-nm blue light")  # any numeral token


def test_min_core_papers() -> None:
    assert [phrases.min_core_papers(n) for n in (0, 1, 2, 3, 4, 10)] == [0, 1, 1, 2, 2, 2]


def test_candidates_drop_one_off_shapes() -> None:
    texts = [
        "The mock circulatory loop drives flow. Aims acne vulgaris cohort, presentation 38.",
        "The mock circulatory loop mimics pulmonary circulation.",
    ]
    out = phrases.candidates_from_texts(texts, top=20)
    assert "mock circulatory loop" in out
    assert not any("38" in phrase for phrase in out)
    assert not any(phrase.split()[0] in phrases.STOPWORDS for phrase in out)
    assert not any(phrase.split()[-1] in phrases.STOPWORDS for phrase in out)
