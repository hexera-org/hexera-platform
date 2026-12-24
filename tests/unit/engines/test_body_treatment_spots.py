# Responsibility: Verify that a mix asks Opus where a step of it stops (engines/shell_spot): the solid parts at another size,
#   by a script or as sheet, the thin parts under their own names; and that a run Opus cannot be asked from does as before.
# Boundaries: a plate with a block on it, built here; the answers are given by the tests (shell_spot.ANSWER).
from __future__ import annotations

import pytest

pytest.importorskip("OCP.BRepPrimAPI")

from tests.unit.engines.test_shell_spot import _answers  # noqa: E402

from meshpipeline.contracts import model_spec as MS  # noqa: E402
from meshpipeline.engines import body_treatment as BT  # noqa: E402
from meshpipeline.engines import mixed_run  # noqa: E402
from meshpipeline.engines import shell_spot as S  # noqa: E402
from meshpipeline.sandbox import picture_jail as JAIL  # noqa: E402

TETS = "gmsh.option.setNumber('Mesh.MeshSizeMax', 6)\ngmsh.model.mesh.generate(3)\n"


def _run(tmp_path, solid="Part_2"):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt

    from meshpipeline.cad import midsurface as ms
    path = tmp_path / "mix.brep"
    BRepTools.Write_s(ms._compound([BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), 60.0, 40.0, 2.0).Shape(),
                             BRepPrimAPI_MakeBox(gp_Pnt(20, 10, 2), 20.0, 20.0, 20.0).Shape()]), str(path))
    spec = MS.empty()
    spec["bodies"] = {"Part_1": {"treatment": "shell"}, solid: {"treatment": "solid"}}
    ws = tmp_path / "ws"
    ws.mkdir()
    return BT.run(ws, path, mm_per_unit=1.0, spec=spec)


def _stops(monkeypatch, times=1):
    """The solid mesher stops `times` times, then works; the sizes it was asked for."""
    real, sizes = mixed_run._solid_mesh, []

    def mesh(shape, ws, requirements=None, **more):
        sizes.append(((requirements or {}).get("sizes") or {}).get("global_mm"))
        if len(sizes) <= times:
            raise ValueError("a face crosses itself")
        return real(shape, ws, requirements, **more)
    monkeypatch.setattr(mixed_run, "_solid_mesh", mesh)
    return sizes


def test_solid_parts_that_stop_are_meshed_as_opus_says(tmp_path, monkeypatch):
    sizes = _stops(monkeypatch)
    asked = _answers(monkeypatch, {"how": "size", "size_mm": 7.0, "why": "finer than the crossing"})
    rec = _run(tmp_path)
    assert rec["made"], rec.get("why")
    spot = asked[0][0]
    assert spot["stage"] == "solid parts" and "crosses itself" in spot["why"] and spot["kept"]
    assert sizes == [None, 7.0] and rec["kept_solid"]["bodies"] == ["Part_2"]
    assert [s["how"] for s in rec["spots"]] == ["remesh"] and S.STATE["out"] is None


@pytest.mark.skipif(not JAIL.available()[0], reason="no jail on this machine")
def test_solid_parts_take_a_script(tmp_path, monkeypatch):
    _stops(monkeypatch)
    _answers(monkeypatch, {"how": "script", "code": TETS, "why": "its own mesh"})
    rec = _run(tmp_path)
    assert rec["made"], rec.get("why")
    assert rec["kept_solid"]["counts"]["solid_elements"] > 100 and rec["ties_by_body"]["Part_2"] > 0


def test_solid_parts_have_their_faces_meshed_one_at_a_time_when_opus_says_so(tmp_path, monkeypatch):
    from meshpipeline.engines import determinism
    from meshpipeline.engines.gmsh import fea_adapter
    monkeypatch.setattr(determinism, "_GMSH_THREADS", 4)
    seen = []
    real = fea_adapter.apply_global_options
    monkeypatch.setattr(fea_adapter, "apply_global_options", lambda g, run: (seen.append(fea_adapter.mesh_threads(run)), real(g, run))[1])
    _stops(monkeypatch)
    asked = _answers(monkeypatch, {"how": "one_by_one", "why": "two at once broke it"})
    rec = _run(tmp_path)
    assert rec["made"], rec.get("why")
    assert asked[0][0]["faces_meshed_at_once"] == 4 and seen and set(seen) == {1}
    assert fea_adapter.mesh_threads({}) == 4, "the machine's own again after it"


def test_solid_parts_are_made_sheet_only_when_opus_says_so(tmp_path, monkeypatch):
    _stops(monkeypatch, times=9)
    _answers(monkeypatch, {"how": "as_sheet", "why": "nothing else holds"})
    rec = _run(tmp_path)
    assert "could not be meshed as a solid" in rec["words"] and "kept_solid" not in rec


def test_opus_with_nothing_more_to_try_ends_the_build_with_the_reason(tmp_path, monkeypatch):
    _stops(monkeypatch, times=9)
    _answers(monkeypatch, {"how": "give_up", "why": "its faces cross"})
    rec = _run(tmp_path)
    assert not rec["made"] and "its faces cross" in rec["stopped"]


def test_without_opus_nothing_makes_them_sheet_and_the_build_says_why(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "on", lambda: False)
    _stops(monkeypatch, times=9)
    rec = _run(tmp_path)
    assert not rec["made"] and "a face crosses itself" in rec["stopped"]


def test_every_tool_of_the_mesh_is_told_where_its_solid_parts_stop(monkeypatch, tmp_path):
    ways = S.ways(S.solid_spot(["the block"], "x"))
    can = [k for k, w in ways.items() if not w.cannot]
    assert can == ["size", "script", "one_by_one", "as_sheet", "give_up"]
    assert "already" in S.ways(S.solid_spot(["the block"], "x", 1))["one_by_one"].cannot
    assert set(ways) > {*S.ways({"stage": "mid-surface"}), *S.ways({"stage": "gaps"}), *S.ways({"stage": "faces"})}
    assert all("thin parts are meshed already" in w.cannot for k, w in ways.items() if k not in can)
