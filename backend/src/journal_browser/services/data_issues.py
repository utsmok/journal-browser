"""The data issues OJB finds in its sources, counted for the public issue
register (GET /public/data-issues).

Journal issues come from the verified disagreement listing
(jobs/verify_discrepancies.py), so every counted row reproduced from the
stored source records. One issue per kind of finding:

- ``rejected``: a source's value fails the field's check (an unassigned
  country code, a catalogue page as homepage). The value is wrong
  whatever the other sources say.
- ``dead`` and ``moved``: a source's homepage no longer loads or
  redirects to another site.
- ``differs``: a source's value differs from the value OJB keeps, at
  conflict level. One of the two is wrong; the row does not say which.

Author and work issues are counts over OJB's own tables: authors whose
works OpenAlex splits over several author profiles, and works OpenAlex
marks as retracted while Crossref shows no retraction.
"""

from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import DataIssueExample, DataIssueOut, DataIssuesOut, VerifiedDiscrepancyOut
from .discrepancy_verification import load_verification
from .venue_discrepancies import homepage_links

#: Examples kept per issue.
EXAMPLES = 5

_SPLIT_AUTHORS_SQL = text(
    "SELECT pure_uuid, name, openalex_ids FROM authors"
    " WHERE jsonb_typeof(openalex_ids) = 'array' AND jsonb_array_length(openalex_ids) > 1"
    " ORDER BY n_works DESC NULLS LAST, pure_uuid"
)
_RETRACTIONS_SQL = text(
    "SELECT doi, agreement FROM work_retractions WHERE agreement <> 'confirmed' ORDER BY doi"
)


def _example(row: VerifiedDiscrepancyOut, source: str, note: str | None) -> DataIssueExample:
    return DataIssueExample(
        key=row.issn_l,
        title=row.title,
        value=row.values.get(source),
        kept={s: row.values.get(s) for s in row.chosen},
        note=note,
    )


async def _journal_issues(session: AsyncSession) -> tuple[list[DataIssueOut], datetime | None]:
    artifact = load_verification()
    if artifact is None:
        return [], None
    rows = [
        row
        for row in artifact.rows
        if row.verification.status in ("confirmed", "confirmed_absent") and row.level == "conflict"
    ]
    homepages = [row for row in rows if row.field == "homepage"]
    links = await homepage_links(
        session, (str(v) for row in homepages for v in row.values.values() if v)
    )
    found: dict[tuple[str, str, str], list[DataIssueExample]] = defaultdict(list)
    for row in rows:
        for source in row.dissent:
            value = row.values.get(source)
            link = links.get(str(value)) if row.field == "homepage" and value else None
            if source in row.rejected:
                kind, note = "rejected", row.rejected[source]
            elif link is not None:
                kind, note = link.state, None
            else:
                kind, note = "differs", None
            found[(row.field, source, kind)].append(_example(row, source, note))
    issues = [
        DataIssueOut(
            id=f"journal-{field}-{source}-{kind}",
            entity="journal",
            field=field,
            source=source,
            kind=kind,
            count=len(examples),
            examples=examples[:EXAMPLES],
        )
        for (field, source, kind), examples in sorted(found.items())
    ]
    return issues, artifact.summary.generated_at


async def _author_and_work_issues(session: AsyncSession) -> list[DataIssueOut]:
    split = (await session.execute(_SPLIT_AUTHORS_SQL)).all()
    retractions = (await session.execute(_RETRACTIONS_SQL)).all()
    by_agreement: dict[str, list[DataIssueExample]] = defaultdict(list)
    for doi, agreement in retractions:
        by_agreement[agreement].append(DataIssueExample(key=doi))
    return [
        DataIssueOut(
            id="author-openalex-split",
            entity="author",
            field="openalex_author",
            source="openalex",
            kind="split",
            count=len(split),
            # Names stay out: the register is public, the author list is not.
            examples=[
                DataIssueExample(key=", ".join(ids), value=len(ids))
                for _uuid, _name, ids in split[:EXAMPLES]
            ],
        ),
        *(
            DataIssueOut(
                id=f"work-retraction-{agreement}",
                entity="work",
                field="is_retracted",
                source="openalex",
                kind=agreement,
                count=len(examples),
                examples=examples[:EXAMPLES],
            )
            for agreement, examples in sorted(by_agreement.items())
        ),
    ]


async def data_issues(session: AsyncSession) -> DataIssuesOut:
    """Every data issue OJB counts, with a few examples each."""
    journals, verified_at = await _journal_issues(session)
    return DataIssuesOut(
        generated_at=datetime.now(UTC),
        verified_at=verified_at,
        issues=journals + await _author_and_work_issues(session),
    )
