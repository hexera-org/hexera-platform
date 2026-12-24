# Responsibility: A finished thin mesh is held to the CAD's metal: the wall every element carries and where that wall lies, walls that
#                 stand on another without a shared node, metal with no elements and elements with no metal, each with its place; and
#                 that a mesh which is the part's says nothing and weighs what the CAD weighs.
# Boundaries: meshes written by hand and the CAD made here; no mesher runs, but for the one build at the end.
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from tests.fea_fixtures import _box, _cut, _cyl, _fuse

from meshpipeline.engineer import sheet_shape as SS
from meshpipeline.engines import shell_writers as SW
from meshpipeline.engines.shell_mesh import ShellMesh


def _plate(x0, x1, y0, y1, z, wall, h, *, aside=0.0):
    """One flat piece of `h` mm squares at height z: (its nodes, quads, the wall, how far that wall's middle lies above it)."""
    nx, ny = round((x1 - x0) / h), round((y1 - y0) / h)
    xyz = [(x0 + (x1 - x0) * i / nx, y0 + (y1 - y0) * j / ny, z) for j in range(ny + 1) for i in range(nx + 1)]
    q = [(j * (nx + 1) + i, j * (nx + 1) + i + 1, (j + 1) * (nx + 1) + i + 1, (j + 1) * (nx + 1) + i) for j in range(ny) for i in range(nx)]
    return np.array(xyz, float), np.array(q, np.int64), wall, aside


def _standing(x0, x1, y, z0, z1, wall, h):
    xyz, q, *_ = _plate(x0, x1, z0, z1, 0.0, wall, h)
    return np.column_stack([xyz[:, 0], np.full(len(xyz), y), xyz[:, 1]]), q, wall, 0.0


def _read(tmp_path, pieces, *, tie: bool = True):
    """The pieces as one finished Nastran file and read back; nodes at one place are one node (`tie`), as in a joined mesh."""
    xyz, quads, wall, off, n = [], [], [], [], 0
    for x, q, w, a in pieces:
        xyz.append(x)
        quads.append(q + n)
        wall += [w] * len(q)
        off += [a] * len(q)
        n += len(x)
    X, Q = np.vstack(xyz), np.vstack(quads)
    if tie:
        X, back = np.unique(X.round(9), axis=0, return_inverse=True)
        Q = back.reshape(-1)[Q]
    m = ShellMesh(xyz=X, quads=Q, trias=np.zeros((0, 3), np.int64), wall=np.array(wall, float), mid=["Mid_1"] * len(Q), part=["Part_1"] * len(Q))
    m.groups = {"Part_1": np.arange(len(Q))}
    if any(off):
        m.zoffs = np.array(off, float)
    SW.write_bdf(tmp_path / "shell.bdf", SW.prepare(m), units="m", source="part.step")
    return SW.read_bdf(tmp_path / "shell.bdf")


def _what(got) -> list[str]:
    return [f["what"] for f in got["faults"]]


def test_a_mesh_that_is_the_part_says_nothing_and_weighs_the_same(tmp_path):
    part = _fuse(_box(0, 0, 0, 200, 100, 10), _box(0, 45, 10, 200, 10, 60))
    got = SS.read(_read(tmp_path, [_plate(0, 200, 0, 50, 5, 10, 5), _plate(0, 200, 50, 100, 5, 10, 5), _standing(0, 200, 50, 5, 70, 10, 5)]),
                  {"Part_1": part})
    assert got["faults"] == [] and got["volume"]["off_pct"] == pytest.approx(0.0, abs=1e-6)


@pytest.mark.parametrize(("wall", "aside", "what", "mm"), [(6.0, 0.0, None, None), (10.0, 2.0, SS.THINNER, 4.0), (6.0, 2.0, SS.ASIDE, 2.0),
                                                           (4.0, 0.0, SS.THICKER, 2.0)])
def test_a_thinner_piece_with_another_wall_or_beside_its_place_is_named_there(tmp_path, wall, aside, what, mm):
    # (a 10 mm plate, 6 mm from x = 100 on: flush below)
    part = _cut(_box(0, 0, 0, 200, 100, 10), _box(100, 0, 6, 100, 100, 4))
    got = SS.read(_read(tmp_path, [_plate(0, 100, 0, 100, 5, 10, 10), _plate(100, 200, 0, 100, 3, wall, 10, aside=aside)]), {"Part_1": part})
    assert _what(got)[:1] == ([what] if what else [])
    if what:
        f = got["faults"][0]
        assert f["mm"] == pytest.approx(mm, abs=1e-3) and 100 < f["at_mm"][0] < 200 and f["area_mm2"] == pytest.approx(1e4, rel=0.01)
        assert f["part"] == "Part_1" and f["mesh_wall_mm"] == wall and f["cad_wall_mm"] == pytest.approx(6.0, abs=1e-3)


def test_a_wall_that_stands_on_a_plate_without_a_shared_node_is_named(tmp_path):
    part = _fuse(_box(0, 0, 0, 200, 100, 10), _box(0, 45, 10, 200, 10, 60))
    loose = SS.read(_read(tmp_path, [_plate(0, 200, 0, 100, 5, 10, 5), _standing(0, 200, 50, 5, 70, 10, 5)], tie=False), {"Part_1": part})
    assert SS.LOOSE in _what(loose)
    tied = SS.read(_read(tmp_path, [_plate(0, 200, 0, 100, 5, 10, 5), _standing(0, 200, 50, 5, 70, 10, 5)]), {"Part_1": part})
    assert tied["faults"] == []


def test_a_wall_that_ends_beside_the_edge_of_a_sheet_and_one_that_runs_through_a_sheet_are_named(tmp_path):
    # a 10 mm sheet that ends at a standing wall's outer face: the wall's nodes stop a whole wall below the sheet's own
    corner = _fuse(_box(0, 0, 60, 200, 100, 10), _box(0, 90, 0, 200, 10, 60))
    got = SS.read(_read(tmp_path, [_plate(0, 200, 0, 100, 65, 10, 10), _standing(0, 200, 95, 0, 55, 10, 8)], tie=False), {"Part_1": corner})
    assert _what(got)[0] == SS.LOOSE and got["faults"][0]["at_mm"][1:] == pytest.approx([95.0, 65.0], abs=5.1)
    # two walls that cross, each running straight through the other: no edge is free, and no node is shared
    cross = _fuse(_box(0, 45, 0, 200, 10, 100), _box(95, 0, 0, 10, 100, 100))
    across = _standing(0, 100, 0, 0, 100, 10, 8)
    turned = (np.column_stack([np.full(len(across[0]), 100.0), across[0][:, 0], across[0][:, 2]]), *across[1:])
    got = SS.read(_read(tmp_path, [_standing(0, 200, 50, 0, 100, 10, 7), turned], tie=False), {"Part_1": cross})
    assert SS.LOOSE in _what(got)


def test_metal_with_no_elements_and_elements_with_no_metal_are_named_with_their_place(tmp_path):
    part = _fuse(_box(0, 0, 0, 200, 100, 10), _box(140, 30, 10, 40, 40, 40))
    got = SS.read(_read(tmp_path, [_plate(0, 200, 0, 100, 5, 10, 10)]), {"Part_1": part})
    f = next(f for f in got["faults"] if f["what"] == SS.BARE)
    assert 140 <= f["at_mm"][0] <= 180 and f["at_mm"][2] == pytest.approx(50.0, abs=1.0) and f["mm"] == pytest.approx(40.0, abs=1.0)
    assert got["volume"]["off_pct"] == pytest.approx(-100.0 * 64000 / 264000, abs=0.01)
    holed = _cut(_box(0, 0, 0, 200, 100, 10), _box(120, 20, -1, 60, 60, 12))
    got = SS.read(_read(tmp_path, [_plate(0, 200, 0, 100, 5, 10, 10)]), {"Part_1": holed})
    f = got["faults"][0]
    assert f["what"] == SS.EMPTY and 120 < f["at_mm"][0] < 180 and f["area_mm2"] == pytest.approx(3600.0) and SS.HEAVY in _what(got)


def test_faces_that_stand_in_the_air_are_no_metal_and_leave_the_body_s_volume_out(tmp_path):
    """A body whose file holds an inside-out box beside its plate: nothing is missing in the mesh, and its volume (the plate's less the
    box's) is no measure of it."""
    from OCP.BRep import BRep_Builder
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS_Solid

    broken = TopoDS_Solid()
    make = BRep_Builder()
    make.MakeSolid(broken)
    make.Add(broken, TopExp_Explorer(_box(0, 0, 0, 200, 100, 10), TopAbs_SHELL).Current())
    make.Add(broken, TopExp_Explorer(_box(140, 30, 60, 40, 40, 40), TopAbs_SHELL).Current().Reversed())
    got = SS.read(_read(tmp_path, [_plate(0, 200, 0, 100, 5, 10, 10)]), {"Part_1": broken})
    assert got["faults"] == [] and got["astray"] == {"Part_1": SS.AIR} and "volume" not in got


def test_a_fillet_at_a_wall_s_foot_and_a_curved_wall_are_no_fault(tmp_path):
    foot = _box(0, 55, 10, 200, 6, 6)
    fillet = _cut(foot, _cyl(0, 61, 16, 6, 200, axis=(1, 0, 0)))
    part = _fuse(_fuse(_box(0, 0, 0, 200, 100, 10), _box(0, 45, 10, 200, 10, 60)), fillet)
    got = SS.read(_read(tmp_path, [_plate(0, 200, 0, 100, 5, 10, 5), _standing(0, 200, 50, 5, 70, 10, 5)]), {"Part_1": part})
    assert got["faults"] == [] and -1.0 < got["volume"]["off_pct"] < 0.0
    # a tube of 3 mm wall in sixteen flat elements round: each misses the curve by its sag, and that is the size's, not a fault
    tube = _cut(_cyl(0, 0, 0, 51.5, 60), _cyl(0, 0, -1, 48.5, 62))
    a = 2 * np.pi * np.arange(16) / 16
    xyz = np.array([(50 * np.cos(t), 50 * np.sin(t), z) for z in np.linspace(0, 60, 4) for t in a])
    q = np.array([(16 * j + i, 16 * j + (i + 1) % 16, 16 * (j + 1) + (i + 1) % 16, 16 * (j + 1) + i) for j in range(3) for i in range(16)])
    assert SS.read(_read(tmp_path, [(xyz, q, 3.0, 0.0)]), {"Part_1": tube})["faults"] == []


def test_the_finished_files_are_what_is_read_and_parts_the_user_set_are_named(tmp_path):
    part = _cut(_box(0, 0, 0, 200, 100, 10), _box(100, 0, 6, 100, 100, 4))
    _read(tmp_path, [_plate(0, 100, 0, 100, 5, 10, 10), _plate(100, 200, 0, 100, 5, 10, 10)])
    got = SS.of_build(tmp_path, part, {"faces": []}, {"Part_1": "P1"}, frozenset())
    assert [(f["what"], f["part"]) for f in got["shape_faults"]] == [(SS.THINNER, "P1"), (SS.HEAVY, "P1")] and got["volume"]["off_pct"] == 25.0
    # Opus gets it as a miss of the product's own check, with its place
    from meshpipeline.engines.fea_engineer import final_check
    miss = final_check({}, {"quality": {"min": 0.9}, **got})[0]
    assert miss["what"] == SS.THINNER and miss["measured"] == pytest.approx(4.0) and miss["where"]["part"] == "P1" and miss["where"]["at_mm"]
    # and what is left of it is the first thing the user reads, with its place in millimetres
    from meshpipeline.engineer.session import EngineerSession as E
    said = E._floor_said(SimpleNamespace(_floor_line=E._floor_line, _place_words=lambda _w: ""), miss)
    assert said == "At (145, 45, 5) mm the mesh has a wall of 10 mm where the CAD has 6 mm, over 10,000 mm2."
    poor = {"quality": {"min": 0.02}, **got}
    assert [m["what"] for m in final_check({}, poor)][0] == SS.THINNER and len(final_check({}, poor)) == 3
    got = SS.of_build(tmp_path, part, {"faces": []}, {"Part_1": "P1"}, frozenset({"Part_1"}))
    assert got["shape_faults"] == [] and "volume" not in got and "the user set" in got["not_held_to_the_cad"]["P1"]


def test_a_thin_mesh_no_longer_says_that_nothing_measures_it():
    from meshpipeline.engineer import session as S
    said = {}
    for k, faults in (("held", []), ("not", None)):
        mesh = SimpleNamespace(facts={"sheet": {"on": "the middle of the wall"}, **({"shape_faults": faults} if faults is not None else {})})
        S.EngineerSession._shape_vs_cad(SimpleNamespace(), mesh)
        said[k] = mesh.facts[S.NO_GAP]
    assert "measured against the CAD's walls" in said["held"] and "nothing here measures it" in said["not"]


def test_a_build_of_a_thin_part_carries_the_check(tmp_path):
    import json
    from pathlib import Path

    from tests.unit.engineer.test_mesh_as import _bracket

    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    route = GmshFea(str(_bracket(tmp_path)), 1.0)
    route.scene(tmp_path / "run")
    built = route.build(tmp_path / "run", "b1", [{"id": "C1", "op": "mesh_as", "where": ["all"], "as": "thin_sheet"}])
    assert built.ok, built.to_dict()
    facts = json.loads(Path(built.facts_path).read_text())
    assert facts["shape_faults"] == [] and facts["not_held_to_the_cad"] == {}
    assert facts["volume"]["cad_mm3"] > 0 and abs(facts["volume"]["off_pct"]) < 2.0


def test_what_a_thin_mesh_weighs_less_is_said_once_as_a_fact_and_only_where_no_piece_is_missing():
    light = {"volume": {"off_pct": -5.82}, "shape_faults": []}
    assert SS.lighter(light).startswith("The thin mesh carries 5.8% less metal than the CAD: rounded corners")
    assert SS.lighter({"volume": {"off_pct": -1.09}, "shape_faults": []}) == "" == SS.lighter({"volume": {"off_pct": 1.0}}) == SS.lighter({})
    assert SS.lighter({**light, "shape_faults": [{"what": SS.BARE}]}) == ""


@pytest.mark.parametrize(("f", "says"), [
    ({"what": SS.LOOSE}, "At (1.5, -2, 30.1) mm two walls that are one piece in the CAD share no node, so no load passes between them there"),
    ({"what": SS.ASIDE, "off_middle_mm": 1.5, "area_mm2": 12.0}, "At (1.5, -2, 30.1) mm the mesh's wall lies 1.5 mm beside the CAD's, over 12 mm2"),
    ({"what": SS.BARE, "size_mm": [40.0, 30.0, 12.5]}, "At (1.5, -2, 30.1) mm a piece of the CAD, 40 x 30 x 12.5 mm, has no elements"),
    ({"what": SS.EMPTY, "area_mm2": 3600.0}, "At (1.5, -2, 30.1) mm the mesh has 3,600 mm2 of wall where the CAD has no metal")])
def test_each_fault_says_what_and_where(f, says):
    assert SS.words({"at_mm": [1.5, -2.0, 30.12], **f}) == says
    assert SS.words({"what": SS.HEAVY, "pct": 4.04}) == "The mesh carries 4.04% more metal than the CAD: it reaches past the end of a wall"
