# Responsibility: The default volume mesher and the build's speed sample (Areen, 20 Dec: "just use whatever is fastest";
#   21 Dec: no finish options, no count before the build): HXT is the default on every vCPU wherever the benchmark
#   measured its quality as good as Delaunay's; each build logs its mesher, threads and mesh seconds to the ledger.
# Boundaries: pure rules on hand-made seeds; the shipped seed read as it is; one real gmsh build through the engineer
#   with recorded model replies.
# Collaborates with: meshpipeline.engineer.mesher_speed, meshpipeline.application.build_ledger_record,
#   meshpipeline.engineer.session, meshpipeline.engineer.routes.gmsh_fea.
from __future__ import annotations

import asyncio
import json

import pytest

from meshpipeline.engineer import mesher_speed as MS


def _q(cls, d_off, h_off, d_p1=0.36, h_p1=0.41, part="p", h_elements=500_000):
    return {"part": part, "class": cls,
            "delaunay": {"elements": 500_000, "elements_off_limits": d_off, "sicn_p1": d_p1},
            "hxt": {"elements": h_elements, "elements_off_limits": h_off, "sicn_p1": h_p1}}


SEED = {"quality": {"a": _q("one_solid", 0, 0, part="a"), "b": _q("assembly", 0, 40, part="b")}}


def test_hxt_is_not_offered_where_it_measured_worse():
    ok, why = MS.hxt_keeps_quality(SEED, "assembly")
    assert not ok and "outside the FEA limits" in why
    assert MS.hxt_keeps_quality(SEED, "one_solid")[0]
    # a kind of part the benchmark has none of is judged on every part: the assembly's result stands
    assert not MS.hxt_keeps_quality(SEED, "sewn_faces")[0]
    worse_shape = {"quality": {"x": _q("one_solid", 0, 0, d_p1=0.40, h_p1=0.30)}}
    assert "1st-percentile" in MS.hxt_keeps_quality(worse_shape, "one_solid")[1]
    failed = {"quality": {"x": {"class": "one_solid", "delaunay": {"elements": 9}, "hxt": {"elements": None}}}}
    assert "failed" in MS.hxt_keeps_quality(failed, "one_solid")[1]
    assert not MS.hxt_keeps_quality({}, "one_solid")[0]


def test_the_part_class():
    assert MS.part_class({"loaded": {"volumes": 1, "solid_from_faces": 3}}) == "sewn_faces"
    assert MS.part_class({"loaded": {"volumes": 2}}) == "assembly"
    assert MS.part_class({"parts": [{"id": "P1"}, {"id": "P2"}]}) == "assembly"
    assert MS.part_class({"loaded": {"volumes": 1}, "parts": [{"id": "P1"}]}) == "one_solid"


# ------------------------------------------------------------------------------------------------- the shipped seed
def test_the_shipped_seed_keeps_hxt_on_every_kind_of_part():
    seed_doc = MS.seed()
    assert seed_doc.get("source") == "devtools/mesher_speed_bench.py"
    assert {r["class"] for r in seed_doc["quality"].values()} >= {"one_solid", "assembly", "sewn_faces"}
    for cls in MS.CLASSES:
        assert MS.hxt_keeps_quality(seed_doc, cls)[0], cls


# --------------------------------------------------------------------------------------- the build's sample, logged
def test_the_ledger_keeps_the_builds_sample():
    from meshpipeline.application import build_ledger_record as R
    facts = R.facts_of(engineer={"controls": [], "numbers": {"elements": 845_000},
                                 "speed": {"mesher": "hxt", "threads": 4, "mesh_seconds": 120.5,
                                           "elements": 845_000, "build_seconds": 300.0}})
    assert facts["volume_mesher"] == "hxt" and facts["mesh_threads"] == 4 and facts["mesh_seconds"] == 120.5
    assert facts["build_seconds"] == 300.0 and facts["cells"] == 845_000


def test_hxt_runs_on_every_vcpu_of_the_machine_and_delaunay_keeps_its_threads():
    from meshpipeline.engineer.routes import gmsh_fea as GF
    from meshpipeline.engines.mesher_cores import CORES

    class G:
        def __init__(self):
            self.option = self
            self.n = 2

        def setNumber(self, k, v):
            assert k == "General.NumThreads"
            self.n = v

    g = G()
    GF._machine_threads(g, "delaunay", {"machine_cpus": 16})
    GF._machine_threads(g, "", {"machine_cpus": 16})
    assert g.n == 2
    GF._machine_threads(g, "hxt", {"machine_cpus": 16})
    assert g.n == 16
    GF._machine_threads(g, "hxt", {})
    assert g.n == min(GF.machine_cpus(), CORES["hxt"])


# ------------------------------------------------------------------------------------- one build, no options given
def test_a_build_with_no_mesher_set_runs_the_default_and_logs_its_sample(tmp_path, monkeypatch):
    pytest.importorskip("gmsh")
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import QUALITY, Recorded, checker_passes, decide, reply, result, session, user

    from meshpipeline.engineer.routes import gmsh_fea as GFR

    monkeypatch.setattr(GFR, "machine_cpus", lambda: 4)
    seen = {}

    def plan(messages):
        seen["look"] = result(messages, "look_plan")
        return reply(("state_plan", {"message": "Plate at 4 mm. Engine: gmsh.", "acceptance": [*QUALITY]}))

    def build(messages):
        seen["plan"] = result(messages, "state_plan")
        return reply(("build", {}))

    eng = Recorded([
        reply(("set_size", {"where": ["all"], "size_mm": 4, "sources": {"size_mm": user("4 mm")}})),
        reply(("look_plan", {})),
        plan, build,
        reply(decide("deliver")),
        reply(("report", {"message": "Done."})),
    ])
    s = session(tmp_path, SP.plate_with_holes(tmp_path), eng, checker_passes())
    lines: list[str] = []
    s.on_tool = lines.append
    asyncio.run(s.turn("4 mm"))
    assert "finish_options_now" not in seen["look"] and "finish_options" not in seen["plan"]
    assert "Building mesh 1…" in lines
    b1 = s.s["builds"]["b1"]
    assert b1["ok"] and b1["speed"]["mesher"] == GFR.default_mesher(s._ensure_scene().facts) == "hxt"
    assert b1["speed"]["threads"] == 4
    assert b1["speed"]["mesh_seconds"] > 0 and b1["speed"]["elements"] == b1["elements"]
    json.dumps(b1)


def test_with_no_mesher_set_the_build_uses_the_measured_tables_pick(monkeypatch):
    from meshpipeline.engineer.routes import gmsh_fea as GF
    # the shipped table: HXT kept its quality on every kind of part, so it is the default everywhere
    for facts in ({"loaded": {"volumes": 1}}, {"loaded": {"volumes": 3}}, {"loaded": {"solid_from_faces": 5}}):
        assert GF.default_mesher(facts) == "hxt"
    # a kind of part where HXT measured worse keeps Delaunay; no table at all: gmsh's own default
    monkeypatch.setattr(MS, "seed", lambda path=None: SEED)
    assert GF.default_mesher({"loaded": {"volumes": 2}}) == "delaunay"
    assert GF.default_mesher({"loaded": {"volumes": 1}}) == "hxt"
    monkeypatch.setattr(MS, "seed", lambda path=None: {})
    assert GF.default_mesher({}) == GF.DEFAULT_VOLUME_MESHER == "delaunay"
