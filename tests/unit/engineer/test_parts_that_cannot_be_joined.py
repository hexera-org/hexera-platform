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
from meshpipeline.engineer import gmsh_prep as PREP  # noqa: E402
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


#: an answer for every way offered at this stop that code carries out by itself (a script is Opus's own; a repair ends the run)
ANSWERS = {"apart": {"parts": ["P2"]}}


def test_no_way_offered_at_the_stop_runs_into_the_same_stop(tmp_path):
    """23 Dec: `apart` was offered here, and the next build asked the same question, whatever parts it named."""
    route = _route(tmp_path)
    route.build(tmp_path, "b1", SIZE)
    raw = FX.read(tmp_path / "builds" / "b1")
    offered = [how for how, way in SPOT.ways(raw).items() if not way.cannot and how not in ("script", "repair")]
    assert offered and set(offered) <= set(ANSWERS), f"answers for {set(offered) - set(ANSWERS)} are to be written here"
    for how in offered:
        answer = {"id": "C2", "base": "b1", **SPOT.own({"how": how, "why": "the test", **ANSWERS[how]}, raw)}
        r = route.build(tmp_path, f"b2_{how}", [*SIZE, answer])
        after = FX.read(tmp_path / "builds" / f"b2_{how}")
        assert after is None or after["kind"] != "join", (how, r.error)
        assert any("P2 left out of the join, as asked" in n for n in r.notes) and not any("nobody has said" in n for n in r.notes), r.notes


def _loaded(*rows):
    return {"bonded": True, "apart": [2], "bond_words": "as it was", "not_joined": [
        {"part": p, "why": "it lost a face", "meets": [{"part": m, "at_mm": [0, 0, 0]} for m in meets]} for p, meets in rows]}


def _apart(*parts):
    return [*SIZE, {"id": "C2", "op": SPOT.OP, "how": "fill_apart", "parts": list(parts), "base": "b1"}]


def test_what_is_said_at_the_stop_says_how_the_parts_are_joined():
    two = _loaded(("P2", ["P1"]), ("P5", ["P4", "P6"]))
    assert PREP.said_at_the_stop(two, SIZE) is two and PREP.said_at_the_stop(two, _apart("P9")) is two
    # one of two: the other still stops the build, and is the only one nobody has spoken of
    one = PREP.said_at_the_stop(two, _apart("P2"), {"apart": ["P7"]})
    assert [r["part"] for r in one["not_joined"]] == ["P5"]
    assert one["bond_words"].startswith("P2, P7 left out of the join, as asked") and "nobody has said what to do there: P5: it lost a face" in one["bond_words"]
    # both, one of them by the only part it meets
    both = PREP.said_at_the_stop(two, _apart("P1", "P5"))
    assert "not_joined" not in both and both["bond_words"].startswith("P2, P5 left out of the join, as asked") and "nobody" not in both["bond_words"]
    assert two["not_joined"] and two["bond_words"] == "as it was"


def test_the_build_goes_on_once_opus_has_said_so(tmp_path):
    r = _route(tmp_path, {"apart": ["P2"]}).build(tmp_path, "b1", SIZE)
    assert FX.read(tmp_path / "builds" / "b1") is None or FX.read(tmp_path / "builds" / "b1")["kind"] != "join", r.error
