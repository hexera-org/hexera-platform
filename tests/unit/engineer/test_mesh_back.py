# THE MESH FILE IS READ BACK RIGHT AFTER THE STEP THAT WROTE IT (engineer/mesh_back): empty, cut short or without one of its
# bodies, it is a stop of that step that reaches Opus (22 Dec, forced: a file of 0 bytes was judged "good to go").
from __future__ import annotations

import json
import shutil

import numpy as np
import pytest

from meshpipeline.engineer import mesh_back as BACK
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.routes import gmsh_fea as G

SIZE = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 5.0}]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    import gmsh
    d = tmp_path_factory.mktemp("back")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 20, 20, 10)
        gmsh.model.occ.addBox(20, 0, 0, 20, 20, 10)
        gmsh.model.occ.synchronize()
        gmsh.write(str(d / "two.step"))
    finally:
        gmsh.finalize()
    route = G.GmshFea(str(d / "two.step"), threads=1)
    route.scene(d / "run")
    assert (r := route.build(d / "run", "b1", SIZE)).ok, r.error
    return route, d / "run"


def _copy(built, tmp_path):
    folder = shutil.copytree(built[1] / "builds" / "b1", tmp_path / "b1")
    res = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    return folder, {**res, "mesh_path": str(folder / "mesh.msh"), "arrays_path": str(folder / "mesh_facts.npz")}


def test_a_whole_file_holds_every_body_of_the_mesh(built, tmp_path):
    folder, res = _copy(built, tmp_path)
    assert set(res["in_file"]["each"]) == {"1", "2"} and sum(res["in_file"]["each"].values()) == res["elements"]
    assert BACK.held(folder / "mesh.msh", 3) == res["in_file"]["each"] and BACK.missing(folder, res) == ("", [])


@pytest.mark.parametrize("share", [0.0, 0.3, 0.97])
def test_a_file_cut_short_anywhere_is_told(built, tmp_path, share):
    folder, res = _copy(built, tmp_path)
    whole = (folder / "mesh.msh").read_bytes()
    (folder / "mesh.msh").write_bytes(whole[:int(share * len(whole))])
    why, _gone = BACK.missing(folder, res)
    assert ("is empty (0 bytes)" if not share else "is not whole") in why and f"{res['elements']:,} elements" in why


def test_a_body_that_is_not_in_the_file_and_measures_that_cannot_be_read_are_told(built, tmp_path):
    from meshpipeline.engines.gmsh.msh_file import MshFile
    folder, res = _copy(built, tmp_path)
    (folder / "mesh_facts.npz").write_bytes((folder / "mesh_facts.npz").read_bytes()[:200])
    assert "its measures, cannot be read" in BACK.missing(folder, res)[0]
    m = MshFile.read(folder / "mesh.msh")
    m.elements = [b for b in m.elements if (b.dim, b.ent) != (3, 2)]
    m.write(folder / "less.msh")
    why, gone = BACK.missing(folder, {**res, "mesh_path": str(folder / "less.msh")})
    assert gone == [2] and "has no elements of P2" in why


def test_a_build_whose_file_came_out_empty_stops_and_goes_on_from_its_surface(built, monkeypatch):
    """The real route: the file is emptied as the mesher's program ends, and the next build fills the same surface."""
    route, run = built
    real = G.run_child

    def emptied(module, args, **kw):
        got = real(module, args, **kw)
        (run / "builds" / "b2" / "mesh.msh").write_bytes(b"")
        return got
    monkeypatch.setattr(G, "run_child", emptied)
    r = route.build(run, "b2", SIZE)
    assert not r.ok and not r.mesh_path and "is empty (0 bytes)" in r.error
    stop = SPOT.read(run / "builds" / "b2")
    assert stop["surface_kept"] and SPOT.step(stop) == "filling the volume" and not SPOT.ways(stop)["script"].cannot
    monkeypatch.setattr(G, "run_child", real)
    fix = {"id": "C2", "op": SPOT.OP, "how": "fill_with", "volume_mesher": "delaunay", "base": "b2"}
    r = route.build(run, "b3", [*SIZE, fix])
    assert r.ok and any("surface of the build that stopped was kept" in n for n in r.notes), (r.error, r.notes)


# ------------------------------------------------------------------------------------- the finished mesh's own size
@pytest.mark.parametrize("wall", [False, True], ids=["a_solids_triangles", "a_flow_meshs_wall"])
@pytest.mark.parametrize("scale,off", [(1.0, ""), (1e-3, "0.001"), (25.4, "25.4"), (0.15, "")])
def test_a_mesh_of_another_size_than_the_part_is_a_miss_right_after_its_build(wall, scale, off):
    """22 Dec, three real runs: a part of 80 x 50 x 60 mm came out as 0.08 x 0.05 x 0.06 mm. On every route, whatever made it."""
    from types import SimpleNamespace

    from meshpipeline.engineer.session import EngineerSession
    s = EngineerSession.__new__(EngineerSession)
    s.final_check, s.s, s._floor_lines = lambda rec, facts: [], {}, lambda: []
    at = np.array([[x, y, z] for x in (0, 80) for y in (0, 50) for z in (0, 60)], float) * scale
    none = np.zeros((0, 3))
    mesh = SimpleNamespace(facts={}, MX=none if wall else at, MT=none.astype(int) if wall else np.arange(8).reshape(-1, 2),
                           C=at, H=np.full(8, 1e-6))
    assert s._final_misses({}, mesh) == []                     # (a talk: no part to hold it to)
    s.part_mm = [80.0, 50.0, 60.0]
    got = s._final_misses({}, mesh)
    if scale == 1.0:
        assert got == []
        return
    assert got[0]["what"] == "the mesh is the size of the part" and got[0]["asked"] == "[80.0, 50.0, 60.0] mm"
    assert (f"{off} times the part" in got[0]["measured"]) == bool(off)
