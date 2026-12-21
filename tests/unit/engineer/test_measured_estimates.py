# Responsibility: Verify the measured estimates (Areen, 20-21 Dec; ~/cleanout/BRIEF.md "FROM AREEN'S RUN" items 3, 5 and 7
#   and the families amendment): the element count to expect comes from a real surface mesh of the part at the planned
#   sizes, calibrated by the builds' logged real counts, or no number at all; a count target lands in ONE build; a
#   family's facts are GIVEN to Opus (no code rule blocks a rebuild); the gaps fact is given when the card meshes
#   directly. Each at the stage before the plan step: the plan's own tools and turn facts.
# Boundaries: real gmsh for the probe and the one-build target (child processes); the object store is the in-memory
#   double; no model, no database.
# Collaborates with: engineer/count_estimate, engineer/routes/gmsh_fea, engineer/session, application/version_service,
#   engineer/ws_tools/versions, application/card_rule.
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from meshpipeline.engineer import count_estimate as CE

FACTS = {"diag_mm": 112.0, "parts": [{"id": "P1", "volume_mm3": 50000.0}]}
SIZE = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 3.0}]
PROBE = {"ok": True, "kind": "tetrahedra", "points": [{"factor": 1.0, "triangles": 4000, "quads": 0,
                                                         "area_mm2": 9000.0}]}


@pytest.fixture
def store():
    from tests.object_store_double import InMemoryObjectStore

    from meshpipeline.contracts import object_storage
    s = InMemoryObjectStore()
    object_storage.set_object_store(s)
    yield s
    object_storage.set_object_store(None)


# ------------------------------------------------------------------------------------------ the arithmetic
def test_no_fixed_tets_per_cube_and_no_uncalibrated_band_are_left():
    """re-audit 7 ROUTE 3: the textbook 6 tets per h^3 and the fixed +-band are gone."""
    import inspect
    src = inspect.getsource(CE)
    assert "TETS_PER_CUBE" not in src and "RANGE_UNCALIBRATED" not in src


def test_the_estimate_is_one_number_with_its_measured_range_from_the_real_surface():
    vol = CE.volume_of(FACTS)
    assert vol == 50000.0
    e = CE.expected(PROBE, vol)
    mid = CE.SURFACE_TETS * 4000 + CE.VOLUME_TETS * vol * (4000 / 9000.0) ** 1.5
    assert e["elements"] == CE._round(mid) and e["low"] < e["elements"] < e["high"]
    assert e["low"] == CE._round(mid * CE.SEED_SPREAD[0]) and e["high"] == CE._round(mid * CE.SEED_SPREAD[1])
    assert "4,000 triangles" in e["words"] and "lab" in e["words"]
    assert CE.as_range(e) == [e["low"], e["high"]]
    # more real triangles at the same sizes (a dirty CAD's tiny faces) say more cells
    more = CE.expected({**PROBE, "points": [{"factor": 1.0, "triangles": 40000, "area_mm2": 9000.0}]}, vol)
    assert more["elements"] > e["elements"]


def test_with_nothing_measured_there_is_no_number():
    assert CE.expected(None, 100.0) is None
    assert CE.expected({"ok": True, "points": []}, 100.0) is None
    assert CE.expected(PROBE, 0.0) is None                                # (no volume measured)
    assert CE.expected({**PROBE, "kind": "hexahedra_by_splitting"}, 100.0) is None
    assert CE.as_range(None) is None
    assert CE.volume_of({"parts": []}) == 0.0


def test_the_logged_builds_calibrate_it_once_there_are_enough():
    rows = [{"k": k} for k in (0.8, 0.9, 1.0, 1.1, 1.2)]
    m = CE.model(rows)
    assert m["basis"] == "logged" and m["k"] == pytest.approx(1.0) and m["builds"] == 5
    assert m["low"] < 1.0 < m["high"]
    assert CE.model(rows[:CE.LOG_MIN - 1])["basis"] == "lab"
    e = CE.expected(PROBE, 1000.0, CE.model([{"k": 2.0}] * 6))
    assert e["elements"] == CE._round(2.0 * CE.raw(4000, 9000.0, 1000.0)) and "6 builds logged here" in e["words"]
    # this part's own build sets its own k
    own = CE.expected(PROBE, 1000.0, CE.model(rows), part_k=3.0)
    assert own["k"] == 3.0 and "this part's own build" in own["basis"]


def test_a_build_logs_its_real_count_against_its_own_surface_and_the_estimate(store):
    e = CE.expected(PROBE, 1000.0)
    raw = CE.raw(4100, 9000.0, 1000.0)
    row = CE.log_build(30000, raw, e)
    assert row["k"] == pytest.approx(30000 / raw, rel=1e-3)
    assert row["ratio"] == pytest.approx(30000 / e["elements"], rel=1e-3) and row["estimate"] == e["elements"]
    assert CE.logged()[-1]["real"] == 30000
    assert CE.log_build(0, 10.0) is None and CE.log_build(10, 0.0) is None


def test_a_count_target_factor_comes_from_the_surface_meshes():
    vol = 1000.0
    pts = [{"factor": 1.0, "triangles": 4000, "area_mm2": 9000.0}]
    want = CE.raw(4000, 9000.0, vol) * 8
    f = CE.factor_for(pts, vol, 1.0, want)                                   # 8x the cells: about half the size
    assert f == pytest.approx(0.5, rel=1e-6)
    pts.append({"factor": 0.5, "triangles": 15000, "area_mm2": 9000.0})      # the real surface at 0.5
    g = CE.factor_for(pts, vol, 1.0, want)
    assert g is not None and g != f
    assert CE.far_off(200, 100) and not CE.far_off(105, 100) and CE.far_off(60, 100)


# ------------------------------------------------------------------------------------------ the real probe and target
gmsh = pytest.importorskip("gmsh")


def _route(tmp_path):
    from tests.unit.engineer import synthetic_parts as SP

    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    route = GmshFea(str(SP.bracket_with_holes(tmp_path)), 1.0, threads=1)
    route.scene(tmp_path)
    return route, json.loads((tmp_path / "scene" / "scene.json").read_text())


def test_the_probe_meshes_only_the_surface_and_its_estimate_is_near_the_real_build(tmp_path):
    route, scene = _route(tmp_path)
    ctl = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 3.0},
           {"id": "C2", "op": "elements", "kind": "tetrahedra", "order": 1}]
    got = route.probe(tmp_path, ctl)
    assert got and got["ok"] and got["points"][0]["triangles"] > 0 and got["kind"] == "tetrahedra"
    assert not list((tmp_path / "probes").rglob("*.msh"))                    # (no mesh written: a count only)
    e = CE.expected(got, CE.volume_of(scene))
    built = route.build(tmp_path, "b1", ctl)
    assert built.ok and built.surface["triangles"] > 0
    assert e["low"] <= built.elements <= e["high"], (e, built.elements)


def test_a_count_target_lands_in_one_build(tmp_path):
    """Areen, 20 Dec: "aim for about 150k" took up to 3 whole meshes. The sizes come from surface meshes, the volume
    is meshed once; a second build only when the real count is far off, and its notes say so."""
    route, _scene = _route(tmp_path)
    ctl = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 6.0},
           {"id": "C2", "op": "elements", "kind": "tetrahedra", "order": 1},
           {"id": "C3", "op": "count_target", "elements": 40000}]
    res = route.build(tmp_path, "b1", ctl)
    assert res.ok, res.error
    row = next(r for r in res.applied if r.get("op") == "count_target")
    result = json.loads((tmp_path / "builds" / "b1" / "result.json").read_text())
    assert result["count_aim"], "the factor comes from surface meshes"
    if "one build" in row["note"]:
        assert not CE.far_off(res.elements, 40000), res.elements
    else:      # (built twice only when the first landed outside the measured range: said)
        assert any("far from the 40,000 asked" in n for n in res.notes)
    assert abs(res.elements / 40000 - 1) < 0.35, res.elements


def test_opus_is_told_one_build_not_three_tries():
    from meshpipeline.engineer import prompts, tools
    from meshpipeline.engineer.routes import gmsh_fea as GF
    d = GF.GmshFea.defaults(None, SimpleNamespace(diag=200.0))
    assert d["count_target"]["builds"] == 1 and "ONE volume build" in d["count_target"]["words"]
    assert not hasattr(GF, "COUNT_TRIES")
    text = json.dumps(tools.ALL) + prompts.ENGINEER
    assert "ONE build lands near it" in text and "up to 3 tries" not in text and "3 builds" not in text


# ------------------------------------------------------------------------------------------ the session (before the plan)
class _ProbeRoute:
    name = "gmsh"

    def __init__(self, triangles=4000):
        self.calls = 0
        self.triangles = triangles

    def probe(self, run_dir, controls, factors=(1.0,), *, stall_s=0):
        self.calls += 1
        return {"ok": True, "kind": "tetrahedra", "points": [{"factor": 1.0, "triangles": self.triangles,
                                                              "area_mm2": 9000.0}]}


def _session(tmp_path, route, controls=SIZE):
    from meshpipeline.engineer.session import Caps, EngineerSession
    me = EngineerSession.__new__(EngineerSession)
    me.s = {"engine": "gmsh", "builds": {}, "controls": [dict(c) for c in controls]}
    me.t = {}
    me.dir = tmp_path
    me.caps = Caps()
    me.brief, me.role = None, "lead"
    me._route = lambda engine=None: route
    me._ensure_scene = lambda: SimpleNamespace(facts=FACTS)
    return me


def test_before_the_plan_look_plan_measures_the_count_once_per_set_of_commands(tmp_path, store, monkeypatch):
    route = _ProbeRoute()
    me = _session(tmp_path, route)
    me._look_id = lambda name, a: name
    me._elapsed = lambda: 0.0
    me.t.update(builds=[], rebuilds=0, sendbacks=0, best=None)
    got = me._t_look_plan({}, None)
    assert asyncio.iscoroutine(got)                                    # (the probe runs first)
    got = asyncio.run(got)
    e = CE.expected(_ProbeRoute().probe(None, None), CE.volume_of(FACTS))
    assert got["expect_elements_now"] == [e["low"], e["high"]] and got["expect_about"] == e["elements"]
    assert "Say it as one number with that range" in got["count"]
    again = me._t_look_plan({}, None)                                  # (the same commands: measured already)
    assert not asyncio.iscoroutine(again) and route.calls == 1
    # a new command: measured again
    me.s["controls"].append({"id": "C2", "op": "size", "where": ["F1"], "size_mm": 1.0})
    assert me._probe_due() and me._estimate_now() is None
    asyncio.run(me._t_look_plan({}, None))
    assert route.calls == 2


def test_a_count_the_probe_did_not_measure_is_sent_back_once_with_the_measured_one(tmp_path, store):
    me = _session(tmp_path, _ProbeRoute())
    est = asyncio.run(me._probe_estimate())
    sent = me._estimate_sent_back([200000, 350000], est)
    assert "the measured count to expect" in sent["refused"] and sent["expect_elements_now"] == CE.as_range(est)
    assert me._estimate_sent_back([1, 2], est) is None                 # (once per turn)
    me.t = {}
    assert me._estimate_sent_back(CE.as_range(est), est) is None       # (the measured one: it goes)
    assert me._estimate_sent_back(None, est) is None                   # (no count of its own: the card shows it)


def test_when_the_probe_cannot_measure_no_number_is_said(tmp_path, store):
    class Broken(_ProbeRoute):
        def probe(self, *a, **k):
            return None
    me = _session(tmp_path, Broken())
    assert asyncio.run(me._probe_estimate()) is None and me._measured_expect() is None
    sent = me._estimate_sent_back([200000, 350000], None)
    assert "could not be measured" in sent["refused"] and "known after the build" in sent["refused"]
    me._keep_expect(None)
    assert me.s.get("expect_elements") is None and me.s.get("expect_count") is None


def test_a_build_logs_its_real_count_and_the_next_estimate_uses_this_parts_k(tmp_path, store):
    me = _session(tmp_path, _ProbeRoute())
    est = asyncio.run(me._probe_estimate())
    rec = {"ok": True, "engine": "gmsh", "elements": 30000, "controls": me.s["controls"],
           "surface": {"triangles": 4000, "quads": 0, "area_mm2": 9000.0, "factor": 1.0}}
    asyncio.run(me._log_count(rec))
    assert rec["estimate"] == est and rec["count_log"]["real"] == 30000
    assert CE.logged()[-1]["ratio"] == pytest.approx(30000 / est["elements"], rel=1e-3)
    me.s["builds"]["b1"] = rec
    assert me._part_k() == pytest.approx(30000 / CE.raw(4000, 9000.0, CE.volume_of(FACTS)))


def test_opus_is_told_the_count_is_measured_and_to_give_none_of_its_own():
    import inspect

    from meshpipeline.engineer import prompts, tools
    src = inspect.getsource(prompts)
    assert "MEASURED by code" in src and "look_plan makes a quick surface mesh" in src
    assert "known after the build" in src
    assert "MEASURED from a quick surface mesh" in tools.EXPECT_WORDS


# ------------------------------------------------------------------------------------------ the gaps fact
def test_gaps_with_mesh_directly_give_opus_the_fact_once_and_block_nothing(monkeypatch):
    """Areen's run on shared dev (20 Dec, job e20d1a11): 238 gaps meshed directly cost an hour. When the part check
    found gaps and the card is on Mesh directly, Opus is GIVEN the fact and a guidance line - no code-written chat
    message, nothing blocked."""
    from meshpipeline.application import card_press as CP
    from meshpipeline.application import card_rule as CR
    from meshpipeline.engineer import ws_registry as R
    monkeypatch.setattr(CP, "repair_hint", lambda sid: (True, "The part check found gaps."))
    monkeypatch.setattr(CR, "front", lambda sid: None)                        # (no card yet: a new one starts direct)
    told = CR.repair_fact("s1")
    assert "GAPS IN THE CAD" in told and "a new card starts on Mesh directly" in told
    assert "may be slow or fail" in told and "Repair CAD first is the safer choice" in told
    assert "once" in told and "blocks nothing" in told
    card = {"state": CR.WAITING, "kind": "plan", "repair": {"choice": CR.DIRECT}}
    monkeypatch.setattr(CR, "front", lambda sid: card)
    assert "the card's repair choice is Mesh directly" in CR.repair_fact("s1")
    # repair picked, or no gaps: nothing is said
    card["repair"] = {"choice": CR.REPAIR}
    assert CR.repair_fact("s1") == ""
    card["repair"] = {"choice": CR.DIRECT}
    monkeypatch.setattr(CP, "repair_hint", lambda sid: (False, ""))
    assert CR.repair_fact("s1") == ""
    # the guidance line Opus gets, and the turn facts carry it
    R.load_all()
    assert "GAPS IN THE CAD" in R.prompt_text("lead") and "Repair CAD first is the safer choice" in R.prompt_text("lead")
    import inspect

    from meshpipeline.application import study_lead as LEAD
    assert "CR.repair_fact(sid)" in inspect.getsource(LEAD.turn_context)


def test_with_a_count_target_the_count_to_expect_is_the_target_with_its_measured_range(tmp_path, store):
    route = _ProbeRoute()
    me = _session(tmp_path, route, [*SIZE, {"id": "C2", "op": "count_target", "elements": 150000}])
    est = asyncio.run(me._probe_estimate())
    assert est["elements"] == 150000 and est["low"] < 150000 < est["high"] and route.calls == 0
    assert "count target" in est["words"] and "one build lands near it" in est["words"]
    rec = {"ok": True, "engine": "gmsh", "elements": 151000, "controls": me.s["controls"],
           "surface": {"triangles": 9000, "area_mm2": 9000.0, "factor": 0.6}}
    asyncio.run(me._log_count(rec))
    assert "estimate" not in rec and rec["count_log"]["k"] > 0 and "ratio" not in rec["count_log"]
