"""Benchmark gmsh's 3D Delaunay (Mesh.Algorithm3D 1) against HXT (10) on real parts, per thread count.

THE SPEED TABLE IS MEASURED, NEVER TYPED IN (lead decision 6, 21 Dec). This script is what measured
src/meshpipeline/engineer/mesher_speed.json: every part is loaded the product's own way (engineer/gmsh_facts.load: an IGES
through cad/iges_read, faces sewn into solids, an assembly made conformal), meshed at one uniform size with the FEA
route's own settings (Mesh.Algorithm 6, Mesh.Optimize 1), by each 3D mesher at General.NumThreads 4 / 8 / 16 / 32 -
the stand-in for the 4 / 8 / 16 / 32 vCPU machines. Each run is its own process, pinned (taskset) to that many
logical CPUs as whole cores with both hyperthreads (a cloud vCPU is one hyperthread), bounded by a timeout.

Per run it records the wall seconds of the surface stage (1D + 2D) and of the 3D stage (fill + gmsh's optimiser), the
process CPU seconds, the linear tetrahedron count, minSICN and gamma (min and 1st percentile), and how many elements
miss each of the product's FEA limits (engines/fea_quality.LIMITS, measured on the linear tetrahedra).

    PYTHONPATH=src python devtools/mesher_speed_bench.py --out /tmp/bench_runs.jsonl            # run everything
    PYTHONPATH=src python devtools/mesher_speed_bench.py --table /tmp/bench_runs.jsonl \
        --write src/meshpipeline/engineer/mesher_speed.json                                          # fold into the table

The dirty IGES is made from a repo STEP (gmsh writes its faces as IGES trimmed surfaces, no solid): it reaches the
mesher the way an uploaded IGES does, read by the product's reader and sewn on load.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEOM = ROOT / "tests" / "fixtures" / "geometry"

#: (name, file, class, uniform size in mm): sizes chosen so each part gives about 0.1 M - 1 M linear tetrahedra
PARTS: list[tuple[str, str, str, float]] = [
    ("transition_rect_to_round", "transition_rect_to_round.step", "one_solid", 6.0),
    ("transition_iges", "@iges:transition_rect_to_round.step", "sewn_faces", 6.0),
    ("cht_enclosing_2region", "cht_enclosing_2region.step", "assembly", 0.4),
    ("coil_spring", "@fixture:coil_spring", "one_solid", 0.36),
    ("drilled_plates_12", "@fixture:drilled_plates:12", "assembly", 0.6),
    ("bent_tube_with_flanges", "@fixture:bent_tube_with_flanges", "one_solid", 0.63),
    # the same tube at a third the size: about 4 M tetrahedra, where threads have more work to share
    ("bent_tube_4m", "@fixture:bent_tube_with_flanges", "one_solid", 0.4),
]
#: the part classes, in words: what a part of each class is (engineer/mesher_speed.part_class returns the same keys)
CLASSES = {"one_solid": "one solid read from a STEP", "assembly": "two or more bodies meshed conformally",
           "sewn_faces": "a solid sewn from loose faces (an IGES of trimmed surfaces)"}
MESHERS = {"delaunay": 1, "hxt": 10}
THREADS = (4, 8, 16, 32)
#: physical cores per lane (vCPU = 2 x cores; CPU k and k+32 are hyperthread siblings on this box)
LANES = {32: range(0, 16), 16: range(16, 24), 8: range(24, 28), 4: range(28, 30)}


#: MACHINE BOOT TIMES ARE NOT MEASURED HERE (no cloud access from the bench): each is what the repo has RECORDED, with
#: where; a machine with no record is null - the product then shows no boot-dependent comparison for it
RECORDED_BOOT = {
    "worker": {"boot_s": 0, "source": "the warm worker: already running"},
    "c2d-standard-32": {"boot_s": 90, "source": "contracts/mesh_machine (RUN-10): a VM boots and pulls the image in "
                                                "about 90 s before the mesher starts, measured 26 Nov"},
    "n2-highmem-16": {"boot_s": None, "source": "no recorded boot"},
    "cloud_run_job": {"boot_s": None, "source": "no recorded start time of the Cloud Run mesh job"},
}


#: REAL BUILDS RECORDED BEFORE BUILDS LOGGED THEIR OWN SAMPLE (engineer/mesher_speed folds them like any build): the
#: count and seconds as the run's own record gives them, with where
RECORDED_BUILDS = [
    {"mesher": "delaunay", "threads": 2, "elements": 844_947, "mesh_seconds": 57 * 60,
     "source": "shared dev job e20d1a11 (exercise_ghtd.igs, repair off, 20 Dec): gmsh built 844,947 elements for about "
               "57 min on the 4-vCPU worker with the default Delaunay fill at the route's 2 threads (the whole build: "
               "its mesh stage alone was not logged)"},
]


def _cpus(threads: int) -> str:
    cores = list(LANES[threads])
    return ",".join(str(c) for c in cores + [c + 32 for c in cores])


def make_iges(step: Path, out: Path) -> Path:
    import gmsh
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.importShapes(str(step))
        gmsh.model.occ.synchronize()
        gmsh.write(str(out))
    finally:
        gmsh.finalize()
    return out


def _schedstat() -> dict[int, tuple[float, float]]:
    """{thread id: (seconds on a CPU, seconds waiting on a run queue)} for every thread of this process (Linux
    schedstat), {} where the kernel does not keep it."""
    out: dict[int, tuple[float, float]] = {}
    try:
        for task in Path("/proc/self/task").iterdir():
            try:
                run, wait, _n = (Path(task) / "schedstat").read_text().split()[:3]
                out[int(task.name)] = (int(run) / 1e9, int(wait) / 1e9)
            except (OSError, ValueError):
                continue
    except OSError:
        return {}
    return out


def _stage(before: dict[int, tuple[float, float]], after: dict[int, tuple[float, float]]) -> dict:
    """A stage's CPU and run-queue seconds from two schedstat readings: in total, the threads that ran, and the
    CRITICAL thread's - the one runnable longest (on a CPU or waiting for one), which sets the stage's wall."""
    cpu = wait = 0.0
    ran = 0
    crit = (0.0, 0.0)
    for tid, (r1, w1) in after.items():
        r0, w0 = before.get(tid, (0.0, 0.0))
        dr, dw = r1 - r0, w1 - w0
        if dr > 0.01:
            ran += 1
        cpu += dr
        wait += dw
        if dr + dw > sum(crit):
            crit = (dr, dw)
    return {"cpu": cpu, "wait": wait, "ran": ran, "crit_cpu": crit[0], "crit_wait": crit[1]}


def _uncontended(wall: float, st: dict) -> float:
    """THE STAGE'S TIME ON AN IDLE MACHINE, estimated: its wall less the time its critical thread (the one runnable
    longest) waited for a CPU - never less than that thread's own CPU seconds. One busy thread (Delaunay's fill): its
    wait comes off whole; n even threads (HXT): each one's share. The bench machine was shared (other jobs on it, load
    averages of 300+ on 64 CPUs, 21 Dec): the raw walls are kept beside this."""
    return max(st["crit_cpu"], wall - st["crit_wait"])


def one_run(cad: str, size: float, mesher: str, threads: int) -> dict:
    """One mesh, in this process: the numbers of the run (a dict)."""
    import gmsh
    import numpy as np

    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engines.fea_quality import LIMITS, element_measures

    t0 = time.monotonic()
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("General.NumThreads", threads)
    if os.environ.get("BENCH_SEPARATE"):
        # BODY BY BODY: an assembly whose bonded faces do not mesh conformally is meshed as separate solids (each
        # body's own surface and volume mesh): the same meshing work, without the fragment that breaks it
        from meshpipeline.cad.iges_read import gmsh_import_path
        gmsh.model.add("part")
        with gmsh_import_path(cad) as imported:
            gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
            gmsh.model.occ.importShapes(str(imported))
            gmsh.model.occ.synchronize()
        loaded = {"volumes": len(gmsh.model.getEntities(3)), "separate": True}
    else:
        loaded = GF.load(gmsh, cad, 1.0)
    t_load = time.monotonic() - t0
    gmsh.option.setNumber("Mesh.MeshSizeMax", size)
    gmsh.option.setNumber("Mesh.MeshSizeMin", size / 20)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", int(os.environ.get("BENCH_CURV", "12")))
    gmsh.option.setNumber("Mesh.Algorithm", 6)
    gmsh.option.setNumber("Mesh.Algorithm3D", MESHERS[mesher])
    gmsh.option.setNumber("Mesh.Optimize", 1)
    s1 = _schedstat()
    t1 = time.monotonic()
    gmsh.model.mesh.generate(2)
    t2 = time.monotonic()
    s2 = _schedstat()
    gmsh.model.mesh.generate(3)
    t3 = time.monotonic()
    s3 = _schedstat()
    st2, st3 = _stage(s1, s2), _stage(s2, s3)
    ru = resource.getrusage(resource.RUSAGE_SELF)
    tags, nodes = gmsh.model.mesh.getElementsByType(4)
    n = len(tags)
    out: dict = {"volumes": loaded.get("volumes"), "solid_from_faces": loaded.get("solid_from_faces", 0),
                 "load_s": round(t_load, 2), "surface_s": round(t2 - t1, 2), "volume_s": round(t3 - t2, 2),
                 "mesh_s": round(t3 - t1, 2), "cpu_s": round(ru.ru_utime + ru.ru_stime, 1), "elements": n,
                 "triangles": int(sum(len(t) for t in gmsh.model.mesh.getElements(2)[1])),
                 "max_rss_mb": round(ru.ru_maxrss / 1024),
                 "surface_cpu_s": round(st2["cpu"], 1), "surface_wait_s": round(st2["wait"], 1),
                 "surface_threads_ran": st2["ran"], "volume_cpu_s": round(st3["cpu"], 1),
                 "volume_wait_s": round(st3["wait"], 1), "volume_threads_ran": st3["ran"],
                 "volume_critical_cpu_s": round(st3["crit_cpu"], 1), "volume_critical_wait_s": round(st3["crit_wait"], 1)}
    if s1:
        out["surface_idle_s"] = round(_uncontended(t2 - t1, st2), 2)
        out["volume_idle_s"] = round(_uncontended(t3 - t2, st3), 2)
        out["mesh_idle_s"] = round(out["surface_idle_s"] + out["volume_idle_s"], 2)
    if n:
        sicn = np.asarray(gmsh.model.mesh.getElementQualities(list(tags), "minSICN"))
        gamma = np.asarray(gmsh.model.mesh.getElementQualities(list(tags), "gamma"))
        out.update(sicn_min=round(float(sicn.min()), 4), sicn_p1=round(float(np.percentile(sicn, 1)), 4),
                   gamma_min=round(float(gamma.min()), 4), gamma_p1=round(float(np.percentile(gamma, 1)), 4))
        ntags, xyz, _ = gmsh.model.mesh.getNodes()
        index = np.full(int(ntags.max()) + 1, -1, dtype=np.int64)
        index[ntags.astype(np.int64)] = np.arange(len(ntags))
        X = xyz.reshape(-1, 3)[index[np.asarray(nodes, dtype=np.int64).reshape(-1, 4)]]
        m = element_measures(X)
        by_key = {"fea_min_scaled_jacobian": m["scaled_jacobian"], "fea_max_jacobian_ratio": m["jac_ratio"],
                  "fea_max_aspect_ratio": m["aspect"], "fea_min_dihedral_deg": m["min_dihedral"],
                  "fea_max_dihedral_deg": m["max_dihedral"]}
        below = {}
        for key, _label, op, limit, _src in LIMITS:
            v = by_key[key]
            below[key] = int(np.count_nonzero(v < limit) if op == ">=" else np.count_nonzero(v > limit))
        out["below_limits"] = below
        out["elements_off_limits"] = int(sum(below.values()))
        out["scaled_jacobian_min"] = round(float(m["scaled_jacobian"].min()), 4)
    gmsh.finalize()
    out["total_s"] = round(time.monotonic() - t0, 2)
    return out


def _child(args: argparse.Namespace) -> int:
    try:
        res = one_run(args.cad, args.size, args.mesher, args.threads)
    except Exception as exc:  # noqa: BLE001 - a failed mesh is a row too
        res = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    print("RESULT " + json.dumps(res), flush=True)
    return 0


def _resolve(spec: str, work: Path) -> str:
    if spec.startswith("@fixture:"):
        # one of the repo's generated test parts (tests/fea_fixtures.py), written as STEP once
        name, _, arg = spec[len("@fixture:"):].partition(":")
        out = work / f"{name}{arg}.step"
        if not out.exists():
            sys.path.insert(0, str(ROOT))
            from tests import fea_fixtures as FX
            FX.write_step(getattr(FX, name)(*([int(arg)] if arg else [])), out)
        return str(out)
    if spec.startswith("@iges:"):
        step = GEOM / spec[len("@iges:"):]
        out = work / (step.stem + ".igs")
        if not out.exists():
            make_iges(step, out)
        return str(out)
    return str(GEOM / spec)       # (an absolute path, from --add, is itself)


def run_all(out_path: Path, repeats: int, timeout: int, parts: list[str] | None) -> None:
    """Every part x mesher x thread count, `repeats` times; four lanes (one per thread count) run side by side, each
    pinned to its own cores, each lane's runs one after another."""
    import threading
    work = out_path.parent / "bench_parts"
    work.mkdir(parents=True, exist_ok=True)
    # every part file made here, in the main thread, before the lanes start (gmsh's initialise sets signal handlers,
    # which only the main thread may; and four lanes must not write one file at once)
    cads = {spec: _resolve(spec, work) for _name, spec, _cls, _size in PARTS}
    jobs: dict[int, list] = {t: [] for t in THREADS}
    for _r in range(repeats):
        for name, spec, cls, size in PARTS:
            if parts and name not in parts:
                continue
            for mesher in MESHERS:
                for t in THREADS:
                    jobs[t].append((name, spec, cls, size, mesher))
    lock = threading.Lock()

    def lane(t: int) -> None:
        for name, spec, cls, size, mesher in jobs[t]:
            cad = cads[spec]
            cmd = ["taskset", "-c", _cpus(t), sys.executable, __file__, "--child", "--cad", cad, "--size", str(size),
                   "--mesher", mesher, "--threads", str(t)]
            load0 = os.getloadavg()[0]
            t0 = time.monotonic()
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                                   env={**os.environ, "PYTHONPATH": str(ROOT / "src")}, check=False)
                line = next((ln for ln in p.stdout.splitlines() if ln.startswith("RESULT ")), "")
                res = json.loads(line[7:]) if line else {"error": (p.stderr or "no result")[-300:]}
            except subprocess.TimeoutExpired:
                res = {"error": f"timeout {timeout} s"}
            row = {"part": name, "class": cls, "size_mm": size, "mesher": mesher, "threads": t,
                   "wall_s": round(time.monotonic() - t0, 1), "load_avg_at_start": round(load0, 1), **res}
            with lock, out_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row) + "\n")
            print(json.dumps(row), flush=True)

    threads = [threading.Thread(target=lane, args=(t,)) for t in THREADS]
    for th in threads:
        th.start()
    for th in threads:
        th.join()


def _secs(r: dict) -> float:
    """A run's mesh seconds as the table reads them: the idle-machine estimate where measured, else the raw wall."""
    return float(r.get("mesh_idle_s") or r["mesh_s"])


def fold(rows: list[dict]) -> dict:
    """The runs folded into the speed table the product reads (meshpipeline/engineer/mesher_speed.json): per mesher x
    thread count, the median elements per second of the 3D stage and of the whole mesh (surface + volume), over the
    parts; each part's own row besides (the fastest repeat: contention only ever slows a run down)."""
    ok = [r for r in rows if not r.get("error") and r.get("elements")]
    best: dict[tuple, dict] = {}
    for r in ok:
        k = (r["part"], r["mesher"], r["threads"])
        if k not in best or _secs(r) < _secs(best[k]):
            best[k] = r
    table: dict[str, dict[str, dict]] = {}
    for mesher in MESHERS:
        for t in THREADS:
            rs = [r for (p, m, th), r in best.items() if m == mesher and th == t]
            if not rs:
                continue
            table.setdefault(mesher, {})[str(t)] = {
                "volume_elements_per_s": round(statistics.median(
                    r["elements"] / max(float(r.get("volume_idle_s") or r["volume_s"]), 1e-3) for r in rs)),
                "mesh_elements_per_s": round(statistics.median(r["elements"] / max(_secs(r), 1e-3) for r in rs)),
                "mesh_elements_per_s_raw_wall": round(statistics.median(r["elements"] / max(r["mesh_s"], 1e-3)
                                                                        for r in rs)),
                "parts": len(rs), "builds": 0}
    quality = {}
    keys = ("elements", "sicn_min", "sicn_p1", "gamma_min", "gamma_p1", "scaled_jacobian_min", "elements_off_limits")
    for name, _spec, cls, _size in PARTS:
        # QUALITY PER PART, from its runs at the fewest threads (the mesh does not depend on them for Delaunay; HXT's
        # can, a little); a mesher that failed on a part another meshed is a row with no elements
        tried = [r for r in rows if r.get("part") == name and r.get("threads") == min(THREADS)]
        if not tried:
            continue
        d = {m: best.get((name, m, min(THREADS))) for m in MESHERS}
        quality[name] = {"part": name, "class": cls,
                         **{m: ({k: d[m].get(k) for k in keys} if d[m] else {"elements": None, "error": next(
                             (str(r.get("error")) for r in tried if r.get("mesher") == m and r.get("error")), "no run")})
                            for m in MESHERS}}
    runs = [{k: r.get(k) for k in ("part", "class", "size_mm", "mesher", "threads", "elements", "surface_s", "volume_s",
                                   "mesh_s", "surface_idle_s", "volume_idle_s", "mesh_idle_s", "surface_cpu_s",
                                   "surface_wait_s", "volume_cpu_s", "volume_wait_s", "volume_threads_ran", "cpu_s",
                                   "sicn_min", "sicn_p1", "gamma_min", "gamma_p1", "elements_off_limits",
                                   "load_avg_at_start")} for r in sorted(best.values(), key=lambda
                                   r: (r["part"], r["mesher"], r["threads"]))]
    return {"version": 1, "source": "devtools/mesher_speed_bench.py", "measured_on": {
        "machine": f"{platform.processor() or 'x86_64'}; {os.cpu_count()} logical CPUs", "gmsh": _gmsh_version(),
        "threads_are": "General.NumThreads, each run pinned to that many logical CPUs (whole cores)"},
        "speed": table, "quality": quality, "runs": runs, "boot": RECORDED_BOOT,
        "recorded_builds": RECORDED_BUILDS}


def markdown(doc: dict) -> str:
    """The folded table as the markdown the benchmark's write-up carries: per run and per cell."""
    m = doc.get("measured_on") or {}
    out = [f"Machine: {m.get('machine')}; gmsh {m.get('gmsh')}; threads: {m.get('threads_are')}.", "",
           "| part | class | mesher | vCPU | elements | surface s (idle est.) | volume s (idle est.) | mesh s raw wall | "
           "volume CPU s | minSICN min / p1 | gamma min / p1 | off FEA limits | load avg |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in doc.get("runs") or []:
        out.append(f"| {r['part']} | {r['class']} | {r['mesher']} | {r['threads']} | {r['elements']:,} | "
                   f"{r.get('surface_idle_s')} | {r.get('volume_idle_s')} | {r.get('mesh_s')} | {r.get('volume_cpu_s')} | "
                   f"{r.get('sicn_min')} / {r.get('sicn_p1')} | {r.get('gamma_min')} / {r.get('gamma_p1')} | "
                   f"{r.get('elements_off_limits')} | {r.get('load_avg_at_start')} |")
    out += ["", "| mesher | vCPU | mesh elements/s (idle est., median over parts) | volume elements/s | "
                "mesh elements/s raw wall | parts |", "|---|---|---|---|---|---|"]
    for mesher, cells in (doc.get("speed") or {}).items():
        for t, c in cells.items():
            out.append(f"| {mesher} | {t} | {c['mesh_elements_per_s']:,} | {c['volume_elements_per_s']:,} | "
                       f"{c.get('mesh_elements_per_s_raw_wall', 0):,} | {c['parts']} |")
    out += ["", "| part | class | Delaunay elements / off limits / p1 minSICN | HXT elements / off limits / p1 minSICN |",
            "|---|---|---|---|"]
    for q in (doc.get("quality") or {}).values():
        d, h = q.get("delaunay") or {}, q.get("hxt") or {}
        cell = lambda x: (f"{x['elements']:,} / {x.get('elements_off_limits')} / {x.get('sicn_p1')}"  # noqa: E731
                          if x.get("elements") else f"failed: {x.get('error', '')[:80]}")
        out.append(f"| {q['part']} | {q['class']} | {cell(d)} | {cell(h)} |")
    return "\n".join(out) + "\n"


def _gmsh_version() -> str:
    try:
        import gmsh
        return str(gmsh.__version__)
    except Exception:  # noqa: BLE001
        return "?"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--child", action="store_true")
    ap.add_argument("--cad")
    ap.add_argument("--size", type=float)
    ap.add_argument("--mesher")
    ap.add_argument("--threads", type=int)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--parts", nargs="*")
    ap.add_argument("--add", nargs="*", default=[], metavar="NAME=PATH:SIZE_MM:CLASS",
                    help="another part to bench besides PARTS (e.g. a customer IGES: areen=/x/a.igs:4:sewn_faces)")
    ap.add_argument("--table", type=Path, nargs="*")
    ap.add_argument("--write", type=Path)
    ap.add_argument("--markdown", type=Path)
    args = ap.parse_args()
    if args.child:
        return _child(args)
    if args.table:
        rows = [json.loads(ln) for p in args.table for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        doc = fold(rows)
        text = json.dumps(doc, indent=1) + "\n"
        if args.write:
            args.write.write_text(text, encoding="utf-8")
        if args.markdown:
            args.markdown.write_text(markdown(doc), encoding="utf-8")
        print(text)
        return 0
    for spec in args.add:
        name, _, rest = spec.partition("=")
        path, size, cls = rest.rsplit(":", 2)
        PARTS.append((name, str(Path(path).resolve()), cls, float(size)))
    run_all(args.out, args.repeats, args.timeout, args.parts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
