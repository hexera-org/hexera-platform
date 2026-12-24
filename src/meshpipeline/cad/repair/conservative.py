# Responsibility: Product entry point for CAD repair (`repair_step_file`) and its result/exception types.
# Owns: `repair_step_file`, `repair_timeout_s`, `RepairRefused`, `RepairUnavailable`, `status_for`,
#       `_write_step`, and the boundary result/trace diagnostic keys.
# Boundaries: delegates all geometry repair to the unified CRS engine (`cad/repair/engine.py`).
#             Never touches the input file, never uploads, and never records an attempt.
from __future__ import annotations

import logging
import time
from pathlib import Path

import meshpipeline.settings.cad_repair as rcfg
from meshpipeline.cad.repair.contracts import (
    DefectSeverity,
    RepairGoal,
    RepairMeasurement,
    RepairProfile,
    RepairReport,
    RepairStatus,
)

logger = logging.getLogger(__name__)

#: `measurements["delivery_source"]` values for repaired vs unchanged passthrough outputs.
REPAIRED_SOURCE = "repaired"
PASSTHROUGH_SOURCE = "passthrough"

#: Seconds kept back from the outer wall for teardown and STEP write.
DEADLINE_MARGIN_S = 5.0

#: RepairReport diagnostics keys carrying the CRS result contract and technical trace.
#: Kept at legacy spellings for stored DB records / API / UI compatibility.
RESULT_KEY = "repair_result_v5"
RESULT_V5_KEY = RESULT_KEY
TRACE_KEY = "v5_trace"
TRACE_V5_KEY = TRACE_KEY

_STEP_UNIT_NAMES = {"mm": "MM", "cm": "CM", "m": "M", "in": "INCH"}


class RepairRefused(RuntimeError):
    """The repair ran but produced no deliverable output (nothing needed or nothing held)."""

    def __init__(self, message: str, *, measurements: dict | None = None) -> None:
        super().__init__(message)
        self.measurements = dict(measurements or {})

    @property
    def ending(self) -> str:
        return str(self.measurements.get("ending") or "refused")


class RepairUnavailable(RuntimeError):
    """Repair cannot run here at all - switched off, or kernel/worker pool unavailable."""


def _clock() -> float:
    return time.monotonic()


def _write_step(shape, destination: Path, *, unit=None) -> None:
    """Write a shape to STEP, explicitly declaring the unit its coordinates are in."""
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    name = _STEP_UNIT_NAMES.get(str(getattr(unit, "value", unit) or "mm"))
    if name is None:
        raise RepairRefused(
            f"the upload's unit {unit!r} has no STEP name here, so the repaired file could not "
            "declare it - refusing rather than writing a file that may be mis-scaled")
    writer = STEPControl_Writer()
    if not Interface_Static.SetCVal_s("write.step.unit", name):
        raise RepairRefused(
            f"OpenCASCADE refused write.step.unit={name}, so the repaired file's declared unit "
            "cannot be guaranteed - refusing rather than writing a file that may be mis-scaled")
    writer.Transfer(shape, STEPControl_AsIs)
    if writer.Write(str(destination)) != IFSelect_RetDone:
        raise RepairRefused(f"the repaired shape could not be written to {destination.name}")


def repair_timeout_s() -> float:
    """How long a caller should wait for `repair_step_file`."""
    return float(rcfg.CRS_FILE_WALL_S)


def _choice_of(goal: RepairGoal | None) -> str:
    return "standalone" if goal is RepairGoal.standalone else "meshing"


def _refuse_unless_opted_in(profile: RepairProfile) -> None:
    if not rcfg.CAD_REPAIR_ENABLED:
        raise RepairUnavailable(
            "CAD repair is switched off in this deployment (CAD_REPAIR_ENABLED)")
    if profile is not RepairProfile.conservative:
        raise RepairUnavailable(
            f"only the conservative profile is implemented; {profile.value} needs an operator")


def repair_step_file(source: Path, destination: Path, *,
                     profile: RepairProfile = RepairProfile.conservative,
                     directives: tuple[dict, ...] = (),
                     goal: RepairGoal | None = None,
                     focus_faces: tuple[int, ...] = (),
                     auto_accept_mm: float | None = None,
                     on_progress=None,
                     engine: str | None = None) -> RepairReport:
    """Repair `source` into `destination` via the unified CRS engine, or raise `RepairRefused` / `RepairUnavailable`."""
    del directives, focus_faces, engine
    _refuse_unless_opted_in(profile)

    from meshpipeline.cad.repair.engine import CrsUnavailable, repair_file

    deadline_s = _clock() + float(rcfg.CRS_FILE_WALL_S) - DEADLINE_MARGIN_S
    try:
        run = repair_file(source, destination, deadline_s=deadline_s, choice=_choice_of(goal),
                          auto_accept_mm=auto_accept_mm, on_progress=on_progress)
    except CrsUnavailable as exc:
        raise RepairUnavailable(str(exc)) from exc

    contract = run.result.to_dict()
    facts = {"engine": "crs", RESULT_KEY: contract, TRACE_KEY: run.trace, "repair_progress": run.progress}
    if not run.delivered:
        raise RepairRefused(
            "CRS kept no repair" if contract["outcome"] != "unchanged" else "CRS: nothing needed repairing",
            measurements={**facts, "delivery_source": PASSTHROUGH_SOURCE})
    fixed = run.result.fixed
    return RepairReport(
        defects=(), operations=(),
        summary=f"repaired: {fixed} of {len(run.result.problems)} problems fixed",
        measurements=(RepairMeasurement("engine", "crs"),
                      RepairMeasurement("resolved", contract["outcome"] == "repaired"),
                      RepairMeasurement("delivery_source", REPAIRED_SOURCE),
                      RepairMeasurement("operations_kept", int(run.trace.get("operations_kept") or 0))),
        diagnostics=facts)


def status_for(report: RepairReport) -> RepairStatus:
    """What a completed repair's report amounts to. A warning is still a repair, not a failure."""
    if any(d.severity in (DefectSeverity.error, DefectSeverity.fatal) for d in report.defects):
        return RepairStatus.unrepairable
    return RepairStatus.repaired
