# Responsibility: THE APPROVED PIPELINE STAYS AS APPROVED (Areen, 22 Dec: "implement this pipeline and don't let anything
#   deviate from this"): one way to start a mesh (step 4), every finished mesh measured and looked at before it goes out
#   (steps 8 and 9). Each rule is read off the source itself, so a new start, a new ending or a new way out is held to it
#   unasked.
# Boundaries: reads the package's source (ast), runs nothing. What the job holds against the card is
#   tests/unit/workspace/test_job_holds_only_the_card.py; the tools at every stop are tests/unit/engineer/test_every_tool.py.
from __future__ import annotations

import ast
from collections.abc import Iterator
from functools import cache
from pathlib import Path

import meshpipeline
from meshpipeline.contracts import start_gate as GATE

SRC = Path(meshpipeline.__file__).parent
FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


@cache
def _trees() -> dict[str, ast.Module]:
    return {p.relative_to(SRC).as_posix(): ast.parse(p.read_text(encoding="utf-8")) for p in sorted(SRC.rglob("*.py"))}


def _name(call: ast.Call) -> str:
    return getattr(call.func, "attr", getattr(call.func, "id", ""))


def _of(call: ast.Call) -> str:
    """What the call is made on: "GATE" of GATE.pressed(...), "" of a bare name."""
    on = getattr(call.func, "value", None)
    return ast.unparse(on) if on is not None else ""


def _functions(tree: ast.AST) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    """Every function of a module that is not inside another one (what is inside belongs to it)."""
    for n in ast.iter_child_nodes(tree):
        if isinstance(n, FUNCS):
            yield n
        elif isinstance(n, ast.ClassDef | ast.If | ast.Try):
            yield from _functions(n)


def _calls(name: str) -> list[tuple[str, str, ast.Call]]:
    """(file, the outermost function it is in, the call) of every call of that name in the package."""
    out = []
    for path, tree in _trees().items():
        for f in _functions(tree):
            out += [(path, f.name, c) for c in ast.walk(f) if isinstance(c, ast.Call) and _name(c) == name]
    return out


def _calls_in(path: str, func: str) -> list[ast.Call]:
    return [c for f in _functions(_trees()[path]) if f.name == func for c in ast.walk(f) if isinstance(c, ast.Call)]


def _gate_aliases(path: str) -> set[str]:
    """The names contracts/start_gate goes by in this file."""
    out = set()
    for n in ast.walk(_trees()[path]):
        if isinstance(n, ast.ImportFrom):
            out |= {a.asname or a.name for a in n.names if a.name == "start_gate"}
    return out


# ------------------------------------------------------------------------------------------- step 4: one way to start
def _openers() -> list[tuple[str, str, str]]:
    """(file, function, key) of every place that opens the start gate."""
    return [(path, func, ast.unparse(c.args[0]).rsplit(".", 1)[-1]) for path, func, c in _calls("pressed")
            if _of(c) in _gate_aliases(path)]


def test_only_the_cards_proceed_and_the_operators_repair_open_the_gate():
    """The repair review's "run it" was a second button that started a mesh (22 Dec)."""
    openers = _openers()
    assert [o for o in openers if o[2] == "CARD"] == [("application/card_press.py", "press", "CARD")], openers
    others = [o for o in openers if o[2] != "CARD"]
    # (the operator's own re-run of a CAD repair: behind the operator's credential, and it meshes nothing)
    assert {o[2] for o in others} <= {"OPERATOR"} and all(o[0].startswith("api/v1/admin_") for o in others), others
    keys = {k for k, v in vars(GATE).items() if k.isupper() and isinstance(v, str)}
    assert keys == {"CARD", "OPERATOR"}, f"a new key to the gate: {keys}"


def test_the_press_is_reached_from_one_route_the_cards_approve():
    calls = [(path, func) for path, func, c in _calls("press") if "card_press" in _imported(path).get(_of(c), "")]
    assert calls and len(set(calls)) == 1, calls
    path, func = calls[0]
    route = next(f for f in _functions(_trees()[path]) if f.name == func)
    paths = [str(d.args[0].value) for d in route.decorator_list if isinstance(d, ast.Call) and d.args
             and isinstance(d.args[0], ast.Constant) and _name(d) == "post"]
    assert path.startswith("api/") and len(paths) == 1 and paths[0].endswith("/approve"), (path, paths)


def _imported(path: str) -> dict[str, str]:
    """name in this file -> the module (or module.member) it was imported from."""
    out: dict[str, str] = {}
    for n in ast.walk(_trees()[path]):
        if isinstance(n, ast.ImportFrom):
            out.update({a.asname or a.name: f"{n.module}.{a.name}" for a in n.names})
        elif isinstance(n, ast.Import):
            out.update({a.asname or a.name: a.name for a in n.names})
    return out


def _launchers() -> list[tuple[str, str]]:
    """Every function that hands a run to the queue."""
    return sorted({(path, func) for path, func, c in _calls("launch") if "launcher" in _of(c)})


def _creators() -> list[tuple[str, str]]:
    """Every function that writes a new job's row."""
    return sorted({(path, func) for path, func, c in _calls("create") if "job_repo" in _of(c).lower().replace("jobrepo", "job_repo")})


def test_a_new_job_reaches_the_queue_only_through_the_gate():
    launchers, creators = _launchers(), _creators()
    assert launchers and creators, (launchers, creators)
    gated = [w for w in launchers if any(_name(c) == "require_job" for c in _calls_in(*w))]
    assert len(gated) == 1, f"one door to the queue for a new job, found {gated}"
    # (the others put an approved job back on the queue, with the payload it was approved with: none of them, and nothing in
    # a file that writes new jobs, may be a way round the gate)
    for path, func in launchers:
        if (path, func) not in gated:
            assert path not in {p for p, _f in creators}, f"{path}:{func} launches a job in a file that makes new ones"
            args = {a.arg for f in _functions(_trees()[path]) if f.name == func for a in [*f.args.args, *f.args.kwonlyargs]}
            assert "job_id" in args, f"{path}:{func} launches without an existing job"
    relaunch = {func for path, func in launchers if (path, func) not in gated}
    for path, func in creators:
        used = {_name(c) for f in _functions(_trees()[path]) for c in ast.walk(f) if isinstance(c, ast.Call)} & relaunch
        assert not used, f"{path}:{func} makes a job and calls {used}, which asks no press"


def test_the_gate_stands_before_the_job_is_kept_and_launched():
    (path, func), = [w for w in _launchers() if any(_name(c) == "require_job" for c in _calls_in(*w))]
    order = [_name(c) for c in sorted(_calls_in(path, func), key=lambda c: (c.lineno, c.col_offset))
             if _name(c) in ("require_job", "set_dispatch_payload", "launch")]
    assert order == ["require_job", "set_dispatch_payload", "launch"], order


# ---------------------------------------------------------------------------- steps 8 and 9: measured and looked at
SESSION = "engineer/session.py"


def _methods() -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    return {f.name: f for f in _functions(_trees()[SESSION])}


def _sets_phase(f: ast.AST, phase: str) -> bool:
    return any(isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and n.value.value == phase
               and ast.unparse(n.targets[0]) == "self.t['phase']" for n in ast.walk(f))


def test_every_way_to_the_report_goes_past_opus_looking_at_the_mesh():
    """The look was asked for once, and a second decide went out unseen (22 Dec). The report is written in one phase only, so
    whatever opens that phase must have had the mesh looked at."""
    opens = [n for n, f in _methods().items() if _sets_phase(f, "must_report")]
    assert set(opens) >= {"_decide", "_force_report"}, opens
    # (_mesh_chosen puts the phase back that it found: it ends at once in any other, so it opens nothing)
    first = next(n for n in _methods()["_mesh_chosen"].body if isinstance(n, ast.If))
    assert ast.unparse(first.test).startswith("self.t['phase'] != 'must_report' or ") and isinstance(first.body[0], ast.Return)
    for name in set(opens) - {"_mesh_chosen"}:
        assert any(_name(c) == "_look_first" for c in ast.walk(_methods()[name]) if isinstance(c, ast.Call)), \
            f"{name} lets a mesh out that Opus has not looked at"


def test_every_place_a_mesh_is_handed_over_knows_whether_opus_looked_at_it():
    """_mark_delivered is the one place a mesh becomes the user's: each caller has had it looked at, or says it was not."""
    places = [(path, func) for path, func, _c in _calls("_mark_delivered")]
    assert (SESSION, "_deliver") in places, places
    for path, func in places:
        names = {_name(c) for c in _calls_in(path, func)}
        assert names & {"_look_first", "_unreviewed"}, f"{path}:{func} hands a mesh over and nobody says it was not looked at"


def test_every_finished_build_is_measured_or_said_to_be_not_judged():
    """A build whose facts did not come back was told as "passes" (22 Dec)."""
    # (whoever has a route build, by the one method that does: called, or handed to a thread)
    made = [n for n, f in _methods().items() if any(isinstance(c, ast.Attribute) and c.attr == "_made" for c in ast.walk(f))]
    assert "_t_build" in made, made
    for name in made:
        f = _methods()[name]
        measures = {c.attr for c in ast.walk(f) if isinstance(c, ast.Attribute)}     # (called, or handed to a thread)
        assert {"_final_misses", "_shape_vs_cad", "measure"} <= measures, (name, measures)
        # (what holds for a build with facts and what holds for one without stand in the same choice)
        branches = [n for n in ast.walk(f) if isinstance(n, ast.If) and "facts_path" in ast.unparse(n.test)
                    and any(isinstance(c, ast.Attribute) and c.attr == "_final_misses" for c in ast.walk(n))]
        assert branches and all("not_judged" in "".join(ast.unparse(x) for x in b.orelse) for b in branches), name


# ------------------------------------------------------------------------------ step 9: every finding is fixed on the spot
#: where a finished mesh still has no way of its own at a bad place. It only gets shorter: one that is mended is taken out here
STILL_NOTHING_THERE: set[tuple[str, str]] = set()


def test_every_route_says_what_can_be_done_on_its_finished_mesh():
    """fix_spot goes on from the mesh that stands on every route (engineer/finished_spot): a route with a `build` and no
    `in_place`, or one that answers None for a kind of mesh, sends Opus's finding back to a whole new mesh."""
    classes = {c.name: (path, c) for path, tree in _trees().items() if "engineer/routes/" in path
               for c in ast.walk(tree) if isinstance(c, ast.ClassDef)}

    def method(name: str, which: str) -> tuple[str, ast.AST] | None:
        if name not in classes:
            return None
        path, c = classes[name]
        own = next((m for m in c.body if isinstance(m, ast.FunctionDef | ast.AsyncFunctionDef) and m.name == which), None)
        return (path, own) if own is not None else next(
            (got for b in c.bases if (got := method(ast.unparse(b).rsplit(".", 1)[-1], which))), None)
    routes = [n for n in classes if method(n, "build") and method(n, "scene")]
    assert len(routes) >= 4, routes
    assert not [n for n in routes if not method(n, "in_place")], "a route that says nothing of its finished mesh"
    nothing = set()
    for path, f in {method(n, "in_place") for n in routes}:
        for n in ast.walk(f):
            if isinstance(n, ast.If):
                nothing |= {(path.split("meshpipeline/")[-1], ast.unparse(n.test)) for x in n.body
                            if isinstance(x, ast.Return) and (x.value is None or ast.unparse(x.value) == "None")}
    assert nothing == STILL_NOTHING_THERE
