"""Reconcile migration drift against ORM models.

Adds the four NOT NULL constraints on timestamps declared via `_tstamp()`
in ORM models (`doc_edits.updated_at`, `feedback_items.created_at`,
`feedback_items.updated_at`, `status_changes.changed_at`) and the three
named `ON DELETE CASCADE` institution foreign keys on
`people_utwente_persons`, `people_utwente_person_orgs`, and
`pure_person_orgs`.

Revision ID: 0038_reconcile_schema_drift
Revises: 0037_server_default_timestamps
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0038_reconcile_schema_drift"
down_revision: str | None = "0037_server_default_timestamps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOT_NULL_TIMESTAMPS = (
    ("doc_edits", "updated_at"),
    ("feedback_items", "created_at"),
    ("feedback_items", "updated_at"),
    ("status_changes", "changed_at"),
)

_INSTITUTION_FKS = (
    ("fk_people_utwente_persons_institution_id", "people_utwente_persons"),
    ("fk_people_utwente_person_orgs_institution_id", "people_utwente_person_orgs"),
    ("fk_pure_person_orgs_institution_id", "pure_person_orgs"),
)


def upgrade() -> None:
    for table, column in _NOT_NULL_TIMESTAMPS:
        op.execute(sa.text(f"UPDATE {table} SET {column} = now() WHERE {column} IS NULL"))
        op.alter_column(
            table,
            column,
            existing_type=sa.DateTime(timezone=True),
            existing_server_default=sa.text("now()"),
            nullable=False,
        )

    for fk_name, table in _INSTITUTION_FKS:
        op.create_foreign_key(
            fk_name,
            table,
            "institutions",
            ["institution_id"],
            ["id"],
            ondelete="CASCADE",
        )


def downgrade() -> None:
    for fk_name, table in reversed(_INSTITUTION_FKS):
        op.drop_constraint(fk_name, table, type_="foreignkey")

    for table, column in reversed(_NOT_NULL_TIMESTAMPS):
        op.alter_column(
            table,
            column,
            existing_type=sa.DateTime(timezone=True),
            existing_server_default=sa.text("now()"),
            nullable=True,
        )
