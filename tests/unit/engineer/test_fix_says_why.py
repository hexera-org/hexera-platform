# Responsibility: Verify that EVERY FIX SAYS ITS WORDS: every build of a run after its first carries Opus's own name for it, what was
#   wrong and where, and why this fix - from the moment it starts, whichever way it was set. One that lacks them goes back to
#   Opus once, in the same turn and at no cost of a try, and no run ever ends or waits for want of them; and a build that stops
#   keeps where, for the run's trace.
# Boundaries: the real session over a real route whose first builds stop where the test says; no model (tests/unit/engineer/recorded).
#   What the page makes of the words is tests/unit/workspace/test_build_graph_fixes.py and tests/ui/test_pipeline_fix_rows.py.
from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pytest
from tests.unit.engineer.recorded import SAID, Recorded, decide, reply
from tests.unit.engineer.test_no_step_limit_at_a_stop import _session
from tests.unit.engineer.test_older_routes_review_honesty import _plan_and_build, _results, gmsh_needed

import meshpipeline
from meshpipeline.contracts import fix_words as FW
from meshpipeline.engineer import build_trace as BT
from meshpipeline.engineer import stopped as ST
from meshpipeline.engineer import tools as TL
from meshpipeline.engines import shell_spot

SIZE = {"how": "size", "faces": ["F1"], "size_mm": 4.0}
LONG = "x" * (FW.MOST["why"] + 1)


def test_what_is_lacking_is_named_and_nothing_else_stands_in_its_way():
    assert FW.lacking(FW.of({**SAID, "how": "size"})) == ""
    for gone in SAID:
        assert f"{gone} missing" in FW.lacking(FW.of({k: v for k, v in SAID.items() if k != gone}))
    assert "name, wrong, why missing" in FW.lacking(FW.of(None))
    assert FW.of({**SAID, "wrong": "  two\n lines "})["wrong"] == "two lines" and "wrong" not in FW.of({**SAID, "wrong": " \n"})
    assert f"over {FW.MOST['why']}" in FW.lacking(FW.of({**SAID, "why": LONG}))
    # (every sentence that may be written fits its field, and the field says how long that is)
    for field, most in FW.MOST.items():
        assert str(most) in FW.PROPERTIES[field]["description"]


@gmsh_needed
def test_a_fix_at_a_stop_is_sent_back_for_what_was_wrong_and_why_and_then_goes_on(tmp_path):
    eng = Recorded([_plan_and_build(), reply(("fix_spot", {**SIZE, "why": SAID["why"]})), reply(("fix_spot", {**SIZE, **SAID})), reply(("build", {})),
                    reply(("look_views", {"show": ["iso"]})), reply(decide()), reply(("report", {"message": "The mesh is built."}))], gives_words=False)
    s, route = _session(tmp_path, eng, fail=1)
    seen, build = {}, route.build

    def watched(run_dir, build_id, controls, **k):
        seen[build_id] = dict(s.t.get("building") or {})
        return build(run_dir, build_id, controls, **k)
    route.build = watched
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b2", out
    said = list(dict.fromkeys(r["refused"] for r in _results(eng, "fix_spot") if "refused" in r))
    assert len(said) == 1 and "name, wrong missing" in said[0], said
    # (sending it back set nothing and cost no try: the one built is the one said in full, and it is the only one)
    assert s.s["spot_tries"] and set(s.s["spot_tries"].values()) == {1}
    assert [c["note"] for c in s.s["builds"]["b2"]["controls"] if c.get("op") == "fix_spot"] == [SAID["why"]]
    # the user reads it while the fix is at work, and beside it afterwards; the first build is no fix
    assert "fix" not in seen["b1"] and seen["b2"]["fix"] == SAID and seen["b2"]["why"] == SAID["name"]
    rows = {b["id"]: b for b in BT.trace_of(s.s, s.s["turns"][-1], job_id="j", done=True)["builds"]}
    assert "fix" not in rows["b1"] and rows["b2"]["fix"] == SAID and "stop" not in rows["b2"]
    assert rows["b1"]["stop"] == {"at": "surface", "step": "the surface mesh", "kind": "surface", "count": 1, "spots": 1}


@gmsh_needed
@pytest.mark.parametrize("still", [{"why": SAID["why"]}, {**SAID, "wrong": "F1 folds"}, {**SAID, "why": LONG}, {}],
                         ids=["nothing new", "an id", "too long", "no words at all"])
def test_no_run_ends_or_waits_for_want_of_words(tmp_path, still):
    """Asked for once; whatever Opus says then, the fix it wants is made, and the row says the words there are."""
    eng = Recorded([_plan_and_build(), reply(("fix_spot", {**SIZE, **still})), reply(("fix_spot", {**SIZE, **still})), reply(("build", {})),
                    reply(("fix_spot", {**SIZE, "size_mm": 3.0, **still})), reply(("fix_spot", {**SIZE, "size_mm": 3.0, **still})), reply(("build", {})),
                    reply(("look_views", {"show": ["iso"]})), reply(decide()), reply(("report", {"message": "The mesh is built."}))], gives_words=False)
    s, route = _session(tmp_path, eng, fail=2)
    sent_back, set_ = [], s._t_fix_spot

    def watched(a, out):
        got = set_(a, out)
        sent_back.append("refused" in got)
        return got
    s._t_fix_spot = watched
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b3" and route.built == 3 and not s.s["turns"][-1].get("stopped_by"), out
    # (once for each fix, never twice for one)
    assert sent_back == [True, False, True, False]
    assert s.s["builds"]["b2"].get("fix", {}) == FW.of(still)


@gmsh_needed
def test_opus_that_only_talks_once_asked_for_them_is_kept_at_it(tmp_path):
    """Asked for the words it writes an answer and calls no tool: with no mesh yet the run goes on, and the fix is made."""
    eng = Recorded([_plan_and_build(), reply(("fix_spot", dict(SIZE))), reply(text="I will make the wall finer there."),
                    reply(("fix_spot", {**SIZE, **SAID})), reply(("build", {})), reply(("look_views", {"show": ["iso"]})), reply(decide()),
                    reply(("report", {"message": "The mesh is built."}))], gives_words=False)
    s, route = _session(tmp_path, eng, fail=1)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b2" and route.built == 2 and not s.s["turns"][-1].get("stopped_by"), out
    assert s.s["builds"]["b2"]["fix"] == SAID


@gmsh_needed
def test_a_rebuild_of_a_good_mesh_says_it_in_the_build_itself(tmp_path):
    from tests.unit.engineer.recorded import derived
    finer = ("set_size", {"where": ["all"], "size_mm": 5.0, "sources": {"size_mm": derived("5 mm: finer than the 6 mm asked")}})
    eng = Recorded([_plan_and_build(), reply(("look_views", {"show": ["iso"]})), reply(decide("rebuild")), reply(finer),
                    reply(("build", {"fix": {"name": SAID["name"]}})), reply(("build", {"fix": {"wrong": SAID["wrong"], "why": SAID["why"]}})),
                    reply(("look_views", {"show": ["iso"]})), reply(decide()), reply(("report", {"message": "The mesh is built."}))], gives_words=False)
    s, route = _session(tmp_path, eng, fail=0)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert route.built == 2 and out.delivered, out
    said = list(dict.fromkeys(r["refused"] for r in _results(eng, "build") if "refused" in r))
    assert len(said) == 1 and "wrong, why missing" in said[0] and "build's `fix`" in said[0], said
    assert s.s["builds"]["b2"]["fix"] == SAID                    # (what was given with the first call still counts)


def test_the_tools_ask_for_the_words_where_they_are_given():
    tools = {t["function"]["name"]: t["function"]["parameters"] for t in TL.FLOW}
    assert set(tools["build"]["properties"]["fix"]["required"]) == set(FW.PROPERTIES)
    from meshpipeline.contracts import fix_spot as FX
    assert set(FW.PROPERTIES) <= set(FX.REQUIRED) and set(FW.PROPERTIES) <= set(FX.EXAMPLE)
    assert FW.lacking(FW.of(FX.EXAMPLE)) == ""


@pytest.mark.parametrize("then", [SAID, {}, {**SAID, "wrong": "F7 folds"}], ids=["said", "nothing new", "an id"])
def test_a_stop_inside_a_thin_parts_build_asks_for_them_once_and_goes_on(monkeypatch, then):
    """There an answer that comes back unchanged ends the spot: never for its words."""
    spot = {"stage": "face", "kind": "crash", "faces": ["F7"], "cad_faces": [], "why": "the face would not mesh", "size_mm": 4.0, "key": "f7"}
    way = next(w for w in ("size", "merge") if w in shell_spot.ways(spot))
    asked = []

    def answers(shown, _tried, _pics):
        asked.append(shown.get("your_last_answer"))
        return {"how": way, "size_mm": 2.0, **(then if len(asked) > 1 else {})}
    monkeypatch.setattr(shell_spot, "ANSWER", [answers])
    monkeypatch.setattr(shell_spot, "STATE", {**shell_spot.STATE, "tries": [], "out": None})
    monkeypatch.setattr(shell_spot, "_pictures", lambda *_: ([], ""))
    fix = shell_spot.ask(spot)
    assert fix["how"] == shell_spot.OWN.get(way, way) and len(asked) == 2 and "name, wrong, why missing" in asked[1]
    assert [t["asked"]["how"] for t in shell_spot.STATE["tries"]] == [way]       # (being asked for words is no try, and makes nothing)
    assert {k: fix[k] for k in FW.of(then)} == FW.of(then)


# ------------------------------------------------------------------------------------------------- where a build stopped
def _said_steps() -> dict[str, set[str]]:
    """Every sentence a stop's own step() can say, by its module: read from the source, so a new one cannot be forgotten."""
    out: dict[str, set[str]] = {}
    for p in sorted((Path(meshpipeline.__file__).parent / "engineer").rglob("*.py")):
        for fn in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(fn, ast.FunctionDef) and fn.name == "step" and [a.arg for a in fn.args.args] == ["raw"]:
                out[p.name] = {c.value for r in ast.walk(fn) if isinstance(r, ast.Return) for c in ast.walk(r)
                               if isinstance(c, ast.Constant) and isinstance(c.value, str) and " " in c.value}
    return out


def test_every_place_a_build_can_stop_at_is_a_step_of_the_pipeline():
    said = _said_steps()
    assert len(said) > 5, said
    unknown = {m: gone for m, words in said.items() if (gone := {w for w in words if w not in ST.AT})}
    assert not unknown, unknown
    assert set(ST.AT.values()) == {"", "surface", "far_field", "volume", "layers", "quality"}


@pytest.mark.parametrize(("words", "steps", "at"), [
    ("the wall layers", ["wall", "cubes", "layers"], "layers"), ("the finished cells", ["layers", "cells"], "quality"),
    ("a step that came to no result", ["wall", "cubes"], "volume"), ("a step that came to no result", ["wall", "cubes", "layers"], "layers"),
    ("a step nobody named", ["uploading", "starting", "surface", "background"], "far_field"), ("a step nobody named", [], "surface")])
def test_the_step_is_the_stops_own_else_the_last_the_mesher_was_in(words, steps, at):
    assert ST.record({"kind": "x"}, words, [{"key": k} for k in steps])["at"] == at


def test_a_stop_keeps_how_much_was_wrong_and_what_the_last_fix_cured():
    raw = {"kind": "cells", "count": 3590, "places": [1, 2, 3], "of_the_places_fixed": {"were": 4440, "cured": 850, "still": 3590}}
    assert ST.record(raw, "the finished cells") == {"at": "quality", "step": "the finished cells", "kind": "cells", "count": 3590, "spots": 3,
                                                    "were": 4440, "cured": 850, "still": 3590}
    assert ST.record({"kind": "fix"}, "the wall surface", not_run=True)["not_run"] is True
