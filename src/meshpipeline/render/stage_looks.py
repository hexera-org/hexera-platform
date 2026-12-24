# Responsibility: OPUS CHOOSES HOW EACH STEP OF THE PIPELINE IS PICTURED (Areen, 21 Dec: "shouldnt opus decide what the
#   best pic is and the orientation/zoom and stuff depending on the step"): as a step's view of the real part is stored
#   (render/stage_views), Opus is shown that step from eight sides (its worst elements in red, the volume cut open
#   three ways) and answers, per step, the side to look from, how close and at what, and where the volume is cut.
# Owns: the sheets Opus is shown, its one tool (choose_views), what makes an answer usable, and where the answers are
#   kept (jobs/<job>/stage_views/looks.json: {build: {step: look}}; PART the CAD steps' own).
# Boundaries: the choice is Opus's alone; code draws the sheets, checks the numbers are a camera on this part, and
#   carries the choice out. No answer, or one that is not a view of the part: the step keeps the page's own framing
#   (stage_pictures.js cameraFor). It never fails or holds up a build.
# Collaborates with: render/stage_views.py (the payloads), engineer/ws_tools/stage_views_hook.py (when),
#   application/build_graph_detail.py (`look` on the step's node), js/workspace/pipeline/stage_pictures.js (draws it).
from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

TOOL = "choose_views"
#: the CAD steps' looks (CAD in, Check, Repair) are the part's, not a build's
PART = "part"
#: a look's step -> the kinds of node it pictures
STEPS = {"cad": ("cad", "check", "repair"), "surface": ("surface",), "volume": ("volume",), "layers": ("layers",),
         "far_field": ("far_field",), "quality": ("quality", "review", "fix")}
#: how long one answer is waited for: a picture's framing is never worth more of a run than this
WAIT_S = 90.0
#: how many times a step's view is asked for before the page's own framing is left to stand
TRIES = 3
#: one small render on a sheet (pixels)
TILE = (400, 300)
RED = np.array([214.0, 58.0, 48.0])
GREY = np.array([176.0, 178.0, 180.0])
CUT = np.array([236.0, 190.0, 96.0])

SYSTEM = (
    "You choose how each step of a meshing run is pictured for the engineer who asked for the mesh. Every step gets ONE "
    "still picture, small in the pipeline and large when it is opened. You see the part from eight named sides, and "
    "for the volume mesh the part cut open three ways. For each step named in the request choose the side that best "
    "shows what that step did on THIS part:\n"
    "- cad: the side that shows most of the part's shape and features.\n"
    "- surface: where the element rows on curved faces, holes and small features can be seen.\n"
    "- volume: a cut through the most telling section (thickness, inner walls, holes), seen from the side the cut "
    "faces. The kept half must face the camera.\n"
    "- layers and far_field: the walls the flow meets.\n"
    "- quality: where the worst elements (red) are in sight.\n"
    "The picture is framed to fill with the part by itself: zoom 1 is the whole part filling the frame. Zoom in "
    "(with look_at_mm) only when a step's point cannot be seen on the whole part, and keep enough of the part in the "
    "frame to know where you are. Steps may share a side; neighbours that do are easier to compare. Give the "
    "directions from the part towards the camera. Answer with one call of choose_views.")


def tool() -> dict:
    vec = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
    return {"type": "function", "function": {
        "name": TOOL, "description": "The view each step is pictured by.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["steps"], "properties": {
            "steps": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["step", "from"], "properties": {
                    "step": {"type": "string", "enum": list(STEPS)},
                    "from": {**vec, "description": "from the part towards the camera (any length)"},
                    "up": {**vec, "description": "the picture's up; z when left out"},
                    "zoom": {"type": "number", "description": "1: the whole part fills the frame; 2: twice as close"},
                    "look_at_mm": {**vec, "description": "the point in the middle when zoomed in"},
                    "cut_axis": {"type": "string", "enum": ["x", "y", "z"], "description": "volume only"},
                    "cut_at_mm": {"type": "number", "description": "volume only: where the plane stands on that axis"},
                    "why": {"type": "string"}}}}}}}}


# ------------------------------------------------------------------------------------------------------- the sheets
def _tris(pts: np.ndarray, flat: np.ndarray, sizes: np.ndarray, budget: int, bad: np.ndarray | None = None
          ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(points, triangles, which are bad) of a polygon surface, merged down to `budget` triangles."""
    from meshpipeline.render import stage_views as SV
    values = None if bad is None else np.where(bad, 0.0, 1.0)
    if len(sizes) > budget:
        pts, flat, sizes, values = SV._merge_down(pts, flat, sizes, values, budget, True)
    tri, poly = SV._fan(flat, sizes)
    return pts, tri, np.zeros(len(tri), bool) if values is None else values[poly] < 0.5


def _tile(layers: Sequence[tuple[np.ndarray, np.ndarray, np.ndarray]], direction: Sequence[float],
          up: Sequence[float], frame: np.ndarray, label: str) -> np.ndarray:
    """One small render of `layers` [(points, triangles, colour per triangle)] from `direction`."""
    from meshpipeline.engineer import pictures as PIC
    from meshpipeline.engineer.scene import view_basis
    lo, hi = frame.min(0), frame.max(0)
    mid, diag = (lo + hi) / 2, float(np.linalg.norm(hi - lo)) or 1.0
    d = np.asarray(direction, float)
    d = d / (np.linalg.norm(d) or 1.0)
    basis = view_basis({"eye": mid + d * diag * 2, "target": mid, "up": list(up)}, [*lo, *hi])
    cv = PIC.Canvas(basis, frame, *TILE)
    for i, (P, T, colour) in enumerate(layers):
        cv.triangles(P, T, colour, np.full(len(T), i))
    cv.text(label, TILE[0] // 2, 14)
    return cv.img


def _sheet(tiles: Sequence[np.ndarray], columns: int) -> np.ndarray:
    rows = []
    for i in range(0, len(tiles), columns):
        row = list(tiles[i:i + columns])
        row += [np.full_like(tiles[0], 255)] * (columns - len(row))
        rows.append(np.concatenate(row, axis=1))
    return np.concatenate(rows, axis=0)


def sheet_of(P: np.ndarray, T: np.ndarray, bad: np.ndarray | None = None) -> np.ndarray:
    """The part from the eight named sides, its worst elements red."""
    from meshpipeline.engineer.scene import NAMED_VIEWS
    colour = np.tile(GREY, (len(T), 1))
    if bad is not None and bad.any():
        colour[bad] = RED
    frame = P[np.unique(T)]
    return _sheet([_tile([(P, T, colour)], d, up, frame, str(i))
                   for i, (d, up) in enumerate(NAMED_VIEWS.values(), 1)], 4)


def sides() -> dict[str, dict[str, Any]]:
    """What the numbers on sheet_of's pictures are: the side each is seen from (the picture's font has no letters)."""
    from meshpipeline.engineer.scene import NAMED_VIEWS
    return {str(i): {"side": name, "from": list(d), "up": list(up)}
            for i, (name, (d, up)) in enumerate(NAMED_VIEWS.items(), 1)}


def cut_sheet(v: Any) -> np.ndarray | None:
    """The mesh cut open through its middle across x, y and z, in that order, each seen from the side the cut faces."""
    from meshpipeline.render import stage_views as SV
    b = SV.part_box(v)
    if b is None:
        return None
    tiles = []
    fc = SV._face_centres(v)
    cc = SV._cell_centres(v, fc)
    walls = v.n_internal + np.flatnonzero(v.wall)
    for ax in range(3):
        at = (b[2 * ax] + b[2 * ax + 1]) / 2
        below = cc[:, ax] < at
        cut = np.flatnonzero(below[v.owner[:v.n_internal]] != below[v.neighbour])
        layers = []
        for ids, c in ((walls[below[v.owner[walls]]], GREY), (cut, CUT)):
            if len(ids):
                P, T, _bad = _tris(v.points, *SV._faces_of(v, ids), 12_000)
                layers.append((P, T, np.tile(c, (len(T), 1))))
        if not layers:
            continue
        d = [0.35, -0.35, 0.35]
        d[ax] = 1.0
        up = [0, 1, 0] if ax == 2 else [0, 0, 1]
        frame = np.concatenate([P[np.unique(T)] for P, T, _c in layers])
        tiles.append(_tile(layers, d, up, frame, f"{at:.4g} mm"))
    return _sheet(tiles, 3) if tiles else None


# -------------------------------------------------------------------------------------------------------- the answer
def _vec(x: Any) -> list[float] | None:
    if not isinstance(x, list | tuple) or len(x) != 3:
        return None
    if not all(isinstance(c, int | float) and not isinstance(c, bool) and math.isfinite(c) for c in x):
        return None
    return [float(c) for c in x]


def check(arguments: Any, box: Sequence[float], asked: Sequence[str]) -> dict[str, dict[str, Any]]:
    """{step: look} of the answers that are a view of this part (`box`: [x0, x1, y0, y1, z0, z1] mm); the rest are left
    out. A look: {dir (unit, towards the camera), up (unit, square to it), zoom, at?, cut?: {axis, at}, why?}."""
    try:
        got = json.loads(arguments) if isinstance(arguments, str) else arguments
    except ValueError:
        return {}
    rows = got.get("steps") if isinstance(got, Mapping) else None
    out: dict[str, dict[str, Any]] = {}
    for r in rows if isinstance(rows, list) else []:
        step = r.get("step") if isinstance(r, Mapping) else None
        d = _vec(r.get("from")) if step in asked else None
        if d is None or not any(d):
            continue
        dv = np.asarray(d) / np.linalg.norm(d)
        up = np.zeros(3)
        # (an up along the view is no up: the next axis that is not)
        for cand in (_vec(r.get("up")), [0, 0, 1], [0, 1, 0]):
            if cand is None or not any(cand):
                continue
            c = np.asarray(cand, float) / np.linalg.norm(cand)
            side = c - dv * float(c @ dv)
            if np.linalg.norm(side) > 0.05:
                up = side / np.linalg.norm(side)
                break
        look: dict[str, Any] = {"dir": [round(float(x), 5) for x in dv], "up": [round(float(x), 5) for x in up]}
        z, at = r.get("zoom"), _vec(r.get("look_at_mm"))
        inside = at is not None and all(box[2 * k] - 1e-6 <= at[k] <= box[2 * k + 1] + 1e-6 for k in range(3))
        if isinstance(z, int | float) and math.isfinite(z) and z > 1 and inside:
            look.update(zoom=round(float(z), 3), at=at)
        ax = {"x": 0, "y": 1, "z": 2}.get(str(r.get("cut_axis")))
        pos = r.get("cut_at_mm")
        if step == "volume" and ax is not None and isinstance(pos, int | float) and box[2 * ax] < pos < box[2 * ax + 1]:
            look["cut"] = {"axis": ax, "at": float(pos)}
        if isinstance(r.get("why"), str) and r["why"].strip():
            look["why"] = r["why"].strip()[:200]
        out[str(step)] = look
    return out


async def ask(sheets: Sequence[tuple[str, np.ndarray]], box: Sequence[float], steps: Sequence[str], *,
              words: str = "", job_id: str = "", why: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """Opus's views for `steps`, from the named sheets. {} when it gives none in time, the reason added to `why`.
    Never raises."""
    from meshpipeline.contracts import model_inference
    from meshpipeline.engineer import pictures as PIC
    text = {"steps": list(steps), "part_box_mm": {a: [round(box[2 * k], 4), round(box[2 * k + 1], 4)]
                                                  for k, a in enumerate("xyz")},
            "asked_for": words[:1500], "pictures": [n for n, _i in sheets], "numbered_sides": sides()}
    content: list[dict] = [{"type": "text", "text": json.dumps(text)}]
    content += [{"type": "image_url", "image_url": {"url": PIC.data_url(PIC.png(img))}} for _n, img in sheets]
    try:
        rr = await asyncio.wait_for(model_inference.call_reviewer_with_tools(
            [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}], [tool()], job_id=job_id),
            timeout=WAIT_S)
    except Exception as exc:  # noqa: BLE001 - no choice: the page's own framing
        logger.warning("stage looks: no view was chosen (%s) - job=%s", type(exc).__name__, job_id)
        if why is not None:
            why.append(f"{type(exc).__name__}: {exc}"[:300])
        return {}
    for c in getattr(rr, "tool_calls", ()) or ():
        if getattr(c, "name", "") == TOOL:
            got = check(getattr(c, "arguments", ""), box, steps)
            left = [s for s in steps if s not in got]
            if left and why is not None:
                why.append(f"the answer had no usable view for {', '.join(left)}")
            return got
    if why is not None:
        why.append("the answer chose no views")
    return {}


# ------------------------------------------------------------------------------------------------------- keeping them
_LOCK = threading.Lock()


def read(job_id: str, *, store: Any = None) -> dict[str, dict[str, dict[str, Any]]]:
    """{build (or PART): {step: look}} a run kept, {} when none."""
    from meshpipeline.artifact_keys import stage_looks_key
    try:
        if store is None:
            from meshpipeline.contracts.object_storage import get_object_store
            store = get_object_store()
        got = json.loads(store.get_bytes(object_key=stage_looks_key(str(job_id))))
    except Exception:  # noqa: BLE001 - none kept
        return {}
    return {str(b): dict(v) for b, v in got.items() if isinstance(v, Mapping)} if isinstance(got, Mapping) else {}


def keep(job_id: str, build_id: str, looks: Mapping[str, Mapping[str, Any]], folder: Path, *, store: Any = None) -> None:
    from meshpipeline.artifact_keys import stage_looks_key
    from meshpipeline.render.stage_views import _put
    if not looks:
        return
    if store is None:
        from meshpipeline.contracts.object_storage import get_object_store
        store = get_object_store()
    with _LOCK:
        # a build's looks are merged as read and as given (Mappings): its entries typed loosely here
        have: dict[str, dict[str, Any]] = read(job_id, store=store)
        have[build_id] = {**have.get(build_id, {}), **looks}
        _put(store, stage_looks_key(job_id), json.dumps(have).encode(), Path(folder), "application/json")


def attach(nodes: Sequence[dict[str, Any]], looks: Mapping[str, Mapping[str, Any]] | None) -> None:
    """Each node's `look` (in place): Opus's view of its own build's step, else of the build that went through it; the part's
    for the CAD steps."""
    of = {kind: step for step, kinds in STEPS.items() for kind in kinds}
    for n in nodes:
        step = of.get(str(n.get("kind")))
        builds = [PART] if step == "cad" else [str(n.get(k) or "") for k in ("build", "went_through")]
        got = next((g for b in builds if (g := ((looks or {}).get(b) or {}).get(step or ""))), None)
        if got:
            n["look"] = got


__all__ = ["PART", "STEPS", "ask", "attach", "check", "cut_sheet", "keep", "read", "sheet_of", "tool"]
