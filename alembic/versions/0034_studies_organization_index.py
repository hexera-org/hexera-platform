# Responsibility: Index `studies` by organisation, as every other owner-scoped table is.
# Boundaries: one index, no data changes. Revision 0029 created the table with the tenant column and no index on it, and
#   nothing noticed: the table was not declared in the ORM, which is what the guards read
#   (tests/unit/security/test_tenant_columns_schema.py). The account export and erasure read by this column.

# Revision ID: 0034_studies_organization_index
# Revises: 0033_build_concerns
from __future__ import annotations

from alembic import op

revision = "0034_studies_organization_index"
down_revision = "0033_build_concerns"
branch_labels = None
depends_on = None

_NAME = "ix_studies_organization"


def upgrade() -> None:
    op.create_index(_NAME, "studies", ["organization_id"])


def downgrade() -> None:
    op.drop_index(_NAME, table_name="studies")
