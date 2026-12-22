# Responsibility: ARE THESE THE RIGHT OPENINGS (Areen, 22 Dec: code caps the openings Opus chose and tests them): the part's
#   surface closed with a lid on every opening, and what came of it - is the space inside sealed, does the fluid get from
#   an inlet to an outlet, where does it get out when it does not hold, which mouths were closed that nobody named.
# Owns: the test's answer (one plain dict). Every rule is cad/internal_surface's: this runs the staging the meshers use.
# Boundaries: triangles in metres and the openings as declared; no store, no model, no mesh, nothing written.
# Collaborates with: cad/internal_surface.stage_triangles, engineer/ws_tools/openings.py (Opus's tool).
from __future__ import annotations

from typing import Any

import numpy as np

#: closed mouths named in the answer, the widest first
CLOSED_SAID = 8
#: a mouth under this share of the smallest opening's area is a detail, counted and not listed
SMALL = 0.02
#: rays that tell the passage's side of a lid from the open air's
RAYS = 12


def _mm(p) -> list[float]:
    return [round(float(v) * 1000.0, 3) for v in p]


def _well_in(o, lid: np.ndarray, T: np.ndarray) -> np.ndarray:
    """A point in the passage just behind the opening `o`: stepped in from the middle of the lid's roomiest triangle,
    on the side with the part's walls round it."""
    C = lid.mean(axis=1) if len(lid) else np.asarray([o.centroid])
    from scipy.spatial import cKDTree
    tree = cKDTree(T.reshape(-1, 3))
    c = C[int(np.argmax(tree.query(C)[0]))]
    n = np.asarray(o.normal, float) / (float(np.linalg.norm(o.normal)) or 1.0)
    u = np.cross(n, np.eye(3)[int(np.argmin(np.abs(n)))])
    u /= np.linalg.norm(u)
    v, step = np.cross(n, u), 0.15 * float(o.diameter)
    a = np.linspace(0, 2 * np.pi, RAYS, endpoint=False)
    rays = np.cos(a)[:, None] * u + np.sin(a)[:, None] * v
    sides = [c - step * n, c + step * n]
    return sides[int(np.argmax([sum(_meets(T, p, d, 2.0 * float(o.diameter)) for d in rays) for p in sides]))]


def _meets(T: np.ndarray, p: np.ndarray, d: np.ndarray, far: float) -> bool:
    """Does the ray from `p` along `d` meet a triangle within `far`?"""
    e1, e2 = T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]
    h = np.cross(d, e2)
    det = np.einsum("ij,ij->i", e1, h)
    with np.errstate(divide="ignore", invalid="ignore"):
        s = p - T[:, 0]
        u = np.einsum("ij,ij->i", s, h) / det
        q = np.cross(s, e1)
        v = (q @ d) / det
        t = np.einsum("ij,ij->i", e2, q) / det
        return bool(np.any((u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0) & (t <= far)))


def _flooded(T: np.ndarray, lids: np.ndarray, starts: list[tuple[Any, np.ndarray]]) -> dict[str, Any] | None:
    """THE PART AS IT IS, WITH THE LIDS ON, FLOODED FROM BEHIND EACH OPENING IN `starts` ([(opening, its lid)]): {"at_mm", "gap_mm"} where it
    gets out, None when it holds. For a boundary the staging could not close edge to edge: there its own test starts
    from a point it chose itself, which can be in the part's metal (a pipe in two pieces, 22 Dec)."""
    from meshpipeline.cad.inside_space import LEAK_CELLS, leak_test
    A = np.concatenate([T, lids])
    F = np.arange(3 * len(A)).reshape(-1, 3)
    # (no finer cubes round the lids: each start is behind its space's widest opening, and a lid is a wall at any size)
    for o, lid in starts:
        leak, _facts = leak_test(A.reshape(-1, 3), F, _well_in(o, lid, T), cells=LEAK_CELLS)
        if leak is not None:
            return {"at_mm": _mm(leak.point), "gap_mm": round(float(leak.width) * 1000.0, 3)}
    return None


def test(tris, patches: list[dict[str, Any]], *, input_kind: str = "", close_leaks: float | None = None
         ) -> dict[str, Any]:
    """{"ok", "sealed", "connected", "why", "at_mm", "gap_mm", "openings", "spaces", "volume_cm3", "closed_as_wall"}.
    `at_mm` is where the fluid gets out, when the staging could say. Raises nothing of the staging's own."""
    from meshpipeline.cad.internal_surface import InternalSurfaceError, _piece_labels, stage_triangles
    from meshpipeline.engines.port_binding import BindError
    part = np.asarray(tris, float).reshape(-1, 3, 3)
    asked = {str(p.get("name")): p for p in patches if str(p.get("type") or "") in ("inlet", "outlet")}
    try:
        st = stage_triangles(tris, intake_patches=patches, input_kind=input_kind, close_leaks=close_leaks)
    except BindError as exc:
        return {"ok": False, "sealed": None, "connected": None, "problem": "an opening is not on the part",
                "why": str(exc)}
    except InternalSurfaceError as exc:
        leak = getattr(exc, "leak", None) or {}
        at = leak.get("at_mm") or getattr(exc, "at_mm", None)
        gap = leak.get("width_mm") or getattr(exc, "gap_mm", None)
        lids = getattr(exc, "lids", None) or []
        ports = [(o, t) for o, t in lids if o.role in ("inlet", "outlet") and len(t)]
        if not at and ports:
            held = _flooded(part, np.concatenate([t for _o, t in lids if len(t)]), [max(ports, key=lambda q: q[0].area)])
            if held is None:
                # (the lids hold and the surface still has no clear inside: its own faces are the trouble)
                return {"ok": False, "sealed": True, "connected": None, "problem": "the surface has no clear inside",
                        "why": "with a lid on every opening nothing gets out from behind the widest one, but the "
                               "part's faces do not say which side the fluid is on (faces inside each other, or parts "
                               "that do not join): that is the CAD's to repair, not an opening's"}
            at, gap = held["at_mm"], held["gap_mm"]
        return {"ok": False, "sealed": False, "connected": None, "problem": "the fluid gets out", "why": str(exc),
                **({"at_mm": at} if at else {}), **({"gap_mm": gap} if gap else {})}
    L, F, T = np.asarray(st.labels), st.faces, st.verts[st.faces]
    piece = _piece_labels(F)
    tet = np.einsum("ij,ij->i", T[:, 0], np.cross(T[:, 1], T[:, 2])) / 6.0
    spaces: list[dict[str, Any]] = []
    for p in range(int(piece.max()) + 1):
        here = piece == p
        names = sorted(set(L[here].tolist()) - {st.wall})
        if names:
            roles = {str(asked.get(n, {}).get("type") or st.ports[n].role) for n in names}
            spaces.append({"openings": names, "inlet_to_outlet": {"inlet", "outlet"} <= roles,
                           "volume_cm3": round(abs(float(tet[here].sum())) * 1e6, 4)})
    out = None
    if not st.facts.get("watertight"):
        is_lid = np.asarray(st.is_lid)
        out = _flooded(part, T[is_lid], [(st.ports[n], T[is_lid & (L == n)])
                                        for n in (max(s["openings"], key=lambda n: st.ports[n].area) for s in spaces)])
    left = dict(st.facts.get("left_as_wall") or {})
    fed = bool(spaces) and all(s["inlet_to_outlet"] for s in spaces)
    leak = st.facts.get("leak_test") or {}
    area = [float(o.area) for o in st.ports.values()]
    shut = sorted((s for s in st.facts.get("sealed") or [] if s.get("area")), key=lambda s: -float(s["area"]))
    named = [s for s in shut if float(s["area"]) >= SMALL * min(area, default=0.0)]
    if out:
        x, y, z = out["at_mm"]
        return {"ok": False, "sealed": False, "connected": None, "problem": "the fluid gets out", **out,
                "why": f"with a lid on every opening the space inside still reaches the open air, by a gap about "
                       f"{out['gap_mm']:.3g} mm wide near ({x:.1f}, {y:.1f}, {z:.1f}) mm"}
    why = [*left.values()]
    wide = [s for s in named if float(s["area"]) >= 0.5 * min(area, default=0.0)]
    why += [f"{', '.join(s['openings'])} open(s) a space with no way from an inlet to an outlet" for s in spaces
            if not s["inlet_to_outlet"]]
    return {
        "ok": fed and not left, "sealed": True, "connected": fed,
        **({"problem": "an opening is not on the part" if left else "no way from an inlet to an outlet",
            "why": "; ".join(why)} if why else {}),
        "openings": [{"name": n, "role": o.role, "at_mm": _mm(o.centroid), "flow_area_mm2": round(o.area * 1e6, 3)}
                     for n, o in sorted(st.ports.items())],
        "spaces": spaces, "volume_cm3": round(abs(float(tet.sum())) * 1e6, 4),
        "closed_as_wall": [{k: v for k, v in (("at_mm", _mm(s["centroid"]) if s.get("centroid") else None),
                                              ("area_mm2", round(float(s["area"]) * 1e6, 3))) if v is not None}
                           for s in named[:CLOSED_SAID]],
        "closed_as_wall_count": len(shut),
        **({"check": f"{len(wide)} mouth(s) closed as wall are as wide as an opening: look whether one was missed"}
           if wide else {}),
        **({"narrow_gap": {"at_mm": leak["leak_mm"], "gap_mm": leak.get("gap_mm")}} if leak.get("leak_mm") else {}),
    }


test.__test__ = False       # type: ignore[attr-defined]  # (not one of pytest's)

__all__ = ["test"]
