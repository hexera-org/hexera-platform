# Responsibility: THE SPEED TABLE (Areen, 20 Dec: "just use whatever is fastest to get the result"): elements per second
#   per volume mesher x vCPU count, MEASURED - seeded from the benchmark (engineer/mesher_speed.json, written by
#   devtools/mesher_speed_bench.py) and folded with every real build's logged count and seconds (the build ledger's
#   facts) - and from it, for a planned count, the expected finish of each option (mesher x machine) Opus may pick.
# Boundaries: pure arithmetic over the seed and the observations it is handed; it reads no database and dispatches
#   nothing. A machine whose boot time was never recorded is shown with no finish time (no boot-dependent comparison);
#   HXT is not offered on a class of part where the benchmark measured its quality worse than Delaunay's.
# Collaborates with: engineer/session.py (state_plan gives Opus the options; the build line says the pick),
#   engineer/routes/gmsh_fea.py (each build logs its mesher, threads and mesh seconds), application/mesher_speed_store.py
#   (the builds' observations from the ledger), contracts/mesh_machine.py (the big machines and their recorded boot).
"""THE SPEED TABLE AND THE OPTIONS OPUS PICKS FROM.

The seed is the benchmark: each part x mesher x thread count meshed on one machine, the 3D mesher held to that many
threads (devtools/mesher_speed_bench.py). Each run gives one sample: its elements over its mesh seconds (the surface and
the volume stages, gmsh's own optimiser included), on uniform sizes. Every build the product makes is a sample of its
cell (elements over the build's own mesh seconds, at the threads it ran on): a cell with BUILDS_RULE builds reads them
alone, and every other cell reads the benchmark scaled by how far the real builds ran from it (table).

A build is more than its mesh: reading the part, curving quadratic elements, measuring and writing the files. Once
builds have logged both their mesh seconds and their whole seconds, the median ratio of the two scales the mesh time to
the build's; before that the time said is the mesh's, and says so.
"""
from __future__ import annotations

import json
import math
import statistics
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: the measured seed (devtools/mesher_speed_bench.py --table ... --write)
DATA = Path(__file__).with_suffix(".json")
#: the volume meshers the table times (engineer/controls.VOLUME_MESHERS names; frontal is not benchmarked)
MESHERS = ("delaunay", "hxt")
#: what Opus reads for each
MESHER_WORDS = {"delaunay": "Delaunay", "hxt": "HXT"}
#: a cell keeps at most this many build samples, the newest: old builds age out
BUILD_SAMPLES = 40
#: from this many real builds in a cell on, the cell reads its builds alone (the benchmark is only the seed)
BUILDS_RULE = 3
#: HXT KEEPS THE QUALITY on a class of part when, on every benchmarked part of that class, it made at most this many more
#: elements outside the FEA limits (engines/fea_quality.LIMITS) than Delaunay per million elements, and its 1st-percentile
#: minSICN is at most this much lower. Anything worse and HXT is not offered on that class (Areen, 20 Dec: "where HXT is
#: worse, use the faster of the meshers that keep the quality").
HXT_OFF_LIMITS_PER_MILLION = 20.0
HXT_SICN_P1_DROP = 0.02
#: the part classes the benchmark covers (devtools/mesher_speed_bench.CLASSES)
CLASSES = ("one_solid", "assembly", "sewn_faces")


@dataclass(frozen=True)
class Machine:
    """A machine a build may run on: its vCPUs, whether it is already running (no boot), its boot in seconds as
    recorded (None: never recorded), and whether the engineer's builds can run there today."""

    key: str
    words: str
    vcpus: int
    warm: bool = False
    boot_s: float | None = None
    connected: bool = True


def seed(path: str | Path | None = None) -> dict[str, Any]:
    """The measured seed, or {} when it cannot be read."""
    try:
        got = json.loads(Path(path or DATA).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _num(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 0 else None


def observation(facts: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """One build's sample from its ledger facts (application/build_ledger_record.facts_of): the mesher (the default,
    Delaunay, when none was set), the threads, the elements and the mesh seconds; the whole build's seconds besides.
    None for a build that logged no mesh time (an older build, another route)."""
    f = facts if isinstance(facts, Mapping) else {}
    mesher = str(f.get("volume_mesher") or "delaunay")
    threads, cells, secs = _num(f.get("mesh_threads")), _num(f.get("cells")), _num(f.get("mesh_seconds"))
    if mesher not in MESHERS or threads is None or cells is None or secs is None:
        return None
    out = {"mesher": mesher, "threads": int(threads), "elements": int(cells), "mesh_seconds": secs}
    whole = _num(f.get("build_seconds"))
    if whole is not None and whole >= secs:
        out["build_seconds"] = whole
    return out


def table(seed_doc: Mapping[str, Any] | None, observations: Iterable[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """THE TABLE: {"cells": {(mesher, threads): {"rate", "bench", "builds", "basis"}}, "real_over_bench": factor or
    None, "build_over_mesh": ratio or None}.

    The benchmark's runs seed each cell (their median). Each observation - a real build, newest first, at most
    BUILD_SAMPLES per cell - is a sample of its cell. A cell with at least BUILDS_RULE builds reads its builds alone
    (real parts with real size fields are what the product meshes); a cell with fewer reads the benchmark scaled by
    how far real builds ran from the benchmark wherever both were measured (the median of each build's rate over its
    cell's benchmark rate): the uniform-size benchmark is fast against a real part's size field, and every cell is
    told the same."""
    bench: dict[tuple[str, int], list[float]] = {}
    for r in (seed_doc or {}).get("runs") or []:
        if not isinstance(r, Mapping):
            continue
        # (the bench's idle-machine estimate where it measured one: its machine was shared - devtools/mesher_speed_bench)
        n, s = _num(r.get("elements")), _num(r.get("mesh_idle_s")) or _num(r.get("mesh_s"))
        t = _num(r.get("threads"))
        if r.get("mesher") in MESHERS and n and s and t:
            bench.setdefault((str(r["mesher"]), int(t)), []).append(n / s)
    built: dict[tuple[str, int], list[float]] = {}
    ratios: list[float] = []
    # (the builds recorded before builds logged their own sample - the seed's recorded_builds - come after every newer one)
    recorded = [o for o in (seed_doc or {}).get("recorded_builds") or [] if isinstance(o, Mapping)]
    for o in [*(observations or ()), *recorded]:
        if not isinstance(o, Mapping) or o.get("mesher") not in MESHERS:
            continue
        n, s, t = _num(o.get("elements")), _num(o.get("mesh_seconds")), _num(o.get("threads"))
        if not (n and s and t):
            continue
        k = (str(o["mesher"]), int(t))
        if len(built.get(k, [])) < BUILD_SAMPLES:
            built.setdefault(k, []).append(n / s)
        whole = _num(o.get("build_seconds"))
        if whole:
            ratios.append(whole / s)
    seed_rate = {k: statistics.median(v) for k, v in bench.items() if v}
    against = {k: [x / near for x in xs] for k, xs in built.items() for near in [_nearest(seed_rate, k)] if near}
    every = [f for fs in against.values() for f in fs]
    real = statistics.median(every) if every else None
    # (a mesher's own builds scale its cells when it has any: the other mesher's may spend their time elsewhere)
    own = {m: statistics.median(fs) for m in MESHERS for fs in [[f for k, v in against.items() if k[0] == m for f in v]]
           if fs}
    cells: dict[tuple[str, int], dict[str, Any]] = {}
    for k in set(seed_rate) | set(built):
        mine = built.get(k, [])
        if len(mine) >= BUILDS_RULE or k not in seed_rate:
            r, basis = statistics.median(mine), f"{len(mine)} real build(s)"
        elif real is not None:
            f = own.get(k[0], real)
            whose = f"real {MESHER_WORDS[k[0]]} builds" if k[0] in own else "real builds of the other mesher"
            r, basis = seed_rate[k] * f, f"the benchmark x {f:.3g} ({whose} against the benchmark)"
        else:
            r, basis = seed_rate[k], "the benchmark (uniform sizes; no real build measured yet)"
        cells[k] = {"rate": r, "bench": len(bench.get(k, [])), "builds": len(mine), "basis": basis}
    return {"cells": cells, "real_over_bench": real,
            "build_over_mesh": statistics.median(ratios) if ratios else None}


def _nearest(rates: Mapping[tuple[str, int], float], k: tuple[str, int]) -> float | None:
    """The benchmark's rate for cell `k`, else for the same mesher at the nearest thread count measured (fewer first)."""
    if k in rates:
        return rates[k]
    same = sorted((abs(t - k[1]), t > k[1], t) for (m, t) in rates if m == k[0])
    return rates[(k[0], same[0][2])] if same else None


def rate(tab: Mapping[str, Any], mesher: str, vcpus: int) -> float | None:
    """Elements per second for `mesher` on `vcpus`: its own cell, else the nearest measured thread count below it (more
    threads never make a mesher slower here: the table's own number for fewer stands), else None."""
    cells = tab.get("cells") or {}
    if (mesher, int(vcpus)) in cells:
        return float(cells[(mesher, int(vcpus))]["rate"])
    lower = sorted(t for (m, t) in cells if m == mesher and t <= int(vcpus))
    return float(cells[(mesher, lower[-1])]["rate"]) if lower else None


def basis(tab: Mapping[str, Any], mesher: str, vcpus: int) -> str:
    """What the rate `rate` reads for this mesher and vCPU count stands on, in words."""
    cells = tab.get("cells") or {}
    if (mesher, int(vcpus)) in cells:
        return str(cells[(mesher, int(vcpus))].get("basis") or "")
    lower = sorted(t for (m, t) in cells if m == mesher and t <= int(vcpus))
    return (f"{cells[(mesher, lower[-1])].get('basis')}, at {lower[-1]} vCPU (the nearest measured)" if lower else "")


def part_class(scene_facts: Mapping[str, Any] | None) -> str:
    """The benchmark's class of this part: a solid sewn from loose faces (an IGES of trimmed surfaces), an assembly of
    two or more bodies, or one solid."""
    f = scene_facts if isinstance(scene_facts, Mapping) else {}
    got = f.get("loaded")
    loaded: Mapping[str, Any] = got if isinstance(got, Mapping) else {}
    if loaded.get("solid_from_faces"):
        return "sewn_faces"
    vols = loaded.get("volumes")
    if (isinstance(vols, int) and vols >= 2) or len(f.get("parts") or []) >= 2:
        return "assembly"
    return "one_solid"


def hxt_keeps_quality(seed_doc: Mapping[str, Any] | None, cls: str) -> tuple[bool, str]:
    """(whether HXT keeps Delaunay's quality on this class of part, why) from the benchmark's quality rows. A class the
    benchmark has no part of is judged on every part it has. No quality measured at all: HXT is not offered."""
    rows = [r for r in ((seed_doc or {}).get("quality") or {}).values() if isinstance(r, Mapping)]
    mine = [r for r in rows if r.get("class") == cls] or rows
    if not mine:
        return False, "no measured quality of HXT against Delaunay"
    for r in mine:
        d, h = r.get("delaunay") or {}, r.get("hxt") or {}
        if not d.get("elements"):
            continue
        if not h.get("elements"):
            return False, f"HXT failed where Delaunay meshed ({r.get('part') or 'a benchmark part'})"
        per_m = lambda q: 1e6 * float(q.get("elements_off_limits") or 0) / float(q["elements"])  # noqa: E731
        if per_m(h) - per_m(d) > HXT_OFF_LIMITS_PER_MILLION:
            return False, (f"HXT left {per_m(h):.0f} elements per million outside the FEA limits against Delaunay's "
                           f"{per_m(d):.0f} ({r.get('part') or 'a benchmark part'})")
        if _num(d.get("sicn_p1")) and float(h.get("sicn_p1") or 0) < float(d["sicn_p1"]) - HXT_SICN_P1_DROP:
            return False, (f"HXT's 1st-percentile shape {float(h.get('sicn_p1') or 0):.3f} against Delaunay's "
                           f"{float(d['sicn_p1']):.3f} ({r.get('part') or 'a benchmark part'})")
    return True, f"HXT measured as good as Delaunay on {len(mine)} benchmarked part(s) of this kind"


def boot_of(seed_doc: Mapping[str, Any] | None, key: str) -> float | None:
    """A machine's boot (seconds before its mesher starts) as recorded in the seed's `boot` block, or None."""
    row = ((seed_doc or {}).get("boot") or {}).get(key)
    return _num(row.get("boot_s")) if isinstance(row, Mapping) else None


def minutes_words(seconds: float) -> str:
    """A finish time as a person says it: "under a minute", "about 2 min", "about 1 h 20 min"."""
    s = float(seconds)
    if s < 60:
        return "under a minute"
    m = int(round(s / 60.0))
    if m < 90:
        return f"about {m} min"
    return f"about {m // 60} h {m % 60} min" if m % 60 else f"about {m // 60} h"


def label(mesher: str, vcpus: int) -> str:
    return f"{int(vcpus)} vCPU, {MESHER_WORDS.get(mesher, mesher)}"


def options(elements: float | None, *, cls: str, machines: Iterable[Machine], tab: Mapping[str, Any],
            seed_doc: Mapping[str, Any] | None) -> dict[str, Any]:
    """THE OPTIONS FOR THIS PLAN, soonest first: each mesher x machine with its expected finish (the machine's boot plus
    the elements at the table's rate, scaled to a whole build once builds measured that). Not offered, each with why: HXT
    where its quality is worse on this class of part, a machine the engineer's builds cannot run on, a machine whose boot
    was never recorded (no boot-dependent comparison), a cell the table has no rate for. {} with no count."""
    n = _num(elements)
    if n is None:
        return {}
    hxt_ok, hxt_why = hxt_keeps_quality(seed_doc, cls)
    over = _num(tab.get("build_over_mesh"))
    offered: list[dict[str, Any]] = []
    not_offered: list[dict[str, str]] = []
    for m in machines:
        for mesher in MESHERS:
            name = label(mesher, m.vcpus)
            if mesher == "hxt" and not hxt_ok:
                not_offered.append({"option": name, "why": hxt_why})
                continue
            if not m.connected:
                not_offered.append({"option": f"{name} on {m.words}",
                                    "why": "the engineer's FEA builds do not run there yet"})
                continue
            boot = 0.0 if m.warm else m.boot_s
            if boot is None:
                not_offered.append({"option": f"{name} on {m.words}",
                                    "why": "its boot time was never recorded, so no finish time is compared"})
                continue
            r = rate(tab, mesher, m.vcpus)
            if r is None:
                not_offered.append({"option": name, "why": "the speed table has no measured rate for it"})
                continue
            mesh_s = n / r
            secs = boot + mesh_s * (over or 1.0)
            offered.append({"option": name, "mesher": mesher, "vcpus": m.vcpus, "machine": m.key, "where": m.words,
                            "boot_s": round(boot), "seconds": round(secs), "finish": minutes_words(secs),
                            "says": f"{name}: {minutes_words(secs)}", "rate_from": basis(tab, mesher, m.vcpus)})
    offered.sort(key=lambda o: o["seconds"])
    out: dict[str, Any] = {"elements": int(n), "part_class": cls, "options": offered, "hxt": hxt_why}
    if offered:
        out["soonest"] = offered[0]["option"]
    if not_offered:
        out["not_offered"] = not_offered
    out["time_is"] = ("the whole build (mesh time scaled by the builds' measured build-to-mesh ratio)" if over else
                      "the mesh stage only (reading, curving and writing are not timed yet)")
    return out


def count_of(expect: Any) -> float | None:
    """The planned count from an estimate in any of the shapes the session holds: a number, [low, high] (their geometric
    middle), or a dict with `elements` / `count` / `mid`."""
    if isinstance(expect, Mapping):
        for k in ("elements", "count", "mid", "expected"):
            if _num(expect.get(k)):
                return _num(expect.get(k))
        return None
    if isinstance(expect, list | tuple):
        vals = [v for v in (_num(x) for x in expect) if v]
        return math.sqrt(vals[0] * vals[-1]) if vals else None
    return _num(expect)


__all__ = ["BUILDS_RULE", "BUILD_SAMPLES", "CLASSES", "DATA", "HXT_OFF_LIMITS_PER_MILLION", "HXT_SICN_P1_DROP", "MESHERS", "Machine",
           "basis", "boot_of", "count_of", "hxt_keeps_quality", "label", "minutes_words", "observation", "options", "part_class",
           "rate", "seed", "table"]
