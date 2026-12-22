# Responsibility: A STORED VIEW AS THE WORKSPACE SERVES IT (contract workspace-v1, 8.6): the measures' families, the new
#   measures merged beside today's, and the groups of patches (`regions`) a page can show or hide.
# Boundaries: payload to payload, plain data; it measures nothing and reads no file.
# Collaborates with: render/surface_extras.py (which re-exports it and takes the measures on the worker),
#   api/v1/workspace/surface.py (serves it), render/grid_payload.py (the thinned view), render/spread_records.py (units).
from __future__ import annotations

from collections.abc import Mapping, Sequence

#: the new per-face metrics (contract workspace-v1, 8.6), each packed as "<key>_b64" per patch
NEW_FACE_METRICS = ("first_layer_mm", "y_plus_est", "layers", "cad_gap_mm", "size")

#: millimetres per one of each length unit a payload may be in
MM_PER = {"m": 1000.0, "cm": 10.0, "mm": 1.0, "um": 1.0e-3, "in": 25.4, "ft": 304.8}


def mm_per(unit: str | None) -> float:
    """Millimetres per one of the payload's length unit (metres when it does not say)."""
    return MM_PER.get(str(unit or "m").strip().lower(), 1000.0)


#: where the worker keeps the new metrics' metadata (beside today's `metrics`, never in it)
WS_METRICS = "workspace_metrics"


def tag_families(fields: dict) -> None:
    """Every metric says which ramp it reads: the new size-type ones "size", everything else (today's shape
    measures) "shape". Only adds the key; never changes one that is there."""
    for key, md in (fields.get("metrics") or {}).items():
        if isinstance(md, dict) and "family" not in md:
            md["family"] = "size" if key in NEW_FACE_METRICS else "shape"


def for_workspace(surface: Mapping) -> dict:
    """The stored payload in the workspace contract's shape (8.6): the new metrics merged into `metrics`, every metric
    with its `family`. A copy - the stored payload is never changed."""
    out = dict(surface or {})
    qf = out.get("quality_fields")
    if not isinstance(qf, Mapping):
        return out
    qf = dict(qf)
    # the further measures (render/quality_metrics.MORE) are served one at a time, never in the payload loaded whole
    from meshpipeline.render.quality_metrics import MORE
    qf.pop(MORE, None)
    metrics = {k: dict(v) if isinstance(v, Mapping) else v for k, v in (qf.get("metrics") or {}).items()}
    for k, v in (qf.pop(WS_METRICS, None) or {}).items():
        if isinstance(v, Mapping):
            metrics[k] = dict(v)
    qf["metrics"] = metrics
    tag_families(qf)
    out["quality_fields"] = qf
    return out


def _is_domain(name: str, kind: str = "", own: Sequence[str] = ()) -> bool:
    """A side of the flow domain, not of the part: by its role, by its name, or named so by the run itself."""
    n, k = str(name).strip().lower(), str(kind or "").strip().lower()
    return k in _DOMAIN or n in _DOMAIN or n in {str(o).strip().lower() for o in own if o}


is_domain_side = _is_domain

#: patch roles that are openings (the flow's ends), by the payload's patch `type`
_OPENINGS = ("inlet", "outlet", "opening", "inflow", "outflow", "pressure_outlet", "velocity_inlet")
_DOMAIN = ("farfield", "far_field", "symmetry", "symmetryplane", "ground", "slip", "freestream")


def regions_of(surface: Mapping | None) -> list[dict]:
    """The payload's groups (contract 8.6 `regions`): every opening its own ("opening"), every wall patch a part
    ("part"), a multi-region mesh's named regions ("zone"), an FEA plan's named face groups ("named_faces"). Only
    patches the payload draws; the domain's own sides are no group. [] when there is nothing to group."""
    surf = surface or {}
    drawn = [p for p in surf.get("patches") or () if isinstance(p, Mapping) and p.get("name")]
    names = {str(p["name"]) for p in drawn}
    out: list[dict] = []
    untyped: list[str] = []
    for p in drawn:
        name, kind = str(p["name"]), str(p.get("type") or "").strip().lower()
        if p.get("encloses_domain") or _is_domain(name, kind):
            continue
        if kind in _OPENINGS or "inlet" in kind or "outlet" in kind:
            out.append({"name": name, "kind": "opening", "patches": [name]})
        elif kind == "wall":
            out.append({"name": name, "kind": "part", "patches": [name]})
        elif not kind:
            untyped.append(name)
    if untyped and not any(r["kind"] == "part" for r in out):
        # an FEA solid's faces carry no flow role: they are one part, every CAD face in it
        out.insert(0, {"name": "part", "kind": "part", "patches": untyped})
    for part in surf.get("parts") or ():
        if not isinstance(part, Mapping):
            continue
        meta = part.get("metadata")
        meta = meta if isinstance(meta, Mapping) else {}
        kind = str(part.get("kind") or "")
        pats = [str(x) for x in (meta.get("patches") or part.get("patches") or []) if str(x) in names]
        name = str(part.get("label") or part.get("name") or meta.get("name") or "").strip()
        if not name or not pats:
            continue
        if kind == "region":
            out.append({"name": name, "kind": "zone", "patches": pats})
        elif kind in ("named_faces", "group"):
            out.append({"name": name, "kind": "named_faces", "patches": pats})
    seen, uniq = set(), []
    for r in out:
        key = (r["name"], r["kind"])
        if key not in seen:
            seen.add(key)
            uniq.append(r)
    return uniq


def with_regions(surface: Mapping) -> dict:
    """The payload as the workspace serves it: the contract's metrics (for_workspace) and `regions` (computed from its
    own patches and parts when the worker did not add them)."""
    surface = for_workspace(surface)
    if "regions" not in surface:
        surface["regions"] = regions_of(surface)
    return surface


__all__ = ["MM_PER", "NEW_FACE_METRICS", "WS_METRICS", "for_workspace", "is_domain_side", "mm_per", "regions_of",
           "tag_families", "with_regions"]
