# Responsibility: The pure words and decisions of a redirect: the repair catalogue in words, its names and limits
#   for a consent, the bounded pieces of a prompt, the interpreter's prompt and its reading of the model's answer.
# Owns: nothing new. Moved here unchanged from cad/repair/catalogue_words.py, agents/repair_review/_wire.py and
#   agents/repair_review/interpreter.py, which import it back; the consent flags are read there, never here.
# Boundaries: no settings, no model, no store: every input is an argument (rust/repair-redirect-rs ports it).
from __future__ import annotations

import json

#: The operation that answers a periodic-surface mesh failure (CAD_REPAIR_SPLIT_CLOSED_FACES).
SPLIT_CLOSED = "split_closed_faces"
#: The operation that answers an edge-through-face mesh failure (CAD_REPAIR_FRAGMENT_BODIES).
FRAGMENT = "fragment_bodies"
#: The operation that answers an overlapping-facets mesh failure (CAD_REPAIR_REBUILD_FACE).
REBUILD = "rebuild_face"
#: The operation that closes a face's open wire, moving vertices (CAD_REPAIR_CLOSE_WIRE_GAPS).
CLOSE_GAPS = "close_wire_gaps"
#: The operation that refines the faces of a sub-mesh-size gap (CAD_REPAIR_RESOLVE_SUB_MESH_GAP).
RESOLVE_GAP = "resolve_sub_mesh_gap"

_BASE = (
    "- fix_small_edges: merge edges too short to keep",
    "- fix_small_faces: sweep away sliver faces too small to keep "
    "(it reports the removed faces' own area; rebuilding their neighbours can move the surface "
    "much further, so claim the MEASURED delta)",
    "- fix_face_boundary: repair a face whose boundary is broken or open",
    "- sew_faces: stitch faces that should share an edge",
    "- fill_planar_hole: cap a flat hole",
    "- fill_nonplanar_hole: cap a small curved hole with a constrained patch",
    "- heal_self_intersections: re-trim only the faces the kernel says cross each other",
    "- fix_shape_global: run the whole-shape healing pass",
)


def catalogue_lines(split_closed_faces: bool, fragment_bodies: bool, rebuild_face: bool,
                    close_wire_gaps: bool, resolve_sub_mesh_gap: bool) -> str:
    """`catalogue_words.catalogue_text` for the given consent: one line per catalogued operation."""
    lines = list(_BASE)
    if split_closed_faces:
        lines.append(f"- {SPLIT_CLOSED}: split a closed (periodic) face - a full cylinder, cone, "
                     "sphere or torus with one seam - in two so the mesher can wrap it; only for a "
                     "2D-stage periodic-surface failure on a located face")
    if fragment_bodies:
        lines.append(f"- {FRAGMENT}: make two touching bodies share their contact faces so the "
                     "volume mesh is conformal there; declined when the bodies overlap; only for a 3D-stage "
                     "edge-through-face failure on a located face, in a part with more than one "
                     "solid")
    if rebuild_face:
        lines.append(f"- {REBUILD}: re-trim one face from its own boundary on the same surface, "
                     "when the surface mesher reports overlapping facets on it; only for a 2D-stage "
                     "overlapping-facets failure on a located face")
    if close_wire_gaps:
        lines.append(f"- {CLOSE_GAPS}: close the gaps in one face's open boundary wire by merging "
                     "its loose vertices, moving each by at most the run's tolerance; only for a "
                     "2D-stage open-loop failure or a wire gap on a located face")
    if resolve_sub_mesh_gap:
        lines.append(f"- {RESOLVE_GAP}: when two faces of one solid do NOT touch but sit closer "
                     "than the mesh size (a clash whose clash_kind is \"gap\", i.e. measured "
                     "apart beyond the touching margin; usually a thin wall), split them along "
                     "their own iso-curves so the default mesh follows the curvature; moves no "
                     "surface and never closes the gap; for an edge-through-face or "
                     "overlapping-facets failure on a located face, not for a clash whose faces "
                     "touch or cross (that is a real intersection)")
    return "\n".join(lines)


def catalogue_names(split_closed_faces: bool, fragment_bodies: bool, rebuild_face: bool,
                    close_wire_gaps: bool, resolve_sub_mesh_gap: bool) -> tuple[str, ...]:
    """`_wire.catalogue` for the given consent."""
    return ("fix_small_edges", "fix_small_faces", "fix_face_boundary", "sew_faces",
            "fill_planar_hole", "fill_nonplanar_hole", "heal_self_intersections",
            "fix_shape_global", *((SPLIT_CLOSED,) if split_closed_faces else ()),
            *((FRAGMENT,) if fragment_bodies else ()),
            *((REBUILD,) if rebuild_face else ()),
            *((CLOSE_GAPS,) if close_wire_gaps else ()),
            *((RESOLVE_GAP,) if resolve_sub_mesh_gap else ()))


def limits_words(rebuild_face: bool, close_wire_gaps: bool) -> str:
    """`_wire.catalogue_limits` for the given consent."""
    rebuild = (", re-trim one face from its own boundary on the same surface when the mesher "
               "reports overlapping facets on it" if rebuild_face else "")
    if close_wire_gaps:
        rebuild += (", close a face's open wire by moving its loose vertices together by at most "
                    "the run's tolerance")
    # THE CLOSING SENTENCE MUST NOT DENY WHAT THE LINE ABOVE OFFERS: with the closure admitted,
    # "cannot move geometry" would contradict it, so it names the one bounded move instead.
    beyond = ("beyond those slivers and that bounded vertex move it cannot move, redraw or delete "
              "geometry, change dimensions, or edit the part by hand" if close_wire_gaps else
              "beyond those slivers it cannot move, redraw or delete geometry, change dimensions, "
              "or edit the part by hand")
    return (
        "the repair catalogue can only merge small edges, sweep away a few measured sliver faces, "
        "fix a face boundary, sew faces, fill a planar hole, cap a small curved hole with a "
        "constrained patch, re-trim only the faces the kernel says cross each other"
        f"{rebuild}, or run a whole-shape fix; {beyond}")


def parse_object(text: str) -> dict | None:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


MEASURE_KEYS_MAX = 12
TEXT_MAX = 300


def clip_text(value: object, limit: int = TEXT_MAX) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def clip_measurements(measurements: dict | None) -> dict:
    """The measurements, bounded: at most MEASURE_KEYS_MAX keys, long values clipped."""
    out: dict = {}
    for key, value in list((measurements or {}).items())[:MEASURE_KEYS_MAX]:
        out[str(key)[:60]] = value if isinstance(value, (int, float, bool)) else clip_text(value, 80)
    return out


def tried_of(members: list[dict]) -> list[str]:
    return sorted({str(t) for m in members
                   for t in ((m.get("measurements") or {}).get("tried") or [])})[:10]


def story_of(items: list[dict], stopped_because: str = "") -> dict:
    """A short story of the part: how many defects of each code are waiting, and why the run stopped."""
    counts: dict[str, int] = {}
    for item in items:
        code = item.get("defect_code")
        if code:
            counts[str(code)] = counts.get(str(code), 0) + 1
    story: dict = {"defects_by_code": dict(sorted(counts.items(), key=lambda kv: -kv[1])[:10])}
    if stopped_because:
        story["run_stopped_because"] = clip_text(stopped_because, 60)
    return story


def interpreter_system(catalogue_text: str) -> str:
    """`interpreter.INTERPRETER_SYSTEM` for the catalogue's words."""
    return (
        "you translate an engineer's note about how to repair one defect in a CAD part into a "
        "repair directive. the only operations that exist are:\n"
        f"{catalogue_text}\n"
        "reply with one JSON object and nothing else. if the note maps onto one operation: "
        '{"kind": "directive", "op": "<catalogue name>", "scope": "item" or "group", '
        '"playback": "<one lowercase sentence restating what you will try>"}. use scope "group" '
        "only if the engineer says all of them or every one. if the note asks for anything else, "
        'such as moving, redrawing or deleting geometry, or changing dimensions: {"kind": '
        '"refusal", "reason": "<lowercase sentence naming what cannot be done>"}.')


def interpreter_user(text: str, item: dict, group: list[dict], stopped_because: str = "") -> str:
    """The interpreter's user message: the note, the defect and its group, bounded."""
    user = json.dumps({
        "note": clip_text(text, 600), "defect_code": item.get("defect_code") or "",
        "entity": f"{item.get('entity_type')}#{item.get('entity_index')}",
        "measurements": clip_measurements(item.get("measurements")),
        "tried": tried_of([item]),
        "message": clip_text(item.get("message")),
        "current_proposal": item.get("proposal"), "group_size": len(group),
        "story": story_of(group or [item], stopped_because)}, default=str)
    return user


def refusal(reason: str) -> dict:
    """`interpreter._refusal`, as the fields of an Interpretation."""
    return {"kind": "refusal", "reason": reason, "playback": reason}


def honest(reason: object, limits: str) -> str:
    text = " ".join(str(reason or "").split())
    if not text:
        text = "i could not turn that into a repair"
    return f"{text}; {limits}"


def judged(reply: dict | None, item: dict, group: list[dict], catalogue: tuple[str, ...] | list[str],
           limits: str) -> dict:
    """What `interpreter._interpret` makes of the model's reply: the fields of an Interpretation."""
    if reply is None:
        return refusal(honest("i could not read a clear answer from the model", limits))
    if reply.get("kind") != "directive":
        return refusal(honest(reply.get("reason"), limits))
    op = str(reply.get("op") or "")
    if op not in catalogue:
        return refusal(honest(f"{op or 'that'} is not a repair operation i have", limits))
    scope = "group" if reply.get("scope") == "group" else "item"
    members = group if scope == "group" else [item]
    targets = [m["fingerprint"] for m in members if m.get("fingerprint")]
    if not targets:
        return refusal(honest("that defect has no identity i can target", limits))
    playback = " ".join(str(reply.get("playback") or "").split()) or (
        f"i will try {op} on {'every defect in this group' if scope == 'group' else 'this defect'}")
    return {
        "kind": "directive", "playback": playback, "op": op, "scope": scope, "targets": targets,
        "defect_code": str(item.get("defect_code") or ""),
        "defect_fingerprint": str(item.get("fingerprint") or ""),
        "item_id": str(item.get("id") or item.get("item_id") or "")}


__all__ = ["CLOSE_GAPS", "FRAGMENT", "MEASURE_KEYS_MAX", "REBUILD", "RESOLVE_GAP", "SPLIT_CLOSED", "TEXT_MAX",
           "catalogue_lines", "catalogue_names", "clip_measurements", "clip_text", "honest", "interpreter_system",
           "interpreter_user", "judged", "limits_words", "parse_object", "refusal", "story_of", "tried_of"]
