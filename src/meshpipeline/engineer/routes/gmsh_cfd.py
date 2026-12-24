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

    # THE LAYERS AND THE WALL CELL A MESHER PICKS BY ITSELF, known before anything is built (engineer/wall_stack)
    #: what it does with a first layer nobody asked for, where only its build finds the number
    layer_rule = ""
    #: round a body a layers command is for the faces it names, and the wall none names has none
    layers_by_face = False
    #: in a passage its own stack is what the passage has room for, which the build measures all along it
    layers_fit_the_passage = False
    #: its build works the last layer out against the first cell outside it (routes/layer_fit)
    fits_the_last_layer = False

    @staticmethod
    def own_wall_mm(*, inside: bool, extent_mm: float | None, width_mm: float | None, bore_mm: float | None) -> tuple[float | None, bool]:
        """(the wall cell it picks by itself in mm, None when only its build finds it; whether the build is sure to take it)."""
        return None, False

    @staticmethod
    def found_layers() -> tuple[int, float]:
        """(the layers with none asked, their growth) where the build finds the heights itself."""
        return 0, 0.0

    @classmethod
    def own_layers(cls, c: dict[str, Any], *, inside: bool, wall_mm: float | None, bore_mm: float | None) -> tuple[int, float | None, float | None]:
        """(count, growth, first layer in mm or None) of one layers command ({} for none), as the build reads it."""
        from meshpipeline.engines.bodyfit.plan import asked_first
        first, total = (float(c[k]) if c.get(k) else None for k in ("first_mm", "total_mm"))
        own, grown = cls.found_layers()
        n = int(c.get("count") or 0) if c else own                # (their routes read a command with no count as none)
        grows = float(c.get("growth") or grown)
        if n > 0 and not first and total and grows:
            first = asked_first(None, grows, n, total=total)[0]
        return n, grows or None, first

    @staticmethod
    def told_by_the_mesher(ws: Path) -> list[str]:
        """What the mesher's own log says it did by itself, in words for the build's notes."""
        return []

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
