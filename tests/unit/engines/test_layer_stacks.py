# Responsibility: a cell that was a wall layer before a finished flow mesh was changed at a place, and stands on the same
#   corners after it, is told as one (engines/layer_stacks), whichever way the change was made; one made new is counted as on any mesh.
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("gmsh")

from tests.unit.engines.test_local_rework import _hex_grid  # noqa: E402
from tests.unit.engines.test_spot_rework import _checkmesh  # noqa: E402

from meshpipeline.engines import cfd_cell_measures as CM  # noqa: E402
from meshpipeline.engines import layer_census as LC  # noqa: E402
from meshpipeline.engines import layer_stacks as LS  # noqa: E402
from meshpipeline.engines.bodyfit import local_rework as LR  # noqa: E402
from meshpipeline.engines.bodyfit import spot_rework as SR  # noqa: E402
from meshpipeline.engines.bodyfit.foam_exec import check_mesh  # noqa: E402,F401
from meshpipeline.engines.foam_write import write_points  # noqa: E402
from meshpipeline.sandbox import picture_jail  # noqa: E402

pytestmark = pytest.mark.skipif(not picture_jail.available()[0], reason="this machine cannot lock a script down")

LEVELS = [0.0, 1.0, 2.25, 3.8125]                       # three layers, each 1.25 times the one below, then the fill
DENTS = [(50.0, 50.0), (150.0, 150.0)]                  # the wall and the layers on it, 0.6 mm out of its plane there
FLAT = "NODES[(NODES[:, 2] < -0.1) & (np.abs(NODES[:, 0] - {x}) < 20), 2] = 0.0"
ONE_LESS = """
mid = np.array([NODES[np.unique(np.concatenate(c))].mean(axis=0) for c in CELLS])
two = [k for k in range(len(CELLS)) if abs(mid[k][0] - 105) < 1 and abs(mid[k][1] - 105) < 1 and 1 < mid[k][2] < 3.8]
faces = [f for k in two for f in CELLS[k]]
sets = [tuple(sorted(int(i) for i in f)) for f in faces]
GONE, NEW = two, [[f for f, s in zip(faces, sets) if sets.count(s) == 1]]
"""


def _ask(code: str, x: float, y: float) -> dict:
    return {"id": f"c{int(x)}", "tool": "script", "where": {"point": [x, y, 2.0], "radius_mm": 14.0}, "args": {"code": code}}


def _changed(case: Path, monkeypatch, asks: list[dict], whole: bool = False) -> Path:
    from meshpipeline.engines.bodyfit import foam_exec
    _checkmesh(monkeypatch)
    if not case.exists():
        _hex_grid(case, n=22)
        (case / "system").mkdir()
        P = CM.read(case)["points"] * 1e3
        P[:, 2] = np.interp(P[:, 2], np.arange(23) * 10.0, [*LEVELS, *np.linspace(10.0, 220.0, 19)])
        for x, y in DENTS:
            P[(np.abs(P[:, 0] - x) < 1) & (np.abs(P[:, 1] - y) < 1) & (P[:, 2] < 4), 2] -= 0.6
        P[:, :2] += 0.0123456789                        # (a mesh whose points are written round is read with that much slack)
        write_points(case / "constant" / "polyMesh", P * 1e-3)
        CM.let_go()
    (case / LR.REWORK_FILE).write_text(json.dumps({"base": "b1", "reworks": asks, "limit_deg": 65}))
    (case / "mesh_quality.json").write_text(json.dumps({**foam_exec.check_mesh(case), "layers_requested": 3}))
    with monkeypatch.context() as mp:
        if whole:
            mp.setattr(SR, "on_spot", lambda *_a, **_k: None)
        if asks:
            LR.run_reworks(case, bashrc="/none")
    CM.let_go()
    if asks:
        rows = json.loads((case / LR.RESULTS_FILE).read_text())["rows"]
        assert all(r["done"] for r in rows), rows
    return case


def _told(case: Path) -> dict[tuple[int, int], tuple[int, float]]:
    """Each wall face's middle (mm): its layers, and their height together."""
    per: dict = {}
    got, why = LC.census(case / "constant" / "polyMesh", 3, ["wall"], per_face=per)
    assert got, why
    m, p = CM.read(case), per["wall"]
    at = [m["points"][m["verts"][s:s + 4]].mean(axis=0) * 1e3 for s in m["start"][p["ids"]]]
    return {(round(x), round(y)): (int(n), float(h) * 1e3) for (x, y, _z), n, h in zip(at, p["count"], p["stack"], strict=True)}


ROUND = [(45, 45), (45, 55), (55, 45), (55, 55)]


@pytest.mark.parametrize("whole", [False, True])
def test_the_layers_on_a_wall_put_back_are_told_as_they_stand(tmp_path, monkeypatch, whole):
    """22 Dec: three layers on every face, told "only 1 or 2 layers"."""
    case = _changed(tmp_path / "a", monkeypatch, [])
    assert {n for n, _h in _told(case).values()} == {3}, "the mesh with its dents"
    _changed(case, monkeypatch, [_ask(FLAT.format(x=50), 50.0, 50.0)], whole)
    now = _told(case)
    assert {n for n, _h in now.values()} == {3}
    assert all(now[f][1] == pytest.approx(3.8125 - 0.15, abs=1e-6) for f in ROUND), "the height is the changed mesh's"
    (case / LS.FILE).unlink()
    assert all(_told(case)[f][0] < 3 for f in ROUND), "by the growth alone they do not go on"


def test_what_is_known_goes_on_through_the_next_change_and_the_next_build(tmp_path, monkeypatch):
    first, second = (_ask(FLAT.format(x=x), x, y) for x, y in DENTS)
    row = _changed(tmp_path / "row", monkeypatch, [first, second])
    one = _changed(tmp_path / "one", monkeypatch, [first])
    shutil.copytree(one, tmp_path / "two")
    two = _changed(tmp_path / "two", monkeypatch, [second])
    assert _told(row) == _told(two) and {n for n, _h in _told(two).values()} == {3}


@pytest.mark.parametrize("whole", [False, True])
def test_a_layer_a_change_took_away_is_still_told(tmp_path, monkeypatch, whole):
    case = _changed(tmp_path / "a", monkeypatch, [_ask(ONE_LESS, 105.0, 105.0)], whole)
    now = _told(case)
    assert now.pop((105, 105)) == (1, pytest.approx(1.0))
    assert {n for n, _h in now.values()} == {3}


def test_a_record_of_another_mesh_says_nothing(tmp_path, monkeypatch):
    case = _changed(tmp_path / "a", monkeypatch, [_ask(ONE_LESS, 105.0, 105.0)])
    plain = _changed(tmp_path / "b", monkeypatch, [])
    was = _told(plain)
    assert not (plain / LS.FILE).exists(), "a mesh nobody changed has none"
    shutil.copy2(case / LS.FILE, plain / LS.FILE)
    CM.let_go()
    assert _told(plain) == was
    m = CM.read(plain)
    assert LS.known(plain / "constant" / "polyMesh", m["owner"], m["n_cells"], np.arange(5)) is None


def test_points_moved_and_nothing_else_leave_every_cell_itself(tmp_path, monkeypatch):
    case = _changed(tmp_path / "a", monkeypatch, [])
    pm = case / "constant" / "polyMesh"
    was = LS.before(pm, 3)
    P = CM.read(case)["points"].copy()
    P[np.abs(P[:, 2] + 0.6e-3) < 1e-9, 2] = 0.0
    write_points(pm, P)
    CM.let_go()
    now = LS.after(was, pm, None, None)
    assert np.array_equal(now["stacks"], was["stacks"]) and was["stacks"].shape == (22 * 22, 3)
    assert _told(case)[(45, 45)][0] < 3
    LS.keep(case, now)
    assert {n for n, _h in _told(case).values()} == {3}


def test_no_layers_asked_leaves_nothing_to_know(tmp_path, monkeypatch):
    case = _changed(tmp_path / "a", monkeypatch, [])
    assert LS.before(case / "constant" / "polyMesh", 0) is None
