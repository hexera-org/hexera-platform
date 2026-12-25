# Responsibility: test that gmsh's HXT filler puts no point on a flat skin it fills from, where cells far finer than the skin's triangles are asked - outside a wall, inside one, and with a size callback.
# Boundaries: each fill runs in a program of its own, because the fault this is about ends the whole program.
"""A turned box in a turned box, 4 mm triangles, cells of 0.7 to 1 mm asked between them. Four corners of a flat side make a
tetrahedron with no thickness; the point HXT put in its middle lay on the skin, rounding put it on the far side, and gmsh
ended the program: "Invalid volume tag 1 in mesh size calculation" (SIGABRT), or a broken cavity (SIGSEGV)."""
from __future__ import annotations

import json
import subprocess
import sys

import numpy as np
import pytest

FILL = '''
import json, sys
from pathlib import Path
import gmsh
import numpy as np
from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
from meshpipeline.engines.bodyfit import hexcore as HX
ws, way, size, threads, uneven = Path(sys.argv[1]), sys.argv[2], float(sys.argv[3]), int(sys.argv[4]), float(sys.argv[5])
turn, _r = np.linalg.qr(np.random.default_rng(int(sys.argv[6])).normal(size=(3, 3)))
turn[:, 0] *= np.sign(np.linalg.det(turn))


def box(n, h=4.0):
    """A box of n x n squares of `h` mm a side, turned and off the origin, facing out."""
    at, X, T = {}, [], []
    for a in range(3):
        for s in (0, n):
            for i in range(n):
                for j in range(n):
                    q = []
                    for u, v in ((0, 0), (1, 0), (1, 1), (0, 1))[::1 if s else -1]:
                        p = [0, 0, 0]
                        p[a], p[(a + 1) % 3], p[(a + 2) % 3] = s, i + u, j + v
                        if tuple(p) not in at:
                            at[tuple(p)] = len(X)
                            X.append(p)
                        q.append(at[tuple(p)])
                    T += [[q[0], q[1], q[2]], [q[0], q[2], q[3]]]
    return (np.array(X, float) - n / 2) * h @ turn.T + [310.0, -217.0, 93.0], np.array(T)


W, TW = box(16 if way == "coarse join" else 6)
J, TJ = box(8, 16.0) if way == "coarse join" else box(12)
J = J + np.random.default_rng(1).uniform(-uneven, uneven, J.shape)
rec = {}
gmsh.initialize(["-v", "1"], interruptible=False)
gmsh.model.add("fill")
gmsh.option.setNumber("General.NumThreads", threads)
if way in ("outside", "coarse join"):
    base = [(2, t) for t in BM.add_bodies(gmsh, W, TW)]
    from meshpipeline.engines.bodyfit.hexcore_band import close_on_join
    np.savez(ws / HX.JOIN_FILE, points=J, tris=TJ, cube_min_mm=4.0, band_max_mm=4.0)
    spec = {"wall_m": 0.004, "min_m": 0.004, "growth_rate": 0.2, "wall_name": "wall", "layers": 0, "first_m": 0.0002,
            "regions": [{"sphere": [0.31, -0.217, 0.093, 1.0], "m": size * 1e-3}] if way == "outside" else []}
    close_on_join(gmsh, ws, spec, "T", rec, base=base, inner=[t for _d, t in base], layer_vols=[])
else:
    from meshpipeline.engines.bodyfit import internal_mesh as IM
    from meshpipeline.engines.bodyfit import size_field as SZ
    if way == "callback":
        SZ.native = lambda *_a, **_k: None
    both = BM.add_bodies(gmsh, np.vstack([J, W]), np.vstack([TJ, TW + len(J)]))
    v = gmsh.model.geo.addVolume([gmsh.model.geo.addSurfaceLoop([s]) for s in both])
    gmsh.model.geo.synchronize()
    gmsh.model.addPhysicalGroup(3, [v], name="fluid")
    law = SZ.Law(lambda *_a: size, lambda X, within=0.0: np.full(len(X), size))
    IM._volume_options(gmsh, {"min_m": size * 1e-3, "max_m": 0.004}, ws, rec, law)
    gmsh.option.setNumber("Mesh.Algorithm3D", 10)
    gmsh.model.mesh.generate(3)
tags, xyz, _p = gmsh.model.mesh.getNodes()
X = np.zeros((int(tags.max()) + 1, 3))
X[tags.astype(int)] = xyz.reshape(-1, 3)
T = gmsh.model.mesh.getElementsByType(4)[1].astype(int).reshape(-1, 4)
a, b, c, d = (X[T[:, k]] for k in range(4))
six = np.abs(np.einsum("ij,ij->i", np.cross(b - a, c - a), d - a))
face = np.max([np.linalg.norm(np.cross(q - p, r - p), axis=1) for p, q, r in ((a, b, c), (a, b, d), (a, c, d), (b, c, d))], axis=0)
print("GOT", json.dumps({"cells": len(T), "volume": float(six.sum() / 6), "thinnest": float((six / face).min()),
                         "off": rec.get("fill_off_flat_skin")}))
'''


def _fill(tmp_path, way: str, size: float, *, threads: int = 1, uneven: float = 0.0, turn: int = 5) -> dict:
    p = subprocess.run([sys.executable, "-c", FILL, str(tmp_path), way, str(size), str(threads), str(uneven), str(turn)],
                       capture_output=True, text=True, timeout=600)
    assert p.returncode == 0, f"the fill ended the program (exit {p.returncode}): {(p.stdout + p.stderr)[-400:]}"
    return json.loads(p.stdout.split("GOT", 1)[1])


@pytest.mark.parametrize(("way", "size", "uneven"), [
    ("outside", 0.9, 0.0), ("outside", 0.9, 1e-5), ("inside", 1.0, 0.0), ("callback", 1.0, 0.0)])
def test_cells_far_finer_than_a_flat_skin_fill_it_and_none_is_flat(tmp_path, way, size, uneven):
    pytest.importorskip("gmsh")
    got = _fill(tmp_path, way, size, uneven=uneven)
    assert got["volume"] == pytest.approx(48.0 ** 3 - 24.0 ** 3, rel=1e-5)
    assert got["thinnest"] > (0.01 if uneven else 0.1) * size and got["cells"] > 50_000
    assert got["off"]["of"] == 2160 and got["off"]["triangles"] >= (432 if uneven else 2160)


def test_a_plain_plan_beside_a_flat_patch_of_coarse_cubes_is_filled(tmp_path):
    """No size asked by anyone: the band's cells are the wall's 4 mm, and the cubes' side of it is squares of 16 mm."""
    pytest.importorskip("gmsh")
    got = _fill(tmp_path, "coarse join", 4.0)
    assert got["volume"] == pytest.approx(128.0 ** 3 - 64.0 ** 3, rel=1e-9) and got["thinnest"] > 0.01 * 4.0


FAR = '''
import json
import gmsh
import numpy as np
from meshpipeline.engines.bodyfit import skin_side as SK
gmsh.initialize(["-v", "3"], interruptible=False)
gmsh.logger.start()
gmsh.model.occ.addBox(-120.0, -120.0, -120.0, 320.0, 270.0, 260.0)      # (a body of 40 mm in the air of three to four of it)
gmsh.model.occ.synchronize()
skin = np.array([[0, 0, 0], [40, 0, 0], [40, 30, 0], [0, 30, 0]], float)
far = gmsh.model.mesh.field.add("MathEval")
gmsh.model.mesh.field.setString(far, "F", "20")
rec = {}
gmsh.model.mesh.field.setAsBackgroundMesh(SK.keep_off(gmsh, far, skin, np.array([[0, 1, 2], [0, 2, 3]]), rec))
for name, size in (("Min", 5.0), ("Max", 20.0), ("ExtendFromBoundary", 0), ("FromCurvature", 0), ("FromPoints", 0)):
    gmsh.option.setNumber("Mesh.MeshSize" + name, size)
gmsh.model.mesh.generate(2)
print("GOT", json.dumps({"triangles": len(gmsh.model.mesh.getElementsByType(2)[0]), "off": rec["fill_off_flat_skin"]["triangles"],
                         "warned": sum("No scalar" in x for x in gmsh.logger.get())}))
'''


def test_the_far_field_keeps_the_size_the_fill_asks_there():
    """The sides of the air lie many bodies away from the skin. Read as "size 0" there, they were meshed at the smallest size there is,
    and a plain block's fill stood still at the second of them."""
    pytest.importorskip("gmsh")
    p = subprocess.run([sys.executable, "-c", FAR], capture_output=True, text=True, timeout=600)
    assert p.returncode == 0, (p.stdout + p.stderr)[-400:]
    got = json.loads(p.stdout.split("GOT", 1)[1])
    area = 2 * (320.0 * 270.0 + 320.0 * 260.0 + 270.0 * 260.0)
    assert got["off"] == 2 and got["warned"] == 0
    assert got["triangles"] == pytest.approx(area / (20.0 ** 2 * 3 ** 0.5 / 4), rel=0.3)


def test_no_other_field_can_say_a_size_of_zero():
    """gmsh reads 0 where a view has nothing, and drops it unless it is told to keep what is not above zero: only the field that says
    "no point here" may ask for that, and it covers the whole model."""
    from pathlib import Path

    import meshpipeline
    root = Path(meshpipeline.__file__).parent
    asks = [p.relative_to(root).as_posix() for p in root.rglob("*.py") if '"CropNegativeValues", 0' in p.read_text(encoding="utf-8")]
    assert asks == ["engines/bodyfit/skin_side.py"]


def test_only_triangles_that_share_a_plane_with_a_neighbour_are_kept_off():
    from meshpipeline.engines.bodyfit import skin_side as SK
    g = np.array([[0, 0, 0], [4, 0, 0], [4, 4, 0], [0, 4, 0], [8, 0, 1e-3], [8, 4, 1e-3]], float) + 100.0
    T = np.array([[0, 1, 2], [0, 2, 3], [1, 4, 5], [1, 5, 2]])
    assert SK.flat_patches(g, T).tolist() == [True] * 4
    bent = g + np.array([[0, 0, 0], [0, 0, 0], [0, 0, 1e-5], [0, 0, 0], [0, 0, 0], [0, 0, 0]])
    assert not SK.flat_patches(bent, T).any()
    assert not SK.flat_patches(g, T[:1]).any() and not SK.flat_patches(g, T[:0]).any()


def test_a_skin_with_no_flat_patch_keeps_the_fills_own_field():
    from meshpipeline.engines.bodyfit import skin_side as SK
    g = np.array([[0, 0, 0], [4, 0, 0], [4, 4, 0.1], [0, 4, 0]], float)
    rec: dict = {}
    assert SK.keep_off(None, 7, g, np.array([[0, 1, 2], [0, 2, 3]]), rec) == 7          # (gmsh is not even asked)
    assert rec["fill_off_flat_skin"] == {"triangles": 0, "of": 2}


def test_a_size_callback_passes_on_where_no_point_goes():
    from meshpipeline.engines.bodyfit import skin_side as SK
    law = SK.passed_on(lambda *_a: 2.5)
    assert law(3, 1, 0, 0, 0, 1e22) == 2.5 and law(3, 1, 0, 0, 0, SK.NO_POINT) == SK.NO_POINT
