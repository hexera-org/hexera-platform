# Responsibility: Pin the CAD_REPAIR_ENGINE switch - canonical value is `crs`, legacy values (`v5`, `search`, `v3`)
#                 are accepted at the env boundary and mapped to `crs`, unknown values are rejected, and the production
#                 block of the deploy workflow never states the flag.
# Boundaries: hermetic; reads settings, the inventory and deploy.yml, and runs `repair_step_file`
#             with the CRS engine entry point replaced. No kernel, no search.
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import meshpipeline.cad.repair.conservative as conservative
import meshpipeline.cad.repair.engine as engine
import meshpipeline.settings.cad_repair as rcfg
from meshpipeline.cad.repair.contracts import RepairReport
from meshpipeline.cad.repair.result import CrsResult
from meshpipeline.settings.env import ConfigurationError
from meshpipeline.settings.inventory import all_vars


@pytest.fixture(autouse=True)
def _seam_opted_in(monkeypatch):
    monkeypatch.setattr(rcfg, "CAD_REPAIR_ENABLED", True)


ROOT = Path(__file__).parents[4]
SRC = ROOT / "src"
WF = ROOT / ".github" / "workflows" / "deploy.yml"


def _read_engine(value: str | None) -> subprocess.CompletedProcess:
    """Import the settings module in a fresh interpreter, so the module-level read is what's tested."""
    env = {k: v for k, v in os.environ.items() if k != "CAD_REPAIR_ENGINE"}
    if value is not None:
        env["CAD_REPAIR_ENGINE"] = value
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-c",
         "import meshpipeline.settings.cad_repair as c; print(c.CAD_REPAIR_ENGINE)"],
        env=env, capture_output=True, text=True, cwd=ROOT)


def test_default_engine_is_crs():
    unset = _read_engine(None)
    assert unset.returncode == 0, unset.stderr
    assert unset.stdout.strip() == "crs"
    blank = _read_engine("")
    assert blank.returncode == 0, blank.stderr
    assert blank.stdout.strip() == "crs"
    entry = next(e for e in all_vars() if e.name == "CAD_REPAIR_ENGINE")
    assert entry.default == "crs"
    assert entry.exposure == "internal"


@pytest.mark.parametrize("value", ["crs", "v5", "search", " Search ", "v3"])
def test_legacy_and_canonical_engine_values_map_to_crs(value):
    done = _read_engine(value)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "crs"


@pytest.mark.parametrize("value", ["v4", "v6", "v3,search", "on", "true", "live"])
def test_unknown_value_rejected(value):
    done = _read_engine(value)
    assert done.returncode != 0
    assert "CAD_REPAIR_ENGINE" in done.stderr
    with pytest.raises(ConfigurationError):
        rcfg._engine_posture_of(value)


def test_crs_engine_dispatches(monkeypatch, tmp_path):
    src, dest = tmp_path / "in.step", tmp_path / "out.step"
    src.write_bytes(b"ISO-10303-21;")
    seen: dict = {}

    def fake(source, destination, **kw):
        seen.update(source=source, destination=destination, **kw)
        Path(destination).write_bytes(b"repaired")
        return engine.CrsRun(
            delivered=True,
            result=CrsResult(engine="crs", choice="meshing", outcome="repaired"),
            trace={"lines": ["ok"]},
            progress=[{"text": "done"}],
        )

    monkeypatch.setattr(engine, "repair_file", fake)
    report = conservative.repair_step_file(src, dest)
    assert isinstance(report, RepairReport)
    assert str(seen["source"]) == str(src) and str(seen["destination"]) == str(dest)
    assert report.diagnostics["engine"] == "crs"
    assert report.diagnostics[conservative.RESULT_KEY]["outcome"] == "repaired"
    assert dest.read_bytes() == b"repaired"


def test_undelivered_result_is_a_refusal_not_a_report(monkeypatch, tmp_path):
    src, dest = tmp_path / "a.step", tmp_path / "b.step"
    src.write_bytes(b"ISO-10303-21;")
    monkeypatch.setattr(
        engine, "repair_file",
        lambda s, d, **kw: engine.CrsRun(
            delivered=False,
            result=CrsResult(engine="crs", choice="meshing", outcome="unrepairable"),
        ))
    with pytest.raises(conservative.RepairRefused) as err:
        conservative.repair_step_file(src, dest)
    assert err.value.measurements["engine"] == "crs"


def test_an_engine_that_cannot_run_is_unavailable_not_a_verdict(monkeypatch, tmp_path):
    src, dest = tmp_path / "a.step", tmp_path / "b.step"
    src.write_bytes(b"ISO-10303-21;")

    def broken(*a, **k):
        raise engine.CrsUnavailable("kernel worker did not start")

    monkeypatch.setattr(engine, "repair_file", broken)
    with pytest.raises(conservative.RepairUnavailable):
        conservative.repair_step_file(src, dest)


def _prod_arm() -> str:
    text = WF.read_text()
    marker = text.index('echo "environment=prod"')
    start = text.rindex("{\n", 0, marker)
    end = text.index('>> "$GITHUB_OUTPUT"', marker)
    return text[start:end]


def _code_lines_naming_engine() -> list[tuple[int, str]]:
    out = []
    for number, line in enumerate(WF.read_text().splitlines(), start=1):
        if line.lstrip().startswith("#"):
            continue
        if "CAD_REPAIR_ENGINE" in line or "cad-repair-engine" in line or "cad_repair_engine" in line:
            out.append((number, line))
    return out


def test_prod_arm_is_the_production_target_and_nothing_wider():
    arm = _prod_arm()
    assert 'echo "deployment_id=prod"' in arm and 'echo "project=hexera-prod"' in arm
    assert 'echo "environment=dev"' not in arm and 'echo "deployment_id=dev"' not in arm
    assert arm.count("\n") < 250


def test_prod_posture_does_not_set_engine():
    arm = _prod_arm()
    for spelling in ("CAD_REPAIR_ENGINE", "cad-repair-engine", "cad_repair_engine"):
        assert spelling not in arm
    for number, line in _code_lines_naming_engine():
        assert "'prod'" not in line and '"prod"' not in line, f"deploy.yml:{number} ties it to prod"
        assert "deployment_id == 'dev'" in line or "inputs." in line or "crs_v3" in line, (
            f"deploy.yml:{number} states CAD_REPAIR_ENGINE unconditionally - it would reach "
            f"production: {line.strip()}")
