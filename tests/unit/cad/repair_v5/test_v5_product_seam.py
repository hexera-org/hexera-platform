# Responsibility: Pin the unified CRS product seam: `repair_step_file` runs CRS and carries `CrsResult` under the
#                 boundary keys, unavailable/forced-fail raises `RepairUnavailable` (no legacy v3 fallback), and an
#                 undelivered run raises `RepairRefused` with the contract attached.
from __future__ import annotations

from pathlib import Path

import pytest

import meshpipeline.cad.repair.conservative as conservative
import meshpipeline.cad.repair.engine as engine
import meshpipeline.settings.cad_repair as rcfg
from meshpipeline.cad.repair.result import CrsResult


@pytest.fixture(autouse=True)
def _seam_opted_in(monkeypatch):
    monkeypatch.setattr(rcfg, "CAD_REPAIR_ENABLED", True)


def _contract(outcome: str = "repaired") -> CrsResult:
    return CrsResult(engine="crs", choice="meshing", outcome=outcome, meshers_passing=4, meshers_total=4,
                     spend_usd=0.12)


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    src = tmp_path / "in.step"
    src.write_bytes(b"ISO-10303-21;")
    return src, tmp_path / "out.step"


def test_crs_runs_and_carries_the_contract(monkeypatch, files):
    src, dest = files

    def fake(source, destination, **kw):
        Path(destination).write_bytes(b"repaired")
        return engine.CrsRun(delivered=True, result=_contract(), trace={"lines": ["x"], "operations_kept": 2},
                             progress=[{"text": "t"}])

    monkeypatch.setattr(engine, "repair_file", fake)
    report = conservative.repair_step_file(src, dest)
    assert report.diagnostics["engine"] == "crs"
    assert report.diagnostics[conservative.RESULT_V5_KEY]["outcome"] == "repaired"
    assert report.diagnostics[conservative.TRACE_V5_KEY] == {"lines": ["x"], "operations_kept": 2}
    # the kept-edit count the hand-back summary and review minting read rides the report's measurements
    assert {m.name: m.value for m in report.measurements}["operations_kept"] == 2
    assert dest.read_bytes() == b"repaired"


def test_unavailable_crs_raises_repair_unavailable(monkeypatch, files):
    src, dest = files

    def broken(*a, **k):
        raise engine.CrsUnavailable("pool did not start")

    monkeypatch.setattr(engine, "repair_file", broken)
    with pytest.raises(conservative.RepairUnavailable, match="pool did not start"):
        conservative.repair_step_file(src, dest)


def test_the_force_fail_hook_raises_repair_unavailable(monkeypatch, files):
    src, dest = files
    monkeypatch.setenv("CRS_FORCE_FAIL", "1")
    with pytest.raises(conservative.RepairUnavailable, match="CRS_FORCE_FAIL"):
        conservative.repair_step_file(src, dest)


def test_a_crs_that_kept_nothing_is_a_refusal(monkeypatch, files):
    src, dest = files
    monkeypatch.setattr(engine, "repair_file",
                        lambda *a, **k: engine.CrsRun(delivered=False, result=_contract("unrepairable")))
    with pytest.raises(conservative.RepairRefused) as err:
        conservative.repair_step_file(src, dest)
    assert err.value.measurements["engine"] == "crs"
    assert err.value.measurements[conservative.RESULT_V5_KEY]["outcome"] == "unrepairable"
    assert err.value.measurements["delivery_source"] == conservative.PASSTHROUGH_SOURCE


def test_repair_timeout_matches_crs_file_wall(monkeypatch):
    monkeypatch.setattr(rcfg, "CRS_FILE_WALL_S", 1800.0)
    assert conservative.repair_timeout_s() == 1800.0


def test_the_spend_cap_is_five_dollars_and_within_the_ceiling():
    from meshpipeline.cad.repair.proposer import FILE_USD_CEILING

    assert rcfg.CRS_FILE_USD_CAP == 5.0
    assert 0 < rcfg.CRS_FILE_USD_CAP <= FILE_USD_CEILING
    assert rcfg.CRS_AGENT is False
    assert rcfg.CRS_FALLBACK is True


def test_a_cap_above_the_ceiling_refuses_the_crs_run(monkeypatch, files):
    src, dest = files
    monkeypatch.setattr(rcfg, "CRS_FILE_USD_CAP", 999.0)
    with pytest.raises(conservative.RepairUnavailable, match="outside"):
        conservative.repair_step_file(src, dest)
