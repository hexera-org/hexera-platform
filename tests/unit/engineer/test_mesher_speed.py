# Responsibility: The speed table and the options Opus picks from (Areen, 20 Dec: "just use whatever is fastest to get the
#   result"): the table is seeded from the measured benchmark and moved by every build's logged count and seconds; the
#   options are each mesher x machine with its expected finish, soonest first; HXT is not offered on a kind of part where
#   it measured worse; a machine with no recorded boot gets no finish time; a build logs its sample and the ledger
#   keeps it; Opus is given the options at plan time and the run box says the pick and why.
# Boundaries: pure arithmetic on hand-made seeds; the shipped seed read as it is; one real gmsh build through the
#   engineer with recorded model replies.
# Collaborates with: meshpipeline.engineer.mesher_speed, meshpipeline.application.mesher_speed_store,
#   meshpipeline.application.build_ledger_record, meshpipeline.engineer.session, meshpipeline.engineer.routes.gmsh_fea.
from __future__ import annotations

import asyncio
import json

import pytest

from meshpipeline.engineer import mesher_speed as MS


def _run(part, mesher, threads, elements, mesh_s):
    return {"part": part, "mesher": mesher, "threads": threads, "elements": elements, "mesh_s": mesh_s}


def _q(cls, d_off, h_off, d_p1=0.36, h_p1=0.41, part="p", h_elements=500_000):
    return {"part": part, "class": cls,
            "delaunay": {"elements": 500_000, "elements_off_limits": d_off, "sicn_p1": d_p1},
            "hxt": {"elements": h_elements, "elements_off_limits": h_off, "sicn_p1": h_p1}}


SEED = {
    "runs": [_run("a", "delaunay", 4, 500_000, 100.0), _run("b", "delaunay", 4, 300_000, 50.0),
             _run("c", "delaunay", 4, 100_000, 25.0),
             _run("a", "hxt", 4, 500_000, 25.0), _run("a", "hxt", 8, 500_000, 15.0),
             _run("a", "hxt", 32, 500_000, 5.0)],
    "quality": {"a": _q("one_solid", 0, 0, part="a"), "b": _q("assembly", 0, 40, part="b")},
    "boot": {"worker": {"boot_s": 0}, "c2d-standard-32": {"boot_s": 90}, "n2-highmem-16": {"boot_s": None}},
}


def test_the_table_is_the_median_of_the_measured_runs():
    tab = MS.table(SEED)
    # delaunay at 4: 5,000 / 6,000 / 4,000 elements per second -> 5,000
    cell = tab["cells"][("delaunay", 4)]
    assert (cell["rate"], cell["bench"], cell["builds"]) == (5000.0, 3, 0) and "benchmark" in cell["basis"]
    assert tab["cells"][("hxt", 32)]["rate"] == 100_000.0
    assert tab["build_over_mesh"] is None and tab["real_over_bench"] is None


def test_real_builds_take_over_their_cell_and_scale_the_cells_they_did_not_reach():
    builds = [{"mesher": "delaunay", "threads": 4, "elements": 800_000, "mesh_seconds": 400.0,
               "build_seconds": 600.0}] * MS.BUILDS_RULE
    tab = MS.table(SEED, builds)
    # three real builds at 2,000 elements/s: the cell is theirs
    cell = tab["cells"][("delaunay", 4)]
    assert (cell["rate"], cell["bench"], cell["builds"]) == (2000.0, 3, MS.BUILDS_RULE)
    assert cell["basis"] == f"{MS.BUILDS_RULE} real build(s)"
    # real builds ran at 0.4 of the benchmark: a cell no build reached is the benchmark x 0.4
    assert tab["real_over_bench"] == pytest.approx(0.4)
    assert tab["cells"][("hxt", 4)]["rate"] == pytest.approx(20_000 * 0.4)
    assert tab["build_over_mesh"] == pytest.approx(1.5)


def test_one_build_scales_the_benchmark_and_does_not_replace_it():
    tab = MS.table(SEED, [{"mesher": "delaunay", "threads": 4, "elements": 1000, "mesh_seconds": 1.0}])
    assert tab["cells"][("delaunay", 4)]["rate"] == pytest.approx(5000 * 0.2)
    assert tab["cells"][("delaunay", 4)]["builds"] == 1 and "x 0.2" in tab["cells"][("delaunay", 4)]["basis"]


def test_a_meshers_own_builds_scale_its_cells_first():
    builds = [{"mesher": "delaunay", "threads": 4, "elements": 1000, "mesh_seconds": 1.0},
              {"mesher": "hxt", "threads": 8, "elements": 16_666, "mesh_seconds": 1.0}]
    tab = MS.table(SEED, builds)
    # Delaunay's build ran at 0.2 of its benchmark, HXT's at 0.5: each mesher's cells take their own
    assert tab["cells"][("delaunay", 4)]["rate"] == pytest.approx(5000 * 0.2)
    assert tab["cells"][("hxt", 32)]["rate"] == pytest.approx(100_000 * 0.5, rel=1e-3)
    assert "real HXT builds" in tab["cells"][("hxt", 32)]["basis"]


def test_a_build_on_a_thread_count_the_benchmark_did_not_run_is_judged_against_the_nearest():
    tab = MS.table(SEED, [{"mesher": "delaunay", "threads": 2, "elements": 500, "mesh_seconds": 1.0}])
    assert tab["real_over_bench"] == pytest.approx(0.1)


def test_a_cell_keeps_only_the_newest_builds():
    builds = [{"mesher": "hxt", "threads": 4, "elements": 1000, "mesh_seconds": 1.0}] * (MS.BUILD_SAMPLES + 25)
    assert MS.table(SEED, builds)["cells"][("hxt", 4)]["builds"] == MS.BUILD_SAMPLES


def test_a_thread_count_not_measured_reads_the_nearest_below_it():
    tab = MS.table(SEED)
    assert MS.rate(tab, "hxt", 16) == MS.rate(tab, "hxt", 8)
    assert MS.rate(tab, "hxt", 64) == MS.rate(tab, "hxt", 32)
    assert MS.rate(tab, "delaunay", 2) is None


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


def _machines(*, connected=False):
    return [MS.Machine("worker", "this worker", 4, warm=True, boot_s=0.0),
            MS.Machine("n2-highmem-16", "a 8-core machine", 16, boot_s=None, connected=connected),
            MS.Machine("c2d-standard-32", "a faster machine (16 cores)", 32, boot_s=90.0, connected=connected)]


def test_the_options_are_soonest_first_with_their_finish():
    got = MS.options(600_000, cls="one_solid", machines=_machines(), tab=MS.table(SEED), seed_doc=SEED)
    assert [o["option"] for o in got["options"]] == ["4 vCPU, HXT", "4 vCPU, Delaunay"]
    hxt = got["options"][0]
    assert hxt["seconds"] == 30 and hxt["finish"] == "under a minute" and got["soonest"] == "4 vCPU, HXT"
    assert got["options"][1]["seconds"] == 120 and got["options"][1]["says"] == "4 vCPU, Delaunay: about 2 min"
    # the big machines are named, not offered: the engineer's builds do not run there yet
    assert all("do not run there" in n["why"] for n in got["not_offered"])
    assert got["time_is"].startswith("the mesh stage only")


def test_hxt_is_left_out_where_it_is_worse():
    got = MS.options(600_000, cls="assembly", machines=_machines(), tab=MS.table(SEED), seed_doc=SEED)
    assert [o["option"] for o in got["options"]] == ["4 vCPU, Delaunay"]
    assert any(n["option"] == "4 vCPU, HXT" and "FEA limits" in n["why"] for n in got["not_offered"])


def test_a_big_machine_counts_its_recorded_boot_and_one_never_recorded_is_not_compared():
    big = 6_000_000
    got = MS.options(big, cls="one_solid", machines=_machines(connected=True), tab=MS.table(SEED), seed_doc=SEED)
    first = got["options"][0]
    # 32 vCPU HXT: 90 s boot + 60 s; the warm worker's HXT 300 s
    assert first["option"] == "32 vCPU, HXT" and first["seconds"] == 150 and first["boot_s"] == 90
    assert any(o["option"] == "4 vCPU, HXT" and o["seconds"] == 300 for o in got["options"])
    assert not any(o["vcpus"] == 16 for o in got["options"])
    assert any("16 vCPU" in n["option"] and "boot time was never recorded" in n["why"] for n in got["not_offered"])
    # a small mesh stays on the warm worker: the boot is longer than the build it saves
    small = MS.options(60_000, cls="one_solid", machines=_machines(connected=True), tab=MS.table(SEED), seed_doc=SEED)
    assert small["soonest"] == "4 vCPU, HXT"


def test_a_measured_build_to_mesh_ratio_scales_the_finish_to_the_whole_build():
    tab = MS.table(SEED, [{"mesher": "hxt", "threads": 4, "elements": 20_000, "mesh_seconds": 1.0,
                           "build_seconds": 2.0}])
    got = MS.options(600_000, cls="one_solid", machines=_machines(), tab=tab, seed_doc=SEED)
    assert got["time_is"].startswith("the whole build")
    assert got["options"][0]["seconds"] == round(600_000 / tab["cells"][("hxt", 4)]["rate"] * 2.0)
    assert "real build" in got["options"][0]["rate_from"] or "benchmark" in got["options"][0]["rate_from"]


def test_no_count_no_options():
    assert MS.options(None, cls="one_solid", machines=_machines(), tab=MS.table(SEED), seed_doc=SEED) == {}


def test_the_count_is_read_from_any_estimate_shape():
    assert MS.count_of([100_000, 400_000]) == pytest.approx(200_000)
    assert MS.count_of({"elements": 845_000}) == 845_000
    assert MS.count_of(52_000) == 52_000
    assert MS.count_of(None) is None and MS.count_of([]) is None


def test_the_part_class():
    assert MS.part_class({"loaded": {"volumes": 1, "solid_from_faces": 3}}) == "sewn_faces"
    assert MS.part_class({"loaded": {"volumes": 2}}) == "assembly"
    assert MS.part_class({"parts": [{"id": "P1"}, {"id": "P2"}]}) == "assembly"
    assert MS.part_class({"loaded": {"volumes": 1}, "parts": [{"id": "P1"}]}) == "one_solid"


def test_minutes_as_a_person_says_them():
    assert MS.minutes_words(20) == "under a minute"
    assert MS.minutes_words(130) == "about 2 min"
    assert MS.minutes_words(80 * 60) == "about 80 min"
    assert MS.minutes_words(150 * 60) == "about 2 h 30 min"


# ------------------------------------------------------------------------------------------------- the shipped seed
def test_the_shipped_seed_is_measured_for_every_mesher_and_thread_count():
    seed_doc = MS.seed()
    assert seed_doc.get("source") == "devtools/mesher_speed_bench.py"
    tab = MS.table(seed_doc)
    for mesher in MS.MESHERS:
        for threads in (4, 8, 16, 32):
            assert tab["cells"][(mesher, threads)]["bench"] >= 3, (mesher, threads)
    # boot times are the repo's records: the speed machine's 90 s, the others never recorded
    assert MS.boot_of(seed_doc, "c2d-standard-32") == 90
    assert MS.boot_of(seed_doc, "n2-highmem-16") is None and MS.boot_of(seed_doc, "cloud_run_job") is None
    assert {r["class"] for r in seed_doc["quality"].values()} >= {"one_solid", "assembly", "sewn_faces"}
    # the real build recorded before builds logged their sample (Areen's e20d1a11) is folded like any build
    assert any("e20d1a11" in b["source"] and b["elements"] == 844_947 for b in seed_doc["recorded_builds"])
    assert tab["real_over_bench"] is not None
    # measured: HXT is not worse than Delaunay on any benchmarked kind of part, and faster at 4 vCPU
    for cls in MS.CLASSES:
        assert MS.hxt_keeps_quality(seed_doc, cls)[0], cls
    assert MS.rate(tab, "hxt", 4) > 3 * MS.rate(tab, "delaunay", 4)


# --------------------------------------------------------------------------------------- the build's sample, logged
def test_the_ledger_keeps_the_builds_sample_and_the_table_reads_it_back():
    from meshpipeline.application import build_ledger_record as R
    from meshpipeline.application import mesher_speed_store as STORE
    facts = R.facts_of(engineer={"controls": [], "numbers": {"elements": 845_000},
                                 "speed": {"mesher": "hxt", "threads": 4, "mesh_seconds": 120.5,
                                           "elements": 845_000, "build_seconds": 300.0}})
    assert facts["volume_mesher"] == "hxt" and facts["mesh_threads"] == 4 and facts["mesh_seconds"] == 120.5
    assert facts["build_seconds"] == 300.0 and facts["cells"] == 845_000
    obs = STORE.observations_of([facts, {"cells": 10}])
    assert obs == [{"mesher": "hxt", "threads": 4, "elements": 845_000, "mesh_seconds": 120.5,
                    "build_seconds": 300.0}]
    # an older build with no mesh time is no sample; a build with no mesher set ran Delaunay
    assert MS.observation({"cells": 5, "mesh_threads": 2, "mesh_seconds": 1.0})["mesher"] == "delaunay"


def test_the_store_folds_the_ledgers_builds_into_the_table(monkeypatch):
    from contextlib import asynccontextmanager

    from meshpipeline.application import mesher_speed_store as STORE
    from meshpipeline.persistence.repositories import build_repository as BR

    STORE.reset()
    asked = {}

    async def facts_with(self, db, key, *, limit=500):
        asked.update(key=key, limit=limit)
        return [{"volume_mesher": "hxt", "mesh_threads": 4, "cells": 1_000_000, "mesh_seconds": 1000.0}] * 30

    @asynccontextmanager
    async def db():
        yield object()

    monkeypatch.setattr(BR.BuildRepository, "facts_with", facts_with)
    before = STORE.cached()[1]["cells"][("hxt", 4)]["rate"]
    asyncio.run(STORE.refresh(db, force=True))
    after = STORE.cached()[1]["cells"][("hxt", 4)]
    assert asked["key"] == "mesh_seconds" and after["builds"] == 30 and after["rate"] < before
    STORE.reset()


def test_the_machines_are_the_warm_worker_and_the_big_path_not_connected_yet():
    from meshpipeline.application import mesher_speed_store as STORE
    ms = STORE.machines(MS.seed(), worker_vcpus=4)
    assert ms[0].key == "worker" and ms[0].warm and ms[0].vcpus == 4 and ms[0].connected
    assert [m.vcpus for m in ms[1:]] == [8, 16, 32] and not any(m.connected for m in ms[1:])
    assert ms[-1].boot_s == 90


def test_hxt_runs_on_every_vcpu_of_the_machine_and_delaunay_keeps_its_threads():
    from meshpipeline.engineer.routes import gmsh_fea as GF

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
    assert g.n == GF.machine_cpus()


# ------------------------------------------------------------------------------------- Opus is given the options
def test_opus_is_given_the_options_at_plan_time_and_the_run_box_says_its_pick(tmp_path, monkeypatch):
    pytest.importorskip("gmsh")
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import QUALITY, Recorded, checker_passes, decide, reply, result, session, user

    from meshpipeline.application import mesher_speed_store as STORE
    from meshpipeline.engineer.routes import gmsh_fea as GFR

    STORE.reset()
    monkeypatch.setattr(GFR, "machine_cpus", lambda: 4)
    seen = {}

    def plan(messages):
        got = result(messages, "look_plan")
        seen["set"] = got
        return reply(("state_plan", {"message": "Plate at 4 mm. Engine: gmsh.", "acceptance": [*QUALITY]}))

    def pick(messages):
        got = result(messages, "state_plan")
        seen["plan"] = got
        soonest = next(o for o in got["finish_options"]["options"] if o["option"] == got["finish_options"]["soonest"])
        return reply(("set_volume_mesher", {"algorithm": soonest["mesher"], "why": "soonest of the measured options"}),
                     ("build", {}))

    eng = Recorded([
        reply(("set_size", {"where": ["all"], "size_mm": 4, "sources": {"size_mm": user("4 mm")}})),
        reply(("look_plan", {})),
        plan, pick,
        reply(decide("deliver")),
        reply(("report", {"message": "Done."})),
    ])
    s = session(tmp_path, SP.plate_with_holes(tmp_path), eng, checker_passes())
    lines: list[str] = []
    s.on_tool = lines.append
    asyncio.run(s.turn("4 mm"))
    # the measured count (look_plan's surface probe) comes with the finish of each option at that count
    assert seen["set"]["finish_options_now"]["options"] and seen["set"]["finish_options_now"]["soonest"]
    finish = seen["plan"]["finish_options"]
    assert finish["elements"] > 0 and finish["part_class"] in MS.CLASSES
    assert [o["seconds"] for o in finish["options"]] == sorted(o["seconds"] for o in finish["options"])
    assert all(o["vcpus"] == 4 for o in finish["options"])            # only the warm worker runs these builds
    assert "set_volume_mesher" in seen["plan"]["next"]
    # the run box: the pick, its finish and why
    building = next(ln for ln in lines if ln.startswith("Building mesh 1"))
    assert building == f"Building mesh 1 on {finish['options'][0]['says']} (soonest of the measured options)"
    # the build logged its sample: the mesher that ran, the threads, the mesh seconds
    b1 = s.s["builds"]["b1"]
    assert b1["ok"] and b1["speed"]["mesher"] == finish["options"][0]["mesher"]
    assert b1["speed"]["threads"] == (4 if b1["speed"]["mesher"] == "hxt" else 2)
    assert b1["speed"]["mesh_seconds"] > 0 and b1["speed"]["elements"] == b1["elements"]
    json.dumps(b1)
    STORE.reset()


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
