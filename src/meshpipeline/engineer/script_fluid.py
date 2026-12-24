# Responsibility: Opus's own script for the fluid inside a part (internal CFD) of which no step of ours could make one: what the locked box is given (the part's triangles and the card's openings), what is checked on the closed boundary it leaves, and that boundary staged like any other so that every build plans from it.
# Owns: the openings as the script reads them (place, normal, size, rim), the checks (it closes, a lid on every opening at the card's place, metal is not fluid), what is told of it, the folder one script's fluid is kept in.
# Boundaries: how the openings bind to the card, which passages are meshed, the region's own check and the record are the staging's (engines/bodyfit/internal), used as they are; the box is sandbox/picture_jail.
# Collaborates with: engineer/routes/hexcore_internal.py (the build that has no fluid), engineer/cfd_wall.py (the command), engineer/surface_fix.py (a surface's own faults).
from __future__ import annotations

import hashlib
import io
import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np

HOW = "fluid"
#: beside a scripted fluid: what the script made, as its row says it
NOTE = "script_fluid.json"
SOURCE = "script"
#: points inside the script's fluid asked whether they lie in metal
SAMPLES = 2000
#: a boundary with less than this share of its fluid free of metal is the part, not the space inside it
MOST = 0.5
#: openings, patches and places named one by one
NAMED = 6

SAYS = ("it makes the fluid itself, which no step of ours could. NODES (mm) and TRIANGLES are the part's own surface, FACE the "
        "part's face number of each, PATCHES the names to use: 0 the wall, then every opening; SPOT['openings'] says of each its "
        "patch, role, centre_mm, normal (out of the fluid), across_mm, area_mm2 and rim_mm (points round its mouth); SPOT also has "
        "the stop's places in at_mm. PART is the CAD file, for gmsh (times PART_TO_MM for mm); np; scipy and pyvista can be "
        "imported. Leave in NODES, TRIANGLES and PATCH the closed boundary of the space the fluid fills: the wetted wall (0) and a "
        "lid over each opening with its rim on the part (its patch), nothing else. Taken when it closes, every opening has its lid "
        "at the card's place and it holds space, not metal; the wall is then meshed from it")


def of(controls: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The script that makes the fluid, the last one asked for."""
    return next((c for c in reversed(controls or []) if c.get("op") == "fix_wall" and c.get("how") == HOW), None)


def folder(run_dir: Path, c: dict[str, Any]) -> Path:
    """Where this script's fluid is kept: one folder for one script, so that taking it back takes its fluid back."""
    return Path(run_dir) / f"scripted_fluid_{hashlib.sha256(str(c.get('code') or '').encode()).hexdigest()[:12]}"


def openings(T: np.ndarray, patches: list[Any]) -> list[Any]:
    """The card's openings with the plane and the rim read off the part (cad/alpha_wrap/inside.find_plane)."""
    from meshpipeline.cad.alpha_wrap import inside as IW
    ops = IW.openings_of(patches)
    (loc, *_held), diag = IW._locator(T), float(np.linalg.norm(np.ptp(T.reshape(-1, 3), axis=0)))
    for o in ops:
        IW.find_plane(loc, T, o, diag)
    return ops


def _rim(o: Any) -> list[list[float]] | None:
    """Points round the opening's mouth, mm."""
    from meshpipeline.cad.alpha_wrap import inside as IW
    if o.rim is None:
        return None
    u, v = IW.plane_basis(o.normal)
    a = (np.arange(len(o.rim)) + 0.5) / len(o.rim) * 2.0 * np.pi - np.pi
    X = o.centre + o.rim[:, None] * (np.cos(a)[:, None] * u + np.sin(a)[:, None] * v)
    return np.round(X, 4).tolist()


def _told(ops: list[Any]) -> list[dict[str, Any]]:
    return [{"patch": i + 1, "name": o.name, "role": o.role, "centre_mm": np.round(o.centre, 4).tolist(),
             "normal": np.round(o.normal, 5).tolist(), "across_mm": round(2.0 * float(o.half), 4),
             "area_mm2": round(float(o.area), 4), "rim_mm": _rim(o)} for i, o in enumerate(ops)]


def _in_metal(part: np.ndarray, fluid: np.ndarray, inside: np.ndarray) -> tuple[float, list[float] | None]:
    """(the share of the fluid that lies in metal, a place there): points spread evenly over the fluid, each held against
    every body of the part on its own (bodies that overlap have no one clean outside)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    from meshpipeline.cad.fluid_passages import INSIDE_WINDING, _winding
    from meshpipeline.engineer.surface_fix import _edges
    lo, hi = fluid.reshape(-1, 3).min(axis=0), fluid.reshape(-1, 3).max(axis=0)
    rng, got = np.random.default_rng(0), [np.asarray(inside, float)]
    drawn = 0
    while len(got) < SAMPLES and drawn < 50 * SAMPLES:
        for p in lo + rng.random((SAMPLES // 4, 3)) * (hi - lo):
            drawn += 1
            if abs(_winding(fluid, p)) > INSIDE_WINDING:
                got.append(p)
    P, at = np.unique(part.reshape(-1, 3), axis=0, return_inverse=True)
    T = np.asarray(at).reshape(-1, 3)
    _u, _n, inv = _edges(T)
    side = np.asarray(inv).reshape(3, -1) if len(inv) == 3 * len(T) else None
    assert side is not None
    m = len(T)
    _k, body = connected_components(coo_matrix((np.ones(3 * m), (np.tile(np.arange(m), 3), side.ravel() + m)),
                                               shape=(m + int(side.max()) + 1,) * 2), directed=False)
    C = P[T]
    metal = np.zeros(len(got), bool)
    for b in np.unique(body[:m]):
        mine = C[body[:m] == b]
        blo, bhi = mine.min(axis=(0, 1)), mine.max(axis=(0, 1))
        for i, p in enumerate(got):
            if not metal[i] and (blo < p).all() and (p < bhi).all():
                metal[i] = abs(_winding(mine, p)) > INSIDE_WINDING
    return float(metal.mean()), (np.round(got[int(np.argmax(metal))], 4).tolist() if metal.any() else None)


def checked(s: Any, part: np.ndarray, ops: list[Any]) -> tuple[Any, np.ndarray, str]:
    """(the boundary, facing out; a point inside it; what it is, in words). Raises RuntimeError with why it is not taken."""
    from meshpipeline.engineer import script_part as SP
    from meshpipeline.engineer import surface_fix as SF
    from meshpipeline.engines.bodyfit import triangle_wall as TW
    if not len(s.T) or s.T.min() < 0 or s.T.max() >= len(s.P) or not np.isfinite(s.P).all():
        raise RuntimeError("NODES and TRIANGLES do not make a surface")
    if len(s.L) != len(s.T) or s.L.min() < 0 or s.L.max() >= len(s.names):
        raise RuntimeError("PATCH: one number per triangle, " + ", ".join(f"{i} {n}" for i, n in enumerate(s.names)))
    if lost := [n for i, n in enumerate(s.names) if i and not (s.L == i).any()]:
        raise RuntimeError("no lid on " + ", ".join(lost[:NAMED]) + (f" and {len(lost) - NAMED} more" if len(lost) > NAMED else "")
                           + ": every opening of the card needs one (its number in PATCH)")
    if not (s.L == 0).any():
        raise RuntimeError("no triangle is the wall (PATCH 0)")
    u, n, _i = SF._edges(s.T)
    for word, bad in (("open edges", n == 1), ("edges with more than two triangles", n > 2)):
        if bad.any():
            mid = s.P[u[bad]].mean(axis=1)
            raise RuntimeError(f"it does not close: {int(bad.sum())} {word}, one at ({', '.join(f'{v:.4g}' for v in mid[0])}) mm")
    s, _turned = SF.facing_out(s)
    C = s.P[s.T]
    area = SP._area(s.P, s.T)
    lids = []
    for i, o in enumerate(ops, start=1):
        on = s.L == i
        mid = (C[on].mean(axis=1) * area[on, None]).sum(axis=0) / area[on].sum()
        off = float(np.linalg.norm(mid - o.centre))
        if off > o.half:
            raise RuntimeError(f"the lid of {o.name} is at ({', '.join(f'{v:.4g}' for v in mid)}) mm, {off:.4g} mm from the "
                               f"card's opening, which is {2 * o.half:.4g} mm across")
        lids.append(f"{o.name} {area[on].sum():.4g} mm2 (the card {o.area:.4g})")
    inside = TW.point_inside(C)
    if inside is None:
        raise RuntimeError("no point was found inside it: it holds no space")
    metal, there = _in_metal(part, C, np.asarray(inside, float))
    if metal > MOST:
        raise RuntimeError(f"{100 * metal:.0f}% of what it encloses is metal of the part, one place ({', '.join(map(str, there or []))}) "
                           "mm: leave the space inside, not the part")
    wall = s.L == 0
    p, k = np.unique(part.reshape(-1, 3), axis=0, return_inverse=True)
    mid = C[wall].mean(axis=1)
    _cell, at = SP._surface(p, np.asarray(k).reshape(-1, 3)).find_closest_cell(mid, return_closest_point=True)
    away = np.linalg.norm(at - mid, axis=1)
    edge = np.linalg.norm(C[wall] - np.roll(C[wall], -1, axis=1), axis=2).max(axis=1)
    on = float(area[wall][away <= SP.OFF * edge].sum() / area[wall].sum())
    far = int(away.argmax())
    said = (f"the fluid is the space your script made: {SF.volume(s) / 1e3:.5g} cm3, closed, {int(wall.sum()):,} triangles of wall; "
            f"{100 * on:.3g}% of the wall lies on the part, the farthest place {away[far]:.3g} mm off it at "
            f"({', '.join(f'{v:.4g}' for v in mid[far])}) mm; its lids: " + ", ".join(lids[:NAMED])
            + (f" and {len(lids) - NAMED} more" if len(lids) > NAMED else ""))
    if metal > 0:
        said += (f"; {max(100 * metal, 100 / SAMPLES):.2g}% of it lies in metal of the part, one place "
                 f"({', '.join(map(str, there or []))}) mm: tell the user, or take it out")
    return s, np.asarray(inside, float), said


def stage(at: Path, c: dict[str, Any], *, scene_npz: Path, state: dict[str, Any], stop: dict[str, Any], cad: Path | None,
          to_mm: float, cores: int = 1) -> None:
    """The script run on the part and its fluid staged in `at`, the folder that holds the run's own inputs already. Raises
    RuntimeError with why there is no fluid of it."""
    from meshpipeline.cad import internal_surface as IS
    from meshpipeline.engines.bodyfit import internal as I
    from meshpipeline.engines.bodyfit import region_sanity as RS
    from meshpipeline.engines.bodyfit import triangle_wall as TW
    from meshpipeline.engines.spaces_apart import unfed_spaces
    from meshpipeline.sandbox import picture_jail as JAIL
    at = Path(at)
    with np.load(scene_npz) as z:
        X, T, F = np.asarray(z["X"], float), np.asarray(z["T"], np.int64), np.asarray(z["F"], np.int64)
    part = X[T]
    patches = [p for p in state.get("intake_patches") or [] if isinstance(p, dict)]
    ops = openings(part, patches)
    names = ("wall", *(o.name for o in ops))
    buf = io.BytesIO()
    np.savez(buf, P=X, T=T, L=np.zeros(len(T), dtype=np.int64), F=F, names=np.array(names))
    told = {k: v for k, v in stop.items() if k != "all_mm"} | {"openings": _told(ops), "part_to_mm": to_mm}
    keep = at / "spot_script.npz"
    ran = JAIL.run_surface(str(c.get("code") or ""), buf.getvalue(), json.dumps(told, default=float), keep, cores=cores,
                           cad=str(cad or ""))
    printed = f"; it printed: {ran.printed[-400:]}" if ran.printed else ""
    if not ran.ok:
        raise RuntimeError(f"{ran.why()}{printed}")
    with np.load(keep, allow_pickle=False) as z:
        P, t, L = z["P"].astype(float), z["T"].astype(np.int64), z["L"].astype(np.int64)
    keep.unlink(missing_ok=True)
    try:
        s, inside, said = checked(_welded(P, t, L, names), part, ops)
    except RuntimeError as exc:
        raise RuntimeError(f"the script's fluid was not taken: {exc}{printed}") from None
    ports = {}
    for i, o in enumerate(ops, start=1):
        C = s.P[s.T[s.L == i]]
        n = np.cross(C[:, 1] - C[:, 0], C[:, 2] - C[:, 0])          # (out of the fluid, as the lid's triangles face)
        a = 0.5 * np.linalg.norm(n, axis=1)
        out = n.sum(axis=0)
        ports[o.name] = IS._Opening(kind="cap", name=o.name, role=o.role, area=float(a.sum()) * 1e-6,
                                    centroid=(C.mean(axis=1) * a[:, None]).sum(axis=0) / a.sum() * 1e-3,
                                    normal=out / max(float(np.linalg.norm(out)), 1e-300) if out.any() else o.normal)
    t_ = IS.write_staged(IS.StagedInternal(verts=s.P * 1e-3, faces=s.T, labels=[names[int(k)] for k in s.L], ports=ports, wall="wall",
                                           seed=inside * 1e-3), at / I.STAGED_DIR)
    before = I._entries(at)
    rec = I.finish_staging(at, state, {**t_, "source": SOURCE})
    rec, fluid, refused, lines = I.passages(at, state, rec, TW.staged_fluid(at))
    unfed = None if refused else unfed_spaces(fluid, rec)
    if refused or unfed:
        raise RuntimeError(f"the script's fluid was not taken: {refused.get('words') or (unfed or {}).get('words')}{printed}")
    region = RS.check(at, state, rec, fluid)
    made = [n for n, when in I._entries(at).items() if before.get(n) != when] + [I.STAGED_DIR]
    (at / I.STAGING_STOP).unlink(missing_ok=True)
    I.keep_staged(at, rec, fluid, region, made)
    if ran.printed:
        said += f"; it printed: {ran.printed[-400:]}"
    (at / NOTE).write_text(json.dumps({"note": "; ".join([said, *(line.rstrip(".") for line in lines)])}), encoding="utf-8")


def _welded(P: np.ndarray, T: np.ndarray, L: np.ndarray, names: tuple[str, ...]) -> Any:
    """The script's surface with corners that differ by rounding alone made one, and no triangle of two corners."""
    from meshpipeline.engineer.surface_fix import Skin
    if not len(T) or T.min() < 0 or T.max() >= len(P) or not np.isfinite(P).all():
        return Skin(P, T, L, names)
    unit = max(float(np.linalg.norm(np.ptp(P[np.unique(T)], axis=0))) * 1e-9, 1e-300)
    _u, first, to = np.unique(np.round(P / unit), axis=0, return_index=True, return_inverse=True)
    t = np.asarray(to).ravel()[T]
    whole = (t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])
    return Skin(P[first], t[whole], L[whole] if len(L) == len(T) else L, names)


def based(run_dir: Path, base: Path | None, c: dict[str, Any], **kw: Any) -> str:
    """The workspace with this script's fluid, made once: the run's own inputs and what the script left."""
    from meshpipeline.engines.bodyfit.internal import read_staged
    at = folder(run_dir, c)
    if read_staged(at) is None:
        shutil.rmtree(at, ignore_errors=True)
        at.mkdir(parents=True)
        kw.pop("inputs")(base, at)
        stage(at, c, **kw)
    return str(at)


def row(base: Path, controls: list[dict[str, Any]], applied: list[dict[str, Any]]) -> None:
    """What the script made, or the way Opus chose (engineer/fluid_way), on its own row of every build made from it."""
    from meshpipeline.engineer import fluid_way as WAY
    c = max((x for x in (of(controls), WAY.of(controls)) if x is not None), key=controls.index, default=None)
    if c is not None and (Path(base) / NOTE).exists():
        applied.append({"id": c.get("id"), "op": c["op"], "done": True,
                        "note": json.loads((Path(base) / NOTE).read_text(encoding="utf-8"))["note"]})


__all__ = ["HOW", "SAYS", "based", "checked", "folder", "of", "openings", "row", "stage"]
