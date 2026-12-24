# Responsibility: Run independent pieces of the mid-surface extraction (one wall pair, one body) on several CPU cores at
# once - forked children, each handed a share of the pieces - and hand back exactly what one process would have made.
# Boundaries: no geometry decision of its own; a piece's work is the caller's function, run as it is. OpenCASCADE shapes
# come back through binary BRep files (every number exact). A child that dies or fails a piece is never the run's end:
# its pieces are made again here, one by one, as before (and said in the log).
# Collaborates with: cad/midsurface.py (the pairs' readings, the mid-faces, the bodies' joins).
"""FORK MAP: the same answers, on several cores.

`fork_map(fn, items)` returns `[fn(x) for x in items]`. Where the system can fork and the pieces are worth it, the items
are shared out (item i to child i mod W) among W forked children, W set by the cores and the memory free (`workers`);
each child writes its answers to a file - plain values pickled, OpenCASCADE shapes as one binary BRep compound - and the
parent reads them back in item order. A forked child sees the parent's memory as it was (copy on write), so `fn` may
read anything the parent built. It must not rely on changing it: a child's changes stay in the child.

THE MACHINE AS A CONTAINER SEES IT (`limits`): the CPUs and memory come from the process's cgroup (v2 cpu.max /
memory.max less memory.current; v1 the cfs quota / limit_in_bytes less usage_in_bytes) and its CPU affinity, never from
/proc/meminfo or the cpu count alone - inside a container those can be the host's. Where no limit can be read and none
is stated (HEXERA_SHELL_MEMORY_MB), no pool is made. A child killed from outside turns the pool off for the rest of the process.

SHELL-61: OpenCASCADE's thread pool is held to its calling thread while the extraction runs, so a fork copies no
worker thread's locks; numpy's BLAS pools run on one thread in the extraction's process (child_environment).
"""
from __future__ import annotations

import contextlib
import logging
import os
import pickle
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from meshpipeline.settings.env import optional_env

logger = logging.getLogger(__name__)

#: the most children at once. Measured (Dec 2026, 19 parts at 1-32 workers, same answer at every count): the time
#: stops falling at 8-16 children; 32 helps only 20-body assemblies a little (51 -> 48 s)
MAX_WORKERS = 16        # (engines/mesher_cores.CORES["sheet"], held equal by a test: cad reads no engine)
#: the least memory each child is planned to need on top of the parent's, MB. A child is planned at the PARENT'S OWN
#: SIZE when that is more: it is forked from a parent holding the whole model, and the copy-on-write pages it touches
#: become its own. Measured on satbox.step (6 plates; the whole process tree's PSS, sampled every 0.1 s): parent 0.3 GB;
#: tree peak 0.41 / 0.46 / 0.51 / 0.53 GB at 1 / 2 / 4 / 8 workers - about 20 MB more per child. The largest child seen
#: on the benchmark (a 4,000-face plate, parent 1.2 GB) reached 1.24 GB resident - its parent's size
WORKER_MB = 400.0
#: memory kept free for the parent's own growth (under 0.1 GB over its size on satbox) and the machine, MB
KEEP_FREE_MB = 2048.0
#: fewer pieces than this are made here (a fork and its files cost more than a few pieces)
MIN_ITEMS = 24
# HEXERA_SHELL_WORKERS sets the children (0 or 1: none, everything here, as before).
# HEXERA_SHELL_MEMORY_MB states the memory this run may use, MB - for a machine whose own files cannot say it
# (a sandbox with no readable cgroup). The children are planned in it, less what this process already holds
#: the children when no limit can be read (no cgroup file, no HEXERA_SHELL_MEMORY_MB): none - every piece made here, as this route
#: did before the pool. A container's /proc/meminfo and cpu count can be the HOST's, so they alone never size a pool
UNKNOWN_LIMIT_WORKERS = 1
#: where the cgroup files are
CGROUP_ROOT = "/sys/fs/cgroup"
#: a cgroup v1 "no limit" reads as a number near 2**63
_V1_NO_LIMIT = 1 << 60
#: set when a child was killed from outside (SIGKILL: the memory killer, most likely): from then on this process makes
#: its pieces here - a second attempt never forks again
_POOL_OFF = {"off": False}
#: how many workers run at once where this process is one of them (1: it is none)
_BESIDE = [1]


class _Shape:
    """A placeholder for the n-th shape of a child's answers."""

    __slots__ = ("n",)

    def __init__(self, n: int) -> None:
        self.n = n


def _available_mb() -> float:
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    return float(line.split()[1]) / 1024.0
    except OSError:
        pass
    return 0.0


def _read(path: str) -> str | None:
    try:
        with open(path) as fh:
            return fh.read().strip()
    except OSError:
        return None


def _cgroup_dirs(controller: str) -> list[str]:
    """This process's cgroup folders for `controller` (v2: the unified tree, controller ""), its own first, then each
    parent up to the root - the folders that exist. [] when /proc/self/cgroup cannot be read."""
    text = _read("/proc/self/cgroup")
    if text is None:
        return []
    dirs: list[str] = []
    for line in text.splitlines():
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        hid, ctrls, path = parts
        if controller == "" and not (hid == "0" and ctrls == ""):
            continue
        if controller and controller not in ctrls.split(","):
            continue
        base = CGROUP_ROOT if controller == "" else os.path.join(CGROUP_ROOT, ctrls)
        if controller and not os.path.isdir(base):
            base = os.path.join(CGROUP_ROOT, controller)
        rel = path.strip("/")
        while True:
            d = os.path.join(base, rel) if rel else base
            if os.path.isdir(d) and d not in dirs:
                dirs.append(d)
            if not rel:
                break
            rel = os.path.dirname(rel)
    return dirs


def _cgroup_memory_mb() -> float | None:
    """The memory this process's cgroups still allow, MB (limit less use, the tightest level); inf when the cgroup is
    readable and sets no limit; None when no cgroup memory file can be read (unknown)."""
    free, known = float("inf"), False
    for d in _cgroup_dirs(""):                                           # v2
        cap, used = _read(os.path.join(d, "memory.max")), _read(os.path.join(d, "memory.current"))
        if cap is None and used is None:
            continue
        known = True
        if cap and cap != "max" and used is not None:
            try:
                free = min(free, (float(cap) - float(used)) / 2**20)
            except ValueError:
                pass
    for d in _cgroup_dirs("memory"):                                     # v1
        cap, used = _read(os.path.join(d, "memory.limit_in_bytes")), _read(os.path.join(d, "memory.usage_in_bytes"))
        if cap is None:
            continue
        known = True
        try:
            if float(cap) < _V1_NO_LIMIT and used is not None:
                free = min(free, (float(cap) - float(used)) / 2**20)
        except ValueError:
            pass
    return max(0.0, free) if known else None


def _cgroup_cpus() -> float | None:
    """The CPUs this process's cgroups allow (quota / period, the tightest level); inf when readable with no quota;
    None when no cgroup CPU file can be read."""
    cpus, known = float("inf"), False
    for d in _cgroup_dirs(""):                                           # v2: "max 100000" or "200000 100000"
        text = _read(os.path.join(d, "cpu.max"))
        if text is None:
            continue
        known = True
        q = text.split()
        if len(q) == 2 and q[0] != "max":
            try:
                cpus = min(cpus, float(q[0]) / float(q[1]))
            except (ValueError, ZeroDivisionError):
                pass
    for d in _cgroup_dirs("cpu"):                                        # v1
        quota, period = _read(os.path.join(d, "cpu.cfs_quota_us")), _read(os.path.join(d, "cpu.cfs_period_us"))
        if quota is None:
            continue
        known = True
        try:
            if float(quota) > 0 and period:
                cpus = min(cpus, float(quota) / float(period))
        except (ValueError, ZeroDivisionError):
            pass
    return cpus if known else None


def _own_mb() -> float:
    """This process's resident memory, MB."""
    for line in (_read("/proc/self/status") or "").splitlines():
        if line.startswith("VmRSS:"):
            return float(line.split()[1]) / 1024.0
    return 0.0


def _cores() -> int:
    try:
        n = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        n = os.cpu_count() or 1
    return max(1, n)


def limits() -> dict:
    """What this machine lets the pool use, read as a container sees it: `cpus` (the CPUs this process may run on, cut
    to the cgroup's quota), `free_mb` (MemAvailable, cut to the cgroup's limit less its use and to HEXERA_SHELL_MEMORY_MB less this
    process), and `known` - False when neither a cgroup file nor HEXERA_SHELL_MEMORY_MB says a limit (a sandbox: /proc/meminfo and
    the cpu count may be the host's)."""
    cpus: float = float(_cores())
    quota = _cgroup_cpus()
    if quota is not None:
        cpus = min(cpus, max(1.0, quota))
    free = _available_mb() or float("inf")
    cg = _cgroup_memory_mb()
    if cg is not None:
        free = min(free, cg)
    env = optional_env("HEXERA_SHELL_MEMORY_MB", "").strip()
    stated = None
    if env:
        try:
            stated = float(env)
        except ValueError:
            stated = None
    if stated is not None and stated > 0:
        free = min(free, max(0.0, stated - _own_mb()))
    return {"cpus": max(1, int(cpus)), "free_mb": free,
            "known": cg is not None or quota is not None or (stated is not None and stated > 0)}


def pool_off() -> bool:
    """True once a child of this process was killed from outside: the pieces are made here from then on."""
    return _POOL_OFF["off"]


def workers(n_items: int, min_items: int = MIN_ITEMS, worker_mb: float = WORKER_MB) -> int:
    """How many children to share `n_items` pieces among: the CPUs and the memory this process may use as a container
    sees them (`limits`: each child planned at `worker_mb` or this process's own size, the larger; KEEP_FREE_MB kept),
    MAX_WORKERS and the pieces themselves; HEXERA_SHELL_WORKERS overrides the CPUs and MAX_WORKERS, never the memory. No limit readable (no cgroup, no HEXERA_SHELL_MEMORY_MB): UNKNOWN_LIMIT_
    WORKERS unless HEXERA_SHELL_WORKERS says. After a child was killed (pool_off): 1. 1: no child."""
    import multiprocessing as mp

    if n_items < max(2, min_items) or "fork" not in mp.get_all_start_methods() or pool_off():
        return 1
    lim = limits()
    env = optional_env("HEXERA_SHELL_WORKERS", "").strip()
    if env:
        try:
            want = int(env)
        except ValueError:
            want = 0
        if want <= 1:
            return 1
    elif not lim["known"]:
        want = min(UNKNOWN_LIMIT_WORKERS, lim["cpus"])
    else:
        want = min(MAX_WORKERS, lim["cpus"])
    free = lim["free_mb"]
    plan = max(worker_mb, _own_mb(), 1.0)          # a child may come to hold what its parent holds
    by_memory = MAX_WORKERS if free == float("inf") else int(max(0.0, free - KEEP_FREE_MB) // plan)
    return max(1, min(want, by_memory, n_items))


def threads() -> int:
    """The cores this process may run one piece of its own work on: those the workers are planned on (HEXERA_SHELL_WORKERS,
    else MAX_WORKERS and the CPUs a container sees), shared with the workers beside it. Threads hold one memory, so it
    sets no limit here."""
    env = optional_env("HEXERA_SHELL_WORKERS", "").strip()
    if env:
        want = int(env) if env.isdigit() else 1
    else:
        lim = limits()
        want = min(MAX_WORKERS if lim["known"] else UNKNOWN_LIMIT_WORKERS, lim["cpus"])
    return max(1, want // _BESIDE[0])


def _pack(value: Any, shapes: list) -> Any:
    # (a shape in hand means the library is loaded: plain answers never load it in every worker)
    cad = sys.modules.get("OCP.TopoDS")
    if cad is not None and isinstance(value, cad.TopoDS_Shape):
        shapes.append(value)
        return _Shape(len(shapes) - 1)
    if isinstance(value, list):
        return [_pack(v, shapes) for v in value]
    if isinstance(value, tuple):
        return tuple(_pack(v, shapes) for v in value)
    if isinstance(value, dict):
        return {k: _pack(v, shapes) for k, v in value.items()}
    return value


def _unpack(value: Any, shapes: list) -> Any:
    if isinstance(value, _Shape):
        return shapes[value.n]
    if isinstance(value, list):
        return [_unpack(v, shapes) for v in value]
    if isinstance(value, tuple):
        return tuple(_unpack(v, shapes) for v in value)
    if isinstance(value, dict):
        return {k: _unpack(v, shapes) for k, v in value.items()}
    return value


def _write_shapes(shapes: list, path: str) -> None:
    from OCP.BinTools import BinTools
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    comp = TopoDS_Compound()
    b = BRep_Builder()
    b.MakeCompound(comp)
    for s in shapes:
        b.Add(comp, s)
    BinTools.Write_s(comp, path)


def _read_shapes(path: str) -> list:
    from OCP.BinTools import BinTools
    from OCP.TopoDS import TopoDS_Iterator, TopoDS_Shape

    comp = TopoDS_Shape()
    if not BinTools.Read_s(comp, path):
        raise ValueError("a child's shapes could not be read back")
    from OCP.TopAbs import TopAbs_ShapeEnum as K
    from OCP.TopoDS import TopoDS

    cast = {K.TopAbs_FACE: TopoDS.Face_s, K.TopAbs_EDGE: TopoDS.Edge_s, K.TopAbs_VERTEX: TopoDS.Vertex_s,
            K.TopAbs_WIRE: TopoDS.Wire_s, K.TopAbs_SHELL: TopoDS.Shell_s, K.TopAbs_SOLID: TopoDS.Solid_s,
            K.TopAbs_COMPOUND: TopoDS.Compound_s, K.TopAbs_COMPSOLID: TopoDS.CompSolid_s}
    out = []
    it = TopoDS_Iterator(comp, True, True)
    while it.More():
        s = it.Value()
        out.append(cast[s.ShapeType()](s))      # each as the type it was written as (a face as a face)
        it.Next()
    return out


def _handed_back(v: Any, path: str) -> Any:
    # a piece made here, handed back exactly as a child hands it back: its shapes through one binary BRep file. Reading
    # a shape back renormalises its directions (the last bit of a few numbers moves), so without this a piece made
    # here and one made in a child would differ in their last bits - and the answer with the cores and the memory free
    shapes: list = []
    packed = _pack(v, shapes)
    if not shapes:
        return v
    _write_shapes(shapes, path)
    return _unpack(packed, _read_shapes(path))


#: the file an extraction's processes touch when they have moved (cad/midsurface._Quiet reads it): named to a new process
#: in its arguments, inherited by every process forked from it
BEAT: list[str | None] = [None]

#: a piece, or a whole extraction, that gave no sign of life stands still once it has been quiet for STILL_S seconds and
#: STILL_TIMES the longest quiet stretch this work came back from, MOST_STILL_S at the most: the caller's own watch
#: (engineer/routes/base.STALL_S) ends everything after it and names no place, so this one must always come first
STILL_S, STILL_TIMES, MOST_STILL_S = 300.0, 3.0, 900.0
#: a quiet piece that uses no processor time and no new memory either waits for something that never comes: it is given
#: this share of the least wait, however slow the work was before, as the caller's watch ends such a build at that wait
#: whole (sandbox/liveness.STILL_S)
ASLEEP = 0.8


def still_limit(longest_s: float, least_s: float | None = None) -> float:
    """How long a quiet stretch may be before the work counts as standing still."""
    least = STILL_S if least_s is None else float(least_s)
    return max(least, min(STILL_TIMES * longest_s, MOST_STILL_S))


class Stuck(RuntimeError):
    """A piece of work that stood still for `seconds`."""

    def __init__(self, seconds: float, words: str = ""):
        super().__init__(words or f"it stood still for {seconds:.0f} s")
        self.seconds = float(seconds)

    def __reduce__(self):
        return type(self), (self.seconds, str(self))


class _Life:
    """What one worker is on, read by its parent: the piece (-1: none), when it last moved, and the longest quiet stretch any
    worker came back from (shared by all)."""

    def __init__(self, ctx, longest) -> None:
        self.on, self.since, self.longest = ctx.Value("l", -1, lock=False), ctx.Value("d", 0.0, lock=False), longest

    def moved(self) -> None:
        now = time.monotonic()
        self.longest.value = max(self.longest.value, now - self.since.value)
        self.since.value = now

    def quiet(self) -> float:
        return time.monotonic() - self.since.value if self.on.value >= 0 else 0.0


#: this process's own life, when it is a worker that is watched; a process it starts moves it too
_LIFE: list[_Life | None] = [None]


def beat() -> None:
    """Something moved: a piece of work made, a stage reached. Nothing where nobody watches."""
    if _LIFE[0] is not None:
        _LIFE[0].moved()
    path = BEAT[0]
    if path:
        try:
            with open(path, "a"):
                os.utime(path)
        except OSError:
            pass


def _here(fn: Callable, items: list, idx: list[int], out: list, tmp: str, failed: list | None = None) -> None:
    for i in idx:
        try:
            out[i] = _handed_back(fn(items[i]), os.path.join(tmp, f"here_{i}.brep"))
            beat()
        except Exception as exc:
            if failed is None:
                raise
            failed.append((items[i], exc))


#: what a failed piece's place holds in what fork_map returns
_FAILED = FAILED = object()
#: what fork_map gives for a piece its deadline passed before (the piece is not made here: there is no time left)
LATE = object()


def _child(fn: Callable, items: list, nxt, base: str, life: _Life | None = None) -> None:
    # takes the next piece not yet taken (a long piece holds up no other) and writes each answer as it is made
    _LIFE[0] = life
    while True:
        with nxt.get_lock():
            i = nxt.value
            nxt.value += 1
        if i >= len(items):
            return
        if life is not None:
            life.since.value, life.on.value = time.monotonic(), i
        try:
            ok, v = True, fn(items[i])
        except Stuck as exc:                    # (it stood still by its own watch: not made again anywhere)
            ok, v = False, exc
        except Exception as exc:  # noqa: BLE001 - made again in the parent, as before
            ok, v = False, f"{type(exc).__name__}: {exc}"
        shapes: list = []
        packed = _pack(v, shapes) if ok else v
        if shapes:
            _write_shapes(shapes, f"{base}_{i}.brep")
        with open(f"{base}_{i}.part", "wb") as fh:
            pickle.dump((ok, packed), fh, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(f"{base}_{i}.part", f"{base}_{i}.pkl")
        beat()
        if life is not None:
            life.on.value = -1


def _watched(running: list[tuple], begin: Callable, left: Callable[[], bool], still_s: float, deadline: float | None) -> dict[int, float]:
    """The workers watched until each has ended: {piece: how long it stood still} of those stopped for it. A worker is
    stopped only once no other one moves (what they can still make is made first), and another takes its place while pieces
    are left. Past the `deadline` it returns with workers still running."""
    from meshpipeline.sandbox.liveness import Stillness

    stuck: dict[int, float] = {}
    sleeps: dict[int, Any] = {}
    while running and (deadline is None or time.monotonic() < deadline):
        time.sleep(0.02)
        for w in [w for w in running if not w[0].is_alive()]:
            w[0].join()
            running.remove(w)
        limit = still_limit(running[0][1].longest.value, still_s) if running else 0.0
        idle = {w[0].pid for w in running if sleeps.setdefault(w[0].pid, Stillness(ASLEEP * still_s)).over(w[0].pid)}
        slow = [w for w in running if w[1].quiet() > (ASLEEP * still_s if w[0].pid in idle else limit)]
        if slow and len(slow) == len(running):
            for p, life in slow:
                stuck[int(life.on.value)] = life.quiet()
                _stop(p)
            running[:] = [begin() for _ in slow] if left() else []
    return stuck


def _stop(p) -> None:
    # the worker and every process it started (a general join's own child): one process group
    import signal

    try:
        os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        p.kill()
    p.join(5)


@contextlib.contextmanager
def beside(fn: Callable[[], Any], what: str) -> Iterator[None]:
    """`fn` in a forked child while the caller goes on with work of its own: it finds the parent's memory as it is now, writes what
    it makes itself, and ends with the caller's work. One that fails, or a system that cannot fork, is a line in the log: the
    caller's work is never held up by it."""
    import multiprocessing as mp

    if "fork" not in mp.get_all_start_methods() or pool_off():
        logger.info("the %s are not made beside: no fork here", what)
        yield
        return

    # (SHELL-61: OpenCASCADE's worker threads do not come along in a fork, and one that waits for them waits for ever: there are
    # none while it forks, and each side has its own after)
    pool = sys.modules["OCP"].OSD.OSD_ThreadPool.DefaultPool_s() if "OCP" in sys.modules else None
    threads = pool.NbThreads() if pool is not None else 0

    def own_threads() -> None:
        if pool is not None and threads > 1:
            pool.Init(threads)

    def run(room: str) -> None:
        os.setpgid(0, 0)
        tempfile.tempdir = os.environ["TMPDIR"] = room          # (stopped half way, it leaves nothing)
        try:
            own_threads()
            fn()
        except BaseException:
            logger.warning("the %s were not made", what, exc_info=True)
        finally:
            os._exit(0)
    with tempfile.TemporaryDirectory(prefix="beside_", ignore_cleanup_errors=True) as room:
        p = mp.get_context("fork").Process(target=run, args=(room,), daemon=False)
        if pool is not None and threads > 1:
            pool.Init(1)
        p.start()
        own_threads()
        try:
            yield
        finally:
            _stop(p)


#: how long `shared` works alone before it starts others: about what it costs to start them and to read back what they made
#: (0.1 to 0.4 s from a program that holds a big model)
ALONE_S = 0.5


def shared(fn: Callable[[Any], Any], items: Iterable, what: str = "pieces", many: int = 1) -> list:
    """[fn(x) for x in items], plain values: the first ones made here, and what is not made after ALONE_S shared among as many
    workers as this machine has room for (`workers`), `many` at a time. What a worker could not make, or stood still on, is made
    here."""
    items = list(items)
    out: list = []
    began = time.monotonic()
    while len(out) < len(items) and time.monotonic() - began < ALONE_S:
        out.append(fn(items[len(out)]))
    rest = [items[at:at + many] for at in range(len(out), len(items), many)]
    late: list = []
    got = fork_map(lambda xs: [fn(x) for x in xs], rest, what=what, min_items=2, failed=late, still_s=STILL_S) if len(rest) > 1 else [FAILED] * len(rest)
    for xs, made in zip(rest, got, strict=True):
        out += [fn(x) for x in xs] if made is FAILED else made
    return out


def fork_map(fn: Callable[[Any], Any], items: list, *, n_workers: int | None = None, what: str = "pieces",
             min_items: int = MIN_ITEMS, worker_mb: float = WORKER_MB, deadline: float | None = None,
             failed: list | None = None, still_s: float | None = None) -> list:
    """[fn(x) for x in items], the items shared among forked children (see the module). `n_workers`: the children
    (default `workers`); 1 makes everything here, as before (each piece's shapes as they were made), and so do
    fewer pieces than `min_items` (on every machine alike). Pieces made here for the machine's sake (one core, little
    memory free, a child that failed) are handed back through the same files as a child's, so the answer never
    depends on the cores or the memory free. `deadline` (time.monotonic()): the pieces still unmade then are given as
    LATE - the pieces made by then are kept - and the workers are stopped; with a deadline the pieces are made in at
    least one child (so it can be stopped) wherever the system can fork. `failed`: a piece that cannot be made is put
    there as (item, why) and the rest are still made; without it the first one's error is raised. `still_s`: a piece in a
    worker that gives no sign of life (beat) for that long (still_limit) is stopped alone, never made again, and is a
    failed one, why Stuck: every other piece is kept."""
    import multiprocessing as mp

    items = list(items)
    w = workers(len(items), min_items, worker_mb) if n_workers is None else max(1, min(int(n_workers), len(items)))
    if pool_off():
        w = 1                                       # a child was killed here before: no pool again
    forkable = "fork" in mp.get_all_start_methods()
    pinned = n_workers is not None and int(n_workers) <= 1
    few = n_workers is None and len(items) < max(2, min_items)
    if (pinned or few) and deadline is None:
        plain: list = [_FAILED] * len(items)
        for i, x in enumerate(items):
            try:
                plain[i] = fn(x)
                beat()
            except Exception as exc:
                if failed is None:
                    raise
                failed.append((x, exc))
        return plain
    if w <= 1 and not (deadline is not None and forkable and items):
        here: list = [_FAILED] * len(items)
        with tempfile.TemporaryDirectory(prefix="shell_here_") as tmp:
            _here(fn, items, list(range(len(items))), here, tmp, failed)
        return here
    ctx = mp.get_context("fork")
    out: list = [_FAILED] * len(items)
    late = False
    with tempfile.TemporaryDirectory(prefix="shell_fork_") as tmp:
        nxt, longest = ctx.Value("l", 0), ctx.Value("d", 0.0, lock=False)
        procs: list = []

        def begin() -> tuple:
            base, life = os.path.join(tmp, f"w{len(procs)}"), _Life(ctx, longest)

            def run() -> None:
                try:
                    os.setpgid(0, 0)
                    _BESIDE[0] *= w
                    _child(fn, items, nxt, base, None if still_s is None else life)
                finally:
                    os._exit(0)

            p = ctx.Process(target=run, daemon=False)      # (a body's worker forks its general join)
            p.start()
            procs.append(p)
            return p, life

        running = [begin() for _ in range(w)]
        stood = {} if still_s is None else _watched(running, begin, lambda: nxt.value < len(items), still_s, deadline)
        ended = {i: Stuck(s) for i, s in stood.items()}
        killed = -len(stood)                        # (those stopped here were not killed from outside)
        for p in procs:
            p.join(None if deadline is None else max(0.0, deadline - time.monotonic()))
            if p.is_alive():
                late = True
                _stop(p)
            elif (p.exitcode or 0) < 0:
                killed += 1                         # killed from outside (SIGKILL: the memory killer, most likely)
        if killed > 0:
            _POOL_OFF["off"] = True
            logger.warning("shell: %d of %d workers making the %s were killed (memory, most likely); their pieces are "
                           "made here, and this run uses no more workers", killed, w, what)
        for k in range(len(procs)):
            base = os.path.join(tmp, f"w{k}")
            for i in range(len(items)):
                if out[i] is not _FAILED or not os.path.exists(f"{base}_{i}.pkl"):
                    continue
                try:
                    brep = f"{base}_{i}.brep"
                    shapes = _read_shapes(brep) if os.path.exists(brep) else []
                    with open(f"{base}_{i}.pkl", "rb") as fh:
                        ok, v = pickle.load(fh)  # noqa: S301 - written by our own forked child, just now
                except Exception as exc:  # noqa: BLE001 - made here
                    logger.warning("shell: one of the %s could not be read back from its worker (%s); it is made "
                                   "here", what, type(exc).__name__)
                    continue
                if ok:
                    out[i] = _unpack(v, shapes)
                elif isinstance(v, Stuck):
                    ended[i] = v
                else:
                    logger.info("shell: one of the %s failed in a worker (%s); it is made here", what, v)
    if ended and failed is None:
        raise ended[min(ended)]
    for i in sorted(ended):
        failed.append((items[i], ended[i]))
    redo = [i for i, v in enumerate(out) if v is _FAILED and i not in ended]
    if redo and late:
        for i in redo:
            out[i] = LATE
    elif redo:
        with tempfile.TemporaryDirectory(prefix="shell_here_") as tmp:
            _here(fn, items, redo, out, tmp, failed)
    if late:
        logger.warning("shell: %d of the %s were not made by their deadline", sum(1 for v in out if v is LATE), what)
    return out
