# Responsibility: PARTS THAT CANNOT BE JOINED STOP THE BUILD, AND OPUS SAYS WHAT HAPPENS THERE (Areen, 22 Dec: code never works
#   round a failure by itself). A real part the CAD kernel cannot join (a folding chair's rod) through the real route: one
#   stop with every place, every way on it, and the build made once Opus has answered.
# Boundaries: the real gmsh child; the joining itself is tested in test_gmsh_prep_overlap.
from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("gmsh")
pytest.importorskip("OCP")

from meshpipeline.contracts import fix_spot as FX  # noqa: E402
from meshpipeline.engineer import spot as SPOT  # noqa: E402
from meshpipeline.engineer.routes.gmsh_fea import GmshFea  # noqa: E402

CHAIR = Path(__file__).parents[2] / "fixtures/geometry/fea_fold/fc_folding_chair.step"
SIZE = [{"id": "C1", "op": "size", "size_mm": 12.0}]


def _route(run: Path, reading: dict | None = None) -> GmshFea:
    route = GmshFea(CHAIR, threads=2)
    route.reading = dict(reading or {})
    route.scene(run)
    return route


def test_the_build_stops_at_the_join_with_its_places_and_every_way(tmp_path):
    r = _route(tmp_path).build(tmp_path, "b1", SIZE)
    assert not r.ok
    raw = FX.read(tmp_path / "builds" / "b1")
    assert raw["kind"] == "join" and raw["parts"] == ["P2"] and raw["at_mm"] and all("apart_mm" in p and len(p["parts"]) == 2 for p in raw["places"]), raw
    assert not raw["surface_kept"]                       # (it stopped before any face was meshed)
    told = FX.told(raw, "surface", SPOT.ways(raw), [])
    assert {"script", "repair"} <= set(told["ways"]) and "not joined yet" in told["ways_not_now"]["size"]
    assert not SPOT.ways(raw)["script"].cannot


def test_the_build_goes_on_once_opus_has_said_so(tmp_path):
    r = _route(tmp_path, {"apart": ["P2"]}).build(tmp_path, "b1", SIZE)
    assert FX.read(tmp_path / "builds" / "b1") is None or FX.read(tmp_path / "builds" / "b1")["kind"] != "join", r.error
