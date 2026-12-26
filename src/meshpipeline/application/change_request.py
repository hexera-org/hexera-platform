# Responsibility: Turn "Request a change" on a delivered mesh (marks on the model plus words) into a requirement of a new run of the same part.
# Boundaries: pure readers and builders - the route owns the transaction and the dispatch; the reply is written by agents/intake/change_reply.
# Collaborates with: cad/face_map (the upload's own faces), application/face_pick (the session's face map), contracts/user_notes (the note), application/dispatch_contract (the new run's payload).
"""A CHANGE ASKED ON A DELIVERED MESH IS A REQUIREMENT, AND IT REBUILDS (docs/RULES.md VER-9..VER-12).

The person marks spots on the finished mesh, types what they want, and sends it. When the words ask for a
change ("finer here", "2 mm on this hole") it is a mesh requirement for a NEW run of the same part, exactly
like a message sent with faces picked at the plan step (NOTE-17): each mark is tied to the CAD face(s) under
it through the upload's own face map, the words become one more of the user's notes carrying those faces,
and the new run keeps everything the finished run had (its dispatch payload: the confirmed setup, the saved
settings as read then, every earlier note). The reviewer does not decide whether the change happens; it
reviews the new mesh afterwards with the change in its brief.

Words that only doubt the mesh ("this looks bad, look again") ask for a second look, not a change: they keep
the reviewer's re-inspection of the same mesh (VER-11).
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from meshpipeline.application.change_start import (  # noqa: F401 - moved there, text unchanged; part of this module's names
    CHANGE_BRIEF_HEAD,
    _notes_name_engine,
    _words,
    brief_line,
    change_fields,
    change_note,
    delivered_engine,
    review_fields,
)
from meshpipeline.application.change_told import (  # noqa: F401 - moved there, text unchanged; part of this module's names
    KIND_ASK,
    KIND_CANNOT,
    KIND_CHANGE,
    KIND_REVIEW,
    ON_THE_CARD,
    READ_BY_RUN,
    READ_SAID,
    REST_OF_MESH,
    REST_SAID,
    SIZE_STEP_COARSER,
    SIZE_STEP_FINER,
    ChangeFacts,
    _plain,
    _plain_review,
    _said_with_its_place,
    card_rows,
    joined_bodies,
    plain_reply,
    said_in_chat,
    started_reply,
)

# VER-9: a change asked on a delivered mesh is a requirement of a new run, never a review of the old one
# VER-10: each mark is tied to the CAD face(s) under it, in the upload's own frame and unit
# VER-11: words that only doubt the mesh keep the reviewer's re-inspection, with marks it can show
# VER-12: the reply to a change request is written by the model, under the plan step's guard


# VER-mark25: a layer or cell-shape ask at a spot is met on these flow meshes: on cfMesh by the step on the built mesh
# beside the mesher (engines/mark_rework.rework_beside_mesher), on Opus's hex core, snappy and Netgen by Opus, who
# reads the mark's words on its own run; on any other flow mesh it is said before the run, and when it is all that
# was asked nothing is rebuilt (a "thinner first layer here" came back unchanged after a 7.8-minute rebuild, 10 Dec)
REWORK_ENGINES = frozenset({"bodyfit", "cfmesh", "netgen", "snappy"})
#: the asks met on the built mesh (a size is met by the mesher as it meshes; a look is a second look)
BUILT_MESH_KINDS = ("quality", "layers")

#: VER-17: the new run is made from the upload; when the file is no longer kept nothing can start, and this is said
UPLOAD_GONE = ("The file this run was made from is no longer kept, so no new run can start from it: a change needs "
               "the file uploaded again.")

#: VER-18: an accepted mesh is judged again against the bar the person stated; nothing is rebuilt
ACCEPT_REPLY = ("On Proceed the same mesh is checked again against what you said is good enough for your study, and "
                "the result says what the check finds. Nothing is rebuilt.")

#: a face other than the one under the mark is meant only when the whole face is about the mark's size: the
#: wall of a hole or a fillet inside the circle, never a large face that merely passes under it
SMALL_FACE_SHARE = 4.0
#: the most faces one request ties (face_pick.MAX_PICKS, the plan step's own cap)
MAX_FACES = 20

# VER-any1: with "rebuild", any words that are not plainly a doubt or a question about the mesh start a change run -
# no list of words decides what counts as a change (application/mark_asks.plainly_doubt)
# words that name ONE place, in the singular (NOTE-21's sense)
_ONE_PLACE = re.compile(r"\b(?:this|that|the)\s+(?:\w+\s+)?(?:hole|bore|fillet|edge|face|notch|corner|spot|area|"
                        r"region|slot|boss|rib|wall|groove|chamfer)\b(?!s)", re.I)


def is_change(comment: Any) -> bool:
    """VER-9 / VER-11 / VER-any1, decided in code from the words: ANY words are a requirement of a new run (the run's
    own readers read them: sizes, counts, shell / solid / hex, leaving a body out, element order, the analysis...),
    except words that only doubt the mesh, ask for a second look or ask a question about it ("this looks wrong", "look
    again", "why is it so coarse here?"), and no words at all - those are a review. A doubt that also names a change
    ("I think it should be a shell") is a change."""
    from meshpipeline.application import mark_asks as MA

    words = _words(comment)
    return bool(words) and not MA.plainly_doubt(words)


#: VER-9 / PLAN-fea-36: "finer" / "coarser" with no number, on a change request - the one step against the size the
#: delivered mesh had at the marked faces
_FINER_WORDS = re.compile(r"\b(?:finer|refine\w*|denser|smaller|more elements|more cells)\b", re.I)
_COARSER_WORDS = re.compile(r"\b(?:coarser|coarsen\w*|bigger|larger|fewer elements|fewer cells)\b", re.I)


def size_step(comment: Any) -> str:
    """What a change request's words do to the size at the marked faces, in a few plain words: "finer" with no
    number halves what the delivered mesh had there, "coarser" doubles it (PLAN-fea-36 on a change request); a typed
    size (a number) is the size asked, said by its own words - "" then, and for words that set no size."""
    words = _words(comment)
    if not words or re.search(r"\d", words):
        return ""
    if _FINER_WORDS.search(words):
        return SIZE_STEP_FINER
    if _COARSER_WORDS.search(words):
        return SIZE_STEP_COARSER
    return ""


def one_place_words(comment: Any) -> bool:
    """The words name one place in the singular ("this hole", "that edge")."""
    return bool(_ONE_PLACE.search(_words(comment)))


# ------------------------------------------------------------------------------------- marks -> faces ----
@dataclass(frozen=True)
class MarkFaces:
    """One mark, tied: the faces it means ({id, label, sig}), the face right under it first. `faces` empty when
    the mark is on no face of the part (off the part, on a cut through it)."""

    ordinal: int
    faces: tuple[dict, ...] = ()
    radius_m: float = 0.0

    @property
    def tied(self) -> bool:
        return bool(self.faces)


def _point(flag: Mapping) -> tuple[float, float, float] | None:
    try:
        p = (float(flag["x"]), float(flag["y"]), float(flag["z"]))
    except (KeyError, TypeError, ValueError):
        return None
    return p if all(math.isfinite(v) for v in p) else None


def radius_of(flag: Mapping, *, span_factor: float) -> float:
    """The mark's radius in metres: the viewer sends `span` = its radius times the span factor
    (apps/console/public/static/js/viewer/viewer.js placeMarker, settings VIEWER_FLAG_SPAN_FACTOR)."""
    try:
        span = float(flag.get("span") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(span) or span <= 0 or span_factor <= 0:
        return 0.0
    return span / span_factor


def _near_faces(fm, p, r: float) -> dict[int, float]:
    """Face index -> its nearest distance to p (map metres), for every face that comes within r of p."""
    import numpy as np

    from meshpipeline.cad import face_map as FM

    if r <= 0 or not len(fm.tris):
        return {}
    xyz = fm.xyz.astype(float)
    a, b, c = (xyz[fm.tris[:, k]] for k in range(3))
    q = np.asarray(p, dtype=float)
    lo = np.minimum(np.minimum(a, b), c) - r
    hi = np.maximum(np.maximum(a, b), c) + r
    near = np.nonzero(np.all((lo <= q) & (q <= hi), axis=1))[0]
    if not len(near):
        return {}
    closest = FM._closest_on_triangles(q, a[near], b[near], c[near])
    dist = np.linalg.norm(closest - q, axis=1)
    out: dict[int, float] = {}
    for t, d in zip(near, dist, strict=True):
        if d <= r:
            k = int(fm.label[t])
            out[k] = min(out.get(k, math.inf), float(d))
    return out


def resolve_marks(fm, flags: Sequence[Mapping], *, scale: float = 1.0, span_factor: float) -> list[MarkFaces]:
    """VER-10: each mark tied to the CAD face(s) under it. A mark's point is in the delivered mesh's frame, in
    metres (contracts/mesh_units: every delivered mesh is in metres, in the part's own frame); the face map is in
    the skin's metres when it was made, and `scale` is the skin's unit now over the map's (face_pick.current), so
    the point is divided by it exactly as a click on the stage is (cad/face_map.face_at). The face right under the
    point is always meant; another face within the mark's radius is meant too when the whole face is about the
    mark's size (the wall of the hole the circle is drawn round, a fillet inside it) - a big face that only passes
    under the circle is not. A mark on no face (off the part, or on a cut face inside it) ties nothing."""
    from meshpipeline.cad import face_map as FM

    out: list[MarkFaces] = []
    s = float(scale) if scale and math.isfinite(scale) and scale > 0 else 1.0
    for i, flag in enumerate(flags, 1):
        p = _point(flag)
        r_m = radius_of(flag, span_factor=span_factor)
        picked = picked_faces(fm, flag, scale=s)
        if picked:
            # VER-mark5: faces the person PICKED on the finished mesh are the faces - never re-guessed from the point
            out.append(MarkFaces(i, tuple(picked), r_m))
            continue
        if p is None or fm is None:
            out.append(MarkFaces(i, (), r_m))
            continue
        q = tuple(v / s for v in p)          # the map's own metres
        r_map = r_m / s
        normal = flag.get("normal") if isinstance(flag.get("normal"), (list, tuple)) else None
        under = FM.face_at(fm, p, normal, scale=s)
        near = _near_faces(fm, q, r_map)
        if under is None and near:
            # the point sits just off the skin (a shell's mid-surface, a cell centre on a curved wall): the
            # nearest face inside the circle is the one under it
            under = min(near, key=lambda k: near[k])
        if under is None:
            out.append(MarkFaces(i, (), r_m))
            continue
        chosen = [under]
        r_mm = r_map * 1000.0
        for k in sorted(near, key=lambda k: near[k]):
            if k != under and float(max(fm.extent_mm[k])) <= SMALL_FACE_SHARE * 2.0 * r_mm:
                chosen.append(k)
        faces = tuple({"id": fm.names[k], "label": FM.label(fm, k), "sig": FM.signature(fm, k, scale=s)}
                      for k in chosen)
        out.append(MarkFaces(i, faces, r_m))
    return out


# CHAT-llm13: a change asked in the chat goes as one mark per picked face, as the Changes box sends a picked face


def flags_of_picked(faces: Sequence[Mapping], *, span_factor: float, limit: int = 20) -> list[dict]:
    """CHAT-llm13: the marks a change asked in the chat sends - one per face the message carries, as the Changes box
    sends a picked face: the face itself (taken as picked, VER-mark5), and where it is from its signature (centre and
    normal in the delivered mesh's metres, a radius from its area) only to ring it on screen. Pure."""
    out: list[dict] = []
    for f in list(faces or ())[:limit]:
        if not isinstance(f, Mapping) or not f.get("id"):
            continue
        sig = _sig if isinstance(_sig := f.get("sig"), Mapping) else {}
        try:
            c = [float(v) for v in sig.get("centroid_m") or ()]
        except (TypeError, ValueError):
            c = []
        if len(c) != 3 or not all(math.isfinite(v) for v in c):
            c = [0.0, 0.0, 0.0]
        flag: dict[str, Any] = {"x": c[0], "y": c[1], "z": c[2],
                                "faces": [{"id": str(f["id"])[:128], "label": str(f.get("label") or "")[:120]}]}
        try:
            area = float(sig.get("area_m2") or 0.0)
        except (TypeError, ValueError):
            area = 0.0
        if area > 0 and math.isfinite(area) and span_factor > 0:
            flag["span"] = math.sqrt(area / math.pi) * span_factor
        n = sig.get("normal")
        if isinstance(n, (list, tuple)) and len(n) == 3:
            try:
                flag["normal"] = [float(v) for v in n]
            except (TypeError, ValueError):
                pass
        out.append(flag)
    return out


# VER-mark5: a face picked on the finished mesh (flag.faces) is taken as picked when it is on the part's own face list


def picked_faces(fm, flag: Mapping, *, scale: float = 1.0) -> list[dict]:
    """VER-mark5: the faces a mark carries as PICKED ({id, label}), each found on the upload's own face map by its name
    and given its label and signature there; a name the map does not have is left out (never guessed). [] when the
    mark picked none or there is no map."""
    from meshpipeline.cad import face_map as FM

    raw = flag.get("faces") if isinstance(flag, Mapping) else None
    if fm is None or not isinstance(raw, (list, tuple)):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for f in raw[:MAX_FACES]:
        fid = str((f.get("id") if isinstance(f, Mapping) else f) or "").strip()
        if not fid or fid in seen or fid not in fm.names:
            continue
        seen.add(fid)
        k = fm.names.index(fid)
        out.append({"id": fid, "label": FM.label(fm, k), "sig": FM.signature(fm, k, scale=scale)})
    return out


def faces_of(marks: Sequence[MarkFaces]) -> list[dict]:
    """Every face the marks tie, once each, in mark order, at most MAX_FACES."""
    seen: set[str] = set()
    out: list[dict] = []
    for m in marks:
        for f in m.faces:
            if f["id"] not in seen and len(out) < MAX_FACES:
                seen.add(f["id"])
                out.append(dict(f))
    return out


def separate_spots(marks: Sequence[MarkFaces]) -> int:
    """How many separate places the tied marks are on: marks that share a face are one place (two marks round
    the same hole), marks with no face in common are two."""
    groups: list[set[str]] = []
    for m in marks:
        if not m.tied:
            continue
        ids = {f["id"] for f in m.faces}
        touching = [g for g in groups if g & ids]
        for g in touching:
            ids |= g
            groups.remove(g)
        groups.append(ids)
    return len(groups)


# ------------------------------------------------------------------------------------- the new run ----
def changed_from(payload: Mapping | None, own_id: str = "") -> str | None:
    """RESULT-8: the finished run a CHANGE run (VER-9: change_payload, the route's "Finer here" / words that ask a
    change) was made from: the last of its notes stamped `change_of` (this change's own notes are added after the
    earlier ones), when the last change line of its brief names that same run - so a fresh run whose notes still carry
    an earlier change's stamp is never taken for a change. None when it is no change run. Pure."""
    import re

    p = payload if isinstance(payload, Mapping) else {}
    stamps = [str(n.get("change_of") or "") for n in p.get("user_notes") or () if isinstance(n, Mapping)]
    of = next((s for s in reversed(stamps) if s), "")
    heads = re.findall(re.escape(CHANGE_BRIEF_HEAD) + r"([0-9a-fA-F-]{1,8})\)", str(p.get("review_brief_txt") or ""))
    if not of or not heads or not of.startswith(heads[-1]) or of == str(own_id or ""):
        return None
    return of


def change_payload(parent_payload: Mapping, *, job_id: str, note: Mapping | None = None, brief: str,
                   notes: Sequence[Mapping] = (), engine: str = "") -> dict:
    """VER-9: the new run's dispatch payload - the finished run's own payload (the confirmed setup, the saved
    settings as read then, every earlier note), with this note (or these notes, one per mark: VER-mark3) added and the
    change in the review brief. Nothing else changes: the purpose, the patches, the unit and the fingerprint the
    approval bound stay. VER-mark6: `engine` - the engine that DELIVERED the finished run - is the engine the new run
    starts with, so the rest of the mesh keeps its treatment (a note that names another engine still wins: the run's
    typed override reads the notes)."""
    from meshpipeline.application.dispatch_contract import build

    return build(**change_fields(parent_payload, job_id=job_id, note=note, brief=brief, notes=notes, engine=engine))


def mark_notes(flags: Sequence[Mapping], marks: Sequence[MarkFaces], asks: Sequence[Any], *, of_job_id: str,
               span_factor: float) -> list[dict]:
    """VER-mark1 / VER-mark3: one note per mark that asks something - its own words (or the words its button stands for),
    its own faces, and the mark itself (centre, radius, normal, the typed ask) - so each ask is read and met on its
    own faces. A mark on no face still carries its centre and radius: the run can act on the spot itself."""
    from meshpipeline.application import mark_asks as MA
    from meshpipeline.contracts import user_notes as UN

    out: list[dict] = []
    for i, (flag, ask) in enumerate(zip(flags, asks, strict=False), 1):
        if ask is None:
            # words at a mark that speak of the whole mesh ("finer overall"): a whole-mesh note, never dropped
            own = " ".join(str(flag.get("note") or "").split())
            if own:
                out.append(UN.make(own[:UN.MAX_NOTE_CHARS], source=UN.SOURCE_CONSOLE, change_of=str(of_job_id or "")))
            continue
        m = marks[i - 1] if i - 1 < len(marks) else MarkFaces(i)
        d = ask.as_dict() if isinstance(ask, MA.MarkAsk) else dict(ask)
        words = str(d.get("words") or "").strip() or (MA.plain(d) + " here")
        p = _point(flag)
        mark = {"ordinal": i, "center_m": list(p) if p else None, "radius_m": radius_of(flag, span_factor=span_factor),
                "normal": flag.get("normal"), "ask": d, "picked": bool(flag.get("faces"))}
        out.append(UN.make(words[:UN.MAX_NOTE_CHARS], source=UN.SOURCE_CONSOLE, faces=[dict(f) for f in m.faces],
                           change_of=str(of_job_id or ""), mark=mark))
    return out


def review_payload(parent_payload: Mapping, *, job_id: str, user_dispute: Mapping, brief: str) -> dict:
    """VER-18: a second look's dispatch payload - the finished run's own payload, exactly as a change's is (the
    confirmed setup, the saved settings as read then, every typed note and picked face, the count), with the
    dispute added and the review brief as amended. Before (dev, 26 Nov: 8b79fdb2 -> 31e51296) it was a fresh payload
    of the intake fields alone: the rebuild after the second look dropped "3mm global cell size", "2 mm on this face"
    and "finer in/around the holes" and meshed at the saved 6 mm."""
    from meshpipeline.application.dispatch_contract import build

    return build(**review_fields(parent_payload, job_id=job_id, user_dispute=user_dispute, brief=brief))


def asks_change(flags: Sequence[Mapping], comment: Any) -> bool:
    """VER-9 / VER-mark2: whether a request on a delivered mesh is a change (a new run with the ask as a requirement)
    rather than a second look - its words ask a change, or a mark carries an ask other than "look". The route and the
    lab's replay of a real request both ask this one function (api/v1/simulation.dispute_job)."""
    from meshpipeline.application import mark_asks as MA

    flags = list(flags or ())
    asks = MA.for_flags(flags, comment)
    if is_change(comment) or any(a is not None and a.kind != "look" for a in asks):
        return True
    # VER-any1: a mark's own words about the whole mesh ("finer overall" typed at a mark) are a change too
    return any(a is None and is_change((f or {}).get("note")) for f, a in zip(flags, asks, strict=False))


def cannot_here(asks: Sequence[Any], *, engine: str, flow: bool) -> list[dict]:
    """VER-mark25: [{"mark", "asked"}] for each ask at a mark that this kind of mesh cannot make on its built cells (a
    layer or cell-shape ask on a flow mesh whose runner has no step for it), in mark order. [] on a mesh that can, on a
    solid or shell mesh (its own steps), or when the mesh is not known (the run says what came of it)."""
    from meshpipeline.application import mark_asks as MA

    if not flow or not engine or engine in REWORK_ENGINES:
        return []
    out: list[dict] = []
    for i, a in enumerate(asks, 1):
        for sub in MA.asks_of(a) if a is not None else ():
            if sub.get("kind") in BUILT_MESH_KINDS:
                out.append({"mark": i, "asked": MA.plain(sub)})
    return out


def nothing_else_asked(flags: Sequence[Mapping], asks: Sequence[Any], cannot: Sequence[Mapping], comment: Any) -> bool:
    """VER-mark25: whether every ask of the request is one this mesh cannot make at a spot - then no run starts. A mark
    whose words speak of the whole mesh, a size ask, or shared words that ask a change of their own (a note of their
    own in the new run, as request_notes makes it) are other work, and the run goes ahead for them."""
    from meshpipeline.application import mark_asks as MA

    if not cannot or not flags:
        return False
    n_cannot = len(cannot)
    n_all = sum(len(MA.asks_of(a)) if a is not None else 0 for a in asks)
    if n_all != n_cannot:
        return False
    if any(a is None and " ".join(str((f or {}).get("note") or "").split()) for f, a in zip(flags, asks, strict=False)):
        return False
    words = str(comment or "")
    return not (words.strip() and not MA.uses_shared(list(flags)) and is_change(words))


def request_notes(flags: Sequence[Mapping], marks: Sequence[MarkFaces], comment: Any, faces: Sequence[Mapping], *,
                  of_job_id: str, span_factor: float) -> list[dict]:
    """VER-9 / VER-mark1 / VER-mark3: the notes a change request adds to the new run - one note per mark (its own ask on
    its own faces), the shared words a note of their own only when every mark had words or a button of its own (else
    they ARE those marks' asks); with no mark, the words as one note carrying the faces the marks tie. The route and
    the lab's replay of a real request both make the notes here (api/v1/simulation._change_request)."""
    from meshpipeline.application import mark_asks as MA

    words = str(comment or "")
    if not flags:
        return [change_note(words, list(faces), of_job_id=of_job_id)]
    notes = mark_notes(list(flags), list(marks), MA.for_flags(list(flags), words), of_job_id=of_job_id,
                       span_factor=span_factor)
    if words.strip() and not MA.uses_shared(list(flags)) and is_change(words):
        notes.append(change_note(words, [], of_job_id=of_job_id))
    return notes


def marks_of(marks: Sequence[MarkFaces]) -> list[dict]:
    """VER-18: each tied mark's faces ({ordinal, faces: [{id, label, sig}]}), carried in the dispute so the rebuild
    after the second look can make the mesh finer there (engines/marked_spots)."""
    return [{"ordinal": m.ordinal, "faces": [dict(f) for f in m.faces]} for m in marks if m.tied]


def upload_gone(parent) -> bool:
    """VER-17: the file the finished run was made from was removed after its retention period (its source row
    keeps the record, the bytes are gone), so a new run of it cannot start."""
    return getattr(getattr(parent, "geometry_source", None), "purged_at", None) is not None


def minutes_of(started, ended) -> int | None:
    """The finished run's time in whole minutes (at least 1), or None when it is not known."""
    try:
        secs = (ended - started).total_seconds()
    except Exception:  # noqa: BLE001 - an unknown time is said as unknown
        return None
    return max(1, round(secs / 60.0)) if secs > 0 else None


# ------------------------------------------------------------------------------------- what is said ----



#: VER-mark13: the routes and asks that change a spot marked by a click INSIDE the spot (a ball on its face); any other
#: changes the whole face the spot lies on, and says so before the run and in the result
SPOT_ENGINES = frozenset({"bodyfit"})


def spot_whole_face(flags: Sequence[Mapping], marks: Sequence, asks: Sequence, *, payload: Mapping) -> list[str]:
    """VER-mark13: the faces (plain words) of spots marked by a click whose ask this route can only make on the whole
    face - a shell; a solid asked coarser; a flow mesher other than the body-fitted one. [] when every spot is sized in
    the spot (or no mark is a spot)."""
    from meshpipeline.engines.fea_review import FEA_PURPOSE
    fea = str(payload.get("purpose") or "") == FEA_PURPOSE
    shell = fea and str(payload.get("mesh_as") or "").lower() in ("shell", "mixed")
    engine = str(payload.get("mesh_engine") or "")
    out: list[str] = []
    for f, m, a in zip(flags, marks, asks, strict=False):
        kind = getattr(a, "kind", None)
        if kind not in ("finer", "coarser", "size") or (isinstance(f, Mapping) and f.get("faces")):
            continue                                     # not a size ask, or faces picked: the face IS the ask
        if fea and not shell and kind != "coarser":
            continue
        if not fea and engine in SPOT_ENGINES:
            continue
        for face in getattr(m, "faces", ())[:1]:
            out.append(_plain(face))
    return list(dict.fromkeys(out))




__all__ = ["flags_of_picked", "delivered_engine", "mark_notes", "picked_faces",
           "ACCEPT_REPLY", "BUILT_MESH_KINDS", "KIND_ASK", "KIND_CANNOT", "KIND_CHANGE", "KIND_REVIEW", "MAX_FACES",
           "REWORK_ENGINES", "cannot_here", "nothing_else_asked", "SIZE_STEP_COARSER", "SIZE_STEP_FINER",
           "SMALL_FACE_SHARE", "UPLOAD_GONE",
           "CHANGE_BRIEF_HEAD", "ChangeFacts", "MarkFaces", "brief_line", "changed_from",
           "change_note", "change_payload", "faces_of", "is_change", "marks_of", "minutes_of", "one_place_words",
           "plain_reply", "radius_of", "resolve_marks", "review_payload", "said_in_chat", "separate_spots", "size_step",
           "upload_gone"]
