"""contracts/fix_spot: every tool a step has is told at every stop (Areen, 22 Dec: Opus judges, not our code) - what can run with
what it does, what cannot as a plain fact, and the tools of the steps before the one that failed."""
from __future__ import annotations

import ast
import json
from itertools import product
from pathlib import Path
from types import SimpleNamespace

import pytest

import meshpipeline
from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import cfd_wall, foam_spot, mesh_as, plane_spot, sheet_spot, split_spot, spot, surface_fix
from meshpipeline.engineer.routes import hexcore_spot
from meshpipeline.engines import shell_spot
from meshpipeline.engines.bodyfit import wall_spot

WALL = SimpleNamespace(step=lambda raw: "the wall", ways=lambda raw: {"size": FX.Way("the wall's faces", needs=("size_mm",))},
                       own=lambda a, raw: {"op": "wall", **a})
FILL = SimpleNamespace(
    step=lambda raw: "the fill", own=lambda a, raw: {"op": "fill", **a}, earlier=lambda raw: {"the wall": (WALL, {"kind": "asked"})},
    ways=lambda raw: {"script": FX.Way("the cells there", needs=("code",)),
                      "layers": FX.Way("lower there", needs=("count",), cannot="this mesh has no layers: set_layers makes some")})
STOP = {"why": "no cells", "kind": "fill"}


def test_what_can_run_is_told_first_then_what_cannot_with_the_fact_and_the_steps_before():
    got = FX.told(STOP, "the fill", FILL.ways(STOP), (), {n: s.ways(r) for n, (s, r) in FX.steps_before(FILL, STOP).items()})
    assert list(got["ways"]) == ["script"]
    assert got["ways_not_now"] == {"layers": "this mesh has no layers: set_layers makes some"}
    assert list(got["earlier_steps"]) == ["the wall"] and "size_mm" in got["earlier_steps"]["the wall"]["ways"]["size"]


def test_a_tool_that_cannot_run_is_refused_with_the_same_fact():
    bad = FX.wrong({"how": "layers", "count": 1, "why": "x"}, FILL.ways(STOP))
    assert "cannot run at this stop" in bad and "this mesh has no layers" in bad
    assert "layers" not in FX.wrong({"how": "nothing", "why": "x"}, FILL.ways(STOP))


def test_an_earlier_step_is_reached_by_its_name_and_reads_the_stop_its_own_way():
    step, raw, bad = FX.chosen({"how": "size", "step": "the wall"}, FILL, STOP)
    assert (step, raw, bad) == (WALL, {"kind": "asked"}, "")
    assert FX.chosen({"how": "script"}, FILL, STOP)[0] is FILL and FX.chosen({"how": "script", "step": "the fill"}, FILL, STOP)[0] is FILL
    assert "one of the wall" in FX.chosen({"step": "the roof"}, FILL, STOP)[2]
    assert "no step before it" in FX.chosen({"step": "the roof"}, WALL, STOP)[2]
    # the step's name is where the answer goes, not something the step has to carry out
    assert not FX.wrong({"how": "size", "step": "the wall", "size_mm": 1.0, "why": "x"}, WALL.ways({}))
    assert not FX.lost({"how": "size", "step": "the wall", "size_mm": 1.0, "why": "x"}, {"op": "wall", "how": "size", "size_mm": 1.0})


def test_the_same_fix_at_another_step_is_another_try():
    a = {"how": "size", "size_mm": 1.0}
    assert not FX.same_try(a, {**a, "step": "the wall"}) and FX.answer({**a, "step": "the wall"})["step"] == "the wall"


# ------------------------------------------------------------------------------------------------- every stop of every mesher
SRC = Path(meshpipeline.__file__).parent


def _kinds() -> set[str]:
    """Every kind of stop any mesher's code writes down, read from the code itself: a new one is walked here unasked."""
    out = {"never seen before", FX.UNFORESEEN, *hexcore_spot.STEPS, *foam_spot.WHY, *wall_spot.REASONS}
    for f in [*SRC.glob("engineer/**/*.py"), *SRC.glob("engines/bodyfit/*.py"), *SRC.glob("engines/snappy/*.py")]:
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(n, ast.Call):
                continue
            name = getattr(n.func, "attr", getattr(n.func, "id", ""))
            if name == "spot" and n.args and isinstance(n.args[0], ast.Constant):
                out.add(str(n.args[0].value))
            if name in ("Stopped", "say", "tell", "stopped"):
                out |= {str(k.value.value) for k in n.keywords if k.arg == "kind" and isinstance(k.value, ast.Constant)}
    return out


#: what a stop may or may not carry, together in every combination
FACTS = {"faces": ["F9"], "at_mm": [[1, 1, 1]], "surface_kept": True, "layers": 5, "crashed": True, "finished_mesh_kept": True,
         "read_from_triangles": True, "surface_made": "remeshed", "made_in_one_go": True, "filled_kept": True}
METHODS = {"FEA": spot, "2D section": plane_spot, "thin sheet": sheet_spot, "hex core": hexcore_spot, "CFD wall": cfd_wall, "Snappy": foam_spot, "cfMesh": surface_fix.CFMESH,
           "Netgen": surface_fix.NETGEN, "VMTK": surface_fix.VMTK, "split into hexahedra": split_spot}


def _walk(step, raw):
    """Every step told at this stop, by name: the one that failed and those before it."""
    return {step.step(raw): step.ways(raw), **{n: s.ways(r) for n, (s, r) in FX.steps_before(step, raw).items()}}


@pytest.mark.parametrize("mesher", METHODS)
def test_at_every_stop_of_every_mesher_opus_has_the_script_and_every_tool(mesher):
    """Areen, 22 Dec: why is Opus not shown every tool and the script at every failure? It is: this fails when a stop leaves
    one out, or says of one that it cannot run without the fact why."""
    step, kinds = METHODS[mesher], _kinds()
    assert {"crossing", "no_solid", "no_fluid", "join", "folded", "fill", "layered", "died", "open"} <= kinds, kinds
    every: dict[str, set[str]] = {}
    for kind, on in product(sorted(kinds), product((False, True), repeat=len(FACTS))):
        raw = {"kind": kind, **{k: v for (k, v), yes in zip(FACTS.items(), on, strict=True) if yes}}
        steps = _walk(step, raw)
        for name, ways in steps.items():
            assert "script" in ways and not ways["script"].cannot and ways["script"].needs == ("code",), (name, raw)
            known = every.setdefault("its own" if name == step.step(raw) else name, set(ways))
            assert set(ways) == known, (name, raw, known ^ set(ways))
            assert not [h for h, w in ways.items() if w.cannot and len(w.cannot.split()) < 4], (name, raw)
        told = FX.told({**raw, "why": "x"}, step.step(raw), steps.pop(step.step(raw)), (), steps)
        assert "script" in told["ways"], raw
    assert {"repair", "script"} <= every["its own"]


def _no_way_of_an_fea_solid(how, command, **asked):
    """No stop of an FEA solid offers `how`; asked for all the same, or set as the command it stood for, it is refused."""
    for kind, on in product(sorted(_kinds()), product((False, True), repeat=len(FACTS))):
        raw = {"kind": kind, "parts": ["P1", "P2"], **{k: v for (k, v), yes in zip(FACTS.items(), on, strict=True) if yes}}
        ways = spot.ways(raw)
        assert how not in ways and not ways["script"].cannot, raw
        assert command not in json.dumps(FX.told({**raw, "why": "x"}, spot.step(raw), ways)), raw
    assert "here one of" in FX.wrong({"how": how, "why": "x", **asked}, ways)
    with pytest.raises(ValueError, match=f"how: {how} is no way on from this stop, one of .*script"):
        spot.own({"how": how, "why": "x", **asked}, raw)
    assert command not in spot.HOWS and spot.problems({"how": command, **asked}) == ["how: one of " + ", ".join(spot.HOWS)]


def test_a_way_an_fea_stop_does_not_offer_is_refused_by_its_name():
    _no_way_of_an_fea_solid("melt", "melted")


#: words that say when to pick a tool, or what the fault is
PICKS = r"(?i)\b(right when|only when that|usual|awkward|gave up|robust|best|better|tell (them|the user)|for layers broken|lie on each other)\b"


@pytest.mark.parametrize("mesher", ["hex core", "CFD wall"])
def test_a_tool_says_what_it_does_and_never_when_to_pick_it(mesher):
    """THE PIPELINE, step 6 (22 Dec): the stop gives Opus the facts and no hint about the answer."""
    import re
    step = METHODS[mesher]
    for kind, on in product(sorted(_kinds()), product((False, True), repeat=len(FACTS))):
        raw = {"kind": kind, "grown_by": "gmsh" if on[0] else "", **{k: v for (k, v), yes in zip(FACTS.items(), on, strict=True) if yes}}
        for how, way in step.ways(raw).items():
            assert not re.search(PICKS, f"{way.says} {way.cannot}"), (how, raw, way)
            assert not re.search(r"\b(script|repair|wrap)\b", way.cannot), (how, "names another tool as the answer", way.cannot)


def test_no_stop_of_the_hex_core_picks_its_tools():
    """A wall open along the body's own rim named the two tools it thought right (22 Dec)."""
    for f in SRC.glob("engines/bodyfit/*.py"):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call):
                assert not [k for k in n.keywords if k.arg == "ways"], (f.name, n.lineno)


@pytest.mark.parametrize("stage", ["mid-surface", "gaps", "faces"])
def test_at_every_stop_of_a_thin_sheet_opus_has_the_script(stage):
    for more in ({}, {"only_face": True}):
        ways = shell_spot.ways({"stage": stage, "faces": ["S1"], "gaps": [], **more})
        assert not ways["script"].cannot and ways["script"].needs == ("code",)


def test_every_route_opus_builds_with_has_the_code_of_its_stops():
    from meshpipeline.engineer.routes import PASSAGE_ROUTES
    from meshpipeline.engineer.routes.foam_cfd import CfMeshInside, SnappyInside
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    from meshpipeline.engineer.routes.hexcore import HexCore
    from meshpipeline.engineer.routes.hexcore_internal import HexCoreInternal
    for route in (GmshFea, HexCore, HexCoreInternal, SnappyInside, CfMeshInside, *(r() for r in PASSAGE_ROUTES.values())):
        assert route.fixer is not None and "script" in route.fixer.ways({}), route
    # (inside a part every mesher that starts from the staged fluid stops at the fluid itself when none could be made)
    for inside in (HexCoreInternal, SnappyInside, CfMeshInside):
        assert inside.fixer_of(inside.__new__(inside), {"stage": cfd_wall.STAGE}) is cfd_wall, inside


@pytest.mark.parametrize(("kind", "step"), [(mesh_as.SOLID, spot), (mesh_as.PLANE_STRESS, plane_spot), (mesh_as.SHEET, sheet_spot)])
def test_an_fea_build_that_names_no_stop_reaches_the_step_it_was_built_by(tmp_path, kind, step):
    """A flat section and a sheet were told the tools of a solid, and none of them ran there (22 Dec)."""
    import json

    from meshpipeline.contracts import fix_spot as FX
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    b1 = tmp_path / "builds" / "b1"
    b1.mkdir(parents=True)
    (tmp_path / "scene").mkdir()
    (tmp_path / "scene" / "scene.json").write_text(json.dumps({"parts": [{"id": "P1"}]}))
    (b1 / "job.json").write_text(json.dumps({"controls": [{"op": "mesh_as", "where": ["all"], "as": kind}]}))
    route = GmshFea("part.step")
    route.unforeseen(tmp_path, "b1", "an invented failure")
    stop = FX.read(b1)
    assert route.fixer_of(stop) is step
    assert "script" in step.ways(stop) and not step.ways(stop)["script"].cannot
    assert step.own({"how": "script", "code": "pass"}, stop)["op"] in ("script", "fix_spot")
