# Responsibility: Let a build carry the status 'concerns' - a mesh delivered with a check or the review left open, or
#   with something the user asked for not met - so the Builds list never says "Passed with notes" for it.
# Boundaries: rewrites one CHECK constraint on part_builds; no data changes on the way up. The downgrade files every
#   'concerns' row back under 'notes' (what the sync wrote for such a build before) and puts the old list back.
#   Order-safe for the image before it, which never writes the new value.

# Revision ID: 0033_build_concerns
# Revises: 0032_build_not_reviewed
from __future__ import annotations

from alembic import op

revision = "0033_build_concerns"
down_revision = "0032_build_not_reviewed"
branch_labels = None
depends_on = None

_NAME = "ck_part_builds_status"
_TABLE = "part_builds"
#: Must equal persistence.models.PART_BUILD_STATUSES and contracts/workspace.BuildStatus.
STATUSES = ("building", "passed", "notes", "concerns", "not_reviewed", "not_delivered", "stopped")
_BEFORE = ("building", "passed", "notes", "not_reviewed", "not_delivered", "stopped")


def _check(statuses: tuple[str, ...]) -> str:
    return "status IN (" + ", ".join(f"'{s}'" for s in statuses) + ")"


def upgrade() -> None:
    op.drop_constraint(_NAME, _TABLE, type_="check")
    op.create_check_constraint(_NAME, _TABLE, _check(STATUSES))


def downgrade() -> None:
    op.execute("UPDATE part_builds SET status = 'notes' WHERE status = 'concerns'")
    op.drop_constraint(_NAME, _TABLE, type_="check")
    op.create_check_constraint(_NAME, _TABLE, _check(_BEFORE))
