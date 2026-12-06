"""org_settings foreign keys that the initial migration skipped

The initial migration declared these two constraints inline with use_alter=True, which op.create_table
does not emit, so databases built with Alembic had no foreign key on the production pointer or the gate
dataset. Test databases (metadata.create_all) had them.

Revision ID: 0003_org_settings_fks
Revises: 0002_criterion_model_score
Create Date: 2026-12-06

"""
from typing import Sequence, Union

from alembic import op

revision: str = "0003_org_settings_fks"
down_revision: Union[str, Sequence[str], None] = "0002_criterion_model_score"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_foreign_key("fk_org_settings_production_config", "org_settings", "model_configs",
                          ["production_config_id"], ["id"])
    op.create_foreign_key("fk_org_settings_gate_dataset", "org_settings", "dataset_revisions",
                          ["gate_dataset_revision_id"], ["id"])


def downgrade() -> None:
    op.drop_constraint("fk_org_settings_gate_dataset", "org_settings", type_="foreignkey")
    op.drop_constraint("fk_org_settings_production_config", "org_settings", type_="foreignkey")
