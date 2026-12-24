# Responsibility: INT-tmp41 - THE FLUID REGION'S SANITY CHECK on the hex core's internal flow: after the fluid region is
# built, measured facts say whether it is plainly not the part's inside (a token disc, one bolt hole, the part's own
# solid, pieces that do not join the inlet to an outlet); the mesh is still delivered, but never as a clean one.
# Owns: the facts read (the fluid's volume and wall, each opening's lid against its mark, the spaces' openings, the
# part's inside-space map, how much of the fluid lies in the part's material), the thresholds, the plain words,
# bodyfit_region.json and the verdict's record of it.
# Boundaries: measures and records only - never stops, re-stages or changes the fluid. No part names, no tuning per part.
# Collaborates with: engines/bodyfit/internal.drive (runs it once the fluid is built), cad/open_ends + cad/inside_space
# (INS-1's map, read again on the run's staged surface), engines/bodyfit/fluid_solid (the fluid's solid),
# engines/manifest + engines/verdict_limits (the region row of the verdict).
"""INT-tmp41, IN ONE PARAGRAPH.

The openings the user marks decide what the hex core fills. A token guess - two small discs, the two end stubs of a
vessel, one bore, a bolt hole, the part's own solid - meshes cleanly and passes every mesh check, so it read as a clean
delivery. Once the fluid region is built, five measured facts are read: (1) its volume against the space INS-1's inside
map finds within the part's skin (the closed shells' inside plus the passages); (2) on a body-surface upload, how much of
it lies in the part's own material, asked at places in it; (3) each opening's lid against the opening the user marked; (4) whether every
separate piece of it holds an inlet and an outlet; (5) its openings' area against its own wall's (recorded only: a
short hole is a real reducer or orifice ring as often as a wrong bore, so it never trips). Any that trips makes
the run deliver its mesh with a problem in plain words, first among the verdict's rows (VER-2: delivered with notes,
never a pass); Opus reviews the build and tells the user (no fixed way forward is recorded here).
"""
from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any

import numpy as np

# the record beside the run (sent with the payload; engines/manifest reads it for the verdict)
from meshpipeline.engines.workspace_facts import REGION_FILE

logger = logging.getLogger(__name__)

RULE_REGION_SANITY = "INT-tmp41"

#: (1) the fluid is under this share of the space within the part's skin (INS-1: the closed shells' inside plus the
#: passages, which counts the part's material too). On batch 1's 13 delivered internal meshes the fluids judged right
#: filled 26-87% of it and the token ones 0.07-7%; a twentieth leaves a drilled block's channels (about 5% of the
#: block) at the edge and a fivefold margin below the lowest right one
FEW_PERCENT = 0.05
#: (2) more than this share of the fluid lies in the part's material: the region is the part, not the space the flow fills.
#: A MATTER OF PLACE, NEVER OF VOLUME: a valve's air of 57.9 cm3 was told to be "one of your part's own solid bodies"
#: because one of its 38 bodies holds 59.6 (23 Dec). A right fluid has next to none of it there, a wrong one all of it
IN_MATERIAL = 0.5
#: places in the fluid asked (a share of a half is told from none or all by far fewer)
PLACES = 400
#: (3) an opening's lid is under this share of the opening the user marked: the lid closes a small hole near the mark
#: (a bolt hole beside a port), not the port. The staged lids came within 20% of their marks on every opening of batch 1
PATCH_SHARE_MIN = 0.25
#: (5) the openings' area against the fluid's own wall is RECORDED, never judged: a short reducer ring whose openings
#: were checked by eye reads 1.52, a valve seat ring's bore 1.58 and one bolt hole 0.5-3.6 - a short hole through a
#: part is a real flow as often as a wrong one (reducers, orifice and nozzle rings), so no bar on it separates them.
#: Kept in the record (mouths_over_wall) so a later rule can pair it with a fact that does


# ------------------------------------------------------------------------------------------------ judging ----
def _pct(x: float) -> str:
    p = 100.0 * float(x)
    return f"{p:.0f}" if p >= 10.0 else f"{p:.1f}".rstrip("0").rstrip(".") if p >= 0.1 else f"{p:.2f}"


def _names(ns: list[str]) -> str:
    ns = [str(n) for n in ns]
    return ns[0] if len(ns) == 1 else ", ".join(ns[:-1]) + " and " + ns[-1]


def judge(facts: dict) -> list[dict]:
    """INT-tmp41's problems from the measured facts (all volumes m3, areas m2; a fact absent is not judged):
    fluid_m3, wall_m2, part_inside_m3 (INS-1: enclosed + passages), in_material (the fluid's share there), input_kind,
    lids_m2 {opening: lid area}, marks_m2 {opening: marked area}, spaces [[openings of each separate piece]],
    roles {opening: inlet|outlet}. Each problem: {code, words, rule, + its numbers}."""
    out: list[dict] = []
    v = _f(facts.get("fluid_m3"))
    inside = _f(facts.get("part_inside_m3"))
    if v and inside and v / inside < FEW_PERCENT:
        out.append({"code": "few_percent", "share": round(v / inside, 5),
                    "words": f"The fluid meshed is only {_pct(v / inside)}% of the space inside your part: check "
                             "the openings"})
    fluid_domain = str(facts.get("input_kind") or "") == "fluid-domain"
    metal = _f(facts.get("in_material"))
    if metal and metal > IN_MATERIAL and not fluid_domain:
        out.append({"code": "is_a_body", "in_material": round(metal, 3),
                    "words": f"{_pct(metal)}% of the fluid meshed lies inside your part's own solid bodies, so it is the "
                             "part's material, not the space the flow fills: check the openings"})
    lids, marks = facts.get("lids_m2") or {}, facts.get("marks_m2") or {}
    small = sorted(n for n, a in lids.items() if _f(marks.get(n)) and _f(a) is not None
                   and float(a) < PATCH_SHARE_MIN * float(marks[n]))
    if small:
        n0 = small[0]
        out.append({"code": "patch_small", "openings": small,
                    "words": f"The opening{'s' if len(small) > 1 else ''} {_names(small)} meshed at only "
                             f"{_pct(float(lids[n0]) / float(marks[n0]))}% of the size you marked"
                             f"{' (the first)' if len(small) > 1 else ''}: check where "
                             f"{'they are' if len(small) > 1 else 'it is'} placed"})
    roles = facts.get("roles") or {}
    spaces = [list(s) for s in facts.get("spaces") or () if s is not None]
    cut = [s for s in spaces if not {"inlet", "outlet"} <= {str(roles.get(n) or "") for n in s}]
    if len(spaces) > 1 and cut:
        held = f"one holds only {_names(sorted(cut[0]))}" if cut[0] else "one holds no opening"
        out.append({"code": "not_joined", "pieces": [sorted(s) for s in cut],
                    "words": f"The fluid meshed is {len(spaces)} separate pieces that do not join an inlet to an "
                             f"outlet ({held}): check the openings"})
    for p in out:
        p["rule"] = RULE_REGION_SANITY
    return out


def _f(x: Any) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0.0 else None


def headline(problems: list[dict]) -> str:
    """The one sentence the delivered mesh leads with: the first problem's words, closed."""
    return str(problems[0]["words"]).rstrip(".") + "." if problems else ""


# ------------------------------------------------------------------------------------------------ measuring ----
def mark_area_m2(patch: dict) -> float | None:
    """The area of the opening the user marked (the stage's sticker, millimetres): its own area, else its width by
    height, else its diameter's circle; None when it carries no size."""
    a = _f(patch.get("area_mm2"))
    if a:
        return a * 1e-6
    w, h = _f(patch.get("width_mm")), _f(patch.get("height_mm"))
    if w and h:
        return w * h * 1e-6
    d = _f(patch.get("diameter_mm"))
    return math.pi * d * d / 4.0 * 1e-6 if d else None


def tri_area(tris) -> float:
    t = np.asarray(tris, float).reshape(-1, 3, 3)
    if not len(t):
        return 0.0
    return float(0.5 * np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1).sum())


def part_inside_m3(skin: Path) -> float | None:
    """INS-1's space within the part's skin, read again on the run's staged surface (metres): the closed shells'
    inside plus the passages - the geometry check's enclosed_mm3 + open_mm3. None when the map cannot be read."""
    try:
        from meshpipeline.cad.inside_space import read_inside_or_none
        from meshpipeline.cad.open_ends import surface
        from meshpipeline.cad.stl_io import read_stl_triangles
        if not Path(skin).exists():
            return None
        mesh = surface(np.asarray(read_stl_triangles(Path(skin)), float).reshape(-1, 3, 3))
        imap = read_inside_or_none(mesh) if mesh is not None else None
        if imap is None:
            return None
        return float(imap.enclosed_volume + sum(p.volume for p in imap.passages())) or None
    except Exception:  # noqa: BLE001 - a fact not read is not judged
        logger.info("bodyfit internal (%s): the part's inside was not mapped", RULE_REGION_SANITY, exc_info=True)
        return None


def closed_shells(tris, *, decimals: int = 9) -> np.ndarray:
    """The triangles of a surface's CLOSED pieces (every edge of the piece used an even number of times, as where two bodies
    share a face; vertices welded at `decimals`): what holds material, in a triangle file or a staged CAD part."""
    from scipy.sparse.csgraph import connected_components
    t = np.asarray(tris, float).reshape(-1, 3, 3)
    if len(t) < 4:
        return t[:0]
    _u, inv = np.unique(np.round(t.reshape(-1, 3), decimals), axis=0, return_inverse=True)
    F = np.asarray(inv).reshape(-1, 3)
    whole = (F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 2] != F[:, 0])
    t, F = t[whole], F[whole]
    n = int(F.max()) + 1 if len(F) else 0
    if not n:
        return t
    _k, piece = connected_components(_vertex_graph(F, n), directed=False)
    e = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1).astype(np.int64)
    _e, at, count = np.unique(e[:, 0] * n + e[:, 1], return_index=True, return_counts=True)
    open_ = np.unique(piece[e[at[count % 2 == 1], 0]])
    return t[~np.isin(piece[F[:, 0]], open_)]


def _crossings(tris: np.ndarray, x: float, y: float) -> np.ndarray:
    """The heights at which the upright line through (x, y) crosses the triangles, in order."""
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    near = ((np.minimum(np.minimum(a[:, 0], b[:, 0]), c[:, 0]) <= x) & (np.maximum(np.maximum(a[:, 0], b[:, 0]), c[:, 0]) >= x)
            & (np.minimum(np.minimum(a[:, 1], b[:, 1]), c[:, 1]) <= y) & (np.maximum(np.maximum(a[:, 1], b[:, 1]), c[:, 1]) >= y))
    a, b, c = a[near], b[near], c[near]
    side = [(q[:, 0] - p[:, 0]) * (y - p[:, 1]) - (q[:, 1] - p[:, 1]) * (x - p[:, 0]) for p, q in ((b, c), (c, a), (a, b))]
    hit = ((side[0] > 0) & (side[1] > 0) & (side[2] > 0)) | ((side[0] < 0) & (side[1] < 0) & (side[2] < 0))
    u, v, w = (s[hit] for s in side)
    return np.sort((u * a[hit, 2] + v * b[hit, 2] + w * c[hit, 2]) / (u + v + w))


def in_material(fluid, skin) -> float | None:
    """How much of the fluid lies in the part's material, 0-1, asked at places all through it: `fluid` its closed boundary,
    `skin` the part's surface (triangles, metres). None where the part's bodies are not closed, or the fluid's boundary is not."""
    metal, air = closed_shells(skin), np.asarray(fluid, float).reshape(-1, 3, 3)
    if not len(metal) or not len(air):
        return None
    rng = np.random.default_rng(0)
    # (turned askew, so that no line looked along runs in a flat face of the part)
    turn = np.linalg.qr(rng.normal(size=(3, 3)))[0]
    metal, air = metal @ turn, air @ turn
    across = 0.5 * np.abs((air[:, 1, 0] - air[:, 0, 0]) * (air[:, 2, 1] - air[:, 0, 1])
                          - (air[:, 1, 1] - air[:, 0, 1]) * (air[:, 2, 0] - air[:, 0, 0]))
    if not across.sum() > 0.0:
        return None
    held = there = 0.0
    for k in rng.choice(len(air), PLACES, p=across / across.sum()):
        r = np.sqrt(rng.random())
        s = rng.random()
        x, y, z = (1 - r) * air[k, 0] + r * (1 - s) * air[k, 1] + r * s * air[k, 2]
        cuts = _crossings(air, x, y)
        if len(cuts) < 2 or len(cuts) % 2:
            continue
        # the stretch of fluid that begins or ends at this place of its boundary, and one place along it
        i = int(np.abs(cuts - z).argmin()) // 2 * 2
        low, high = cuts[i], cuts[i + 1]
        at = low + rng.random() * (high - low)
        held += high - low
        there += (high - low) * (int((_crossings(metal, x, y) < at).sum()) % 2)
    return there / held if held > 0.0 else None


def _vertex_graph(F: np.ndarray, n: int):
    from scipy.sparse import coo_matrix
    i = np.concatenate([F[:, 0], F[:, 1], F[:, 2]])
    j = np.concatenate([F[:, 1], F[:, 2], F[:, 0]])
    return coo_matrix((np.ones(len(i)), (i, j)), shape=(n, n))


def _in_material(ws: Path, rec: dict, kernel: bool) -> float | None:
    """in_material of the fluid this run is about to mesh: the CAD kernel's solid of it, else the staged boundary where that
    is the fluid's own."""
    from meshpipeline.cad.staged_surface import path
    from meshpipeline.cad.stl_io import read_stl_triangles
    from meshpipeline.engines.bodyfit import internal as I
    try:
        fluid = _solid_triangles(ws / "bodyfit_fluid.brep") if kernel else \
            I._boundary_triangles(ws) if rec.get("wall_bounds_fluid") else None
        return None if fluid is None else in_material(fluid, read_stl_triangles(path(ws)))
    except Exception:  # noqa: BLE001 - a fact not read is not judged
        logger.info("bodyfit internal (%s): whether the fluid is the part's material was not read", RULE_REGION_SANITY, exc_info=True)
        return None


def _solid_triangles(brep: Path) -> np.ndarray | None:
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Shape

    from meshpipeline.cad.cad_tessellate import _triangles_of
    from meshpipeline.cad.occ_box import mesh_to_size
    shape = TopoDS_Shape()
    if not BRepTools.Read_s(shape, str(brep), BRep_Builder()):
        return None
    mesh_to_size(shape, 2e-3, 0.5)
    return np.asarray(_triangles_of(shape), float).reshape(-1, 3, 3)


def facts_of(ws: Path, state, rec: dict, fluid: dict) -> dict:
    """INT-tmp41's facts for the fluid region the run is about to mesh (`rec` the staging record, `fluid` the fluid
    record, as internal.drive holds them)."""
    from meshpipeline.cad.staged_surface import path
    from meshpipeline.engines.bodyfit import internal as I
    ws = Path(ws)
    state = state or {}
    openings = rec.get("openings") or {}
    roles = {str(k): str(v) for k, v in (rec.get("roles") or {}).items()}
    lids = {}
    for n, o in openings.items():
        a = I.lid_frame(I._lid(ws, rec, n), None)[2]
        lids[str(n)] = a or float(o.get("flow_area") or o.get("area") or 0.0)
    marks = {str(p.get("name")): mark_area_m2(p) for p in (state.get("intake_patches") or [])
             if isinstance(p, dict) and str(p.get("name")) in openings}
    spaces = [list(sp.get("openings") or []) for sp in fluid.get("spaces") or [] if isinstance(sp, dict)]
    v = sum(float(sp.get("volume_m3") or 0.0) for sp in fluid.get("spaces") or [] if isinstance(sp, dict)) \
        or _f(fluid.get("volume_m3"))
    wall_rel = (rec.get("stls") or {}).get("wall")
    kernel = bool(fluid.get("ok")) and not fluid.get("triangle_wall") and not fluid.get("inside_wrap") \
        and (ws / "bodyfit_fluid.brep").exists()
    wall = None
    if kernel:
        wall = I.solid_wall_area(ws)
    elif rec.get("wall_bounds_fluid") and wall_rel:
        from meshpipeline.cad.stl_io import read_stl_triangles
        wall = tri_area(read_stl_triangles(I._abs(ws, str(wall_rel)))) or None
        if not v:
            v = I.closed_volume(I._boundary_triangles(ws)) or None
    mouths = sum(float(a) for a in lids.values() if _f(a))
    return {"fluid_m3": v, "wall_m2": wall, "part_inside_m3": part_inside_m3(path(ws)),
            "mouths_over_wall": round(mouths / wall, 3) if wall and mouths else None,
            "in_material": _in_material(ws, rec, kernel), "input_kind": str(state.get("input_kind") or ""),
            "lids_m2": lids, "marks_m2": {k: a for k, a in marks.items() if a}, "spaces": spaces, "roles": roles}


def check(ws: Path, state, rec: dict, fluid: dict) -> dict:
    """INT-tmp41 on the fluid region built: its facts, its problems, the record written (REGION_FILE). It is held to
    the part's surface: one that cannot be drawn is a stop, with why (cad/staged_surface); nothing else here ends a run."""
    from meshpipeline.cad.staged_surface import drawn
    ws = Path(ws)
    drawn(ws)
    try:
        facts = facts_of(ws, state, rec, fluid)
    except Exception:  # noqa: BLE001 - the check never ends a run
        logger.warning("bodyfit internal (%s): the region's facts were not read", RULE_REGION_SANITY, exc_info=True)
        facts = {}
    problems = judge(facts)
    out = {"rule": RULE_REGION_SANITY, "facts": facts, "problems": problems, "words": headline(problems)}
    try:
        (ws / REGION_FILE).write_text(json.dumps(out, indent=1, default=float), encoding="utf-8")
    except OSError:
        logger.warning("bodyfit internal (%s): the region record was not written", RULE_REGION_SANITY, exc_info=True)
    logger.info("bodyfit internal (%s): %s", RULE_REGION_SANITY,
                "; ".join(p["code"] for p in problems) or "the fluid region reads as the part's inside")
    return out


__all__ = ["FEW_PERCENT", "IN_MATERIAL", "PATCH_SHARE_MIN", "REGION_FILE", "RULE_REGION_SANITY", "check", "closed_shells",
           "facts_of", "headline", "in_material", "judge", "mark_area_m2", "part_inside_m3"]
