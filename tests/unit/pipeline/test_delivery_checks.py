# Responsibility: Verify that every check pipeline/executor can refuse Opus's mesh with is in the final check Opus reads with
#   the build (the gates and the refusal names read from the source, never from a list kept here), on a run and on a study's
#   and a family's worker; that the trial solve is made once on the mesh Opus decided to deliver; that a refusal afterwards
#   goes back with its facts and places; that a clock run out while measuring measures again and keeps the mesh; and that
#   nothing unmeasured is told as passed.
# Boundaries: the engines' declared gates with stood-in answers; no mesher, no model.
from __future__ import annotations

import ast
import asyncio
import dataclasses
import inspect
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from meshpipeline.engineer.ready_mesh import SAID_ONLY
from meshpipeline.engines import determinism as det
from meshpipeline.engines import registry
from meshpipeline.engines.gates import beside, holds, not_judged, refuse, said_beside, was_judged
from meshpipeline.pipeline import delivery_checks as DC
from meshpipeline.pipeline import executor as X
from meshpipeline.pipeline import opus_run as OR

#: the trial solve is a program of its own (engines/solve_job); here the engine is a stand-in, so it is made in this process
pytestmark = pytest.mark.usefixtures("solves_here")

#: the engines Opus drives: the flow routes' own meshers, and FEA's
OPUS_ENGINES = ("bodyfit", "snappy", "cfmesh", "netgen", "vmtk", "gmsh")


def _executor_tree() -> ast.Module:
    return ast.parse(Path(X.__file__).read_text(encoding="utf-8"))


def _refusals_named_in_the_executor() -> dict[str, list[ast.AST]]:
    """Every name the executor writes into `failed_gate` itself -> the tests of the `if`s and `elif`s it stands under."""
    out: dict[str, list[ast.AST]] = {}

    def walk(node: ast.AST, under: list[ast.AST]) -> None:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "failed_gate" for t in node.targets):
            for c in ast.walk(node.value):
                if isinstance(c, ast.Constant) and isinstance(c.value, str) and c.value:
                    out.setdefault(c.value, []).extend(under)
        if isinstance(node, ast.If):
            for b in node.body:
                walk(b, [*under, node.test])
            for b in node.orelse:
                walk(b, [*under, ast.UnaryOp(ast.Not(), node.test)])
            return
        for child in ast.iter_child_nodes(node):
            walk(child, under)
    walk(_executor_tree(), [])
    return out


def _never_on_opus(under: list[ast.AST]) -> bool:
    """Whether a refusal's branch is one Opus's run cannot reach (it stands under a `not ... _owned`)."""
    return any("_owned" in ast.unparse(t) and ast.unparse(t).startswith("not") for t in under)


class _Engine:
    """An engine whose finalize writes a manifest and whose trial solve fails."""

    def __init__(self, manifest: dict | None = None):
        self.manifest = manifest if manifest is not None else {"quality": {"cells": 1000, "fatal": []}}
        self.solves = 0

    def finalize(self, workspace, *_a, **_k):
        if self.manifest:
            (Path(workspace) / "mesh_manifest.json").write_text(json.dumps(self.manifest))
        return {"success": bool(self.manifest), "output": "finalize wrote nothing"}

    def check_solvability(self, _ws, metrics=None):
        self.solves += 1
        (metrics if metrics is not None else {}).update(residual=0.5, iters=200, n_cells=1000)
        return False, "[UNSOLVABLE] the pressure equation does not solve. Coarsen the layers and run again."


def _build(tmp_path: Path, engine: str) -> dict:
    d = tmp_path / "engineer" / "builds" / "b1"
    mesh = d / "mesh.msh" if engine == "gmsh" else d / "case" / "constant" / "polyMesh"
    if engine == "gmsh":
        d.mkdir(parents=True)
        mesh.write_text("$MeshFormat")
    else:
        mesh.mkdir(parents=True)
    return {"build_id": "b1", "ok": True, "engine": engine, "mesh_path": str(mesh), "numbers": {"quality": {"fatal": []}}}


def _checks(tmp_path: Path, monkeypatch, engine: str, gate=None, fake: _Engine | None = None, base=None, state=None):
    """The delivery's checks of a build of `engine`, every one of its declared gates answering `gate(key)`."""
    fake = fake or _Engine()
    spec = registry.get_spec(engine)
    gates = tuple(dataclasses.replace(g, check=lambda _ctx, k=g.key: gate(k)) if gate else g for g in spec.gates)
    monkeypatch.setattr(registry, "get_spec", lambda name: SimpleNamespace(gates=gates, name=name))
    monkeypatch.setattr("meshpipeline.engines.runtime.get_engine", lambda _n="": fake)
    root = tmp_path / "engineer"
    root.mkdir(exist_ok=True)
    job = SimpleNamespace(deliver=lambda ws, _mesh, **_k: (ws / "delivered").write_text("x"))
    return DC.DeliveryChecks(base, job=lambda _e: job, state=lambda: state or {}, lay=lambda _ws: None, root=root)


# ------------------------------------------------------------------ one list of checks, the executor's and Opus's
@pytest.mark.parametrize("engine", OPUS_ENGINES)
def test_every_gate_the_executor_refuses_with_is_read_by_opus_with_the_build(tmp_path, monkeypatch, engine):
    declared = [g.key for g in registry.get_spec(engine).gates]
    assert declared
    check = _checks(tmp_path, monkeypatch, engine, gate=lambda k: (False, refuse("do this and run again", "", detail=f"{k} is off")))
    rows = check(_build(tmp_path, engine), {})
    assert [r[DC.CHECK] for r in rows if r[DC.CHECK] in declared] == declared       # all of them, not only the first
    for r in rows:
        # what was measured, never what to do (cad_fidelity's words come from its record, which this stand-in has not)
        assert "is off" in r["words"] or r[DC.CHECK] == "cad_fidelity", r
        assert "run again" not in r["words"]
    assert not (tmp_path / "engineer" / DC.CHECKED_IN).exists()


def test_every_other_refusal_the_executor_names_is_one_opus_reads_too():
    named = _refusals_named_in_the_executor()
    assert {"finalize", "true_size", "solvability"} <= set(named), "the executor's refusals are read from its source"
    opus_reads = {DC.FINALIZE, DC.TRUE_SIZE, DC.SOLVE}
    for name, under in named.items():
        assert name in opus_reads or _never_on_opus(under), f"the executor refuses Opus's mesh with {name}: Opus never reads it"


def test_the_executor_calls_the_same_functions_and_holds_no_copy():
    src = inspect.getsource(X)
    for used in ("gate_ctx(", "trial_solve", "openings_of("):
        assert used in src
    for copied in ("GateCtx(", "one_piece.check", "openings_set.read"):
        assert copied not in src, f"{copied} is pipeline/delivery_checks' own"


@pytest.mark.parametrize("module,func", [("meshpipeline.engines.fea_engineer", "drive_with"),
                                         ("meshpipeline.application.study_workers", None)])
def test_every_session_that_builds_reads_them(module, func):
    """A run's session, and a study's or a family's worker's: the only two places that start one to build."""
    import importlib
    mod = importlib.import_module(module)
    tree = ast.parse(inspect.getsource(getattr(mod, func) if func else mod))
    made = [c for c in ast.walk(tree) if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "EngineerSession"]
    assert made
    for c in made:
        check = next(ast.unparse(k.value) for k in c.keywords if k.arg == "final_check")
        assert check == "checks" or check.startswith("delivery_checks("), check


# ------------------------------------------------------------------ what a row says
def test_a_sound_mesh_may_go_out_with_a_bar_missed_and_never_with_a_broken_one(tmp_path, monkeypatch):
    def gate(k):
        if k == "port_areas":
            return False, refuse("[PORTS] refine the inlet", "", misses=[{"name": "inlet", "ratio": 0.4, "found": 4.0,
                                                                          "declared": 10.0}])
        return True, ""
    (row,) = _checks(tmp_path, monkeypatch, "bodyfit", gate)(_build(tmp_path, "bodyfit"), {})
    assert row[SAID_ONLY] and (row["measured"], row["floor"]) == (0.4, 1.0)
    assert row["facts"]["misses"][0]["name"] == "inlet"

    broken = _Engine({"quality": {"cells": 9, "fatal": ["3 negative-volume cells"]}})
    rows = _checks(tmp_path, monkeypatch, "bodyfit", lambda k: (k != "quality_floor", refuse(
        "x", "", fatal=["3 negative-volume cells"]) if k == "quality_floor" else ""), broken)(_build(tmp_path / "b", "bodyfit"), {})
    assert rows and not any(r.get(SAID_ONLY) for r in rows)


def test_a_check_with_no_words_of_its_own_says_its_facts(tmp_path, monkeypatch):
    check = _checks(tmp_path, monkeypatch, "bodyfit", lambda k: (k != "patch_contract", refuse("rename it", "", missing=["inlet"])
                                                                 if k == "patch_contract" else ""))
    (row,) = check(_build(tmp_path, "bodyfit"), {})
    assert '"inlet"' in row["words"] and "rename" not in row["words"] and not row.get(SAID_ONLY)


def test_broken_cells_the_routes_own_check_placed_are_told_once(tmp_path, monkeypatch):
    own = {"what": "a checkMesh fault", "measured": 3, "where": {"at_mm": [1, 2, 3]}}
    check = _checks(tmp_path, monkeypatch, "bodyfit", lambda k: (False, refuse("x", "", fatal=["3 cells"])),
                    base=lambda _r, _f: [own])
    assert check(_build(tmp_path, "bodyfit"), {}) == [own]


def test_a_check_that_breaks_is_not_judged_and_the_others_are_still_made(tmp_path, monkeypatch):
    def gate(k):
        if k == "boundary_types":
            raise RuntimeError("no boundary file")
        return (False, refuse("x", "", detail="off")) if k == "cad_fidelity" else (True, "")
    rows = _checks(tmp_path, monkeypatch, "bodyfit", gate)(_build(tmp_path, "bodyfit"), {})
    assert [(r[DC.CHECK], bool(r.get("not_judged"))) for r in rows] == [("boundary_types", True), ("cad_fidelity", False)]


def test_a_check_that_measures_nothing_on_this_mesh_is_told_and_is_no_miss(tmp_path, monkeypatch):
    rec = _build(tmp_path, "gmsh")
    check = _checks(tmp_path, monkeypatch, "gmsh", lambda k: (True, not_judged("a mid-surface mesh") if k == "cad_fidelity" else ""))
    assert check(rec, {}) == []
    assert [(u[DC.CHECK], u["why"]) for u in rec[DC.UNJUDGED]] == [("cad_fidelity", "a mid-surface mesh")]


def test_a_build_that_could_not_be_laid_out_keeps_the_routes_own_rows(tmp_path, monkeypatch):
    own = {"what": "x", "measured": 1, SAID_ONLY: True}
    check = _checks(tmp_path, monkeypatch, "bodyfit", base=lambda _r, _f: [own])
    check.lay = lambda _ws: (_ for _ in ()).throw(OSError("disk full"))
    rows = check(_build(tmp_path, "bodyfit"), {})
    assert rows[0] is own and rows[1]["not_judged"] and "disk full" in rows[1]["words"]


def test_a_mesh_of_another_size_is_read_with_the_build(tmp_path, monkeypatch):
    from meshpipeline.pipeline import true_size_gate as TS
    wrong = SimpleNamespace(wrong=True, words=lambda: "the mesh is 17 mm long, the part 443 mm", as_dict=lambda: {"ratio": 0.04})
    monkeypatch.setattr(TS, "check", lambda *_a: wrong)
    (row,) = _checks(tmp_path, monkeypatch, "gmsh", lambda _k: (True, ""))(_build(tmp_path, "gmsh"), {})
    assert row[DC.CHECK] == DC.TRUE_SIZE and "17 mm" in row["words"] and not row.get(SAID_ONLY)


# ------------------------------------------------------------------ the trial solve, once
def test_the_trial_solve_is_made_once_on_the_mesh_opus_decided_to_deliver(tmp_path, monkeypatch):
    from meshpipeline.engineer.session import EngineerSession
    fake = _Engine()
    check, rec = _checks(tmp_path, monkeypatch, "bodyfit", lambda _k: (True, ""), fake), _build(tmp_path, "bodyfit")
    rec["final_check"] = check(rec, {})
    assert rec["final_check"] == [] and fake.solves == 0                # (not with every build)
    s = SimpleNamespace(final_check=check, s={"builds": {"b1": rec}}, dir=tmp_path, twice="")
    for _ in range(3):
        asyncio.run(EngineerSession._checked_for_delivery(s, "b1"))
    assert fake.solves == 1
    (row,) = rec["final_check"]
    assert row[DC.CHECK] == DC.SOLVE and "Coarsen" not in row["words"] and row["facts"]["residual"] == 0.5


def test_checks_longer_than_the_build_are_made_once_on_the_mesh_opus_delivers(tmp_path, monkeypatch):
    from meshpipeline.engineer.session import EngineerSession
    check = _checks(tmp_path, monkeypatch, "gmsh", lambda k: (k != "cad_fidelity", refuse("x", "", detail="off the CAD")
                                                              if k == "cad_fidelity" else ""))
    made: list[str] = []
    rows = check._rows
    check._rows = lambda rec, unjudged=None: made.append(rec["build_id"]) or rows(rec, unjudged)
    first = {**_build(tmp_path, "gmsh"), "elements": 1000, "seconds": 60.0}
    assert [m[DC.CHECK] for m in check(first, {})] == ["cad_fidelity"] and not first.get(DC.WAITING)
    check.seconds_each = 0.1                                # (what they took on that build: 100 s for its 1,000 elements)
    second = {**first, "build_id": "b2"}
    second["final_check"] = check(second, {})
    assert made == ["b1"], "the checks would take 100 s on a build of 60 s"
    assert second["final_check"] == [] and "longer than the build" in second[DC.UNJUDGED][0]["why"], "and Opus is told so"
    s = SimpleNamespace(final_check=check, s={"builds": {"b2": second}}, dir=tmp_path, twice="")
    for _ in range(2):
        asyncio.run(EngineerSession._checked_for_delivery(s, "b2"))
    assert made == ["b1", "b2"] and [m[DC.CHECK] for m in second["final_check"]] == ["cad_fidelity"]
    assert DC.UNJUDGED not in second


@pytest.mark.parametrize("step", ["the check of the finished mesh", "the trial solve"])
def test_the_checks_that_waited_and_the_trial_solve_are_steps_of_their_own(tmp_path, monkeypatch, step):
    """One that ended two workers is left out and told as not known; the other one is still made."""
    from meshpipeline.engineer import goes_on as GO
    from meshpipeline.engineer.session import EngineerSession
    fake, made = _Engine(), []
    check, rec = _checks(tmp_path, monkeypatch, "bodyfit", lambda _k: (True, ""), fake), _build(tmp_path, "bodyfit")
    check._rows = lambda rec, unjudged=None: made.append(json.loads((tmp_path / GO.DOING).read_text())["step"]) or []
    rec.update({"final_check": [], DC.WAITING: True})
    s = SimpleNamespace(final_check=check, s={"builds": {"b1": rec}}, dir=tmp_path, twice=step, _not_solved=EngineerSession._not_solved)
    asyncio.run(EngineerSession._checked_for_delivery(s, "b1"))
    late = step == "the check of the finished mesh"
    assert made == ([] if late else ["the check of the finished mesh"]) and fake.solves == late
    assert [m for m in rec["final_check"] if m.get("not_judged") and step in str(m)], rec["final_check"]


class _NoRoom(_Engine):
    """An engine whose trial solve has no memory: raised, or read by the engine's own solve as its answer."""

    def __init__(self, raised: bool = True):
        super().__init__()
        self.raised = raised

    def check_solvability(self, _ws, metrics=None):
        self.solves += 1
        if self.raised:
            raise MemoryError
        return False, "[UNSOLVABLE] AMG preconditioner setup failed on the FV pressure operator: MemoryError: ."


def _pieces(monkeypatch, n):
    """The count of the pieces, stood in for: no mesh is there to read."""
    def check(_ws, _check_mesh, metrics=None):
        if n is None:
            raise MemoryError
        (metrics if metrics is not None else {}).update(regions=n, passages=1)
        return n == 1, "" if n == 1 else f"[UNSOLVABLE] {n} separate regions."
    monkeypatch.setattr("meshpipeline.engines.one_piece.check", check)


@pytest.mark.parametrize("raised", [True, False])
@pytest.mark.parametrize("whole", [True, False])
def test_with_no_memory_for_the_solve_the_regions_are_counted(tmp_path, monkeypatch, raised, whole):
    monkeypatch.setattr("meshpipeline.engines.runtime.get_engine", lambda _n="": _NoRoom(raised))
    _pieces(monkeypatch, 1 if whole else 2)
    got = DC.trial_solve(tmp_path, "cfmesh")
    if whole:           # (it is all that solve can find)
        assert got.ok is True and not got.why
    else:               # (a mesh in pieces is the mesh's own fault, however little memory there is)
        assert got.ok is False and "2 separate regions" in got.facts["disconnected"] and not got.why


def test_a_solve_that_could_not_be_made_is_told_and_the_mesh_goes_out(tmp_path, monkeypatch):
    _pieces(monkeypatch, None)
    fake, out = _solved_then_judged(tmp_path, monkeypatch, _NoRoom())
    assert fake.solves == 1, "the executor takes the answer that it was not made, and why"
    assert out["executor_success"] is True and out["solvability_failed"] is False
    (row,) = [c for c in out["requirement_caveats"] if c["kind"] == "check_not_made"]
    assert "out of memory" in row["words"]


def test_opus_reads_it_and_may_ask_for_it_again(tmp_path, monkeypatch):
    from meshpipeline.engineer.session import EngineerSession
    _pieces(monkeypatch, None)
    fake = _NoRoom()
    check, rec = _checks(tmp_path, monkeypatch, "bodyfit", lambda _k: (True, ""), fake), _build(tmp_path, "bodyfit")
    _mesh_files(Path(rec["mesh_path"]).parent.parent)
    s = SimpleNamespace(final_check=check, s={"builds": {"b1": rec}}, dir=tmp_path, twice="")
    for _ in range(2):
        asyncio.run(EngineerSession._checked_for_delivery(s, "b1"))
    (row,) = rec["final_check"]
    assert fake.solves == 1 and row["not_judged"] and "out of memory" in row["words"]
    asyncio.run(EngineerSession._checked_for_delivery(s, "b1", again=True))
    assert fake.solves == 2 and len(rec["final_check"]) == 1
    fake.check_solvability = lambda _ws, metrics=None: (metrics.update(residual=1e-7) or (True, ""))
    asyncio.run(EngineerSession._checked_for_delivery(s, "b1", again=True))
    assert rec["final_check"] == [], "made now, and it solves: nothing is left to say"


def test_the_mesh_is_marked_safe_before_the_solve_begins(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import stands
    seen: list[str] = []
    fake = _Solver()
    solve = fake.check_solvability
    monkeypatch.setattr(stands, "checked", lambda out: seen.append(Path(out).name))
    fake.check_solvability = lambda ws, metrics=None: seen.append("solve") or solve(ws, metrics)
    check, rec = _checks(tmp_path, monkeypatch, "bodyfit", lambda _k: (True, ""), fake), _build(tmp_path, "bodyfit")
    assert check.before_delivery(rec) == [] and seen == ["b1", "solve"]


# ------------------------------------------------------------------ the same solve is never made twice on one mesh
class _Solver(_Engine):
    """An engine whose trial solve answers `ok` (None: the cells could not be read for it), with that residual."""

    def __init__(self, ok=True, residual=1e-7):
        super().__init__()
        self.ok, self.residual = ok, residual

    def check_solvability(self, _ws, metrics=None):
        self.solves += 1
        (metrics if metrics is not None else {}).update(residual=self.residual, iters=30, n_cells=1000, info=0)
        return None if self.ok is None else (self.ok, "" if self.ok else "[UNSOLVABLE] it does not converge. Try again.")


def _mesh_files(case: Path, owner: str = "0 0 1") -> None:
    for name, text in {"constant/polyMesh/owner": owner, "constant/polyMesh/neighbour": "1", "constant/polyMesh/points": "p",
                       "system/controlDict": "a"}.items():
        (case / name).parent.mkdir(parents=True, exist_ok=True)
        (case / name).write_text(text)


def _solved_then_judged(tmp_path, monkeypatch, fake: _Solver, between=lambda _ws, _kept: None) -> tuple[_Solver, dict]:
    """Opus's decision to deliver solves the build; the mesh is delivered; the executor judges it. `between` happens to the
    delivered workspace, or to the kept answers, in between."""
    import shutil

    import meshpipeline.settings.policy as polcfg
    check, rec = _checks(tmp_path, monkeypatch, "bodyfit", lambda _k: (True, ""), fake), _build(tmp_path, "bodyfit")
    case = Path(rec["mesh_path"]).parent.parent
    _mesh_files(case)
    check.before_delivery(rec)
    assert fake.solves == 1
    shutil.copytree(case, tmp_path, dirs_exist_ok=True)
    between(tmp_path, sorted((tmp_path / "engineer").glob("trial_solve_*.json")))

    async def owner(*_a, **_k):
        return None
    monkeypatch.setattr(X, "get_engine", lambda *_a: fake)
    monkeypatch.setattr(X, "execution_publisher", lambda *_a, **_k: _Pub())
    monkeypatch.setattr("meshpipeline.application.execution_fence.assert_current_owner", owner)
    monkeypatch.setattr(OR, "owns", lambda _s: True)
    monkeypatch.setattr(OR, "builds", lambda _s: True)
    monkeypatch.setattr(X, "TrainingLogger", lambda _j: SimpleNamespace(log=lambda *_a, **_k: None))
    monkeypatch.setattr(polcfg, "SOLVABILITY_GATE_ENABLED", True)
    out = asyncio.run(X.node_executor({"job_id": "j", "engine": "bodyfit", "openfoam_workspace": str(tmp_path)}))
    return fake, out


def test_the_executor_takes_the_answer_of_the_very_same_mesh(tmp_path, monkeypatch):
    fake, out = _solved_then_judged(tmp_path, monkeypatch, _Solver())
    assert fake.solves == 1 and out["executor_success"] is True and out["solvability_failed"] is False


def test_the_kept_answer_of_a_mesh_that_does_not_solve_refuses_it_with_its_numbers(tmp_path, monkeypatch):
    fake, out = _solved_then_judged(tmp_path, monkeypatch, _Solver(ok=False, residual=0.5))
    assert fake.solves == 1 and out["solvability_failed"] is True and out["executor_failure_facts"]["residual"] == 0.5


@pytest.mark.parametrize("what", ["constant/polyMesh/owner", "constant/polyMesh/points", "system/controlDict"])
def test_a_mesh_that_changed_is_solved_again(tmp_path, monkeypatch, what):
    # (the same size and name: only what is in the file tells it)
    fake, _out = _solved_then_judged(tmp_path, monkeypatch, _Solver(),
                                     lambda ws, _k: (ws / what).write_text((ws / what).read_text()[:-1] + "9"))
    assert fake.solves == 2


@pytest.mark.parametrize("spoil", ["", "{", "[]", '{"on": "x", "ok": true}', "no number"])
def test_a_broken_kept_answer_is_solved_again(tmp_path, monkeypatch, spoil):
    def break_it(_ws, kept):
        (path,) = kept
        path.write_text(json.dumps({**json.loads(path.read_text()), "ok": None}) if spoil == "no number" else spoil)
    fake, out = _solved_then_judged(tmp_path, monkeypatch, _Solver(), break_it)
    assert fake.solves == 2 and out["executor_success"] is True


def test_a_refusal_without_a_solve_is_not_kept(tmp_path, monkeypatch):
    fake, _out = _solved_then_judged(tmp_path, monkeypatch, _Solver(False, None))
    assert fake.solves == 2 and not list((tmp_path / "engineer").glob("trial_solve_*.json"))


def test_the_solves_own_settings_are_part_of_what_it_was_made_on(tmp_path, monkeypatch):
    from meshpipeline.engines.cfmesh import solvability as S
    _mesh_files(tmp_path)
    before = DC.solved_on(tmp_path, "cfmesh")
    assert before and DC.solved_on(tmp_path, "cfmesh") == before
    monkeypatch.setattr(S, "_MAX_ITERS", 7)
    assert DC.solved_on(tmp_path, "cfmesh") != before


class _Told:
    """A publisher that keeps the lines the user would read."""

    def __init__(self):
        self.lines: list[str] = []

    async def anote(self, text, **_k):
        self.lines.append(str(text))

    def __getattr__(self, _name):
        async def say(*_a, **_k):
            return None
        return say


@pytest.mark.parametrize("engine,tried", [("bodyfit", True), ("gmsh", False)])
def test_a_trial_solve_is_told_only_of_a_mesh_it_is_made_on(tmp_path, monkeypatch, engine, tried):
    """An FEA solid has none: "Checking that all cells hang together" stood on the page over a mesh nothing was tried on."""
    import meshpipeline.settings.policy as polcfg
    told, fake = _Told(), _Solver(True if tried else None)
    _checks(tmp_path, monkeypatch, engine, lambda _k: (True, ""), fake)          # (every gate of the mesher passes)
    _mesh_files(tmp_path)

    async def owner(*_a, **_k):
        return None
    monkeypatch.setattr(X, "get_engine", lambda *_a: fake)
    monkeypatch.setattr(X, "execution_publisher", lambda *_a, **_k: told)
    monkeypatch.setattr("meshpipeline.application.execution_fence.assert_current_owner", owner)
    monkeypatch.setattr(OR, "owns", lambda _s: True)
    monkeypatch.setattr(OR, "builds", lambda _s: True)
    monkeypatch.setattr(X, "TrainingLogger", lambda _j: SimpleNamespace(log=lambda *_a, **_k: None))
    monkeypatch.setattr(polcfg, "SOLVABILITY_GATE_ENABLED", True)
    out = asyncio.run(X.node_executor({"job_id": "j", "engine": engine, "openfoam_workspace": str(tmp_path)}))
    assert out["executor_success"] is True and fake.solves == int(tried)
    assert ("Checking that all cells hang together" in told.lines) is tried, told.lines


def test_every_mesher_that_solves_says_so_and_no_other():
    """has_trial_solve reads the mesher's own `solvability` module: the adapters that answer None have none."""
    import importlib
    for name in registry.engine_names():
        adapter = importlib.import_module(f"meshpipeline.engines.{name}.adapter")
        own = [c for c in vars(adapter).values() if inspect.isclass(c) and "check_solvability" in vars(c)]
        none = bool(own) and inspect.getsource(own[0].check_solvability).split(":", 1)[1].split() == ["return", "None"]
        assert DC.has_trial_solve(name) is not none, name


def test_decide_makes_it_before_the_second_review():
    from meshpipeline.engineer.session import EngineerSession
    src = inspect.getsource(EngineerSession._decide)
    assert src.index("_checked_for_delivery(best, ") < src.index("_run_checker(best)")


# ------------------------------------------------------------------ nothing unmeasured is told as passed
def test_a_fidelity_check_that_measured_nothing_or_broke_is_not_judged(tmp_path, monkeypatch):
    from meshpipeline.engines import cad_fidelity as F
    from meshpipeline.engines.gates import GateCtx
    ctx = GateCtx(workspace=tmp_path, manifest={"quality": {}})
    monkeypatch.setattr(F, "record_into_manifest", lambda *_a: None)
    monkeypatch.setattr(F, "measure", lambda *_a, **_k: {"verdict": F.UNMEASURED, "why": "a mid-surface shell"})
    ok, fb = F.gate_cad_fidelity(ctx)
    assert ok and not was_judged(fb) and not holds(fb) and "mid-surface" in str(fb)
    monkeypatch.setattr(F, "measure", lambda *_a, **_k: 1 / 0)
    ok, fb = F.gate_cad_fidelity(ctx)
    assert ok and not was_judged(fb) and "ZeroDivisionError" in str(fb)


def test_a_concern_passes_and_its_statement_is_never_listed_as_true(tmp_path, monkeypatch):
    fb = said_beside("5% of the surface is missed")
    assert was_judged(fb) and not holds(fb) and beside(fb) == "5% of the surface is missed" and holds("")
    (row,) = _checks(tmp_path, monkeypatch, "bodyfit", lambda k: (True, fb if k == "cad_fidelity" else ""))(
        _build(tmp_path, "bodyfit"), {})
    assert row[SAID_ONLY] and row["words"] == "5% of the surface is missed"


@pytest.mark.parametrize("facts,said", [({"sheet": {"on": "the part's flat section"}}, "flat section"),
                                        ({"sheet": {"on": "the mid-surface"}}, "mid-surface")])
def test_a_sheet_says_its_gap_is_not_measured(facts, said):
    from meshpipeline.engineer.session import EngineerSession
    mesh = SimpleNamespace(facts=facts)
    EngineerSession._shape_vs_cad(SimpleNamespace(), mesh)
    assert "gap_to_cad" not in mesh.facts and said in mesh.facts["gap_to_cad_not_measured"]


def test_a_gap_that_could_not_be_measured_says_why(tmp_path):
    from meshpipeline.engineer.session import EngineerSession
    mesh = SimpleNamespace(facts={}, path=tmp_path / "mesh_facts.json")
    EngineerSession._shape_vs_cad(SimpleNamespace(), mesh)            # (nothing to measure with: it raises inside)
    assert "the measurement failed" in mesh.facts["gap_to_cad_not_measured"]


# ------------------------------------------------------------------ a refusal afterwards goes back, with places
def test_the_refusal_carries_where_the_mesh_is_off(tmp_path):
    (tmp_path / "mesh_quality.json").write_text(json.dumps({"engineer": {"numbers": {
        "worst_elements": [{"at_mm": [1.0, 2.0, 3.0], "touches": ["F4"], "shape": 0.02}],
        "gap_to_cad": {"max_mm": 0.4, "max_at_mm": [5, 6, 7], "max_face": "F9"}}}}))
    rec = OR.refusal_of({"executor_failed_gate": "port_areas", "engine": "bodyfit", "openfoam_workspace": str(tmp_path),
                         "executor_failure_facts": {"misses": [{"name": "inlet"}]}, "retry_count": 1})
    assert rec["places"]["worst_elements"][0]["at_mm"] == [1.0, 2.0, 3.0]
    assert rec["places"]["largest_gap_to_cad"]["max_face"] == "F9" and rec["facts"]["misses"]
    assert OR.refusal_of({"executor_failed_gate": "solvability", "engine": "bodyfit"})["proves"] == DC.PROVES[DC.SOLVE]


# ------------------------------------------------------------------ a clock that ran out while the mesh was measured
class _Pub:
    def __getattr__(self, _name):
        async def say(*_a, **_k):
            return None
        return say


def _measured_on_the_clock(tmp_path, monkeypatch, *, trips: int, owned: bool) -> tuple[dict, list[int]]:
    from meshpipeline.contracts import work_limits as W
    calls: list[int] = []

    class _Slow(_Engine):
        def finalize(self, workspace, *a, **k):
            calls.append(1)
            if len(calls) <= trips:
                det.note_guard_trip("passage.measure", workspace=workspace, guard_s=240.0)
            return super().finalize(workspace, *a, **k)

    async def owner(*_a, **_k):
        return None
    assert W.GUARD_REPLAYS
    monkeypatch.setattr(X, "get_engine", lambda *_a: _Slow())
    monkeypatch.setattr(X, "execution_publisher", lambda *_a, **_k: _Pub())
    monkeypatch.setattr("meshpipeline.application.execution_fence.assert_current_owner", owner)
    monkeypatch.setattr(OR, "owns", lambda _s: owned)
    monkeypatch.setattr(OR, "builds", lambda _s: owned)
    monkeypatch.setattr(X, "TrainingLogger", lambda _j: SimpleNamespace(log=lambda *_a, **_k: None))
    spec = registry.get_spec("bodyfit")
    monkeypatch.setattr(registry, "get_spec", lambda _n: dataclasses.replace(spec, _load_gates=lambda: ()))
    out = asyncio.run(X.node_executor({"job_id": "j", "engine": "bodyfit", "openfoam_workspace": str(tmp_path)}))
    return out, calls


@pytest.mark.parametrize("trips", [1, 2])
def test_a_clock_run_out_while_measuring_measures_again_and_keeps_opus_s_mesh(tmp_path, monkeypatch, trips):
    out, calls = _measured_on_the_clock(tmp_path, monkeypatch, trips=trips, owned=True)
    assert len(calls) == 2 and out["mesh_manifest"]
    assert out["executor_failure_cause"] != "engine_timed_out" and out["executor_failed_gate"] != "guard_clock"
    assert ("[NOT_MEASURED]" in out["executor_output"]) == (trips == 2)


def test_a_kept_route_s_attempt_is_replayed_as_before(tmp_path, monkeypatch):
    out, calls = _measured_on_the_clock(tmp_path, monkeypatch, trips=1, owned=False)
    assert len(calls) == 1 and out["executor_failure_facts"]["guard"]["where"] == "passage.measure"
