# Responsibility: The general fuse of a body's mid-faces, their grown patches and the part's own faces, mended when it
# fails: one pair of faces OpenCASCADE cannot intersect fails a fuse of hundreds, and with it every join of the body.
# Boundaries: which shapes go in is the caller's (cad/midsurface); this finds the pairs that break the fuse, moves the
# fuzzy value just enough to clear them, and leaves out a grown patch only when nothing clears it.
from __future__ import annotations

import logging
import os
import time
from collections.abc import Set as AbstractSet

logger = logging.getLogger(__name__)

#: a fuse of fewer shapes than this runs on one thread (starting the others would cost more than they save)
THREADS_FROM = 8
#: the process this module was read in: a process forked from it has none of the threads its thread pool believes it has
_READ_IN = os.getpid()

#: the fuzzy values tried once pairs have failed, as shares of the one asked for, nearest first. A pair fails, or never
#: ends, at one value and not beside it (22 Dec): two failed at 1, 1.1 and 2 times it, none at 0.9 or less; a sliver
#: nearly tangent to a cone never ended at 0.5 and took 0.4 s at 12 other values. So each value is tried on the pairs
#: before it is used on the whole.
FUZZY_SHARES = (0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.25, 0.1)
#: a pair of faces is stuck once it has run STUCK_TIMES as long as the longest pair that ended, and PATIENCE_S
STUCK_TIMES = 10.0
PATIENCE_S = 10.0
#: a fuse of fewer shapes than this runs on one thread (starting the others would cost more than they save)
THREADS_FROM = 8
#: the process this module was read in: a process forked from it has none of the threads its thread pool believes it has
_READ_IN = os.getpid()


def perform(b, n_args: int) -> None:
    """Run a BOPAlgo builder of `n_args` shapes on this process's share of the machine's cores (the same shape on any
    number of threads: OpenCASCADE sets the pairs against each other apart and puts the answers together in order; 584
    shapes, 275 s of work: 57 s on 16). OpenCASCADE's pool is given its threads for this fuse alone and is left as it was,
    so no fork copies a running thread; a forked process whose parent left threads running keeps to one, as it would
    wait for them for ever."""
    from OCP.OSD import OSD_ThreadPool

    from meshpipeline.cad import fork_map as fm

    n = fm.threads() if n_args >= THREADS_FROM else 1
    pool = OSD_ThreadPool.DefaultPool_s(1)
    was = int(pool.NbThreads())
    if n < 2 or (was > 1 and os.getpid() != _READ_IN):
        b.SetRunParallel(False)
        b.Perform()
        return
    b.SetRunParallel(True)
    pool.Init(n)
    try:
        b.Perform()
    finally:
        pool.Init(was)


def fuse(args: list, fuzzy: float):
    """One general fuse (BOPAlgo_Builder), run."""
    from OCP.BOPAlgo import BOPAlgo_Builder

    b = BOPAlgo_Builder()
    for a in args:
        b.AddArgument(a)
    b.SetFuzzyValue(fuzzy)
    b.SetNonDestructive(True)
    perform(b, len(args))
    return b


def near_pairs(groups: list[list], fuzzy: float) -> list[tuple]:
    """The pairs of faces a fuse of `groups` intersects, as ((group, face), (group, face)): their boxes meet; faces of one
    group (one argument) are never set against each other."""
    from meshpipeline.cad.midsurface import _box

    flat = [(g, k) for g, faces in enumerate(groups) for k in range(len(faces))]
    box = {gk: _box(groups[gk[0]][gk[1]]) for gk in flat}
    room = 2.0 * fuzzy
    return [(a, b) for i, a in enumerate(flat) for b in flat[i + 1:] if a[0] != b[0]
            and all(box[a][0] - room <= box[b][1]) and all(box[b][0] - room <= box[a][1])]


def troubled_pairs(groups: list[list], fuzzy: float, pairs: list[tuple] | None = None, *, first: bool = False,
                   patience_s: float | None = None, over=lambda: False) -> tuple[list[tuple], list[tuple]]:
    """(the pairs of faces the fuse fails on, the pairs that never end), of `pairs` (near_pairs): each fused alone, as
    many at once as there are cores, in processes that can be stopped. A pair is stuck when it has run STUCK_TIMES as long
    as the longest that ended, and `patience_s`, and no other pair is left to time. `first`: the first one found is
    enough. `over()`: the caller needs no answer any more. Every pair that ends is said to have moved (fork_map.beat)."""
    import multiprocessing as mp

    from meshpipeline.cad import fork_map as fm

    pairs = near_pairs(groups, fuzzy) if pairs is None else list(pairs)
    if not pairs:
        return [], []
    patience = PATIENCE_S if patience_s is None else patience_s
    room = min(fm.threads(), len(pairs))
    ctx = mp.get_context("fork")
    nxt = ctx.Value("l", 0)
    state = ctx.Array("b", len(pairs), lock=False)              # 0 not ended, 1 made, 2 failed
    longest = ctx.Value("d", 0.0)

    def work(on, since) -> None:
        try:
            while True:
                with nxt.get_lock():
                    k = nxt.value
                    nxt.value += 1
                if k >= len(pairs):
                    return
                on.value, since.value = k, time.monotonic()
                try:
                    bad = fuse([groups[g][f] for g, f in pairs[k]], fuzzy).HasErrors()
                except Exception:  # noqa: BLE001 - a pair that raises is a pair that fails
                    bad = True
                took = time.monotonic() - since.value
                on.value = -1
                state[k] = 2 if bad else 1
                with longest.get_lock():
                    longest.value = max(longest.value, took)
        finally:
            os._exit(0)

    def begin():
        on, since = ctx.Value("l", -1, lock=False), ctx.Value("d", 0.0, lock=False)
        p = ctx.Process(target=work, args=(on, since), daemon=False)
        p.start()
        return p, on, since

    stuck: list[int] = []
    died: list[int] = []
    running = [begin() for _ in range(room)]
    done = 0
    try:
        while running and not over():
            time.sleep(0.02)
            for w in [w for w in running if not w[0].is_alive()]:
                w[0].join()
                running.remove(w)
                if w[1].value >= 0 and not state[w[1].value]:
                    died.append(int(w[1].value))                 # (OpenCASCADE took its process with it)
                    if nxt.value < len(pairs):
                        running.append(begin())
            now = sum(1 for v in state if v)
            if now > done:
                done = now
                fm.beat()
            if first and (died or 2 in state[:]):
                break
            limit = max(patience, STUCK_TIMES * longest.value)
            slow = [w for w in running if w[1].value >= 0 and time.monotonic() - w[2].value > limit]
            if slow and len(slow) == len(running):
                stuck += [int(w[1].value) for w in slow]
                more = nxt.value < len(pairs)
                for w in slow:
                    w[0].kill()
                    w[0].join()
                running = [begin() for _ in slow] if more and not first else []
        failed = sorted({k for k, v in enumerate(state) if v == 2} | set(died))
        return [pairs[k] for k in failed], [pairs[k] for k in sorted(stuck)]
    finally:
        for w in running:
            w[0].kill()
            w[0].join()


def mended_fuse(args: list, fuzzy: float, *, may_go: AbstractSet[int] = frozenset(), instead: dict[int, object] | None = None,
                bad: list[tuple] | None = None):
    """(the fuse made, the arguments that went in, the indices left out, what was done in words or ""). `may_go`: the
    arguments that may be left out (grown patches); `instead`: what goes in for one left out (the mid-face itself);
    `bad`: pairs known to stop this fuse (it is then not tried as it is). ValueError when it cannot be mended."""
    from meshpipeline.cad.midsurface import _faces

    if not bad:
        b = fuse(args, fuzzy)
        if not b.HasErrors():
            return b, args, [], ""
    groups = [_faces(a) for a in args]
    if not bad:
        failed, stuck = troubled_pairs(groups, fuzzy)
        bad = failed + stuck
    if not bad:
        # no pair alone: the faces together. A fuzzy value beside it is still another set of intersections
        logger.info("shell: a fuse of %d shapes failed, no pair of them alone", len(args))
    for share in FUZZY_SHARES:
        # (the pairs that stopped it first: most values they do not clear are told by them alone)
        if any(any(troubled_pairs(groups, share * fuzzy, p, first=True)) for p in (bad, None) if p is None or p):
            continue
        b = fuse(args, share * fuzzy)
        if not b.HasErrors():
            return b, args, [], f"{len(bad)} pair(s) of faces cleared at {share:g} of the fuzzy value"
    out = fewest(may_go, bad) or set()
    if out:
        kept = [a for i, a in enumerate(args) if i not in out]
        kept += [(instead or {})[i] for i in sorted(out) if i in (instead or {})]
        b = fuse(kept, fuzzy)
        if not b.HasErrors():
            return b, kept, sorted(out), f"{len(out)} grown patch(es) left out: no fuzzy value cleared them"
    raise ValueError("the grown mid-faces could not be fused")


def fewest(may_go: AbstractSet[int], pairs: list[tuple]) -> set[int] | None:
    """The fewest arguments among `may_go` that take every one of `pairs` with them (the one in most pairs first); None
    when some pair has none of them."""
    out: set[int] = set()
    left = list(pairs)
    while left:
        count: dict[int, int] = {}
        for pair in left:
            for g in {g for g, _k in pair} & may_go:
                count[g] = count.get(g, 0) + 1
        if not count:
            return None
        worst = max(sorted(count), key=lambda g: count[g])
        out.add(worst)
        left = [p for p in left if worst not in (p[0][0], p[1][0])]
    return out
