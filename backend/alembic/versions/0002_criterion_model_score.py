"""criterion_scores.model_score: the model's score before the compliance cap

Revision ID: 0002_criterion_model_score
Revises: 8700a3ca59fe
Create Date: 2026-12-06

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_criterion_model_score"
down_revision: Union[str, Sequence[str], None] = "8700a3ca59fe"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Nullable: rows written before this revision keep NULL and human review falls back to the stored score.
    op.add_column("criterion_scores", sa.Column("model_score", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("criterion_scores", "model_score")
