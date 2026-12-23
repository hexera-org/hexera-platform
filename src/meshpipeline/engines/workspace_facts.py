# Responsibility: Read back the facts a job's workspace already records, so later stages need not be told them again.
# Boundaries: reads only; it writes nothing and infers nothing not present on disk.
from __future__ import annotations

import json
from pathlib import Path


def read_engine_params(workspace) -> dict:
    try:
        p = Path(workspace) / "engine_params.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:
        return {}


def read_flow_topology(workspace) -> str:
    try:
        p = Path(workspace) / "flow_topology"
        return p.read_text(encoding="utf-8").strip().lower() if p.exists() else ""
    except Exception:
        return ""


def read_purpose(workspace) -> str:
    try:
        p = Path(workspace) / "purpose"
        return p.read_text(encoding="utf-8").strip() if p.exists() else ""
    except Exception:
        return ""


def read_dimensionality(workspace) -> str:
    try:
        p = Path(workspace) / "dimensionality"
        return p.read_text(encoding="utf-8").strip().upper() if p.exists() else ""
    except Exception:
        return ""


def read_request_txt(workspace) -> str:
    """The engineer's request as the builder recorded it ('' when none)."""
    try:
        p = Path(workspace) / "request.txt"
        return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    except Exception:
        return ""


def read_input_kind(workspace) -> str:
    """What the user confirmed the file is - 'fluid-domain', 'body-surface', 'solid-body' - or ''
    when the run carries no confirmation."""
    try:
        p = Path(workspace) / "input_kind"
        return p.read_text(encoding="utf-8").strip() if p.exists() else ""
    except Exception:
        return ""


#: VER-25: the record of the fluid built from the CAD's own faces (engines/bodyfit/fluid_solid.RECORD_FILE)
CAD_FLUID_RECORD = "bodyfit_fluid.json"


def fluid_volumes(workspace) -> dict:
    """VER-25: the fluid built from the part's own faces and the staged inside, their volumes (m3), when the run built
    the CAD fluid and the staging measured its inside (the staged wall bounds the fluid): {"cad_fluid_volume_m3",
    "staged_fluid_volume_m3"}, else {}."""
    try:
        p = Path(workspace) / CAD_FLUID_RECORD
        rec = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        c, s = float(rec.get("volume_m3") or 0.0), float(rec.get("staged_volume_m3") or 0.0)
        ok = rec.get("ok") and c > 0.0 and s > 0.0
        return {"cad_fluid_volume_m3": c, "staged_fluid_volume_m3": s} if ok else {}
    except Exception:  # noqa: BLE001 - unreadable means not measured, never fatal
        return {}


#: INT-tmp41: the hex core's fluid-region sanity record (engines/bodyfit/region_sanity)
REGION_FILE = "bodyfit_region.json"


def region_problems(workspace) -> dict:
    """INT-tmp41: the verdict's facts from the region record - {"region_not_inside": [codes],
    "region_not_inside_words": [sentences]} when the fluid region was found plainly not the part's inside,
    else {}."""
    try:
        p = Path(workspace) / REGION_FILE
        rec = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        probs = [q for q in (rec.get("problems") or []) if isinstance(q, dict) and q.get("words")]
        if not probs:
            return {}
        return {"region_not_inside": [str(q.get("code")) for q in probs],
                "region_not_inside_words": [str(q["words"]) for q in probs]}
    except Exception:  # noqa: BLE001 - unreadable means not measured, never fatal
        return {}


#: INS-8: the leak size the user confirmed on the stage, beside the run's surface (written by the
#: builder's workspace, agents/builder/workspace.py).
LEAK_CLOSING_FILE = "leak_closing.json"


def read_leak_closing(workspace) -> float:
    """The leak size the user confirmed on the stage, in metres (INS-8): every leak of the surface up
    to that wide is closed for the mesh. 0.0 when none was confirmed (no leaks, or switched off)."""
    try:
        p = Path(workspace) / LEAK_CLOSING_FILE
        if not p.exists():
            return 0.0
        rec = json.loads(p.read_text(encoding="utf-8"))
        v = float(rec.get("close_up_to_m") or 0.0) if isinstance(rec, dict) else 0.0
        return v if 0.0 < v < float("inf") else 0.0
    except Exception:  # noqa: BLE001 - unreadable means nothing confirmed, never fatal
        return 0.0


#: HOW THE FLUID INSIDE THE PART IS FOUND, beside the run's surface, when Opus chose another way than the CAD's own faces
FLUID_WAY_FILE = "fluid_way.json"
#: the ways besides the CAD's own faces: the part's inside wrapped, the closed wall of triangles staged from the CAD's
#: faces, the part's own triangles closed at the openings, the CAD kernel's solid whatever volume the staged wall has
FLUID_WAYS = ("wrap", "staged_wall", "part_triangles", "kernel_solid")


def read_fluid_way(workspace) -> dict:
    """{"how": one of FLUID_WAYS, "size_mm"?} as Opus chose it for this fluid; {} when it is found from the CAD's faces."""
    try:
        got = json.loads((Path(workspace) / FLUID_WAY_FILE).read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return {}
    return got if isinstance(got, dict) and got.get("how") in FLUID_WAYS else {}


#: INS-54: the holes the user marked not an opening on the stage, beside the run's surface
#: (agents/builder/workspace.write_closed_holes)
CLOSED_HOLES_FILE = "closed_holes.json"


def read_closed_holes(workspace) -> list[dict]:
    """The holes the user marked not an opening ([{name, near_mm, diameter_mm | width_mm+height_mm}]); [] when none."""
    try:
        p = Path(workspace) / CLOSED_HOLES_FILE
        rows = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
        return [r for r in rows if isinstance(r, dict) and r.get("near_mm")] if isinstance(rows, list) else []
    except Exception:  # noqa: BLE001 - unreadable means none, never fatal
        return []


def closed_places_m(workspace) -> list[list[float]]:
    """Where the holes the user or Opus closed lie (read_closed_holes), in metres."""
    return [[float(v) * 1e-3 for v in h["near_mm"]] for h in read_closed_holes(workspace)]


def read_far_field_request(workspace) -> dict:
    """The approved far-field request the builder recorded: {requested_extents, reference_length_m,
    flow_axis}, each present only when the intake approved one; {} for none (internal flow, a
    programmatic submit)."""
    try:
        p = Path(workspace) / "far_field_request.json"
        out = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        return out if isinstance(out, dict) else {}
    except Exception:  # noqa: BLE001 - absent or unreadable means nothing was approved
        return {}


def port_declaration(workspace) -> list[dict]:
    """The verbatim intake patch declaration (sizes/locations included), or [] when none was
    written - programmatic submits have no declaration and keep engine-canonical names."""
    import json as _json
    f = Path(workspace) / "port_declaration.json"
    try:
        out = _json.loads(f.read_text(encoding="utf-8"))
        return out if isinstance(out, list) else []
    except Exception:  # noqa: BLE001 - absent or unreadable means undeclared, never fatal
        return []


def contract_patches(workspace) -> list[dict]:
    """[{"name", "type"}] of the patches this run is to have, from its declaration (the openings Opus moved the run to
    are written there: engines/openings_set). The text a builder was briefed with is read only where there is none."""
    out: list[dict] = [{"name": str(p["name"]).strip(), "type": str(p["type"]).strip().lower()}
                       for p in port_declaration(workspace)
                       if isinstance(p, dict) and str(p.get("name") or "").strip() and str(p.get("type") or "").strip()]
    cf = Path(workspace) / "patches_contract.txt"
    if out:
        return out
    if not cf.exists():
        return out
    for line in cf.read_text(errors="replace").splitlines():
        # e.g. "  • wing  →  type wall"
        if ("→" in line or "->" in line) and "type " in line.lower():
            left, right = line.replace("•", "").replace("->", "→").split("→", 1)
            name = left.strip()
            role = (right.lower().replace("type", "").strip().split()[0]
                    if "type" in right.lower() else "")
            if name and role:
                out.append({"name": name, "type": role})
    return out


def contract_body_walls(workspace) -> list[str]:
    """The walls of the body being studied: every declared wall except the ground plane the domain
    lays as the far-field box's floor (engines/ground_plane.body_walls, the one rule). A first cell or
    a layer count judged on the body's wall is measured here, never on the floor's background cells."""
    from meshpipeline.engines.ground_plane import body_walls
    return body_walls(contract_patches(workspace))


def contract_wall_patch(workspace) -> str | None:
    """The BODY's wall: the first declared wall that is not the ground plane. The ground is a
    face of the far-field box, so naming the body's surface after it would stage the car as the
    floor - whichever order the user listed the two walls in, and also when the ground is the only wall
    named: None then, and the mesher's own name for the body stands."""
    from meshpipeline.engines.ground_plane import is_ground
    walls = [p["name"] for p in contract_patches(workspace) if p["type"] == "wall"]
    body = [w for w in walls if not is_ground(w, "wall")]
    # (inside a part there is no ground: a wall called so is the passage's wall)
    return next(iter(body or (walls if read_flow_topology(workspace) == "internal" else [])), None)
