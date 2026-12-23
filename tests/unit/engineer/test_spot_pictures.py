# Responsibility: Verify what Opus is shown and told of a fault where a build stopped: a picture as wide as the fault asks, every
#   triangle that reaches into it drawn however long it is, and the fault's size with what it was measured from, on every route.
# Boundaries: shapes made here; no mesher runs. The routes are those the registries name.
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts import stop_places as PLACES
from meshpipeline.engineer import pictures as PIC
from meshpipeline.engineer import spot_pictures as SP
from meshpipeline.engineer import spot_size as SZ
from meshpipeline.engineer.scene import Scene

HOLE = 0.7
LONG = 200.0


def pipe(*, inside: float | None = 20.0, outside: float = 25.0, sides: int = 24, hole: bool = True):
    """A pipe 200 mm long of strips as long as it is, with one 0.7 mm triangle in its bore (its fluid's wall, with no outside):
    (points, triangles, the middle of that triangle, its corners the last three points). `hole`: it is missing."""
    X: list[np.ndarray] = []
    T: list[list[int]] = []
    a = np.linspace(0, 2 * np.pi, sides, endpoint=False)

    def ring(r, x):
        X.extend(np.stack([np.full(sides, x), r * np.cos(a), r * np.sin(a)], axis=1))
        return list(range(len(X) - sides, len(X)))
    out = [ring(outside, x) for x in (0.0, LONG)]
    bore = [ring(inside, x) for x in (0.0, LONG)] if inside else None
    for k in range(sides):
        n = (k + 1) % sides
        T += [[out[0][k], out[1][k], out[1][n]], [out[0][k], out[1][n], out[0][n]]]
        if bore:
            T += [[bore[0][k], bore[1][n], bore[1][k]], [bore[0][k], bore[0][n], bore[1][n]]]
            for e, turn in ((0, 1), (1, -1)):
                T += [q[::turn] for q in ([out[e][k], out[e][n], bore[e][n]], [out[e][k], bore[e][n], bore[e][k]])]
        elif 0 < k < sides - 1:
            T += [[out[0][0], out[0][n], out[0][k]], [out[1][0], out[1][k], out[1][n]]]
    A, B, C = T.pop(T.index([bore[0][3], bore[1][4], bore[1][3]] if bore else [out[0][3], out[1][3], out[1][4]]))
    mid = (X[A] + X[B] + X[C]) / 3
    along = (X[B] - X[A]) / np.linalg.norm(X[B] - X[A])
    n = np.cross(X[B] - X[A], X[C] - X[A])
    side = np.cross(n / np.linalg.norm(n), along)
    first = len(X)
    for w in (np.radians(210), np.radians(330), np.radians(90)):
        X.append(mid + HOLE / 3 ** 0.5 * (np.cos(w) * along + np.sin(w) * side))
    p, q, r = first, first + 1, first + 2
    T += [[A, B, q], [A, q, p], [B, C, r], [B, r, q], [C, A, r], [A, p, r], *([] if hole else [[p, q, r]])]
    return np.array(X), np.array(T), mid


def sides(X) -> list[list[float]]:
    """The middles of the missing triangle's three sides: a step names the open edges by these."""
    return [((X[-3 + i] + X[-3 + (i + 1) % 3]) / 2).tolist() for i in range(3)]


def scene_of(folder: Path, X, T) -> Scene:
    folder.mkdir(parents=True, exist_ok=True)
    lo, hi = X.min(axis=0), X.max(axis=0)
    np.savez(folder / "scene.npz", X=X, T=T, F=np.ones(len(T), int), L=np.zeros((0, 3)), Lc=np.zeros(0, int))
    (folder / "scene.json").write_text(json.dumps({
        "faces": [{"id": "F1", "tag": 1, "parts": ["P1"]}], "edges": [], "parts": [{"id": "P1", "faces": ["F1"]}],
        "box_mm": [*lo.tolist(), *hi.tolist()], "diag_mm": float(np.linalg.norm(hi - lo))}))
    return Scene(folder / "scene.json")


def stl(path: Path, X, T) -> None:
    """In metres, as a case's surface is written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = ["solid s"]
    for t in X[T] * 1e-3:
        rows += ["facet normal 0 0 0", "outer loop", *("vertex " + " ".join(f"{v:.9g}" for v in p) for p in t), "endloop", "endfacet"]
    path.write_text("\n".join([*rows, "endsolid s", ""]))


def _canvas(scene, X, T, at, r):
    return PIC._closeup_canvas(scene, SP._Surface(X, T), list(at), radius_mm=r)


@pytest.mark.parametrize("inside", [None, 20.0], ids=["the fluid's wall", "the bore of the part"])
@pytest.mark.parametrize("r", [1.0, 25.0], ids=["close", "wide"])
def test_a_long_triangle_that_crosses_the_view_is_drawn(tmp_path, inside, r):
    X, T, at = pipe(inside=inside, hole=False)
    cv, info = _canvas(scene_of(tmp_path, X, T), X, T, at, r)
    h, w = cv.id.shape
    # the wall is sound: nothing white near the spot, and long triangles (their middles far outside the view) lie there
    round_it = np.isfinite(cv.z[h // 3:2 * h // 3, w // 3:2 * w // 3])
    assert round_it.all(), f"{(~round_it).mean():.0%} of the middle is empty on a sound wall"
    assert "every element" in info["drawn"]


def test_a_line_far_longer_than_the_picture_is_drawn_without_gaps(tmp_path):
    X, T, at = pipe(inside=None, hole=False)
    cv, _info = _canvas(scene_of(tmp_path, X, T), X, T, at, 1.0)
    cv.img[:] = 255
    a, b = at - [LONG, 0, 0], at + [LONG, 0, 0]
    cv.lines(a[None], b[None], np.array([0, 0, 0], np.uint8), 1, np.inf)
    s = cv.project(np.array([a, b]))
    axis = int(abs(s[1, 0] - s[0, 0]) < abs(s[1, 1] - s[0, 1]))
    dark = (cv.img[..., 0] == 0).any(axis=axis)
    ins = np.flatnonzero(dark)
    assert len(ins) > 400 and dark[ins[0]:ins[-1] + 1].all()


@pytest.mark.parametrize("inside", [None, 20.0], ids=["the fluid's wall", "the bore of the part"])
def test_a_small_hole_fills_a_visible_share_of_the_closer_picture(tmp_path, inside):
    X, T, at = pipe(inside=inside)
    scene = scene_of(tmp_path, X, T)
    on = sides(X)
    spot = {"places": [{"at_mm": on[0], "how_many": 3}], "faces": ["F1"], "all_mm": on}
    got = SZ.measure(tmp_path, spot, (X, T, "the triangles the mesher was given"))
    (row,) = got["places"]
    assert row["across_mm"] == pytest.approx(HOLE, rel=1e-3) and "3 open edges" in row["across_is"]
    pngs, said = SP.shots(scene, got, (X, T, "the triangles the mesher was given"), SZ.lines_of(tmp_path))
    # the whole part, wider, closer: the hole is a third of the closer one's height
    assert len(pngs) == 3 and said[1]["radius_mm"] > 3 * said[2]["radius_mm"] and "magenta" in said[2]["outlined"]
    cv, _ = _canvas(scene, X, T, on[0], said[2]["radius_mm"])
    full, _ = _canvas(scene, *pipe(inside=inside, hole=False)[:2], on[0], said[2]["radius_mm"])
    share = ((cv.z > full.z + 1e-6) & np.isfinite(full.z)).mean()
    assert share > 0.02, f"the hole is {share:.2%} of the picture"
    assert not any(w in json.dumps(said) for w in ("because", "caused", "due to", "leak", "seam"))


def test_of_many_places_told_as_a_few_rows_the_worst_are_drawn_as_wide_as_they_are(tmp_path):
    """23 Dec, a flow mesh with 1,496 places of every size: a row that stands for several says its size from least to most, and
    the stop had no picture at all."""
    X, T, _mid = pipe()
    scene = scene_of(tmp_path, X, T)
    places = [{"at_mm": [5.0 * k, 20.0, 0.5 * k], "how_many": 1 + k % 7, "across_mm": 0.2 + 0.05 * k, "faces": ["F1"]} for k in range(40)]
    rows, rest = PLACES.told(places)
    assert any(isinstance(r.get("across_mm"), str) for r in rows) and rest, "some rows stand for several places"
    pngs, said = SP.shots(scene, {"places": places}, (X, T, "the triangles the mesher was given"))
    own = {str(p["at_mm"]): p["across_mm"] for p in places}
    drawn = [s for s in said[1:] if s.get("fault_across_mm")]
    assert len(pngs) == len(said) > 2 and drawn and all(s["fault_across_mm"] == own[str(list(s["at_mm"]))] for s in drawn), said


def test_a_place_of_which_only_a_point_is_known_says_so(tmp_path):
    X, T, at = pipe(hole=False)
    got = SZ.measure(tmp_path, {"at_mm": [at.tolist()]}, (X, T, "x"))
    assert "across_mm" not in got["places"][0] and got["places"][0]["across_is"].startswith("not known")
    assert not (tmp_path / SZ.FAULT).exists()


def test_triangles_that_cross_are_measured_where_they_do(tmp_path):
    X, T, at = pipe(inside=None, hole=False)
    spear = np.array([at + [0, 0, -1], at + [0.5, 0, 1], at + [-0.5, 0.2, 1]])
    got = SZ.measure(tmp_path, {"at_mm": [at.tolist()]}, (np.vstack([X, spear]), np.vstack([T, [[len(X), len(X) + 1, len(X) + 2]]]), "x"))
    row = got["places"][0]
    assert row["across_is"].endswith("line along which two triangles pass through each other") or "lines along which" in row["across_is"]
    # (as wide as the two pass through each other, not as long as the pipe's own triangle)
    assert 0.1 < row["across_mm"] < 2.5


def test_the_rim_of_a_surface_that_is_open_on_purpose_is_no_fault(tmp_path):
    X, T, _at = pipe(inside=None, hole=False)
    side = T[np.ptp(X[T][..., 0], axis=1) > 0]                                                    # (its two ends taken off)
    assert len(SZ.open_rims(X, side)) == 2
    got = SZ.measure(tmp_path, {"at_mm": [X[side[5]].mean(axis=0).tolist()]}, (X, side, "x"))
    assert "across_mm" not in got["places"][0]


# ------------------------------------------------------------------------------------------------- a finished volume mesh
def grid(case: Path, n=(10, 6, 6), size=2.0, moved=True) -> tuple[np.ndarray, np.ndarray, list[list[float]]]:
    """A block of hexahedra as a polyMesh, one inner node pushed through its neighbours: (wall points, wall triangles in mm, the
    middles of the four faces that are wrong there, metres)."""
    nx, ny, nz = n
    P = np.array([[i, j, k] for k in range(nz + 1) for j in range(ny + 1) for i in range(nx + 1)], float) * size

    def at(i, j, k):
        return k * (ny + 1) * (nx + 1) + j * (nx + 1) + i

    def cell(i, j, k):
        return k * ny * nx + j * nx + i
    if moved:
        P[at(5, 1, 3)] += [1.6 * size, 0, 0]
    inner, outer = [], []
    for i in range(nx + 1):
        for j in range(ny):
            for k in range(nz):
                f = [at(i, j, k), at(i, j + 1, k), at(i, j + 1, k + 1), at(i, j, k + 1)]
                inner.append((cell(i - 1, j, k), cell(i, j, k), f)) if 0 < i < nx else outer.append((cell(0 if i == 0 else nx - 1, j, k), f[::-1] if i == 0 else f))
    for i in range(nx):
        for j in range(ny + 1):
            for k in range(nz):
                f = [at(i, j, k), at(i, j, k + 1), at(i + 1, j, k + 1), at(i + 1, j, k)]
                inner.append((cell(i, j - 1, k), cell(i, j, k), f)) if 0 < j < ny else outer.append((cell(i, 0 if j == 0 else ny - 1, k), f[::-1] if j == 0 else f))
    for i in range(nx):
        for j in range(ny):
            for k in range(nz + 1):
                f = [at(i, j, k), at(i + 1, j, k), at(i + 1, j + 1, k), at(i, j + 1, k)]
                inner.append((cell(i, j, k - 1), cell(i, j, k), f)) if 0 < k < nz else outer.append((cell(i, j, 0 if k == 0 else nz - 1), f[::-1] if k == 0 else f))
    inner.sort(key=lambda x: (x[0], x[1]))
    outer.sort(key=lambda x: x[0])
    faces = [f for _o, _n, f in inner] + [f for _o, f in outer]
    pm = case / "constant" / "polyMesh"
    pm.mkdir(parents=True, exist_ok=True)

    def write(name, cls, rows):
        (pm / name).write_text(f"FoamFile\n{{\n version 2.0;\n format ascii;\n class {cls};\n object {name};\n}}\n{len(rows)}\n(\n" + "\n".join(rows) + "\n)\n")
    write("points", "vectorField", ["(" + " ".join(f"{v * 1e-3:.9g}" for v in p) + ")" for p in P])
    write("faces", "faceList", [f"4({' '.join(map(str, f))})" for f in faces])
    write("owner", "labelList", [str(r[0]) for r in (*inner, *outer)])
    write("neighbour", "labelList", [str(r[1]) for r in inner])
    (pm / "boundary").write_text("FoamFile\n{\n version 2.0;\n format ascii;\n class polyBoundaryMesh;\n object boundary;\n}\n1\n(\nwall\n{\n type wall;\n"
                                 f" nFaces {len(outer)};\n startFace {len(inner)};\n}}\n)\n")
    W = np.array([f for _o, f in outer])
    bad = [f for f in faces if f[0:4].count(at(5, 1, 3)) and np.ptp(P[f, 0]) > 1.1 * size][:4]
    return P, np.concatenate([W[:, :3], W[:, [0, 2, 3]]]), [(P[f].mean(axis=0) * 1e-3).round(6).tolist() for f in bad]


def finished_stop(folder: Path) -> tuple[dict, list]:
    X, T, bad = grid(folder / "case")
    np.savez(folder / "mesh_facts.npz", MX=X, MT=T, MF=np.ones(len(T), int), ME=np.tile(np.arange(len(T) // 2), 2))
    at = [[v * 1e3 for v in p] for p in bad]
    spot = {"kind": "layered", "finished_mesh_kept": True, "faces": ["F1"], "wall_cell_there_mm": 2.0, "all_mm": at,
            "places": [{"at_mm": at[0], "how_many": len(at)}]}
    return spot, at


def test_bad_cells_of_a_finished_mesh_are_measured_and_drawn(tmp_path):
    spot, at = finished_stop(tmp_path)
    surface = SP.surface_of(tmp_path, spot)
    assert surface[2] == "the wall of the finished mesh"
    got = SZ.measure(tmp_path, spot, surface, finished=SP.finished(tmp_path, spot))
    (row,) = got["places"]
    assert row["across_is"].endswith(f"{len(at)} {SZ.NAMED}") and 2.0 < row["across_mm"] < 8.0
    pngs, said = SP.pictures(tmp_path, scene_of(tmp_path / "scene", *surface[:2]), got)
    assert len(pngs) >= 2 and SZ.NAMED in said[-1]["outlined"] and said[-1]["shows"] == "the wall of the finished mesh"


def test_a_quadrilateral_is_drawn_without_the_line_it_is_split_along(tmp_path):
    X, T, _bad = grid(tmp_path / "case", moved=False)
    of = np.tile(np.arange(len(T) // 2), 2)
    inside = PIC._inside(T, of)
    side = np.linalg.norm(X[T] - X[np.roll(T, -1, axis=1)], axis=2)
    assert (inside == (side > 2.5)).all() and inside.sum() == len(T)                  # (each square of 2 mm is split along 2.83)
    assert np.allclose(PIC._element_sizes(X, T, of, inside), 2.0) and PIC._element_sizes(X, T, None, PIC._inside(T, None)).max() > 2.2
    # the same twice over, as a sheet's elements are on both its CAD faces; and a six-sided face fanned from one corner
    twice = PIC._inside(np.vstack([T, T]), np.concatenate([of, of]))
    assert (twice == np.vstack([inside, inside])).all()
    fan = np.array([[0, k, k + 1] for k in range(1, 5)])
    assert PIC._inside(fan, np.zeros(4, int)).sum() == 6
    scene = scene_of(tmp_path / "scene", X, T)
    # (3 by 3 squares seen from in front: the drawn lines are the squares' own)
    dark = {}
    for name, k in (("quads", of), ("triangles", None)):
        cv, info = PIC._closeup_canvas(scene, SP._Surface(X, T, k), [10.0, 0.0, 6.0], radius_mm=3.0, mark=False)
        dark[name] = (cv.img.sum(axis=2) < 250).mean()
        assert ("2 mm" in info["colour_scale"]) == (name == "quads")
    assert dark["quads"] < 0.75 * dark["triangles"], dark
    # and where the picture's edge runs between the two halves of a square, wherever it runs
    for at in ([9.3, 0.0, 5.1], [10.6, 0.0, 6.7], [11.9, 0.0, 4.4]):
        for r in (0.6, 1.7, 2.9):
            _cv, info = PIC._closeup_canvas(scene, SP._Surface(X, T, of), at, radius_mm=r, mark=False)
            assert "2 mm" in info["colour_scale"] and "2.28" not in info["colour_scale"], (at, r, info["colour_scale"])


# ------------------------------------------------------------------------------------------------- every route
def _routes() -> dict[str, type]:
    """Every route a build can stop on, from the registries."""
    from meshpipeline.engineer.routes import PASSAGE_ROUTES, foam_cfd, gmsh_fea, hexcore, hexcore_internal
    return {**{f"{e} outside": c for e, c in foam_cfd.ROUTES.items()}, **{f"{e} inside": c for e, c in foam_cfd.INSIDE_ROUTES.items()},
            **{e: load() for e, load in PASSAGE_ROUTES.items()},
            "hex core outside": hexcore.HexCore, "hex core inside": hexcore_internal.HexCoreInternal, "FEA solid": gmsh_fea.GmshFea}


@pytest.mark.parametrize("name", sorted(_routes()))
def test_the_size_of_the_fault_is_in_the_stop_and_in_its_pictures_on_every_route(tmp_path, name):
    """One missing triangle, on the surface each route's step had: the stop Opus reads says how big it is and from what."""
    from meshpipeline.engineer.routes.base import BuildResult
    from meshpipeline.engineer.session import EngineerSession
    from meshpipeline.engines.bodyfit import spot_fill as SF
    route = _routes()[name]
    X, T, _at = pipe(inside=None)
    scene = scene_of(tmp_path / "scene", X, T)
    out = tmp_path / "builds" / "b1"
    (out / "case").mkdir(parents=True)
    kind = "start"
    if name.startswith("hex core"):
        kind = "fill"
        np.savez(out / "case" / SF.FILL_SURFACE, X=X, T=T)
    elif name == "FEA solid":
        np.savez(out / "spot_surface.npz", node_tags=np.arange(1, len(X) + 1), xyz=X.ravel(), conn=T.ravel() + 1, blocks=[[0, 2, 0, T.size]])
    else:
        stl(out / "case" / "input.stl", X, T)
    FX.write(out, {"why": "the surface is not closed", "kind": kind, "count": 3, "faces": ["F1"], "parts": ["P1"], "at_mm": sides(X)[:1], "all_mm": sides(X),
                   "places": [{"at_mm": sides(X)[0], "how_many": 3}], "wall_cell_mm": 4.0})
    s = EngineerSession.__new__(EngineerSession)
    s.dir, s.t, s.scene = tmp_path, {"warnings": []}, scene
    s.s = {"engine": "x", "builds": {"b1": {"ok": False, "controls": []}}, "controls": [], "looks": {}, "turns": []}
    bare = route.__new__(route)
    s.routes = {"x": SimpleNamespace(fixer=route.fixer, fixer_of=lambda stop: getattr(route, "fixer_of", lambda _s, _r: route.fixer)(bare, stop))}
    s._reaches_opus(s.routes["x"], "b1", BuildResult(build_id="b1", ok=False, seconds=0.0, engine="x", error="it stopped"), [])
    told = s._stop_told("b1")
    (row,) = told["places"]
    assert row["across_mm"] == pytest.approx(HOLE, rel=0.02) and "3 open edges" in row["across_is"], (name, row)
    pics: list[str] = []
    said = s._spot_pictures("b1", pics)
    assert len(pics) == 3 and said[-1]["fault_across_mm"] == row["across_mm"], name
