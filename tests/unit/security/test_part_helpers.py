# Responsibility: Verify what every script of Opus's can ask of the part (sandbox/picture_lib/hexera_part): which points are in
#   the metal and where the middle of the wall is, fast and close to the CAD, in the locked box.
# Boundaries: a bent pipe drawn here; what a step takes of a script is each step's own test.
from __future__ import annotations

import importlib
import shutil
import sys
import time

import numpy as np
import pytest

from meshpipeline.sandbox import picture_jail as JAIL

gmsh = pytest.importorskip("gmsh")


@pytest.fixture(scope="module")
def Part(tmp_path_factory):
    """The part's measures as a script gets them: from the room's own files, beside each other (JAIL.LIB_FILES)."""
    room = tmp_path_factory.mktemp("room")
    for f in JAIL.LIB_FILES:
        shutil.copy(f, room / f.name)
    with pytest.MonkeyPatch.context() as mp:
        mp.syspath_prepend(str(room))
        yield importlib.import_module("hexera_part").Part
    for f in JAIL.LIB_FILES:
        sys.modules.pop(f.stem, None)


@pytest.fixture(scope="module")
def pipe(tmp_path_factory):
    """A round pipe, 50 mm across outside, its wall 3 mm, 120 mm long; and a ball's shell, 40 mm out, 36 in."""
    at = tmp_path_factory.mktemp("part")
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    occ = gmsh.model.occ
    for name, out, hole in (("pipe", lambda: occ.addCylinder(0, 0, 0, 120, 0, 0, 25), lambda: occ.addCylinder(-1, 0, 0, 122, 0, 0, 22)),
                            ("ball", lambda: occ.addSphere(0, 0, 0, 40), lambda: occ.addSphere(0, 0, 0, 36))):
        gmsh.model.add(name)
        occ.cut([(3, out())], [(3, hole())])
        occ.synchronize()
        for kind in ("brep", "step"):
            gmsh.write(str(at / f"{name}.{kind}"))
        gmsh.option.setNumber("Mesh.MeshSizeMax", 2.0)
        gmsh.model.mesh.generate(2)
        gmsh.write(str(at / f"{name}.stl"))
        gmsh.model.remove()
    gmsh.finalize()
    return at


def round_(r, n=200, x=60.0):
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    return np.column_stack([np.full(n, x), r * np.cos(a), r * np.sin(a)])


@pytest.mark.parametrize("kind", ["brep", "step", "stl"])
def test_points_are_in_the_metal_and_the_middle_of_the_wall_is_found_from_anywhere_in_it(pipe, kind, Part):
    p = Part(str(pipe / f"pipe.{kind}"))
    assert p.inside(round_(23.5)).all() and not p.inside(round_(10.0)).any() and not p.inside(round_(30.0)).any()
    loose = 0.05 if kind == "stl" else 0.02
    for r in (25.0, 22.0, 23.0, 24.4):                    # on either skin, and off the middle in the metal
        mid, thick = p.wall(round_(r))
        assert np.abs(np.linalg.norm(mid[:, 1:], axis=1) - 23.5).max() < loose, r
        assert np.abs(thick - 3.0).max() < loose
    mid, thick = p.wall(round_(23.0), along=round_(1.0) * [0, 1, 1])
    assert np.abs(np.linalg.norm(mid[:, 1:], axis=1) - 23.5).max() < loose
    assert np.isnan(p.wall(round_(10.0))[1]).all()          # (no wall there: said, not guessed)


@pytest.mark.parametrize("kind", ["brep", "step", "stl"])
def test_at_the_walls_rim_the_middle_is_the_middle_of_both_sides(tmp_path, kind, Part):
    """On a rim the metal runs both ways along the direction asked: a script that closes a wall has points there, and half the wall put
    each of them a quarter of the wall off the middle. A point on the wall's own face still sees one side only."""
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("plate")
    gmsh.model.occ.addBox(-6, 0, 0, 2, 40, 30)
    gmsh.model.occ.synchronize()
    gmsh.model.mesh.generate(2)
    gmsh.write(str(tmp_path / f"plate.{kind}"))
    gmsh.finalize()
    p = Part(str(tmp_path / f"plate.{kind}"))
    rim = [[x, y, 13.5] for y in (0, 40) for x in (-5.0, -5.4, -4.3)] + [[-5, 20, 0], [-5, 20, 30]]
    face = [[-6, 20, 13.5], [-4, 7, 13.5], [-5, 20, 13.5], [-6, 0, 13.5], [-4, 40, 13.5]]
    for along in ([1, 0, 0], [-1, 0, 0]):
        mid, thick = p.wall(rim + face, along=along)
        assert np.abs(mid[:, 0] + 5.0).max() < 1e-3 and np.abs(thick - 2.0).max() < 1e-3
        assert np.abs(mid[:, 1:] - np.asarray(rim + face)[:, 1:]).max() < 1e-3


@pytest.mark.parametrize("kind", ["brep", "step", "stl"])
def test_the_nearest_place_on_the_part_is_never_past_a_faces_edge(pipe, kind, Part):
    p, loose = Part(str(pipe / f"pipe.{kind}")), 0.05 if kind == "stl" else 0.02
    at, far = p.on_part(np.concatenate([round_(27.0), round_(20.0), round_(27.0, x=125.0)]))
    assert np.abs(np.linalg.norm(at[:, 1:], axis=1) - np.repeat([25.0, 22.0, 25.0], 200)).max() < loose
    assert np.abs(at[400:, 0] - 120).max() < loose          # (past the pipe's end its round face goes on, the part does not)
    assert np.abs(far - np.repeat([2.0, 2.0, 29 ** 0.5], 200)).max() < loose


def test_the_size_of_the_files_own_unit_and_a_closed_shell(pipe, Part):
    p = Part(str(pipe / "ball.step"), to_mm=0.1)
    mid, thick = p.wall([[4.0, 0, 0], [0, 3.7, 0]])
    assert np.allclose(mid, [[3.8, 0, 0], [0, 3.8, 0]], atol=0.01) and np.allclose(thick, 0.4, atol=0.01)


def test_ten_thousand_points_take_seconds(pipe, Part):
    p = Part(str(pipe / "pipe.brep"))
    t0 = time.monotonic()
    p.wall(np.concatenate([round_(24.0, 1000, x) for x in np.linspace(5, 115, 10)]))
    assert time.monotonic() - t0 < 20


def test_a_script_draws_the_middle_of_a_wall_with_them_in_the_locked_box(pipe, tmp_path):
    if not JAIL.available()[0]:
        pytest.skip("this machine locks no script down")
    code = """
gmsh.option.setNumber("Mesh.MeshSizeMax", 4.0)
gmsh.model.mesh.generate(2)
outer = next(t for _d, t in gmsh.model.getEntities(2) if abs(gmsh.model.occ.getMass(2, t) - 2 * np.pi * 25 * 120) < 1)
tags, X, _p = gmsh.model.mesh.getNodes(2, outer, includeBoundary=True)
tri = gmsh.model.mesh.getElementsByType(2, outer)[1]
tags, first = np.unique(tags, return_index=True)
X = X.reshape(-1, 3)[first]
out = X * [0, 1, 1]
mid, thick = wall(X, along=out)
print("thickness", round(float(thick.min()), 3), round(float(thick.max()), 3), bool(inside(mid[abs(X[:, 0] - 60) < 59]).all()))
gmsh.model.mesh.clear()
s = gmsh.model.addDiscreteEntity(2)
gmsh.model.mesh.addNodes(2, s, list(range(1, len(tags) + 1)), mid.ravel().tolist())
gmsh.model.mesh.addElementsByType(s, 2, [], (np.searchsorted(tags, tri) + 1).tolist())
"""
    ran = JAIL.run_mesh(code, (pipe / "pipe.brep").read_bytes(), tmp_path / "mesh.npz", dim=2)
    assert ran.ok, ran.error
    _word, thin, thick, in_it = ran.printed.split()
    assert in_it == "True" and 2.95 < float(thin) <= float(thick) < 3.05, ran.printed
