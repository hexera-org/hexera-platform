"""AT EVERY STOP OF EVERY FEA ROUTE OPUS HAS ITS SCRIPT AND EVERY TOOL OF THE ROUTE (THE PIPELINE, steps 6 and 7, Areen, 22 Dec):
offered and then taken, or refused with a fact that is measured, so that it can be otherwise at another stop.

The kinds of part come from engineer/mesh_as, the kinds of stop from the code that writes them down: a new one is walked here
unasked. So do the steps after the fill, from what the route itself imports. And the same on a finished mesh (what a fix does to one
is tested beside engineer/finished_spot), and where nothing could read the part."""
from __future__ import annotations

import ast
import asyncio
import functools
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.unit.engineer import pipeline_source as S
from tests.unit.engineer.recorded import SAID as FIX_WORDS

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import filled, finished_spot, plane_spot, sheet_spot, spot
from meshpipeline.engineer import mesh_as as MA
from meshpipeline.engines import shell_spot as SHELL

RULE = "THE PIPELINE, step 7: Opus fixes the spot with a general tool of this route or its own script (always offered)."
SAID = "an invented failure"
#: the stop of a mix at the parts that are solid (engines/body_treatment)
SOLID_PARTS = "solid parts"

#: every kind of FEA part: what its parts are meshed as, one row for each kind the card can say, and the two that differ by file
ROUTES = {**{f"{k}": {"as": [k], "file": ".step"} for k in MA.KINDS if k != MA.LEAVE_OUT},
          "assembly": {"as": [MA.SOLID, MA.SOLID], "file": ".step"}, "triangle_file": {"as": [MA.SOLID], "file": ".stl"},
          "sheet_beside_a_solid": {"as": [MA.SHEET, MA.SOLID], "file": ".step"}}

#: kinds of part that share the code of their stops, by one name (KNOWN_OPEN only)
SHEETS, FLAT = "every sheet", "every 2D section"
#: WHAT IS STILL OPEN: it must become empty. (kind of part, stop, tool): what happens, and who takes it out. "*": at every
#: stop; "never": it can run at none; "build": the build it starts is turned away; "not read": nothing could read the part. One that works fails the test until it is
#: taken off this list, so the list can only get shorter.
KNOWN_OPEN: dict[tuple[str, str, str], str] = {
    ("every part", "not read", "script"): "where nothing could read the part, a script's mesh has no part to be checked against, so it is "
        "refused; to come: the script reads the file itself and what it leaves becomes the part (a8775567bdfe437eb)",
    (SHEETS, "*", "repair"): "asked inside the build, Opus can't say that the CAD itself has to be repaired (ab11bd4a864d4897d)",
    **{("sheet_beside_a_solid", "*", h): "a tool of the solid parts, named at no stop when a sheet stands beside them (ab11bd4a864d4897d)"
       for h in ("apart", "cut_out", "resurface")},
    **{(f"{k} .stl", "build", "script"): "a sheet or 2D model of a triangle file: the build is turned away before Opus's script, "
       "offered at that stop, has run (a120554f4d7bff811)" for k in (*MA.THIN, *MA.PLANE)},
}


# ------------------------------------------------------------------------------------------------- the stops the code writes
def _constants(fn: ast.AST, node: ast.AST) -> set[str]:
    """The words an expression can be: itself, either end of an `if`, or what its name was set to in this function."""
    if isinstance(node, ast.Constant):
        return {node.value} if isinstance(node.value, str) else set()
    if isinstance(node, ast.IfExp):
        return _constants(fn, node.body) | _constants(fn, node.orelse)
    if isinstance(node, ast.Name):
        out: set[str] = set()
        for a in ast.walk(fn):
            if isinstance(a, ast.Assign):
                for t in a.targets:
                    if isinstance(t, ast.Name) and t.id == node.id:
                        out |= _constants(fn, a.value) if not isinstance(a.value, ast.Name) else set()
                    elif isinstance(t, ast.Tuple) and isinstance(a.value, ast.Tuple):
                        for one, v in zip(t.elts, a.value.elts, strict=False):
                            if isinstance(one, ast.Name) and one.id == node.id:
                                out |= _constants(fn, v)
        return out
    return set()


@functools.cache
def solid_kinds() -> tuple[str, ...]:
    """Every kind of stop the solid route's code raises (engineer/spot.Stopped), and the two nobody raises: a failure no code
    foresaw, and a fix that failed itself."""
    out = {FX.UNFORESEEN}
    for s in S.sources("engineer"):
        if "Stopped(" not in s.text:
            continue
        for n in ast.walk(s.tree):
            if isinstance(n, ast.Call) and s.full(n.func) in ("Stopped", "meshpipeline.engineer.spot.Stopped") \
                    and (s.module == "engineer.spot" or s.full(n.func) != "Stopped"):
                fn = s.functions.get(s.name_of(n), s.tree)
                given = next((k.value for k in n.keywords if k.arg == "kind"), None)
                out |= _constants(fn, given) if given is not None else {_default_kind()}
    return tuple(sorted(out))


def _default_kind() -> str:
    import inspect
    return str(inspect.signature(spot.Stopped.__init__).parameters["kind"].default)


@functools.cache
def sheet_stages() -> tuple[str, ...]:
    """Every step a thin sheet's build stops at, as its code writes the stop down (a dict with a stage and a why)."""
    out: set[str] = set()
    for s in S.sources("engines", "cad"):
        if '"stage"' not in s.text or '"why"' not in s.text or not ("shell" in s.module or "midsurface" in s.module):
            continue
        for n in ast.walk(s.tree):
            keys = {k.value: v for k, v in zip(n.keys, n.values, strict=True) if isinstance(k, ast.Constant)} if isinstance(n, ast.Dict) else {}
            if {"stage", "why"} <= set(keys):
                out |= _constants(s.functions.get(s.name_of(n), s.tree), keys["stage"])
    return tuple(sorted(out))


@functools.cache
def later_steps() -> dict[str, object]:
    """The steps after the fill that stop by themselves: every module the solid route imports that has a STAGE and ways of its own."""
    from importlib import import_module
    route = next(s for s in S.sources("engineer") if s.module == "engineer.routes.gmsh_fea")
    own = {full.removeprefix("meshpipeline.") for full in route.names.values()}
    steps = [import_module(f"meshpipeline.{s.module}") for s in S.sources("engineer") if s.module in own and "ways" in s.functions]
    return {m.STAGE: m for m in steps if hasattr(m, "STAGE") and m not in (plane_spot, sheet_spot, finished_spot)}


#: what is left of the fill at a stop after it
HELD = {"its fill kept": filled.KEPT, "no fill kept": {}}


@functools.cache
def plane_stops() -> dict[str, dict[str, object]]:
    """Every stop a 2D section's code raises by itself: {its name: what routes/plane_fea._stopped writes beside its place}."""
    kinds: set[str] = set()
    for s in S.sources("engineer"):
        if "Stopped(" not in s.text or "plane_spot" not in s.text and s.module != "engineer.plane_spot":
            continue
        for n in ast.walk(s.tree):
            given = next((k.value for k in n.keywords if k.arg == "kind"), None) if isinstance(n, ast.Call) and s.full(n.func).endswith("Stopped") else None
            if given is None:
                continue
            set_there = [a.value for a in ast.walk(s.functions.get(s.name_of(n), s.tree)) if isinstance(a, ast.Assign) and isinstance(given, ast.Name)
                         and any(isinstance(t, ast.Name) and t.id == given.id for t in a.targets)]
            for x in (x for v in (given, *set_there) for x in ast.walk(v) if isinstance(x, ast.Name | ast.Attribute)):
                full = s.full(x)
                if full.startswith(plane_spot.__name__ + ".") or s.module == "engineer.plane_spot" and "." not in full:
                    kinds.add(getattr(plane_spot, full.rpartition(".")[2], None) or "")
    # (the whole mesh stands at a stop of its check or its curving; the check measures the elements there, so it knows a reach)
    return {f"2D {k}": {"kind": k, "mesh_kept": k in (plane_spot.SHAPE, plane_spot.CURVING), **({"reach_mm": 2.0} if k == plane_spot.SHAPE else {})}
            for k in sorted(kinds - {"", plane_spot.FIX})}


def stages_of(route: str) -> tuple[str, ...]:
    """Where a build with sheets in it can stop: a part that is all thin sheet has no solid parts to stop at."""
    return tuple(s for s in sheet_stages() if s != SOLID_PARTS or set(ROUTES[route]["as"]) != {MA.SHEET})


def is_thin(route: str) -> bool:
    return bool(set(ROUTES[route]["as"]) & set(MA.THIN))


def is_plane(route: str) -> bool:
    return bool(set(ROUTES[route]["as"]) & set(MA.PLANE))


def stops(route: str) -> list[str]:
    """The stops a build of this kind of part can end at: a sheet's and a section's own, or the solid parts'."""
    if is_thin(route):
        return [*(f"inside: {s}" for s in stages_of(route)), FX.UNFORESEEN]
    return [*plane_stops(), FX.UNFORESEEN] if is_plane(route) else [*(k for k in solid_kinds() if k != "fix"),
                                                    *(f"{stage}: {held}" for stage in later_steps() for held in HELD)]


# ------------------------------------------------------------------------------------------------- a stop as the build leaves it
@pytest.fixture(scope="module")
def parts(tmp_path_factory):
    """A block, two blocks side by side and the block as triangles, each read by the route's own code."""
    import gmsh

    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    d = tmp_path_factory.mktemp("cad")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 20, 20, 10)
        gmsh.model.occ.synchronize()
        gmsh.write(str(d / "one.step"))
        gmsh.model.mesh.generate(2)
        gmsh.write(str(d / "one.stl"))
        gmsh.model.mesh.clear()
        gmsh.model.occ.addBox(20, 0, 0, 20, 20, 10)
        gmsh.model.occ.synchronize()
        gmsh.write(str(d / "two.step"))
    finally:
        gmsh.finalize()
    out = {}
    for name in ("one.step", "two.step", "one.stl"):
        run = d / name.replace(".", "_")
        GmshFea(str(d / name)).scene(run)
        out[name] = (d / name, run / "scene")
    return out


def _session(route: str, parts, run: Path):
    """The session's own way from a failed build to Opus's fix, on this kind of part, with nothing meshed."""
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    from meshpipeline.engineer.session import EngineerSession
    kinds, file = ROUTES[route]["as"], ROUTES[route]["file"]
    cad, scene = parts[("two" if len(kinds) > 1 else "one") + file]
    made = GmshFea(str(cad))
    run.mkdir(parents=True, exist_ok=True)
    (run / "scene").symlink_to(scene)
    named = made._part_ids(run) or ["all"]
    controls = [{"id": f"C{i + 1}", "op": "mesh_as", "where": [p], "as": k, "thickness_mm": 1.0}
                for i, (k, p) in enumerate(zip(kinds, named if len(kinds) > 1 else ["all"], strict=False)) if k != MA.SOLID]
    s = EngineerSession.__new__(EngineerSession)
    s.dir, s.routes, s.t, s.session_id = run, {"gmsh": made}, {"warnings": []}, "x"
    s.s = {"engine": "gmsh", "builds": {}, "controls": controls, "next_control": 100, "purpose": "fea", "said": [], "looks": {}}
    s.caps, s.scene = SimpleNamespace(stall_s=600.0), None
    return s, made, controls


def _stopped(route: str, kind: str, placed: bool, parts, run: Path):
    """The build "b1" of this part, ended at this stop: written by the code that writes it in a real run."""
    s, made, controls = _session(route, parts, run)
    out = run / "builds" / "b1"
    out.mkdir(parents=True)
    (out / "job.json").write_text(json.dumps({"controls": controls}))
    scene = json.loads((run / "scene" / "scene.json").read_text())
    if kind == FX.UNFORESEEN:
        made.unforeseen(run, "b1", SAID)
    else:
        stage, _, held = kind.partition(": ")
        more = {"stage": stage, **HELD[held]} if stage in later_steps() else {}
        face, part = (next((int(r["id"][1:]) for r in scene.get(k) or []), 0) for k in ("faces", "parts"))
        own = {}
        if kind in plane_stops():
            own = {"stage": plane_spot.STAGE, **plane_stops()[kind]}
            kind = str(own.pop("kind"))
            placed = placed and kind != plane_spot.NO_SECTION
        spot.say(out, spot.Stopped(SAID, [face] if placed else [], [part] if placed and part else [], [[1.0, 1.0, 0.0]] if placed else [],
                                   kind=_default_kind() if more else kind, count=int(placed), more=more), scene, **own, **({"read_from_triangles": True} if ROUTES[route]["file"] == ".stl" else {}))
    s.s["builds"]["b1"] = {"ok": False, "controls": controls, "error": SAID}
    return s


def _inside(stage: str) -> dict:
    """A stop inside a sheet's build, by the code that writes it, with something to work on."""
    gap = {"wall": "Mid_1", "wall_mm": 1.0, "body": "Part_1", "edges": 2, "length_mm": 5.0, "at_mm": [[1.0, 1.0, 1.0]],
           "near": [{"wall": "Mid_2", "wall_mm": 1.0, "gap_mm": [0.5, 1.0]}]}
    SHELL.STATE.update(gaps=[gap], gaps_why="")
    if stage == "gaps":
        return SHELL.gaps_spot([gap], 1.0)
    if stage == "faces":
        return SHELL.face_spot({"mids": [{"id": "Mid_1", "body": "Part_1", "faces": ["Face_1"], "thickness_mm": 1.0}]},
                               centre=(1.0, 1.0, 1.0), area=4.0, mid="Mid_1", why=SAID, mm=1.0)
    return SHELL.walls_spot({"stage": stage, "why": SAID, "faces": [], "cad_faces": [], "parts": [], "walls": [], "at_mm": [], "mm_per_unit": 1.0})


#: a value for whatever a tool says it needs
GIVEN = {"size_mm": 0.5, "faces": ["F1"], "parts": ["P1"], "code": "pass", "count": 1, "height": 0.5, "at_mm": [[1.0, 1.0, 0.0]], "reach_mm": 2.0,
         "where": [{"point": [1.0, 1.0, 0.0], "radius_mm": 2.0}]}
#: what a sheet's own tools take in `more` (engines/shell_spot)
MORE = {"walls": {"walls_out": [["Face_1", "Face_2"]]}, "connect": {"walls": [["Mid_1", "Mid_2"]]}}


def _answer(how: str, way: FX.Way, step: str) -> dict:
    """The least Opus has to give for a tool that is offered."""
    a: dict = {**FIX_WORDS, "how": how, "why": "the test", **({"step": step} if step else {})}
    for need in way.needs:
        k = need.split("|")[0]
        if k in FX.PROPERTIES and k not in ("more", "by"):
            a[k] = GIVEN[k]
    if way.by:
        a["by"] = way.by[0]
    if "more" in way.needs or how in MORE and way.more:
        a["more"] = MORE[how]
    return a


class AtTheStop:
    """One stop as Opus meets it: what it is told, and the door its answer goes through."""

    def __init__(self, route: str, kind: str, placed: bool, parts, run: Path) -> None:
        self.inside = kind.startswith("inside: ")
        SHELL.SOLIDS[0] = bool({MA.SOLID, MA.MIX} & set(ROUTES[route]["as"]))        # (as engineer/routes/sheet_fea sets it)
        if self.inside:                       # (a sheet's build asks Opus itself, engines/shell_spot.ask)
            self.code, self.raw = SHELL, _inside(kind.removeprefix("inside: "))
            self.told = FX.told(self.raw, SHELL.step(self.raw), SHELL.ways(self.raw), (), SHELL._before(self.raw))
        else:
            self.s = _stopped(route, kind, placed, parts, run)
            self.told, (_bid, self.raw, self.code) = self.s._stop_told("b1"), self.s._stopped_at("b1")
        steps = {"": self.told, **(self.told.get("earlier_steps") or {})}
        #: {a tool that can run: the earlier step it is of, "" for the one that stopped}
        self.can: dict[str, str] = {}
        for step, w in steps.items():
            self.can.update({h: step for h in w["ways"] if h not in self.can})
        self.cannot = {h: f for w in steps.values() for h, f in (w.get("ways_not_now") or {}).items() if h not in self.can}

    def way(self, how: str) -> FX.Way:
        code, raw = FX.steps_before(self.code, self.raw)[self.can[how]] if self.can[how] else (self.code, self.raw)
        return code.ways(raw)[how]

    def refused(self, how: str) -> str:
        """What is said when Opus takes this tool with the least it asks for; "" when it is taken."""
        a = _answer(how, self.way(how), self.can[how])
        if self.inside:
            return SHELL.wrong(a, self.raw)
        for k in ("faces", "parts"):            # (the part's own, by their own numbers)
            if k in a:
                a[k] = [next(str(r["id"]) for r in self.s._ensure_scene().facts[k])]
        kept = [dict(c) for c in self.s.s["controls"]]
        try:
            got = self.s._t_fix_spot(a, None)
            if asyncio.iscoroutine(got):            # (a script everything here let through: it is run at the stop next)
                got.close()
                return ""
            return "" if got.get("next") else str(got)
        finally:
            self.s.s.update(controls=kept, spot_tries={})


CASES = [(r, k, p) for r in ROUTES for k in stops(r) for p in ((False,) if k == FX.UNFORESEEN or k.startswith("inside") else (True, False))]


@functools.cache
def tools_of(route: str) -> frozenset[str]:
    """Every tool this kind of part has at any of its stops, by the code of its steps (none is written down here)."""
    solid = {"kind": _default_kind(), "faces": ["F1"]}
    steps = [plane_spot] if is_plane(route) else [*([sheet_spot] if is_thin(route) else []), *([spot] if MA.SOLID in ROUTES[route]["as"] else [])]
    return frozenset({h for step in steps for h in step.ways(solid)}
                     | {h for stage in (stages_of(route) if is_thin(route) else ()) for h in SHELL.ways({"stage": stage})}) - {"give_up"}


@pytest.fixture(autouse=True)
def _doors(monkeypatch):
    from meshpipeline.application import card_rule
    from meshpipeline.sandbox import picture_jail
    monkeypatch.setattr(card_rule, "repair_when_over", lambda *a, **k: True)
    monkeypatch.setattr(picture_jail, "available", lambda: (True, ""))


def wrong_at(route: str, kind: str, placed: bool, parts, run: Path) -> dict[str, str]:
    """{a tool: what is wrong with it at this stop}, in words."""
    at, out = AtTheStop(route, kind, placed, parts, run), {}
    if "script" not in at.told["ways"]:
        out["script"] = f"Opus's own script is not offered ({at.cannot.get('script') or 'it is not named at all'})"
    for h in sorted(tools_of(route) - set(at.can) - set(at.cannot) - set(out)):
        out[h] = "is a tool of this kind of part and is not named here: neither offered nor refused with a reason"
    out.update({h: f"is refused without a reason ({f!r})" for h, f in at.cannot.items() if len(str(f).split()) < 4})
    for h in at.can:
        if h != "give_up" and (no := at.refused(h)):
            out[h] = f"is offered here, and refused when Opus takes it: {no}"
    return out


def _open(route: str, kind: str, tool: str) -> tuple[str, str, str] | None:
    shared = [] if route not in ROUTES else [SHEETS] if is_thin(route) else [FLAT] if is_plane(route) else []
    return next((k for k in KNOWN_OPEN if k[0] in (route, *shared) and k[1] in (kind, *(["*"] if kind not in ("never", "build") else []))
                 and k[2] == tool), None)


@pytest.mark.parametrize(("route", "kind", "placed"), CASES,
                         ids=[f"{r}-{k.replace(': ', '_').replace(' ', '_')}-{'placed' if p else 'no_place'}" for r, k, p in CASES])
def test_at_every_stop_every_tool_is_offered_and_taken_or_refused_with_a_fact(route, kind, placed, parts, tmp_path):
    bad = {h: w for h, w in wrong_at(route, kind, placed, parts, tmp_path / "run").items() if not _open(route, kind, h)}
    assert not bad, f"A {route} that stopped ({kind}, {'a place known' if placed else 'no place known'}):\n" + \
        "\n".join(f"  {h} {w}" for h, w in bad.items()) + f"\n{RULE}"


@pytest.mark.parametrize("route", ROUTES)
def test_what_is_refused_at_one_stop_can_run_at_another(route, parts, tmp_path):
    """A tool that can run at no stop of a kind of part is refused by a sentence and not by anything measured."""
    can: set[str] = set()
    cannot: dict[str, str] = {}
    for i, (_r, kind, placed) in enumerate(c for c in CASES if c[0] == route):
        at = AtTheStop(route, kind, placed, parts, tmp_path / str(i))
        can |= set(at.can)
        cannot.update(at.cannot)
    never = {h: f for h, f in cannot.items() if h not in can and not _open(route, "never", h)}
    assert not never, f"On a {route} these can run at no stop at all, so nothing measured decides it:\n" + \
        "\n".join(f"  {h}: {f!r}" for h, f in never.items()) + f"\n{RULE}"
    gone = [k for h in can if (k := _open(route, "never", h))]
    assert not gone, f"This can run now, take it out of KNOWN_OPEN: {gone}"


@pytest.mark.parametrize("file", [".step", ".stl"])
@pytest.mark.parametrize("kind", [k for k in MA.KINDS if k != MA.LEAVE_OUT])
def test_the_script_reaches_the_mesher_on_every_kind_of_part_and_file(kind, file, parts, tmp_path, monkeypatch):
    """The script is offered at the stop, so the build it starts has to run it: not turned away before anything starts."""
    from meshpipeline.engineer.routes import base, gmsh_fea
    ran = []

    def child(module, args, **_k):
        ran.append(module)
        return 1, 0.0, SAID
    monkeypatch.setattr(base, "run_child", child)
    monkeypatch.setattr(gmsh_fea, "run_child", child)
    cad, scene = parts["one" + file]
    route, run = gmsh_fea.GmshFea(str(cad)), tmp_path / "run"
    run.mkdir()
    (run / "scene").symlink_to(scene)
    (run / "builds" / "b1").mkdir(parents=True)
    got = route.build(run, "b1", [{"id": "C1", "op": "mesh_as", "where": ["all"], "as": kind, "thickness_mm": 1.0},
                                  {"id": "C2", "op": "script", "code": "pass"}])
    if open_ := _open(f"{kind} {file}", "build", "script"):
        assert not ran, f"This reaches the mesher now, take it out of KNOWN_OPEN: {open_}"
        return
    assert ran, (f"A {MA.KINDS[kind]} from a {file} file: the build with Opus's script was turned away before anything started: "
                 f"{got.error!r}.\n{RULE}")


@pytest.mark.parametrize("elements", ["tetrahedra", "hexahedra"])
@pytest.mark.parametrize("route", ROUTES)
def test_a_finished_mesh_has_the_script_and_every_tool_too(route, elements, parts, tmp_path):
    """Steps 8 and 9: Opus looks at the mesh it got, and what it does not like it changes there, on every kind of part."""
    s, _made, controls = _session(route, parts, tmp_path / "run")
    out = tmp_path / "run" / "builds" / "b1"
    out.mkdir(parents=True)
    (out / "job.json").write_text(json.dumps({"controls": controls}))
    flat = is_thin(route) or is_plane(route)
    kinds = {{"tetrahedra": "triangles", "hexahedra": "quads"}[elements] if flat else elements: 10}
    (out / "mesh_facts.json").write_text(json.dumps({"kinds": kinds, "elements": 10, "bad_elements": {"under_floor": 1, "worst": [{"size_mm": 1.0, "at_mm": [1.0, 1.0, 0.0]}]}}))
    (out / spot.SURFACE).touch()                    # (a build keeps its mesh to go on from: tested where the builds are)
    s.s["builds"]["b1"] = {"ok": True, "engine": "gmsh", "controls": controls}
    got = s._finished_at()
    assert got, f"A finished {route} of {', '.join(kinds)}: no tool and no script is offered on it (GmshFea.in_place says nothing of it).\n{RULE}"
    _bid, raw, code = got
    told = finished_spot.told(code, raw)
    names, cannot = set(told["ways"]), told.get("ways_not_now") or {}
    assert "script" in names, f"A finished {route} of {', '.join(kinds)}: Opus's own script is not offered: {cannot.get('script')!r}.\n{RULE}"
    bare = {h: f for h, f in cannot.items() if len(str(f).split()) < 4} | dict.fromkeys(set(code.ways(raw)) - names - set(cannot), "not named")
    assert not bare, f"A finished {route} of {', '.join(kinds)}: refused without a reason: {bare}.\n{RULE}"


def test_a_part_nothing_could_read_is_a_stop_with_the_script_and_the_other_readings(parts, tmp_path):
    from meshpipeline.engineer import reread, tools
    s, made, controls = _session("assembly", parts, tmp_path / "run")
    reread.unread(made, tmp_path / "other", SAID)
    got = s._made(made, "b1", controls)
    assert not got.ok and SAID in got.error, got
    s.s["builds"]["b1"] = {"ok": False, "engine": "gmsh", "controls": controls, "error": got.error}
    made.unforeseen(s.dir, "b1", got.error)
    told = s._stop_told("b1")
    assert told and SAID in json.dumps(told), f"the stop does not reach Opus with its reason: {told}\n{RULE}"
    assert "read_cad_again" in tools.names(tools.EVERY), "the other ways to read the part are no tool any more"
    if open_ := next((k for k in KNOWN_OPEN if k[1:] == ("not read", "script")), None):
        assert "script" not in told["ways"], f"The script is offered here now, take it out of KNOWN_OPEN: {open_}"
        return
    assert "script" in told["ways"], ("Where nothing could read the part, Opus's own script is not offered: "
                                      f"{(told.get('ways_not_now') or {}).get('script')!r}.\n{RULE}")


def _still_open(parts, folder: Path) -> set[tuple[str, str, str]]:
    seen = set()
    for i, (route, kind, placed) in enumerate(CASES):
        seen |= {_open(route, kind, h) for h in wrong_at(route, kind, placed, parts, folder / str(i))}
    return seen - {None}


def test_the_list_of_what_is_open_holds_only_what_is_there(parts, tmp_path):
    mine = {k for k in KNOWN_OPEN if k[1] not in ("never", "build", "not read")}
    gone = mine - _still_open(parts, tmp_path) if mine else set()
    assert not gone, f"This works now, take it out of KNOWN_OPEN: {sorted(gone)}"


@pytest.mark.xfail(condition=bool(KNOWN_OPEN), strict=True, reason="still open: " + "; ".join(f"{' / '.join(k)}: {v}" for k, v in KNOWN_OPEN.items()))
def test_nothing_is_open_any_more():
    assert not KNOWN_OPEN, "\n".join(f"{' / '.join(k)}: {v}" for k, v in KNOWN_OPEN.items())


def test_the_stops_are_read_from_the_code():
    assert {"crossing", "surface", "volume", "open", "no_solid", "crash", "quiet", "fix", FX.UNFORESEEN} <= set(solid_kinds()), solid_kinds()
    assert {"mid-surface", "gaps", "faces"} <= set(sheet_stages()), sheet_stages()
    assert {"2D section", "2D mesh"} <= set(plane_stops()), plane_stops()
    assert len(later_steps()) >= 2, f"the split and the curving stop by themselves, and are not found: {list(later_steps())}"
