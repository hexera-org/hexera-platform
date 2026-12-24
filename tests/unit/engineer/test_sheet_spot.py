"""engineer/sheet_spot: a thin sheet's build that failed outside the stops it asks Opus at itself still gets every tool of a
sheet, and what Opus answers is carried out before the build's first step - on a sheet alone, beside solids, and on a surface file."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import controls as C
from meshpipeline.engineer import gmsh_script as GS
from meshpipeline.engineer import plane_spot as PLANE
from meshpipeline.engineer import sheet_spot as SS
from meshpipeline.engineer import spot as SOLID
from meshpipeline.sandbox import picture_jail as JAIL

jailed = pytest.mark.skipif(not JAIL.available()[0], reason="no jail on this machine")
JOB = {"sheet": ([{"op": "mesh_as", "where": ["all"], "as": "thin_sheet"}], ["P1"]),
       "mix": ([{"op": "mesh_as", "where": ["P1"], "as": "thin_sheet"}], ["P1", "P2"]),
       "surface": ([{"op": "mesh_as", "where": ["all"], "as": "thin_sheet"}], []),
       "section": ([{"op": "mesh_as", "where": ["all"], "as": "plane_stress"}], ["P1"]), "solid": ([], ["P1"])}
STOP = {"stage": SS.STAGE, "kind": FX.UNFORESEEN, "why": "RuntimeError: the deck could not be written", "faces": [], "at_mm": []}
#: the middle of the 2 mm bracket's two walls (test_mesh_as._bracket), joined where they meet
BENT = ("from math import pi\nocc = gmsh.model.occ\nr = occ.addRectangle(1, 0, 1, 59, 40)\n"
        "base, _m = occ.cut([(2, r)], [(2, occ.addDisk(40, 20, 1, 5, 5))])\ns = occ.addRectangle(0, 0, 0, 39, 40)\n"
        "occ.rotate([(2, s)], 0, 0, 0, 0, 1, 0, -pi / 2)\nocc.translate([(2, s)], 1, 0, 1)\nocc.fragment(base, [(2, s)])\n"
        "occ.synchronize()\ngmsh.option.setNumber('Mesh.MeshSizeMax', 4)\ngmsh.option.setNumber('Mesh.RecombineAll', 1)\n"
        "gmsh.option.setNumber('Mesh.Algorithm', 8)\ngmsh.model.mesh.generate(2)\n")


def _sheet(where=("all",), **more):
    return {"id": "C1", "op": "mesh_as", "where": list(where), "as": "thin_sheet", **more}


def _command(a):
    """What the engineer's session makes of an answer at this stop, checked as it checks it."""
    assert not FX.wrong(a, SS.ways(STOP)), FX.wrong(a, SS.ways(STOP))
    fix = SS.own(a, STOP)
    assert not FX.lost(a, fix)
    return {"id": "C9", **fix, "note": a["why"]}


def test_every_tool_of_a_sheet_is_told_and_what_waits_for_a_stop_says_so():
    ways = SS.ways(STOP)
    can = {k for k, w in ways.items() if not w.cannot}
    assert can == {"script", "walls", "repair"} and ways["script"].needs == ("code",)
    assert set(ways) >= {"size", "again", "merge", "leave_out"}
    told = FX.told(STOP, SS.step(STOP), ways)
    assert "asks you there" in told["ways_not_now"]["merge"] and "set_size" in told["ways_not_now"]["size"]
    assert SS in C.spot_modules()
    assert SS.problems({"how": "join"}) and SS.problems({"how": "join", "walls_out": ["Face_1"]}) and SS.problems({"how": "remesh"})
    assert not SS.problems({"how": "join", "walls_out": [["Face_1", "Face_2"]]})


@pytest.fixture(scope="module")
def bent(tmp_path_factory):
    from tests.unit.engineer.test_mesh_as import _bracket

    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    d = tmp_path_factory.mktemp("bent")
    route = GmshFea(str(_bracket(d)), 1.0)
    route.scene(d / "run")
    return route, d / "run"


@jailed
def test_the_script_for_the_whole_sheet_is_its_mesh(bent):
    route, run = bent
    fix = _command({"how": "script", "code": BENT, "why": "its two walls drawn by hand"})
    built = route.build(run, "b1", [_sheet(), fix])
    assert built.ok, built.to_dict()
    row = next(r for r in built.applied if r["id"] == "C9")
    assert row["done"] and "your script" in row["note"]
    facts = json.loads(Path(built.facts_path).read_text())
    assert facts["sheet"]["thickness_mm"] == [2.0] and 150 < facts["elements"] < 700


@jailed
def test_a_script_that_is_not_taken_fails_the_build_with_why_and_its_row_is_not_done(bent):
    route, run = bent
    half = BENT.replace("occ.fragment(base, [(2, s)])", "occ.remove([(2, s)])")
    for name, code, word in (("b2", "raise ValueError('nothing to draw')", "nothing to draw"), ("b3", half, "walls are missing")):
        built = route.build(run, name, [_sheet(), _command({"how": "script", "code": code, "why": "x"})])
        row = next(r for r in built.applied if r["id"] == "C9")
        assert not built.ok and word in built.error and row["done"] is False and word in row["note"]


def test_the_walls_are_read_as_opus_says_from_the_start(bent, monkeypatch):
    route, run = bent
    fix = _command({"how": "walls", "more": {"slivers": False, "walls_out": [["Face_98", "Face_99"]]}, "why": "no wall there"})
    assert fix["op"] == FX.OP and fix["slivers"] is False
    built = route.build(run, "b4", [_sheet(), fix])
    assert built.ok, built.to_dict()
    assert next(r for r in built.applied if r["id"] == "C9")["done"]


@jailed
def test_a_sheet_beside_a_solid_part_takes_the_script_too(tmp_path):
    import gmsh

    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    path = tmp_path / "two.step"
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 60, 40, 2)
        gmsh.model.occ.addBox(0, 0, 10, 20, 20, 20)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    route = GmshFea(str(path), 1.0)
    scene = json.loads(route.scene(tmp_path / "run").read_text())
    flat = min(scene["parts"], key=lambda p: p["volume_mm3"])["id"]
    code = "gmsh.model.occ.addRectangle(0, 0, 1, 60, 40)\ngmsh.model.occ.synchronize()\ngmsh.option.setNumber('Mesh.MeshSizeMax', 5)\ngmsh.model.mesh.generate(2)"
    built = route.build(tmp_path / "run", "b1", [_sheet([flat]), _command({"how": "script", "code": code, "why": "one flat wall"})])
    assert built.ok, built.to_dict()
    assert next(r for r in built.applied if r["id"] == "C9")["done"]
    kinds = json.loads(Path(built.facts_path).read_text())["kinds"]
    assert any("tet" in k for k in kinds) and any("tri" in k or "quad" in k for k in kinds), kinds


@jailed
def test_a_surface_file_takes_the_script_on_the_surface_as_drawn(tmp_path):
    import gmsh

    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    path = tmp_path / "skin.step"
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addRectangle(0, 0, 0, 60, 40)
        gmsh.model.occ.addRectangle(60, 0, 0, 30, 40)
        gmsh.model.occ.fragment([(2, 1)], [(2, 2)])
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    route = GmshFea(str(path), 1.0)
    route.scene(tmp_path / "run")
    fix = _command({"how": "script", "code": "gmsh.option.setNumber('Mesh.MeshSizeMax', 6)\ngmsh.model.mesh.generate(2)", "why": "plain sizes"})
    built = route.build(tmp_path / "run", "b1", [_sheet(thickness_mm=1.5), fix])
    assert built.ok, built.to_dict()
    facts = json.loads(Path(built.facts_path).read_text())
    assert facts["elements"] > 100 and facts["sheet"]["thickness_mm"] == [1.5]


@pytest.mark.parametrize("kind, code, no", [("sheet", SS, ""), ("mix", SS, ""), ("surface", SS, "draws this surface itself"),
                                            ("section", PLANE, ""), ("solid", SOLID, "")])
def test_a_failed_build_is_told_as_the_mesh_it_was_and_its_script_is_run_on_that_alone(tmp_path, monkeypatch, kind, code, no):
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    controls, parts = JOB[kind]
    route = GmshFea("part.step", 1.0)
    monkeypatch.setattr(route, "_part_ids", lambda _d: parts)
    out = tmp_path / "builds" / "b1"
    out.mkdir(parents=True)
    (out / "job.json").write_text(json.dumps({"controls": controls}))
    route.unforeseen(tmp_path, "b1", "it broke")
    raw = FX.read(out)
    assert route.fixer_of(raw) is code and code.ways(raw)["script"].needs == ("code",)
    if code is SS:
        assert no in code.ways(raw)["walls"].cannot and bool(no) == bool(code.ways(raw)["walls"].cannot)
    fix = code.own({"how": "script", "code": "x = 1", "why": "x"}, raw)
    stages = {SS: SS.STAGE, PLANE: PLANE.STAGE, SOLID: GS.SOLID}
    assert [GS.of([fix], s) for s in stages.values()] == [fix if c is code else None for c in stages]
    assert GS.of([{"op": "script", "code": "x"}], stages[code]), "one kept from before scripts said what they are for still runs"


def test_a_script_for_another_kind_of_mesh_is_told_as_not_run(bent):
    route, run = bent
    built = route.build(run, "b9", [_sheet(), {"id": "C9", "op": "script", "code": "raise ValueError('run')", "for": GS.SOLID}])
    assert built.ok, built.to_dict()
    row = next(r for r in built.applied if r["id"] == "C9")
    assert row["done"] is False and row["note"] == GS.OTHER
