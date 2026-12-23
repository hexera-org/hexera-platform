"""One place changed on a finished 2D FEA mesh (engineer/routes/plane_rework): the rest is the base's to the last digit, a
sheet of triangles stays one, new nodes on a curved edge lie on the curve, and the finished files are written as ever."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer.routes import plane_rework as PR  # noqa: E402
from meshpipeline.engineer.routes.gmsh_fea import GmshFea  # noqa: E402

L, H, R_, T_ = 80.0, 32.0, 6.0, 3.0


def _cmd(cid: str, op: str, **k) -> dict:
    return {"id": cid, "op": op, **k}


def _asked(**elements) -> list[dict]:
    return [_cmd("C1", "mesh_as", where=["all"], **{"as": "plane_stress"}), _cmd("C2", "size", where=["all"], size_mm=6.0),
            *([_cmd("C3", "elements", **elements)] if elements else [])]


@pytest.fixture(scope="module")
def cad(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("plate") / "plate.step"
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        occ.cut([(3, occ.addBox(-L / 2, -H / 2, 0, L, H, T_))], [(3, occ.addCylinder(0, 0, -1, 0, 0, T_ + 2, R_))])
        occ.synchronize()
        gmsh.write(str(out))
    finally:
        gmsh.finalize()
    return out


def _run(cad: Path, tmp: Path, asked: list[dict]) -> tuple[GmshFea, Path]:
    route = GmshFea(str(cad), 1.0)
    route.scene(tmp)
    base = route.build(tmp, "b1", asked)
    assert base.ok, base.error
    return route, tmp


def _again(route: GmshFea, run: Path, asked: list[dict], build: str, tool: str, where: dict, **args):
    got = route.build(run, build, [*asked, _cmd("C9", "rework", base="b1", tool=tool, where=where, args=args)])
    return got, next(r for r in got.applied if r["id"] == "C9")


def _elements(run: Path, build: str) -> set:
    m = PR.kept(run / "builds" / build / "plane")
    assert m is not None
    return {tuple(sorted(map(tuple, m["X"][r].tolist()))) for b in m["blocks"] for r in b["full"]}


@pytest.fixture(scope="module")
def quads(cad, tmp_path_factory):
    return _run(cad, tmp_path_factory.mktemp("quads"), _asked())


def _face(run: Path, middle: tuple[float, float, float]) -> str:
    faces = json.loads((run / "scene" / "scene.json").read_text(encoding="utf-8"))["faces"]
    return min(faces, key=lambda f: float(np.linalg.norm(np.asarray(f["centre_mm"]) - middle)))["id"]


def test_a_finer_place_leaves_every_other_element_as_it_was(quads):
    route, run = quads
    got, row = _again(route, run, _asked(), "b2", "remesh_size", {"point": [25.0, 8.0, 0.0], "radius_mm": 5.0}, size_mm=3.0)
    assert got.ok and row["done"], (got.error, row)
    was, now = _elements(run, "b1"), _elements(run, "b2")
    gone, new = was - now, now - was
    assert new and len(new) > len(gone) and len(gone) < 0.4 * len(was)
    assert all(np.linalg.norm(np.mean(list(e), axis=0)[:2] - [25.0, 8.0]) < 25.0 for e in gone)
    assert f"the other {len(was & now)} elements are b1's, untouched" in row["note"] and "mm there" in row["note"]
    assert json.loads((run / "builds/b2/result.json").read_text(encoding="utf-8"))["reworked"] == "b1"


def test_a_rework_keeps_what_every_other_command_came_to(quads):
    route, run = quads
    got, _row = _again(route, run, _asked(), "b3", "remesh_size", {"point": [25.0, 8.0, 0.0], "radius_mm": 5.0}, size_mm=3.0)
    base = json.loads((run / "builds/b1/result.json").read_text(encoding="utf-8"))
    assert [r for r in got.applied if r["op"] != "rework"] == base["applied"]


def test_the_picked_wall_of_a_hole_is_the_hole_and_its_new_nodes_lie_on_it(quads):
    route, run = quads
    got, row = _again(route, run, _asked(), "b4", "remesh_size", {"faces": [_face(run, (0.0, 0.0, T_ / 2))]}, size_mm=0.9)
    assert got.ok and row["done"], (got.error, row)
    m = PR.kept(run / "builds" / "b4" / "plane")
    X = m["X"]
    ring = [s for s in m["edges"].values() if np.allclose(np.hypot(X[s][..., 0], X[s][..., 1]), R_, atol=1e-6)]
    n0 = sum(len(s) for s in PR.kept(run / "builds/b1/plane")["edges"].values() if len(s) and np.allclose(
        np.hypot(*PR.kept(run / "builds/b1/plane")["X"][s][..., :2].reshape(-1, 2).T), R_, atol=1e-6))
    assert sum(len(s) for s in ring) > 1.4 * n0, "the hole's edge was not made finer, or its nodes left the circle"


def test_the_picked_side_of_the_part_is_cut_along_that_edge(quads):
    route, run = quads
    got, row = _again(route, run, _asked(), "b5", "remesh_size", {"faces": [_face(run, (0.0, -H / 2, T_ / 2))]}, factor=0.5)
    assert got.ok and row["done"], (got.error, row)
    gone = _elements(run, "b1") - _elements(run, "b5")
    assert gone and all(np.mean([p[1] for p in e]) < 0 for e in gone)
    n = {b: sum(len(s) for s in PR.kept(run / "builds" / b / "plane")["edges"].values()
                if np.allclose(PR.kept(run / "builds" / b / "plane")["X"][s][..., 1], -H / 2)) for b in ("b1", "b5")}
    assert n["b5"] == 2 * n["b1"]


def test_a_sheet_of_triangles_stays_one(cad, tmp_path):
    asked = _asked(kind="triangles")
    route, run = _run(cad, tmp_path, asked)
    got, row = _again(route, run, asked, "b2", "remesh_size", {"point": [25.0, 8.0, 0.0], "radius_mm": 5.0}, size_mm=3.0)
    assert got.ok and row["done"], (got.error, row)
    facts = json.loads((run / "builds/b2/mesh_facts.json").read_text(encoding="utf-8"))
    assert list(facts["kinds"]) == ["triangles"] and facts["quality"]["inverted"] == 0


def test_a_rework_that_cannot_run_builds_nothing_and_says_why(quads):
    route, run = quads
    got, row = _again(route, run, _asked(kind="triangles"), "b6", "remesh_size", {"point": [25.0, 8.0, 0.0], "radius_mm": 5.0},
                      size_mm=3.0)
    assert not got.ok and "the commands changed since b1" in got.error and not row["done"]


def test_a_place_that_cannot_be_better_stays_and_is_said(quads):
    route, run = quads
    got, row = _again(route, run, _asked(), "b7", "remesh_size", {"faces": [_face(run, (0.0, -H / 2, T_ / 2))]}, factor=3.0)
    assert got.ok and not row["done"] and "coarser" in row["note"]
    assert _elements(run, "b7") == _elements(run, "b1")
