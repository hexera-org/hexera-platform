# Responsibility: Verify the settings the older-routes clean-out deleted are named, never silently ignored: each is
# in inventory.REMOVED (so startup names it) and in the API deploy's droppable list (so a live revision that still
# carries one drops it on the rollout instead of stopping it).
import re
from pathlib import Path

import pytest

from meshpipeline.settings import inventory

ROOT = Path(__file__).resolve().parents[3]
API = (ROOT / "deploy" / "gcp" / "scripts" / "create-api-service.sh").read_text()

GONE = ("BUILDER_NULL_CHOICES_SLEEP", "CFD_WRAP_ENABLED", "CFD_WRAP_TIME_S", "DEEPSEEK_API_KEY",
        "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL", "FEA_AI", "FEA_MMG", "FEA_SHAPE_MEND", "FEA_SHORT_ALONG",
        "GEOMETRY_CHECK_ENABLED", "INTAKE_GREETING_ON_UPLOAD", "LAYER_CAVEAT_FLOOR_PCT_EXTERNAL",
        "LAYER_CAVEAT_PATCH_MIN_THICKNESS_PCT", "PLANNER_TOTAL_TIMEOUT_SECONDS", "REVIEWER_MODEL")


def _droppable() -> set[str]:
    at = API.index("# RETIRED NAMES (clean-out")
    block = API[at:API.index("live_env_names=")]
    return {n for group in re.findall(r"OPT_IN_DROPPABLE\+=\(([^)]*)\)", block) for n in group.split()}


@pytest.mark.parametrize("name", GONE)
def test_a_deleted_setting_is_registered_removed_and_not_declared(name):
    assert name in inventory.REMOVED and inventory.REMOVED[name].strip()
    assert name not in {v.name for g in inventory.INVENTORY for v in g.vars}


def test_the_deploy_drops_every_deleted_setting():
    assert set(GONE) <= _droppable()


def test_a_stale_value_is_named_at_startup_not_ignored():
    found = dict(inventory.retired_present({"FEA_AI": "off", "CFD_WRAP_ENABLED": "true", "PATH": "/bin"}))
    assert set(found) == {"FEA_AI", "CFD_WRAP_ENABLED"}


def test_a_blank_retired_name_is_not_refused():
    # every developer's .env was copied from an older .env.example that still listed these, blank
    found = dict(inventory.retired_present({"DEEPSEEK_API_KEY": "", "REVIEWER_MODEL": "  ", "FEA_AI": "off"}))
    assert set(found) == {"FEA_AI"}


def test_the_workers_mesh_job_and_sweep_log_a_retired_name(monkeypatch, caplog):
    import logging

    from meshpipeline.runtime import retired_names

    monkeypatch.setenv("CFD_WRAP_ENABLED", "sentinel-value-7")
    monkeypatch.setenv("DEEPSEEK_MODEL", "")
    with caplog.at_level(logging.WARNING, logger=retired_names.__name__):
        assert retired_names.warn("celery worker") == ["CFD_WRAP_ENABLED"]
    assert "CFD_WRAP_ENABLED was removed" in caplog.text and "DEEPSEEK_MODEL" not in caplog.text
    assert "sentinel-value-7" not in caplog.text                     # a name and its guidance, never the value


def test_every_process_but_the_api_names_retired_settings_through_one_call():
    runtime = ROOT / "src" / "meshpipeline" / "runtime"
    for where, entry in (("celery worker", "celery_worker.py"), ("mesh job", "mesh_runner.py"),
                         ("maintenance sweep", "maintenance_sweep.py")):
        text = (runtime / entry).read_text()
        assert "retired_names import warn" in text and f'("{where}")' in text, entry
