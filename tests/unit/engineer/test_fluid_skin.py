# Responsibility: Verify that the surface a flow mesher is handed is measured before the mesher starts, on every flow route there is:
#   a hole a cell goes through stops the build with its place and size, a sound surface never does.
# Boundaries: the surfaces are made here; the routes' own code runs up to the mesher, which answers at hexcore.run_case.
from __future__ import annotations

import inspect
import json
from pathlib import Path

import numpy as np
import pytest
from tests.engine_workspaces import with_flow_set
from tests.unit.engineer.flow_routes import flow_routes
from tests.unit.engineer.test_any_failure import Mesher, Opus, _children, _route, _went_on, cads  # noqa: F401
from tests.unit.engineer.test_surface_fix import _box

from meshpipeline.cad.stl_io import write_stl_solids
from meshpipeline.engineer import fluid_skin as SK
from meshpipeline.engineer import surface_fix as SF

R, L, OUTER, AROUND, ALONG = 5.0, 60.0, 8.0, 48, 60
AT = np.array([0.0, R, 30.0])


def _tube(r: float) -> np.ndarray:
    w = np.arange(AROUND) * 2 * np.pi / AROUND
    ring = np.stack([r * np.cos(w), r * np.sin(w)], axis=1)
    P = np.concatenate([np.column_stack([ring, np.full(AROUND, z)]) for z in np.linspace(0, L, ALONG + 1)])
    i = np.arange(AROUND * ALONG)
    j = i // AROUND * AROUND + (i + 1) % AROUND
    return P[np.concatenate([np.stack([i, j, i + AROUND], 1), np.stack([j, j + AROUND, i + AROUND], 1)])]


def _pipe(hole: float = 0.0) -> dict[str, np.ndarray]:
    """A pipe as it is staged: the metal's whole skin (bore, outside, both ends) is the wall, a lid closes each opening."""
    bore, out = _tube(R)[:, ::-1], _tube(OUTER)
    ends, lids = [], []
    for z in (0.0, L):
        a, b = (t[(t[:, :, 2] == z).sum(axis=1) == 2] for t in (_tube(R), _tube(OUTER)))
        for ta, tb in zip(a, b, strict=True):
            (p, q), (s, t) = (x[x[:, 2] == z] for x in (ta, tb))
            ends += [[p, q, s], [q, t, s]] if np.linalg.norm(q - t) < np.linalg.norm(q - s) else [[p, q, t], [q, s, t]]
            lids.append((z, [[0.0, 0.0, z], p, q]))
    bore = bore[np.linalg.norm(bore.mean(axis=1) - AT, axis=1) >= hole / 2]
    return {"wall": np.concatenate([bore, out, np.array(ends)]), "inlet": np.array([t for z, t in lids if z == 0]),
            "outlet": np.array([t for z, t in lids if z == L])}


def _skin(parts: dict[str, np.ndarray]) -> SF.Skin:
    return SF.skin_of({n: C * 1e-3 for n, C in parts.items()})


MIDDLE = np.array([0.0, 0.0, 30.0])


def test_a_sound_pipe_has_no_fault_and_its_fluid_a_volume():
    got = SK.measure(_skin(_pipe()), MIDDLE, "wall", 1.0)
    assert not got["faults"] and not got["leaks"], got
    polygon = 0.5 * AROUND * R**2 * np.sin(2 * np.pi / AROUND) * L
    assert got["fluid_mm3"] == pytest.approx(polygon, rel=1e-6)


@pytest.mark.parametrize("cell,through", [(1.0, True), (12.0, False)])
def test_a_hole_is_told_with_its_place_and_size_and_whether_a_cell_goes_through(cell, through):
    got = SK.measure(_skin(_pipe(hole=6.0)), MIDDLE, "wall", cell)
    (hole,) = got["faults"]
    assert np.linalg.norm(np.array(hole["at_mm"]) - AT) < 1.0 and hole["patches"] == ["wall"]
    assert 5.0 < min(hole["size_mm"]) <= max(hole["size_mm"]) < 8.0
    assert hole["goes_through"] is through


def test_lids_that_only_lie_on_the_wall_let_no_cell_through():
    parts = _pipe()
    turn = np.array([[np.cos(a := np.pi / AROUND), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
    for n in ("inlet", "outlet"):       # (a lid whose rim has its nodes between the wall's)
        parts[n] = parts[n] @ turn.T
    got = SK.measure(_skin(parts), MIDDLE, "wall", 1.0)
    assert got["faults"] and not any(r.get("goes_through") for r in got["faults"]), got["faults"]


def test_bodies_that_run_through_each_other_are_told_not_a_fault():
    # (their edges cross each other's exactly too, as two bodies an exporter tessellates the same way do)
    got = SK.measure(_skin({"wall": np.concatenate([_box() * 10.0, _box() * 10.0 + [5.0, 3.0, 2.0]])}), None, "wall", 1.0)
    assert not got["faults"] and {r["what"] for r in got["as_drawn"]} == {"bodies that run through each other"}, got


def _handed(tmp_path: Path, parts: dict[str, np.ndarray], **more):
    """What `before` says of these triangles, its notes and rows, and the stop it wrote."""
    f = tmp_path / "s.stl"
    write_stl_solids(f, {n: [tuple(map(tuple, t)) for t in C * 1e-3] for n, C in parts.items()})
    C = parts["wall"]
    (tmp_path / "scene").mkdir(exist_ok=True)
    X = C.reshape(-1, 3)
    np.savez(tmp_path / "scene" / "scene.npz", X=X, T=np.arange(len(X)).reshape(-1, 3), F=np.zeros(len(C), int),
             part=np.zeros(len(C), int))
    (tmp_path / "scene" / "scene.json").write_text(json.dumps({"faces": [{"id": "F0", "parts": ["P1"]}]}))
    applied, notes = [], []
    args = {"cell_mm": 1.0, "controls": [], "uploaded": False, "fills": False, **more}
    why = SK.before(tmp_path, ({"": f}, "wall", MIDDLE.tolist()), tmp_path / "scene", applied=applied, notes=notes, **args)
    spot = tmp_path / "spot.json"
    return why, notes, applied, json.loads(spot.read_text()) if spot.exists() else None


def test_a_hole_stops_the_build_with_its_place_and_no_advice(tmp_path):
    why, _notes, _rows, spot = _handed(tmp_path, _pipe(hole=6.0))
    assert why.startswith(SK.SAID) and spot["kind"] == SK.KIND and spot["count"] == 1
    assert np.linalg.norm(np.array(spot["at_mm"][0]) - AT) < 1.0 and spot["places"][0]["cad_faces"]


def test_what_opus_chose_to_mesh_as_it_is_goes_on_and_is_told(tmp_path):
    from meshpipeline.contracts import fix_spot as FX
    from meshpipeline.engineer import foam_spot as FS
    fix = {"id": "X1", "op": FX.OP, "how": FS.SURFACE_AS_IS}
    why, notes, rows, spot = _handed(tmp_path, _pipe(hole=6.0), controls=[fix])
    assert not why and spot is None and rows[0]["done"] and "Opus's choice" in notes[-1]


def test_a_file_of_the_user_that_is_open_is_told_not_stopped(tmp_path):
    why, notes, _rows, spot = _handed(tmp_path, _pipe(hole=6.0), uploaded=True)
    assert not why and spot is None and "the uploaded file has the same" in notes[-1]


@pytest.mark.parametrize("cell", [12.0, None])
@pytest.mark.parametrize("fills", [False, True])
def test_a_fold_is_told_and_stops_only_a_mesher_that_fills_the_surface(tmp_path, cell, fills):
    parts = _pipe()
    C = parts["wall"]
    at = C[np.linalg.norm(C.mean(axis=1) - AT, axis=1).argmin()][0].copy()
    C[(np.abs(C - at) < 1e-9).all(axis=2)] = at + [0.0, 0.0, 2.6]        # (a node pushed along the wall, over its neighbours)
    why, notes, _rows, spot = _handed(tmp_path, parts, cell_mm=cell, fills=fills)
    assert bool(why) is fills and (spot is not None) is fills, (why, notes)
    assert fills or notes[-1].startswith(SK.SAID)


# ------------------------------------------------------------------------------------------------- every flow route
READS_TRIANGLES = {n: c for n, c in flow_routes().items() if hasattr(c, "surface_stop")}


def test_every_flow_mesher_has_its_surface_checked_before_it_starts():
    from meshpipeline.engines.bodyfit import bodyfit_mesh
    for name, cls in flow_routes().items():
        if name in READS_TRIANGLES:
            source = "".join(inspect.getsource(c.__dict__[f]) for c in cls.__mro__ for f in ("build", "_build_once") if f in c.__dict__)
            assert 0 < source.index("self.surface_stop(") < source.index("run_case(case"), name
        else:       # (the hex core makes its wall from the CAD itself and checks that one)
            assert cls.name == "bodyfit" and callable(bodyfit_mesh._checked_wall), f"{name}: nothing checks its surface"


def _hole_in_what_it_is_handed(monkeypatch, at, across):
    """The surface of the next build loses its triangles round this point (mm)."""
    real, left = SK.from_files, [1]

    def read(files):
        s = real(files)
        if not left:
            return s
        left.pop()
        keep = np.linalg.norm(s.P[s.T].mean(axis=1) - at, axis=1) > across / 2
        assert (~keep).any()
        return SF.Skin(s.P, s.T[keep], s.L[keep], s.names)
    monkeypatch.setattr(SK, "from_files", read)


@pytest.mark.parametrize("damaged", [False, True], ids=["sound", "damaged"])
@pytest.mark.parametrize("name", [n for n, c in READS_TRIANGLES.items() if getattr(c, "flow", "") in ("external", "internal")
                                  and not hasattr(c, "staged_record")])
def test_on_the_routes_own_code(cads, tmp_path, monkeypatch, name, damaged):  # noqa: F811
    cls = READS_TRIANGLES[name]
    inside = cls.flow == "internal"
    mesher = Mesher(monkeypatch, None)
    o = Opus(cls.name, _route(cls.name, inside, cads), tmp_path)
    assert type(o.route) is cls
    size = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 1.0}]
    o.s.s["controls"] = size if inside else with_flow_set(size)
    if damaged:
        _hole_in_what_it_is_handed(monkeypatch, np.array([0.0, 5.0, 30.0] if inside else [10.0, 10.0, 10.0]), 24.0)
    o.build("b1")
    found = json.loads((tmp_path / "builds" / "b1" / SK.FILE).read_text())
    assert bool(mesher.handed) is not damaged, o.s.s["builds"]["b1"]["error"]
    if damaged:
        got = o.stop("b1")
        assert got["kind"] == SK.KIND and got["places"] and "as_is" in got["ways"], got
        # (its script is handed the triangles there, and the mesher what it made of them)
        _went_on(o, mesher)
    else:
        assert not found["faults"], found
        assert not inside or found["fluid_mm3"] == pytest.approx(np.pi * 25 * 60, rel=0.05)
