# Responsibility: Verify the build ledger revision (0028) extends the chain, creates part_builds with the model's
#   statuses and every Build field, and part_check_lists, and adds the jobs-by-session expression index the model
#   declares.
from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SOURCE = (REPO / "alembic" / "versions" / "0028_part_builds.py").read_text()


def _constants() -> dict:
    tree = ast.parse(SOURCE)
    out = {}
    for n in tree.body:
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name):
            try:
                out[n.targets[0].id] = ast.literal_eval(n.value)
            except ValueError:
                continue
    return out


def test_it_extends_the_chain():
    c = _constants()
    assert c["revision"] == "0028_part_builds"
    assert c["down_revision"] == "0027_signoff_report_artifact"
    assert c["branch_labels"] is None


def test_statuses_match_the_model_and_the_contract():
    """0028 made the list; 0032 added 'not_reviewed' (a mesh delivered that nobody reviewed); 0033 added 'concerns' (a
    mesh delivered with a check or an ask left open) and is the list in force."""
    from typing import get_args

    from meshpipeline.contracts.workspace import BuildStatus
    from meshpipeline.persistence.models import PART_BUILD_STATUSES, PartBuild

    def statuses(text: str) -> tuple:
        return next(ast.literal_eval(n.value) for n in ast.parse(text).body
                    if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "STATUSES")
    mid = (REPO / "alembic" / "versions" / "0032_build_not_reviewed.py").read_text()
    later = (REPO / "alembic" / "versions" / "0033_build_concerns.py").read_text()
    now = statuses(later)
    assert tuple(now) == PART_BUILD_STATUSES == get_args(BuildStatus)
    assert set(statuses(mid)) == set(now) - {"concerns"}
    assert set(_constants()["STATUSES"]) == set(now) - {"not_reviewed", "concerns"}
    assert "0031_project_name" in mid and "0032_build_not_reviewed" in later and "ck_part_builds_status" in later
    assert "UPDATE part_builds SET status = 'notes' WHERE status = 'concerns'" in later
    assert PartBuild.__tablename__ == _constants()["TABLE"]


def test_every_build_field_has_its_column():
    from meshpipeline.persistence.models import PartBuild, PartCheckList
    cols = set(PartBuild.__table__.columns.keys())
    for f in ("checks", "study_id", "round", "worker_mode", "version", "facts", "steps", "tries", "pictures",
              "summary", "started_by", "parent_build_id", "job_id", "engine", "started_at", "ended_at"):
        assert f in cols and f in SOURCE, f
    assert PartCheckList.__tablename__ == _constants()["CHECK_LISTS"]


def test_the_expression_index_is_declared_on_the_model_too():
    from meshpipeline.persistence.models import SimulationJob
    names = {i.name for i in SimulationJob.__table__.indexes}
    assert _constants()["JOBS_BY_SESSION"] in names


def test_upgrade_touches_no_existing_row():
    up = SOURCE[SOURCE.index("def upgrade"):SOURCE.index("def downgrade")]
    for unwanted in ("UPDATE ", "DELETE ", "alter_column", "drop_"):
        assert unwanted not in up
