"""Journal scope tags: facet filter, facet counts, and the tagging job's
DB-facing core (write_scores). The GLiClass model itself stays out of the
test env; tests/test_search.py covers the search contract it plugs into.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from conftest import journal_factory, requires_db
from journal_browser.harvest.journal_scope_tags import (
    MODEL_NAME,
    MODEL_REVISION,
    SCOPE_LABELS,
    scope_text,
    write_scores,
)
from journal_browser.models import JournalFlags, JournalScopeTag


def test_shipped_labels_and_pins():
    """The shipped set is the pilot's ten passing subject labels, every
    threshold inside the sigmoid range, and the checkpoint pinned."""
    assert SCOPE_LABELS == {
        "archaeology": 0.9,
        "economics journal": 0.9,
        "education research": 0.9,
        "engineering journal": 0.95,
        "environmental science": 0.95,
        "humanities journal": 0.9,
        "mathematics journal": 0.97,
        "medical journal": 0.5,
        "public health": 0.97,
        "social sciences journal": 0.5,
    }
    assert all(0.0 <= t <= 1.0 for t in SCOPE_LABELS.values())
    assert MODEL_NAME == "knowledgator/gliclass-modern-base-v3.0"
    assert len(MODEL_REVISION) == 40


def test_scope_text_mirrors_the_pilot():
    text = scope_text(
        "Journal of Widgets",
        [
            {"display_name": "Clinical Psychology", "subfield": "Clinical Psychology"},
            {"display_name": "Mental Health", "subfield": "Clinical Psychology"},
        ],
        ["Medicine", "mental health", "psychotherapy"],
    )
    assert text == (
        "Journal of Widgets. Topics: Clinical Psychology; Mental Health"
        ". Fields: Clinical Psychology. Subjects and keywords: "
        "Medicine; mental health; psychotherapy"
    )
    # No DOAJ record: title and topics only. Junk shapes never crash.
    assert scope_text("  B  ", None, "not-a-list") == "B"
    assert len(scope_text("x" * 5000, [], [])) == 1500


@requires_db
async def test_write_scores_replaces_and_prunes(db_engine):
    """A rerun rewrites the table: new scores land, dropped labels go."""
    maker = async_sessionmaker(db_engine, expire_on_commit=False)
    async with maker() as session:
        session.add(journal_factory("1234-5678"))
        await session.commit()
    async with maker() as session:
        await write_scores(
            session,
            [("1234-5678", "medical journal", 0.9), ("1234-5678", "archaeology", 0.4)],
        )
        await session.commit()
    async with maker() as session:
        rows = (await session.execute(select(JournalScopeTag))).scalars().all()
        assert {(r.issn_l, r.label, round(r.score, 1)) for r in rows} == {
            ("1234-5678", "medical journal", 0.9),
            ("1234-5678", "archaeology", 0.4),
        }
        assert {r.model for r in rows} == {MODEL_NAME}
        assert {r.tagged_at is not None for r in rows} == {True}

        # Second run: one score updated, archaeology no longer ships.
        await write_scores(session, [("1234-5678", "medical journal", 0.95)])
        await session.commit()
    async with maker() as session:
        rows = (await session.execute(select(JournalScopeTag))).scalars().all()
        assert {(r.issn_l, r.label, r.score) for r in rows} == {
            ("1234-5678", "medical journal", 0.95)
        }


@requires_db
async def test_scope_tag_filter_and_facet(client, db, institution_factory):
    """scope_tag filters the corpus OR-wise over the labels and the facet
    counts drop exactly their own filter. Minimal corpus: three journals
    in the ut window, two of them tagged."""
    inst = await institution_factory(code="ut")
    db.add_all(
        [
            journal_factory("1234-5678", title="Journal of Widgets"),
            journal_factory("3333-3333", title="Gold Journal"),
            journal_factory("5555-5555", title="Hybrid Journal"),
            JournalFlags(
                institution_id=inst.id, issn_l="1234-5678", works_window_plus=10, works_count=10
            ),
            JournalFlags(
                institution_id=inst.id, issn_l="3333-3333", works_window_plus=10, works_count=10
            ),
            JournalFlags(
                institution_id=inst.id, issn_l="5555-5555", works_window_plus=10, works_count=10
            ),
            JournalScopeTag(
                issn_l="1234-5678",
                label="medical journal",
                score=0.97,
                model=MODEL_NAME,
                model_revision=MODEL_REVISION,
            ),
            JournalScopeTag(
                issn_l="1234-5678",
                label="public health",
                score=0.62,
                model=MODEL_NAME,
                model_revision=MODEL_REVISION,
            ),
            JournalScopeTag(
                issn_l="3333-3333",
                label="medical journal",
                score=0.81,
                model=MODEL_NAME,
                model_revision=MODEL_REVISION,
            ),
        ]
    )
    await db.commit()

    browse = (await client.get("/api/v1/ut/journals")).json()
    assert browse["facets"]["scope_tag"] == {"medical journal": 2, "public health": 1}

    # OR-combination: each chip selects its journals.
    body = (await client.get("/api/v1/ut/journals", params={"scope_tag": "medical journal"})).json()
    assert body["total"] == 2
    body = (
        await client.get(
            "/api/v1/ut/journals",
            params={"scope_tag": "medical journal|public health"},
        )
    ).json()
    assert body["total"] == 2
    body = (await client.get("/api/v1/ut/journals", params={"scope_tag": "archaeology"})).json()
    assert body["total"] == 0

    # An active scope_tag facet shows what each chip would yield alone.
    body = (
        await client.get(
            "/api/v1/ut/journals",
            params={"scope_tag": "public health", "has_works": "true"},
        )
    ).json()
    assert body["facets"]["scope_tag"] == {"medical journal": 2, "public health": 1}
    assert body["total"] == 1
