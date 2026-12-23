# Responsibility: Opus's own script at a spot of a finished flow mesh (engines/bodyfit/spot_script): its cells go into the
#   mesh on disk by the same way as every rework, the rest of the mesh stays bit for bit, and what does not fit is told.
from __future__ import annotations

import json
import shutil

import numpy as np
import pytest

pytest.importorskip("gmsh")

from tests.unit.engines.test_spot_rework import _case, _checkmesh, _same, _ways  # noqa: E402

from meshpipeline.engines import cfd_cell_measures as CM  # noqa: E402
from meshpipeline.engines.bodyfit import local_rework as LR  # noqa: E402
from meshpipeline.engines.bodyfit import spot_rework as SR  # noqa: E402
from meshpipeline.engines.bodyfit import spot_script as SS  # noqa: E402
from meshpipeline.sandbox import picture_jail  # noqa: E402

pytestmark = pytest.mark.skipif(not picture_jail.available()[0], reason="this machine cannot lock a script down")

FILL = """
faces = around(SPOT["cells"])
more, tets = fill(faces)
NODES, GONE, NEW = np.vstack([NODES, more]), SPOT["cells"], tets
print(len(SPOT["cells"]), "cells out,", len(tets), "in")
"""
STAR = """
P = [tuple(p) for p in SPOT["at_mm"]]
for p in P:
    mid = np.array([NODES[np.unique(np.concatenate(c))].mean(axis=0) for c in CELLS])
    k = int(np.argmin(np.linalg.norm(mid - p, axis=1)))
    top = len(NODES)
    NODES = np.vstack([NODES, mid[k] + [0.5, 0, 0]])
    GONE.append(k)
    NEW += [[f] + [[f[i - 1], f[i], top] for i in range(len(f))] for f in CELLS[k]]
"""


def ask(code: str, *at: tuple[float, float, float], r: float = 8.0) -> dict:
    return {"id": "c9", "tool": "script", "where": {"places": [{"point": list(p), "radius_mm": r} for p in at]}, "args": {"code": code}}


def rows(case) -> list[dict]:
    return json.loads((case / LR.RESULTS_FILE).read_text())["rows"]


@pytest.mark.parametrize(("code", "at"), [(FILL, [(45, 45, 45)]), (FILL, [(45, 45, 5)]), (STAR, [(45, 45, 45), (165, 165, 5)])])
def test_the_scripts_cells_go_into_the_mesh_and_every_other_cell_stays(tmp_path, monkeypatch, code, at):
    a, b, asked = _ways(tmp_path, monkeypatch, [ask(code, *at)])
    m = _same(a, b)
    assert asked and max(asked) < 0.5 * m["n_cells"], "checkMesh read the cells round the places alone"
    row = rows(a)[0]
    assert row["done"], row["note"]
    new = np.load(a / LR.MADE_FILE)
    assert (new > 0).sum() == m["n_cells"] - 22 ** 3 + row["record"]["area"]["cells_redone"]
    vol, _c = CM.volumes_and_centres(m)
    assert vol.sum() == pytest.approx((0.22) ** 3) and vol.min() > 0
    assert len(at) == 1 or row["record"]["area"]["cells_redone"] == 2, "two places far apart, one script"


def test_a_script_that_leaves_a_hole_changes_nothing_and_says_which_faces(tmp_path, monkeypatch):
    a, b, _ = _ways(tmp_path, monkeypatch, [ask("GONE = SPOT['cells']", (45, 45, 45))])
    assert _same(a, b)["n_cells"] == 22 ** 3
    row = rows(a)[0]
    assert not row["done"] and "have no new cell on them" in row["note"]


def test_a_script_that_breaks_gives_its_own_error_and_what_it_printed(tmp_path, monkeypatch):
    _checkmesh(monkeypatch)
    _case(tmp_path / "a", [ask("print('here')\nNODES[10**9]", (45, 45, 45))])
    LR.run_reworks(tmp_path / "a", bashrc="/none")
    note = rows(tmp_path / "a")[0]["note"]
    assert "IndexError" in note and "NODES[10**9]" in note and "here" in note


@pytest.mark.parametrize(("code", "word"), [("GONE = [10**9]", "GONE names cell 1000000000"), ("NEW = [[0, 1, 2]]", "NEW[0] has 3 nodes")])
def test_what_a_script_leaves_wrong_is_told_as_its_own(tmp_path, monkeypatch, code, word):
    _checkmesh(monkeypatch)
    _case(tmp_path / "a", [ask(code, (45, 45, 45))])
    LR.run_reworks(tmp_path / "a", bashrc="/none")
    note = rows(tmp_path / "a")[0]["note"]
    assert word in note and "our check failed" not in note


def test_a_script_puts_the_walls_points_back_on_the_part(tmp_path, monkeypatch):
    """A dent: wall points off the part. The script asks where the part is there, and moves them."""
    import gmsh
    _checkmesh(monkeypatch)
    step = str(tmp_path / "part.step")
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    gmsh.model.occ.addBox(-50, -50, -30, 300, 300, 30)          # (the mesh stands on it, at z = 0)
    gmsh.model.occ.synchronize()
    gmsh.write(step)
    gmsh.finalize()
    code = """
ids = np.unique(np.concatenate([np.asarray(f) for _p, _c, f in WALL if np.abs(NODES[f][:, 2]).max() < 3]))
at, far = on_part(NODES[ids])
off = far > 0.1
print(int(off.sum()), "points", round(float(far.max()), 2), "mm off")
NODES[ids[off]] = at[off]
"""
    np.savez(tmp_path / "scene.npz", X=np.array([[-50, -50, 0], [250, -50, 0], [250, 250, 0], [-50, 250, 0]], float), T=[[0, 1, 2], [0, 2, 3]])
    item = {**ask(code, (45, 45, 0)), "with": {"cad": step, "scene": str(tmp_path / "scene.json")}}
    a = tmp_path / "a"
    _case(a, [item])
    was = CM.read(a)["points"].copy()
    CM.let_go()
    k = int(np.argmin(np.linalg.norm(was * 1e3 - [50, 50, 0], axis=1)))
    dent = was.copy()
    dent[k, 2] = 0.002
    from meshpipeline.engines.foam_write import write_points
    write_points(a / "constant" / "polyMesh", dent)
    CM.let_go()
    LR.run_reworks(a, bashrc="/none")
    row = rows(a)[0]
    assert row["done"], row["note"]
    CM.let_go()
    now = CM.read(a)["points"]
    assert len(now) == len(was) and max(float(np.linalg.norm(now - p, axis=1).min()) for p in was[np.linalg.norm(was - was[k], axis=1) < 0.03]) < 1e-7


def test_a_script_that_takes_out_a_cell_at_the_cut_gets_more_room(tmp_path, monkeypatch):
    far = """
mid = np.array([NODES[np.unique(np.concatenate(c))].mean(axis=0) for c in CELLS])
GONE = [k for k in range(len(CELLS)) if abs(mid[k][0] - 45) < 41 and abs(mid[k][1] - 45) < 1 and abs(mid[k][2] - 45) < 1]
top = len(NODES)
NODES = np.vstack([NODES, mid[GONE]])
NEW = [[f] + [[f[i - 1], f[i], top + j] for i in range(len(f))] for j, k in enumerate(GONE) for f in CELLS[k]]
"""
    a, b, _asked = _ways(tmp_path, monkeypatch, [ask(far, (45, 45, 45), r=4.0)])
    _same(a, b)
    assert rows(a)[0]["done"], rows(a)[0]["note"]
    assert rows(a)[0]["record"]["area"]["cells_redone"] == 9


def test_what_a_script_made_before_the_build_is_put_on_the_mesh_as_it_is(tmp_path, monkeypatch):
    _checkmesh(monkeypatch)
    base, item = tmp_path / "base", ask(FILL, (45, 45, 45))
    _case(base, [item])
    (out := tmp_path / "try").mkdir()
    keep = tmp_path / "kept"
    pm = base / "constant" / "polyMesh"
    SS.whole_zones_again(pm, ["fluid"])                 # (Netgen's: checkMesh ends itself on a zone that names cells there are not)
    rec = SR.try_out(base, item, json.loads((base / "mesh_quality.json").read_text()), out, keep, limit_deg=65.0)
    assert rec["changed"] and "cells out" in rec["printed"]
    shutil.copytree(keep, base / LR.TRIED_DIR)
    (base / LR.REWORK_FILE).write_text(json.dumps({"base": "b1", "reworks": [{**item, "tried": True}], "limit_deg": 65}))
    monkeypatch.setattr(SS, "run_one", lambda *_a, **_k: pytest.fail("the script ran again on the mesh machine"))
    LR.run_reworks(base, bashrc="/none")
    assert rows(base)[0]["done"] and CM.read(base)["n_cells"] == rec["after"]["cells"] and rec["after"]["cells"] != rec["before"]["cells"]
    assert SS.zones(pm / "cellZones") == [("fluid", rec["after"]["cells"])]


@pytest.mark.parametrize(("make", "word"), [
    (lambda c: (c / "constant" / "regionProperties").write_text("regions"), "several regions"),
    (lambda c: (c / "constant" / "polyMesh" / "cellZones").write_text("FoamFile { }\n1\n(\nfan\n{\n    type cellZone;\ncellLabels      List<label> \n3\n(\n0\n1\n2\n)\n;\n}\n)\n"), "cellZones with 3 cells"),
    (lambda c: (c / "constant" / "polyMesh" / "boundary").write_text(
        (c / "constant" / "polyMesh" / "boundary").read_text().replace("type wall", "type cyclic")
        .replace("type            wall", "type cyclic")), "paired by their order")])
def test_a_mesh_whose_cells_cannot_be_changed_in_place_says_why(tmp_path, monkeypatch, make, word):
    _checkmesh(monkeypatch)
    case = tmp_path / "a"
    _case(case, [])
    (case / "constant" / "polyMesh" / "pointZones").write_text(          # (snappyHexMesh leaves this in every mesh: nothing is in it)
        "FoamFile { }\n1\n(\nfrozenPoints\n{\n    type pointZone;\npointLabels     List<label> 0();\n}\n)\n")
    assert SS.unfit(case) == ""
    make(case)
    assert word in SS.unfit(case)


def test_a_zone_of_every_cell_is_one_of_every_cell_after_a_change(tmp_path, monkeypatch):
    """Netgen's meshes carry one zone, of all their cells: that holds no cell back, and it holds all of them afterwards."""
    _checkmesh(monkeypatch)
    case = tmp_path / "a"
    _case(case, [])
    pm = case / "constant" / "polyMesh"
    n = SS.how_many(pm)
    assert n
    SS.whole_zones_again(pm, ["fluid"])
    assert SS.zones(pm / "cellZones") == [("fluid", n)] and SS.unfit(case) == ""
    (pm / "owner").write_text((pm / "owner").read_text().replace(f"nCells:{n}", f"nCells:{n + 3}"))
    assert "cellZones with" in SS.unfit(case)               # (three cells are in no zone: it is not one of every cell)
    SS.whole_zones_again(pm, ["fluid"])
    assert SS.zones(pm / "cellZones") == [("fluid", n + 3)] and SS.unfit(case) == ""
    # (as OpenFOAM's own tools write it, the first name stands right behind the bracket)
    (pm / "cellZones").write_text((pm / "cellZones").read_text().replace("(\nfluid", "(fluid"))
    assert SS.zones(pm / "cellZones") == [("fluid", n + 3)]


def test_the_places_are_read_from_a_box_a_point_or_a_list_of_them():
    assert SS.places_of({"where": {"box": [0, 0, 0, 1, 1, 1]}}) == [{"box": [0, 0, 0, 1, 1, 1]}]
    assert SS.places_of({"where": {"faces": ["F1"]}}) == [] and len(SS.places_of(ask("", (1, 2, 3), (4, 5, 6)))) == 2
