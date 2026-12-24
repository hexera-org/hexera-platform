# Responsibility: Build engine-output workspaces that satisfy a bundle's declared deliverable contract.
# Boundaries: generated from the engine's own declaration, so a contract change is reflected rather than restated here.
# Also lays the far-field box the engineer's route hands a 3D body-in-flow mesher (engineer_box).
from __future__ import annotations

import json
from pathlib import Path

_ASCII_STL = """solid {name}
facet normal 0 0 1
  outer loop
    vertex 0 0 0
    vertex 1 0 0
    vertex 0 1 0
  endloop
endfacet
endsolid {name}
"""


def engine_names() -> list[str]:
    from meshpipeline.engines.registry import ENGINE_CATALOG
    return [n for n, s in ENGINE_CATALOG.items() if s.implemented and s.deliverable]


def build_workspace(root: Path, engine: str, *, include_optional: bool = True,
                    omit: tuple[str, ...] = (), empty: tuple[str, ...] = (),
                    manifest: dict | None | str = None) -> Path:
    from meshpipeline.engines.registry import get_spec
    spec = get_spec(engine)
    ws = root / f"ws-{engine}"
    ws.mkdir(parents=True, exist_ok=True)

    members = [m for m in spec.deliverable.members
               if (m.required or include_optional) and m.path not in omit]
    for m in members:
        target = ws / m.path
        if m.kind == "dir":
            target.mkdir(parents=True, exist_ok=True)
            if m.path not in empty:
                # triSurface holds staged geometry; anything else just needs to be non-empty
                if target.name == "triSurface":
                    (target / "geom.stl").write_text(_ASCII_STL.format(name="wall"))
                else:
                    (target / "content.txt").write_text(f"{engine} {m.path}\n")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            if m.path in empty:
                target.write_text("")
            elif target.suffix == ".stl":
                # a real (tiny) ASCII solid: the viewer payload renders from staged surfaces, so
                # a placeholder string would make every engine look like it delivered nothing
                target.write_text(_ASCII_STL.format(name=target.stem))
            else:
                target.write_text(f"{engine} {m.path}\n")

    # the marker proves the deliverable exists; it may sit inside a declared directory
    marker = ws / spec.deliverable.marker
    if spec.deliverable.marker not in omit:
        marker.parent.mkdir(parents=True, exist_ok=True)
        if not marker.exists():
            marker.write_text(f"{engine} marker\n")

    # Every engine consumes a tessellated surface staged as input.stl (see
    # agents/builder/agent.py), whatever its own deliverable declares. The viewer payload falls
    # back to staged surfaces, so a workspace without one is not a faithful fixture.
    staged = ws / "input.stl"
    if not staged.exists() and "input.stl" not in omit:
        staged.write_text(_ASCII_STL.format(name="wall"))

    mpath = ws / "mesh_manifest.json"
    if manifest == "malformed":
        mpath.write_text("{not json")
    elif manifest is not None:
        mpath.write_text(json.dumps(manifest))
    elif "mesh_manifest.json" not in omit:
        mpath.write_text(json.dumps({
            "mesh_mode": engine, "cell_count": 1234, "mesh_units": "m",
            "patch_types": {"wall": "wall", "inlet": "patch", "outlet": "patch"},
        }))
    return ws


#: how far the box round a body reaches, as a plan sets it: nothing assumes it (engines/far_field)
FAR_FIELD = {"op": "domain", "unit": "lengths", "upstream": 5.0, "downstream": 10.0, "sides": 5.0, "top": 5.0}
#: how a flow round the part meets it, as a plan has it before a build: no mesher starts without it, and none assumes it
FLOW_SET = {"flow": {"op": "flow", "direction": "+x"}, "ground": {"op": "ground", "up": "+z", "on": False}, "domain": FAR_FIELD}


def with_flow_set(commands: list[dict]) -> list[dict]:
    """The commands with the flow's three beside them, each one given over what stands of it (engineer/flow_setup.put)."""
    given = {c["op"]: c for c in commands if c["op"] in FLOW_SET}
    return [*(c for c in commands if c["op"] not in FLOW_SET),
            *({"id": op, **c, **given.get(op, {})} for op, c in FLOW_SET.items())]


#: a case's record of a flow round a body, as the route writes it once all of it is set (engineer/routes/hexcore)
FLOW_RECORD = {"flow_axis": "+x", "up_axis": "+z",
               "requested_extents": {"upstream": 5.0, "downstream": 10.0, "lateral": 5.0, "vertical": 5.0}}


def engineer_box(workspace: Path, surface) -> dict:
    """The far-field box Opus's cfMesh / snappyHexMesh route lays before it configures a body in the flow
    (engineer/routes/foam_cfd.far_box, with FAR_FIELD set), as the `args` that route passes to configure_mesh."""
    from meshpipeline.cad.analysis import analyze_surface
    from meshpipeline.engineer.routes.foam_cfd import far_box
    from meshpipeline.engines.workspace_facts import read_far_field_request
    # (the case's record of the flow lies in its folder by then: hexcore.flow_round)
    record = {**FLOW_RECORD, **(read_far_field_request(workspace) or {})}
    (Path(workspace) / "far_field_request.json").write_text(json.dumps(record))
    dmin, dmax = far_box(analyze_surface(surface), [FAR_FIELD], record, [])
    return {"domain_min": dmin, "domain_max": dmax, "up_axis": record["up_axis"]}
