# Responsibility: Verify that a shell mesh that stops at one spot is fixed there by the engineer's answer
# (engines/shell_spot): the question names the place, the same try is never made twice, a left-out face's hole is closed
# without touching what stood, a mid-surface that stops at walls names them and is made again without them, and with no
# model to ask nothing changes.
# Boundaries: small sheets and boxes built here; the engineer's answers are given by the tests (shell_spot.ANSWER).
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("OCP.BRepPrimAPI")

from tests.unit.engines.test_shell_face_watch import sheet  # noqa: E402, F401

from meshpipeline.cad import fork_map as FM  # noqa: E402
from meshpipeline.cad import midsurface as ms  # noqa: E402
from meshpipeline.engines import shell_run as R  # noqa: E402
from meshpipeline.engines import shell_spot as S  # noqa: E402
from meshpipeline.engines.gmsh import shell_adapter as SA  # noqa: E402

RECORD = {"mids": [{"id": "Mid_1", "body": "Part_1", "faces": ["Face_1", "Face_2"], "thickness_mm": 2.0}]}


DRAWN = S._pictures


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(S, "ANSWER", [None])
    monkeypatch.setattr(S, "_pictures", lambda *a: ([], ""))
    yield
    S.begin(None)


def _said(a):
    """An answer with the words the user reads beside it (contracts/fix_words): one without them is asked for them first."""
    return {"name": "The stop mended", "wrong": "The mesher stopped here.", **a} if a else a


def _answers(monkeypatch, *plan):
    asked = []

    def answer(spot, tried, pics):
        asked.append((spot, list(tried)))
        return _said(plan[min(len(asked), len(plan)) - 1])
    monkeypatch.setattr(S, "ANSWER", [answer])
    return asked


def _grid(n: int = 6, *, without=lambda i, j: False) -> SA.ShellMesh:
    xyz = np.array([[float(i), float(j), 0.0] for j in range(n + 1) for i in range(n + 1)])
    at = lambda i, j: j * (n + 1) + i  # noqa: E731
    q = np.array([[at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)] for j in range(n) for i in range(n)
                  if not without(i, j)], dtype=np.int64)
    return SA.ShellMesh(xyz=xyz, quads=q, trias=np.zeros((0, 3), np.int64), wall=np.full(len(q), 2.0),
                        mid=["Mid_1"] * len(q), part=["Part_1"] * len(q), groups={"Mid_1": np.arange(len(q))}, notes=[])


def _face(tmp: Path, x0, x1, y0, y1) -> Path:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
    f = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), x0, x1, y0, y1).Face()
    BRepTools.Write_s(f, str(tmp / "face.brep"))
    return tmp / "face.brep"


def _spot(area, at=(3.0, 3.0, 0.0)):
    return S.face_spot(RECORD, centre=at, area=area, mid="Mid_1", why="it stopped", mm=1.0)


@pytest.mark.parametrize(("hole", "box", "why"), [
    (lambda i, j: i in (2, 3) and j in (2, 3), (2, 4, 2, 4), "a hole of its own"),
    (lambda i, j: i >= 4 and j in (2, 3), (4, 6, 2, 4), "a face that reaches the part's open edge"),
])
def test_a_left_out_faces_hole_is_closed_and_the_rest_not_touched(tmp_path, hole, box, why):
    mesh = _grid(without=hole)
    was_q, was_x = mesh.quads.copy(), mesh.xyz.copy()
    x0, x1, y0, y1 = box
    spot = _spot((x1 - x0) * (y1 - y0), ((x0 + x1) / 2, (y0 + y1) / 2, 0.0))
    assert S.close(mesh, _face(tmp_path, *box), RECORD, spot, {"how": "fill", "why": "small"}) == "", why
    assert np.array_equal(mesh.quads, was_q)
    assert np.array_equal(mesh.xyz, was_x)
    p = mesh.xyz[mesh.trias]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])[:, 2]
    assert np.isclose(0.5 * np.abs(n).sum(), spot["area_mm2"])
    assert (n >= 0).all(), "turned as the elements beside them"
    assert len(mesh.wall) == len(mesh.mid) == len(mesh.part) == mesh.n_elements
    assert "stopped the mesher" in mesh.notes[-1]


def test_a_wall_put_in_by_an_answer_is_in_the_figures(tmp_path, monkeypatch):
    """22 Dec: a wall came out empty, Opus's script made it, and every figure was still of the mesh without it: "two
    corners of up to 138.7 degrees" was told where six stood, the worst 146.2, on that wall."""
    from meshpipeline.engines import shell_quality as SQ
    mesh, spot = _grid(without=lambda i, j: i in (2, 3) and j in (2, 3)), _spot(4.0)
    applied = {"quality": {**SQ.measure(mesh), "edges": {"edges": 1}, "rims": {"checked": 1, "lost": 0}, "relaxed_nodes": 3}}
    before = applied["quality"]["elements"]

    def made(out, **_k):
        monkeypatch.setitem(SA._FACE_FATE, "fill", [(spot, {"how": "fill", "why": "closed over its nodes"}, _face(tmp_path, 2, 4, 2, 4))])
        assert SA._fill_spots(mesh, applied, RECORD, None)
        return mesh, applied
    monkeypatch.setattr(SA, "mesh_run", made)
    S.begin(tmp_path)
    got, told, _record = R.mesh_sheet(None, tmp_path, {}, RECORD, {}, mm_per_unit=1.0, target=None, requirements=None)
    q, whole = told["quality"], SQ.measure(got)
    assert before < q["elements"] == got.n_elements and q["trias"] == len(got.trias) > 0
    assert {k: q[k] for k in whole} == whole and "max_angle_tria" in q["figures"]
    assert q["edges"]["free"] == 24 and q["relaxed_nodes"] == 3          # (the outline alone is open; what the mesher did stays told)


def test_a_hole_meshed_over_stays_a_fault_when_the_figures_are_measured_again(tmp_path, monkeypatch):
    applied = {"quality": {"valid": False, "within_nastran": False, "rims": {"checked": 1, "lost": 1}}}
    monkeypatch.setattr(SA, "mesh_run", lambda out, **_k: (_grid(), applied))
    S.begin(tmp_path)
    q = R.mesh_sheet(None, tmp_path, {}, RECORD, {}, mm_per_unit=1.0, target=None, requirements=None)[1]["quality"]
    assert q["elements"] == 36 and q["invalid"] == 0 and q["valid"] is False and q["within_nastran"] is False


def test_figures_of_another_mesh_never_go_out():
    from meshpipeline.engines import shell_quality as SQ
    from meshpipeline.engines.shell_requirements import only_of
    mesh = _grid()
    right, other = {"quality": SQ.measure(mesh)}, {"quality": {**SQ.measure(_grid(without=lambda i, j: i > 3)), "relaxed_nodes": 3}}
    only_of(mesh, right)
    assert right["quality"]["figures"] and not mesh.notes
    only_of(mesh, other)
    assert other["quality"] == {"relaxed_nodes": 3}
    assert mesh.notes == ["the shapes of this mesh's elements were not measured: the figures at hand are of 24 elements, this mesh has 36"]


def test_a_fill_that_does_not_cover_the_face_is_refused_and_leaves_the_mesh(tmp_path):
    mesh = _grid(without=lambda i, j: i in (2, 3) and j in (2, 3))
    said = S.close(mesh, _face(tmp_path, 2, 4, 2, 4), RECORD, _spot(40.0), {"how": "fill"})
    assert "covers 4" in said
    assert len(mesh.trias) == 0


def test_the_question_names_the_place_and_no_try_is_made_twice(tmp_path, monkeypatch):
    S.begin(tmp_path)
    asked = _answers(monkeypatch, {"how": "again", "by": "delaunay", "why": "w"})
    S.ask(_spot(4.0))
    with pytest.raises(S.GivenUp, match="tried here already"):
        S.ask({**_spot(4.0), "why": "it stopped again"})
    spot, tried = asked[1]
    assert spot["cad_faces"] == ["Face_1", "Face_2"]
    assert spot["parts"] == ["Part_1"]
    assert spot["at_mm"] == [[3.0, 3.0, 0.0]]
    assert tried[0]["then"] == "it stopped again"
    rows = json.loads((tmp_path / S.FOLDER / S.FILE).read_text())
    assert [r["fix"]["how"] for r in rows] == ["remesh", "give_up"]


def test_what_a_fix_came_to_is_measured_on_the_finished_shell(monkeypatch):
    mesh = _grid()
    monkeypatch.setitem(S.STATE, "places", [("w1@1", "w1", (np.array([3.0, 3.0, 0.0]), 4.0)), ("w2@2", "w2", (np.array([90.0, 90.0, 0.0]), 4.0))])
    monkeypatch.setitem(S.STATE, "tries", tries := [{"spot": "w1@1", "how": "remesh"}, {"spot": "w2@2", "how": "script"}])
    S.measured(mesh)
    assert tries[0]["measured"]["elements_there"] > 0 and tries[0]["measured"]["edge_mm_there"][1] == tries[0]["measured"]["edge_mm_elsewhere"]
    assert tries[1]["measured"]["elements_there"] == 0 and "edge_mm_there" not in tries[1]["measured"]


def test_a_fix_on_a_narrow_face_is_measured_on_that_face_alone(tmp_path, monkeypatch):
    # (a strip 1 long and 0.1 wide, the file in units of 10 mm: a circle of its area takes in the elements beside it)
    S.begin(tmp_path)
    strip = _face(tmp_path, 0.0, 1.0, 0.0, 0.1)
    (tmp_path / S.FOLDER).mkdir(parents=True, exist_ok=True)
    (tmp_path / S.FOLDER / "surface.brep").write_bytes(strip.read_bytes())
    S.face_spot({}, centre=(0.5, 0.05, 0.0), area=0.1, mid="w1", why="w", mm=10.0)
    S.STATE["tries"].append({"spot": S.STATE["places"][0][0], "how": "size"})
    S.measured(_grid())
    got = S.STATE["tries"][0]["measured"]
    mesh = _grid()
    from meshpipeline.engines.shell_mesh import conn_of
    mids = np.array([mesh.xyz[e].mean(axis=0) for e in conn_of(mesh)])
    assert got["elements_there"] == int(((mids[:, 1] < 1.0) & (mids[:, 0] < 10.0)).sum()) > 0
    circle = np.linalg.norm(mids - [5.0, 0.5, 0.0], axis=1) <= np.sqrt(10.0 / np.pi)
    assert circle.sum() != got["elements_there"] or (mids[circle][:, 1] > 1.0).any()
    S.begin(None)


def test_an_answer_that_cannot_be_used_there_is_sent_back(tmp_path, monkeypatch):
    S.begin(tmp_path)
    asked = _answers(monkeypatch, {"how": "leave_out", "why": "w"}, {"how": "no_such_tool", "why": "w"},
                     {"how": "again", "by": "delaunay", "why": "w"})
    a = S.ask({**_spot(4.0), "only_face": True})
    assert a["how"] == "remesh"
    assert "the whole surface: without it there is no shell" in asked[1][0]["your_last_answer"]
    assert "how: here one of" in asked[2][0]["your_last_answer"] and "leave_out" not in asked[2][0]["your_last_answer"]


def test_without_a_run_or_a_model_nothing_is_asked(tmp_path, monkeypatch):
    assert not S.on()
    S.begin(tmp_path)
    assert not S.on()
    _answers(monkeypatch, None)
    assert S.on()
    S.begin(None)
    assert not S.on()


def test_a_face_that_stops_the_mesher_is_asked_about_and_the_mesh_goes_on(sheet, tmp_path, monkeypatch):  # noqa: F811
    from tests.unit.engines.test_shell_face_watch import _run

    real, tripped = SA._mesh_shell_child, []

    def child(brep, record, **kw):
        # the first child "stops" at the sheet's bead: its smallest face
        if not tripped:
            faces = ms._faces(S._read(brep))
            c, a = min((S.place(f) for f in faces), key=lambda v: v[1])
            wd = Path(kw["watch_dir"])
            (wd / "surface.brep").write_bytes(Path(brep).read_bytes())
            tripped.append(a)
            return ("trip", ("gmsh", (tuple(c), a, record["surface_faces"][0]), [], "gmsh could not get past this face"))
        return real(brep, record, **kw)
    monkeypatch.setattr(SA, "_mesh_shell_child", child)
    asked = _answers(monkeypatch, {"how": "again", "by": "meshadapt", "why": "awkward"})
    rec, _q = _run(tmp_path / "ws", sheet)          # (a surface file's sheet: the run opens and closes its own spots)
    assert rec["made"], rec.get("why")
    assert len(asked) == 1
    assert "could not get past" in asked[0][0]["why"]
    assert [f["how"] for f in rec["spots"]] == ["remesh"] and S.STATE["out"] is None


def test_a_mesh_opus_mended_is_never_made_again_for_its_size(sheet, tmp_path, monkeypatch):  # noqa: F811
    # (22 Dec, sh2_x: the size was missed, our code made the mesh again from nothing without Opus's fix, and Opus was asked
    # the same eleven times)
    from tests.unit.engines.test_shell_face_watch import _run

    from meshpipeline.engines import shell_requirements as SR

    tripped: list = [1]
    _stops_once(monkeypatch, tripped)
    real = SA.mesh_shell

    def fresh(*a, **k):
        tripped.clear()                             # (each mesh made from nothing stops at the same face)
        return real(*a, **k)
    monkeypatch.setattr(SA, "mesh_shell", fresh)
    monkeypatch.setattr(SR, "flat_size", lambda *_a, **_k: (9.0, 0.0, False))      # (4 mm asked)
    asked = _answers(monkeypatch, {"how": "again", "by": "meshadapt", "why": "awkward"})
    rec, q = _run(tmp_path / "ws", sheet)
    assert rec["made"], rec.get("why")
    assert len(asked) == 1 and [f["how"] for f in rec["spots"]] == ["remesh"]
    row = next(r for r in q["requirements"]["rows"] if r["field"] == "global")
    assert row["met"] is False and row["measured"] == 9.0


def test_a_surface_file_has_no_walls_to_read_another_way_and_its_whole_mesh_is_opuss_to_make(tmp_path):
    spot = S.face_spot(RECORD, centre=(0.0, 0.0, 0.0), area=4.0, mid="Mid_1", why="x", mm=1.0)
    for drawn in (False, True):
        S.begin(tmp_path)
        S.STATE["drawn"] = drawn
        first = next(code.ways(raw) for code, raw in S.earlier(spot).values() if raw["stage"] == "mid-surface")
        assert ("draws this surface itself" in first["walls"].cannot) is drawn
        assert not first["script"].cannot and ("as it stands" in first["script"].says) is drawn
    S.begin(None)


def test_a_surface_file_whose_mesher_names_no_face_still_asks_opus_and_takes_its_mesh(sheet, tmp_path, monkeypatch):  # noqa: F811
    from meshpipeline.engines import surface_run
    from meshpipeline.sandbox import picture_jail as JAIL
    if not JAIL.available()[0]:
        pytest.skip("no jail on this machine")

    def stops(*_a, **_k):
        raise ValueError("the surface mesher failed")
    monkeypatch.setattr(SA, "mesh_run", stops)
    asked = _answers(monkeypatch, {"how": "script", "code": "gmsh.option.setNumber('Mesh.MeshSizeMax', 6)\ngmsh.model.mesh.generate(2)", "why": "plain sizes"})
    (tmp_path / "ws").mkdir()
    rec = surface_run.run(tmp_path / "ws", sheet, mm_per_unit=1.0, thickness_mm=1.0, said_shell=True, source="bead.step")
    assert rec["made"], rec.get("why")
    assert asked[0][0]["stage"] == "mesh" and "the surface mesher failed" in asked[0][0]["why"]
    assert rec["elements"] > 100 and rec["walls_mm"] == [1.0] and S.STATE["out"] is None


def test_a_face_gmsh_itself_fails_on_goes_to_opus_with_gmshs_words(sheet, tmp_path, monkeypatch):  # noqa: F811
    """No redraw by the code first: the first failure is the stop. (A sheet of triangles: gmsh's own mesher makes its first mesh.)"""
    from tests.unit.engines.test_shell_face_watch import asked as sizes

    from meshpipeline.engines import surface_run

    real = SA._generate

    def generate(gmsh, tag_of):
        # (every mesh that is tried fails there, the ones made beside it too, until Opus has said what is done with the face)
        if SA._FACE_FATE.get("spot"):
            return real(gmsh, tag_of)
        raise SA._Periodic(max(tag_of.values())) from Exception("Impossible to recover the edge 3 7")

    monkeypatch.setattr(SA, "_generate", generate)
    asked = _answers(monkeypatch, {"how": "again", "by": "delaunay", "why": "robust"})
    (tmp_path / "w").mkdir()
    rec = surface_run.run(tmp_path / "w", sheet, mm_per_unit=1.0, thickness_mm=1.0, said_shell=True, source="bead.step",
                          requirements={**sizes(4.0), "kind": {"shell": "triangles"}})
    assert rec["made"] and len(asked) == 1
    assert asked[0][0]["why"] == "gmsh cannot mesh this face: Impossible to recover the edge 3 7" and asked[0][0]["at_mm"]


@pytest.mark.parametrize("says", ["again", "give_up"])
def test_a_face_the_quad_mesher_goes_round_on_is_opuss_to_say_and_never_ends_the_mesh(sheet, tmp_path, monkeypatch, says):  # noqa: F811, E501
    from tests.unit.engines.test_shell_face_watch import surface_run

    from meshpipeline.engines.gmsh import shell_quadqs as Q

    real = Q._in_model_child

    def child(gmsh, hold, hidden, factor, log, small, *rest):
        # the largest face holds the quad mesher until it is meshed after it
        big = max((t for _d, t in gmsh.model.getEntities(2)), key=lambda t: gmsh.model.occ.getMass(2, t))
        if big not in small:
            with open(log, "a") as fh:
                fh.write(f"Info    : Meshing surface {big} (Plane, Packing of Parallelograms)\n")
            while True:
                pass
        return real(gmsh, hold, hidden, factor, log, small, *rest)
    monkeypatch.setattr(Q, "_in_model_child", child)
    # (the product's own clock: cut short here, it took the mesher Opus chose, silent for 10 s on this face, for stuck too)
    monkeypatch.setattr(SA, "_quality_passes", lambda out, *a, **k: out)    # (not what this is about)
    asked = _answers(monkeypatch, {"how": says, "why": "x", **({"by": "meshadapt"} if says == "again" else {})})
    S.begin(tmp_path)
    (tmp_path / "ws").mkdir()
    rec = surface_run.run(tmp_path / "ws", sheet, mm_per_unit=1.0, thickness_mm=1.0, said_shell=True, source="bead.step")
    assert rec["made"], rec.get("why")
    spot = asked[0][0]
    assert spot["stage"] == "faces" and spot["faces"] and spot["at_mm"] and Q.ROUND in spot["why"]
    assert len(asked) == 1                                      # and it is not stopped at again


def test_a_face_that_stops_again_is_told_by_the_mesher_it_was_really_on():
    """Asked again with the same words, Opus cannot tell that its own answer is what stopped (22 Dec)."""
    from meshpipeline.engines.gmsh.shell_quadqs import _mesher_of
    assert _mesher_of(3, set(), {}) == "gmsh's quad mesher"
    assert _mesher_of(3, {3}, {3: S.MESHERS["meshadapt"]}).startswith("meshadapt, the mesher asked for it")
    assert "after the quad mesher" in _mesher_of(3, {3}, {})


def _plate(tmp: Path) -> Path:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.BRepTools import BRepTools
    BRepTools.Write_s(BRepPrimAPI_MakeBox(100.0, 60.0, 2.0).Shape(), str(tmp / "plate.brep"))
    return tmp / "plate.brep"


def test_a_wall_whose_mid_face_fails_is_named_and_can_be_left_out(tmp_path, monkeypatch):
    monkeypatch.setattr(ms, "EXTRACT_DEADLINE_S", 0.0)
    real = ms.offset_skins
    broken = [True]

    def skins(*a, **k):
        if broken[0]:
            raise RuntimeError("Offset with no C1 Surface")
        return real(*a, **k)
    monkeypatch.setattr(ms, "offset_skins", skins)
    out = tmp_path / "out"
    got = ms.extract_file(_plate(tmp_path), out, mm_per_unit=1.0)
    at = got["stopped_at"]
    assert at["stage"] == "mid-surface"
    assert "no C1" in at["why"]
    k = at["walls"].index(["Face_5", "Face_6"])
    assert at["at_mm"][k][:2] == [50.0, 30.0], "where the wall stands on the part"
    assert (out / ms.PART_FILE).exists()
    assert not list(out.glob("extract_at_*")), "the notes of where it was are cleared"
    without = ms.extract_file(_plate(tmp_path), out, mm_per_unit=1.0, walls_out=at["walls"])
    assert "stopped_at" not in without
    assert not without["surface_faces"]
    broken[0] = False
    again = ms.extract_file(_plate(tmp_path), out, mm_per_unit=1.0)
    assert again["surface_faces"], "a wall left out in one reading is not left out of the next"


def test_the_run_reads_the_walls_again_as_the_engineer_says(tmp_path, monkeypatch):
    seen = []

    def extract(step, out, *, mm_per_unit, **how):
        seen.append(how)
        if not how.get("walls_out"):
            return {"stopped_at": {"stage": "mid-surface", "why": "w", "faces": [], "walls": [["Face_1", "Face_2"]],
                                   "cad_faces": ["Face_1", "Face_2"], "parts": ["Part_1"], "at_mm": []}}
        return {"surface_faces": ["Mid_1"]}
    monkeypatch.setattr(ms, "extract_file", extract)
    asked = _answers(monkeypatch, {"how": "walls", "more": {"walls_out": [["Face_1", "Face_2"]]}, "why": "no wall"})
    S.begin(tmp_path)
    how: dict = {}
    assert R._walls("s", tmp_path, how, {}, 1.0)["surface_faces"] == ["Mid_1"]
    assert len(asked) == 1
    assert how == {"walls_out": [["Face_1", "Face_2"]]}
    assert seen == [{}, how]
    # nothing new to try: the record as it is, and why is kept
    _answers(monkeypatch, {"how": "give_up", "why": "a solid bar"})
    S.begin(tmp_path)
    rec: dict = {}
    assert "stopped_at" in R._walls("s", tmp_path, {}, rec, 1.0)
    assert "a solid bar" in rec["spot_gave_up"]


def test_the_wait_for_opus_is_not_what_reading_the_walls_took(tmp_path, monkeypatch):
    # (the attempt that keeps thick regions solid is not started where the reading took long)
    import time
    stop = {"stage": "mid-surface", "why": "w", "faces": [], "walls": [["Face_1", "Face_2"]], "cad_faces": [], "parts": [], "at_mm": []}
    monkeypatch.setattr(ms, "extract_file", lambda step, out, *, mm_per_unit, **how: {} if how else {"stopped_at": stop, "bodies": []})

    def slow(spot, tried, pics):
        time.sleep(1.5)
        return _said({"how": "walls", "more": {"walls_out": [["Face_1", "Face_2"]]}, "why": "no wall"})
    monkeypatch.setattr(S, "ANSWER", [slow])
    rec = R.run(tmp_path / "ws", _plate(tmp_path), mm_per_unit=1.0, source="plate.step")
    assert rec["opus_s"] >= 1.5 and rec["extract_s"] < 1.0 and rec["seconds"] >= 1.5


def test_a_piece_that_fails_is_listed_and_the_rest_are_made():
    failed: list = []

    def fn(x):
        if x == 2:
            raise ValueError("no")
        return x
    got = FM.fork_map(fn, list(range(6)), n_workers=2, failed=failed)
    assert [v for i, v in enumerate(got) if i != 2] == [0, 1, 3, 4, 5]
    assert [i for i, _why in failed] == [2]
    with pytest.raises(ValueError, match="no"):
        FM.fork_map(fn, list(range(6)), n_workers=2)


def test_a_rebuild_that_loses_a_wall_is_not_used():
    faces = ms._faces(_box_shape())
    names = [str(k) for k in range(len(faces))]
    assert SA._lost(faces, names, faces, names) == []
    assert SA._lost(faces, names, faces[1:], names[1:]) == ["0"]


def _box_shape():
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    return BRepPrimAPI_MakeBox(3.0, 2.0, 1.0).Shape()


def test_a_face_that_is_its_whole_body_is_told_so_with_its_shortest_edges(tmp_path, monkeypatch):
    face = _face(tmp_path, 0, 6, 0, 0.002)
    got = S.edges_of(face, (3.0, 0.001, 0.0), 0.012, 1.0)
    assert got["edges"]["count"] == 4
    assert got["edges"]["shortest_mm"][:2] == [0.002, 0.002]
    assert got["only_face"]
    spot = {**_spot(0.012), **got}
    assert "size_mm" in S.wrong({"how": "close", "why": "x"}, spot), "nothing stands round it to fill it from: its own edges are divided"
    assert "whole surface" in S.wrong({"how": "leave_out", "why": "x"}, spot), "a surface of one face left out is no shell"
    assert "size_mm" in S.wrong({"how": "merge", "why": "x"}, spot)
    assert S.wrong({"how": "merge", "size_mm": 0.01, "why": "x"}, spot) == ""
    assert "edges and all" in S.ways(spot)["script"].says


def test_a_face_gmsh_leaves_empty_is_never_silent(tmp_path, monkeypatch):
    class Mesh:
        def getElements(self, d, t):  # noqa: N802 - gmsh's name
            return [], ([[1, 2, 3]] if t == 1 else []), []

    class G:
        class model:  # noqa: N801 - gmsh's name
            mesh = Mesh()
    facts = [{"centroid": [0, 0, 0], "area": 50.0}, {"centroid": [9, 0, 0], "area": 40.0}, {"centroid": [5, 0, 0], "area": 0.01}]
    rows = [{"size_mm": 2.0}] * 3
    owners = ["Mid_1", "Mid_2", "Mid_3"]
    SA._none_empty(G, {1: 0, 3: 2}, facts, rows, owners, 1.0)       # (a speck under a quarter element is no hole)
    with pytest.raises(ValueError, match="no element on this face.*Mid_2"):
        SA._none_empty(G, {1: 0, 2: 1, 3: 2}, facts, rows, owners, 1.0)
    monkeypatch.setattr(SA, "_WATCH_DIR", [str(tmp_path)])
    with pytest.raises(SA._Held) as held:
        SA._none_empty(G, {1: 0, 2: 1, 3: 2}, facts, rows, owners, 1.0)
    assert [f[2] for f in held.value.faces] == ["Mid_2"]


def test_walls_that_do_not_meet_are_closed_by_opus_own_script(monkeypatch, tmp_path):
    from tests.unit.cad.test_shell_connect import stepped

    from meshpipeline.cad import shell_connect as SC
    from meshpipeline.sandbox import picture_jail as JAIL

    if not JAIL.available()[0]:
        pytest.skip("no jail on this machine")
    d = stepped(tmp_path)
    said = iter(["raise ValueError('no such edge')",
                 "occ = gmsh.model.occ\n"
                 "a, b = (occ.addCurveLoop([OPEN[w][0]]) for w in sorted(OPEN))\n"
                 "assert sorted(WALLS) == ['Mid_1', 'Mid_2'] and PART is None\n"
                 "occ.addPlaneSurface([b, a])"])
    asked = []

    def answer(spot, tried, _pics):
        asked.append((spot, tried))
        return _said({"how": "script", "code": next(said), "why": "a flat step between two tubes"})

    monkeypatch.setattr(S, "ANSWER", [answer])
    S.begin(tmp_path / "s")
    record, more = R._gaps(d, json.loads((d / ms.RECORD_FILE).read_text()), 1.0)
    assert more is None and record["sewn"][0]["open_edges"] == 0 and SC.gaps(d) == []
    assert asked[0][0]["stage"] == "gaps" and asked[0][0]["gaps"][0]["near"][0]["gap_mm"][1] == pytest.approx(1.0, abs=1e-3)
    assert "no such edge" in asked[1][1][-1]["then"]
    assert "2 open edge(s) closed; 128.8 mm2 of surface added: 128.8 mm2 from Mid_" in S.fixes()[-1]["came_back"]


GAP = [{"wall": "Mid_1", "body": "Part_1", "wall_mm": 2.0, "edges": 1, "length_mm": 5.0, "at_mm": [[0.0, 0.0, 0.0]],
        "near": [{"wall": "Mid_2", "gap_mm": [0.0, 1.0]}]}]
STOPS = {"walls": {"stage": "mid-surface"}, "gaps": {"stage": "gaps", "gaps": GAP}, "whole": {"stage": "mesh"}, "face": {"stage": "faces"},
         "lone face": {"stage": "faces", "only_face": True}, "hole": {"stage": "faces", "rest_is_meshed": True}}


@pytest.mark.parametrize("name", STOPS)
@pytest.mark.parametrize("open_", [[], GAP])
def test_every_tool_of_a_sheet_is_told_at_every_stop(monkeypatch, name, open_):
    """Opus judges, not our code: each step's tools and those of the steps before it, script always one that can run; what
    cannot run says why, and is refused in the same words."""
    monkeypatch.setitem(S.STATE, "gaps", open_)
    spot = {**STOPS[name], "why": "it stopped", "faces": [], "cad_faces": [], "at_mm": [], "mm_per_unit": 1.0}
    mine, before = S.ways(spot), S.earlier(spot)
    assert mine["script"].needs == ("code",) and not mine["script"].cannot
    kinds = [bool(w.cannot) for n, w in mine.items() if n != "give_up"]
    assert kinds == sorted(kinds), "those that can run come first"
    have = set(mine) | {n for code, raw in before.values() for n in code.ways(raw)}
    assert have >= {"walls": {"walls"}, "gaps": {"walls", "script", "leave_out"}}.get(name, set(S.OWN) - {"one_by_one"}), name      # (that one is of a mix's solid parts alone)
    told = S.FX.told(spot, S.step(spot), mine, [], {n: c.ways(r) for n, (c, r) in before.items()})
    for step, (code, raw) in {S.step(spot): (S, spot), **before}.items():
        for how, w in code.ways(raw).items():
            there = told if step == told["step"] else told["earlier_steps"][step]
            assert how in there["ways"] or there["ways_not_now"][how] == w.cannot
            if w.cannot:
                assert w.cannot in S.wrong({"how": how, "step": step, "why": "w"}, spot)
    if name not in ("walls", "gaps"):
        assert ("script" in told["earlier_steps"][S.step({"stage": "gaps"})]["ways"]) == bool(open_)


def test_gaps_opus_leaves_do_not_end_the_run(monkeypatch, tmp_path):
    from tests.unit.cad.test_shell_connect import stepped

    d = stepped(tmp_path)
    before = (d / ms.SURFACE_FILE).read_bytes()
    for said in ({"how": "leave_out", "why": "the metal ends there"}, {"how": "give_up", "why": "nothing"}):
        monkeypatch.setattr(S, "ANSWER", [lambda *a, said=said: _said(said)])
        S.begin(tmp_path / "s")
        record, more = R._gaps(d, json.loads((d / ms.RECORD_FILE).read_text()), 1.0)
        assert more is None and record["sewn"][0]["open_edges"] == 2
    assert (d / ms.SURFACE_FILE).read_bytes() == before


# ------------------------------------------------------------------------------------------------ how long, how often
SPOT = {"key": "k", "stage": "faces", "why": "stopped", "faces": ["Mid_1"], "cad_faces": [], "at_mm": []}


def _says(monkeypatch, tmp_path, answers):
    """Opus answers these in turn; what it was told each time."""
    told = []

    def answer(spot, tried, _pics):
        told.append(spot.get("your_last_answer"))
        return _said(answers[len(told) - 1])

    monkeypatch.setattr(S, "ANSWER", [answer])
    S.begin(tmp_path)
    return told


def test_opus_is_asked_again_for_as_long_as_its_answers_are_new(monkeypatch, tmp_path):
    bad = [{"how": "again"}, {"how": "merge"}, {"how": "polish"}, {"how": "script", "code": " "}, None]
    good = {"how": "close", "why": "smaller than an element"}
    told = _says(monkeypatch, tmp_path, [*bad, good])
    assert S.ask(dict(SPOT)) == {**_said(good), "how": "fill"}
    assert len(told) == 6 and told[0] is None and all(told[1:])       # (each time told what was wrong)


def test_the_same_useless_answer_again_ends_it(monkeypatch, tmp_path):
    told = _says(monkeypatch, tmp_path, [{"how": "again"}, {"how": "merge"}, {"how": "again"}])
    with pytest.raises(S.GivenUp, match="again here needs"):
        S.ask(dict(SPOT))
    assert len(told) == 3


def test_a_try_that_failed_is_told_once_then_ends(monkeypatch, tmp_path):
    fill, other = {"how": "close", "why": "x"}, {"how": "again", "by": "delaunay", "why": "x"}
    told = _says(monkeypatch, tmp_path, [fill, fill, other, fill, fill])
    assert S.ask(dict(SPOT))["how"] == "fill"
    assert S.ask(dict(SPOT))["mesher"] == "delaunay"                                  # (told, then something new)
    with pytest.raises(S.GivenUp, match="tried here already"):
        S.ask(dict(SPOT))
    assert len(told) == 5


def _model(monkeypatch, tmp_path, replies):
    from meshpipeline.engines import shell_ai_fix as SAF

    calls = []

    async def call(**kw):
        calls.append(kw)
        r = replies[len(calls) - 1]
        return await r() if callable(r) else r

    monkeypatch.setattr(S, "ANSWER", [None])
    monkeypatch.setattr(SAF, "asker", lambda: call)
    monkeypatch.setattr(S, "AGAIN_S", 0.01)
    S.begin(tmp_path)
    return calls


def _reply(args=None, marker="", why=""):
    from meshpipeline.contracts.model_inference import ModelRoundResult, ProviderAttemptInfo, ToolCallRequest

    calls = () if args is None else (ToolCallRequest(id="1", name="fix_spot", arguments=json.dumps(_said(args))),)
    return ModelRoundResult(tool_calls=calls, failure_marker=marker, provider=ProviderAttemptInfo(category=str(getattr(why, "value", why))))


def test_a_build_is_never_taken_for_stuck_while_opus_thinks(monkeypatch, tmp_path):
    # (engineer/routes/base.run_watched stops a build when neither its log nor its folder changes)
    import asyncio

    from meshpipeline.engineer.routes import base as B

    seen = []

    async def slow():
        for _ in range(4):
            await asyncio.sleep(0.3)
            seen.append(B._progress(tmp_path / "build.log", tmp_path))
        return _reply({"how": "close", "why": "x"})

    monkeypatch.setattr(S, "HOLD_BEAT_S", 0.05)
    _model(monkeypatch, tmp_path, [slow])
    assert S.ask(dict(SPOT))["how"] == "fill"
    assert len(set(seen)) == 4, "something in the build's folder is new at every look"


def test_opus_out_of_reach_is_asked_again_and_a_request_at_fault_is_not(monkeypatch, tmp_path):
    from meshpipeline.adapters.model_inference.failure_markers import marker_for
    from meshpipeline.contracts.model_routing import FailureCategory as C

    # (a used-up limit and a refused key pass by themselves too: engineer/reach)
    away = (C.RATE_LIMIT, C.TIMEOUT, C.CONNECTION, C.OVERLOAD, C.AUTH)
    down = [_reply(marker=marker_for("shell_fixer", c), why=c) for c in away]
    calls = _model(monkeypatch, tmp_path, [*down, _reply({"how": "close", "why": "x"})])
    assert S.ask(dict(SPOT))["how"] == "fill" and len(calls) == 6
    calls = _model(monkeypatch, tmp_path, [_reply(marker=marker_for("shell_fixer", C.INVALID_REQUEST), why=C.INVALID_REQUEST)])
    with pytest.raises(S.GivenUp, match="could not be asked"):
        S.ask(dict(SPOT))
    assert len(calls) == 1


# ------------------------------------------------------------------------------------------------ any size of part
@pytest.mark.parametrize("scale", [0.01, 1.0, 100.0])
def test_a_hole_is_closed_the_same_on_a_part_of_any_size(tmp_path, scale):
    mesh, box = _grid(without=lambda i, j: i in (2, 3) and j in (2, 3)), [scale * v for v in (2, 4, 2, 4)]
    mesh.xyz = mesh.xyz * scale
    before = (len(mesh.quads), mesh.n_elements)
    face = _face(tmp_path, *box)
    spot = S.face_spot(RECORD, centre=[0.5 * (box[0] + box[1]), 0.5 * (box[2] + box[3]), 0.0],
                       area=(box[1] - box[0]) * (box[3] - box[2]), mid="Mid_1", why="it stopped", mm=1.0)
    assert S.close(mesh, face, RECORD, spot, {"how": "fill", "why": "small"}) == ""
    assert len(mesh.quads) == before[0] and mesh.n_elements > before[1]


def test_two_small_faces_side_by_side_are_two_spots_and_a_face_redrawn_is_still_one(tmp_path):
    S.begin(tmp_path)

    def key(at, area):
        return S.face_spot({}, centre=[at, 0.0, 0.0], area=area, mid="Mid_1", why="", mm=1.0)["key"]
    one = key(0.500, 1e-6)
    assert key(0.503, 1e-6) != one                    # (3 micrometres apart, 1 across)
    assert key(0.50001, 1.01e-6) == one


def test_a_job_that_moves_is_never_stopped_and_one_that_stands_still_is(monkeypatch, tmp_path):
    import sys as _sys

    def run(body, name):
        d = tmp_path / name
        d.mkdir()
        fake = d / "py.sh"
        fake.write_text("#!/bin/bash\n" + body)
        fake.chmod(0o755)
        monkeypatch.setattr(_sys, "executable", str(fake))
        return S._apart("edges", {}, d)
    monkeypatch.setattr(S, "QUIET_S", 1.0)
    assert run('for i in 1 2 3 4 5 6; do sleep 0.4; touch "$5"; done', "moves") == (True, "")
    ok, why = run("exec sleep 30", "still")
    assert not ok and "stood still" in why


def test_opus_is_told_when_there_is_no_picture(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(S, "ANSWER", [lambda spot, tried, pics: seen.append((spot, pics)) or _said({"how": "close", "why": "x"})])
    S.begin(tmp_path)
    monkeypatch.setattr(S, "_pictures", DRAWN)
    monkeypatch.setattr(S, "_apart", lambda *a: (False, "it stood still for 120 s"))
    brep = tmp_path / "s.brep"
    brep.write_text("x")
    S.ask({**SPOT, "at_mm": [[0, 0, 0]]}, brep)
    assert seen[0][1] == [] and "stood still" in seen[0][0]["pictures"]


def test_a_face_that_is_slow_where_all_are_slow_is_not_stuck(monkeypatch, tmp_path):
    from meshpipeline.engines.gmsh import shell_adapter as sa

    monkeypatch.setattr(S, "ANSWER", [lambda *a: None])
    S.begin(tmp_path)
    (tmp_path / "face_planned.json").write_text(json.dumps({"3": 10}))
    assert sa._face_stuck(tmp_path, 3, 61.0)
    assert not sa._face_stuck(tmp_path, 3, 61.0, slowest=40.0) and sa._face_stuck(tmp_path, 3, 121.0, slowest=40.0)
    # the seconds a busy machine kept it waiting are not its own; a process that does nothing is still caught
    monkeypatch.setattr(sa, "_cpu_s", lambda pid: 30.0)
    assert sa._worked_s({"pid": 1, "cpu_at": 10.0}, 100.0) == 20.0
    assert sa._worked_s({"pid": 1, "cpu_at": 30.0}, sa.STALL_S + 1) == sa.STALL_S + 1
    assert sa._worked_s({"pid": 1}, 100.0) == 100.0


def test_every_gap_is_told_with_what_the_joins_said():
    gaps = [{"wall": "Mid_1", "wall_mm": 2.0, "body": "P", "edges": 120, "length_mm": 9.0,
             "at_mm": [[float(i), 0.0, 0.0] for i in range(120)], "near": []}]
    spot = S.gaps_spot(gaps, 1.0, ["P: a general join: 1 grown patch(es) left out"])
    assert "120 edge(s)" in spot["why"] and len(spot["gaps"][0]["at_mm"]) == 120 == len(spot["places"])
    assert "left out" in spot["joins"][0] and len(gaps[0]["at_mm"]) == 120


def _three(tmp: Path) -> tuple[Path, list[str]]:
    """A surface of three faces, the last a ring closed on itself."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    flat = [ms._faces(S._read(_face(tmp, x, x + 5, 0, 5)))[0] for x in (0, 5)]
    ring = ms._faces(BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(30, 0, 0), gp_Dir(0, 0, 1)), 4.0, 9.0).Shape())[0]
    out = tmp / "three.brep"
    BRepTools.Write_s(ms._compound([*flat, ring]), str(out))
    return out, ["Mid_1", "Mid_2", "Mid_3"]


def test_every_face_gmsh_cannot_read_is_found_at_once_and_each_is_asked_about(tmp_path, monkeypatch):
    # (gmsh stops reading at the first; the ones after it, each read alone, are told with it)
    import gmsh as G

    brep, owners = _three(tmp_path)
    faces = ms._faces(S._read(brep))
    facts = [{"centroid": S.place(f)[0], "area": S.place(f)[1]} for f in faces]
    monkeypatch.setattr(S, "on", lambda: True)
    monkeypatch.setattr(SA, "_WATCH_DIR", [str(tmp_path)])
    alone: list[int] = []

    def read(gmsh, _brep, which):
        alone.extend(which)
        return which[-1:]

    G.initialize(["-noenv"], readConfigFiles=False)
    try:
        G.option.setNumber("General.Terminal", 0)
        G.model.add("whole")
        # (each face of the surface gmsh can read is read alone too: none of these is broken)
        assert SA._unreadable(G, brep, list(range(len(faces)))) == []
        assert G.model.getCurrent() == "whole"
        monkeypatch.setattr(SA, "_unreadable", read)
        with pytest.raises(SA._Held) as held:
            SA._face_unread(G, [], facts, owners, brep)
    finally:
        G.finalize()
    assert alone == list(range(1, len(faces)))
    assert [f[2] for f in held.value.faces] == ["Mid_1", "Mid_3"]


def test_closed_faces_are_cut_open_once_for_every_try_of_a_mesh(tmp_path, monkeypatch):
    brep, owners = _three(tmp_path)
    made = []
    real = SA.split_closed
    monkeypatch.setattr(SA, "split_closed", lambda *a: made.append(1) or real(*a))
    one = SA._cut_open(Path(brep), owners, tmp_path)
    assert SA._cut_open(Path(brep), owners, tmp_path) == one and len(made) == 1 and one[2] == ""
    assert sorted(one[1]) == ["Mid_1", "Mid_2", "Mid_3", "Mid_3"]      # (the ring in two halves)
    # (a cut that cannot be fused back is not tried again either: the surface as sewn, and why)
    monkeypatch.setattr(SA, "split_closed", lambda *a: (_ for _ in ()).throw(ValueError("would not fuse")))
    other = tmp_path / "other"
    other.mkdir()
    cut, own, note = SA._cut_open(Path(brep), owners, other)
    assert own == owners and "would not fuse" in note and cut.read_bytes() == Path(brep).read_bytes()
    monkeypatch.setattr(SA, "split_closed", lambda *a: pytest.fail("cut again"))
    assert SA._cut_open(Path(brep), owners, other) == (cut, own, note)


def test_the_mesher_that_stopped_is_read_from_gmshs_log_and_not_taken_again(tmp_path):
    log = tmp_path / "gmsh.out"
    for named, by in (("Frontal-Delaunay", "frontal"), ("MeshAdapt", "meshadapt"), ("Delaunay", "delaunay"),
                      ("Packing of Parallelograms", "")):
        log.write_text("Info    : [  0%] Meshing surface 3 (Plane, MeshAdapt)\n"
                       f"Info    : [ 50%] Meshing surface 7 (Cylinder, {named})\nInfo    : 2 self intersections\n")
        assert SA._held_by(tmp_path) == by
    spot = {**_spot(36.0), "stage": "faces", "stopped_by": "frontal"}
    assert "stop again" in S.wrong({"how": "again", "by": "frontal", "why": "x"}, spot)
    assert S.wrong({"how": "again", "by": "meshadapt", "why": "x"}, spot) == ""
    assert S.wrong({"how": "again", "by": "frontal", "size_mm": 0.4, "why": "x"}, spot) == ""


def test_a_merge_under_the_faces_shortest_edge_is_refused_with_that_edge():
    spot = {**_spot(36.0), "stage": "faces", "edges": {"count": 4, "shortest_mm": [0.9, 6.0], "middle_mm": 6.0}}
    no = S.wrong({"how": "merge", "size_mm": 0.5, "why": "x"}, spot)
    assert "0.9 mm" in no and "nothing would be merged" in no
    assert S.wrong({"how": "merge", "size_mm": 1.2, "why": "x"}, spot) == ""


def test_the_elements_of_a_narrow_face_are_told_from_its_neighbours(tmp_path):
    # (a strip 1 mm wide and 40 mm long between two wide ones: a circle of its area takes in 7 mm of its neighbours)
    strip = _face(tmp_path, 0.0, 40.0, 0.0, 1.0)
    mids = np.array([[x, y, 0.0] for x in (1.0, 20.0, 39.0) for y in (-2.0, -0.5, 0.25, 0.75, 1.5)] + [[20.0, 0.5, 2.0]])
    on = S.on_face(strip, (20.0, 0.5, 0.0), 40.0, mids, 0.1)
    assert [bool(v) for v in on] == [y in (0.25, 0.75) for _x in range(3) for y in (-2.0, -0.5, 0.25, 0.75, 1.5)] + [False]


# ------------------------------------------------------------------------------- a step before the mesh, from a face that stopped it
WALLS, GAPS = S.step({"stage": "mid-surface"}), S.step({"stage": "gaps"})


def _stops_once(monkeypatch, tripped: list):
    """The mesher stops at the smallest face of the mid-surface, for as long as `tripped` has fewer than its first number."""
    real, times = SA._mesh_shell_child, tripped.pop(0)

    def child(brep, record, **kw):
        if len(tripped) >= times:
            return real(brep, record, **kw)
        c, area = min((S.place(f) for f in ms._faces(S._read(brep))), key=lambda v: v[1])
        (Path(kw["watch_dir"]) / "surface.brep").write_bytes(Path(brep).read_bytes())
        tripped.append(area)
        return ("trip", ("gmsh", (tuple(c), area, record["surface_faces"][0]), [], "gmsh could not get past this face"))
    monkeypatch.setattr(SA, "_mesh_shell_child", child)


#: the flat ring between the two tubes of `stepped`
STEP_BETWEEN = ("occ = gmsh.model.occ\na, b = (occ.addCurveLoop([OPEN[w][0]]) for w in sorted(OPEN))\n"
                "occ.addPlaneSurface([b, a])")


def _stepped_tube(tmp: Path) -> Path:
    """The part whose walls `stepped` are the middles of: two tubes, 2 mm of metal each, a step of 1 mm between them."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    def tube(r0, r1, z):
        at = gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1))
        return BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(at, r1, 10.0).Shape(), BRepPrimAPI_MakeCylinder(at, r0, 10.0).Shape()).Shape()
    p = tmp / "tubes.brep"
    BRepTools.Write_s(BRepAlgoAPI_Fuse(tube(19.0, 21.0, 0.0), tube(20.0, 22.0, 10.0)).Shape(), str(p))
    return p


def _stepped_run(monkeypatch, tmp_path):
    """A run on two tubes with a step between them whose gap Opus first leaves open; the mesher then stops at a face."""
    from tests.unit.cad.test_shell_connect import stepped
    d = stepped(tmp_path)

    def extract(step, out, *, mm_per_unit, **how):
        for f in (ms.SURFACE_FILE, ms.RECORD_FILE):
            (Path(out) / f).write_bytes((d / f).read_bytes())
        rec = json.loads((d / ms.RECORD_FILE).read_text())
        rec["pairs"] = [{"id": f"Pair_{m['id']}", "thickness_mm": m["thickness_mm"], "size_mm": 10.0} for m in rec["mids"]]
        for m in rec["mids"]:
            m["pair"] = f"Pair_{m['id']}"
            m.setdefault("faces", [])
        (Path(out) / ms.RECORD_FILE).write_text(json.dumps(rec))
        return rec
    monkeypatch.setattr(ms, "extract_file", extract)
    monkeypatch.setattr(R, "KEEP_THICK", False)


def test_a_gap_left_open_is_closed_from_the_face_that_stops_and_the_mesh_goes_on(tmp_path, monkeypatch):
    from meshpipeline.sandbox import picture_jail as JAIL
    if not JAIL.available()[0]:
        pytest.skip("no jail on this machine")
    _stepped_run(monkeypatch, tmp_path)
    _stops_once(monkeypatch, [1])
    asked = _answers(monkeypatch, {"how": "leave_out", "why": "it may end there"},
                     {"how": "script", "step": GAPS, "code": "OPEN['Mid_9']", "why": "no such wall"},
                     {"how": "script", "step": GAPS, "code": STEP_BETWEEN, "why": "one tube after all"})
    rec = R.run(tmp_path / "ws", _stepped_tube(tmp_path), mm_per_unit=1.0)
    assert rec["made"], rec.get("why")
    assert [s["stage"] for s, _t in asked] == ["gaps", "faces", "faces"] and rec["open_edges"] == 0
    assert asked[1][0]["gaps_left_open"][0]["wall"] == "Mid_1" and "Mid_9" in asked[2][0]["why"]
    assert rec["spots"][-1]["stage"] == "gaps" and rec["elements"] > 20


def test_the_walls_are_read_again_from_a_face_that_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(ms, "EXTRACT_DEADLINE_S", 0.0)
    seen, real = [], ms.extract_file
    monkeypatch.setattr(ms, "extract_file", lambda step, out, **how: (seen.append(how), real(step, out, mm_per_unit=1.0))[1])
    _stops_once(monkeypatch, [1])
    _answers(monkeypatch, {"how": "walls", "step": WALLS, "more": {"slivers": False}, "why": "a sliver of the join"})
    rec = R.run(tmp_path / "ws", _plate(tmp_path), mm_per_unit=1.0)
    assert rec["made"], rec.get("why")
    assert [h.get("slivers") for h in seen] == [None, False]


def test_a_script_draws_the_mid_surface_from_a_face_that_stops_and_is_told_what_failed(tmp_path, monkeypatch):
    from meshpipeline.sandbox import picture_jail as JAIL
    if not JAIL.available()[0]:
        pytest.skip("no jail on this machine")
    monkeypatch.setattr(ms, "EXTRACT_DEADLINE_S", 0.0)
    _stops_once(monkeypatch, [9])
    draw = ("gmsh.model.occ.addRectangle(0, 0, 1.0, 100, 60)\ngmsh.model.occ.synchronize()\n"
            "gmsh.option.setNumber('Mesh.MeshSizeMax', 10)\ngmsh.model.mesh.generate(2)")
    asked = _answers(monkeypatch, {"how": "script", "step": WALLS, "code": "raise ValueError('no wall')", "why": "x"},
                     {"how": "script", "step": WALLS, "code": draw, "why": "one flat wall"})
    rec = R.run(tmp_path / "ws", _plate(tmp_path), mm_per_unit=1.0)
    assert rec["made"], rec.get("why")
    assert "could not get past this face. the script stopped" in asked[1][0]["why"] and "no wall" in asked[1][0]["why"]
    assert len(asked) == 2 and rec["elements"] >= 60 and rec["walls_mm"] == [2.0]


def test_a_mesh_that_names_no_face_is_meshed_by_a_script_on_the_mid_surface_itself(tmp_path, monkeypatch):
    from meshpipeline.sandbox import picture_jail as JAIL
    if not JAIL.available()[0]:
        pytest.skip("no jail on this machine")
    monkeypatch.setattr(ms, "EXTRACT_DEADLINE_S", 0.0)
    monkeypatch.setattr(SA, "_mesh_shell_child", lambda *a, **k: ("error", "ValueError: it went wrong all over", None))
    asked = _answers(monkeypatch, {"how": "size", "size_mm": 5.0, "why": "finer"},
                     {"how": "script", "code": "gmsh.option.setNumber('Mesh.MeshSizeMax', 10)\ngmsh.model.mesh.generate(2)", "why": "plain sizes"})
    rec = R.run(tmp_path / "ws", _plate(tmp_path), mm_per_unit=1.0)
    assert rec["made"], rec.get("why")
    assert asked[0][0]["stage"] == "mesh" and "did not say which face" in asked[1][0]["your_last_answer"]
    assert rec["elements"] >= 60 and rec["walls_mm"] == [2.0]


def test_a_face_left_out_goes_back_in_when_its_hole_cannot_be_closed(sheet, tmp_path, monkeypatch):  # noqa: F811
    from tests.unit.engines.test_shell_face_watch import _run
    _stops_once(monkeypatch, [1])
    monkeypatch.setattr(S, "close", lambda *a: "it has two edge loops")
    asked = _answers(monkeypatch, {"how": "close", "why": "small"}, {"how": "again", "by": "meshadapt", "why": "awkward"})
    S.begin(tmp_path)
    rec, _q = _run(tmp_path / "ws", sheet)
    assert rec["made"], rec.get("why")
    assert asked[1][0]["rest_is_meshed"] and "two edge loops" in asked[1][0]["why"] and len(asked) == 2
    assert not SA._FACE_FATE["out"] and not SA._FACE_FATE["fill"]
    assert not (rec["quality"].get("face_watch") or {}).get("left_out")


def test_a_fault_of_our_own_check_is_said_and_the_answer_is_not_counted(monkeypatch, tmp_path):
    def broke(*_a):
        raise TypeError("'NoneType' object is not iterable")
    monkeypatch.setattr(S, "_close", broke)
    monkeypatch.setitem(S.STATE, "tries", [{"spot": "k", "how": "script"}])
    said = S.close(None, tmp_path, {}, {}, {"how": "script"})
    assert "our own check of it broke (TypeError: 'NoneType' object is not iterable)" in said and "not judged" in said
    assert S.STATE["tries"][-1]["judged"] is False


def test_a_check_of_ours_that_breaks_twice_on_one_answer_does_not_ask_for_ever(monkeypatch, tmp_path):
    def broke(*_a):
        raise TypeError("'float' object is not callable")
    monkeypatch.setattr(S, "_close", broke)
    asked = _answers(monkeypatch, {"how": "leave_out", "why": "too small to matter"})
    S.begin(tmp_path)
    spot = {"stage": "faces", "why": "it stops", "faces": ["Mid_1"], "cad_faces": [], "parts": [], "at_mm": [[0.0, 0.0, 0.0]], "key": "k"}
    said = []
    with pytest.raises(S.GivenUp):
        while len(asked) < 12:
            a = S.ask(spot)
            said.append(S.close(None, tmp_path, {}, spot, a))
            spot = {**spot, "why": f"the face is still not meshed: {said[-1]}"}
    assert len(said) == 2 and "may be given again" in said[0] and "cannot be used here" in said[1]
    assert "fault" not in S.fixes()[0]
    S.begin(None)


def test_new_elements_that_run_over_a_hole_of_the_face_are_told_where():
    turn = np.linspace(0.0, 2 * np.pi, 200, endpoint=False)
    square = np.array([[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0]], float)
    sides = np.stack([square, np.roll(square, -1, axis=0)], axis=1)
    hole = np.column_stack([5 + 2 * np.cos(turn), 5 + 2 * np.sin(turn), 0 * turn])
    near = np.vstack([hole, *(a + (b - a) * np.linspace(0, 1, 50)[:, None] for a, b in sides)])
    said = S._own_edges(near, sides)
    assert "run over it" in said and "up to 3.59 mm away" in said, said
    ring = np.array([[5 + 2 * np.cos(t), 5 + 2 * np.sin(t), 0] for t in np.linspace(0, 2 * np.pi, 8, endpoint=False)])
    assert S._own_edges(near, np.concatenate([sides, np.stack([ring, np.roll(ring, -1, axis=0)], axis=1)])) == ""


def test_new_quads_and_triangles_are_turned_as_the_shell_round_them():
    from types import SimpleNamespace
    shell = SimpleNamespace(quads=np.array([[0, 1, 5, 4]]), trias=np.zeros((0, 3), int))
    # (a quad beside the shell turned the wrong way, and a triangle behind it that touches the quad alone)
    tris, quads = S._wound(shell, np.array([[2, 3, 6]]), np.array([[1, 5, 6, 2]]))
    way = {(int(a), int(b)) for e in (*quads, *tris, *shell.quads) for a, b in zip(e, np.roll(e, -1), strict=True)}
    assert len(way) == 4 + 4 + 3


def test_the_opus_at_a_stop_reads_the_chat_and_the_builds_commands(tmp_path):
    from meshpipeline.engineer.routes import sheet_fea
    (tmp_path / "session.json").write_text(json.dumps({"chat": [{"role": "user", "text": "keep the rib whole, 3 mm please"},
                                                                 {"role": "assistant", "text": "It is on the card."}]}))
    S.CHAT[0] = sheet_fea._chat(tmp_path)
    S.SET[:] = [{"op": "size", "where": ["all"], "size_mm": 3.0}]
    try:
        said = S._messages(_spot(40.0), [], [])[1]["content"][0]["text"]
    finally:
        S.CHAT[0], S.SET[:] = "", []
    assert "USER: keep the rib whole, 3 mm please" in said and '"size_mm": 3.0' in said and "THE STOP" in said
    assert sheet_fea._chat(tmp_path / "none") == ""
