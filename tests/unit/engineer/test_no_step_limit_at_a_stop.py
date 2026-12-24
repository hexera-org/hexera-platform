# Tests for how long a build goes on at a place that stopped: as long as a way not tried yet is left, never a number of tries or steps
# (Areen, 22 Dec); a loop that tries nothing new still ends, with the reason, and a ready mesh is kept.
from __future__ import annotations

import asyncio

import pytest
from tests.unit.engineer import synthetic_parts as SP
from tests.unit.engineer.recorded import SAID, Recorded, checker_passes, decide, reply
from tests.unit.engineer.test_older_routes_review_honesty import _plan_and_build, _results, gmsh_needed

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import session as S
from meshpipeline.engineer.routes.base import BuildResult
from meshpipeline.engineer.routes.gmsh_fea import GmshFea


class _Stops:
    """A real route whose first `fail` builds stop at one face."""

    def __init__(self, inner, fail):
        self.inner, self.fail, self.built = inner, fail, 0
        self.name, self.purpose, self.fixer = inner.name, inner.purpose, inner.fixer

    def __getattr__(self, k):
        return getattr(self.inner, k)

    def build(self, run_dir, build_id, controls, *, stall_s=S.STALL_S):
        self.built += 1
        if self.built > self.fail:
            return self.inner.build(run_dir, build_id, [c for c in controls if c.get("op") != FX.OP], stall_s=stall_s)
        FX.write(run_dir / "builds" / build_id, {"why": "the face would not mesh", "kind": "surface", "count": 1, "faces": ["F1"],
                                                 "parts": ["P1"], "at_mm": [[1.0, 1.0, 0.0]]})
        return BuildResult(build_id=build_id, ok=False, seconds=0.0, engine="gmsh", error="stopped at one spot")


def _session(tmp_path, eng, fail=10 ** 6, **caps):
    route = _Stops(GmshFea(SP.two_blocks(tmp_path)), fail)
    return S.EngineerSession(tmp_path / "run", purpose="fea", routes={"gmsh": route}, engineer=eng, checker=checker_passes(),
                             caps=S.Caps(**caps) if caps else None), route


def _fix(k):
    return ("fix_spot", {**SAID, "how": "size", "faces": ["F1"], "size_mm": round(5 - 0.05 * k, 3), "why": "finer there"})


LOOK = ("look_parts", {})


def _notes(eng):
    return [str(m.get("content")) for m in eng.requests[-1][0] if m.get("role") == "user" and "This run ends here" in str(m.get("content"))]


@gmsh_needed
def test_a_stop_that_needs_more_than_sixty_calls_is_worked_on_until_it_builds(tmp_path):
    tries = 25
    rounds = [reply(c) for k in range(tries) for c in (LOOK, _fix(k), ("build", {}))]
    eng = Recorded([_plan_and_build(), *rounds, reply(("look_views", {"show": ["iso"]})), reply(decide()),
                    reply(("report", {"message": "The mesh is built."}))])
    s, route = _session(tmp_path, eng, fail=tries)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    t = s.s["turns"][-1]
    assert t["rounds"] > S.Caps().rounds and route.built == tries + 1
    assert out.delivered == f"b{tries + 1}" and not t.get("stopped_by") and s.reviewed(out.delivered)


@gmsh_needed
@pytest.mark.parametrize("round_and_round", [lambda k: LOOK, _fix], ids=["only_looks", "only_sets_fixes"])
def test_a_loop_that_builds_nothing_new_at_a_stop_still_ends_and_says_what_stopped(tmp_path, round_and_round):
    eng = Recorded([_plan_and_build(), reply(_fix(0)), reply(("build", {})), *[reply(round_and_round(k)) for k in range(1, 6)],
                    reply(("report", {"message": "No mesh came out: one face would not mesh, finer there did not help."}))])
    s, route = _session(tmp_path, eng, rounds=5)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    t = s.s["turns"][-1]
    assert t["stopped_by"] == S.STOPPED and out.delivered is None
    assert t["rounds"] == 3 + 5 + 1 + 1          # the second build at call 3 started the count again; five calls of nothing new ended it
    assert len(_notes(eng)) == 1 and "nothing new was tried where the build stopped" in _notes(eng)[0]
    assert "steps" not in " ".join(out.messages) and "one face would not mesh" in out.messages[-1]


@gmsh_needed
def test_opus_ends_the_run_itself_when_nothing_left_can_help_after_it_was_told_what_is_open(tmp_path):
    eng = Recorded([_plan_and_build(), reply(decide()), reply(_fix(1)), reply(("build", {})), reply(decide()), reply(decide()),
                    reply(("report", {"message": "No mesh came out: one face would not mesh."}))])
    s, _route = _session(tmp_path, eng)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    said = _results(eng, "decide")
    first, second = list(dict.fromkeys(r["refused"] for r in said if "refused" in r))
    # every way that works there and was not tried, and after a try the one tried is not among them
    left = set(first.split("not tried: ")[1].split(".")[0].split(", "))
    assert {"size", "again", "script"} <= left and "decide deliver again" in first
    assert "size" not in second.split("not tried: ")[1].split(".")[0]
    assert any(r.get("checker") == "no mesh could be built" for r in said)
    assert out.delivered is None and out.messages[-1].startswith("No mesh came out") and not s.s["turns"][-1].get("stopped_by")


@gmsh_needed
def test_a_build_the_user_stopped_is_no_place_to_fix_and_starts_nothing_again(tmp_path):
    s, _route = _session(tmp_path, Recorded([]))
    s.t = {"builds": ["b1"], "rounds": 9}
    s.s["builds"] = {"b1": {"ok": False, "stopped": True}}
    FX.write(s.dir / "builds" / "b1", {"why": "x", "kind": "surface", "faces": ["F1"]})
    assert not s._at_a_stop()
    s.s["builds"]["b1"].pop("stopped")
    assert s._at_a_stop()


@gmsh_needed
def test_a_ready_mesh_is_kept_when_the_limit_ends_the_run_elsewhere_and_what_is_left_undone_is_asked_for(tmp_path):
    eng = Recorded([_plan_and_build()] + [reply(LOOK)] * 3 + [reply(("report", {"message": "Mesh 1 is built. I did not finish looking it over."}))])
    s, _route = _session(tmp_path, eng, fail=0, rounds=3)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b1" and s.s["turns"][-1]["stopped_by"] == "rounds"
    assert "did not finish, never that steps ran out" in _notes(eng)[0] and "the mesh the user gets" in _notes(eng)[0]
    assert "steps" not in " ".join(out.messages)
    # (Opus sees the mesh that goes out as it writes about it, and it is reviewed: the pipeline, step 9)
    assert not s.s["turns"][-1].get("unreviewed") and s.s["builds"]["b1"]["review"]
