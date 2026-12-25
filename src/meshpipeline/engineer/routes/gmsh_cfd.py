# Responsibility: The base every CFD route of the engineer shares (engineer/routes/hexcore, foam_cfd, passage_cfd): the CFD floor every build is held to, and the row a command gets when the route has no setting for it.
# Owns: GmshCfd (the shared base: the part's scene read as gmsh reads it, engineer/routes/gmsh_fea) and unused_rows.
# Boundaries: builds nothing itself - each CFD route builds its own mesh and states its own defaults. (The gmsh-only CFD build that once lived here had no caller and was deleted, 20 Dec clean-out; a typed gmsh CFD run is gmsh's own plan, engines/cfd_engineer.GMSH_TYPED_LINE.)
# Collaborates with: engineer/routes/gmsh_fea.py (the scene facts), engineer/session.py (floor_lines).
from __future__ import annotations

from pathlib import Path
from typing import Any

from meshpipeline.engineer.routes.base import STALL_S, BuildResult
from meshpipeline.engineer.routes.gmsh_fea import GmshFea


class GmshCfd(GmshFea):
    """The CFD routes' base: the part's scene as gmsh reads it, and CFD's floor. Each route builds and states its own
    defaults."""

    name = "gmsh_cfd"
    purpose = "cfd"
    #: a route whose builds stop at a spot names its own (engineer/session.fix_spot): never the FEA route's
    fixer: Any = None

    def defaults(self, scene) -> dict[str, Any]:
        raise NotImplementedError("each CFD route states its own defaults")

    def build(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
              stall_s: float = STALL_S) -> BuildResult:
        raise NotImplementedError("each CFD route builds its own mesh")

    @staticmethod
    def floor_lines() -> list[dict[str, Any]]:
        """CFD's floor is not the FEA shape floor: thin wall prisms sit far below minSICN 0.1 by design. Only an
        inverted element is a fail on every mesh; the case's own check (checkMesh) runs in the build."""
        return [{"id": "valid", "says": "no inverted elements", "measure": {"what": "inverted"}, "at_most": 0}]


def unused_rows(controls: list[dict[str, Any]], applied: list[dict[str, Any]], route: str = "this route") -> None:
    """Every command Opus set gets a row (E2): one the route (`route`, as the user reads its name) did not use is said
    as not applied, never left silent. The engine choice is not a mesh setting, so it gets none."""
    said = {str(r.get("id")) for r in applied if r.get("id") is not None}
    for c in controls:
        op = str(c.get("op") or "")
        if op == "engine" or c.get("id") is None or str(c.get("id")) in said:
            continue
        applied.append({"id": c.get("id"), "op": op, "done": False,
                        "note": f"not applied: {route} has no setting for {op.replace('_', ' ') or 'this'}"
                                "; the mesh was built without it"})
