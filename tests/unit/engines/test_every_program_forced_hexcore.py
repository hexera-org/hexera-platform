# Responsibility: Guard step 6 of the approved pipeline for every step and program the hex core starts: the wall, the wrap, the cubes, the
#   fill, gmshToFoam, checkMesh and mergeMeshes, each made to crash, to be killed, to hang, to run out of memory and to leave nothing,
#   outside and inside a part, with an earlier build's files in the folder. Each time: one stop that names what ended and its own
#   words, nothing started after it.
# Boundaries: the real one-way run (spot_fill.run) and the real routes on stand-in programs. No gmsh, no OpenFOAM.
# Collaborates with: tests/unit/engines/test_every_program_forced.py (the same for the other flow meshers), engineer/routes/hexcore_spot.
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import numpy as np
import pytest
from tests.unit.engines.test_every_program_forced import (
    BOUNDARY,
    ENGINES,
    FOREIGN,
    HANGS,
    KILLED,
    MEMORY,
    NOTHING,
    SAYS,
    WORKS,
    _strings,
)

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer.routes import hexcore_spot as SC
from meshpipeline.engines import watched_step as WS
from meshpipeline.engines.bodyfit import hexcore as HX
from meshpipeline.engines.bodyfit import hexcore_block as HB
from meshpipeline.engines.bodyfit import internal_run as IR
from meshpipeline.engines.bodyfit import runner as R
from meshpipeline.engines.bodyfit import spot_fill as SF
from meshpipeline.sandbox.safe_exec import MemoryExpired

#: the calls that start one of OpenFOAM's programs here, and which argument names it
STARTERS = {"_foam": 1, "foam": 1, "foam_ended": 1, "run_step": 0, "run_captured": 0}
TOOL = re.compile(r"(?:^|&& |-parallel |\d+ |\} )([a-z][a-z]*[A-Z][A-Za-z]+)(?=\s|$)")


def _started() -> set[str]:
    """OpenFOAM's programs the hex core's own code starts, read from its source."""
    out: set[str] = set()
    for f in sorted((ENGINES / "bodyfit").glob("*.py")):
        for c in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            name = getattr(getattr(c, "func", None), "id", "") or getattr(getattr(c, "func", None), "attr", "")
            if isinstance(c, ast.Call) and name in STARTERS and len(c.args) > STARTERS[name]:
                out |= {m.group(1) for s in _strings(c.args[STARTERS[name]], {}, set()) for m in TOOL.finditer(s)}
    return out | {"checkMesh"}


FORCED = {"gmshToFoam", "checkMesh", "mergeMeshes"}


def test_every_program_of_the_hex_core_is_forced_here():
    assert _started() == FORCED, "a program was added: force it here"


def _bore() -> tuple[np.ndarray, np.ndarray]:
    """The wall of a straight bore, 40 mm wide and 100 mm long, with room for its cells everywhere."""
    n, m = 24, 16
    a, z = np.meshgrid(2 * np.pi * np.arange(n) / n, np.linspace(0, 100, m), indexing="ij")
    X = np.vstack([np.c_[20 * np.cos(a).ravel(), 20 * np.sin(a).ravel(), z.ravel()], [[0, 0, 0], [0, 0, 100]]])
    T = []
    for i in range(n):
        p, q = i * m, (i + 1) % n * m
        T += [t for k in range(m - 1) for t in ([p + k, q + k, q + k + 1], [p + k, q + k + 1, p + k + 1])]
        T += [[n * m, q, p], [n * m + 1, p + m - 1, q + m - 1]]
    return X, np.array(T)


PLACES = {"outside": ("T", R._route, {}), "inside": ("iB", IR._route, {"flow": "internal", "ports": []})}
WAYS = {"crashes": (SAYS, "cell 7 has no anchor"), "is killed": (KILLED, "SIGKILL|signal 9|exit -9"), "hangs": (HANGS, "no sign of life|nothing new|no progress|stopped"),
        "leaves nothing": (NOTHING, "left no|wrote no"), "runs out of memory": (MEMORY, "memory")}


@pytest.fixture
def bench(tmp_path, monkeypatch):
    real, broken = WS.run_step, {}

    def run_step(args, kind, **kw):
        said = " ".join(map(str, args))
        if "-m" in args:
            route = str(args[args.index("-m") + 3])
            args = ["bash", "-lc", f"source {tmp_path / 'bashrc'} && step {route}"]
            said = f"step {route}"
        if broken.get("how") == MEMORY and re.search(rf"\b{broken['program']}\b", said):
            (tmp_path / "ran").open("a").write(broken["program"] + "\n")
            raise MemoryExpired(args, None, used_gib=30.0, limit_gib=32.0)
        return real(args, kind, **{**kw, "window_s": 4.0, "poll_s": 0.1, "idle": False, "outputs": []})
    monkeypatch.setattr(WS, "run_step", run_step)
    # (the largest machine: on a smaller one the same plan goes one machine up first)
    monkeypatch.setattr(HB, "raise_if_out_of_memory", lambda *_a, **_k: None)
    monkeypatch.setattr(HB, "bigger_machine", lambda *_a, **_k: False)
    ws = tmp_path / "builds" / "b1" / "case"
    ws.mkdir(parents=True)
    (tmp_path / "scene").mkdir()
    np.savez(tmp_path / "scene" / "scene.npz", X=np.eye(3), T=np.array([[0, 1, 2]]), F=np.array([1]))
    (tmp_path / "scene" / "scene.json").write_text(json.dumps({"faces": [{"id": "F1", "parts": ["P1"]}]}))
    (ws.parent / "plan.json").write_text(json.dumps({"wall_m": 0.004, "layers": 0}))

    def go(where: str, program: str = "", how: str = ""):
        route, route_fn, more = PLACES[where]
        folder = tmp_path / "bin"
        folder.mkdir()
        (tmp_path / "boundary").write_text(BOUNDARY)
        mk = (f'mk(){{ mkdir -p "$1"; for f in points faces owner neighbour; do echo x > "$1/$f"; done; cat {tmp_path / "boundary"} > "$1/boundary"; }}\n'
              f'ran(){{ echo "$1" >> {tmp_path / "ran"}; }}\n')
        tools = {"step": f"ran step; cd {ws}; echo x > bodyfit_$1.msh; echo '{{\"ok\": true, \"cells\": 9}}' > bodyfit_$1.json",
                 "gmshToFoam": "ran gmshToFoam; mk constant/polyMesh; echo End", "checkMesh": WORKS["checkMesh"]}
        if how == MEMORY:
            broken.update(program=program, how=how)
        elif program:
            tools[program] = f"ran {program}; " + ("exit 0" if how == NOTHING and program == "checkMesh" else how)
        if program == "step":           # (it had come to its fill: the surface it was given is on disk)
            SF.note_fill_surface(ws, *_bore(), {})
            (ws / SF.FILL_SURFACE).rename(tmp_path / "given.npz")
            tools["step"] = f"cp {tmp_path / 'given.npz'} {ws / SF.FILL_SURFACE}; " + tools["step"]
        for name, body in tools.items():
            (folder / name).write_text(f"#!/bin/bash\n{mk}{body}\n")
            (folder / name).chmod(0o755)
        (tmp_path / "bashrc").write_text(f'export PATH="{folder}:$PATH"\n')
        (ws / f"bodyfit_{route}.msh").write_text("an earlier build's")
        spec = {"wall_m": 0.004, "layers": 0, "first_m": 0.0, "wall_name": "wall", "estimated_cells": 9, **more}
        record: dict = {"routes": [], "surface": {"triangles": 1}}
        R._write_system(ws)
        made = SF.run(ws, spec, record, route_fn=route_fn, bashrc=str(tmp_path / "bashrc"), threads=1, log_lines=[],
                      prepare=lambda: record.update(hexcore={"ok": False, "why": HX.WHY_RULE}))
        return made, record, (tmp_path / "ran").read_text().split(), ws

    def stage(name: str, how: str) -> tuple[dict, list[str]]:
        from meshpipeline.engines.bodyfit import plan as P
        inside = name in ("isurface", "icore")
        spec = {"wall_m": 0.004, "layers": 0, "first_m": 0.0, "wall_name": "wall", "estimated_cells": 9, "far_m": 0.1, "layer_growth": 1.2,
                "domain_min": [0, 0, 0], "domain_max": [1, 1, 1], **({"flow": "internal", "ports": []} if inside else {})}
        P.write_spec(ws, spec)
        if name == "wrap":              # (a file of triangles: no face of a CAD is meshed; it is open at one side)
            from meshpipeline.cad.stl_io import write_stl_binary
            from meshpipeline.engines.bodyfit import wrapped_run
            tet = np.array([[0, 0, 0], [.1, 0, 0], [0, .1, 0], [0, 0, .1]])
            write_stl_binary(ws / "input.stl", tet[[[0, 2, 1], [0, 1, 3], [1, 2, 3]]])
            spec["wrap"] = {"reason": wrapped_run.REASON_STL}
            P.write_spec(ws, spec)
        for f in ("bodyfit_fluid.brep", "bodyfit_cad.json"):
            (ws / f).write_text("{}")
        # (what an earlier build left in the folder: never taken for this one's)
        (ws / f"bodyfit_{name}.json").write_text('{"ok": true, "why": "an earlier build", "triangles": 4, "wrap": {"alpha_mm": 1.0}}')
        if how == MEMORY:
            broken.update(program="step", how=how)
        folder = tmp_path / "bin"
        folder.mkdir()
        (folder / "step").write_text(f'#!/bin/bash\necho step >> {tmp_path / "ran"}\n{"exit 0" if how == NOTHING else how}\n')
        (folder / "step").chmod(0o755)
        (tmp_path / "bashrc").write_text(f'export PATH="{folder}:$PATH"\n')
        record: dict = {"routes": [], "surface": {"triangles": 1}}
        if name in ("cubes", "icore"):
            R._write_system(ws)
            SF.run(ws, spec, record, route_fn=IR._route if inside else R._route, bashrc=str(tmp_path / "bashrc"), threads=1, log_lines=[],
                   prepare=lambda: IR.cubes_inside(ws, spec, record, threads=1) if inside else HB.prepare(ws, spec, record, stage=R._stage, threads=1))
        else:
            record = R._run_bodyfit_once(ws, bashrc=str(tmp_path / "bashrc")).get("bodyfit") or {}
        return record, (tmp_path / "ran").read_text().split()
    go.stage = stage
    return go


@pytest.mark.parametrize("where", PLACES)
def test_a_run_where_all_goes_well_is_no_stop(bench, where):
    made, record, ran, _ws = bench(where)
    assert ran == ["step", "gmshToFoam", "checkMesh"] and made is not None and "spot" not in record, record


@pytest.mark.parametrize("how", WAYS)
@pytest.mark.parametrize("program", ["step", "gmshToFoam", "checkMesh"])
@pytest.mark.parametrize("where", PLACES)
def test_a_program_that_fails_in_any_way_is_one_stop_with_its_words(bench, where, program, how):
    fails, words = WAYS[how]
    made, record, ran, ws = bench(where, program, fails)
    assert made is None and ran.count(program) == 1 and ran[-1] == program, f"started after it failed: {ran}"
    out = ws.parent
    SC.say(out, record["spot"], out.parent.parent / "scene" / "scene.json")
    raw = FX.read(out)
    ways = SC.ways(raw)
    told = FX.told(raw, SC.step(raw), ways)
    named = {"step": "", "gmshToFoam": "gmshToFoam|conversion of the mesh|OpenFOAM's mesh", "checkMesh": "checkMesh|mesh check|cell checks"}[program]
    # (a bore with room everywhere: no place is known, and none is made up)
    assert not record["spot"]["at_mm"] and not raw["places"] and "narrow" not in SC.words(raw), raw["places"]
    assert not any(x.strip() in json.dumps(told) for x in FOREIGN) and (how != "is killed" or program == "checkMesh" or "at work on cell 5" in told["reason"])
    assert re.search(words, told["reason"]) and re.search(named, told["reason"] + told["step"]), (told["step"], told["reason"])
    assert "script" in ways and not ways["script"].cannot and "repair" in ways and "wall" in " ".join(told["kept"])
    if program == "checkMesh":
        assert (ws / "constant" / "polyMesh" / "owner").is_file()


@pytest.mark.parametrize("how", WAYS)
def test_spaces_that_cannot_be_put_side_by_side_are_one_stop(tmp_path, monkeypatch, how):
    fails, words = WAYS[how]
    real = WS.run_step
    (tmp_path / "bin").mkdir()
    for name, body in {"mergeMeshes": "rm -rf constant/polyMesh; exit 0" if fails == NOTHING else fails, "checkMesh": WORKS["checkMesh"]}.items():
        (tmp_path / "bin" / name).write_text(f'#!/bin/bash\nran(){{ echo "$1" >> {tmp_path / "ran"}; }}\nran {name}\n{body}\n')
        (tmp_path / "bin" / name).chmod(0o755)
    (tmp_path / "bashrc").write_text(f'export PATH="{tmp_path / "bin"}:$PATH"\n')

    def run_step(args, kind, **kw):
        if fails == MEMORY:
            raise MemoryExpired(args, None, used_gib=30.0, limit_gib=32.0)
        return real(args, kind, **{**kw, "window_s": 4.0, "poll_s": 0.1, "idle": False, "outputs": []})
    monkeypatch.setattr(WS, "run_step", run_step)

    def one(sub: Path, _spec, **_k):
        (sub / "constant" / "polyMesh").mkdir(parents=True)
        for f in ("points", "faces", "owner", "neighbour", "boundary"):
            (sub / "constant" / "polyMesh" / f).write_text("x")
        return {"rc": 0, "bodyfit": {"pick": {"route": "iP"}, "built": {"cells": 5}}}
    monkeypatch.setattr(IR, "_run_one", one)
    spaces = [{"openings": ["a"], "volume_m3": 1.0}, {"openings": ["b"], "volume_m3": 1.0}]
    ws = tmp_path / "case"
    ws.mkdir()
    out = IR.run_spaces(ws, {"wall_m": 0.004, "layers": 0, "flow": "internal", "wall_name": "wall", "spaces": spaces, "ports": []}, spaces,
                        bashrc=str(tmp_path / "bashrc"))
    spot = out["bodyfit"]["spot"]
    assert out["rc"] != 0 and spot["kind"] == "spaces" and re.search(words, spot["why"]), spot
    assert "the mesh of every space" in " ".join(spot["kept"])
    assert fails == MEMORY or (tmp_path / "ran").read_text().split() == ["mergeMeshes"]


# ------------------------------------------------------------------------------------- the steps before the layers: wall and cubes
def _stages() -> set[str]:
    """The steps the hex core runs in a program of their own beside a route's, read from its source."""
    from meshpipeline.engines.bodyfit import hexcore_block
    out = set()
    for f in sorted((ENGINES / "bodyfit").glob("*.py")):
        for c in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            name = getattr(getattr(c, "func", None), "id", "") or getattr(getattr(c, "func", None), "attr", "")
            if isinstance(c, ast.Call) and name in ("_stage", "stage") and len(c.args) > 1:
                at = c.args[1]
                out |= {at.value} if isinstance(at, ast.Constant) else {getattr(hexcore_block, at.id)} if isinstance(at, ast.Name) and at.id.isupper() else set()
    return out


BEFORE_LAYERS = ("surface", "isurface", "wrap", "icore", "cubes")


def test_every_step_before_the_layers_is_forced():
    assert _stages() == set(BEFORE_LAYERS) == set(R._BEFORE_LAYERS), "a step was added: force it here"


@pytest.mark.parametrize("how", WAYS)
@pytest.mark.parametrize("stage", BEFORE_LAYERS)
def test_a_step_before_the_layers_that_fails_in_any_way_is_one_stop(bench, monkeypatch, tmp_path, stage, how):
    fails, words = WAYS[how]
    monkeypatch.setattr(HX, "choose", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(HX, "choose_inside", lambda *_a, **_k: (True, ""))
    out, ran = bench.stage(stage, fails)
    assert ran == ["step"], f"started after it failed: {ran}"
    spot = out.get("wall_stop") or out.get("spot")
    if stage == "isurface":             # (the route reads its stop off this record)
        from meshpipeline.engineer.routes import hexcore_internal as HI
        (tmp_path / "native.json").write_text(json.dumps({"bodyfit": out}, default=str))
        assert HI.wall_not_meshed(tmp_path)
        spot = HI._wall_stop(tmp_path, "it made no mesh")
    assert re.search(words, spot["why"]) and not out["routes"], out
    assert not spot.get("places") and not spot.get("at_mm") and not spot.get("suspects"), spot
    assert not any(x.strip() in json.dumps(spot) for x in FOREIGN) and (how != "is killed" or "at work on cell 5" in spot["why"]), spot
