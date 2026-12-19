"""OpenAIRE person evidence survives the nightly author rebuild.

The authors table is full-replaced nightly (delete + re-insert). With the
original composite FK (ON DELETE CASCADE) that delete wiped every
openaire_persons row, so the author page's OpenAIRE block stayed empty
even though the weekly harvest ran clean. The FK is gone; the evidence
rows outlive the roster rebuild.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select

from conftest import requires_db
from journal_browser.models import Author, OpenairePerson

pytestmark = pytest.mark.anyio


def _person(institution_id: int, pure_uuid: str, orcid: str) -> OpenairePerson:
    return OpenairePerson(
        institution_id=institution_id,
        orcid=orcid,
        author_pure_uuid=pure_uuid,
        openaire_person_id="openorgs____::person1",
        display_name="Test Author",
        payload={"orcid": orcid},
        fetched_at=datetime.now(UTC),
    )


def _author(institution_id: int, pure_uuid: str, orcid: str) -> Author:
    return Author(
        institution_id=institution_id,
        pure_uuid=pure_uuid,
        name="Test Author",
        orcid=orcid,
    )


class TestPersonsSurviveAuthorRebuild:
    @requires_db
    async def test_delete_author_keeps_person_row(self, db, institution_factory):
        inst = await institution_factory(code="tt")
        db.add(_author(inst.id, "uuid-1", "0000-0002-1825-0097"))
        db.add(_person(inst.id, "uuid-1", "0000-0002-1825-0097"))
        await db.flush()

        # The nightly rebuild's full replace.
        await db.execute(delete(Author).where(Author.institution_id == inst.id))
        await db.flush()

        row = (
            await db.execute(
                select(OpenairePerson).where(
                    OpenairePerson.institution_id == inst.id,
                    OpenairePerson.orcid == "0000-0002-1825-0097",
                )
            )
        ).scalar_one()
        assert row.display_name == "Test Author"
        # The reader path (services/authors.py) keys on (institution, orcid).
        assert row.payload["orcid"] == "0000-0002-1825-0097"

    @requires_db
    async def test_institution_delete_still_cascades(self, db, institution_factory):
        """The institution FK keeps its cascade: deleting the institution
        removes its evidence, same as before."""
        inst = await institution_factory(code="tt")
        db.add(_author(inst.id, "uuid-1", "0000-0002-1825-0097"))
        db.add(_person(inst.id, "uuid-1", "0000-0002-1825-0097"))
        await db.flush()

        await db.execute(delete(Author).where(Author.institution_id == inst.id))
        from journal_browser.models import Institution

        await db.execute(delete(Institution).where(Institution.id == inst.id))
        await db.flush()

        remaining = (
            (
                await db.execute(
                    select(OpenairePerson).where(OpenairePerson.institution_id == inst.id)
                )
            )
            .scalars()
            .all()
        )
        assert remaining == []
