# Responsibility: WHAT EACH PART OF AN FEA MESH IS MESHED AS (Areen, 22 Dec: thin sheet "isn't separate from FEA"): the "mesh_as" command - solid, thin sheet, mix or left out, per part, with its thickness - read from the commands set.
# Boundaries: pure over the commands; it is one setting of the FEA route, never a route of its own. No words are read here: Opus sets it.
# Collaborates with: engineer/controls.py (its checks), engineer/tools.py (set_mesh_as), engineer/routes/gmsh_fea.py and engineer/routes/sheet_fea.py (the build).
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

SOLID, SHEET, MIX, LEAVE_OUT = "solid", "thin_sheet", "mix", "leave_out"
PLANE_STRESS, PLANE_STRAIN, FLOW_2D = "plane_stress", "plane_strain", "flow_2d"
#: what a part can be meshed as -> its plain words (the card's choices too)
KINDS = {SOLID: "Solid", SHEET: "Thin sheet", MIX: "Mix of both", PLANE_STRESS: "2D, plane stress",
         PLANE_STRAIN: "2D, plane strain", LEAVE_OUT: "Left out"}
#: what a flow can be meshed as
FLOW_KINDS = {SOLID: "3D", FLOW_2D: "2D, one cell deep"}
#: the kinds meshed on the middle of the wall
THIN = (SHEET, MIX)
#: the kinds meshed flat, on the part's own section
PLANE = (PLANE_STRESS, PLANE_STRAIN)
#: the elements of a sheet and of a 2D model; the first is made when none is set
SHEET_ELEMENTS = ("quads", "triangles")


def of(controls: Iterable[Mapping[str, Any]], parts: Iterable[str]) -> dict[str, dict[str, Any]]:
    """{part: {"as", "thickness_mm" (None: the CAD's own wall), "id" (the command)}} for every part; a part no command
    names is a solid. The last command on a part wins."""
    out: dict[str, dict[str, Any]] = {str(p): {"as": SOLID, "thickness_mm": None, "id": None} for p in parts}
    for c in controls:
        if c.get("op") != "mesh_as":
            continue
        where = [str(w) for w in c.get("where") or ["all"]]
        for p in (list(out) if "all" in where else [w for w in where if w in out]):
            out[p] = {"as": str(c.get("as") or SOLID), "thickness_mm": c.get("thickness_mm"), "id": c.get("id")}
    return out


def thin(controls: Iterable[Mapping[str, Any]], parts: Iterable[str]) -> bool:
    """Whether any part is meshed on the middle of its wall."""
    # (a file with no solid has no parts to name: the surface it draws is set with "all")
    return any(v["as"] in THIN for v in of(controls, list(parts) or ["P0"]).values())


def word(controls: Iterable[Mapping[str, Any]], parts: Iterable[str]) -> str:
    """The whole mesh in one of KINDS: every part alike is that kind; parts that differ are a mix."""
    kinds = {v["as"] for v in of(controls, parts).values()} - {LEAVE_OUT}
    return next(iter(kinds)) if len(kinds) == 1 else MIX if kinds else SOLID


def plane(controls: Iterable[Mapping[str, Any]], parts: Iterable[str]) -> str:
    """The 2D model asked for (PLANE), "" when the part is not meshed flat."""
    return next((v["as"] for v in of(controls, list(parts) or ["P0"]).values() if v["as"] in PLANE), "")


def flat_flow(controls: list[dict[str, Any]]) -> bool:
    """Whether the flow is meshed in 2D, by the last word on it."""
    return next((c.get("as") for c in reversed(controls) if c.get("op") == "mesh_as"), "") == FLOW_2D


__all__ = ["FLOW_2D", "FLOW_KINDS", "flat_flow", "KINDS", "PLANE", "PLANE_STRAIN", "PLANE_STRESS", "SHEET_ELEMENTS", "plane", "LEAVE_OUT", "MIX", "SHEET", "SOLID", "THIN", "of", "thin", "word"]
