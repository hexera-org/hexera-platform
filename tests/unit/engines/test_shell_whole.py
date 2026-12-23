# Responsibility: Verify Opus's own shell mesh where nothing stands round the spot (engines/shell_whole): a surface of one
# face filled or scripted, a part whose mid-surface could not be made scripted from its metal and delivered by the run, and
# what is refused with why: a mesh off the middle, walls missing, the part's own faces.
# Boundaries: small plates built here; the engineer's answers are given by the tests (shell_spot.ANSWER); the scripts run in
# the real jail (skipped where this machine has none).
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("OCP.BRepPrimAPI")

from tests.unit.engines.test_shell_spot import RECORD, _answers, _face, _plate, _quiet  # noqa: E402, F401

from meshpipeline.cad import midsurface as ms  # noqa: E402
from meshpipeline.engines import shell_run as R  # noqa: E402
from meshpipeline.engines import shell_spot as S  # noqa: E402
from meshpipeline.engines import shell_whole as W  # noqa: E402
from meshpipeline.engines.gmsh import shell_adapter as SA  # noqa: E402
from meshpipeline.sandbox import picture_jail as JAIL  # noqa: E402

jailed = pytest.mark.skipif(not JAIL.available()[0], reason="no jail on this machine")
SETTINGS = ("gmsh.option.setNumber('Mesh.MeshSizeMax', 10)\ngmsh.option.setNumber('Mesh.Algorithm', 8)\n"
            "gmsh.option.setNumber('Mesh.RecombineAll', 1)\n")
QUADS = SETTINGS + "gmsh.model.mesh.generate(2)\n"


def sheet_at(z: float, dx: float = 100.0) -> str:
    return f"gmsh.model.occ.addRectangle(0, 0, {z}, {dx}, 60)\ngmsh.model.occ.synchronize()\n{QUADS}"


def _lone(tmp_path, a) -> object:
    face = _face(tmp_path, 0, 50, 0, 30)
    spot = {**S.face_spot(RECORD, centre=(25.0, 15.0, 0.0), area=1500.0, mid="Mid_1", why="it stopped", mm=1.0),
            **S.edges_of(face, (25.0, 15.0, 0.0), 1500.0, 1.0)}
    assert spot["only_face"] and not S.ways(spot)["script"].cannot
    assert S.wrong({"how": "leave_out"}, spot)
    return spot, face, W.alone(face, RECORD, spot, a)


def test_a_surface_of_one_face_is_filled_over_its_own_edges(tmp_path):
    spot, _face_, mesh = _lone(tmp_path, {"how": "fill", "size_mm": 5.0, "why": "nothing else holds"})
    assert "size_mm" in S.wrong({"how": "close"}, spot)
    assert S.own({"how": "close", "size_mm": 5.0, "why": "x"}, spot)["size_mm"] == 5.0
    assert len(mesh.trias) == 2 * (50 + 30) / 5 - 2 and not len(mesh.quads)
    assert W._areas(mesh.xyz, mesh.trias).sum() == pytest.approx(1500.0)
    assert set(mesh.groups) == {"Mid_1", "Part_1"} and (mesh.wall == 2.0).all()


@jailed
def test_a_surface_of_one_face_is_meshed_by_a_script(tmp_path):
    # (settings alone leave the face empty: that is a script that looked, told as such and no mesh)
    assert "left every one of its FACES empty" in _lone(tmp_path, {"how": "script", "code": SETTINGS, "why": "x"})[2]
    _spot, _f, mesh = _lone(tmp_path, {"how": "script", "code": QUADS, "why": "x"})
    assert isinstance(mesh, W.ShellMesh), mesh
    assert len(mesh.quads) >= 15 and len(mesh.mid) == mesh.n_elements
    assert W._areas(mesh.xyz, mesh.quads).sum() + W._areas(mesh.xyz, mesh.trias).sum() == pytest.approx(1500.0)


@jailed
def test_a_face_that_is_the_whole_surface_is_delivered_by_the_run(tmp_path, monkeypatch):
    monkeypatch.setattr(ms, "EXTRACT_DEADLINE_S", 0.0)

    def child(brep, record, **kw):
        f = ms._faces(S._read(brep))[0]
        (Path(kw["watch_dir"]) / "surface.brep").write_bytes(Path(brep).read_bytes())
        c, area = S.place(f)
        return ("trip", ("gmsh", (tuple(c), area, record["surface_faces"][0]), [], "gmsh could not get past this face"))
    monkeypatch.setattr(SA, "_mesh_shell_child", child)
    asked = _answers(monkeypatch, {"how": "script", "code": "raise ValueError('no')", "why": "x"},
                     {"how": "script", "code": QUADS, "why": "its own mesh"})
    rec = R.run(tmp_path / "ws", _plate(tmp_path), mm_per_unit=1.0)
    assert rec["made"], rec.get("why")
    assert rec["quads"] >= 60 and rec["walls_mm"] == [2.0]
    assert "no" in asked[1][0]["why"] and rec["quality"]


def _no_mid_surface(monkeypatch):
    monkeypatch.setattr(ms, "EXTRACT_DEADLINE_S", 0.0)
    monkeypatch.setattr(ms, "offset_skins", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no C1 surface")))


@jailed
def test_a_part_with_no_mid_surface_is_meshed_from_its_metal_by_a_script(tmp_path, monkeypatch):
    _no_mid_surface(monkeypatch)
    bad = {"off": sheet_at(0.5), "short": sheet_at(1.0, 60.0), "outside": sheet_at(5.0), "skin": "pass"}
    asked = _answers(monkeypatch, *({"how": "script", "code": c, "why": k} for k, c in bad.items()),
                     {"how": "script", "code": sheet_at(1.0), "why": "one plate, halfway"})
    rec = R.run(tmp_path / "ws", _plate(tmp_path), mm_per_unit=1.0)
    assert rec["made"], rec.get("why")
    assert rec["quads"] >= 60 and rec["walls_mm"] == [2.0] and rec["parts"]
    said = [t["then"] for t in asked[-1][1]]
    assert "off the middle of its 2 mm wall" in said[0] and "walls are missing" in said[1]
    assert "not inside the metal" in said[2] and "no surface stands that is not the part's own" in said[3]
    assert [f["how"] for f in rec["spots"]] == ["script"] * 5


@jailed
def test_two_walls_that_meet_and_a_part_in_another_unit_are_measured_right(tmp_path):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt

    # an angle in metres: a floor 3 mm thick and a side 2 mm thick standing on its edge
    k = 1e-3
    part = BRepAlgoAPI_Fuse(BRepPrimAPI_MakeBox(100 * k, 60 * k, 3 * k).Shape(),
                            BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), 2 * k, 60 * k, 50 * k).Shape()).Shape()
    BRepTools.Write_s(part, str(tmp_path / "p.brep"))
    code = ("o = gmsh.model.occ\na = o.addRectangle(1, 0, 1.5, 99, 60)\n"
            "b = o.addPlaneSurface([o.addCurveLoop([o.addLine(*x) for x in (lambda p: zip(p, p[1:] + p[:1]))("
            "[o.addPoint(*q) for q in ((1, 0, 1.5), (1, 60, 1.5), (1, 60, 50), (1, 0, 50))])])])\n"
            "o.fragment([(2, a)], [(2, b)])\no.synchronize()\n" + QUADS)
    spot = {"stage": "mid-surface", "why": "no walls", "mm_per_unit": 1000.0}
    got = W.from_part(tmp_path / "p.brep", spot, {"how": "script", "code": code, "why": "x"}, ms.solid_record(part, "x"))
    assert not isinstance(got, str), got
    mesh, rec = got
    assert sorted(m["thickness_mm"] for m in rec["mids"]) == [2.0, 3.0]
    assert {b["verdict"] for b in rec["bodies"]} == {"shell"} and len(mesh.wall) == mesh.n_elements
    free = [1 for els in _shared(mesh).values() if els == 1]
    assert sum(1 for v in _shared(mesh).values() if v == 2) and len(free) < 60      # (joined along the corner)
    assert np.isfinite(mesh.xyz).all() and mesh.xyz[:, 0].max() == pytest.approx(100.0)
    # (the mesh's own size, not the part's 100 x 60 x 50: no node is left of what the script was given)
    assert np.ptp(mesh.xyz, axis=0) == pytest.approx([99.0, 60.0, 48.5])


def _shared(mesh) -> dict:
    n: dict = {}
    for e in (*mesh.quads.tolist(), *mesh.trias.tolist()):
        for a, b in zip(e, [*e[1:], e[0]], strict=True):
            n[(min(a, b), max(a, b))] = n.get((min(a, b), max(a, b)), 0) + 1
    return n
