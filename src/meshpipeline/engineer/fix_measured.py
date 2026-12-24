# Responsibility: WHAT A FIX REALLY DID, MEASURED (Areen, 22 Dec: a fix's note said what was asked, not what came out): where
#   (how much of the wall, how many cells), what (heights, counts, sizes before and after) and what did not change - read from
#   the columns, the cubes and the finished mesh, never from the ask.
# Owns: the comparison of two builds' layer columns (columns), of the cubes (cells), the finished mesh in an area (on_mesh),
#   and their words.
# Boundaries: it changes nothing and judges nothing; a figure that cannot be read is said to be unknown, with why.
# Collaborates with: engines/bodyfit/spot_fill.py (the columns, where a layer fix reaches), engines/layer_census.py,
#   engines/cfd_cell_measures.py, engines/snappy/stages.py (inside), routes/hexcore_spot.py, foam_spot.py.
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

#: two builds' wall nodes are one when they are this close, of the part's size
SAME = 1e-6


def _three(v: np.ndarray, digits: int = 3) -> list[float]:
    """The lowest, the middle and the highest."""
    return [round(float(x), digits) for x in (v.min(), np.median(v), v.max())] if len(v) else []


def node_areas(V: np.ndarray, T: np.ndarray) -> np.ndarray:
    a = np.linalg.norm(np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]]), axis=1) / 6.0
    return np.bincount(T.ravel(), np.repeat(a, 3), minlength=len(V))


def _on(was: Mapping[str, np.ndarray], V: np.ndarray) -> np.ndarray | None:
    """The build before's column of each of these nodes; None on another wall."""
    from scipy.spatial import cKDTree
    if len(was["V"]) != len(V) or not len(V):
        return None
    d, k = cKDTree(was["V"]).query(V)
    return k if float(d.max()) <= SAME * float(np.linalg.norm(np.ptp(V, axis=0))) else None


def _held(c: Mapping[str, np.ndarray]) -> np.ndarray:
    """The layers each column holds."""
    return c["layers"] if "layers" in c else np.where(c["s"] > 0, len(c["H"]) - 1, 0)


def columns(was: Mapping[str, np.ndarray] | None, now: Mapping[str, np.ndarray] | None, to: np.ndarray | None) -> dict[str, Any]:
    """The layer columns a fix stood on and what became of them. `to`: the share asked of each node of `now`, inf where the
    fix asks nothing (spot_fill.aims)."""
    if now is None or to is None:
        return {"layers": "unknown: this build stopped before its layers were grown"}
    V, s, held = now["V"], now["s"], _held(now)
    there, area = np.isfinite(to), node_areas(V, now["T"])
    whole = float(area.sum()) or 1.0
    out: dict[str, Any] = {"columns_there": int(there.sum()), "columns": int(len(V)),
                           "wall_reached_pct": round(100.0 * float(area[there].sum()) / whole, 2),
                           "height_share_there_now": _three(s[there]), "full_stack_mm": round(float(now["H"][-1]), 5),
                           "layers_there_now": _three(held[there], 0), "no_layers_there": int((there & (s <= 0)).sum())}
    old = None if was is None else _on(was, V)
    if was is None or old is None:
        return {**out, "before": "unknown: " + ("the build before kept no columns" if was is None else
                                                "the wall was made afresh, so its columns are other ones")}
    old_s, old_held = was["s"][old], _held(was)[old]
    moved = (np.abs(s - old_s) > SAME) | (held != old_held)
    beside = moved & ~there
    out.update(height_share_there_before=_three(old_s[there]), layers_there_before=_three(old_held[there], 0),
               full_stack_before_mm=round(float(was["H"][-1]), 5), changed_there=int((moved & there).sum()),
               changed_beside=int(beside.sum()), as_they_were=int((~moved).sum()),
               wall_changed_pct=round(100.0 * float(area[moved].sum()) / whole, 2))
    if beside.any():            # (how much, not only how many: a wall built again comes out a hair lower nearly everywhere)
        out["beside_changed_by_share"] = [float(f"{v:.2g}") for v in np.quantile(np.abs(s - old_s)[beside], (0.5, 1.0))]
        out["beside_with_fewer_layers"] = int((beside & (held < old_held)).sum())
    if beside.any() and there.any():
        from scipy.spatial import cKDTree
        out["beside_reaches_mm"] = round(float(cKDTree(V[there]).query(V[beside])[0].max()), 4)
    return out


def columns_words(m: Mapping[str, Any]) -> str:
    if "layers" in m:
        return f"the layers there: {m['layers']}"
    now, was = m.get("height_share_there_now") or [], m.get("height_share_there_before") or []
    if not now:
        return "no layer column stands there: nothing changed"

    def span(v: list[float]) -> str:
        return f"{v[1]:g}" if v[0] == v[2] else f"{v[0]:g} to {v[2]:g} (middle {v[1]:g})"
    said = [f"measured: {m['columns_there']:,} of {m['columns']:,} columns are in reach, {m['wall_reached_pct']:g}% of the wall",
            f"their height is {span(now)} of the full {m['full_stack_mm']:g} mm stack" + (f", it was {span(was)}" if was else "")]
    k, k0 = m.get("layers_there_now") or [], m.get("layers_there_before") or []
    if k and (k[0] != k[2] or (k0 and k != k0)):
        said.append(f"they hold {span(k)} layers" + (f", it was {span(k0)}" if k0 else ""))
    if m.get("no_layers_there"):
        said.append(f"{m['no_layers_there']:,} of them have no layers")
    if was:
        by = m.get("beside_changed_by_share")
        beside = f"{m['changed_beside']:,} beside them changed too" + (
            f", by {by[0]:g} of the full height in the middle and {by[1]:g} at most, {m['beside_with_fewer_layers']:,} of them with fewer layers"
            if by else "") + (f", up to {m['beside_reaches_mm']:g} mm off" if m.get("beside_reaches_mm") else "")
        said += [f"{m['changed_there']:,} of them changed", beside, f"{m['as_they_were']:,} are as they were"]
    else:
        said.append(f"what they were before is {m['before']}")
    return "; ".join(said)


def _sizes(case: Path, area: Mapping[str, Any], own: np.ndarray | None = None) -> tuple[int, np.ndarray] | None:
    """(every cell, the sizes of the ones in the area's balls and boxes and of the cells `own`)."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.snappy.stages import inside
    m = CM.read(case)
    if m is None:
        return None
    vol, C = CM.volumes_and_centres(m)
    on = inside(C, {k: v for k, v in area.items() if k != "faces"}, None)
    if own is not None:
        on[own] = True
    return int(len(vol)), np.cbrt(np.maximum(vol[on], 0.0)) * 1e3


def cells(was: Path | None, now: Path, area: Mapping[str, Any], own: np.ndarray | None = None) -> dict[str, Any]:
    """The cells whose middle is in an area's balls and boxes (metres), and the cells `own`, on two cases' meshes: how many
    and how big (the cube root of the volume, mm)."""
    got = _sizes(now, area, own)
    if got is None:
        return {"cells": "unknown: there is no mesh to read"}
    out: dict[str, Any] = {"cells_there": int(len(got[1])), "cells": got[0], "cell_mm_there": _three(got[1], 4)}
    old = _sizes(was, area) if was is not None else None
    if old is None:
        return {**out, "before": "unknown: the build before has no such mesh"}
    return {**out, "cells_there_before": int(len(old[1])), "cell_mm_there_before": _three(old[1], 4), "cells_before": old[0]}


def cells_words(m: Mapping[str, Any], what: str = "cells") -> str:
    if isinstance(m.get("cells"), str):
        return f"the {what} there: {m['cells']}"
    now, was = m["cell_mm_there"], m.get("cell_mm_there_before") or []
    if not now:
        return f"measured: no {what} have their middle there"
    before = f" (before: {m['cells_there_before']:,}, middle {was[1]:g} mm)" if was else ""
    return (f"measured: {m['cells_there']:,} {what} there, {now[0]:g} to {now[2]:g} mm, middle {now[1]:g} mm{before}; "
            f"{m['cells']:,} in all" + (f", {m['cells_before']:,} before" if m.get("cells_before") else ""))


def on_mesh(case: Path, walls: list[str], layers: int, area: Mapping[str, Any], tri: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The finished mesh in an area (metres) and on the rest of the wall: its wall faces, the layers found on them and how
    high they stand, and the cells there."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.layer_census import census
    from meshpipeline.engines.snappy.stages import inside, patches
    pm = Path(case) / "constant" / "polyMesh"
    ids, C = [], []
    m = CM.read(Path(case))
    if m is None:
        return cells(None, Path(case), area)
    for p in patches(pm):
        if p["name"] in walls and p["n"]:
            f = np.arange(p["start"], p["start"] + p["n"])
            ids.append(f)
            a, n = m["start"][f], m["size"][f]
            v = m["verts"][int(a[0]):int(a[-1] + n[-1])]
            C.append(np.add.reduceat(m["points"][v], a - a[0], axis=0) / n[:, None])
    F = np.concatenate(ids) if ids else np.zeros(0, dtype=np.int64)
    on = inside(np.concatenate(C), dict(area), dict(tri) if tri else None) if ids else np.zeros(0, bool)
    # (on a CAD face: the cells that stand on it - it has no inside of its own)
    out = cells(None, Path(case), area, np.asarray(m["owner"])[F[on]] if area.get("faces") else None)
    out.pop("before", None)
    if not ids or not layers:
        return out
    got, why = census(pm, layers, {k: F[w] for k, w in (("there", on), ("elsewhere", ~on)) if w.any()})
    if why:
        return {**out, "layers": f"unknown: {why}"}
    for k, r in got.items():
        out[f"wall_{k}"] = {"faces": int(r.get("faces") or 0), "layers": round(float(r.get("mean_layers_found") or 0.0), 2),
                            **({"stack_mm": round(float(r["stack_m"]) * 1e3, 5)} if r.get("stack_m") else {}),
                            **({"first_layer_mm": round(float(r["first_layer_m"]) * 1e3, 5)} if r.get("first_layer_m") else {})}
    out["wall_reached_pct"] = round(100.0 * float(on.mean()), 2)
    return out


def on_mesh_words(m: Mapping[str, Any]) -> str:
    said = [cells_words(m)]
    a, b = m.get("wall_there"), m.get("wall_elsewhere")
    if a:
        said.append(f"on its {a['faces']:,} wall faces ({m['wall_reached_pct']:g}% of them) {a['layers']:g} layers"
                    + (f", {a['stack_mm']:g} mm high" if a.get("stack_mm") else "")
                    + (f"; the rest of the wall has {b['layers']:g}" + (f", {b['stack_mm']:g} mm high" if b.get("stack_mm") else "")
                       if b else ""))
    elif "layers" in m:
        said.append(f"the layers there: {m['layers']}")
    return "; ".join(said)


__all__ = ["cells", "cells_words", "columns", "columns_words", "node_areas", "on_mesh", "on_mesh_words"]
