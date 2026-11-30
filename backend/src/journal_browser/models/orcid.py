"""ORCID public-API evidence for authors (harvest/author_orcid.py).

author_orcid_records carries the per-author sync state: the ORCID the
harvest read, how many works the record claims, how many matched the
institution's works by DOI, and fetched_at, which gates the TTL refresh.
author_orcid_works holds those DOI matches, and the identity cascade
reads them as the orcid-works rung's evidence (harvest/author_ids.py).
author_orcid_employments keeps the employment affiliations with their
ROR ids, which back the affiliation rungs and the author page.

Discovery candidates (records.expanded_search over authors without an
ORCID) land in author_orcid_candidates and as author_identities rows
with source='orcid'. A name match never confirms an identity: the table
constraint pins the row to 'candidate' and the admin review decides.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, _tstamp


class AuthorOrcidRecord(Base):
    """Sync state of one author's ORCID read (works + employments).

    fetched_at is the TTL key: re-runs skip rows younger than
    JB_ORCID_REFRESH_DAYS and work through the rest in rotating slices,
    so a nightly pass never exceeds the keyless ORCID quota."""

    __tablename__ = "author_orcid_records"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    author_pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    orcid: Mapped[str] = mapped_column(Text, nullable=False)
    # Work groups the record claims / how many matched a stored work DOI.
    works_total: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    works_matched: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # ok (sections read) | empty (no works section) | error (fetch failed;
    # stats carry the reason and the TTL retries it next window)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="ok")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "status IN ('ok', 'empty', 'error')",
            name="ck_author_orcid_records_status",
        ),
        ForeignKeyConstraint(
            ["institution_id", "author_pure_uuid"],
            ["authors.institution_id", "authors.pure_uuid"],
            ondelete="CASCADE",
        ),
    )


class AuthorOrcidWork(Base):
    """One ORCID-claimed work matched to an institution work by DOI.

    Full-replaced per author on each refresh. The cascade's orcid-works
    rung reads the (author, work) pairs; the author page counts them."""

    __tablename__ = "author_orcid_works"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    author_pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    work_pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    doi_normalized: Mapped[str] = mapped_column(Text, nullable=False)
    # The ORCID work entry the DOI came from (group/summary put-code).
    orcid_put_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    orcid_title: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["institution_id", "author_pure_uuid"],
            ["authors.institution_id", "authors.pure_uuid"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["institution_id", "work_pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
        Index("ix_author_orcid_works_work", "institution_id", "work_pure_uuid"),
    )


class AuthorOrcidEmployment(Base):
    """One employment affiliation of one author's ORCID record.

    org_ror is the bare ROR id when ORCID disambiguated the organization
    (disambiguation-source ROR). Full-replaced per author on refresh;
    the affiliation rungs and the author page read it."""

    __tablename__ = "author_orcid_employments"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    author_pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    # Position of the entry in the section; put-codes repeat and can be
    # absent, so the ordinal keeps the primary key total.
    entry_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    put_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    org_name: Mapped[str] = mapped_column(Text, nullable=False)
    org_ror: Mapped[str | None] = mapped_column(Text, nullable=True)
    department_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    role_title: Mapped[str | None] = mapped_column(Text, nullable=True)
    # FuzzyDate.iso() strings: "2020", "2020-06", "2020-06-01", or None.
    start_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    end_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The raw summary dict, for provenance.
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["institution_id", "author_pure_uuid"],
            ["authors.institution_id", "authors.pure_uuid"],
            ondelete="CASCADE",
        ),
    )


class AuthorOrcidCandidate(Base):
    """One ORCID record an expanded_search proposed for an author.

    Written only by the discovery arm for authors without a stored
    ORCID. The status constraint is the never-auto-confirm rule at the
    storage level: no run can promote a name match; the admin review
    flips the author_identities row (source='orcid') instead."""

    __tablename__ = "author_orcid_candidates"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    author_pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    orcid: Mapped[str] = mapped_column(Text, primary_key=True)
    given_names: Mapped[str | None] = mapped_column(Text, nullable=True)
    family_names: Mapped[str | None] = mapped_column(Text, nullable=True)
    # True when one of the candidate's employments names the
    # institution's own ROR; still a candidate, never a confirmation.
    ror_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    institution_names: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'")
    )
    search_query: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_rank: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="candidate")
    updated_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "status = 'candidate'",
            name="ck_author_orcid_candidates_candidate_only",
        ),
        ForeignKeyConstraint(
            ["institution_id", "author_pure_uuid"],
            ["authors.institution_id", "authors.pure_uuid"],
            ondelete="CASCADE",
        ),
    )
