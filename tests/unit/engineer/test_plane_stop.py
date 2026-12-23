# Responsibility: Verify a flat section stops where it goes wrong and goes on from there (the pipeline's steps 5 to 7 on a 2D model):
#   folded elements, a rim node off its hole and a face the mesher refuses are stops with their places; what is good is kept;
#   a script, a size, another mesher and a change at one place work there and on a finished section.
# Boundaries: real gmsh and the real locked box; the build runs in this process, so that a test can damage a mesh as it is made.
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pytest
from tests.unit.engineer import synthetic_parts as SP
from tests.unit.engineer.test_plane_2d import C, _part

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import plane_spot as PS
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.routes import plane_fea as PF
from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.sandbox import picture_jail

locked = pytest.mark.skipif(not picture_jail.available()[0], reason="no locked box on this machine")
QUADS = {"id": "C9", "op": "elements", "kind": "quads", "order": 1}


class Lab:
    """One part, its scene, and builds made in this process."""

    def __init__(self, tmp: Path, **part):
        self.cad, self.run = _part(tmp, **part), tmp / "run"
        self.route = GmshFea(str(self.cad), 1.0)
        self.scene = json.loads(Path(self.route.scene(self.run)).read_text(encoding="utf-8"))
        self.controls, self.n = [], 0

    def build(self, controls):
        self.n += 1
        out = self.run / "builds" / f"b{self.n}"
        out.mkdir(parents=True)
        self.controls = controls
        job = {"cad": str(self.cad), "unit_to_mm": 1.0, "out": str(out), "controls": controls, "scene": str(self.run / "scene" / "scene.json")}
        (out / "job.json").write_text(json.dumps(job))
        PF._build(job)
        return json.loads((out / "result.json").read_text()), SPOT.read(out), out

    def fixed(self, answer, raw, base=None):
        """Opus's answer to the stop of the last build (or of `base`), as the session makes it a command, built."""
        assert not FX.wrong({**answer, "why": "w"}, PS.ways(raw)), FX.wrong({**answer, "why": "w"}, PS.ways(raw))
        got = {**PS.own(answer, raw), "base": base or f"b{self.n}", "id": f"X{self.n}"}
        return self.build([*[c for c in self.controls if c.get("op") != "script"], got])


def _nodes(out):
    with np.load(out / SPOT.SURFACE) as z:
        return {tuple(p) for p in np.round(z["xyz"].reshape(-1, 3), 9).tolist()}


def _damage(monkeypatch, where, times=1):
    """The section's mesh damaged as it is made: `where(gmsh, face)` moves nodes; only in the first `times` builds."""
    real, left = PS.smooth, [times]

    def smooth(gmsh, faces, triangles):
        real(gmsh, faces, triangles)
        if left[0] and faces:
            left[0] -= 1
            where(gmsh, faces[0])
    monkeypatch.setattr(PS, "smooth", smooth)


def _inside(gmsh, face):
    """One inner node put past its neighbour."""
    tags, xyz, _ = gmsh.model.mesh.getNodes(2, face)
    X = np.reshape(xyz, (-1, 3))
    k = int(np.linalg.norm(X - [30.0, 0.0, X[0][2]], axis=1).argmin())
    far = np.linalg.norm(X - X[k], axis=1)
    near = int(np.argsort(far)[1])
    gmsh.model.mesh.setNode(int(tags[k]), (X[k] + 2.0 * (X[near] - X[k])).tolist(), [])


def _rim(gmsh, face):
    """One node of the hole pushed 1 mm off its circle."""
    for e in SPOT.curves_of(gmsh, [face]):
        if gmsh.model.getType(1, e) == "Circle":
            tags, xyz, _ = gmsh.model.mesh.getNodes(1, e)
            p = np.reshape(xyz, (-1, 3))[0]
            gmsh.model.mesh.setNode(int(tags[0]), (p + [*(p[:2] / np.linalg.norm(p[:2])), 0.0]).tolist(), [])


def test_folded_elements_are_a_stop_with_their_places_and_only_they_are_made_again(tmp_path, monkeypatch):
    _damage(monkeypatch, _inside)
    lab = Lab(tmp_path)
    got, stop, out = lab.build([*C, QUADS])
    assert not got["ok"] and stop["stage"] == PS.STAGE and stop["kind"] == PS.SHAPE and "folded" in stop["why"]
    assert stop["count"] >= 1 and stop["faces"] == [f"F{f}" for f in lab_section(out)] and stop["mesh_kept"] and stop["reach_mm"] > 0
    assert np.linalg.norm(np.array(stop["at_mm"])[:, :2] - [30.0, 0.0], axis=1).max() < 10.0
    was = _nodes(out)
    got, again, out2 = lab.fixed({"how": "improve"}, stop)
    assert got["ok"], got["error"]
    assert again is None and len(was & _nodes(out2)) > 0.8 * len(was)          # (all but the place stands, node for node)
    assert "every other node is where it was" in got["applied"][-1]["note"]
    facts = json.loads((out2 / "mesh_facts.json").read_text())
    assert facts["quality"]["inverted"] == 0
    # (straight sides on an 8 mm hole stand their own sag off it, h^2 / 8r, and no more)
    gap = facts["gap_to_cad"]
    assert gap["max_mm"] == pytest.approx(gap["element_size_at_max_mm"] ** 2 / 64, rel=0.1) and not gap["spots"]


def lab_section(out):
    return json.loads((out / "spot.json").read_text())["faces"] and [int(f[1:]) for f in json.loads((out / "spot.json").read_text())["faces"]]


@pytest.mark.parametrize("answer", [{"how": "size", "size_mm": 2.0}, {"how": "again", "by": "delaunay"}])
def test_a_rim_node_off_the_hole_is_a_stop_that_says_how_far(tmp_path, monkeypatch, answer):
    _damage(monkeypatch, _rim)
    lab = Lab(tmp_path)
    got, stop, _out = lab.build([*C, QUADS])
    assert not got["ok"] and "off the CAD" in stop["why"] and "1 mm" in stop["why"]
    assert any(abs(np.hypot(*p[:2]) - 9.0) < 0.01 for p in stop["at_mm"])
    got, stop, _out = lab.fixed(answer, stop)
    # (the edge itself is off: a new face alone leaves it so, and the stop says it again)
    if answer["how"] == "again":
        assert not got["ok"] and stop["kind"] == PS.SHAPE
        got, stop, _out = lab.fixed({"how": "size", "size_mm": 3.0}, stop)
    assert got["ok"], got["error"]


@locked
def test_a_script_puts_the_good_part_of_the_face_back_and_mends_one_place(tmp_path, monkeypatch):
    _damage(monkeypatch, _inside)
    lab = Lab(tmp_path)
    _got, stop, out = lab.build([*C, QUADS])
    was = _nodes(out)
    code = ("f = FACES[0]\nw = WAS[f]\nx = w['xyz'].copy()\nat = {int(t): i for i, t in enumerate(w['nodes'])}\n"
            f"bad = np.array({stop['at_mm']!r})\n"
            "for _ in range(20):\n    s, n = np.zeros_like(x), np.zeros(len(x))\n"
            "    for kind, conn in w['elements']:\n        k = 4 if kind == 3 else 3\n        q = conn.reshape(-1, k)\n"
            "        for a, b in zip(q.ravel(), np.roll(q, -1, 1).ravel()):\n            for i, j in ((a, b), (b, a)):\n"
            "                if int(i) in at:\n                    s[at[int(i)]] += x[at[int(j)]] if int(j) in at else gmsh.model.mesh.getNode(int(j))[0]\n"
            "                    n[at[int(i)]] += 1\n"
            "    here = np.linalg.norm(x[:, None] - bad[None], axis=2).min(axis=1) < 6.0\n    x[here] = (s / n[:, None])[here]\n"
            "gmsh.model.mesh.addNodes(2, f, w['nodes'], x.ravel())\n"
            "for kind, conn in w['elements']:\n    gmsh.model.mesh.addElementsByType(f, kind, [], conn)\nprint('mended')")
    got, _stop, out2 = lab.fixed({"how": "script", "code": code}, stop)
    assert got["ok"], got["error"]
    assert "mended" in next(r["note"] for r in got["applied"] if r["op"] == PS.OP)
    assert len(was & _nodes(out2)) > 0.8 * len(was)
    # a finished section is changed the same way, from the mesh it kept
    here = lab.route.in_place(lab.run, "b2")
    code_of, raw = here["instead"]
    assert code_of is PS and raw["mesh_kept"] and "script" in PS.ways(raw) and not PS.ways(raw)["improve"].cannot
    before = _nodes(out2)
    got, _stop, out3 = lab.fixed({"how": "size", "size_mm": 1.5, "at_mm": [[30.0, 0.0, 0.0]], "reach_mm": 4.0}, raw)
    assert got["ok"], got["error"]
    row = got["applied"][-1]
    assert row["done"] and "untouched" in row["note"] and len(before & _nodes(out3)) > 0.7 * len(before)


@locked
def test_a_script_that_fails_or_leaves_a_gap_loses_nothing(tmp_path, monkeypatch):
    _damage(monkeypatch, _inside)
    lab = Lab(tmp_path)
    _got, stop, out = lab.build([*C, QUADS])
    got, again, out2 = lab.fixed({"how": "script", "code": "raise ValueError('not so')"}, stop)
    assert not got["ok"] and again["kind"] == PS.FIX and "not so" in again["why"] and _nodes(out2) == _nodes(out)
    lab.controls = lab.controls[:-1]                            # (the session takes a fix that did not run off again)
    gap = "f = FACES[0]\nw = WAS[f]\ngmsh.model.mesh.addNodes(2, f, w['nodes'], w['xyz'].ravel())\n" \
          "kind, conn = w['elements'][0]\ngmsh.model.mesh.addElementsByType(f, kind, [], conn[4:])"
    got, again, _out = lab.fixed({"how": "script", "code": gap}, stop, base="b1")
    assert not got["ok"] and again["kind"] == PS.SHAPE and "meet no neighbour" in again["why"]


def test_a_face_the_mesher_refuses_is_the_stop_and_the_other_faces_are_kept(tmp_path, monkeypatch):
    import gmsh

    from meshpipeline.engineer import surface_cross as CROSS
    cad = tmp_path / "two.step"
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = gmsh.model.occ
    occ.fragment([(3, occ.addBox(0, 0, 0, 30, 20, 3))], [(3, occ.addBox(30, 0, 0, 30, 20, 3))])
    occ.synchronize()
    gmsh.write(str(cad))
    gmsh.finalize()
    lab = Lab.__new__(Lab)
    lab.cad, lab.run, lab.n = cad, tmp_path / "run", 0
    lab.route = GmshFea(str(cad), 1.0)
    lab.route.scene(lab.run)
    real, refused = CROSS.again, []

    def again(g, what):
        faces = [f for d, f in what if d == 2]
        if refused == [] or refused[0] in faces and len(refused) == 1:
            refused[:] = refused or [max(faces)]
            if refused[0] in faces:
                raise RuntimeError(f"Impossible to mesh surface {refused[0]}")
        return real(g, what)
    monkeypatch.setattr(CROSS, "again", again)
    got, stop, _out = lab.build([C[0], C[1]])
    assert not got["ok"] and stop["kind"] == PS.FACE and stop["faces"] == [f"F{refused[0]}"] and "Impossible to mesh" in stop["why"]
    assert len(stop["kept"]) == 2 and stop["surface_kept"] and not stop["mesh_kept"] and PS.ways(stop)["improve"].cannot
    refused.append(0)                                           # (another mesher takes it)
    got, stop, _out = lab.fixed({"how": "again", "by": "meshadapt"}, stop)
    assert got["ok"], got["error"]


@locked
def test_a_part_with_no_section_is_a_stop_whose_script_draws_one(tmp_path):
    lab = Lab(tmp_path, tall=True)
    got, stop, _out = lab.build([C[0], C[1]])
    assert not got["ok"] and stop["kind"] == PS.NO_SECTION and "not one section thick" in stop["why"]
    ways = PS.ways(stop)
    assert not ways["script"].cannot and ways["size"].cannot
    code = ("occ = gmsh.model.occ\na = occ.addRectangle(-50, -20, 0, 100, 40)\nh = occ.addDisk(0, 0, 0, 8, 8)\n"
            "occ.cut([(2, a)], [(2, h)])\nocc.synchronize()")
    got, stop, out = lab.fixed({"how": "script", "code": code}, stop)
    assert got["ok"], got["error"]
    facts = json.loads((out / "mesh_facts.json").read_text())
    assert facts["elements"] > 200 and "drew" in next(r["note"] for r in got["applied"] if r["op"] == PS.OP)


def test_the_count_is_corrected_once_and_said(tmp_path):
    lab = Lab(tmp_path)
    got, _stop, _out = lab.build([*C, {"id": "C8", "op": "count_target", "elements": 2000}])
    assert got["ok"], got["error"]
    row = next(r for r in got["applied"] if r["op"] == "count_target")
    assert "every size was made" in row["note"] and "once" in row["note"] and row["done"]


def test_the_ways_at_every_stop_name_the_script_and_a_place_far_round_needs_its_reach():
    for raw in ({}, {"kind": PS.NO_SECTION}, {"kind": PS.FACE, "faces": ["F1"]}, {"kind": PS.SHAPE, "faces": ["F1"], "mesh_kept": True},
                {"kind": FX.UNFORESEEN}):
        assert not PS.ways(raw)["script"].cannot and "np is numpy" in PS.ways(raw)["script"].says
    with pytest.raises(ValueError, match="reach_mm"):
        PS.own({"how": "improve", "at_mm": [[0, 0, 0]]}, {})
    got = PS.own({"how": "improve"}, {"at_mm": [[1.0, 2.0, 0.0]], "reach_mm": 3.0})
    assert got["how"] == "improve" and got["at_mm"] == [[1.0, 2.0, 0.0]] and got["reach_mm"] == 3.0 and not PS.problems(got)


def test_a_fold_the_mesher_makes_itself_is_found_and_its_place_made_finer_ends_it(tmp_path):
    """Nothing forced: at this plate's own size, with the refinement off, gmsh lays a triangle inside a hole; with that hole
    made finer it does so at another one, the next stop, and the first stays as it was made."""
    lab = Lab.__new__(Lab)
    lab.cad, lab.run, lab.n = SP.plate_with_holes(tmp_path), tmp_path / "run", 0
    lab.route = GmshFea(str(lab.cad), 1.0)
    lab.route.scene(lab.run)
    ask = [{"id": "S", "op": "mesh_as", "where": ["all"], "as": "plane_stress"},
           {"id": "B", "op": "size", "where": ["F1"], "size_mm": 0.7}, {"id": "O", "op": "auto_refinement", "on": False}]
    got, stop, _out = lab.build(ask)
    if got["ok"]:
        pytest.skip("this gmsh lays the plate without a fold")
    places: list = []
    while not got["ok"]:
        assert stop["kind"] == PS.SHAPE and "folded" in stop["why"] and "its face made again" in PS.ways(stop)["size"].says
        assert all(np.linalg.norm(np.subtract(stop["at_mm"][0], p)) > 4.0 for p in places), "the place made finer is folded still"
        places.append(stop["at_mm"][0])
        fix = PS.own({"how": "size", "size_mm": 1.0, "at_mm": [places[-1]], "reach_mm": 4.0}, stop)
        ask.append({"id": f"X{lab.n}", "base": f"b{lab.n}", **fix})
        got, stop, _out = lab.build(ask)
    assert places and got["elements"] > 300


def test_a_stop_where_the_sides_fold_on_the_curves_knows_how_far_round_its_places_to_go():
    X = np.array([[0, 0, 0], [6, 0, 0], [0, 4, 0], [3, 0, 0], [3, 2, 0], [0, 2, 0]], float)
    row = {"corners": 3, "conn": np.arange(6)[None], "face": np.array([2]), "sj": np.array([-0.1])}
    stop = PS.bent(X, [row])
    assert stop.kind == PS.CURVING and stop.size == pytest.approx(52 ** 0.5) and PS.bent(X, [{**row, "sj": np.array([0.4])}]) is None
    raw = {"kind": PS.CURVING, "mesh_kept": True, "faces": ["F2"], "at_mm": stop.at}
    assert PS.ways({**raw, "reach_mm": 9.0})["improve"].needs == () and PS.ways(raw)["improve"].needs == ("reach_mm|where",)
    assert PS.own({"how": "improve"}, {**raw, "reach_mm": 9.0})["reach_mm"] == 9.0


def test_a_finished_section_whose_file_was_lost_can_be_changed_at_a_place(tmp_path):
    lab = Lab(tmp_path)
    got, _stop, out = lab.build(C)
    assert got["ok"] and PS.whole(out)
    lab.route.unforeseen(lab.run, "b1", "its mesh file mesh.msh is empty")
    stop = SPOT.read(out)
    assert stop["stage"] == PS.STAGE and stop["mesh_kept"] and not PS.ways(stop)["improve"].cannot
    (out / SPOT.SURFACE).unlink()
    assert not PS.whole(out)


def test_a_section_mesher_that_dies_is_called_what_it_is(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import base as B
    lab = Lab(tmp_path)

    def dies(_module, _args, *, log, **_k):
        log.write_text("Info    : [  0%] Meshing surface 2 (Plane, Frontal-Delaunay for Quads)\n")
        return B.Ended(-9, "it held 1 GiB of memory at most"), 2.0, ""
    monkeypatch.setattr(B, "run_child", dies)
    r = PF.build(lab.route, lab.run, "b1", C, stall_s=9.0)
    assert not r.ok and "the 2D section's mesher ended by signal 9 (SIGKILL)" in r.error and "sheet" not in r.error
    assert "the 2D section's mesher ended by signal 9" in SPOT.read(lab.run / "builds" / "b1")["why"]


#: what Opus wrote for a rim node off its hole (22 Dec): every node of the hole's edge back on it, with the parameter gmsh gives
BACK_ON = """
import gmsh, numpy as np
for c in gmsh.model.getBoundary([(2, f) for f in FACES], oriented=False):
    if gmsh.model.getType(1, c[1]) == 'Circle':
        tags, xyz, _ = gmsh.model.mesh.getNodes(1, c[1])
        for t, p in zip(tags, np.reshape(xyz, (-1, 3))):
            q, u = gmsh.model.getClosestPoint(1, c[1], p.tolist())
            assert np.allclose(gmsh.model.getValue(1, c[1], list(u)), q, atol=1e-6), (u, q)
            gmsh.model.mesh.setNode(int(t), list(q), list(u))
gmsh.option.setNumber('Mesh.MeshOnlyEmpty', 1)
gmsh.model.mesh.generate(2)
"""


@locked
def test_a_script_puts_a_rim_node_back_on_its_hole_and_ends(tmp_path, monkeypatch):
    _damage(monkeypatch, _rim)
    lab = Lab(tmp_path)
    got, stop, _out = lab.build([*C, QUADS])
    assert not got["ok"] and "the edges stay" not in PS.ways(stop)["size"].says and "nodes on the edges stay" in PS.ways(stop)["again"].says
    t0 = time.monotonic()
    got, _stop_, out = lab.fixed({"how": "script", "code": BACK_ON}, stop)
    assert got["ok"], got["error"]
    assert time.monotonic() - t0 < 60 and json.loads((out / "mesh_facts.json").read_text())["quality"]["inverted"] == 0
