"""NO MESH IS STARTED BY CODE (THE PIPELINE, Areen, 22 Dec): a build starts because Opus called `build` in a run that began
with the card's Proceed. A build that fails stops there and goes to Opus; the route never starts it a second time by itself.

Read from the source, path by path (pipeline_calls): a new caller, a new second try or a new mesher is found unasked."""
from __future__ import annotations

import ast
import functools

import pytest
from tests.unit.engineer import pipeline_calls as C

RULE = "THE PIPELINE, step 6 and \"What goes\": a failed build stops and Opus decides; code never starts a mesh by itself."
#: the one tool that builds, by its handler
TOOL_MODULE, TOOL = "engineer.session", "EngineerSession._t_build"
#: what may start a build turn of a session, and why
TURNS = {
    ("engines.fea_engineer", "drive_with"): "the run the card's Proceed started, on every route",
    ("application.study_workers", "engineer_runner"): "one mesh of a set of meshes the user pressed Proceed on: its own Opus builds it",
}

#: WHAT IS STILL OPEN: it must become empty. (module, function): what happens, and who takes it out. An entry whose code is
#: gone fails the test until it is taken off this list, so the list can only get shorter.
KNOWN_OPEN: dict[tuple[str, str], str] = {}


#: inside a mesher's own program, more than one fill on a path that is not the same mesh made again
NOT_AGAIN = {("engineer.gmsh_prep", "generate_volumes"): "one fill for each group of parts, never the same part twice"}


@functools.cache
def found() -> dict[tuple[str, str], str]:
    """Everything that starts a mesh without Opus having called `build` for it: (module, function) -> what is wrong, in words."""
    out: dict[tuple[str, str], str] = {}
    for p in C.route_builds():
        wrong = [w for w in C.ways_to(p.module, p.function) if w[0] != TOOL] if p.module == TOOL_MODULE else \
            [(p.function,)]
        if wrong:
            out[p.key] = f"{p}\n    starts a mesh, and is reached without Opus calling build: " + "; ".join(" -> ".join(w) for w in wrong[:4])
    for key, (p, routes) in C.built_twice().items():
        out[key] = (f"{p}\n    one build of {', '.join(sorted(routes))} can start the mesher a second time here. A first start that failed "
                    "has to stop and go to Opus")
    for module, dim in C.programs().items():
        loops = C.rounds(module, dim)
        for line, most, told in loops:
            # (the ruling: a count far off what the user asked is put right once, and told)
            if most is None or most > 2 or not told:
                out[(module, "_build")] = (f"src/meshpipeline/{module.replace('.', '/')}.py:{line} _build: the whole mesh is made up to "
                                           f"{most or 'any number of'} times{'' if told else ', and it is not told'}. A count far off "
                                           "may be put right once, and is told; anything else stops and goes to Opus")
        for key, p in C.made_again(module, dim).items():
            if key not in NOT_AGAIN and not (key == (module, "_build") and loops):
                out[key] = f"{p}\n    makes the same mesh a second time inside the mesher's own program, without asking Opus"
    return out


def test_no_mesh_is_started_without_opus_calling_build():
    new = {k: v for k, v in found().items() if k not in KNOWN_OPEN}
    assert not new, "Code starts a mesh by itself:\n" + "\n".join(new.values()) + f"\n{RULE}"


def test_the_list_of_what_is_open_holds_only_what_is_there():
    gone = [k for k in KNOWN_OPEN if k not in found()]
    assert not gone, f"This no longer starts a mesh by itself, take it out of KNOWN_OPEN: {gone}"


@pytest.mark.xfail(condition=bool(KNOWN_OPEN), strict=True, reason="still open: " + "; ".join(f"{m}.{f}: {v}" for (m, f), v in KNOWN_OPEN.items()))
def test_nothing_is_open_any_more():
    assert not KNOWN_OPEN, "\n".join(f"{m}.{f}: {v}" for (m, f), v in KNOWN_OPEN.items())


def test_what_is_not_the_same_mesh_again_is_still_there():
    there = {k for m, d in C.programs().items() for k in C.made_again(m, d)}
    assert not set(NOT_AGAIN) - there, f"take it out of NOT_AGAIN: {set(NOT_AGAIN) - there}"


def test_a_build_turn_starts_only_from_proceed():
    got = {p.key: str(p) for p in C.turns()}
    new = {k: v for k, v in got.items() if k not in TURNS}
    assert not new, "A build turn is started from a new place:\n" + "\n".join(new.values()) + \
        "\nTHE PIPELINE, step 4: only the card's Proceed starts a build. If the user's own press leads here, say so in TURNS."
    assert not [k for k in TURNS if k not in got], f"nothing starts a turn there any more, take it out of TURNS: {set(TURNS) - set(got)}"


def test_build_is_a_tool_opus_has_and_nothing_else_calls_it():
    from meshpipeline.engineer import tools
    assert "build" in tools.names(tools.ALL), "Opus has no tool called build"
    called = C.callers(TOOL_MODULE, TOOL)
    assert not called, f"code calls Opus's build tool itself: {[str(c) for c in called]}. {RULE}"


# ------------------------------------------------------------------------------------------------- the reader itself
@pytest.mark.parametrize(("body", "twice"), [
    ("return run_child(M, ['build', j])", False),
    ("if a:\n        return run_child(M, ['build', j])\n    return run_child(M, ['build', j])", False),
    ("run_child(M, ['plan', j])\n    return run_child(M, ['build', j])", False),
    ("r = run_child(M, ['build', j])\n    if not r:\n        r = run_child(M, ['build', j, 'coarser'])\n    return r", True),
    ("while True:\n        if run_child(M, ['build', j]):\n            return 1", True),
    ("for how in ways:\n        return run_child(M, ['build', how])", False),
    ("try:\n        return run_child(M, ['build', j])\n    except OSError:\n        return run_child(M, ['build', j])", True),
    ("def once():\n        return run_child(M, ['build', j])\n    return once() or once()", True),
    ("def again(f):\n        return f() or f()\n    def once():\n        return run_child(M, ['build', j])\n    return again(once)", True),
    ("return [run_child(M, ['build', x]) for x in ways]", True),
    ("def kept():\n        if a:\n            return None\n        return run_child(M, ['build', j])\n    r = kept()\n    if r is None:\n"
     "        r = run_child(M, ['build', j])\n    return r", False),
    ("def kept():\n        r = run_child(M, ['build', j])\n        if not r:\n            return None\n        return r\n    r = kept()\n"
     "    if r is None:\n        r = run_child(M, ['build', j])\n    return r", True)],
    ids=["one", "one_or_the_other", "planned_first", "after_a_failure", "until_it_works", "the_first_way_only", "in_an_except",
         "by_an_inner_function", "handed_on", "in_a_list", "none_before_anything_ran", "none_after_it_failed"])
def test_the_reader_sees_a_second_start_and_only_that(tmp_path, body, twice):
    from tests.unit.engineer import pipeline_source as S
    s = S.Source.__new__(S.Source)
    f = S.ROOT / "engineer" / "routes" / "base.py"          # (a real module's name; the code is the test's own)
    text = f"M = '{C.FULL}.x'\ndef build(j, a, ways):\n    {body}\n"
    s.path, s.package, s.module, s.text, s.tree, s.names = f, False, "engineer.routes.base", text, ast.parse(text), {}
    s.up = {c: n for n in ast.walk(s.tree) for c in ast.iter_child_nodes(n)}
    s.functions = {s.name_of(n): n for n in ast.walk(s.tree) if isinstance(n, ast.FunctionDef)}
    b = C.Builds()
    b.function(s, s.functions["build"], None, [])
    assert bool(b.twice) == twice, {k: str(v) for k, v in b.twice.items()}
