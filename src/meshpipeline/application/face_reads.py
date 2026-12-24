# Responsibility: WHAT A SEND READS OF THE SESSION'S FACE MAP, AS DATA (split out of application/face_pick, text
#   unchanged; face_pick imports these back): which kept face map a stored check names (which_map, early_name), the
#   skin's unit over the map's (scale_of), the picked faces read against the map (verified) and the line a send is
#   refused with (refused); with the data wrappers rust/face-reads-rs ports.
# Owns: FACT_KEY, OBJECT_NAME, MAX_PICKS, early_name, which_map, scale_of, verified, refused; the wrappers
#   map_object, scale_data, dropped_data, refused_line.
# Boundaries: pure - no store, no session, no clock (face_pick reads the store and calls these).
"""The face map's reads a message or a send-back makes, as data (see application/face_pick)."""
from __future__ import annotations

from typing import Any

#: The check's facts key that says a face map is kept: {"token", "faces", "triangles", "basis"}.
FACT_KEY = "face_map"
OBJECT_NAME = "faces.npz"
#: Picks allowed on one message or note.
MAX_PICKS = 20


def early_name(sha256: str) -> str:
    """NOTE-17b (render first, 11 Dec): the file the scout keeps the face map of an upload under, before any naming -
    named by the upload's own digest, so a map is only ever read for the bytes it was built from. "" with no digest."""
    sha = str(sha256 or "")
    return f"faces_{sha[:16]}.npz" if len(sha) >= 16 else ""


def which_map(stored: dict) -> tuple[str, str] | None:
    """Which kept face map a stored check reads, as (its cache token, its object name), or None when it kept none.
    Pure: current's choice (split out of it, text unchanged)."""
    facts = stored.get("facts") or {}
    kept = facts.get(FACT_KEY)
    if isinstance(kept, dict) and kept.get("token"):
        return str(kept["token"]), OBJECT_NAME
    # NOTE-17b (render first): no naming yet - the part is on screen and nothing was said. The scout kept the
    # upload's face map by itself, so a click picks a face before the first word
    name = early_name(str((stored.get("source") or {}).get("sha256") or "")) \
        if isinstance(stored.get("source"), dict) else ""
    return (name, name) if name else None


def scale_of(facts: dict, fm) -> float:
    """The skin's unit over the map's: the check's facts' unit now over the one the map was made in. Pure (split out
    of current, text unchanged)."""
    now = float(facts.get("scale_to_m") or fm.scale_to_m or 1.0)
    return now / fm.scale_to_m if fm.scale_to_m > 0 else 1.0


def verified(fm, scale: float, names: dict, faces: list) -> tuple[list[dict], list[str]]:
    """verify's reading of the picked faces against a face map already read (None: the session kept none), `scale`
    and the parts' `names` as verify reads them. Pure (split out of verify, text unchanged)."""
    from meshpipeline.cad import face_map as FM

    kept: list[dict] = []
    dropped: list[str] = []
    seen: set[str] = set()
    for f in list(faces or [])[:MAX_PICKS]:
        fid = str((f or {}).get("id") or "") if isinstance(f, dict) else str(getattr(f, "id", "") or "")
        said = str((f or {}).get("label") or fid) if isinstance(f, dict) else str(getattr(f, "label", "") or fid)
        if not fid or fid in seen:
            continue
        seen.add(fid)
        if fm is None or fid not in fm.names:
            dropped.append(said)
            continue
        k = fm.names.index(fid)
        kept.append({"id": fid, "label": FM.label(fm, k, names), "sig": FM.signature(fm, k, scale=scale)})
    return kept, dropped


def refused(dropped: list[str]) -> str:
    """The one plain line a message or note is refused with when a face picked with it is not on the model."""
    names = [str(d) for d in dropped if str(d)] or ["A picked face"]
    shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    if len(names) == 1:
        return f"{shown} is not on the model. Click the face on the model again, then send."
    return f"{shown} are not on the model. Click the faces on the model again, then send."


# ------------------------------------------------------------------------------------------ the data wrappers ----
def map_object(check: Any) -> str | None:
    """The object name (beside the check: face_pick.object_key) of the face map a stored check names, as
    face_pick.current reads it (`read_check(...) or {}`, then which_map); None when it names none."""
    got = which_map(check or {})
    return got[1] if got else None


def scale_data(check: Any, map_scale: float) -> float:
    """face_pick.current's scale for a face map made in `map_scale` (FaceMap.scale_to_m) under the stored check
    `check`: scale_of of the check's facts, read as current reads them."""
    from types import SimpleNamespace

    stored = check or {}
    facts = stored.get("facts") or {}
    return scale_of(facts, SimpleNamespace(scale_to_m=float(map_scale)))


def dropped_data(names: list[str] | None, faces: Any) -> list:
    """The labels verified drops of the picked `faces` against a face map of these face `names` (None: the session
    kept none): the faces not on the map, as sent. (What verified keeps of the others - the map's label and
    signature - is not read here; on a face map as cad/face_map.to_bytes writes it, they cannot raise.)"""
    import numpy as np

    from meshpipeline.cad import face_map as FM

    fm = None
    if names is not None:
        f = len(names)
        fm = FM.FaceMap(xyz=np.zeros((0, 3), np.float32), tris=np.zeros((0, 3), np.int32),
                        label=np.zeros(0, np.int32), names=[str(n) for n in names], kind=[""] * f,
                        radius_mm=np.full(f, np.nan), area_m2=np.zeros(f), centroid_m=np.zeros((f, 3)),
                        normal=np.zeros((f, 3)), extent_mm=np.zeros((f, 2)), flat=np.zeros(f, bool),
                        scale_to_m=1.0, basis="cad")
    _kept, dropped = verified(fm, 1.0, {}, faces)
    return dropped


def refused_line(dropped: Any) -> str:
    """refused, for any value the caller passes."""
    return refused(dropped)


__all__ = ["dropped_data", "map_object", "refused_line", "scale_data"]
