# Responsibility: Guard step 6 of the approved pipeline for the programs snappyHexMesh, cfMesh and Netgen start: each one, as the source
#   names it, is made to crash, to be killed, to hang, to run out of memory and to end with nothing left, and each time the run is ONE
#   stop that names that program with its own words, starts nothing by itself after it, keeps the good stages, and offers Opus every
#   way and its own script. A program added to a mesher is red here until a stand-in run starts it.
# Boundaries: the native runners with stand-in programs on their PATH. No OpenFOAM, no mesh.
# Collaborates with: tests/unit/engines/test_snappy_stops.py (the stand-ins of a snappyHexMesh run), engineer/foam_spot, engineer/surface_fix.
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
from tests.unit.engineer.test_mesh_stops import _run as _build_folder
from tests.unit.engines.test_snappy_stops import DICT, HANGS, SAYS, WORKS

import meshpipeline.engines as _E
from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import foam_spot as FS
from meshpipeline.engineer import surface_fix as SF
from meshpipeline.engineer.routes.base import BuildResult
from meshpipeline.sandbox import safe_exec as SE

ENGINES = Path(_E.__file__).parent
#: what starts a program: (call's name, which argument holds the command)
STARTERS = {"_sh", "sh", "_run", "run_guarded", "run_program", "_run_to_its_end"}
#: a command: the environment read, the ranks, then the program's own name before an option, or alone
_PROGRAM = re.compile(r"(?:^|&& |-np \{\} |\*\s)(?:source \S+ >/dev/null 2>&1 && )?([a-z][a-z]*[A-Z][A-Za-z0-9]+)(?=\s|$)"
                      r"|^([a-z_]+\.py)$")


def _text(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(str(v.value) if isinstance(v, ast.Constant) else "{}" for v in node.values)
    return None


def _bound(scope: list[ast.AST]) -> dict[str, list[ast.AST]]:
    """name -> what it is assigned from or looped over, in these functions and at the top of their module."""
    out: dict[str, list[ast.AST]] = {}
    for f in scope:
        for n in (f.body if isinstance(f, ast.Module) else ast.walk(f)):
            pairs = ([(t, n.value) for t in n.targets] if isinstance(n, ast.Assign) else [(n.target, n.iter)] if isinstance(n, ast.For) else [])
            for target, value in pairs:
                for name in _names(target):
                    out.setdefault(name, []).append(value)
    return out


def _strings(node: ast.AST, bound: dict[str, list[ast.AST]], seen: set[str]) -> list[str]:
    """Every string this expression can be, through the names it is made of."""
    out: list[str] = []
    for n in ast.walk(node):
        if (t := _text(n)) is not None:
            out.append(t)
        elif isinstance(n, ast.Name) and n.id not in seen:
            seen.add(n.id)
            for value in bound.get(n.id, []):
                out += _strings(value, bound, seen)
    return out


def _names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def programs(*files: Path) -> dict[str, set[str]]:
    """{program: the files that start it}, read from the source of these meshers."""
    found: dict[str, set[str]] = {}
    for f in files:
        tree = ast.parse(f.read_text(encoding="utf-8"))
        up = {c: p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or not call.args:
                continue
            name = call.func.id if isinstance(call.func, ast.Name) else getattr(call.func, "attr", "")
            if name not in STARTERS:
                continue
            scope: list[ast.AST] = [tree]
            at: ast.AST = call
            while at in up:
                at = up[at]
                if isinstance(at, ast.FunctionDef):
                    scope.append(at)
            for s in _strings(call.args[0], _bound(scope), set()):
                for m in _PROGRAM.finditer(s):
                    found.setdefault(m.group(1) or m.group(2), set()).add(f"{f.parent.name}/{f.name}")
    return found



# ------------------------------------------------------------------------------------------------ stand-ins for every program
BOUNDARY = "2\n(\n    wall\n    {\n        type wall;\n        nFaces 6;\n        startFace 0;\n    }\n" \
           "    inlet\n    {\n        type patch;\n        nFaces 4;\n        startFace 6;\n    }\n)\n"
MADE = "mk constant/polyMesh; echo End"
STAND_INS = {
    "snappy": {k: v for k, v in WORKS.items() if k != "mpirun"},
    "cfmesh": {"surfaceFeatureEdges": "ran surfaceFeatureEdges; echo x > geom.fms", "cartesianMesh": f"ran cartesianMesh; {MADE}",
               "cartesian2DMesh": f"ran cartesian2DMesh; {MADE}", "createPatch": "ran createPatch; echo End",
               "transformPoints": "ran transformPoints; echo End", "mergeMeshes": "ran mergeMeshes; echo End",
               "checkMesh": WORKS["checkMesh"], "foamToVTK": "ran foamToVTK; mkdir -p VTK/case_0; echo x > VTK/case_0/internal.vtu"},
    "netgen": {"netgen_mesh.py": "ran netgen_mesh.py; cd \"$1\"; echo '{\"step\": \"volume\", \"ok\": true, \"cells\": 9}' > netgen_run.json; "
                                 "echo x > mesh_volume.msh",
               "gmshToFoam": f"ran gmshToFoam; {MADE}", "checkMesh": WORKS["checkMesh"]},
}
#: a program that says it is done and left none of its files (checkMesh: said nothing)
NOTHING = "rm -rf constant/polyMesh geom.fms mesh_volume.msh constant/triSurface/*.eMesh processor*; exit 0"
MEMORY = "memory"
#: a library's warning in a program's log, as Python writes it: never told as the program's own last word
FOREIGN = ("/lib/pyvista/mesh.py:3: PyVistaDeprecationWarning: This filter is deprecated.", "  sel = pv.PolyData(pts).select_enclosed_points(shell)")
KILLED = "echo at work on cell 5; " + "".join(f"echo '{x}'; " for x in FOREIGN) + "kill -KILL $$"        # (a segfault waits for the system's core dump, longer than the window here)
WAYS = {"crashes": (SAYS, "cell 7 has no anchor"), "is killed": (KILLED, "SIGKILL|signal 9"),
        "hangs": (HANGS, "no sign of life|printed nothing"), "leaves nothing": (NOTHING, "left no|no points|no whole mesh|wrote nothing"),
        "runs out of memory": (MEMORY, "memory")}


def _written(ws: Path, engine: str, scene: str) -> None:
    """The case as its mesher finds it: `scene`, for cfMesh, a flat part ("2d") or two passages ("passages")."""
    for d in ("system", "constant"):
        (ws / d).mkdir(parents=True, exist_ok=True)
    (ws / "system" / "controlDict").write_text("writeFormat ascii;\n")
    if engine == "snappy":
        (ws / "constant" / "triSurface").mkdir()
        (ws / "system" / "snappyHexMeshDict").write_text(DICT)
        (ws / "system" / "createPatchDict").write_text("x")
    if engine == "cfmesh":
        from meshpipeline.engines.cfmesh import cfmesh_runner as R
        from meshpipeline.engines.cfmesh import features as F
        from meshpipeline.engines.cfmesh import native as N
        (ws / "geom.stl").write_text("solid wall\nendsolid wall\n")
        (ws / "system" / "meshDict").write_text('surfaceFile "geom.stl";\nmaxCellSize 0.1;\n')
        F.write(ws, angle=30.0, state="owed")
        if scene == "2d":
            (ws / N.TWO_D_MARKER).write_text("cartesian2DMesh\n")
            (ws / "system" / "createPatchDict").write_text("x")
            (ws / R.TURN_FILE).write_text(json.dumps({"axis": 1}))
        else:
            (ws / "_passages" / "p1").mkdir(parents=True)
            (ws / "_passages" / "p1" / "geom.stl").write_text("solid wall\nendsolid wall\n")
            (ws / N.PASSAGES_FILE).write_text(json.dumps({"runs": ["_passages/p1"], "ports": [["inlet"], ["inlet"]]}))
    if engine == "netgen":
        from meshpipeline.engines.netgen import runner as R
        (ws / "netgen_spec.json").write_text(json.dumps({"walls": ["wall"], "layers": 0, "feature_angle": 30.0, "estimated_cells": 1234}))
        (ws / R.FLUID_BOUNDARY).write_text("x")


SCENES = {"snappy": ("",), "cfmesh": ("passages", "2d"), "netgen": ("",)}


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """bench(engine, scene, program, how): one run of that mesher with that program failing that way. The build's folder, what the
    runner said, and the programs that were started, in order."""
    from meshpipeline.engines.cfmesh import foam_exec as cf
    from meshpipeline.engines.cfmesh import native as cn
    from meshpipeline.engines.netgen import foam_exec as nf
    from meshpipeline.engines.netgen import runner as nr
    from meshpipeline.engines.snappy import foam_exec as sf
    from meshpipeline.engines.snappy import native as sn
    real, out_of_memory = SE.run_guarded, []

    def watched(args, *a, **k):
        if out_of_memory and out_of_memory[0] in " ".join(map(str, args)):
            (tmp_path / "ran").open("a").write(out_of_memory[0] + "\n")
            raise SE.MemoryExpired(args, 1, used_gib=30.0, limit_gib=32.0)
        return real(args, *a, **{**k, "stall_s": 4.0, "poll_s": 0.1})
    for module in (cf, cn, nf, nr, sf, sn):
        monkeypatch.setattr(module, "run_guarded", watched)
    monkeypatch.setattr(sn, "_rank_count", lambda **_k: 2)
    monkeypatch.setattr(nr, "available", lambda: True)
    monkeypatch.setattr(nr, "netgen_python", lambda: "bash")
    monkeypatch.setattr(nr, "SCRIPT", tmp_path / "bin" / "netgen_mesh.py")

    def go(engine: str, scene: str, program: str = "", how: str = "", earlier: bool = False):
        out = _build_folder(tmp_path)
        ws, folder = out / "case", tmp_path / "bin"
        _written(ws, engine, scene)
        for f in EARLIER if earlier else ():
            (ws / f).parent.mkdir(parents=True, exist_ok=True)
            (ws / f).write_text(BOUNDARY if f.endswith("boundary") else '{"step": "volume", "ok": true, "cells": 9}' if f.endswith("json") else "x")
        folder.mkdir()
        (tmp_path / "boundary").write_text(BOUNDARY)
        mk = (f'mk(){{ mkdir -p "$1"; for f in points faces owner neighbour; do echo x > "$1/$f"; done; cat {tmp_path / "boundary"} > "$1/boundary"; }}\n'
              f'ran(){{ echo "$1" >> {tmp_path / "ran"}; }}\n')
        tools = {**({"mpirun": WORKS["mpirun"]} if engine == "snappy" else {}), **STAND_INS[engine]}
        if how == MEMORY:
            out_of_memory.append(program)
        elif program:
            tools[program] = f"ran {program}; " + ("exit 0" if how == NOTHING and program == "checkMesh" else how)
        for name, body in tools.items():
            (folder / name).write_text(f"#!/bin/bash\n{mk}{body}\n")
            (folder / name).chmod(0o755)
        (tmp_path / "bashrc").write_text(f'export PATH="{folder}:$PATH" STOP_AT="" STOP_HOW=""\n')
        run = {"snappy": sn._run_snappy_local, "cfmesh": cn._run_cartesian_mesh_local, "netgen": nr._run_netgen_local}[engine]
        got = run(ws, bashrc=str(tmp_path / "bashrc"), timeout=120)
        (out / "native.json").write_text(json.dumps(got, default=str))
        return out, got, (tmp_path / "ran").read_text().split()
    return go


def _as_opus_reads_it(out: Path, engine: str, got: dict) -> tuple[dict, dict]:
    """The stop the route writes of this run: as Opus reads it, and every way its step has."""
    r = BuildResult(build_id=out.name, ok=got["rc"] == 0 and not got.get("not_checked"), seconds=1.0,
                    error=str(got.get("not_checked") or got.get("log_tail") or "it made no mesh"))
    root = out.parent.parent
    if engine == "snappy":
        from meshpipeline.engineer.routes.foam_cfd import SnappyCfd
        (out / "plan.json").write_text(json.dumps({"controls": []}))
        SnappyCfd("x.step")._stopped(root, out.name, r, fixes=False)
        fixer = FS
    else:
        fixer = {"cfmesh": SF.CFMESH, "netgen": SF.NETGEN}[engine]
        SF.stopped(root, out.name, r, makes=f"{engine}: x", surface=out / "case" / "input.stl", cell_mm=0.1, fixes=False)
    raw = FX.read(out)
    assert raw is not None and not r.ok, "no stop: the run went on as if nothing had happened"
    return FX.told(raw, fixer.step(raw), fixer.ways(raw)), fixer.ways(raw)


def _files(engine: str) -> list[Path]:
    return sorted((ENGINES / engine).glob("*.py"))


STARTED = {e: programs(*_files(e)) for e in SCENES}


def test_the_programs_are_read_from_the_source():
    assert {"snappyHexMesh", "blockMesh", "checkMesh"} <= set(STARTED["snappy"])
    assert {"cartesianMesh", "surfaceFeatureEdges", "checkMesh"} <= set(STARTED["cfmesh"])
    assert {"netgen_mesh.py", "gmshToFoam", "checkMesh"} <= set(STARTED["netgen"])


#: a program whose end is no stop of its own - it works on a finished mesh that stays as it was: the test that forces it, where it
#: is told
ELSEWHERE = {("snappy", "topoSet"): "test_a_closing_that_fails_is_told_with_the_program_and_its_words",
             ("snappy", "collapseEdges"): "test_a_closing_that_fails_is_told_with_the_program_and_its_words",
             ("cfmesh", "foamToVTK"): "test_a_volume_file_that_was_not_written_is_told_beside_the_mesh"}


def test_every_program_forced_elsewhere_is_started_and_forced():
    assert all(p in STARTED[e] and t in globals() for (e, p), t in ELSEWHERE.items())


@pytest.mark.parametrize("program", ["topoSet", "collapseEdges", "checkMesh"])
def test_a_closing_that_fails_is_told_with_the_program_and_its_words(tmp_path, program):
    from tests.foam_fixtures import write_row_of_hexes

    from meshpipeline.engineer.routes.foam_cfd import SnappyCfd
    from meshpipeline.engines.snappy import stages as ST
    poly = tmp_path / "constant" / "polyMesh"
    write_row_of_hexes(poly)
    (tmp_path / "system").mkdir()
    (poly / "sets").mkdir()
    (poly / "sets" / ST.FLAGGED[0]).write_text("FoamFile\n{\n    format ascii;\n    class faceSet;\n}\n2\n(\n0\n1\n)\n")
    (tmp_path / "mesh_quality.json").write_text(json.dumps({"max_non_ortho": 40.0}))
    before = {f.name: f.read_bytes() for f in poly.iterdir() if f.is_file()}
    ran: list[str] = []

    def sh(cmd: str, _log: str) -> str:
        ran.append(cmd.split()[0])
        return f"{program} did not finish: cell 7 has no anchor" if cmd.startswith(program) else ""
    done = ST.close_faces(tmp_path, sh)
    assert ran.count(program) == 1 and ran[-1] == program and "cell 7 has no anchor" in done["stopped"]
    assert {f.name: f.read_bytes() for f in poly.iterdir() if f.is_file()} == before, "the finished mesh is as it was"
    row = {"op": "fix_spot", "how": "close", "note": "closed"}
    SnappyCfd("x.step").built_rows({"faces_closed": done}, [row])
    assert "cell 7 has no anchor" in row["note"] and "worse face" not in row["note"] and not row["done"]


@pytest.mark.parametrize("how", ["crashes", "is killed", "hangs", "leaves nothing", "runs out of memory"])
def test_a_volume_file_that_was_not_written_is_told_beside_the_mesh(bench, how):
    fails, words = WAYS[how]
    out, got, ran = bench("cfmesh", "2d", "foamToVTK", "exit 0" if fails == NOTHING else fails)
    told = " ".join(json.loads((out / "case" / "mesh_quality.json").read_text())["told"])
    assert got["rc"] == 0 and ran.count("foamToVTK") == 1 and "foamToVTK did not finish" in told and re.search(words, told), told


@pytest.mark.parametrize(("engine", "scene"), [(e, s) for e, ss in SCENES.items() for s in ss])
def test_a_run_where_all_goes_well_is_no_stop(bench, engine, scene):
    out, got, ran = bench(engine, scene)
    assert got["rc"] == 0 and not got.get("stop") and not got.get("said") and got["quality"]["cells"] == 1000, (got, ran)
    assert (out / "case" / "constant" / "polyMesh" / "owner").is_file()


def _runs_in(engine: str, program: str) -> str:
    """The scene of this mesher that starts the program."""
    return "2d" if program in ("cartesian2DMesh", "createPatch", "transformPoints", "foamToVTK") and engine == "cfmesh" else SCENES[engine][0]


@pytest.mark.parametrize("how", WAYS)
@pytest.mark.parametrize(("engine", "program"), [(e, p) for e in STARTED for p in sorted(STARTED[e]) if (e, p) not in ELSEWHERE])
def test_a_program_that_fails_in_any_way_is_one_stop_in_its_own_name(bench, engine, program, how):
    assert program in STAND_INS[engine], f"{engine} starts {program} ({sorted(STARTED[engine][program])}): give it a stand-in here"
    fails, words = WAYS[how]
    out, got, ran = bench(engine, _runs_in(engine, program), program, fails)
    assert ran.count(program) == 1 and ran[-1] == program, f"started after it failed: {ran}"
    told, ways = _as_opus_reads_it(out, engine, got)
    said = json.dumps(told)
    assert (program in said or MADE_BY.get(program, program) in said) and re.search(words, said), told["reason"]
    assert "script" in ways and ways["script"].cannot == "" and "repair" in ways, sorted(ways)
    assert set(told["ways"]) | set(told.get("ways_not_now") or {}) >= set(ways)
    assert not any(x.strip() in said for x in FOREIGN), told["reason"]
    if how == "is killed":
        assert "at work on cell 5" in said and not told.get("places"), told
    if program == "checkMesh":
        assert told["finished_mesh_kept"] and (out / "case" / "constant" / "polyMesh" / "owner").is_file()


#: what an earlier build in the same folder can have left
EARLIER = [f"{d}constant/polyMesh/{f}" for d in ("", "processor0/", "processor1/", "_passages/p1/") for f in ("points", "faces", "owner", "neighbour", "boundary")]
EARLIER += ["geom.fms", "_passages/p1/geom.fms", "mesh_volume.msh", "netgen_run.json", "constant/triSurface/wall.eMesh"]
#: a program that changes the mesh it is given: with nothing written, that mesh is still this run's own
IN_PLACE = {"createPatch", "transformPoints", "mergeMeshes", "checkMesh"}


@pytest.mark.parametrize(("engine", "program"), [(e, p) for e in STARTED for p in sorted(STARTED[e]) if (e, p) not in ELSEWHERE and p not in IN_PLACE])
def test_an_earlier_builds_files_are_never_taken_for_what_a_program_made(bench, engine, program):
    out, got, ran = bench(engine, _runs_in(engine, program), program, "exit 0", earlier=True)
    assert got["rc"] != 0 and ran.count(program) == 1 and ran[-1] == program, f"an earlier build's file was taken for its own: {ran}"
    assert re.search(WAYS["leaves nothing"][1], json.dumps(_as_opus_reads_it(out, engine, got)[0]))


#: how a stop names a program whose own name is a file's
MADE_BY = {"netgen_mesh.py": "Netgen"}
