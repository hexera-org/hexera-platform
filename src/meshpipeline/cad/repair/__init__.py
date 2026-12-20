# Responsibility: Unified CRS CAD repair package — contracts, engine, and product entry point.
# Boundaries: re-exports the shared repair contracts, canonical CRS engine types, and legacy
#             boundary aliases without importing OCCT at package import time.
from __future__ import annotations

from meshpipeline.cad.repair.contracts import (
    DefectCode,
    DefectSeverity,
    RepairDefect,
    RepairGoal,
    RepairInput,
    RepairMeasurement,
    RepairMode,
    RepairPolicy,
    RepairProfile,
    RepairReport,
    RepairResult,
    RepairStatus,
    RepairTarget,
)

__all__ = [
    "DefectCode",
    "DefectSeverity",
    "RepairDefect",
    "RepairGoal",
    "RepairInput",
    "RepairMeasurement",
    "RepairMode",
    "RepairPolicy",
    "RepairProfile",
    "RepairReport",
    "RepairResult",
    "RepairStatus",
    "RepairTarget",
]
