"""AT EVERY STOP OF EVERY FLOW ROUTE OPUS HAS ITS SCRIPT AND EVERY TOOL OF THE ROUTE (THE PIPELINE, steps 6 and 7, Areen, 22 Dec):
offered and then taken, or refused with a fact that is measured. The stop names what was measured and never the answer, and a
mesher that failed is not started again by code.

The routes come from flow_routes, the kinds of stop from the code that writes them down: a new one fails here until it is
driven. Every stop below is written by the route's own build; only the mesh machine, the plan's child and the measuring child
answer here. (A finished mesh with a bad spot has its own guard, beside engineer/finished_spot.)"""
from __future__ import annotations

import ast
import asyncio
import functools
import inspect
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from tests.engine_workspaces import with_flow_set
from tests.unit.engineer.flow_routes import flow_routes
from tests.unit.engineer.recorded import SAID as FIX_WORDS
from tests.unit.engineer.test_any_failure import PORTS, Mesher, Opus, cads  # noqa: F401

import meshpipeline
from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts.mesh_execution import RC_INFRASTRUCTURE
from meshpipeline.engineer import cfd_wall as CW
from meshpipeline.engineer import foam_spot as FS
from meshpipeline.engineer import surface_fix as SF
from meshpipeline.engineer.routes import hexcore_spot as SC
from meshpipeline.engineer.routes.gmsh_cfd import GmshCfd
from meshpipeline.engines.bodyfit import wall_spot as WS

SRC = Path(meshpipeline.__file__).parent
TOOLS = "THE PIPELINE, step 7: Opus fixes the spot with a general tool of this route or its own script (always offered)."
FACTS = "THE PIPELINE, step 6: the stop gives Opus the facts and no hint about the answer."
ONCE = "THE PIPELINE: code never works around a failure by itself; a start that failed is a stop that goes to Opus."
SAID = "an invented failure"
ROUTES = flow_routes()

#: WHAT IS STILL OPEN: it must become empty. (route, stop, tool): what happens, and who takes it out. A tool is named with the
#: step's code it is of. "*": at every stop; "at the wall": where the build stopped at the wall or before it; "never": it can
#: run at none; "places": what is told as the place. One that works fails the test until it is taken off this list, so the
#: list can only get shorter.
KNOWN_OPEN: dict[tuple[str, str, str], str] = {
    **{(r, "never", "size (cfd_wall)"): "refused where no fluid could be made as if it could run once there is one: this mesher has no such step, "
       "so it runs at no stop (inside stops, a73fe1d3694e6e600)" for r in ("SnappyInside", "CfMeshInside")},
    **{(r, "*", f"{h} (cfd_wall)"): "a tool of the step before, finding the fluid, not named once the fluid stands: from the mesher's own stop "
       "no way back to that step is built (next train; inside stops, a73fe1d3694e6e600)" for r in ("SnappyInside", "CfMeshInside")
       for h in ("again", "size", "wrap")},
    ("VmtkCfd", "never", "size (surface_fix)"): "no place can be sized at any stop; the mesher is being taken out (a3e9305e76f2ff6e0)",
}
#: the same for words that name the answer: (where they stand, a piece of them): who takes them out
WORDS_OPEN: dict[tuple[str, str], str] = {
    ("ways of go_on", "for one stopped from outside"): "says when to pick it (cfMesh and Netgen, a859a329842d7d7b7 / a3e9305e76f2ff6e0)",
    ("engineer/routes/hexcore.py", "Ask for that many or more, or make"): "a count that cannot be held: the reason names the ways out "
                                                                          "(hex core, a246ad1005bd3aa84)",
    ("engineer/routes/hexcore.py", "Ask for that many or fewer"): "the same (hex core, a246ad1005bd3aa84)",
    ("engineer/routes/hexcore_internal.py", "Ask for that many or"): "the same inside a part (inside stops, a73fe1d3694e6e600)",
    ("engineer/routes/foam_cfd.py", "set the flow direction across it"): "a 2D flow along the part: the reason names the ways out (cfMesh, a859a329842d7d7b7)",
}
#: read, and no advice: (where, a piece of the words): why not
READ: dict[tuple[str, str], str] = {
    ("engines/bodyfit/bodyfit_mesh.py", "instead of none"): "what was kept, in a row of the build",
    ("engines/bodyfit/runner.py", "pick"): "the name of a record",
    ("engines/bodyfit/hexcore.py", "came out clearly better"): "told of a finished mesh, never a stop",
    ("engines/bodyfit/hexcore_block.py", "instead of cubes"): "told of a finished mesh, never a stop",
    ("engines/bodyfit/leak_close.py", "mark it as an opening if flow should pass"): "to the user, of a finished mesh",
    ("engines/bodyfit/band_mend.py", "a local best"): "how a search ended, in a record",
    ("engines/bodyfit/local_rework.py", "better cell shapes"): "what a finished change did",
    ("engines/cfmesh/layer_heights.py", "do not allow more or less"): "measured",
    ("ways of part_sheets", "they are set a few millionths"): "what the tool does",
    ("engines/bodyfit/internal.py", "A try before it failed"): "what happened",
    ("engines/bodyfit/local_rework.py", "no better than it was"): "measured",
}


# ------------------------------------------------------------------------------------------------- the stops the code writes
def _constants(fn: ast.AST, node: ast.AST | None, seen: frozenset[str] = frozenset()) -> set[str]:
    """The words an expression can be: itself, either end of an `if` or an `or`, or what its name was set to in this function."""
    if isinstance(node, ast.Constant):
        return {node.value} if isinstance(node.value, str) else set()
    if isinstance(node, ast.IfExp):
        return _constants(fn, node.body, seen) | _constants(fn, node.orelse, seen)
    if isinstance(node, ast.BoolOp):
        return set().union(*(_constants(fn, v, seen) for v in node.values))
    if not isinstance(node, ast.Name) or node.id in seen:
        return set()
    out, seen = set(), seen | {node.id}
    for a in ast.walk(fn):
        for t in a.targets if isinstance(a, ast.Assign) else []:
            if isinstance(t, ast.Name) and t.id == node.id:
                out |= _constants(fn, a.value, seen)
            elif isinstance(t, ast.Tuple):
                for v in [a.value.body, a.value.orelse] if isinstance(a.value, ast.IfExp) else [a.value]:
                    for one, w in zip(t.elts, v.elts, strict=False) if isinstance(v, ast.Tuple) else []:
                        if isinstance(one, ast.Name) and one.id == node.id:
                            out |= _constants(fn, w, seen)
    return out


@dataclass(frozen=True)
class Written:
    """One place in the code that writes a stop down."""
    file: str
    line: int
    of: str                                  # after the wall / the wall / Snappy / one go
    kinds: frozenset[str]


#: {how a stop is written down in the code: (which step's it is, which argument is its kind)}
WRITERS = {"_stop": ("after the wall", 3), "spot": ("the wall", 0)}


def _name(n: ast.Call) -> str:
    return getattr(n.func, "attr", getattr(n.func, "id", ""))


@functools.cache
def written() -> tuple[Written, ...]:
    """Every stop the step programs and the wall's code write down, each with the kinds it can have."""
    out = []
    for f in sorted([*SRC.glob("engines/bodyfit/*.py"), SRC / "engineer/routes/hexcore_internal.py", SRC / "engineer/cfd_wall.py"]):
        text = f.read_text(encoding="utf-8")
        if "_stop(" not in text and "spot(" not in text:
            continue
        for fn in (n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)):
            for n in ast.walk(fn):
                if not isinstance(n, ast.Call) or _name(n) not in WRITERS or fn.name == "_stop":
                    continue
                of, k = WRITERS[_name(n)]
                if _name(n) == "_stop" and len(n.args) < 6 or _name(n) == "spot" and len(n.args) < 3:
                    continue                 # (another function of that name)
                at = n.args[k]
                kinds = {str(getattr(WS, at.attr))} if isinstance(at, ast.Attribute) else _constants(fn, at)
                if isinstance(at, ast.Subscript) and isinstance(at.slice, ast.Constant):
                    kinds |= _put_under(str(at.slice.value))
                if isinstance(at, ast.Name) and at.id.isupper():
                    kinds |= {str(getattr(WS, at.id))}
                out.append(Written(str(f.relative_to(SRC)), n.lineno, of, frozenset(kinds)))
    return tuple({(w.file, w.line): w for w in out}.values())


@functools.cache
def _put_under(key: str) -> frozenset[str]:
    """The words the wall's programs set `record[key]` to: a constant's name is looked up in the modules beside them."""
    trees = [ast.parse(f.read_text(encoding="utf-8")) for f in sorted(SRC.glob("engines/bodyfit/*.py"))]
    named = {t.id: a.value.value for tree in trees for a in tree.body if isinstance(a, ast.Assign) and isinstance(a.value, ast.Constant)
             for t in a.targets if isinstance(t, ast.Name) and isinstance(a.value.value, str)}
    put = [a.value for tree in trees for a in ast.walk(tree) if isinstance(a, ast.Assign) for t in a.targets
           if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value == key]
    return frozenset(v.value if isinstance(v, ast.Constant) else named.get(ast.unparse(v).rpartition(".")[2], "") for v in put) - {""}


def kinds_of(route: str) -> set[str]:
    """Every kind of stop this route's code can write down, read from it."""
    cls, out = ROUTES[route], set()
    for w in written():
        if finds_the_fluid(route) if WS.NO_FLUID in w.kinds else cls.fixer is SC:
            out |= w.kinds
    if cls.fixer is FS:
        out |= set(FS.WHY) | _set_to(SRC / "engineer/routes/foam_cfd.py", "_stopped", "kind")
    if isinstance(cls.fixer, SF.Fixer):
        out |= _set_to(SRC / "engineer/surface_fix.py", "stopped", "kind") | _set_to(SRC / "engineer/surface_fix.py", "_cut_short", "")
    return out - {"", "fix"}                 # ("fix": a fix that did not run; the stop it was for still stands, test_any_failure)


def _set_to(file: Path, function: str, name: str) -> set[str]:
    """What `name` is set to in a function; with no name, the first of what it gives back."""
    out: set[str] = set()
    for fn in (n for n in ast.walk(ast.parse(file.read_text(encoding="utf-8"))) if isinstance(n, ast.FunctionDef) and n.name == function):
        out |= _constants(fn, ast.Name(name)) if name else set().union(*(
            _constants(fn, r.value.elts[0]) for r in ast.walk(fn) if isinstance(r, ast.Return) and isinstance(r.value, ast.Tuple)))
    return out


# ------------------------------------------------------------------------------------------------- the ways a build can end
def finds_the_fluid(route: str) -> bool:
    """Whether this route's build finds the fluid inside a part itself, and can stop there."""
    return hasattr(ROUTES[route], "_staged_base")


def inside(route: str) -> bool:
    return finds_the_fluid(route) or bool(getattr(ROUTES[route], "staged_record", ""))


#: a place on the wall the fluid touches: where the two blocks meet, and in the bore
OUT, IN = [[20.0, 10.0, 10.0]], [[5.0, 0.0, 30.0]]
#: what checkMesh can leave: faces a solver still runs on, an invalid mesh, a check that died
QUALITY: dict[str, dict[str, Any]] = {
    "skewed": {"mesh_ok": False, "cells": 10, "fatal": [], "skew_faces": 40, "max_skewness": 7.2},
    "invalid": {"mesh_ok": False, "cells": 10, "fatal": ["negative-volume cells"], "fatal_counts": {"negative-volume cells": 3},
                "fatal_count": 3, "skew_faces": 0},
    "unchecked": {"mesh_ok": False, "fatal": [SAID], "check_unmeasured": True, "check_words": SAID, "failed_checks": 1,
                  "failed_check_names": ["the mesh check did not finish"], "skew_faces": 0, "skew_fraction": 0.0}}


@dataclass(frozen=True)
class End:
    """How one build ends: what the mesh machine says and leaves, and what stopped before it was reached."""
    ran: Any = None                          # what the machine says ("raises": it breaks); None: it is never reached
    quality: dict[str, Any] | None = None    # the check of the mesh it leaves; None: it leaves none
    before: str = ""                         # what else stops: "plan", "count", "fluid", "measure" (it dies), "facts" (it finds none)
    placed: bool = False


@functools.cache
def ends(route: str) -> dict[str, End]:
    """{in words: a way this route's build can fail}: the same for every mesher where the machine is asked, and what each
    step of this one writes down of itself, once with a place and once without."""
    no = {"rc": 1, "log_tail": SAID}
    out = {
        "the machine breaks": End("raises"), "the machine's own fault": End({"rc": RC_INFRASTRUCTURE, "log_tail": SAID}),
        "it ends": End(no), "it says nothing": End({"rc": 1}), "it hangs": End({**no, "stalled": True}), "it is killed": End({**no, "rc": -9}),
        "its shell is killed": End({**no, "rc": 137}),
        "out of memory": End({**no, "rc": -1, "out_of_memory": True, "used_gib": 60.0, "limit_gib": 64.0, "cells_planned": 31_000_000}),
        "too many cells": End({**no, "oversize": {"cells": 90_000_000, "budget": 10_000_000}}),
        "done with no mesh": End({"rc": 0}), "the case is not planned": End(before="plan")}
    cls, there = ROUTES[route], IN if inside(route) else OUT
    for placed in (True, False):
        at, n = (there, 1) if placed else ([], 0)
        with_ = "a place" if placed else "no place"
        if cls.fixer is SC:
            for k in sorted({k for w in written() if w.of == "after the wall" for k in w.kinds} | {"a step made up here"}):
                for more in ({}, {"grown_by": "gmsh"}):
                    out[f"after the wall: {k}{', grown by gmsh' if more else ''}, {with_}"] = End({**no, "leaves": ["bodyfit_surface.stl"], "bodyfit": {"spot": {
                        "kind": k, "why": SAID, "count": n, "at_mm": at, "kept": ["wall"], **more}}}, placed=placed)
            out[f"after the wall: a whole mesh that misses a check, {with_}"] = End({**no, "leaves": ["bodyfit_surface.stl"], "bodyfit": {"spot": {
                "kind": "cells", "why": SAID, "count": n, "at_mm": at, "kept": ["wall"], "mesh_stands": True, "checks": {"skew": 4}}}},
                QUALITY["skewed"], placed=placed)
            for k in sorted({k for w in written() if w.of == "the wall" for k in w.kinds} - {WS.NO_FLUID} | {"a wall fault made up here"}):
                spot = WS.spot(k, SAID, WS.of_points(at))
                out[f"the wall: {k}, {with_}"] = End({**no, "bodyfit": {"surface": {"ok": False, "why": SAID, "spot": spot}} if inside(route) else
                                                      {"wall_stop": {**spot, "surface_kept": True}}}, placed=placed)
            if inside(route) and not placed:
                out["the wall: no filler made cells from it, no place"] = End({**no, "bodyfit": {"surface": {"ok": True}, "pick": {}}})
        else:
            places = {"skew_points": [[v * 1e-3 for v in p] for p in at], "fatal_points": [[v * 1e-3 for v in p] for p in at]}
            for q, rec in QUALITY.items():
                on = {k: v for k, v in places.items() if v and (k == "skew_points") == (q == "skewed")}
                if q != "unchecked" or not placed:
                    out[f"a mesh left {q}, {with_}"] = End({"rc": 0}, {**rec, **on}, placed=placed)
        if isinstance(cls.fixer, SF.Fixer):
            out[f"a step of its own, {with_}"] = End({**no, "stop": {"step": "a step made up here", "why": SAID, "at_mm": at, "count": n}}, placed=placed)
        if finds_the_fluid(route):
            out[f"no fluid, {with_}"] = End(before="fluid", placed=placed)
    if cls.fixer is FS:
        for s in [*FS.WHY, "a stage made up here"]:
            out[f"stage {s}"] = End({**no, "fault_stage": s, "stages_kept": list(FS.WHY)[:list(FS.WHY).index(s)] if s in FS.WHY else []})
        for s in FS.WHY:
            out[f"a mesh made invalid by {s}, a place"] = End({"rc": 0, "fault_stage": s, "skewed_before_layers": 2},
                                                               {**QUALITY["invalid"], "fatal_points": [[v * 1e-3 for v in there[0]]]}, placed=True)
    if cls.fixer is not SC:
        out["its measuring dies"] = End({"rc": 0}, {"mesh_ok": True, "fatal": []}, before="measure")
        out["its measuring finds no mesh to read"] = End({"rc": 0}, {"mesh_ok": True, "fatal": []}, before="facts")
        out["the count cannot be held"] = End(before="count")
    return out


# ------------------------------------------------------------------------------------------------- one build that fails so
#: a value for whatever a tool says it needs (the size: finer than any wall here, as a mesher that only halves takes it)
GIVEN = {"size_mm": 0.02, "code": "pass", "count": 1, "height": 0.5, "reach_mm": 2.0}


def least(how: str, way: FX.Way, step: str, scene: dict[str, Any], at: list[list[float]]) -> dict[str, Any]:
    """The least Opus has to give for a tool that is offered."""
    a: dict[str, Any] = {**FIX_WORDS, "how": how, "why": "the test", **({"step": step} if step else {})}
    for need in way.needs:
        k = need.split("|")[0]
        if k in FX.PROPERTIES and k not in ("more", "by"):
            a[k] = [str(scene[k][0]["id"])] if k in ("faces", "parts") else at if k == "at_mm" else GIVEN[k]
    if way.by:
        a["by"] = way.by[0]
    if "more" in way.needs:
        a["more"] = {way.more[0]: 3}
    a.update({"more": {k: 3 for k in way.needs if k in way.more}} if set(way.needs) & set(way.more) else {})
    return a


def tool(code: Any, how: str) -> str:
    """A tool by its name and the code it is of: two steps may each have a "size". The script and the repair are one everywhere."""
    return how if how in ("script", "repair") else f"{how} ({getattr(code, '__name__', type(code).__module__).rsplit('.', 1)[-1]})"


@dataclass
class Met:
    """One failed build as Opus meets it."""
    ok: bool
    starts: int
    raw: dict[str, Any]
    told: dict[str, Any]
    can: dict[str, tuple[str, str]]          # {a tool that can run: (the earlier step it is of, "" for the one that stopped; its name)}
    cannot: dict[str, str]                   # {a tool that cannot: the fact}
    refused: dict[str, str]                  # {a tool that is offered and turned away when Opus takes it: the words}


class Flow:
    """Each route on a part, built by its own code, with the mesh machine and the child programs answering here: the plan
    is made once for real and taken again after that (the machine it runs on is slow, and it is not what is asked here)."""

    def __init__(self, folder: Path, cads: Path) -> None:                                                     # noqa: F811
        self.folder, self.cads, self.met, self.of = folder, cads, {}, {}

    def _opus(self, route: str, dry: bool) -> Opus:
        if (route, dry) not in self.of:
            cls, run = ROUTES[route], self.folder / f"{route}{'_dry' if dry else ''}"
            state = {"flow_topology": "internal", "intake_patches": PORTS} if inside(route) else {"flow_topology": "external"}
            more = {}
            if getattr(cls, "staged_record", ""):
                more["base"] = self._passage(cls, run.with_name(f"{route}_base"))
            self.of[route, dry] = Opus(cls.name, cls(str(self.cads / ("bored.step" if inside(route) else "two.step")), 1.0, state=state, **more), run)
        return self.of[route, dry]

    def _passage(self, cls: type, base: Path) -> Path:
        from tests.unit.engineer.test_surface_fix import _box

        from meshpipeline.cad.stl_io import write_stl_solids
        base.mkdir()
        (base / cls.staged_record).write_text("{}")
        C = _box() * 10.0
        if cls.skin.endswith(".stl"):
            write_stl_solids(base / cls.skin, {"wall": [tuple(map(tuple, t)) for t in C * 1e-3]})
        else:
            import pyvista as pv
            P, i = np.unique(C.reshape(-1, 3).round(9), axis=0, return_inverse=True)
            pv.PolyData.from_regular_faces(P * 1e-3, i.reshape(-1, 3)).save(base / cls.skin)
        return base

    def __call__(self, route: str, how: str) -> Met:
        if (route, how) not in self.met:
            with pytest.MonkeyPatch.context() as mp:
                self.met[route, how] = self._build(mp, route, ends(route)[how])
        return self.met[route, how]

    def _child(self, route: str, end: End):
        from meshpipeline.engineer.routes import base
        real, kept = base.run_child, self.folder / f"{route}_planned"

        def child(module, args, **kw):
            if args[0] not in ("plan", "measure"):
                return real(module, args, **kw)          # (the fluid inside a part is found for real, once)
            out = Path(args[1]).parent
            if args[0] == "measure":
                if end.before == "measure":
                    return 1, 0.0, SAID
                was = json.loads((out / "result.json").read_text()) if (out / "result.json").is_file() else {}
                (out / "result.json").write_text(json.dumps({"applied": [], "notes": [], **was, "ok": True,
                                                              "mesh_path": str(out / "case/constant/polyMesh"),
                                                              **({"ok": False, "error": SAID} if end.before == "facts" else {})}))
                return 0, 0.0, ""
            if end.before == "plan":
                return 1, 0.0, SAID
            if not kept.is_dir():
                got = real(module, args, **kw)
                assert got[0] == 0 and json.loads((out / "result.json").read_text()).get("planned"), got
                shutil.copytree(out, kept, ignore=shutil.ignore_patterns("job.json", "*.log"))
                return got
            shutil.copytree(kept, out, dirs_exist_ok=True)
            return 0, 0.0, ""
        return child

    def _build(self, mp, route: str, end: End) -> Met:
        from meshpipeline.application import card_rule
        from meshpipeline.engineer.routes import base, foam_cfd, hexcore, passage_cfd
        from meshpipeline.engines.bodyfit import internal
        from meshpipeline.engines.count_aim import CLASH
        from meshpipeline.sandbox import picture_jail
        mp.setenv("PYTHONPATH", str(SRC.parent))          # (the child programs that do run, on this very source)
        mp.setattr(card_rule, "repair_when_over", lambda *a, **k: True)
        mp.setattr(picture_jail, "available", lambda: (True, ""))
        o = self._opus(route, end.before == "fluid")
        child = self._child(route, end)
        mp.setattr(base, "run_child", child)
        mp.setattr(hexcore, "run_child", child)

        def breaks(*_a, **_k):
            raise RuntimeError(SAID)
        if end.before == "plan":
            mp.setattr(foam_cfd.FoamCfd, "_configure", breaks)
            mp.setattr(foam_cfd._Inside, "_configure", breaks)
        if passage := isinstance(o.route, passage_cfd.PassageCfd):
            mp.setattr(type(o.route), "plan", breaks if end.before == "plan" else lambda *a: CLASH + SAID if end.before == "count" else "")
        if end.before == "count" and not passage:
            mp.setattr(type(o.route), "count_clash", lambda *a: SAID)
        if end.before == "fluid":
            async def none(ws, state, **_k):
                stop = {"why": "leak", "words": SAID, "problem": {"at_mm": IN[0]} if end.placed else {}}
                (Path(ws) / internal.STAGING_STOP).write_text(json.dumps(stop))
                return {"ok": False, **stop}
            mp.setattr(internal, "stage_fluid", none)
            if not end.placed:               # (the openings' own places are known in any run; here there are none)
                from meshpipeline.engineer.routes import hexcore_internal
                mp.setattr(hexcore_internal, "_openings_at", lambda *a, **k: [])
        machine = Mesher(mp, None)

        def ran(case, **kw):
            machine.fails = [end.ran]
            if end.quality is not None:
                mesh = Path(case) / "constant" / "polyMesh"
                mesh.mkdir(parents=True, exist_ok=True)
                (mesh / "owner").write_text("0")
                (Path(case) / "mesh_quality.json").write_text(json.dumps(end.quality))
            return machine(case, **kw)
        mp.setattr(hexcore, "run_case", ran)
        s = o.s
        s.s.update(builds={}, controls=[] if inside(route) else with_flow_set([]), spot_tries={}, looks={}, said=[])
        s.t, s.scene = {"warnings": []}, None
        try:
            got = o.build("b1")
            if got.ok:
                return Met(True, len(machine.handed), {}, {}, {}, {}, {})
            return self._met(s, len(machine.handed), IN if inside(route) else OUT)
        finally:                             # (a mesh left unmeasured there would be gone on from by the next one)
            shutil.rmtree(s.dir / "builds" / "b1", ignore_errors=True)

    def _met(self, s, starts: int, at: list[list[float]]) -> Met:
        told, (_bid, raw, code) = s._stop_told("b1"), s._stopped_at("b1")
        steps = {"": (told, code, raw), **{n: (told["earlier_steps"][n], c, was) for n, (c, was) in FX.steps_before(code, raw).items()}}
        can: dict[str, tuple[str, str]] = {}
        planned = list(s.s["controls"])
        cannot: dict[str, str] = {}
        for step, (w, its, _raw) in steps.items():
            for h in w["ways"]:
                can.setdefault(tool(its, h), (step, h))
            cannot.update({tool(its, h): f for h, f in (w.get("ways_not_now") or {}).items()})
        for n, w in (told.get("later_steps") or {}).items():
            its = s.routes[s.s["engine"]].steps_after(raw)[n]
            cannot.update({tool(its, h): f for h, f in w["ways_not_now"].items()})
        scene, refused = json.loads((s.dir / "scene" / "scene.json").read_text()), {}
        for name, (step, h) in can.items():
            _w, its, was = steps[step]
            try:
                got = s._t_fix_spot(least(h, its.ways(was)[h], step, scene, at), None)
                if asyncio.iscoroutine(got):                    # (a script everything here let through: it is run at the stop next)
                    got.close()
                elif not got.get("next"):
                    refused[name] = json.dumps(got)
            finally:
                s.s.update(controls=list(planned), spot_tries={})
        cannot = {h: f for h, f in cannot.items() if h not in can}
        return Met(False, starts, raw, told, can, cannot, refused)


@pytest.fixture(scope="module")
def flow(tmp_path_factory, cads):                                                                             # noqa: F811
    return Flow(tmp_path_factory.mktemp("flow"), cads)


CASES = [(r, e) for r in ROUTES for e in ends(r)]
each = pytest.mark.parametrize(("route", "end"), CASES, ids=[f"{r}-{e.replace(' ', '_')}" for r, e in CASES])


def _all(flow: Flow, route: str) -> list[tuple[str, Met]]:
    return [(e, flow(route, e)) for e in ends(route)]


@functools.cache
def tools_of(route: str, code: Any) -> frozenset[str]:
    """Every tool the code of one step has at any stop of this route (none is written down here)."""
    raws = [{"kind": k, **more} for k in [*kinds_of(route), FX.UNFORESEEN] for more in ({}, {"stage": CW.STAGE}, {"at_mm": OUT, "layers": 3})]
    return frozenset(tool(code, h) for raw in raws for h in code.ways(raw))


@functools.cache
def steps_of(route: str) -> tuple[Any, ...]:
    """The code of every step this route can stop at, and of those before them."""
    r = ROUTES[route].__new__(ROUTES[route])
    pick = getattr(r, "fixer_of", lambda _raw: ROUTES[route].fixer)
    raws = [{"kind": k, **more} for k in [*kinds_of(route), FX.UNFORESEEN] for more in ({}, {"stage": CW.STAGE})]
    return tuple({id(c): c for raw in raws for c in (pick(raw), *(was for was, _r in FX.steps_before(pick(raw), raw).values()))}.values())


def _open(route: str, end: str, what: str, met: Met | None = None) -> tuple[str, str, str] | None:
    at = {end, *(["*"] if met is not None else []), *(["at the wall"] if met is not None and met.raw.get("stage") == CW.STAGE else [])}
    return next((k for k in KNOWN_OPEN if k[0] == route and k[1] in at and k[2] == what), None)


# ------------------------------------------------------------------------------------------------- 1 and 2: the script, every tool
def wrong_at(route: str, met: Met) -> dict[str, str]:
    """{a tool: what is wrong with it at this stop}, in words. What has to be named is every tool of the route, whatever step
    it belongs to (Areen, 22 Dec): one that cannot run at this stop with the fact why."""
    if met.ok:
        return {"": "the build calls itself a mesh that stands, and nothing reaches Opus"}
    out = {} if "script" in met.told["ways"] else {
        "script": f"Opus's own script is not offered ({met.cannot.get('script') or 'it is not named at all'})"}
    for h in sorted(frozenset().union(*(tools_of(route, c) for c in steps_of(route))) - set(met.can) - set(met.cannot) - set(out)):
        out[h] = "is a tool of this route and is not named here: neither offered nor refused with a reason"
    out.update({h: f"is refused without a reason ({f!r})" for h, f in met.cannot.items() if len(str(f).split()) < 4})
    out.update({h: f"is offered here, and refused when Opus takes it: {no}" for h, no in met.refused.items()})
    return out


@each
def test_at_every_stop_every_tool_is_offered_and_taken_or_refused_with_a_fact(route, end, flow):
    met = flow(route, end)
    bad = {h: w for h, w in wrong_at(route, met).items() if not _open(route, end, h, met)}
    assert not bad, f"{route}, stopped ({end}):\n" + "\n".join(f"  {h} {w}" for h, w in bad.items()) + f"\n{TOOLS}"


@pytest.mark.parametrize("route", ROUTES)
def test_what_is_refused_at_one_stop_can_run_at_another(route, flow):
    """A tool that can run at no stop of a route is refused by a sentence and not by anything measured."""
    met = _all(flow, route)
    can = {h for _e, m in met for h in m.can}
    never = {h: f for _e, m in met for h, f in m.cannot.items() if h not in can and not _open(route, "never", h)}
    assert not never, f"On {route} these can run at no stop at all, so nothing measured decides it:\n" + \
        "\n".join(f"  {h}: {f!r}" for h, f in never.items()) + f"\n{TOOLS}"
    gone = [k for h in can if (k := _open(route, "never", h))]
    assert not gone, f"This can run now, take it out of KNOWN_OPEN: {gone}"


@pytest.mark.parametrize("route", ROUTES)
def test_every_kind_of_stop_the_code_writes_was_met(route, flow):
    """The list of ways to fail above is written by hand; the kinds are read from the code: one it misses fails here."""
    seen = {str(m.raw.get("kind")) for _e, m in _all(flow, route) if not m.ok}
    assert kinds_of(route) <= seen, f"{route} can stop as {sorted(kinds_of(route) - seen)} and no build here ends so: add it to `ends`"


# ------------------------------------------------------------------------------------------------- 3: facts, never the answer
#: words that pick a tool, say what to ask of it or which fault it is for, or say what we think of it
ADVICE = re.compile(r"\b(look for|try|tr(ies|ying) (a|an|the|with)|should|ought|usual(ly)?|normally|best|better|instead|consider|recommend\w*|prefer\w*|"
                    r"suggest\w*|advis\w+|likely|probably|perhaps|maybe|right when|only when that|awkward|robust|safest|easiest|simplest|first choice|"
                    r"use (a|an|the)|or use|change the|allow more|widen|set (a|an|the)|choose|pick|you (can|could|may|might|must|need)|ask (for|lower|more|higher|that)|"
                    r"make (it|them|what) (finer|coarser|smaller|larger|takes)|for (a run|one|walls|faces|layers|cells) (stopped|broken|that)|tight corner|pinched|"
                    r"(finer|coarser|smaller|larger|fewer) \w+ (would|will|may|might|can))\b", re.I)


def hits(text: Any) -> list[str]:
    said = str(text)
    return [said[max(0, m.start() - 50):m.end() + 50].strip() for m in ADVICE.finditer(said)]


def words_told(met: Met) -> dict[str, str]:
    """{where it stands: every word of ours in the stop as Opus reads it}."""
    if met.ok:
        return {}
    out: dict[str, str] = {}
    for w in (met.told, *(met.told.get("earlier_steps") or {}).values()):
        for k in ("ways", "ways_not_now"):
            for h, text in (w.get(k) or {}).items():                 # (two steps may each have a "size")
                out[f"{k} of {h}"] = f"{out.get(f'{k} of {h}', '')}\n{text}"
    facts = {k: v for k, v in met.told.items() if k not in ("ways", "ways_not_now", "earlier_steps")}
    return {**out, **{k: json.dumps(v).replace(SAID, "") for k, v in facts.items()}}


#: what our code calls the reason of a failure, in its records
REASONS = {"why", "words", "error", "reason"}


@functools.cache
def reasons() -> tuple[tuple[str, int, str], ...]:
    """(file, line, text) of every reason a flow build can end with, as the code writes it: a record's why, what is raised,
    what a function that answers with a reason gives back. It becomes the stop's reason, word for word."""
    out = set()
    for f in sorted({*(f for e in ("bodyfit", "snappy", "cfmesh", "netgen") for f in SRC.glob(f"engines/{e}/*.py")),
                     *(Path(inspect.getfile(c)) for cls in ROUTES.values() for c in cls.__mro__ if issubclass(c, GmshCfd))}):
        for fn in (n for n in ast.walk(_tree(f)) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)):
            says = isinstance(fn.returns, ast.Name) and fn.returns.id == "str"
            for n in ast.walk(fn):
                for v in _reason(n, says):
                    out |= {(str(f.relative_to(SRC)), x.lineno, x.value) for x in ast.walk(v) if isinstance(x, ast.Constant) and isinstance(x.value, str)}
    return tuple(sorted(out))


@functools.cache
def _tree(f: Path) -> ast.AST:
    return ast.parse(f.read_text(encoding="utf-8"))


def _reason(n: ast.AST, says: bool) -> list[ast.expr]:
    if isinstance(n, ast.Dict):
        return [v for k, v in zip(n.keys, n.values, strict=True) if isinstance(k, ast.Constant) and k.value in REASONS]
    if isinstance(n, ast.Assign):
        named = {getattr(t, "id", None) or getattr(getattr(t, "slice", None), "value", None) for t in n.targets if isinstance(t, ast.Name | ast.Subscript)}
        return [n.value] if named & REASONS else []
    if isinstance(n, ast.keyword):
        return [n.value] if n.arg in REASONS else []
    if isinstance(n, ast.Raise):
        return [n.exc] if n.exc is not None else []
    if isinstance(n, ast.Call):
        return [*n.args] if _name(n) in ("failed", "ended", "stopped", "aside", *WRITERS) else []
    return [n.value] if says and isinstance(n, ast.Return) and n.value is not None else []


def test_no_word_of_a_stop_names_the_answer(flow):
    bad: dict[tuple[str, str], str] = {}
    for route in ROUTES:
        for end, met in _all(flow, route):
            for where, text in words_told(met).items():
                bad.update({(where, h): f"{route}, {end}" for h in hits(text)})
    for file, line, text in reasons():
        bad.update({(file, h): f"line {line}" for h in hits(text)})

    def among(k: tuple[str, str], rows: dict) -> list[tuple[str, str]]:
        return [r for r in rows if r[0] == k[0] and r[1] in k[1]]
    new = {k: v for k, v in bad.items() if not among(k, WORDS_OPEN) and not among(k, READ)}
    assert not new, "A stop tells Opus what to do:\n" + "\n".join(f"  {k[0]}: ...{k[1]}... ({v})" for k, v in sorted(new.items())) + \
        f"\n{FACTS}\n(Words that only look like it, once read, go in READ with why.)"
    gone = set(WORDS_OPEN) - {r for k in bad for r in among(k, WORDS_OPEN)}
    assert not gone, f"These words are gone, take them out of WORDS_OPEN: {sorted(gone)}"


@each
def test_a_place_is_told_only_where_one_was_named(route, end, flow):
    """What is wrong elsewhere on the surface is a fact of its own, never the place the mesher stopped at."""
    met = flow(route, end)
    if not _open(route, end, "places", met):
        assert bool(met.told["places"]) == ends(route)[end].placed, (
            f"{route} ({end}): the mesher named {'a' if ends(route)[end].placed else 'no'} place, and Opus is told {met.told['places'][:2]} "
            f"({len(met.told['places'])} in all).\n{FACTS}")


# ------------------------------------------------------------------------------------------------- 4: started once
@each
def test_a_mesher_that_failed_is_started_once(route, end, flow):
    met, want = flow(route, end), 0 if ends(route)[end].ran is None else 1
    if open_ := _open(route, end, "starts", met):
        assert met.starts != want, f"This is started once now, take it out of KNOWN_OPEN: {open_}"
        return
    assert met.starts == want, (f"{route} ({end}): one build started the mesher {met.starts} times, not {want}.\n{ONCE}")


# ------------------------------------------------------------------------------------------------- what is still open
def _still(flow: Flow) -> set[tuple[str, str, str]]:
    out = set()
    for route in ROUTES:
        for end, met in _all(flow, route):
            out |= {_open(route, end, h, met) for h in wrong_at(route, met)}
            if not met.ok and bool(met.told["places"]) != ends(route)[end].placed:
                out.add(_open(route, end, "places", met))
            if met.starts != (0 if ends(route)[end].ran is None else 1):
                out.add(_open(route, end, "starts", met))
    return out - {None}


def test_the_list_of_what_is_open_holds_only_what_is_there(flow):
    gone = {k for k in KNOWN_OPEN if k[1] != "never" or k[0] not in ROUTES} - (_still(flow) if KNOWN_OPEN else set())
    assert not gone, f"This works now, take it out of KNOWN_OPEN: {sorted(gone)}"


OPEN = [*(f"{' / '.join(k)}: {v}" for k, v in KNOWN_OPEN.items()), *(f"{k[0]}: ...{k[1]}...: {v}" for k, v in WORDS_OPEN.items())]


@pytest.mark.xfail(condition=bool(OPEN), strict=True, reason="still open: " + "; ".join(OPEN))
def test_nothing_is_open_any_more():
    assert not OPEN, "\n".join(OPEN)


def test_the_stops_are_read_from_the_code():
    after, wall = ({k for w in written() if w.of == of for k in w.kinds} for of in ("after the wall", "the wall"))
    assert {"cubes", "layers", "fill", "join", "memory", "quiet", "cells", "openings_off", "spaces"} <= after, after
    assert {"faces", "crossing", "folded", "open_edges", "join", "touching", "not_closed", "died", "slow", WS.NO_FLUID} <= wall, wall
    assert all(w.kinds for w in written()), [w for w in written() if not w.kinds]
    for route in ROUTES:
        assert "script" in tools_of(route, ROUTES[route].fixer) and len(kinds_of(route)) > 5, (route, kinds_of(route))
