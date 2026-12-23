"""add unique constraint on evaluations(run_id, metric_name)

Revision ID: 0002_evals_unique_run_metric
Revises: 0001_initial_schema
Create Date: 2026-12-23 12:45:00

"""
from collections.abc import Sequence

from alembic import op

revision: str = "0002_evals_unique_run_metric"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # evaluations has no timestamp column and was append-only before this migration,
    # so the highest auto-increment id represents the newest row per (run_id, metric_name).
    op.execute(
        """
        DELETE FROM evaluations a
        USING evaluations b
        WHERE a.run_id = b.run_id
          AND a.metric_name = b.metric_name
          AND a.id < b.id
        """
    )
    op.create_unique_constraint(
        "uq_evaluations_run_metric",
        "evaluations",
        ["run_id", "metric_name"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_evaluations_run_metric",
        "evaluations",
        type_="unique",
    )
