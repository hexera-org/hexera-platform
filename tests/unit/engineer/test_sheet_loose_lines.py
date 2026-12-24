"""A thin part's walls stay joined where the CAD joins them, and a finished sheet whose walls only touch goes out with that told first."""
import json

import numpy as np
import pytest

pytest.importorskip("gmsh")
pytest.importorskip("OCP")

from tests import shell_fixtures as sf  # noqa: E402
from tests.unit.engineer.test_mesh_as import _c  # noqa: E402
from tests.unit.engines.test_mix_mark import SIZE, _as, _boss, _step  # noqa: E402

from meshpipeline.application import take_mesh as TM  # noqa: E402
from meshpipeline.engineer import ready_mesh as RM  # noqa: E402
from meshpipeline.engineer.routes import sheet_fea as SF  # noqa: E402
from meshpipeline.engineer.routes.gmsh_fea import GmshFea  # noqa: E402
from meshpipeline.engines import fea_engineer as FE  # noqa: E402
from meshpipeline.engines.shell_loose import loose_pieces  # noqa: E402


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """A gusset near the end of its two plates, standing on part of both: a strip of plate narrower than an element is left beside it."""
    d = tmp_path_factory.mktemp("loose")
    route, run = GmshFea(str(sf.write_step(sf.gusset_in_corner(y=2.0), d / "corner.step")), 1.0), d / "run"
    route.scene(run)
    got = route.build(run, "b1", [_c(["all"], "thin_sheet"), {"id": "C2", "op": "size", "where": ["all"], "size_mm": 8.0}])
    assert got.ok, got.to_dict()
    return run / "builds" / "b1", run


def _facts(built):
    b, run = built
    work, plan = b / SF.WORK, json.loads((b / "sheet_plan.json").read_text())
    scene = json.loads(next(run.rglob("scene.json")).read_text())
    with np.load(next(run.rglob("scene.npz"))) as z:
        surface = {k: z[k] for k in ("X", "T", "F", "L", "Lc")}
    rec = json.loads((work / "shell_run.json").read_text())
    return SF.facts_of(work, rec, scene, plan["faces"], plan["parts"], surface)[0], rec


def test_a_gusset_beside_a_narrow_strip_of_plate_is_joined_on_its_whole_foot(built):
    X, Q, _q, T, _t = SF.read_msh(built[0] / SF.WORK / "shell.msh")
    E = np.sort(np.vstack([Q[:, [k, (k + 1) % 4]] for k in range(4)] + [T[:, [k, (k + 1) % 3]] for k in range(3)]), axis=1)
    u, n = np.unique(E, axis=0, return_counts=True)
    joined = np.linalg.norm(X[u[n == 3][:, 0]] - X[u[n == 3][:, 1]], axis=1).sum()
    assert joined == pytest.approx(41.5 + 42.0, abs=0.7)
    assert "shape_faults" not in _facts(built)[0]


def _said_not_refused(rec, facts):
    """The final check's rows of a sheet that is not joined: said with the mesh, before the rest, and never what holds it back."""
    misses = FE.final_check(rec, facts)
    mine = [m for m in misses if m.get(RM.NOT_JOINED)]
    assert mine == misses[:len(mine)] and all(m[RM.SAID_ONLY] for m in mine)
    build = {"ok": True, "mesh_path": "x", "final_check": misses}
    assert RM.ready(build) and RM.not_joined(build).startswith(mine[0]["words"])
    # (the page's list of ready meshes says it too, first)
    assert TM.misses_of(RM.row_of("b1", build, []))[0] == mine[0]["words"].rstrip(".")
    return mine


def test_a_sheet_whose_gusset_only_touches_is_told_with_place_length_and_faces(built, monkeypatch):
    real = SF.read_msh

    def apart(path):
        X, Q, qt, T, tt = real(path)
        gusset = np.unique(np.r_[qt, tt])[[np.allclose(X[Q[qt == t]][..., 1], 3.5, atol=1e-3) and (qt == t).any() for t in np.unique(np.r_[qt, tt])]]
        foot = np.unique(Q[np.isin(qt, gusset)].ravel() if not np.isin(tt, gusset).any() else np.r_[Q[np.isin(qt, gusset)].ravel(), T[np.isin(tt, gusset)].ravel()])
        new = np.arange(len(X))
        new[foot] = len(X) + np.arange(len(foot))
        Q, T = Q.copy(), T.copy()
        Q[np.isin(qt, gusset)], T[np.isin(tt, gusset)] = new[Q[np.isin(qt, gusset)]], new[T[np.isin(tt, gusset)]]
        return np.vstack([X, X[foot]]), Q, qt, T, tt

    monkeypatch.setattr(SF, "read_msh", apart)
    facts, rec = _facts(built)
    alone, r = facts["shape_faults"]                                 # (it hangs on nothing, and this is the line it should be joined on)
    assert alone["what"] == SF.LOOSE_PIECE.format(2) and alone["gap_mm"] == 0.0
    assert r["what"] == SF.LOOSE_FOOT and r["mm"] == pytest.approx(83.5, abs=0.7)
    assert r["at_mm"][1] == pytest.approx(3.5, abs=1e-3) and r["face"] != r["on_face"] and r["part"] == "P1"
    pieces, line = _said_not_refused(rec, facts)
    assert pieces["words"].startswith("This mesh is in 2 pieces, the CAD has 1 body. Joined to nothing: ")
    assert line["words"].startswith("1 joint is not connected, 83.5 mm in all: 83.5 mm near (") and line["measured"] == 1


def test_a_body_whose_mesh_is_in_two_pieces_is_told_with_its_share_and_place(built, monkeypatch):
    real = SF.read_msh

    def lifted(path):
        # (the gusset moved off both plates by more than a wall: nothing lies on anything, and the body is in two)
        X, Q, qt, T, tt = real(path)
        gusset = [t for t in np.unique(np.r_[qt, tt]) if (qt == t).any() and np.allclose(X[Q[qt == t]][..., 1], 3.5, atol=1e-3)]
        mine = np.unique(np.r_[Q[np.isin(qt, gusset)].ravel(), T[np.isin(tt, gusset)].ravel()])
        new = np.arange(len(X))
        new[mine] = len(X) + np.arange(len(mine))
        Q, T = Q.copy(), T.copy()
        Q[np.isin(qt, gusset)], T[np.isin(tt, gusset)] = new[Q[np.isin(qt, gusset)]], new[T[np.isin(tt, gusset)]]
        return np.vstack([X, X[mine] + [5.0, 0.0, 5.0]]), Q, qt, T, tt

    monkeypatch.setattr(SF, "read_msh", lifted)
    facts, rec = _facts(built)
    (r,) = facts["shape_faults"]
    assert r["what"] == SF.LOOSE_PIECE.format(2) and 1.0 < r["pct"] < 50.0 and r["gap_mm"] > 1.0 and r["part"] == "P1"
    (mine,) = _said_not_refused(rec, facts)
    assert mine["measured"] == 2 and mine["floor"] == 1 and mine["where"]["at_mm"] == r["at_mm"]


def test_the_solver_file_is_read_with_its_ties(tmp_path):
    f = tmp_path / "shell.inp"
    f.write_text("** a file\n*NODE, NSET=NALL\n1, 0, 0, 0\n2, 0.001, 0, 0\n3, 0.001, 0.001, 0\n4, 0, 0.001, 0\n7, 0, 0, 0.005\n"
                 "*ELEMENT, TYPE=S4, ELSET=EALL\n1, 1, 2, 3, 4\n*ELEMENT, TYPE=S3, ELSET=EALL\n2, 1, 2, 7\n"
                 "*ELEMENT, TYPE=C3D10, ELSET=SOLID_1\n3, 1, 2, 3, 4, 7, 1, 2, 3,\n4, 7\n"
                 "*EQUATION\n5\n7, 1, 1, 1, 1, -0.5, 2, 1, -0.25, 3, 1, -0.125\n4, 1, -0.125\n*EQUATION\n2\n7, 2, 1, 4, 2, -1\n", encoding="ascii")
    X, quads, trias, part, tets, ties = SF.read_joined(f, np.array([1, 1, 1]))
    assert X[7].tolist() == [0.0, 0.0, 5.0] and quads.tolist() == [[1, 2, 3, 4]] and trias.tolist() == [[1, 2, 7]] and part.tolist() == [1, 1, 1]
    assert tets.tolist() == [[1, 2, 3, 4, 7, 1, 2, 3, 4, 7]]
    assert [t.tolist() for t in ties] == [[1, 2, 3, 4, 7], [4, 7]]


def test_a_body_partly_solid_hangs_together_by_its_ties(tmp_path):
    route = GmshFea(_step(tmp_path / "p.step", _boss), 1.0)
    route.scene(tmp_path / "run")
    got = route.build(tmp_path / "run", "b1", [_as(["all"], "mix"), SIZE])
    assert got.ok, got.to_dict()
    built = tmp_path / "run/builds/b1"
    facts = json.loads((built / "mesh_facts.json").read_text())
    assert facts["kinds"]["tetrahedra"] and facts["kinds"]["quads"] and "shape_faults" not in facts
    # (the ties are all that holds it: without them the sheet is a piece of its own)
    X, quads, trias, _part, tets, ties = SF.read_joined(built / SF.WORK / "shell.inp", np.zeros(0, int))
    one = np.ones(len(quads) + len(trias) + len(tets), int)
    assert ties and not loose_pieces(X, quads, trias, one, tets, ties)
    assert [r["elements"] for r in loose_pieces(X, quads, trias, one, tets)] == [len(quads) + len(trias)]
