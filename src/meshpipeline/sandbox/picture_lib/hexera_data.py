# Responsibility: THE READ-ONLY DATA HELPER OPUS'S PICTURE CODE IMPORTS as `hexera` (or `hx`) inside the jail
#   (sandbox/picture_child.py): this session's own record, copied into the run's data folder by
#   engineer/ws_tools/pictures.py, read without guessing paths - the builds and their measured facts, the studies and
#   families, the part's CAD facts and sharp edges, each chosen build's mesh surface with its per-element measures and
#   spreads - plus Hexera's picture theme, a close-up renderer and `save`.
# Boundaries: reads only the data folder and writes only through save() into the out folder. numpy and matplotlib only
#   (no meshpipeline: the repository is not readable from the jail). A file that is not in the copy is None, never a
#   guess. Copied into the run's lib folder beside mesh_closeup.py (render/mesh_closeup.py, the same file).
"""Hexera's data for a picture. Every value here is the session's own record.

    builds()            every build of the part: number, status, engine, facts (settings and measured numbers),
                        checks, parent, study_id, slot_name, steps ... (a list of dicts, number order)
    build(n)            one of them (None when there is no build n)
    studies()           the part's studies and families (aim, limits, vary, rounds, best ...)
    part()              the CAD check's facts (bodies, faces, sizes, findings) when the part was checked, else None
    cad_edges()         the CAD's sharp edges as segments (S, 2, 3) in mm, or None
    mesh(n)             build n's surface as drawn in the Viewer: {"points" (P,3) mm, "triangles" (T,3), "face" (T,)
                        the element face each triangle belongs to, "patch" (T,) patch index, "patches" names,
                        "measures" {key: per-triangle values}}; None when build n's surface was not copied
    measures(n)         the per-element measures build n carries: {key: {"label", "limit", "low", "unit"}}
    worst(n, key)       the worst elements of a measure past its limit: (K, 4) array of x, y, z (mm), value
    spreads(n)          the element counts per measure (histogram bars: from, to, count, band), or None
    closeup_png(n, at_mm, half_mm)   PNG bytes: the mesh at a place, straight on, the CAD's edges over it
    THEME, style(fig, *axes)        Hexera's dark theme (and the element-shape colours: ok, near, past the limit)
    save(fig, name=None)            keep a matplotlib figure as one of this run's pictures (at most a few)
"""
from __future__ import annotations

import base64
import json
import os
from typing import Any

import numpy as np

_DATA = ""
_OUT = ""
_SAVED: list[str] = []
_MOST = 3

#: Hexera's theme (css/tokens.css; element-shape colours from viewer.js STOPS: stone, amber, red below the limit)
THEME = {"background": "#0c0c0c", "panel": "#111110", "ink": "#e2e0d4", "muted": "#b9b8ad", "faint": "#86857c",
         "grid": "#262624", "stone": "#afaea2", "graphite": "#6e6d65", "part": "#b0653a",
         "ok": "#afaea2", "near": "#ecb45c", "past": "#e22c2c"}


def _setup(data_dir: str, out_dir: str, saved: list[str], most: int) -> None:
    global _DATA, _OUT, _SAVED, _MOST
    _DATA, _OUT, _SAVED, _MOST = data_dir, out_dir, saved, most
    _theme_defaults()


def _theme_defaults() -> None:
    """Hexera's theme as matplotlib's defaults, so a figure drawn without style() is already on the dark ground with
    stone ink (no viridis: the default image map is a stone ramp)."""
    import matplotlib as mpl
    from matplotlib.colors import LinearSegmentedColormap
    t = THEME
    mpl.rcParams.update({
        "figure.facecolor": t["background"], "axes.facecolor": t["background"], "savefig.facecolor": t["background"],
        "text.color": t["ink"], "axes.titlecolor": t["ink"], "axes.labelcolor": t["muted"],
        "axes.edgecolor": t["grid"], "xtick.color": t["muted"], "ytick.color": t["muted"],
        "grid.color": t["grid"], "axes.spines.top": False, "axes.spines.right": False,
        "legend.frameon": False, "legend.labelcolor": t["muted"], "figure.dpi": 100,
        "axes.prop_cycle": mpl.cycler(  # type: ignore[attr-defined]
            color=[t["stone"], t["near"], t["graphite"], t["ink"]]),
    })
    stone = LinearSegmentedColormap.from_list("hexera_stone", ["#4a4944", t["stone"], t["ink"]])
    try:
        mpl.colormaps.register(stone, force=True)
    except (AttributeError, ValueError):
        pass
    mpl.rcParams["image.cmap"] = "hexera_stone"


def _json(*parts: str) -> Any:
    path = os.path.join(_DATA, *parts)
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def builds() -> list[dict]:
    return list(_json("builds.json") or [])


def build(n: int) -> dict | None:
    return next((b for b in builds() if b.get("number") == int(n)), None)


def studies() -> list[dict]:
    return list(_json("studies.json") or [])


def part() -> dict | None:
    return _json("part.json")


def _surface(n: int) -> dict | None:
    return _json(f"b{int(n)}", "surface.json")


def spreads(n: int) -> dict | None:
    return _json(f"b{int(n)}", "spreads.json")


def _mm(units: Any) -> float:
    return {"m": 1000.0, "mm": 1.0, "cm": 10.0, "in": 25.4, "um": 1e-3}.get(str(units or "m").lower(), 1000.0)


def _f32(s: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(s), dtype="<f4").astype(np.float64)


def _faces(p: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    if p.get("points_b64") and p.get("polys_b64"):
        pts = _f32(p["points_b64"]).reshape(-1, 3)
        recs = np.frombuffer(base64.b64decode(p["polys_b64"]), dtype="<u4").astype(np.int64)
        tris, owner, at, face = [], [], 0, 0
        while at < len(recs):
            k = int(recs[at])
            v = recs[at + 1: at + 1 + k]
            for j in range(1, k - 1):
                tris.append((v[0], v[j], v[j + 1]))
                owner.append(face)
            at += k + 1
            face += 1
        if not tris:
            return None
        return pts, np.asarray(tris, np.int64), np.asarray(owner, np.int64)
    if p.get("positions_b64"):
        flat = _f32(p["positions_b64"]).reshape(-1, 3)
        m = len(flat) // 3
        return flat, np.arange(3 * m, dtype=np.int64).reshape(m, 3), np.arange(m, dtype=np.int64)
    return None


def mesh(n: int) -> dict | None:
    s = _surface(n)
    if not s:
        return None
    k = _mm(s.get("mesh_units"))
    qp = ((s.get("quality_fields") or {}).get("patches")) or {}
    keys = sorted(measures(n) or {})
    P, T, F, PI, names = [], [], [], [], []
    M: dict[str, list] = {key: [] for key in keys}
    base = 0
    for p in s.get("patches") or []:
        got = _faces(p) if isinstance(p, dict) else None
        if got is None:
            continue
        pts, tris, owner = got
        names.append(str(p.get("name")))
        P.append(pts * k)
        T.append(tris + base)
        F.append(owner)
        PI.append(np.full(len(tris), len(names) - 1))
        base += len(pts)
        for key in keys:
            b64 = (qp.get(str(p.get("name"))) or {}).get(f"{key}_b64")
            arr = _f32(b64) if b64 else np.zeros(0)
            M[key].append(arr[owner] if len(arr) and owner.max() < len(arr) else np.full(len(tris), np.nan))
    if not P:
        return None
    return {"points": np.concatenate(P), "triangles": np.concatenate(T), "face": np.concatenate(F),
            "patch": np.concatenate(PI), "patches": names,
            "measures": {key: np.concatenate(v) for key, v in M.items() if v}}


def measures(n: int) -> dict:
    s = _surface(n) or {}
    out = {}
    for key, md in (((s.get("quality_fields") or {}).get("metrics")) or {}).items():
        if isinstance(md, dict):
            out[key] = {k: md.get(k) for k in ("label", "limit", "low", "unit", "family") if md.get(k) is not None}
    return out


def worst(n: int, key: str) -> np.ndarray | None:
    s = _surface(n) or {}
    md = (((s.get("quality_fields") or {}).get("metrics")) or {}).get(key) or {}
    rows = (md.get("spread") or {}).get("worst") if isinstance(md.get("spread"), dict) else None
    if not rows:
        return None
    a = np.asarray(rows, dtype=np.float64)
    a[:, :3] *= _mm(s.get("mesh_units"))
    return a


def cad_edges() -> np.ndarray | None:
    skin = _json("skin.json")
    e = (skin or {}).get("edges") or {}
    if not e.get("points_b64") or not e.get("lines_b64"):
        return None
    pts = _f32(e["points_b64"]).reshape(-1, 3) * _mm(skin.get("mesh_units"))
    lines = np.frombuffer(base64.b64decode(e["lines_b64"]), dtype="<u4").astype(np.int64)
    ab = lines.reshape(-1, 3)[:, 1:] if len(lines) % 3 == 0 and np.all(lines[::3] == 2) else lines.reshape(-1, 2)
    return pts[ab]


def closeup_png(n: int, at_mm, half_mm: float, ring_mm: float = 0.0) -> bytes | None:
    """The mesh at a place (render/mesh_closeup): close up and further out, straight on, the CAD's edges over it."""
    import mesh_closeup as MC
    s = _surface(n)
    if not s:
        return None
    got = MC.picture(s, list(at_mm), float(half_mm), skin=_json("skin.json"), ring_mm=float(ring_mm),
                     ground=THEME["background"], ink=THEME["ink"])
    return got[0] if got else None


def style(fig, *axes) -> None:
    """Hexera's theme on a figure and its axes: the dark ground, stone ink, hairline grid, no top or right frame."""
    fig.patch.set_facecolor(THEME["background"])
    for ax in axes or fig.axes:
        ax.set_facecolor(THEME["background"])
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(THEME["grid"])
        ax.tick_params(colors=THEME["muted"], labelsize=9, color=THEME["grid"], which="both")
        ax.xaxis.label.set_color(THEME["muted"])
        ax.yaxis.label.set_color(THEME["muted"])
        ax.title.set_color(THEME["ink"])


def save(fig, name: str | None = None) -> str:
    """Keep this figure as one of the run's pictures (PNG). Returns its file name."""
    if len(_SAVED) >= _MOST:
        raise RuntimeError(f"at most {_MOST} pictures per run")
    safe = "".join(c for c in str(name or "") if c.isalnum() or c in "-_")[:40] or f"picture_{len(_SAVED) + 1}"
    path = os.path.join(_OUT, f"{safe}.png")
    # THE CHAT'S OWN GROUND (mockups d_chat_plot / d_chat_render): the theme's background is saved as transparent, so
    # the picture sits on whatever the reply sits on (the glass over the part, the page) without a darker box around
    # it; a ground the code chose on purpose (another colour) is kept as drawn
    import matplotlib.colors as mcolors
    ground = mcolors.to_hex(THEME["background"])
    plain = [p for p in [fig.patch, *(ax.patch for ax in fig.axes)]
             if p.get_alpha() in (None, 1.0) and mcolors.to_hex(p.get_facecolor()) == ground]
    for p in plain:
        p.set_alpha(0.0)
    fig.savefig(path, facecolor=fig.get_facecolor())
    _SAVED.append(os.path.basename(path))
    import matplotlib.pyplot as plt
    plt.close(fig)
    return os.path.basename(path)
