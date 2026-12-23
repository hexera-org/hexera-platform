# Responsibility: Run cartesianMesh (and the native cartesian2DMesh for 2D) and report the result.
# Boundaries: the native seam: it executes the real mesher and returns the shared result contract. It judges nothing.
from __future__ import annotations

import json
import logging
import math
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path

from meshpipeline.cad.fluid_passages import PASSAGES_FILE
from meshpipeline.engines import flat_rework as FLAT
from meshpipeline.engines.cfmesh.foam_exec import (
    _DEFAULT_BASHRC,
    _foam_env,
    check_mesh,
    export_volume_vtk,
    scan_case_dicts,
)
from meshpipeline.sandbox.safe_exec import NativeOutcome, describe_native_result, run_guarded

logger = logging.getLogger(__name__)

#: The two cfMesh binaries, chosen by the marker `_configure_external_2d` writes.
CARTESIAN_MESH = "cartesianMesh"
CARTESIAN_2D_MESH = "cartesian2DMesh"

#: Written by `_configure_external_2d`; its presence is what makes a case 2D at run time.
TWO_D_MARKER = ".cartesian2d"

#: A case whose dicts were rejected never reaches an executor. Not a native failure.
RC_DICTS_REJECTED = -2

#: How much of the native log travels back with the result.
LOG_TAIL_LINES = 25

#: The measurement taken beside the mesh; foam_exec.check_mesh reads it before shelling out.
QUALITY_FILE = "mesh_quality.json"

#: Wall seconds per native stage (mesher, checkMesh, passage measure, a 2-D mesh's foamToVTK, total),
#: written beside the mesh and carried in the result as `timing`.
TIMING_FILE = "mesh_timing.json"

#: PASSAGES_FILE (cad/fluid_passages) is written by cfmesh_runner._stage_passages when the
#: confirmed openings lie on several separate passages: every passage after the first is a case
#: directory of its own (its surface only), meshed here with the same meshDict and merged in.
_SURFACE_FILE = re.compile(r'surfaceFile\s+"[^"]*"\s*;')

#: INS-29: the words a run whose opening landed in a dropped region fails with: the build stops at that opening
PORT_REGION_DROPPED = "an opening landed in a piece of its passage the mesher dropped"
#: the openings a run lost so, for the stop that shows where they are (engineer/routes/foam_cfd)
OPENINGS_LOST_FILE = "openings_lost.json"
# INS-35: a passage that lost an opening still brings the openings it kept into the mesh, and the refusal names
# the passages the run never meshed


def _not_meshed(port_lists: list[list[str]], first: int) -> str:
    """INS-35: the passages from number `first` on, which the run stopped before meshing, with their openings -
    so a gate that finds those openings with no faces is read for what it is ('' when there are none)."""
    rest = [(k, ports) for k, ports in enumerate(port_lists, start=1) if k >= first and ports]
    if not rest:
        return ""
    return " Not meshed, as the run stopped here: " + "; ".join(
        f"passage {k} ({', '.join(ports)})" for k, ports in rest) + "."


def _lost_openings(ws: Path, names: list[str]) -> None:
    (ws / OPENINGS_LOST_FILE).write_text(json.dumps(list(names)))


_CELL_SIZES = re.compile(r"\b(maxCellSize|cellSize|boundaryCellSize)(\s+)([0-9.eE+-]+)(\s*;)")
_N_CELLS = re.compile(rb"nCells:\s*(\d+)")
_N_LISTED = re.compile(rb"^\s*(\d+)\s*\(", re.M)


def ports_without_faces(polymesh: Path, ports: list[str]) -> list[str] | None:
    """INS-29: the `ports` a mesh holds no face of (missing or nFaces 0), or None when its boundary cannot be
    read (nothing judged)."""
    from meshpipeline.engines.layer_census import _boundary
    try:
        patches = _boundary(polymesh / "boundary")
    except OSError:
        return None
    return [p for p in ports if int(patches.get(p, (0, 0))[1]) <= 0]


def cells_of(polymesh: Path) -> int | None:
    """The cell count an OpenFOAM owner file's header notes - else about a third of the faces it lists (a hex
    mesh has about three faces per cell; cfMesh writes no note: abc 63401's passage failed unrefined) - or None."""
    try:
        with (polymesh / "owner").open("rb") as fh:
            head = fh.read(4096)
    except OSError:
        return None
    m = _N_CELLS.search(head)
    if m:
        return int(m.group(1))
    n = _N_LISTED.search(head.split(b"}", 1)[-1])
    return max(1, int(n.group(1)) // 3) if n else None


#: INS-39: the record of which connected cell region of the merged mesh holds which opening, written beside the
#: mesh of a case meshed as several passages (evidence; the run's words come from it)
PASSAGE_REGIONS_FILE = "passage_regions.json"
PASSAGE_REGIONS_RULE = "INS-39"


def opening_regions(polymesh: Path, ports: list[str]) -> dict | None:
    """INS-39: the connected cell regions of a polyMesh (cells joined through internal faces) and the region each
    of `ports` has its faces in, largest region first: {"cells": [per region], "openings": {port: [regions]}}.
    None when the mesh cannot be read (binary, missing files): nothing is judged then."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.layer_census import _boundary
    try:
        m = CM.lists_of(polymesh, "owner", "neighbour")
        patches = _boundary(polymesh / "boundary")
    except (OSError, ValueError):
        return None
    if m is None or not len(m["owner"]):
        return None
    owner, neighbour = m["owner"], m["neighbour"]
    n = int(max(int(owner.max()), int(neighbour.max()) if len(neighbour) else -1)) + 1
    k = len(neighbour)
    graph = coo_matrix((np.ones(k, dtype=np.int8), (owner[:k], neighbour)), shape=(n, n))
    _count, label = connected_components(graph, directed=False)
    sizes = np.bincount(label)
    rank = np.empty(len(sizes), dtype=np.int64)
    rank[np.argsort(-sizes, kind="stable")] = np.arange(len(sizes))
    out: dict = {"cells": sorted((int(s) for s in sizes), reverse=True), "openings": {}}
    for p in ports:
        start, nf = patches.get(p, (0, 0))
        if nf <= 0:
            out["openings"][p] = []
            continue
        regs = np.unique(rank[label[owner[start:start + nf]]])
        out["openings"][p] = [int(r) + 1 for r in regs]
    return out


def regions_judged(read: dict, port_lists: list[list[str]]) -> tuple[str, str]:
    """INS-39: (refusal, account) for a merged multi-passage mesh, from opening_regions. A passage whose openings
    sit in more than one cell region is cut in two inside the mesh, so the flow cannot go from one of its openings
    to another: that is a refusal in plain words. Otherwise the account says which region holds which openings,
    and that the passages lie side by side, not joined (they do not connect in the CAD); a region holding no
    opening is named (cells the flow never reaches)."""
    openings = read.get("openings") or {}
    cells = list(read.get("cells") or [])
    cut = []
    for k, ports in enumerate(port_lists, start=1):
        regs = sorted({r for p in ports for r in openings.get(p, [])})
        if len(regs) > 1:
            where = "; ".join(f"region {r}: " + ", ".join(p for p in ports if r in openings.get(p, []))
                              for r in regs)
            cut.append(f"passage {k} came out as {len(regs)} separate pieces ({where})")
    held = {r for regs in openings.values() for r in regs}
    rows = []
    for r in range(1, len(cells) + 1):
        names = [p for p, regs in openings.items() if r in regs]
        rows.append(f"region {r} ({cells[r - 1]:,} cells): " + (", ".join(names) if names else "no opening"))
    account = (f"the mesh holds {len(cells)} separate fluid volume(s), side by side and not joined - the passages "
               "do not connect in the CAD: " + "; ".join(rows) + ".")
    stray = [r for r in range(1, len(cells) + 1) if r not in held]
    if stray:
        account += (f" {len(stray)} region(s) hold no opening: cells the flow never reaches.")
    if cut:
        return (f"[CFMESH] the merged mesh does not keep each passage in one piece: {'; '.join(cut)}. The flow "
                "cannot pass between those openings in this mesh.", account)
    return "", account


def finer_mesh_dict(text: str, factor: float = 0.5, keeps: list[str] | tuple[str, ...] = ()) -> str:
    """INS-29: a meshDict with every cell size it sets (background, wall band, local boxes) times `factor`, but those of
    the blocks named in `keeps`."""
    kept = [m.span() for n in keeps if n for m in re.finditer(r"(?<![\w.])" + re.escape(n) + r"\s*\{[^{}]*\}", text)]
    return _CELL_SIZES.sub(lambda m: m.group(0) if any(a <= m.start() < b for a, b in kept) else
                           f"{m.group(1)}{m.group(2)}{float(m.group(3)) * factor:.6g}{m.group(4)}", text)

_BAD_FACES = re.compile(r"Number of bad faces is\s+(\d+)")
_WRONG_WAY = re.compile(r"(\d+)\s+faces pointing the wrong way")
_UNTANGLED = ("Finished untangling the mesh", "Finished renaming boundary patches")


def untangle_stall(log_tail: str) -> list[str]:
    """The broken cells a cartesianMesh run that ran out of time was still repairing, read from its
    log tail: its last untangling pass still counted bad faces, and it never reported the
    untangling finished. [] for a run that was merely slow (the soccer ball had finished untangling
    and was renaming its patches when its time ran out)."""
    text = str(log_tail or "")
    counts = list(_BAD_FACES.finditer(text))
    if not counts or int(counts[-1].group(1)) <= 0:
        return []
    if any(text.rfind(done) > counts[-1].start() for done in _UNTANGLED):
        return []
    wrong = [int(m.group(1)) for m in _WRONG_WAY.finditer(text)]
    bad = int(counts[-1].group(1))
    return [f"{bad:,} bad faces cfMesh could not untangle"
            + (f", {wrong[-1]:,} of them pointing the wrong way" if wrong else "")]


#: TIME-20: THE MESHER IS STOPPED WHEN IT IS NOT UNTANGLING, read from its own counts, never the clock.
#: cartesianMesh untangles in passes of at most UNTANGLE_PASS_ITERATIONS iterations, printing its bad
#: faces at each. static_mixer_004 (c2_res5t) spent 4,531 s of 5,514 s in 108 such passes; its last
#: rose to 64,438 bad faces and ended at 2,107, and the mesh was refused anyway. A pass is judged once
#: UNTANGLE_FAILED_PASSES earlier passes of the run have ended with bad faces left: at the geometric rate
#: of its last UNTANGLE_RATE_WINDOW iterations, a pass still at UNTANGLE_WATCH_MIN_FACES or more that
#: would need more iterations than it has left is not converging, and the run moves to the next engine.
UNTANGLE_RULE = "TIME-20"
UNTANGLE_PASS_ITERATIONS = 50
UNTANGLE_RATE_WINDOW = 10
UNTANGLE_FAILED_PASSES = 2
UNTANGLE_WATCH_MIN_FACES = 1000
_UNTANGLE_START = "Starting untangling the mesh"
_UNTANGLE_END = "Finished untangling the mesh"
_ITERATION_BAD = re.compile(r"Iteration (\d+)\. Number of bad faces is (\d+)")


def untangle_not_converging(log_text: str) -> str:
    """TIME-20: why the cartesianMesh run whose log reads `log_text` is not untangling ('' while it
    may be). The same log gives the same answer on any machine."""
    failed = 0
    cur: list[int] | None = None
    last_it = -1
    for line in str(log_text or "").splitlines():
        if _UNTANGLE_START in line:
            cur, last_it = [], -1
        elif _UNTANGLE_END in line:
            failed += 1 if cur and cur[-1] > 0 else 0
            cur = None
        elif cur is not None:
            m = _ITERATION_BAD.search(line)
            if m:
                # One untangling holds several loops, each counting its iterations from 0 or 1 again:
                # the rate is read inside the loop running now, never across a loop's restart
                # (static_mixer_004: 109 at one loop's start against 39,402 three iterations into the next).
                it = int(m.group(1))
                if it <= last_it:
                    cur = []
                last_it = it
                cur.append(int(m.group(2)))
    if cur is None or len(cur) <= UNTANGLE_RATE_WINDOW or failed < UNTANGLE_FAILED_PASSES:
        return ""
    now, then = cur[-1], cur[-1 - UNTANGLE_RATE_WINDOW]
    left = UNTANGLE_PASS_ITERATIONS - len(cur)
    if now < UNTANGLE_WATCH_MIN_FACES:
        return ""
    rate = now / then if then > 0 else float("inf")
    need = (UNTANGLE_RATE_WINDOW * math.log(now) / -math.log(rate)) if rate < 1.0 else float("inf")
    if need <= left:
        return ""
    return (f"cfMesh was not untangling the mesh: {failed} untangling passes had already ended with bad faces "
            f"left, and this one was at {now:,} bad faces after {len(cur)} iterations ({then:,} "
            f"{UNTANGLE_RATE_WINDOW} iterations before) - "
            + ("they were not falling" if need == float("inf") else
               f"at that rate it needed about {need:.0f} more iterations, and had {max(left, 0)} left"))


class UntangleWatch:
    """TIME-20 as a run watch: reads the growing log at each look and says why to stop, once."""

    def __init__(self, log: Path):
        self.log = Path(log)
        self.tripped = ""

    def __call__(self) -> str | None:
        if not self.tripped:
            try:
                self.tripped = untangle_not_converging(self.log.read_text(errors="replace"))
            except OSError:
                return None
        return self.tripped or None


def _watches(*watches):
    """One run watch from several: the first that says stop."""
    live = [w for w in watches if w is not None]

    def watch() -> str | None:
        for w in live:
            why = w()
            if why:
                return why
        return None
    return watch


def run_cartesian_mesh(workspace, *, context=None, bashrc: str = _DEFAULT_BASHRC,
                       timeout: int = 1800) -> dict:
    reason = scan_case_dicts(workspace)
    if reason:
        return {"rc": RC_DICTS_REJECTED, "timed_out": False, "log_tail": f"REJECTED: {reason}"}
    from meshpipeline.contracts.mesh_execution import run_mesh
    return run_mesh(workspace, engine="cfmesh", timeout=timeout)


#: how mesh_passages says a passage was STUCK (no sign of life for the stall window), not slow
PASSAGE_STALLED = "gave no sign of life"


def mesh_passages(ws: Path, *, bashrc: str = _DEFAULT_BASHRC, timeout: float = 1800.0) -> tuple[int, bool, str]:
    """THE OTHER PASSAGES of a case whose confirmed openings lie on several that do not connect
    (PASSAGES_FILE). cartesianMesh keeps the largest closed region it finds, so each passage is
    meshed in a case of its own - its surface, the case's own meshDict and controls - and merged
    into the case's mesh (mergeMeshes; patches of one name are one patch). Returns (rc, timed out,
    what went wrong in words, or ""): a passage that does not mesh fails the run, since its
    openings would otherwise come back with no faces."""
    try:
        spec = json.loads((ws / PASSAGES_FILE).read_text())
    except (OSError, ValueError) as exc:
        return 1, False, f"[CFMESH] the passages record could not be read: {exc}"
    deadline = time.monotonic() + float(timeout)
    angle = float(spec.get("feature_angle", 30.0))
    port_lists = [list(p or []) for p in (spec.get("ports") or [])]
    # INS-29: the first passage's openings are on the case's own mesh before anything is merged in: one that
    # landed in a dropped region fails the run here, before the further passages and the exports
    lost = ports_without_faces(ws / "constant" / "polyMesh", port_lists[0]) if port_lists else None
    if lost:
        _lost_openings(ws, lost)
        return 1, False, (f"[CFMESH] passage 1: {PORT_REGION_DROPPED} ({', '.join(lost)} has no faces)."
                          + _not_meshed(port_lists, 2))
    for k, rel in enumerate(spec.get("runs") or [], start=2):
        sub = (ws / str(rel)).resolve()
        if ws.resolve() not in sub.parents or not (sub / "geom.stl").exists():
            return 1, False, f"[CFMESH] passage {k}: its surface is missing ({rel})"
        shutil.rmtree(sub / "system", ignore_errors=True)
        shutil.rmtree(sub / "constant", ignore_errors=True)
        shutil.copytree(ws / "system", sub / "system")
        (sub / "constant").mkdir(exist_ok=True)

        def _left() -> float:
            return max(1.0, deadline - time.monotonic())

        def _run(cmd: str, cwd: Path, log_name: str, *leaves: str) -> None:
            run_program(cmd, cwd, log_name, bashrc=bashrc, leaves=leaves, timeout=_left())

        try:
            _run(f"surfaceFeatureEdges -angle {angle:g} geom.stl geom.fms", sub, "surfaceFeatureEdges.log", "geom.fms")
            md = sub / "system" / "meshDict"
            md.write_text(_SURFACE_FILE.sub('surfaceFile "geom.fms";', md.read_text(), count=1))
            mine = port_lists[k - 1] if len(port_lists) >= k else []
            _run(CARTESIAN_MESH, sub, "cartesianMesh.log", "constant/polyMesh/owner")
            # INS-29: EVERY OPENING OF THE PASSAGE HAS FACES, or the build stops at it: cartesianMesh kept one region
            # and the one holding the opening was dropped (a neck under a cell across)
            lost = ports_without_faces(sub / "constant" / "polyMesh", mine)
            if lost:
                # INS-35: the passage's openings that DID keep their faces go into the mesh the gate judges -
                # never read as zero because another opening of the passage was lost (abc 63401: outlet_2
                # had 6,392 faces in its passage's mesh, yet read zero beside the lost outlet_3)
                kept = [p for p in mine if p not in lost]
                cells = cells_of(sub / "constant" / "polyMesh")
                held = ""
                if kept and cells:
                    try:
                        _run(f"mergeMeshes -overwrite . {shlex.quote(str(rel))}", ws, f"mergeMeshes_p{k}.log")
                        held = f" In the mesh with its faces: {', '.join(kept)}."
                    except ProgramStopped as exc:
                        held = f" The passage's other openings could not be put into the mesh: {exc}."
                _lost_openings(ws, lost)
                return 1, False, (f"[CFMESH] passage {k}: {PORT_REGION_DROPPED} ({', '.join(lost)} has no faces, "
                                  f"{cells or 0:,} cells in the passage)." + held + _not_meshed(port_lists, k + 1))
            from meshpipeline.engines.cfmesh import layer_heights
            layer_heights.hold(sub)
            _run(f"mergeMeshes -overwrite . {shlex.quote(str(rel))}", ws, f"mergeMeshes_p{k}.log", "constant/polyMesh/owner")
            # INS-29: the merged mesh holds the passage's openings too (abc 99768: merged, yet outlet_3 was no patch
            # of the mesh)
            gone = ports_without_faces(ws / "constant" / "polyMesh", mine)
            if gone:
                _lost_openings(ws, gone)
                return 1, False, (f"[CFMESH] passage {k} could not be merged into the mesh: {', '.join(gone)} has "
                                  "no faces in the merged mesh")
        except ProgramStopped as exc:
            of = ", ".join(port_lists[k - 1]) if len(port_lists) >= k else ""
            if exc.ended.get("out_of_memory"):          # (the run's own result says it: a bigger machine makes it)
                raise ProgramStopped(exc.program, f"passage {k}" + (f" ({of})" if of else "") + f": {exc}", **exc.ended) from exc
            late = bool(exc.ended.get("timed_out"))
            return -1 if late else 1, late, (f"[CFMESH] passage {k}" + (f" ({of})" if of else "") + f": {exc}"
                                             + (f"; it {PASSAGE_STALLED}" if exc.ended.get("stalled") and PASSAGE_STALLED not in str(exc) else ""))
        # the merged mesh is the case's; the passage's own copy only fills the returned archive
        shutil.rmtree(sub / "constant" / "polyMesh", ignore_errors=True)
    # INS-39: mergeMeshes only puts the passages' meshes side by side - it joins nothing. The merged mesh's cell
    # regions are read, with the openings each holds, so the run says what it delivers (abc 63401: inlet + outlet_1
    # in one volume, outlet_2 + outlet_3 in another 100 mm away - two solids of an assembly) and refuses a mesh
    # that cut one passage in two
    read = opening_regions(ws / "constant" / "polyMesh", [p for ports in port_lists for p in ports])
    if read is not None:
        refusal, account = regions_judged(read, port_lists)
        try:
            (ws / PASSAGE_REGIONS_FILE).write_text(json.dumps(
                {"rule": PASSAGE_REGIONS_RULE, "passages": port_lists, "account": account, "refusal": refusal,
                 **read}, indent=1))
        except OSError:
            pass
        if refusal:
            return 1, False, refusal
        logger.info("cfMesh: %d further passage(s) meshed and placed beside the first (%s): %s",
                    len(spec.get("runs") or []), PASSAGE_REGIONS_RULE, account)
    else:
        logger.info("cfMesh: %d further passage(s) meshed and placed beside the first, not joined (their cell "
                    "regions could not be read)", len(spec.get("runs") or []))
    return 0, False, ""


def _cfmesh_brake(ws: Path, log: Path):
    """The size brake for this case: its run plan's estimated cells as the budget (cfmesh_runner
    RUN_PLAN_FILE); None when the case carries no plan (nothing to measure against)."""
    from meshpipeline.engines.cfmesh.cfmesh_runner import RUN_PLAN_FILE
    from meshpipeline.engines.size_brake import CFMESH_COUNTS, SizeBrake, release_band
    try:
        plan = dict(json.loads((ws / RUN_PLAN_FILE).read_text()) or {})
        est, fits = int(plan.get("estimated_cells") or 0), int(plan.get(BUILT_TO) or 0)
    except (OSError, ValueError, TypeError):
        return None
    # ENG-tmp7: a case that came out this size before it was re-planned is built this time, up to the cells a flow
    # mesh is built to without asking (release_ceiling) - not the standard machine's 8 M: the wrapped vehicle's octree
    # read 8.69 M twice on a 4.4 M plan and was stopped both times (fb3 lab, 4 Dec), where 8.69 M is a mesh we build
    return (SizeBrake(log, est, counts=CFMESH_COUNTS, release=(1, fits) if fits else release_band(ws, release_ceiling()))
            if est > 0 else None)


#: The run plan's key for a case that is built at the size its sizes and its part give, up to this many cells.
BUILT_TO = "built_to_cells"


def build_to_ceiling(workspace) -> None:
    """Say on the case's run plan that it is built at the size it comes out at, up to what one job builds. The estimate it
    was planned at is no reason to stop an engineer's build: its sizes are Opus's, and each build has a case folder of its
    own, so release_band never saw the stop before (22 Dec: a turbine at 4.64 M cells on a 2.55 M estimate, stopped every
    time)."""
    from meshpipeline.engines.cfmesh.cfmesh_runner import RUN_PLAN_FILE
    path = Path(workspace) / RUN_PLAN_FILE
    try:
        plan = dict(json.loads(path.read_text()) or {})
    except (OSError, ValueError, TypeError):
        return
    path.write_text(json.dumps({**plan, BUILT_TO: release_ceiling()}))


def release_ceiling() -> int:
    """ENG-tmp7's top: the cells a flow mesh is built to without asking (settings/policy.CELL_BUILD_WITHOUT_ASKING),
    never past what the largest machine carries (mesh_machine.ceiling_cells); a larger run moves machine (RUN-3)."""
    import meshpipeline.settings.policy as polcfg
    from meshpipeline.contracts.mesh_machine import ceiling_cells, normal_cells
    return max(normal_cells(), min(int(polcfg.CELL_BUILD_WITHOUT_ASKING), ceiling_cells()))


#: The quality record's key for the lines the user reads with the delivered mesh (application/final_result).
TOLD_KEY = "told"


def _tell(q: dict, line: str) -> None:
    """One more line the user and Opus read beside the mesh."""
    q[TOLD_KEY] = [*(q.get(TOLD_KEY) or []), line]


def _export(ws: Path, out: dict, *, bashrc: str) -> None:
    """The volume file the 2D reviewer cuts, beside a finished mesh. One that could not be written is told; the mesh stays."""
    try:
        export_volume_vtk(ws, bashrc=bashrc)
    except Exception as exc:  # noqa: BLE001 - an export must never lose a finished mesh
        logger.warning("the volume file of the mesh was not written", exc_info=True)
        q = out.setdefault("quality", {})
        _tell(q, f"The mesh is there, but the file its cuts are drawn from could not be written: {exc}.")
        (ws / QUALITY_FILE).write_text(json.dumps(q, default=str))


def _with_told(ws: Path, q: dict, plan_cells: int | None) -> dict:
    """The quality record with the lines the user reads beside the mesh: the count drive when it rescaled the sizes and
    its cells against the plan's outside the band (PLAN-cfd-11, both numbers), a sharp-edge step that did not run
    (LAD-cfd-33) and cfMesh's own warnings (LAD-cfd-34). Never silent, never a tool's name. The engineer's builds read these lines too (engineer/routes/foam_cfd), so nothing the mesher did by itself inside a build goes untold."""
    from meshpipeline.engines.cfmesh import budgets as B
    from meshpipeline.engines.cfmesh import count_drive as CD
    lines = [str(x) for x in (q.get(TOLD_KEY) or []) if str(x).strip()]
    cells = q.get("cells")
    want, typed = CD.goal(ws, plan_cells)
    driven = CD.driven_line(B.read_record(ws).get("count_drive"), typed=typed)
    if driven:
        lines.append(driven)
    if want and isinstance(cells, (int, float)) and not isinstance(cells, bool) and cells > 0:
        rec = {"built": int(cells), "planned": int(want), "typed": typed, "band": CD.band(), "rule": CD.COUNT_RULE,
               "driven": B.read_record(ws).get("count_drive") or None}
        q = {**q, "count_vs_plan": rec}
        line = CD.told_line(cells, want, typed)
        if line:
            lines.append(line)
    from meshpipeline.engines.cfmesh import layer_heights
    low = layer_heights.told(ws)
    if low:
        lines.append(low)
    # LAD-cfd-34: cfMesh's own warnings while it built, counted and told
    from meshpipeline.engines.cfmesh import log_warnings as W
    counts = W.read(ws)
    if counts:
        q = {**q, W.WARNINGS_KEY: {**counts, "rule": W.WARNINGS_RULE}}
        lines.extend(W.told(counts))
    return {**q, TOLD_KEY: list(dict.fromkeys(lines))} if lines else q


def _not_started(ws: Path, stop: dict, timing: dict, t0: float) -> dict:
    """LAD-cfd-32: the result of a run whose plan cannot fit the machine's memory - nothing started. Read as an
    out-of-memory stop (RUN-3: the same plan one machine up, at once), and on the largest machine handed on."""
    from meshpipeline.engines.cfmesh import budgets as B
    B.record(ws, early_stop=stop)
    timing["total_s"] = round(time.monotonic() - t0, 1)
    out = describe_native_result(returncode=-1, args=["cartesianMesh"], stage=CARTESIAN_MESH,
                                 output=f"[CFMESH] not started: {stop['words']}")
    out.update(out_of_memory=True, timed_out=False, used_gib=float(stop["need_gib"]),
               early_stop=dict(stop), timing=timing)
    try:
        (ws / TIMING_FILE).write_text(json.dumps(timing))
    except OSError:
        pass
    logger.warning("cfMesh: %s - not started: %s", B.EARLY_RULE, stop["words"])
    return out


class ProgramStopped(RuntimeError):
    """A program of the run that crashed, was killed, went quiet, ran out of memory or left nothing: `program`, how it ended in
    words, and what the run's result says of it (`ended`)."""

    def __init__(self, program: str, why: str, **ended):
        super().__init__(why)
        self.program, self.ended = program, ended


def run_program(cmd: str, cwd: Path, log_name: str, *, bashrc: str, leaves: tuple[str, ...] = (), timeout: float | None = None) -> None:
    """One program of the run beside the mesher, watched as the mesher is (stopped only on no sign of life, for memory or at
    the machine's own wall). ProgramStopped when it did not do its work; `leaves`: the files it has to have written."""
    from types import SimpleNamespace

    from meshpipeline.contracts.native_time import STALL_WINDOW_S
    from meshpipeline.engines.checkmesh_validity import ended_words, stopped_words
    name, log = cmd.split()[0], cwd / log_name

    def wrote() -> str:
        return log.read_text(errors="replace") if log.exists() else ""
    try:
        with log.open("w") as fh:
            rc = run_guarded(["bash", "-lc", f"source {bashrc} >/dev/null 2>&1 && {cmd}"], cwd=str(cwd), env=_foam_env(), stdout=fh,
                             stderr=subprocess.STDOUT, timeout=timeout, stall_s=STALL_WINDOW_S).returncode
    except subprocess.TimeoutExpired as exc:
        if getattr(exc, "out_of_memory", False):
            raise ProgramStopped(name, stopped_words(exc, wrote(), name), out_of_memory=True, used_gib=getattr(exc, "used_gib", None),
                                 limit_gib=getattr(exc, "limit_gib", None)) from exc
        if getattr(exc, "stalled", False):
            raise ProgramStopped(name, stopped_words(exc, wrote(), name), stalled=True, timed_out=True) from exc
        raise ProgramStopped(name, f"{name} was still at work when its machine's time was over", timed_out=True) from exc
    missing = [p for p in leaves if not (cwd / p).is_file() or not (cwd / p).stat().st_size]
    if rc != 0 or missing:
        raise ProgramStopped(name, ended_words(SimpleNamespace(returncode=rc, stdout=wrote(), stderr=""), name)
                             + (f"; it left no {', '.join(missing)}" if missing else ""), rc=rc or 1)


def _turn_back(ws: Path, bashrc: str, left: float) -> None:
    """A 2D mesh made in x-y of a section across another axis (cfmesh_runner.TURN_FILE) turned back to the part's own
    axes, with the surface it is checked against, before anything measures or exports it."""
    from meshpipeline.cad.stl_io import read_stl_solids
    from meshpipeline.engines.cfmesh.cfmesh_runner import TURN_FILE, _write_solid, turned_back
    if not (ws / TURN_FILE).exists():
        return
    axis = int(json.loads((ws / TURN_FILE).read_text())["axis"])
    # (the axes passed round once are 120 degrees about 1,1,1)
    run_program(f"transformPoints -rotate-angle '((1 1 1) {120 * (axis - 2)})'", ws, "transformPoints.log", bashrc=bashrc,
                leaves=("constant/polyMesh/points",), timeout=left)
    solids = read_stl_solids(ws / "geom.stl")
    with (ws / "geom.stl").open("w") as fh:
        for name, tris in solids.items():
            _write_solid(fh, name, turned_back(tris, axis).tolist())
    (ws / TURN_FILE).unlink()


def _stopped_at(exc: ProgramStopped) -> dict:
    """The result of a run a program beside the mesher stopped: which, how it ended, and nothing said of the mesher."""
    timed_out, rc = bool(exc.ended.get("timed_out")), int(exc.ended.get("rc") or -1)
    out = describe_native_result(returncode=rc, args=[exc.program], stage=exc.program, output=f"[CFMESH] {exc}",
                                 outcome=NativeOutcome.timed_out if timed_out else NativeOutcome.failed if rc == -1 else None)
    logger.warning("cfMesh: %s", exc)
    return {**out, **{k: v for k, v in exc.ended.items() if v is not None}, "stop": {"step": exc.program, "why": str(exc)}}


def _places_changed(ws: Path, bashrc: str) -> dict:
    """A finished 2D mesh sent back with places to change (CFD-flat1): changed there, checked, measured and exported as a mesh
    just made is; no mesher runs."""
    from meshpipeline.engines.layer_walls import of_case
    from meshpipeline.engines.workspace_facts import contract_patches
    t0 = time.monotonic()
    said, q = FLAT.run(ws, bashrc=bashrc, check=check_mesh)
    timing = {"places_s": round(time.monotonic() - t0, 1)}
    out = describe_native_result(returncode=0, args=["flat_rework"], stage="flat_rework", output="\n".join(said))
    try:
        q.update(of_case(ws, contract_patches(ws)))
    except Exception:  # noqa: BLE001 - evidence, not a verdict
        logger.warning("layer census after a change failed; omitted", exc_info=True)
    out["quality"] = q
    (ws / QUALITY_FILE).write_text(json.dumps(q, default=str))
    _export(ws, out, bashrc=bashrc)
    timing["total_s"] = round(time.monotonic() - t0, 1)
    out["timing"] = timing
    (ws / TIMING_FILE).write_text(json.dumps(timing))
    return out


def _run_cartesian_mesh_local(workspace, *, bashrc: str = _DEFAULT_BASHRC,
                              timeout: int = 1800) -> dict:
    ws = Path(workspace)
    is_2d = (ws / TWO_D_MARKER).exists()
    if is_2d and FLAT.asked(ws):
        return _places_changed(ws, bashrc)
    binary = CARTESIAN_2D_MESH if is_2d else CARTESIAN_MESH
    log = ws / "cartesianMesh.log"
    cmd = f"source {bashrc} >/dev/null 2>&1 && {binary}"
    # WALL TIME PER STAGE, in the result and beside the mesh. What runs after the mesher (checkMesh, the passage
    # measure, the census) has to be visible in the run's record, or a 13-second cartesianMesh inside an 18-minute
    # execution is invisible (Cloud Run execution f5r99, 2026-09-12).
    timing: dict[str, float] = {}
    t0 = time.monotonic()
    from meshpipeline.engines.cfmesh import budgets as B
    (ws / B.BUDGET_FILE).unlink(missing_ok=True)
    plan_cells = B.planned_cells(ws)
    B.record(ws, planned_cells=plan_cells, wall_s=int(timeout))
    # LAD-cfd-32: A PLAN THAT CANNOT FIT THE MACHINE'S MEMORY IS NOT STARTED - one machine up at once (RUN-3), never
    # after half an hour of meshing (the lab wing: 17.5 M cells, stopped for memory at 29 and 38 minutes)
    early = B.memory_stop(plan_cells)
    if early:
        return _not_started(ws, early, timing, t0)
    # NO GUESSED TIME LIMIT (contracts/native_time): `timeout` is the machine's WALL, and the mesher
    # is WATCHED - stopped only when its log has not grown for the stall window
    from meshpipeline.contracts.native_time import STALL_WINDOW_S
    from meshpipeline.sandbox.safe_exec import MemoryExpired, StalledExpired, StoppedByWatch
    stalled = False
    oom_gib: float | None = None
    # THE SIZE BRAKE (engines/size_brake): cartesianMesh prints the cells it built from its
    # octree before it maps the surface, adds layers and optimises; a count far past the case's own
    # run plan stops it there - deterministic, no clock - and the builder is told by how much
    # LAD-cfd-33: the sharp edges a worker with no OpenFOAM could not find are found here
    from meshpipeline.engines.cfmesh.features import features_on_the_mesher
    t_f = time.monotonic()
    try:
        if features_on_the_mesher(ws, bashrc=bashrc) is not None:
            timing["surfaceFeatureEdges_s"] = round(time.monotonic() - t_f, 1)
    except ProgramStopped as exc:
        return {**_stopped_at(exc), "timing": timing}
    # PLAN-cfd-11: the mesher's own first count says what it will build; outside the band around the plan it is
    # stopped there and starts again with every cell size nobody set scaled to the plan; a count asked for is the count
    # driven to (as often as it helps), the plan's estimate otherwise (once, an external flow with no size set)
    from meshpipeline.engines.cfmesh import count_drive as CD
    want, _typed = CD.goal(ws, plan_cells)
    asked, quote, keeps = CD.count_asked(ws)
    drive = CD.CountWatch(log, ws / "system" / "meshDict", want, asked=bool(asked), quote=quote) if CD.drivable(ws) else None

    def _left() -> float:
        """What is left of the machine's own wall."""
        return max(1.0, float(timeout) - (time.monotonic() - t0))
    t_m = time.monotonic()
    while True:
        # (a count asked is judged by the drive alone: headed for too many cells, it starts again)
        brake = None if asked and drive is not None else _cfmesh_brake(ws, log)
        stopped = ""                        # why we stopped it ourselves: said as that, never as a crash
        beside: ProgramStopped | None = None    # the program after the mesher that stopped the run
        untangle = UntangleWatch(log)       # TIME-20: an untangling that is not converging stops the run
        # (what is left of the machine's own wall when the mesher starts again)
        left = timeout if drive is None or not drive.tries else max(1.0, float(timeout) - (time.monotonic() - t0))
        shutil.rmtree(ws / "constant" / "polyMesh", ignore_errors=True)       # (an earlier build's: never taken for this one's)
        try:
            with log.open("w") as fh:
                proc = run_guarded(["bash", "-lc", cmd], cwd=str(ws), env=_foam_env(),
                                   stdout=fh, stderr=subprocess.STDOUT, timeout=left,
                                   stall_s=STALL_WINDOW_S, watch=_watches(brake, untangle, drive))
            rc, timed_out = proc.returncode, False
            if rc == 0:
                from meshpipeline.engines.cfmesh import layer_heights
                t_h = time.monotonic()
                layer_heights.hold(ws)
                timing["layer_heights_s"] = round(time.monotonic() - t_h, 1)
            # CFDREQ-64: the patches cut for layers on picked faces are folded back into their wall too
            from meshpipeline.engines.cfd_layers_here import folds as _lh_folds
            if rc == 0 and ((is_2d and (ws / "system" / "createPatchDict").exists()) or _lh_folds(ws)):
                run_program("createPatch -overwrite", ws, "createPatch.log", bashrc=bashrc, leaves=("constant/polyMesh/boundary",),
                            timeout=_left())
            if rc == 0 and is_2d:
                _turn_back(ws, bashrc, _left())
        except ProgramStopped as exc:
            beside = exc
        except StoppedByWatch as exc:
            rc, timed_out, stopped = -1, False, exc.reason
        except MemoryExpired as exc:
            rc, timed_out, oom_gib = -1, False, float(exc.used_gib)
            stopped = f"its machine was about to run out of memory ({oom_gib:.0f} GiB in use)"
        except StalledExpired:
            rc, timed_out, stalled = -1, True, True
        except subprocess.TimeoutExpired:
            rc, timed_out = -1, True
        if not (drive is not None and drive.tripped and not (brake is not None and brake.tripped) and not untangle.tripped and oom_gib is None):
            break
        # PLAN-cfd-11: stopped on its own first count - the cell sizes scaled, and the mesher starts again
        logger.warning("cfMesh: %s - %s", CD.COUNT_RULE, drive.tripped["why"])
        md = ws / "system" / "meshDict"
        md.write_text(finer_mesh_dict(md.read_text(), drive.start_again(), keeps))
        timing["count_read_s"] = round(time.monotonic() - t_m, 1)
    if drive is not None and len(drive.tries) > 1:
        B.record(ws, count_drive=drive.record())
    timing[f"{binary}_s"] = round(time.monotonic() - t_m, 1)
    if beside is not None:
        return {**_stopped_at(beside), "timing": timing}
    tail = ""
    if log.exists():
        tail = "\n".join(log.read_text(errors="replace").splitlines()[-LOG_TAIL_LINES:])
    stop: dict = {}
    if rc == 0 and not timed_out and not (ws / "constant" / "polyMesh" / "owner").is_file():
        rc, stopped = 1, "it ended as if done and left no mesh"
    if rc != 0 and not (drive is not None and drive.tripped):
        from types import SimpleNamespace

        from meshpipeline.engines.checkmesh_validity import ended_words
        stop = {"step": binary, "why": f"{binary} was stopped: {stopped}" if stopped else
                f"{binary} gave no sign of life any more, so it was stopped" if stalled else
                f"{binary} was still at work when its machine's time was over" if timed_out else
                ended_words(SimpleNamespace(returncode=rc, stdout=tail, stderr=""), binary)}
    if rc == 0 and not timed_out and not is_2d and (ws / PASSAGES_FILE).exists():
        t_p = time.monotonic()
        try:
            rc, timed_out, why = mesh_passages(ws, bashrc=bashrc,
                                               timeout=max(60.0, float(timeout) - (time.monotonic() - t0)))
        except ProgramStopped as exc:
            return {**_stopped_at(exc), "timing": timing}
        timing["passages_s"] = round(time.monotonic() - t_p, 1)
        stalled = stalled or (timed_out and PASSAGE_STALLED in why)
        if why:
            tail = (tail + "\n" + why).strip()
            stop = {"step": "the further passages", "why": why.removeprefix("[CFMESH] ")}
    # The SHARED reading of a native result - signal vs ordinary failure vs timeout - so this
    # bundle does not carry its own interpretation of a negative return code.
    out = describe_native_result(
        returncode=rc, args=["bash", "-lc", cmd], stage=binary,
        output=f"{tail}\n[CFMESH] stopped by us: {stopped}" if stopped else tail,
        outcome=NativeOutcome.timed_out if timed_out else NativeOutcome.failed if stopped else None)
    if stop:
        out["stop"] = stop
    if stalled:
        out["stalled"] = True
    if oom_gib is not None:
        # OUT OF MEMORY, stopped cleanly (sandbox/safe_exec.MemoryExpired): one machine up
        out.update(out_of_memory=True, timed_out=False, used_gib=oom_gib)
    if brake is not None and brake.released:
        # ENG-tmp7: built at the size the part sets, and said (application/final_result reads the quality record's told)
        out["brake_released"] = dict(brake.released)
        B.record(ws, brake_released=dict(brake.released))
    if brake is not None and brake.tripped:
        out["oversize"] = dict(brake.tripped)
        from meshpipeline.engines.size_brake import note_trip
        note_trip(ws, brake.tripped)
    elif untangle.tripped:
        out["untangle_not_converging"] = {"words": untangle.tripped, "rule": UNTANGLE_RULE}
        tail = (tail + "\n[CFMESH] " + untangle.tripped).strip()
        out["log_tail"] = tail
    # QUALITY IS MEASURED HERE, beside the mesh, and travels home with it. finalize and the
    # solvability gate call check_mesh on the worker, which carries no OpenFOAM: on the Cloud
    # Run path every figure came back empty and the reviewer refused a finished, paid-for mesh
    # for "required deterministic evidence missing ('metric:max_non_ortho',)" (HEX-6 pilot,
    # job 90f39982). Same remedy as engines/snappy/native.py: measure where the binary and the
    # bytes both are, write the figures next to the polyMesh, and read them back on the far
    # side (foam_exec.check_mesh prefers the file).
    if rc == 0 and not timed_out and (ws / "constant" / "polyMesh" / "owner").exists():
        # VER-mark8..11: the marks' asks met on the built mesh HERE, where OpenFOAM is (the finalizing worker has none)
        from meshpipeline.engines.mark_rework import rework_beside_mesher
        rework_beside_mesher(ws, bashrc=bashrc)
        try:
            t1 = time.monotonic()
            q = check_mesh(ws, bashrc=bashrc)
            timing["checkMesh_s"] = round(time.monotonic() - t1, 1)
            if q:
                # the passage measure beside the mesh too: cells across the local passage at
                # every boundary point (flow_gates.resolution_floor holds 12 at the narrowest).
                # It reads the boundary files only and gives up past its own budget.
                try:
                    from meshpipeline.engines.passage import passage_of_polymesh
                    from meshpipeline.engines.workspace_facts import read_flow_topology
                    if read_flow_topology(ws) == "internal":
                        t2 = time.monotonic()
                        q.update(passage_of_polymesh(ws))
                        timing["passage_measure_s"] = round(time.monotonic() - t2, 1)
                except Exception as exc:  # noqa: BLE001 - evidence, not a verdict
                    logger.warning("passage measure after meshing failed; omitted", exc_info=True)
                    _tell(q, f"How many cells lie across the narrowest place could not be measured: {exc}.")
                # the LAYERS cfMesh does not report, counted on the mesh where it was built: the
                # builder's run_mesh result then shows "2.0 of 5 requested", and the finalize step
                # reads the same figures back from the quality file
                try:
                    from meshpipeline.engines.layer_walls import of_case
                    from meshpipeline.engines.workspace_facts import contract_patches
                    t4 = time.monotonic()
                    q.update(of_case(ws, contract_patches(ws)))
                    timing["layer_census_s"] = round(time.monotonic() - t4, 1)
                except Exception as exc:  # noqa: BLE001 - evidence, not a verdict
                    logger.warning("layer census after meshing failed; omitted", exc_info=True)
                    _tell(q, f"The wall layers that were built could not be counted: {exc}.")
                q = _with_told(ws, q, plan_cells)
                out["quality"] = q
                (ws / QUALITY_FILE).write_text(json.dumps(q, default=str))
        except Exception as exc:  # noqa: BLE001 - the mesh is kept, and it is a stop: nothing is known of it
            logger.warning("the mesh could not be measured", exc_info=True)
            from meshpipeline.engines.check_stops import unfinished
            out["quality"] = unfinished(f"the mesh could not be measured: {type(exc).__name__}: {exc}"[:500])
            (ws / QUALITY_FILE).write_text(json.dumps(out["quality"]))
        if is_2d:
            # (Opus takes no 2-D flow yet, so the reviewer judges this mesh, on cuts of its volume file)
            t3 = time.monotonic()
            _export(ws, out, bashrc=bashrc)
            timing["foamToVTK_s"] = round(time.monotonic() - t3, 1)
    timing["total_s"] = round(time.monotonic() - t0, 1)
    out["timing"] = timing
    try:
        (ws / TIMING_FILE).write_text(json.dumps(timing))
    except OSError:
        pass
    logger.info("cfMesh native stages (s): %s", timing)
    return out


__all__ = ["CARTESIAN_2D_MESH", "CARTESIAN_MESH", "LOG_TAIL_LINES",
           "PASSAGES_FILE", "QUALITY_FILE", "mesh_passages", "RC_DICTS_REJECTED", "TWO_D_MARKER", "run_cartesian_mesh",
           "untangle_stall"]
