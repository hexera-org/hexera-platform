# Responsibility: Run the pinned, patched fTetWild binary on one part (run_part), with its envelope (envelope_m) and the CAD's tessellation (tessellate) - the fTetWild tools CAD repair's tolerant probe uses (cad/repair/tolerant_probe).
# Boundaries: runs fTetWild in its own process (seeded and thread-stable: the same input gives the same mesh), within a time it is given. The FEA ladder's last rung that also ran it (LAD-fea-9) was removed on 20 Dec with the rules solid route: an FEA solid is Opus's (engines/fea_engineer).
# Collaborates with: cad/repair/tolerant_probe.py (CRS: the only product caller), devtools/validation/v3_eval/run_arm.py (binary), Dockerfile (the pinned fTetWild build).
"""fTetWild (Hu et al., "Fast Tetrahedral Meshing in the Wild", SIGGRAPH 2020; MPL-2.0): it fills the region a surface
encloses within an envelope round it, so a surface gmsh cannot recover as a boundary (faces that cross or touch, a fill
that crashes) still gives a valid tetrahedral mesh.

The envelope is a thousandth of the part's diagonal, lowered to a tenth of its thinnest wall, never under
EPS_FLOOR_SHARE of the diagonal unless a wall needs it (then never past WALL_KEEP_SHARE of that wall): fTetWild's time
grows steeply as its envelope shrinks. The CAD is tessellated within half the envelope. A run near its end is told by
its stop file to finish the mesh it has; at its end it is stopped.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

#: THE PINNED BUILD (Dockerfile ARG FTETWILD_COMMIT): wildmeshing/fTetWild at this commit, MPL-2.0.
COMMIT = "8118f810478e0e65a7bf2d8cecdc5e203a876e97"
VERSION = f"fTetWild {COMMIT[:12]} (patched: stop file, thread-stable)"
#: where the mesh image installs it (and the name on PATH)
BIN_NAME = "fTetWild"
BIN_PATH = "/opt/ftetwild/bin/fTetWild"
#: the envelope: fTetWild's own default share of the diagonal ...
EPS_DIAG_SHARE = 1e-3
#: ... never more than this share of the thinnest REAL wall (LAD-fea-17: real_walls) ...
EPS_WALL_SHARE = 0.1
#: ... never less than this share of the diagonal (LAD-fea-17: below it the run time grows past use)
EPS_FLOOR_SHARE = 3e-4
#: ... except that it never rises past this share of a real wall to reach that floor (under half the wall,
#: its two faces stay apart)
WALL_KEEP_SHARE = 0.4
#: ... and never under this share of the diagonal whatever the wall (the old floor)
EPS_MIN_SHARE = 2e-5
#: the CAD is tessellated within this share of the envelope
TESSELLATION_SHARE = 0.5
#: the tessellation's angular deflection (radians)
ANGULAR_DEFLECTION = 0.5
#: fTetWild's own optimisation stop (its default): the worst conformal AMIPS energy
STOP_ENERGY = 10.0
#: LAD-fea-18: fTetWild's own round cap (--max-its; its default 80)
MAX_ITS = 80
#: fTetWild's own cap on its sizing-field rounds (fixed in its source)
SIZING_ROUNDS = 20
#: LAD-fea-18: at this share of the rung's time a part still improving its elements is asked to finish the
#: mesh it has (the stop file); the rest is for its last steps (the outside filtered, the mesh written)
SOFT_SHARE = 0.8
#: ... or sooner: while this many of its longest rounds still fit before the hard deadline
ROUNDS_LEFT = 3.0
#: fTetWild's log level (2 = its info lines: progress the runner's watchdog reads)
LOG_LEVEL = 2
#: the line the driver reads which parts went to fTetWild
RUNG_LINE = "[FTETWILD]"


def binary() -> str | None:
    """The fTetWild binary the mesh image ships, or None where it is not installed."""
    found = shutil.which(BIN_NAME)
    if found:
        return found
    return BIN_PATH if Path(BIN_PATH).exists() else None


# #
# the driver's side: which parts, with what (pure)
# #


def envelope_m(diag_m: float, thinnest_m: float | None) -> float:
    """fTetWild's envelope for a part (see the module's words): its default share of the diagonal,
    never more than a tenth of the thinnest REAL wall (real_walls), never less than the floor (LAD-fea-17)."""
    eps = EPS_DIAG_SHARE * diag_m
    if thinnest_m and thinnest_m > 0:
        eps = min(eps, EPS_WALL_SHARE * thinnest_m)
    floor = EPS_FLOOR_SHARE * diag_m
    if eps >= floor:
        return eps
    # under the floor: the envelope rises to it, but never past WALL_KEEP_SHARE of a real wall (under half of
    # it, the wall's two faces stay apart) - a wall that thin keeps its section and costs its time
    return max(eps, EPS_MIN_SHARE * diag_m, min(floor, WALL_KEEP_SHARE * float(thinnest_m or math.inf)))


def _sig(v: float | None, digits: int = 6) -> float | None:
    if v is None:
        return None
    v = float(v)
    if v == 0 or not math.isfinite(v):
        return v
    return round(v, digits - 1 - int(math.floor(math.log10(abs(v)))))


# #
# geometry: the CAD's triangles, the nearest face, quadratic tetrahedra (pure numpy)
# #


# #
# the runner's side: the CAD's faces, the sizing field, one fTetWild run per part
# #


def tessellate(fmap, faces: list[int], deflection: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The faces' triangles within `deflection` (the shape's own unit), welded, outward as the faces
    are oriented: (xyz, tris, label = the 0-based face index)."""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_REVERSED
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    from meshpipeline.cad.fea_measure import _weld
    from meshpipeline.cad.occ_box import incremental_mesh

    blocks, tri_blocks, labels = [], [], []
    base = 0
    for k in faces:
        face = TopoDS.Face_s(fmap.FindKey(k + 1))
        incremental_mesh(face, float(deflection), ANGULAR_DEFLECTION)
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is None or tri.NbTriangles() == 0:
            continue
        trsf = loc.Transformation()
        nodes = np.array([(lambda q: (q.X(), q.Y(), q.Z()))(tri.Node(i).Transformed(trsf))
                          for i in range(1, tri.NbNodes() + 1)], dtype=float)
        flip = face.Orientation() == TopAbs_REVERSED
        t = np.empty((tri.NbTriangles(), 3), dtype=np.int64)
        for i in range(1, tri.NbTriangles() + 1):
            g = tri.Triangle(i)
            a, b, c = g.Value(1), g.Value(2), g.Value(3)
            t[i - 1] = (a, c, b) if flip else (a, b, c)
        blocks.append(nodes)
        tri_blocks.append(t - 1 + base)
        labels.append(np.full(len(t), k, dtype=np.int64))
        base += len(nodes)
    if not blocks:
        raise ValueError("the part's faces could not be tessellated")
    xyz, tris = _weld(np.vstack(blocks), np.vstack(tri_blocks))
    label = np.concatenate(labels)
    keep = (tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 0] != tris[:, 2])
    return xyz, tris[keep], label[keep]


def _write_obj(path: Path, xyz: np.ndarray, tris: np.ndarray) -> None:
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        fh.writelines(f"v {x:.17g} {y:.17g} {z:.17g}\n" for x, y, z in xyz.tolist())
        fh.writelines(f"f {a + 1} {b + 1} {c + 1}\n" for a, b, c in tris.tolist())


def _write_bg(path: Path, pts: np.ndarray, tets: np.ndarray, values: np.ndarray) -> None:
    """The background mesh in gmsh's 2.2 ASCII format, its sizes as the node field "values"
    (fTetWild's --bg-mesh reads exactly that)."""
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        fh.write("$MeshFormat\n2.2 0 8\n$EndMeshFormat\n$Nodes\n")
        fh.write(f"{len(pts)}\n")
        fh.writelines(f"{i + 1} {x:.17g} {y:.17g} {z:.17g}\n" for i, (x, y, z) in enumerate(pts.tolist()))
        fh.write(f"$EndNodes\n$Elements\n{len(tets)}\n")
        fh.writelines(f"{i + 1} 4 0 {a + 1} {b + 1} {c + 1} {d + 1}\n" for i, (a, b, c, d) in enumerate(tets.tolist()))
        fh.write("$EndElements\n$NodeData\n1\n\"values\"\n1\n0.0\n3\n0\n1\n")
        fh.write(f"{len(values)}\n")
        fh.writelines(f"{i + 1} {v:.17g}\n" for i, v in enumerate(values.tolist()))
        fh.write("$EndNodeData\n")


def _read_tets(path: Path) -> tuple[np.ndarray, np.ndarray]:
    import meshio

    m = meshio.read(str(path))
    tets = [c.data for c in m.cells if c.type == "tetra"]
    if not tets:
        raise ValueError("fTetWild wrote no tetrahedra")
    t = np.concatenate(tets).astype(np.int64)
    used, inv = np.unique(t, return_inverse=True)
    return np.asarray(m.points, dtype=float)[used], inv.reshape(t.shape)


class Progress:
    """LAD-fea-18: what fTetWild's own lines say about where it is - its phase, its optimisation round
    (of --max-its), the worst element energy and the element count it last printed, how much of the CAD's
    surface it had not yet inserted, and whether it stopped on the stop file. Fed one line at a time."""

    _PHASES = (("preprocessing ", "prepared"), ("tetrahedralizing ", "tetrahedralized"),
               ("cutting ", "inserted"), ("mesh optimization ", "optimised"))

    def __init__(self, max_its: int):
        self.max_its = int(max_its)
        self.phase = "preparing"
        self.round = 0
        self.energy: float | None = None
        self.tets: int | None = None
        self.uninserted: tuple[int, int] | None = None
        self.stopped = False
        self.sizing = 0
        self.phases: dict[str, float] = {}
        #: the longest round (optimisation or sizing field) so far, seconds
        self.longest = 0.0
        self._mark: float | None = None

    def feed(self, line: str) -> bool:
        """Read one line; True when it moved what the run's live line shows (phase or round)."""
        s = line.strip()
        before = (self.phase, self.round, self.sizing)
        for head, done in self._PHASES:
            # its info lines carry a time and a logger prefix: "[...] [float-tetwild] [info] cutting 1.5s"
            at = s.find(f"] {head}") + 2 if f"] {head}" in s else (0 if s.startswith(head) else -1)
            if at >= 0 and s.endswith("s"):
                try:
                    self.phases[done] = float(s[at + len(head):-1])
                except ValueError:
                    continue
                self.phase = {"prepared": "tetrahedralizing", "tetrahedralized": "inserting",
                              "inserted": "improving", "optimised": "finishing"}[done]
        if s.startswith("////////////////") and " pass " in s:
            try:
                self.round = int(s.split(" pass ")[1].split()[0]) + 1
                self.phase = "improving"
            except (IndexError, ValueError):
                pass
        elif s.startswith("//////////////// postprocessing"):
            self.phase = "finishing"
        elif s.startswith("/////////") and not s.startswith("//////////") and len(s.split()) == 2:
            # a round of the sizing field (at most SIZING_ROUNDS): "/////////3 1300.45" - its round, its worst energy
            try:
                self.sizing = int(s[9:].split()[0]) + 1
                self.energy = float(s.split()[1])
                self.phase = "sizing"
            except (IndexError, ValueError):
                pass
        elif s.startswith("max_energy = "):
            try:
                self.energy = float(s.split("=")[1])
            except ValueError:
                pass
        elif s.startswith("#t = "):
            try:
                self.tets = int(s.split("=")[1])
            except ValueError:
                pass
        elif "uninserted #f = " in s:
            try:
                a, b = s.split("uninserted #f = ")[1].split()[0].split("/")
                self.uninserted = (int(a), int(b))
            except (IndexError, ValueError):
                pass
        elif s.startswith("stop file:"):
            self.stopped = True
            self.phase = "finishing"
        moved = (self.phase, self.round, self.sizing) != before
        if moved and self.phase in ("improving", "sizing"):
            now = time.monotonic()
            if self._mark is not None:
                self.longest = max(self.longest, now - self._mark)
            self._mark = now
        return moved

    def label(self, name: str) -> str:
        """The mesher's own line for the stage file (never the user's words: contracts/narration says those)."""
        said = {"preparing": "preparing the surface", "tetrahedralizing": "tetrahedralizing",
                "inserting": "inserting the CAD's surface", "finishing": "finishing (filtering the outside, writing)"}
        if self.phase == "sizing":
            return (f"fTetWild {name}: refining to the sizing field, round {self.sizing} of at most {SIZING_ROUNDS}"
                    + (f", worst energy {self.energy:.3g}" if self.energy is not None else ""))
        if self.phase == "improving" and self.round < 1:
            return f"fTetWild {name}: starting to improve the elements"
        if self.phase == "improving":
            bits = [f"round {self.round} of at most {self.max_its}"]
            if self.energy is not None:
                bits.append(f"worst energy {self.energy:.3g}")
            if self.tets is not None:
                bits.append(f"{self.tets:,} tets")
            return f"fTetWild {name}: improving the elements, " + ", ".join(bits)
        return f"fTetWild {name}: {said.get(self.phase, self.phase)}"

    def record(self) -> dict:
        return {"rounds": self.round, "sizing_rounds": self.sizing, "energy": _sig(self.energy) if self.energy is not None else None,
                "uninserted": list(self.uninserted) if self.uninserted else None, "stopped": self.stopped,
                "phases_s": dict(self.phases)}


def _stage_note(ws: Path | None, key: str, label: str, n: int | None = None, of: int | None = None) -> None:
    if ws is None:
        return
    from meshpipeline.engines.gmsh.fea_adapter import note_stage

    note_stage(ws, key, label, n=n, of=of, unit="rounds" if n is not None else "")


def run_part(job: dict) -> dict:
    """One fTetWild run (its own process): job = {"dir", "xyz", "tris", "edge", "epsilon", "bg": (pts, tets,
    values) | None, "name"} and, optionally, "threads" (fTetWild's TBB threads, default 1), "max_its", "ws"
    (the workspace whose stage file shows its progress) and "soft_at" / "hard_at" (time.monotonic() deadlines,
    LAD-fea-18: at the soft one the stop file is written and fTetWild finishes the mesh it has; at the hard
    one it is killed). Returns {"xyz", "tets"} or {"error"}; writes nothing outside job["dir"] (and the stage
    file)."""
    import threading

    exe = binary()
    if exe is None:
        return {"error": "fTetWild is not installed in this mesh image"}
    d = Path(job["dir"])
    d.mkdir(parents=True, exist_ok=True)
    src, out = d / "input.obj", d / "output.msh"
    stop = Path(f"{out}.stop")
    stop.unlink(missing_ok=True)
    _write_obj(src, job["xyz"], job["tris"])
    xyz = job["xyz"]
    threads = max(1, int(job.get("threads") or 1))
    max_its = int(job.get("max_its") or MAX_ITS)
    # fTetWild's envelope is a share of ITS bounding box: the input's own box, as it computes it
    diag = float(np.linalg.norm(xyz.max(axis=0) - xyz.min(axis=0)))
    cmd = [exe, "-i", str(src), "-o", str(out), "--la", repr(float(job["edge"])),
           "-e", repr(float(job["epsilon"]) / diag), "--max-threads", str(threads),
           "--stop-energy", repr(STOP_ENERGY), "--max-its", str(max_its), "--level", str(LOG_LEVEL), "--no-color"]
    if job.get("floodfill"):
        cmd += ["--use-floodfill"]
    if job.get("bg") is not None:
        bg = d / "sizing.msh"
        _write_bg(bg, *job["bg"])
        cmd += ["--bg-mesh", str(bg)]
    else:
        (d / "sizing.msh").unlink(missing_ok=True)
    ws = Path(job["ws"]) if job.get("ws") else None
    progress = Progress(max_its)
    # LAD-fea-13: THE SAME INPUTS, THE SAME MESH. fTetWild on one thread runs with constant seeds, so a part whose
    # surface, settings and sizing are byte for byte those of a whole run already in its folder (one thread, not
    # stopped by the rung's time) gets that run's mesh without running again (the rung's refinement pass re-meshes
    # only the parts it refines)
    key = _run_key(d, cmd)
    done = d / "run.json"
    if out.exists() and done.exists():
        try:
            was = json.loads(done.read_text())
            if was.get("key") == key:
                pts, tets = _read_tets(out)
                return {**(was.get("facts") or {}), "xyz": pts, "tets": tets, "command": was.get("command"),
                        "reused": True}
        except Exception:  # noqa: BLE001 - a record that cannot be read is run again
            pass
    done.unlink(missing_ok=True)
    out.unlink(missing_ok=True)
    t0 = time.monotonic()
    tail: list[str] = []
    peak_kb = 0
    hwm_kb = 0
    timers: list[threading.Timer] = []
    killed = threading.Event()
    asked = threading.Event()
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=str(d)) as proc:
        assert proc.stdout is not None

        def ask_stop() -> None:
            # LAD-fea-18: the soft deadline - fTetWild ends its optimisation where it is and writes that mesh
            asked.set()
            stop.write_text("the rung's time is up\n")
            print(f"{RUNG_LINE} {job['name']}: the time this part allows is nearly spent - fTetWild is asked to "
                  "finish the mesh it has", file=sys.stderr, flush=True)

        def kill() -> None:
            killed.set()
            proc.kill()
        now = time.monotonic()
        if job.get("soft_at") is not None:
            timers.append(threading.Timer(max(0.0, float(job["soft_at"]) - now), ask_stop))
        if job.get("hard_at") is not None:
            # ... and sooner when a round is long: the stop is read only between rounds, so it is asked while
            # ROUNDS_LEFT of the longest round seen still fit before the hard deadline (a round of a big mesh's
            # sizing field took over 6 minutes: lab, 2 Nov)
            hard = float(job["hard_at"])

            def watch() -> None:
                while not asked.is_set() and not killed.is_set() and proc.poll() is None:
                    if time.monotonic() >= hard - ROUNDS_LEFT * progress.longest:
                        ask_stop()
                        return
                    time.sleep(2.0)
            timers.append(threading.Timer(0.0, watch))
        if job.get("hard_at") is not None:
            timers.append(threading.Timer(max(0.0, float(job["hard_at"]) - now), kill))
        for tm in timers:
            tm.daemon = True
            tm.start()
        _stage_note(ws, "ftetwild", progress.label(job["name"]))
        try:
            for line in proc.stdout:
                # fTetWild's own lines are the runner's sign of progress (the FEA watchdog reads output)
                print(f"{RUNG_LINE} {job['name']}: {line.rstrip()}", file=sys.stderr, flush=True)
                tail = (tail + [line.rstrip()])[-20:]
                if progress.feed(line):
                    # LAD-fea-18: the round and the worst energy on the run's live line
                    if progress.phase == "improving" and progress.round >= 1:
                        _stage_note(ws, "ftetwild_improving", progress.label(job["name"]), n=progress.round,
                                    of=max_its)
                    elif progress.phase == "sizing":
                        _stage_note(ws, "ftetwild_sizing", progress.label(job["name"]), n=progress.sizing,
                                    of=SIZING_ROUNDS)
                    else:
                        _stage_note(ws, "ftetwild", progress.label(job["name"]))
                hwm_kb = max(hwm_kb, _hwm_kb(proc.pid))
            hwm_kb = max(hwm_kb, _hwm_kb(proc.pid))
            try:
                _pid, status, usage = os.wait4(proc.pid, 0)
                rc = os.waitstatus_to_exitcode(status)
                proc.returncode = rc
                peak_kb = int(usage.ru_maxrss)
            except ChildProcessError:
                rc = proc.wait()
        finally:
            for tm in timers:
                tm.cancel()
    # ITS OWN PEAK: the kernel's high-water mark of fTetWild's own memory, read while it ran. The reaped
    # rusage's ru_maxrss also holds the forking process's resident memory at the fork (it carries across
    # fork and exec): beside a 1.5 GB parent every small part read 1.5 GB (lab, 26 Oct), so it stands
    # only where the high-water mark cannot be read
    peak_kb = hwm_kb or peak_kb
    seconds = round(time.monotonic() - t0, 1)
    peak_gib = round(peak_kb / 1024.0 ** 2, 2)
    facts = {"seconds": seconds, "peak_gib": peak_gib, "threads": threads, **progress.record()}
    # asked to finish: the stop file ends the optimisation (it says so) or the sizing-field rounds (silently)
    facts["stopped"] = bool(progress.stopped or (asked.is_set() and not killed.is_set()))
    if killed.is_set():
        return {**facts, "rc": rc, "out_of_time": True,
                "error": f"fTetWild was still {_doing(progress)} when the time this part allows ran out "
                         f"({_minutes(seconds)}), so it was stopped (LAD-fea-18)"}
    if rc != 0 or not out.exists():
        return {**facts, "error": f"fTetWild exited {rc}: " + " | ".join(tail[-4:]), "rc": rc}
    try:
        pts, tets = _read_tets(out)
    except Exception as exc:  # noqa: BLE001 - said as this part's failure
        return {**facts, "error": f"fTetWild's mesh could not be read ({exc})"}
    command = [Path(cmd[0]).name, *cmd[5:]]
    if threads == 1 and not facts["stopped"]:
        done.write_text(json.dumps({"key": key, "facts": facts, "command": command}))
    return {**facts, "xyz": pts, "tets": tets, "command": command}


def _run_key(d: Path, cmd: list[str]) -> str:
    """What decides a run's mesh: fTetWild's version, its settings (not the paths) and the bytes of its input
    surface and sizing mesh."""
    import hashlib

    h = hashlib.sha256()
    h.update(f"{VERSION}|{cmd[5:]}".replace(str(d), "").encode())
    for name in ("input.obj", "sizing.msh"):
        f = d / name
        if f.exists():
            h.update(name.encode())
            h.update(f.read_bytes())
    return h.hexdigest()


def _doing(progress: Progress) -> str:
    if progress.phase == "sizing":
        return f"refining its mesh to the sizing field (round {progress.sizing} of {SIZING_ROUNDS})"
    if progress.phase == "improving":
        return f"improving its elements (round {progress.round} of {progress.max_its})"
    return {"preparing": "preparing the CAD's surface", "tetrahedralizing": "building its first tetrahedra",
            "inserting": "inserting the CAD's surface into its tetrahedra",
            "finishing": "finishing its mesh"}.get(progress.phase, progress.phase)


def _minutes(seconds: float) -> str:
    m = int(round(float(seconds) / 60.0))
    return f"{m} minute{'s' if m != 1 else ''}" if m >= 1 else f"{int(seconds)} seconds"


def _hwm_kb(pid: int) -> int:
    """A running process's peak resident memory so far (kB: /proc's VmHWM); 0 where it cannot be read."""
    try:
        with open(f"/proc/{int(pid)}/status", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1])
    except (OSError, ValueError):
        return 0
    return 0


__all__ = ["BIN_PATH", "COMMIT", "VERSION", "binary",            "envelope_m",            "run_part", "tessellate"]
