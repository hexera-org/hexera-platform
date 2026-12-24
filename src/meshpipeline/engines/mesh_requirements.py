# Responsibility: Read the MESH REQUIREMENTS a user wrote in their notes into one closed, typed set - sizes (a global size, the shortest and longest edge, growth, a wall thickness), the element kind, and quality limits (a measure, a shape, a direction, a target, the share of elements allowed past it and the outer limit none may pass) - checked by rules, with everything else the user wrote about the mesh kept as "not applied" and told. One reading serves every route; the flow fields (a cell count, boundary layers, a size at the walls or in a named place, the flow numbers a y+ needs) are read the same way (NOTE-10).
# Boundaries: the model only fills declared fields from a quote of the user's own words; every number must be in that quote, every unit is the user's, every direction and range is checked here. It writes no mesher setting. A model that is off, slow, wrong or down never fails a run: its saved reading for these same words, else nothing applied, and said. With no words to read no model is asked and the set is empty. What a route does with the set is the route's (the shell mesh: engines/shell_requirements.py).
# Collaborates with: contracts/model_inference (the builder route; contracts/decision_cache keys and replays the round), contracts/user_notes (the notes, word for word), cad/part_words.notes_text (the words read), engines/fea_driver.py (asks once per run), engines/shell_requirements.py (limits in force, asked against delivered).
"""THE MESH REQUIREMENTS IN THE USER'S NOTES (docs/RULES.md NOTE-7..9).

The model answers with ONE `mesh_requirements` call:

    {"stated_unit": "mm" | "cm" | "m" | "in" | "um" | "none",
     "sizes": [{"what": "global" | "min_edge" | "max_edge" | "growth" | "thickness",
                "value": 10, "unit": "mm" | ... | "x_global" | "none", "quote": "Global Mesh Size = 10 mm"}],
     "element_kind": [{"what": "quads_only" | "triangles_only" | "max_triangle_percent" | "linear" | "quadratic"
                             | "free_mesh" | "no_washers" | "structured",
                       "value": 0, "quote": "no triangles"}],
     "limits": [{"measure": "warpage", "shape": "quad" | "tria" | "tet" | "cell" | "any", "direction": "max" | "min",
                 "target": 15, "allowed_percent": 1, "outer": 30, "has_outer": true,
                 "quote": "Warpage < 15° (1% between 15° and 30° is acceptable)"}],
     "other": [{"quote": "...", "kind": "mesh" | "elsewhere" | "not_mesh"}],
     # NOTE-10, the flow fields (read on every route):
     "counts": [{"what": "target" | "ceiling" | "floor", "value": 8000000, "quote": "max 8 million cells"}],
     "layers": [{"what": "count" | "first_height" | "total_thickness" | "growth" | "y_plus", "value", "unit", "quote"}],
     "local": [{"where": "the wing", "what": "size" | "finer" | "coarser", "value", "unit", "quote"}],
     "physics": [{"what": "velocity" | "length" | "kinematic_viscosity" | "reynolds" | "air" | "water", "value",
                  "unit", "quote"}]}

and the rules turn it into the set every route reads (`requirements`):

    {"sizes": {"global_mm", "min_edge_mm", "max_edge_mm", "growth", "thickness_mm", "near_wall_mm"},  # None: not asked
     "kind": {"shell": "quads" | "triangles" | None, "tria_percent_max": None | p, "order": None | "linear" | "quadratic",
              "structure": "free" | "no_washers" | "structured" (only when said),
              "feature_detail": "strict" | "low" | "medium" | "high" (only when said, SHMESH-149)},
     "cells": {"target", "ceiling", "floor"},                                              # a cell or element count
     "layers": {"count", "first_mm", "total_mm", "growth", "y_plus"},                      # the boundary layers
     "local": [{"id", "where", "what", "mm", "quote"}],                                    # sizes in one named place
     "physics": {"velocity_ms", "length_m", "nu_m2s", "reynolds", "fluid"},                # context for a y+, never asked
     "limits": [{"id", "measure", "shape", "op": "<=" | ">=", "target", "share", "outer": None | x, "quote"}],
     "rows": [{"id", "field", "quote", "asked"}]}                                          # one per requirement, in plain words

NOTE-7  the reading: one strict-schema call, every entry checked - the quote is the user's own words, every number
        is in the quote, the unit is the one the user states (mm, cm, m, inch, micron; a multiple of the global
        size; none stated: the unit the notes give once for all, else millimetres, said), the direction is the
        measure's own, the outer limit lies past the target, ranges are sane, two entries for one thing keep the
        LATEST written (the earlier one is not told back as a fault), a number the user names as the one being
        replaced ("3 layers instead of 8") is no request, the shortest edge is not over the longest. What fails is
        dropped and told in plain words.
NOTE-8  what fits no field is "not applied" and told; never silently dropped. A clause that asks nothing (no
        quantity, no mesh term, nothing named: "the rest looks good"), or only asks for restraint about the mesh's
        size as a whole with nothing to measure it by ("try not to overdo it with the number of cells"), is not a
        requirement and is not told.
NOTE-9  no words: no model call and an empty set; no answer and none saved: an empty set, and said.
NOTE-10 the flow fields of the same reading (a count, layers, a size at the walls, sizes in a place, three more flow
        measures, the flow's numbers for a y+), checked the same way; every flow engine applies them
        (engines/cfd_requirements.py), the solid and shell routes say what each is there.
NOTE-11 a shell element kind written in a few fixed phrases ("triangles only", "tri mesh", "Shell elements: triangles",
        "use triangles for shells", "no triangles", "all quads") that the model put in no field is read by the rules
        from the user's own line - never against a kind the model did read. A share of triangles carries a number:
        the model's alone.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import math
import re
from collections.abc import Iterable, Mapping

from meshpipeline.contracts import mesh_controls as _MC
from meshpipeline.contracts.ask_words import (  # noqa: F401 - re-exported: its callers read them here
    _ONE_MM,
    _ONLY_THERE,
    plain_size_mm,
    says_whole_mesh,
)
from meshpipeline.contracts.event_stream import StaleExecutionPublish
from meshpipeline.contracts.run_outcome import (  # noqa: F401 - these keep their old address too
    DEFAULT_LEAD,
    DEFAULT_LEADS,
)
from meshpipeline.contracts.solver_limits import AT_PART as _SOLVER_AT_PART
from meshpipeline.engines.notes_question import (  # noqa: F401 - moved there unchanged; read here as before
    _STRICT_TARGETS,
    COUNTS,
    KINDS,
    LAYERS,
    LOCAL,
    MAX_CHARS,
    MEASURES,
    MESH_KINDS,
    OTHER_KINDS,
    PHYSICS,
    SHAPES,
    SIZE_UNITS,
    SIZES,
    SPEEDS,
    STRICT_ANGLES,
    STRICT_GROUPS,
    STRICT_SIZES,
    STRICTNESS,
    SYSTEM,
    TOOL,
    UNITS_MM,
    _args_of,
    _choice,
    _key,
    messages_for,
    tool,
)
from meshpipeline.engines.notes_rules import (  # noqa: F401 - moved there unchanged; read here as before
    _AMOUNT,
    _AMOUNT_WORDS,
    _AROUND_WORDS,
    _BOUND_WORDS,
    _CHANGE_WORDS,
    _COUNT,
    _COUNTED,
    _DASHES,
    _ENDS_SANE,
    _FILLER_WORDS,
    _FRACTION,
    _FROM_TO,
    _MARKER,
    _MESH_AS,
    _MESH_TERMS,
    _MESH_WORDS,
    _MULT,
    _NO_KIND,
    _NOMINAL,
    _NOMINAL_RESCUE,
    _NOMINAL_UNITS,
    _NOMINAL_VALUE,
    _NOT_MESH_HINTS,
    _NOTE_MARKS,
    _NUM,
    _NUMBER_WORDS,
    _OPENER_WORDS,
    _PERCENT,
    _PREFER_QUADS,
    _QUAD,
    _RANGE_WORDS,
    _RELATIVE_WORDS,
    _REPLACED,
    _RESTRAINT_WORDS,
    _SAID_QUADS,
    _SAID_TRIANGLES,
    _SCI,
    _TRIA,
    _UNIT_AFTER,
    _WORDS,
    COUNT_RANGE,
    FEATURE_LEVELS,
    FEATURE_WORDS,
    FLOW,
    GROWTH_PERCENT_MAX,
    GROWTH_RANGE,
    GUIDANCE_LEAD,
    GUIDANCE_WORDS,
    KIND_WORDS,
    LAYER_COUNT_MAX,
    LAYER_GROWTH_RANGE,
    MAX_ALLOWED_PERCENT,
    MULTIPLE_RANGE,
    NO_LIMIT_WORDS,
    NO_SETTING_MATCHES,
    NOT_HERE_LEAD,
    NOT_MESH_DEFAULT,
    NOT_MESH_LEAD,
    PATTERNS,
    PREFERRED_WORDS,
    QUOTE_ALIKE,
    SIZE_RANGE_MM,
    UNREAD_WORDS,
    Y_PLUS_RANGE,
    _check,
    _count,
    _count_words,
    _counts,
    _f,
    _flow_fields,
    _from_to_replaced,
    _g,
    _in_quote,
    _kind_by_words,
    _kind_said,
    _later,
    _layer_words,
    _left_over,
    _length_mm,
    _local_words,
    _locate,
    _nominal_sizes,
    _norm,
    _notes_unit,
    _numbers,
    _occurrences,
    _opener,
    _own_unit,
    _percent_growth,
    _quads_held_strictly,
    _quoted,
    _relative_only,
    _replaced_only,
    _restraint,
    _rows_of,
    _sci,
    _seq,
    _short,
    _size_words,
    _squash,
    _squash_gaps,
    _strict_members,
    _unit_beside,
    _unmarked,
    _written_at,
    apply_strictness,
    asks_nothing,
    check,
    counts_before_in,
    empty,
    instead_for,
    kind_in_words,
    kind_words,
    limit_words,
    not_applied_line,
    not_mesh_words,
    notes_text,
    prefers_quads,
    read_by_turn_before,
    replaced_numbers,
    section,
    strictness_words,
)

logger = logging.getLogger(__name__)

RULE_READ = "NOTE-7"
RULE_NOT_APPLIED = "NOTE-8"
RULE_NOTHING = "NOTE-9"
RULE_TOLD = "NOTE-12"           # every ask is told back: applied, nearest, not applied, or not a mesh setting
#: the reading as the workspace keeps it, for the steps that mesh in a process of their own (engines/shell_run,
#: engines/mixed_run): written when the notes ask for something, removed when they do not
FILE = "mesh_requirements.json"
#: how long the one reading may take before nothing is applied (the same as the other FEA decision)
TIMEOUT_S = 180.0
MIN_WAIT_S = 20.0


def wanted(state: Mapping) -> bool:
    """NOTE-9: asked only when the user left words to read."""
    return bool(notes_text(state).strip())


def sees_pictures() -> bool:
    """Whether this step's model route declares vision (NOTE-16): only then is it shown the user's pictures."""
    from meshpipeline.agents.builder.settings import BUILDER_ROUTE
    from meshpipeline.contracts.model_routing import Capability
    return Capability.MULTIMODAL in BUILDER_ROUTE.required_capabilities


#: ("in" and "m" are words too - "10 in the flange" - so those two are the model's to read, never read off here)


def is_empty(req: Mapping | None) -> bool:
    """Whether a requirement set asks for nothing a route applies (None, {} or empty())."""
    r = req or {}
    return (not any(v is not None for v in (r.get("sizes") or {}).values())
            and not any(v is not None for v in (r.get("kind") or {}).values()) and not r.get("limits")
            and not any(v is not None for v in (r.get("cells") or {}).values())
            and not any(v is not None for v in (r.get("layers") or {}).values()) and not r.get("local")
            and not r.get("controls") and not r.get(WHOLE_CHANGE)
            # CFDREQ-64: boundary layers typed with faces picked
            and not r.get("layers_local"))


# #
# NOTE-17: what is typed with faces picked on the model is for those faces
# #
RULE_PICKED = "NOTE-17"


def picked_where(faces) -> str:
    """The place as the user saw it, in the face picker's own words: "the face you picked (the round face, Ø15 mm)";
    a face known only by its id is not named ("the face you picked")."""
    from meshpipeline.cad.part_words import face_said
    faces = list(faces or ())
    said = [w for w in (face_said(str(f.get("label") or "")) for f in faces) if w]
    head = "the face you picked" if len(faces) == 1 else f"the {len(faces)} faces you picked"
    return f"{head} ({'; '.join(said[:3])}{'; ...' if len(said) > 3 else ''})" if said else head


def spot_where(faces) -> str:
    """A spot marked by a click, as the user saw it: "the place you marked (on the curved face, 876 × 545 mm)"."""
    from meshpipeline.cad.part_words import face_said
    said = [w for w in (face_said(str(f.get("label") or "")) for f in faces or ()) if w]
    return f"the place you marked (on {said[0]})" if len(said) == 1 else "the place you marked"


def _is_spot(notes, ordinal: int) -> bool:
    from meshpipeline.contracts.user_notes import mark_of
    for n in notes or ():
        m = mark_of(n) if isinstance(n, Mapping) else None
        if m and int(m.get("ordinal") or 0) == ordinal:
            return not m.get("picked")
    return False


def _carrying(notes) -> list[tuple[str, list]]:
    # the note's own words and (NOTE-22) the earlier words its click answers
    from meshpipeline.contracts.user_notes import said
    return [(_squash(said(n)), list(n.get("faces") or ()))
            for n in notes or () if isinstance(n, Mapping) and n.get("faces")]


def _faces_in(carrying: list[tuple[str, list]], quote, notes=None) -> list | None:
    q = _squash(str(quote or ""))
    hit = next((f for text, f in carrying if len(q) >= 2 and q in text), None)
    if hit is not None or notes is None:
        return hit
    owner = owner_note(quote, notes)
    return list(owner.get("faces") or ()) if owner is not None else None


#: NOTE-34: a quote the reader paraphrased (a typo mended, two sentences joined, a word dropped) still belongs to the
#: note it was read from: the note with faces that holds this share of its words and every one of its numbers
OWNER_SHARE = 0.75
_TOKEN = re.compile(r"[a-z]{3,}|\d+(?:[.,]\d+)?")


def _tokens(text) -> set[str]:
    return {t.replace(",", ".") for t in _TOKEN.findall(str(text or "").lower())}


def owner_note(quote, notes) -> Mapping | None:
    """NOTE-34: the own note sent with faces picked that the reading's `quote` was read from - word for word, else the
    one holding OWNER_SHARE of its words and all its numbers (the reader mends typos and joins sentences: "selected"
    for "sslected" is still the pick's) - or None. Never a mark's note (scope_marks owns those). Pure."""
    from meshpipeline.contracts.user_notes import mark_of, said
    cands = [n for n in notes or () if isinstance(n, Mapping) and n.get("faces") and not mark_of(n)]
    q = _squash(str(quote or ""))
    hit = next((n for n in cands if len(q) >= 2 and q in _squash(said(n))), None)
    if hit is not None:
        return hit
    qt = _tokens(quote)
    nums = {t for t in qt if t[0].isdigit()}
    if len(qt) < 2:
        return None
    best, share = None, 0.0
    for n in cands:
        nt = _tokens(said(n))
        s = len(qt & nt) / len(qt)
        if nums <= nt and s > share:
            best, share = n, s
    return best if share >= OWNER_SHARE else None


def change_of(quote, notes) -> str:
    """VER-9: the finished run the own note whose words hold `quote` was asked on ("Request a change"), or ""."""
    from meshpipeline.contracts.user_notes import said
    q = _squash(str(quote or ""))
    return next((str(n.get("change_of") or "") for n in notes or ()
                 if isinstance(n, Mapping) and n.get("faces") and len(q) >= 2 and q in _squash(said(n))), "")


def faces_for(quote, notes) -> list | None:
    """NOTE-17: the faces picked with the own note whose words hold `quote` - the match bind_picks makes - or None.
    `notes` as bind_picks takes them."""
    return _faces_in(_carrying(notes), quote, notes)


def flow_sizes_picked_faces(engine: str) -> bool:
    """NOTE-17: whether a FLOW engine sizes a picked face on its own triangles - cfMesh does on its 2D route
    (engines/cfd_requirements.cfmesh_picked, CFDREQ-34); snappyHexMesh, built by the engineer's route, sizes the whole
    wall only; the others tell it with the next best (VER-12 says so up front). VER-mark7: the body-fitted / hex-core
    engine too (engines/bodyfit/mark_sizing)."""
    return str(engine or "").strip().lower() in ("cfmesh", "bodyfit")


# NOTE-43 (11 Dec, F13): WORDS TYPED WITH A PICK THAT SIZE THE BODY the picked faces lie on - "this part at 3 mm",
# "these two bodies", the body's own name ("the block") - the one way a size typed with faces picked reaches more than
# those faces. Anything else typed with a pick ("all of these at 3mm") is for the faces only, on one part or many: the
# bodies the faces lie on keep the whole mesh's size. Words naming faces ("this part's faces") stay the faces'.
_BODY_WORDS = re.compile(r"\b(?:th(?:is|at|ese|ose)|the|whole|entire|both|each|every|all(?:\s+of)?(?:\s+the)?)\s+"
                         r"(?:(?:whole|entire|two|three|four)\s+)?(?:parts?|bod(?:y|ies)|components?|solids?|pieces?)\b",
                         re.I)
_FACE_WORDS = re.compile(r"\b(?:faces?|surfaces?|sides?|areas?|regions?)\b", re.I)


def says_body(quote, names: Iterable[str] = ()) -> bool:
    """NOTE-43: whether words typed with faces picked size the BODY: a body word, or one of the
    bodies' own names (`names`, "Y_Panel" read as "y panel"), and no face word. Pure."""
    words = _norm(str(quote or ""))
    if not words or _FACE_WORDS.search(words):
        return False
    if _BODY_WORDS.search(words):
        return True
    plain = " " + re.sub(r"[^\w]+", " ", words.replace("_", " ")) + " "
    for n in names or ():
        n = " ".join(re.sub(r"[^\w]+", " ", str(n or "").casefold().replace("_", " ")).split())
        if len(n) >= 3 and f" {n} " in plain:
            return True
    return False


def one_per_pick(req: dict) -> dict:
    """NOTE-43: one ask per pick - the reader may read "all of these at 3mm" sent with three faces picked as three
    asks, each bound to all three faces (F13, 11 Dec: the faces listed three times, three areas planned). A local
    entry with the same faces, kind and size as one before it is the same ask: dropped, with its row. In place."""
    if not isinstance(req, dict):
        return req
    seen: set = set()
    gone: set = set()
    kept = []
    for e in req.get("local") or []:
        if isinstance(e, Mapping) and e.get("faces") and not e.get("mark"):
            key = (tuple(sorted(str(f) for f in e["faces"])), str(e.get("what") or "size"),
                   None if e.get("mm") is None else round(float(e["mm"]), 9))
            if key in seen:
                gone.add(str(e.get("id")))
                continue
            seen.add(key)
        kept.append(e)
    if gone:
        req["local"] = kept
        req["rows"] = [r for r in req.get("rows") or [] if not (isinstance(r, Mapping) and r.get("field") == "local"
                                                                and str(r.get("id")) in gone)]
    return req


def picked_for(quote, notes) -> list | None:
    """NOTE-17, THE ONE RULE the run (bind_picks) and the checklist (application/part_matches.with_faces) both use:
    words in a note sent with faces picked are for those faces - whatever place the words name - unless they say
    the whole mesh. The faces, or None."""
    return None if says_whole_mesh(quote) else faces_for(quote, notes)


#: VER-mark16: the requirements' key for a step of the whole mesh's size asked on a delivered mesh (whole_change)
WHOLE_CHANGE = "whole_change"
#: ...the routes whose planners apply it (engines/fea_requirements.whole_sizes)
WHOLE_CHANGE_ROUTES = ("fea",)


def whole_change(req: dict, not_applied: list[str], notes) -> list[str]:
    """VER-mark16: a note asked on a delivered mesh ("Request a change") with no mark and no picked faces, whose words
    step the WHOLE mesh with no number ("make the mesh a bit finer overall"), is a requirement like any other: req
    gets {WHOLE_CHANGE: {scale, change_of, quote}} - the share of the size the last mesh had, every size of the plan
    scaled by it on the routes that read it (engines/fea_requirements.whole_sizes) - unless the reading already set a
    size for the whole mesh. The note's words are taken off `not_applied` (returned). In code, never the model."""
    from meshpipeline.application.mark_asks import whole_scale
    from meshpipeline.contracts.user_notes import mark_of, said
    if not isinstance(req, dict) or (req.get("sizes") or {}).get("global_mm") is not None:
        return list(not_applied or [])
    left = list(not_applied or [])
    for n in notes or ():
        if not isinstance(n, Mapping) or not n.get("change_of") or n.get("faces") or mark_of(n):
            continue
        words = said(n)
        f = whole_scale(words)
        if f is None:
            continue
        req[WHOLE_CHANGE] = {"scale": float(f), "change_of": str(n["change_of"]), "quote": words[:200]}
        w = _squash(words)
        left = [q for q in left if not (_squash(str(q)) and _squash(str(q)) in w)]
        # VER-mark20: "a bit" in "a bit finer overall" is the size of the step, not how strict a limit is - a reading
        # of it as a strictness made the result say "your note set no limit, so nothing in the mesh changed" beside
        # the change it made (dev, 10 Dec)
        req["strictness"] = [e for e in req.get("strictness") or []
                             if not (isinstance(e, Mapping) and quote_in(e.get("quote"), [w]))]
    return left


def bind_picks(req: dict, notes, *, cells: bool = False) -> dict:
    """NOTE-17: a size or a refinement typed in a note (or a chat message kept as one) sent with faces picked on the
    model is for THOSE faces (picked_for). A place entry gets the faces, whatever place its words name ("here", "the
    bore"); a global size typed with a pick becomes a size on those faces, never the global size; words that say the
    whole mesh are left as written. Done in code from the note that carries the faces - the model is never asked which face "here" is.
    `notes`: the user's own notes (contracts/user_notes.own_notes), each with its `faces` [{id, label, sig}]."""
    if isinstance(req, dict):
        scope_marks(req, notes, cells=cells)
    carrying = _carrying(notes)
    if not carrying or not isinstance(req, dict):
        return req

    def faces_of(quote, where: str = "") -> list | None:
        # NOTE-34: a place entry is the pick's unless ITS OWN place words say the whole mesh - a quote holding two asks
        # ("1 mm here and 5 mm on the rest of the part") is split by the reader's entries, never by the quote's words
        whole = says_whole_mesh(where) if str(where or "").strip() else says_whole_mesh(quote)
        return None if whole else _faces_in(carrying, quote, notes)

    def bind(e: dict, faces: list) -> None:
        # VER-mark24: a spot marked by a click is "the place you marked", never "the face you picked" (case 6, 10 Dec)
        where = spot_where(faces) if e.get("mark") and _is_spot(notes, int(e["mark"])) else picked_where(faces)
        # the signatures go with the ids: the run re-checks each face is still the one picked (cad/face_map.same_face)
        e.update(where=where, faces=[str(f.get("id")) for f in faces], labels=[str(f.get("label") or "") for f in faces],
                 sigs=[f.get("sig") for f in faces], rule=RULE_PICKED)
        for r in req.get("rows") or ():
            if r.get("id") == e.get("id"):
                r["field"] = "local"
                r["asked"] = _local_words(where, str(e.get("what") or "size"), e.get("mm"), cells=cells)

    req.setdefault("local", [])
    # VER-mark36: a mark's entry takes the faces on that mark's own note - never the first note whose words
    # hold its quote (two marks with the same words each keep their own faces)
    mark_notes = {int(m.get("ordinal") or 0): n for _t, n, m in _marked(notes)}
    for e in req["local"]:
        k = int(e.get("mark") or 0)
        if k in mark_notes:
            n = mark_notes[k]
            where = str(e.get("where") or "")
            whole = says_whole_mesh(where) if where.strip() else says_whole_mesh(e.get("quote"))
            faces = None if whole else (list(n.get("faces") or ()) or None)
            job = str(n.get("change_of") or "") if faces else ""
        else:
            faces = faces_of(e.get("quote"), str(e.get("where") or ""))
            job = change_of(e.get("quote"), notes) if faces else ""
        if faces:
            bind(e, faces)
            # VER-9: words asked on a delivered mesh ("Request a change") carry the run they were asked on
            if job:
                e["change_of"] = job
    sizes = req.get("sizes") or {}
    if sizes.get("global_mm") is not None:
        r = next((r for r in req.get("rows") or () if r.get("field") == "global"), None)
        faces = faces_of(r["quote"]) if r else None
        if r and faces and any(x.get("faces") and owner_note(x.get("quote"), notes) is owner_note(r["quote"], notes)
                         and x.get("mm") is not None and abs(float(x["mm"]) - float(sizes["global_mm"])) > 1e-9
                         for x in req["local"]):
            faces = None                 # NOTE-34: the same note's here-ask has its own size: this one is the rest
        if r and faces:
            e = {"id": r["id"], "where": "", "what": "size", "mm": float(sizes["global_mm"]), "quote": r["quote"]}
            sizes["global_mm"] = None
            req["local"].append(e)
            bind(e, faces)
    _picked_floor(req, notes, bind, cells=cells)
    _picked_kinds(req, notes, bind, cells=cells)
    return one_per_pick(req)


#: NOTE-34: ANYTHING TYPED WITH A PICK IS FOR THE PICK - a longest edge, a shortest edge, a quality limit, a growth
#: rate, elements through the wall, layers, the element order or kind - never the whole mesh. A longest edge there is
#: a size on those faces (the one thing the planners place on faces); the rest no mesher places on some faces only, so
#: it is NOT applied to the whole mesh either: told not met, with the way on. Only words that point at the pick count
#: ("here", "these", "the selected faces", "this hole") - "growth 1.2" typed beside a pick stays the whole mesh's.
RULE_PICK_OWNS_ALL = "NOTE-34"
_POINTS_AT_PICK = re.compile(
    r"\b(?:here|these|those|s+e?l+e?ct\w*|pick(?:ed|s)?|click(?:ed)?|highlight\w*|"
    r"this\s+(?:face|area|region|spot|edge|hole|fillet|bore|surface|wall|corner|place|feature|part))\b", re.I)
#: the field of a row so moved: what it was, never applied anywhere (engines/*_requirements report it, unplaced_row)
NOT_PLACED = "not_placed:"
NOT_PLACED_WHY = ("this mesh cannot set that on some faces only, so it was not applied - and not applied to the whole "
                  "mesh either; a value asked for the whole mesh applies everywhere")


def _unset(req: dict, row: Mapping) -> bool:
    """Take the setting of one row off the whole mesh; False when the row is no such setting."""
    f, rid = str(row.get("field") or ""), row.get("id")
    sizes, kind, layers = req.get("sizes") or {}, req.get("kind") or {}, req.get("layers") or {}
    if f in ("min_edge", "growth", "near_wall"):
        key = {"min_edge": "min_edge_mm", "growth": "growth", "near_wall": "near_wall_mm"}[f]
        if sizes.get(key) is None:
            return False
        sizes[key] = None
    elif f.startswith("limit:"):
        req["limits"] = [x for x in req.get("limits") or [] if not (isinstance(x, Mapping) and x.get("id") == rid)]
    elif f.startswith("control:"):
        c = dict(req.get("controls") or {})
        if c.pop(f.split(":", 1)[1], None) is None:
            return False
        req["controls"] = c
    elif f in ("linear", "quadratic"):
        kind["order"] = None
    elif f in ("quads_only", "triangles_only"):
        kind["shell"] = None
    elif f == "max_triangle_percent":
        kind["tria_percent_max"] = None
    elif f.startswith("layers:"):
        key = f.split(":", 1)[1]
        key = {"first_height": "first_mm", "total": "total_mm"}.get(key, key)
        if layers.get(key) is None:
            return False
        layers[key] = None
    else:
        return False
    return True


def _picked_kinds(req: dict, notes, bind, *, cells: bool) -> None:
    """NOTE-34 (RULE_PICK_OWNS_ALL), after the sizes are bound. A flow mesh's own lanes are left as they are (a flow
    engine sizes picked faces itself, CFDREQ-34): this is the solid's and the shell's."""
    if cells:
        return
    sizes = req.get("sizes") or {}
    for r in list(req.get("rows") or ()):
        f, quote = str(r.get("field") or ""), str(r.get("quote") or "")
        if f in ("global", "local") or f.startswith(("cells:", NOT_PLACED)) or r.get("mark") or r.get("proposed"):
            continue
        if r.get("from", "notes") != "notes" or says_whole_mesh(quote) or not _POINTS_AT_PICK.search(quote):
            continue
        owner = owner_note(quote, notes)
        if owner is None:
            continue
        faces = list(owner.get("faces") or ())
        if f == "max_edge" and sizes.get("max_edge_mm") is not None:
            # the longest edge asked there: the size on those faces (an element at the size is at or under it)
            e = {"id": r["id"], "where": "", "what": "size", "mm": float(sizes["max_edge_mm"]), "quote": quote,
                 "rule": RULE_PICK_OWNS_ALL}
            sizes["max_edge_mm"] = None
            req.setdefault("local", []).append(e)
            bind(e, faces)
            # the row is the local entry's: measured on those faces, never as a cap on the whole mesh
            r["field"], r["rule"] = "local", RULE_PICK_OWNS_ALL
            r["asked"] = f"{str(r.get('asked') or quote).rstrip('.')} on {picked_where(faces)}"
            continue
        if _unset(req, r):
            r["asked"] = f"{str(r.get('asked') or quote).rstrip('.')} on {picked_where(faces)}"
            r["field"] = NOT_PLACED + f
            r["rule"] = RULE_PICK_OWNS_ALL


def unplaced_row(field: str) -> dict | None:
    """NOTE-34: the report row of an ask typed with a pick that no mesher places on some faces only: not met, why and
    the way on. None for any other field."""
    if not str(field or "").startswith(NOT_PLACED):
        return None
    return {"applied": False, "met": None, "delivered": f"not applied - {NOT_PLACED_WHY}"}


#: NOTE-32: one plain size typed with faces picked is a size on those faces whether or not the reading made an entry
#: of it - the pick is where, the number is what, and neither needs a model (the floor under the reading, as a mark's
#: typed ask is under it, VER-mark3)
RULE_PICKED_FLOOR = "NOTE-32"


def _picked_floor(req: dict, notes, bind, *, cells: bool) -> None:
    from meshpipeline.contracts.user_notes import mark_of, said
    for n in notes or ():
        if not isinstance(n, Mapping) or not n.get("faces") or mark_of(n):
            continue                     # (a mark's own ask has its own floor, scope_marks)
        words = said(n)
        text = _squash(words)
        if not text or says_whole_mesh(words):
            continue
        held = any(e.get("faces") and _squash(str(e.get("quote") or "")) and
                   (_squash(str(e.get("quote") or "")) in text) for e in req.get("local") or ())
        mm = plain_size_mm(str(n.get("text") or words))
        if held or mm is None:
            continue
        rid = f"p{len(req.get('local') or []) + 1}"
        e = {"id": rid, "where": "", "what": "size", "mm": mm, "quote": " ".join(str(words).split())[:300],
             "rule": RULE_PICKED_FLOOR}
        req["local"].append(e)
        req.setdefault("rows", []).append({"id": rid, "field": "local", "asked": "", "quote": e["quote"]})
        bind(e, list(n["faces"]))
        # the same words read as a size somewhere else on the whole mesh are the pick's now, not both
        sizes = req.get("sizes") or {}
        for key in ("global_mm", "min_edge_mm", "max_edge_mm"):
            if sizes.get(key) is not None and abs(float(sizes[key]) - mm) < 1e-9:
                row = next((r for r in req.get("rows") or () if r.get("id") != rid and
                            _squash(str(r.get("quote") or "")) and _squash(str(r.get("quote") or "")) in text and
                            str(r.get("field") or "") in ("global", "min_edge", "max_edge", key)), None)
                if row is not None:
                    sizes[key] = None
                    req["rows"] = [r for r in req["rows"] if r is not row]


#: VER-mark1 / VER-mark3: the words of a note made from ONE MARK speak to that mark only - a layer setting or a quality limit
#: read from them is the mark's (engines/mark_rework acts on it there), never the whole mesh's; and a size ask the mark
#: carries is always a place entry on the mark's faces, read or not by the model (the reading is a model; the mark's
#: typed ask is the floor under it)
RULE_MARK_SCOPE = "VER-mark3"
#: VER-mark36: A MARK'S ASK IS TIED BY ITS NUMBER, NEVER BY ITS WORDS. Each mark holds one place entry - from its own ask,
#: on the faces of its own note; what a reader read from a mark's words is folded into that entry. Two marks with the
#: same words ("coarser, about twice the size it had here" on two flat faces) each keep their own faces (dev, 14 Dec: a
#: 14-part assembly, four marks - the words matched mark 1 first, so marks 3 and 4's asks landed on marks 1 and 2's
#: faces, each three times, and marks 3 and 4 were never changed)
#: where a mark-scoped requirement goes: kept off the whole-mesh fields, for the mark's own step
MARK_LOCAL = "mark_local"
_LAYER_KEYS = {"count": "count", "first_height": "first_mm", "total_thickness": "total_mm", "growth": "growth",
               "y_plus": "y_plus"}


#: VER-mark13: a mark placed by a click is a SPOT, sized in its ball where the route can; a picked face is the face


def _spot_of(m: Mapping, words: str = "") -> dict:
    """VER-mark13: a mark placed by a click (no faces picked) is a SPOT - {"spot_m": [x, y, z, radius]} (metres), so a
    route that can size inside a ball changes the spot only, never the whole face it lies on; {} for picked faces.
    VER-mark35: "spot_along" when its finer / size ask runs ALONG THE EDGE through it (the reader's "along": "edge":
    along_edge, no word rule) - a band along that edge, not a ball."""
    c, r = m.get("center_m"), m.get("radius_m")
    if m.get("picked") or not isinstance(c, (list, tuple)) or len(c) != 3 or not r:
        return {}
    try:
        out: dict = {"spot_m": [float(c[0]), float(c[1]), float(c[2]), float(r)]}
    except (TypeError, ValueError):
        return {}
    got = m.get("ask")
    ask: Mapping = got if isinstance(got, Mapping) else {}
    try:
        if along_edge({"kind": ask.get("kind"), "along": ask.get("along"), "understood": ask.get("understood"),
                       "words": words or ask.get("words") or ""}):
            out["spot_along"] = True
    except Exception:  # noqa: BLE001 - not read: the spot, as before
        pass
    return out


def along_edge(ask: Mapping) -> bool:
    """VER-mark33: whether a mark's finer / size ask runs along the edge at it - the reading of the mark's words
    ("along": "edge", application/mark_intent) alone. No word rule reads the words for it: with no reading the change
    is made at the spot."""
    return ask.get("kind") in ("finer", "size") and ask.get("along") == "edge"


def _marked(notes) -> list[tuple[str, dict, dict]]:
    from meshpipeline.contracts.user_notes import mark_of, said
    out = []
    for n in notes or ():
        m = mark_of(n) if isinstance(n, Mapping) else None
        if m:
            out.append((_squash(said(n)), dict(n), m))
    return out


def scope_marks(req: dict, notes, *, cells: bool = False) -> dict:
    """VER-mark3: the requirements read from a mark's own note kept to that mark. A `layers:*` or `limit:*` row whose
    quote is in a mark's words leaves the whole-mesh fields for `mark_local` ({id, field, quote, mark, faces, value |
    limit}); a place entry read from a mark's words carries the mark (`mark`, its `factor`); a mark whose ask is finer,
    coarser or a size and whose words the reading put in no place entry gets one (the mark's own ask, its words as
    the quote). Changes `req` in place; returns it."""
    marked = _marked(notes)
    if not marked:
        return req
    by_ordinal = {int(m.get("ordinal") or 0): (n, m) for _t, n, m in marked}

    def owners(quote) -> list[tuple[dict, dict]]:
        # every mark whose words hold the quote, in mark order (two marks may carry the very same words)
        q = _squash(str(quote or ""))
        if len(q) < 2:
            return []
        return [(n, m) for text, n, m in marked if q in text]

    def owner(x) -> tuple[dict, dict] | None:
        # VER-mark36: an entry that already carries its mark is that mark's; else the first mark whose words
        # hold the quote
        if isinstance(x, Mapping):
            k = int(x.get("mark") or 0)
            if k in by_ordinal:
                return by_ordinal[k]
            x = x.get("quote")
        got = owners(x)
        return got[0] if got else None

    def ordinal(m: Mapping) -> int:
        return int(m.get("ordinal") or 0)

    def choose(cands: list[tuple[dict, dict]], taken: set[int], e: Mapping | None = None) -> tuple[dict, dict]:
        # VER-mark36: of the marks whose words hold the quote, the first that has none of it yet - the one
        # whose own ask is the entry's direction first ("coarser" read from words two marks share goes to a mark asked
        # coarser) - else the first
        free = [(n, m) for n, m in cands if ordinal(m) not in taken]
        if e is not None and str(e.get("what") or "") in ("finer", "coarser"):
            same = [(n, m) for n, m in free if str((m.get("ask") or {}).get("kind") or "") == str(e.get("what"))]
            free = same or free
        return free[0] if free else cands[0]

    req.setdefault("local", [])
    scoped = req.setdefault(MARK_LOCAL, [])
    rows = req.get("rows") or []
    taken_rows: dict[str, set[int]] = {}
    for r in rows:
        field = str(r.get("field") or "")
        # a solid or shell mesh's quality pass (fea_mmg) works only around the elements past a limit, so a limit typed
        # at a mark stays one it aims at; only the flow route's step after the mesher (mark_rework) reads mark_local
        if not (field.startswith("layers:") or (cells and field.startswith("limit:"))):
            continue
        cands = owners(r.get("quote"))
        if not cands:
            continue
        took = taken_rows.setdefault(field, set())
        n, m = choose(cands, took)
        took.add(ordinal(m))
        e = {"id": r.get("id"), "field": field, "quote": r.get("quote"), "mark": int(m.get("ordinal") or 0),
             "faces": [str(f.get("id")) for f in n.get("faces") or ()], "rule": RULE_MARK_SCOPE}
        if field.startswith("layers:"):
            key = _LAYER_KEYS.get(field.split(":", 1)[1])
            lay = req.get("layers") or {}
            if key and lay.get(key) is not None:
                e["value"] = lay[key]
                lay[key] = None
        else:
            lims = req.get("limits") or []
            hit = next((x for x in lims if x.get("id") == r.get("id")), None)
            if hit is not None:
                e["limit"] = dict(hit)
                req["limits"] = [x for x in lims if x is not hit]
        r["field"] = MARK_LOCAL
        r["mark"] = e["mark"]
        scoped.append(e)
    unsized: list[dict] = []
    # VER-mark36: each mark holds ONE place entry - the first read from its own words; another read from the
    # same words with the same ask is that entry again (folded away with its row), never a second ask on the mark
    held: dict[int, dict] = {}
    folded: list[dict] = []
    for e in req["local"]:
        k0 = int(e.get("mark") or 0)
        cands = [by_ordinal[k0]] if k0 in by_ordinal else owners(e.get("quote"))
        if cands:
            # a place its own words put on the whole mesh ("5 mm on the rest") claims no mark's one entry
            rest = bool(str(e.get("where") or "").strip()) and says_whole_mesh(str(e.get("where") or ""))
            _n, m = cands[0] if rest else choose(cands, set(held), e)
            if not mark_sizes(m):
                # VER-mark19: the mark's own typed ask (better shapes, layers, a look) wins over a reading of its words
                # as a size: no size from it, and said
                unsized.append(e)
                continue
            k = ordinal(m)
            if not rest:
                first = held.get(k)
                if first is not None and first is not e:
                    if (str(first.get("what") or "size"), first.get("mm")) == (str(e.get("what") or "size"),
                                                                                 e.get("mm")):
                        folded.append(e)
                        continue
                else:
                    held[k] = e
            e["mark"] = k
            e.update(_spot_of(m, str(_n.get("text") or "")))
            ask = m.get("ask") or {}
            if ask.get("kind") in ("finer", "coarser") and e.get("what") in ("finer", "coarser") and e.get("mm") is None:
                # VER-mark19: the mark's own direction wins over the reading's ("coarser" typed, read as "finer")
                e["what"] = ask["kind"]
            f = ask.get("factor")
            if f and e.get("what") in ("finer", "coarser") and e.get("mm") is None:
                e["factor"] = float(f)
    if folded:
        gone = {str(e.get("id")) for e in folded if e.get("id") is not None}
        req["local"] = [e for e in req["local"] if not any(e is x for x in folded)]
        kept_ids = {str(e.get("id")) for e in req["local"]}
        rows[:] = [r for r in rows if not (str(r.get("id")) in gone and str(r.get("id")) not in kept_ids)]
    if unsized:
        _drop_unsized(req, rows, unsized, owner)
    # VER-mark19: nor does a size, an edge length or a count read from such a mark's words change the whole mesh
    for r in list(rows):
        got = owner(r.get("quote"))
        if got is not None and not mark_sizes(got[1]) and _whole_size_field(str(r.get("field") or "")):
            _drop_unsized(req, rows, [{"id": r.get("id"), "quote": r.get("quote")}], owner)
    _tag_rows(rows, req["local"])
    # VER-mark36: a mark holds its one entry only when one was read for it (a "the rest" entry is not its own)
    have = {k for k, e in held.items() if any(e is x for x in req["local"])}
    for _text, n, m in marked:
        ask, k = m.get("ask") or {}, int(m.get("ordinal") or 0)
        kind = ask.get("kind")
        if k in have or kind not in ("finer", "coarser", "size") or (kind == "size" and not ask.get("size_mm")):
            continue
        quote = str(n.get("text") or "")[:400]
        mm = float(ask["size_mm"]) if kind == "size" else None
        rid = f"mark_{k}"
        e = {"id": rid, "where": "the spot you marked", "what": kind, "mm": mm, "quote": quote, "mark": k,
             "rule": RULE_MARK_SCOPE, **({"factor": float(ask["factor"])} if ask.get("factor") and mm is None else {}),
             **_spot_of(m, quote)}
        req["local"].append(e)
        rows.append({"id": rid, "field": "local", "quote": quote,
                     "asked": _local_words(e["where"], kind, mm, "mm", mm or 0.0, cells=cells), "mark": k,
                     **({"spot": True} if e.get("spot_m") else {})})
    req["rows"] = rows
    return req


#: VER-mark26: the kinds of a mark's own ask the flow route meets at the mark after the mesher (engines/mark_rework) and
#: tells on the mark's row - never "not applied" in the plan (c07, 10 Dec: "make the first layer thinner here" was
#: said "Not applied ... no mesh setting of ours matches it yet" while the wall stage built it at the spot)
MARK_STEP_KINDS = ("layers", "quality", "look")


def mark_told(not_applied, notes) -> list:
    """VER-mark26: `not_applied` without the words of a mark whose own ask is one the mark's step meets (MARK_STEP_KINDS)
    - those words ARE that ask, told on the mark's row. Other words stay."""
    from meshpipeline.application.mark_asks import asks_of
    left = list(not_applied or [])
    texts = [text for text, _n, m in _marked(notes)
             if any(str(a.get("kind") or "") in MARK_STEP_KINDS for a in asks_of((m or {}).get("ask")))]
    if not texts or not left:
        return left
    return [q for q in left if not (len(_squash(str(q))) >= 2 and any(_squash(str(q)) in t for t in texts))]


#: VER-mark19: A MARK'S OWN ASK WINS. A mark whose typed ask (its button, or its own words as application/mark_asks reads
#: them) is better shapes, layers or a look asks no element size: a size, "finer", "coarser", an edge length or a count
#: a reader made of its words is not applied - never at the mark, never to the whole mesh - and the result says so.
RULE_MARK_OWN_KIND = "VER-mark19"
#: the kinds of a mark's ask that ARE a size (application/mark_asks.KINDS)
SIZE_KINDS = ("finer", "coarser", "size")
#: where the asks a mark's own kind overruled are kept (said by unsized_words)
MARK_UNSIZED = "mark_unsized"


def mark_sizes(m: Mapping | None) -> bool:
    """VER-mark19: whether a mark's own ask (its first and every `also`) asks for a size. A mark with no ask typed at all
    is left to the reading (True)."""
    from meshpipeline.application.mark_asks import asks_of
    ask = (m or {}).get("ask") if isinstance(m, Mapping) else None
    kinds = [str(a.get("kind") or "") for a in asks_of(ask)] if ask else []
    return not kinds or any(k in SIZE_KINDS for k in kinds)


def _whole_size_field(field: str) -> bool:
    return field in ("global", "min_edge", "max_edge", "near_wall", "thickness") or field.startswith("cells:")


def _drop_unsized(req: dict, rows: list, entries: list[dict], owner) -> None:
    """VER-mark19: the entries read from a size-less mark's words taken out of `req` (a place entry, or a whole-mesh size
    or count with its row) and kept under MARK_UNSIZED with the mark and what it asked instead."""
    ids = {str(e.get("id")) for e in entries if e.get("id") is not None}
    req["local"] = [e for e in req.get("local") or [] if not any(e is x for x in entries)
                    and str(e.get("id")) not in ids]
    for r in [r for r in rows if str(r.get("id")) in ids]:
        field = str(r.get("field") or "")
        if field.startswith("cells:"):
            (req.get("cells") or {})[field.split(":", 1)[1]] = None
        elif _whole_size_field(field):
            (req.get("sizes") or {})[f"{field}_mm"] = None
        rows.remove(r)
    kept = req.setdefault(MARK_UNSIZED, [])
    for e in entries:
        got = owner(e)
        m = got[1] if got else {}
        from meshpipeline.application.mark_asks import asks_of
        kinds = [str(a.get("kind") or "") for a in asks_of(m.get("ask"))] if m.get("ask") else []
        kept.append({"mark": int(m.get("ordinal") or 0), "quote": str(e.get("quote") or "")[:200],
                     "kind": next((k for k in kinds if k), "look"), "rule": RULE_MARK_OWN_KIND})


_UNSIZED_ASKED = {"quality": "better element shapes", "look": "a closer look", "layers": "a change to the layers",
                  "words": "what its words ask", "even": "the cells evened out with those round them",
                  "smooth": "a smoother change of size"}


def unsized_words(req: Mapping | None) -> list[str]:
    """VER-mark19: one line per mark whose own ask overruled a reading of its words as a size ("" with none)."""
    out = []
    for m in sorted({int(e.get("mark") or 0): e for e in (req or {}).get(MARK_UNSIZED) or []
                     if isinstance(e, Mapping)}.items()):
        k, e = m
        # VER-mark23: what the mesh did elsewhere is said as measured (engines/mark_measure.elsewhere), never assumed
        # here ("no element size was changed ... anywhere else" beside 32 % fewer elements, c4 10 Dec)
        out.append(f"From your marks: at mark {k} you asked for {_UNSIZED_ASKED.get(str(e.get('kind')), 'no size')}, "
                   "so no element size was set for it.")
    return out


def unsized_mark_words(notes) -> list[str]:
    """VER-mark19: the words (squashed) of every mark note whose own ask asks no size - a reader's entry quoting them is
    no size ask (engines/fea_part_sizes.without_unsized_marks)."""
    return [text for text, _n, m in _marked(notes) if text and not mark_sizes(m)]


def quote_in(quote, texts) -> bool:
    """Whether a quote (squashed) lies inside one of `texts` (already squashed), or one of them inside it."""
    q = _squash(str(quote or ""))
    return len(q) >= 2 and any(t and (q in t or t in q) for t in texts or ())


def _tag_rows(rows: list, local: list) -> None:
    """VER-mark12: a requirement row that is a mark's ask carries the mark (`mark`, and `spot` for a spot marked by a
    click), so the result reports it once - in the mark's own row - and never again in the notes' count."""
    by_id = {e.get("id"): e for e in local if e.get("mark")}
    for r in rows:
        e = by_id.get(r.get("id"))
        if e is not None:
            r["mark"] = int(e["mark"])
            if e.get("spot_m"):
                r["spot"] = True


# NOTE-44 (11 Dec, F04): AN ELEMENT COUNT IS NOT A SIZE. The model spec's reader may turn "about 300k elements" into a
# size for the whole mesh (2.5 mm); taken, that size froze every size of the plan (the count only moves sizes the
# user did not set, PLAN-fea-29), was told as a second ask the user never made, and built 170,258 of the 300,000.
# A spec size whose own words hold no length and are the words of a count the reading already holds is not taken:
# the count sizes the mesh (PLAN-fea-27), re-aimed once on the built count (PLAN-fea-31).


def count_made_size(quote: str, rows) -> bool:
    """NOTE-44: whether a size's words (`quote`) are only a count the reading's rows already hold ("cells:..." rows):
    no length in them, and the same words as such a row. Pure."""
    q = _squash(str(quote or ""))
    if not q or _ONE_MM.search(str(quote or "")):
        return False                     # a length in the words: a size the user typed
    for r in rows or ():
        if isinstance(r, Mapping) and str(r.get("field") or "").startswith("cells:"):
            c = _squash(str(r.get("quote") or ""))
            if c and (c in q or q in c):
                return True
    return False


def with_spec(sec: Mapping | None, state: Mapping | None, *, route: str = "") -> dict | None:
    """NOTE-spec6: THE MESH ASKS OF THE MODEL SPEC (the brief read from what the user gave - an attached document
    included, which the notes do not hold) put in the run's reading where it left the same field unset: the size for
    the whole mesh, boundary layers and the first layer's height (flow), elements through each wall (solid FEA), cells
    across a passage (flow). The notes' own value always stands; each value taken gets a row quoting the brief's
    words, so it is told like any other. The section as given when the spec asks none of these. Pure."""
    from meshpipeline.contracts import model_spec as SPEC

    spec = (state or {}).get("model_spec")
    if not isinstance(spec, Mapping):
        return dict(sec) if isinstance(sec, Mapping) else sec
    opts = SPEC.clean(spec).get("options")
    if not opts:
        return dict(sec) if isinstance(sec, Mapping) else sec
    flow = route == FLOW
    quotes = {str(s.get("path")): str(r.get("quote") or "") for r in (spec.get("brief") or []) if isinstance(r, Mapping)
              for s in r.get("set") or [] if isinstance(s, Mapping)}
    base = dict(sec) if isinstance(sec, Mapping) else section("none")
    req = copy.deepcopy(dict(base.get("requirements") or empty()))
    for k, v in empty().items():
        req.setdefault(k, copy.deepcopy(v))
    rows = req.setdefault("rows", [])
    taken = 0

    def add(field: str, key: str, asked: str) -> str:
        nonlocal taken
        taken += 1
        rid = f"spec{taken}"
        rows.append({"id": rid, "field": field, "quote": quotes.get(f"options.{key}") or "(Your model)", "asked": asked})
        return rid

    # NOTE-48: a whole-mesh size from a row about a place not found ("1 mm on the threads") is never the whole mesh's
    def _at_place(r: Mapping) -> bool:
        a = r.get("about") or {}
        return a.get("kind") in ("part", "feature", "face") and not a.get("ids") and not says_whole_mesh(r.get("quote"))

    by_row = [(_at_place(r), s.get("value")) for r in spec.get("brief") or [] if isinstance(r, Mapping)
              for s in r.get("set") or [] if isinstance(s, Mapping) and s.get("path") == "options.global_size_mm"]
    at_place = any(p for p, _v in by_row) and not any(not p and _f(v) == _f(opts.get("global_size_mm"))
                                                    for p, v in by_row)
    if (opts.get("global_size_mm") is not None and req["sizes"].get("global_mm") is None and not at_place
            and not count_made_size(quotes.get("options.global_size_mm") or "", rows)):
        req["sizes"]["global_mm"] = float(opts["global_size_mm"])
        # NOTE-33: the row is THE global row ("global", the field every route's report and bind_picks read) - as
        # "size:global" the solid report told a size it had applied "not applied - a solid is meshed with tetrahedra"
        add("global", "global_size_mm", f"elements about {_g(float(opts['global_size_mm']))} mm")
    if flow and opts.get("layers") is not None and req["layers"].get("count") is None:
        req["layers"]["count"] = int(opts["layers"])
        add("layers:count", "layers", f"{int(opts['layers'])} boundary layers")
    if flow and opts.get("first_layer_mm") is not None and req["layers"].get("first_mm") is None:
        req["layers"]["first_mm"] = float(opts["first_layer_mm"])
        add("layers:first_height", "first_layer_mm", f"first layer {_g(float(opts['first_layer_mm']))} mm")
    controls = dict(req.get("controls") or {})
    for key, on in (("wall_elements", not flow), ("cells_across", flow)):
        if on and opts.get(key) is not None and key not in controls:
            c = _MC.CONTROLS[key]
            words = _MC.asked_words(c, value=opts[key])
            controls[key] = {"value": int(opts[key]), "quote": quotes.get(f"options.{key}") or "(Your model)",
                             "strict": False, "id": add(f"control:{key}", key, words)}
    if controls:
        req["controls"] = controls
    if not taken:
        return dict(sec) if isinstance(sec, Mapping) else sec
    out = dict(base)
    out["requirements"] = req
    if out.get("status") != "used":
        out.update(status="used", source=str(out.get("source") or "model spec"))
    return out


def with_typed_count(sec: Mapping | None, state: Mapping | None, *, cells: bool = True) -> dict | None:
    """NOTE-xx: THE COUNT THE CHAT SAID IS THE COUNT THE RUN USES - the whole-mesh count the user's own words state,
    read in code (agents/intake/plan_talk.count_asks: the checklist's row, the reply's number), put in the reading in
    place of whatever the model read for counts or the team's settings hold (STD-2: a count in the notes takes every
    count of the standard out). A count the model missed, or read as another number, is the typed one here. The
    section as given when the words state none, or when it already holds exactly that count. Pure."""
    from meshpipeline.agents.intake import plan_talk as PT
    from meshpipeline.contracts.user_notes import own_notes
    got = None
    for n in reversed(own_notes((state or {}).get("user_notes") or [])):
        asks = PT.count_asks(str(n.get("text") or ""), n.get("counts_before") or ())        # NOTE-60
        if asks:
            got = (asks[0], str(n.get("text") or ""))
            break
    if got is None:
        return dict(sec) if isinstance(sec, Mapping) else sec
    c, quote = got
    base = dict(sec) if isinstance(sec, Mapping) else section("none")
    req = dict((base.get("requirements") if base.get("status") == "used" else None) or empty())
    want = {"target": None, "ceiling": None, "floor": None, c["what"]: int(c["value"])}
    if {k: (req.get("cells") or {}).get(k) for k in COUNTS} == want:
        return base
    req["cells"] = want
    rows = [r for r in req.get("rows") or [] if not str(r.get("field") or "").startswith("cells:")]
    rows.append({"id": "typed_count", "field": f"cells:{c['what']}", "quote": quote[:200],
                 "asked": _count_words(c["what"], c["value"], cells=cells), "from": "notes"})
    req["rows"] = rows
    return {**base, "status": "used", "requirements": req}


def requirements_of(sec: Mapping | None) -> dict | None:
    """The set a route applies: None when nothing was read or nothing asked (the route runs as it does with no
    notes), else the checked set."""
    if not sec or sec.get("status") != "used":
        return None
    req = sec.get("requirements") or {}
    return None if is_empty(req) else dict(req)


def not_applied_words(sec: Mapping | None, *, marks: tuple | list = ()) -> list[str]:
    """The lines of words() that say what was NOT applied (NOTE-8): they stay with the result. VER-mark24: never a
    mark's own words (`marks`: told once, in the mark's row of the result) nor a sentence about what to mesh the part
    as (_MESH_AS: the purpose, applied by the intake - case 6/7, 10 Dec: "CFD mesh of the flow inside this pipe
    elbow, hex core with wall layers." told "could not be applied" on a hex-core internal-flow mesh)."""
    if not sec or sec.get("status") != "used":
        return []
    told = {_squash(m) for m in marks if str(m or "").strip()}

    def theirs(line: str) -> bool:
        q = re.match(r'Not applied: "(.*)"', line)
        quote = q.group(1) if q else ""
        return bool(quote) and (_squash(quote) in told or bool(_MESH_AS.search(quote)))
    return [w for w in words(sec) if w.startswith("Not applied") and not theirs(w)]


def decided_asks(sec: Mapping | None, *, skip: tuple[str, ...] = ()) -> list[str]:
    """NOTE-13: EVERY ask of the reading the rules decide and tell the user with what was built - applied, the nearest,
    or not applied (a row of the set, an ask the checks set aside, words no setting matches) - for the AI steps that
    also see the notes, so none of them claims, applies or refuses one in its own words. `skip`: row fields an AI step
    still reads itself (the FEA AI's element count, "cells:")."""
    if not sec or sec.get("status") != "used":
        return []
    req = sec.get("requirements") or {}
    out = [str(r["asked"]) for r in req.get("rows") or []
           if isinstance(r, Mapping) and r.get("asked") and not str(r.get("field") or "").startswith(skip)]
    out += [str(d) for d in sec.get("dropped") or [] if str(d).strip()]
    out += [f'"{_short(str(q))}" ({NO_SETTING_MATCHES})' for q in sec.get("not_applied") or [] if str(q).strip()]
    # NOTE-15: an ask the product acted on outside the reading (the engine the notes name) is decided too
    out += [f'"{_short(str(q))}" ({str(e["line"]).removeprefix("From your notes: ").rstrip(".")})'
            for e in sec.get("acted") or [] if isinstance(e, Mapping) and e.get("line")
            for q in (e.get("quotes") or [])[:1] if str(q).strip()]
    # NOTE-14: how strict the limits are is the rules' too - held on the limits it names, told with them
    out += [f'"{_short(str(e["quote"]))}" (how strict the limits are: the rules hold the limits it names to it)'
            for e in req.get("strictness") or [] if isinstance(e, Mapping) and str(e.get("quote") or "").strip()]
    return out[:40]


#: the instruction beside decided_asks in an AI step's prompt
DECIDED_WORDS = ("The asks in {key} are decided by the rules - each is applied, applied as near as this mesher allows, "
                 "or not applied - and told to the user with what was built. They are not yours: plan as if they "
                 "were not asked (the rules set them over your plan), and leave them out of notes_remark - never say "
                 "you applied, capped, kept, could not set or treated one as guidance. Leave notes_remark empty when "
                 "nothing else in the notes was yours to act on.")


def decided_block(sec: Mapping | None, *, skip: tuple[str, ...] = ()) -> str:
    """decided_asks as a block of a prompt's text, with its instruction ('' with none)."""
    asks = decided_asks(sec, skip=skip)
    if not asks:
        return ""
    return ("THE ASKS THE RULES DECIDE (decided_by_rules):\n" + "\n".join(f"- {a}" for a in asks) + "\n"
            + DECIDED_WORDS.format(key="decided_by_rules"))


def ai_remark_kept(workspace) -> bool:
    """NOTE-13: whether an AI step's own notes_remark joins the result's "From your notes" lines. Not when the rules
    decided the notes' asks (a reading in use, with asks): every line the user wrote is then told by the rules' own
    rows with what was built, and the remark could only say it again in other words - or give a cause no row states
    (cfMesh beside "20 cells across the passage: 30 cells across the passage (cells of 8.613 mm at its walls)": "the
    internal passage sizing caps governed the rendered mesh", where the octree's step did; m483 round 7, 4e)."""
    try:
        return ai_remark_kept_for(read(workspace))
    except Exception:  # noqa: BLE001 - unread: the remark as before
        return True


def ai_remark_kept_for(sec: Mapping | None, *, skip: tuple[str, ...] = ()) -> bool:
    """ai_remark_kept on the reading itself (a route that holds it: the FEA AI step's, which reads an element count
    itself - `skip`)."""
    return not decided_asks(sec, skip=skip)


#: ...the step that keeps it among the result's remarks (contracts/user_notes.record_remark)
STRICTNESS_REMARK = "notes_strictness"


def strictness_unnamed(sec: Mapping | None) -> bool:
    """NOTE-14: whether the notes say how strict the limits are in words that name no limit the user set."""
    if not sec or sec.get("status") != "used":
        return False
    req = sec.get("requirements") or {}
    by_id = {str(r.get("id")): r for r in req.get("rows") or [] if isinstance(r, Mapping)}
    return any(not [i for i in e.get("rows") or [] if i in by_id and by_id[i].get("strictness_quote") == e.get("quote")]
               for e in req.get("strictness") or [] if isinstance(e, Mapping) and e.get("from") != "settings")


def told_words(sec: Mapping | None) -> list[str]:
    """NOTE-8 and NOTE-12: every line of words() that says an ask was not applied or is no mesh setting - what stays
    with the result, so no ask of the notes disappears."""
    if not sec or sec.get("status") != "used":
        return []
    return [w for w in words(sec) if w.startswith(("Not applied", NOT_MESH_LEAD, GUIDANCE_LEAD))]


def write(workspace, sec: Mapping | None) -> bool:
    """Keep the reading in the workspace when it asks for something or has something to tell (what was not
    applied); remove a carried file when it has neither (a run with no notes leaves the workspace exactly as it
    always was). True when written. Never raises."""
    from pathlib import Path

    path = Path(workspace) / FILE
    try:
        # (a pick on the stage, STD-4, is kept too: the result says which elements were made and why)
        # (and a strictness: every step reads it as the rules', so no AI step's remark speaks for it, NOTE-14)
        if (requirements_of(sec) is None and not told_words(sec) and not (sec or {}).get("stage")
                and not (sec or {}).get("acted")
                and not ((sec or {}).get("requirements") or {}).get("strictness")):
            path.unlink(missing_ok=True)
            return False
        path.write_text(json.dumps(sec, indent=1, sort_keys=True), encoding="utf-8")
        return True
    except OSError:
        logger.warning("mesh requirements: could not keep %s", path, exc_info=True)
        return False


def read(workspace) -> dict:
    """The reading kept in the workspace, {} when there is none."""
    from pathlib import Path

    try:
        got = json.loads((Path(workspace) / FILE).read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def words(sec: Mapping | None) -> list[str]:
    """Before meshing, in plain words: what was read from the notes, one short line each; then what was not applied."""
    if not sec or sec.get("status") == "none":
        return []
    if isinstance(sec.get("lines"), list):
        # merged with the team's meshing standard (engines/meshing_standard): said by where each came from
        return [str(w) for w in sec["lines"]]
    # NOTE-15: what the product acted on outside the reading (the engine the notes name, ...), one line each
    acted = [str(e["line"]) for e in sec.get("acted") or [] if isinstance(e, Mapping) and e.get("line")]
    if sec.get("status") != "used":
        return [str(sec.get("note") or UNREAD_WORDS), *acted]
    req = sec.get("requirements") or {}
    here = str(sec.get(HERE_KEY) or "")
    out = []
    for r in req.get("rows") or []:
        # NOTE-new1: a row this kind of mesh never takes is never said as applied - the result's own reason, now
        why = not_on_route(str(r.get("field") or ""), "fea", here, r, req) if here else ""
        if why:
            out.append(f"{NOT_HERE_LEAD}: {r['asked']} - {why}.")
        elif r.get("proposed") is True:
            # NOTE-xx: a row nobody typed is the default, never "from your notes"
            out.append(f"{DEFAULT_LEAD}: {r['asked']}.")
        else:
            out.append(f"From your notes: {r['asked']}.")
    out += strictness_words(sec.get("requirements"))
    if sec.get("source") == "saved" and sec.get("note"):
        out.append(str(sec["note"]))
    out += acted
    out += [f"Not applied: {d}." for d in sec.get("dropped") or []]
    out += [not_applied_line(q) for q in sec.get("not_applied") or []]
    out += not_mesh_words((sec.get("requirements") or {}).get("not_mesh"))
    return out


def decisions(sec: Mapping | None, stage: str = "notes") -> list[dict]:
    """The why-record entries (contracts/decision_record.cite shape, source ai-lever)."""
    if not sec or sec.get("status") == "none":
        return []
    from meshpipeline.contracts.decision_record import SOURCE_AI_LEVER

    if sec.get("status") != "used":
        return [{"stage": stage, "decided": "mesh requirements not read", "value": sec.get("status"),
                 "rule": RULE_NOTHING, "inputs": {"note": sec.get("note"), "saved": sec.get("source") or ""},
                 "words": UNREAD_WORDS}]
    req = sec.get("requirements") or {}
    out = [{"stage": stage, "decided": "mesh requirements read", "value": len(req.get("rows") or []),
            "rule": RULE_READ, "source": SOURCE_AI_LEVER,
            "inputs": {"sizes": req.get("sizes"), "kind": req.get("kind"), "cells": req.get("cells"),
                       "layers": req.get("layers"), "local": req.get("local"),
                       "limits": [{k: lim.get(k) for k in ("measure", "shape", "op", "target", "share", "outer", "quote")}
                                  for lim in req.get("limits") or []],
                       "dropped": sec.get("dropped") or [], "key": sec.get("key"), "from": sec.get("source")},
            "words": " ".join(words(sec)[:4]) or "The notes ask for no mesh setting."}]
    if sec.get("not_applied") or sec.get("dropped"):
        out.append({"stage": stage, "decided": "notes not applied",
                    "value": len(sec.get("not_applied") or []) + len(sec.get("dropped") or []),
                    "rule": RULE_NOT_APPLIED, "source": SOURCE_AI_LEVER,
                    "inputs": {"not_applied": sec.get("not_applied") or [], "dropped": sec.get("dropped") or []},
                    "words": "What the notes say about the mesh that was not applied, told to the user."})
    if req.get("not_mesh"):
        out.append({"stage": stage, "decided": "notes that are no mesh setting", "value": len(req["not_mesh"]),
                    "rule": RULE_TOLD, "source": SOURCE_AI_LEVER, "inputs": {"not_mesh": req["not_mesh"]},
                    "words": "What the notes ask that is no mesh setting, told to the user with what to do instead."})
    return out


# #
# asked against delivered: what every route's report shares
# #

def pct(n: int, total: int) -> float:
    return float(f"{100.0 * n / total:.3g}") if total else 0.0


def share_words(n: int, total: int) -> str:
    return f"{pct(n, total):g}% of elements ({n:,})"


def edge_words(field: str, outside: int, n: int, limit: float, worst: float) -> str:
    """An edge-length target that some elements are outside of, in plain words: a target, with the share outside."""
    short = field == "min_edge"
    return (f"a target - {share_words(outside, n)} have an edge {'shorter' if short else 'longer'} than {_g(limit)} mm "
            f"(the {'shortest' if short else 'longest'} is {_g(worst)} mm)")


def forced_words(rec: Mapping | None, limit: float) -> str:
    """SHMESH-51o64b: the one sentence after edge_words when the record measured elements no mesh could keep over
    the shortest edge `limit` (mm) on this part at this size, with what forces them; "" when none is forced."""
    r = rec or {}
    n = int(r.get("forced") or 0)
    if n <= 0:
        return ""
    by = r.get("forced_by") or {}
    parts = []
    if int(by.get("holes") or 0) and by.get("holes_under_mm"):
        k = int(by["holes"])
        parts.append(f"{k} hole{'s' if k > 1 else ''} under "
                     f"{_g(math.ceil(10 * float(by['holes_under_mm']) + 1e-9) / 10)} mm across")
    if int(by.get("short_cad_edges") or 0) and by.get("shortest_cad_edge_mm"):
        k = int(by["short_cad_edges"])
        parts.append(f"{k} CAD edge{'s' if k > 1 else ''} shorter than {_g(limit)} mm "
                     f"(shortest {_g(float(by['shortest_cad_edge_mm']))} mm)")
    if int(by.get("narrow_gaps") or 0) and by.get("narrowest_gap_mm"):
        k = int(by["narrow_gaps"])
        parts.append(f"{k} gap{'s' if k > 1 else ''} narrower than {_g(limit)} mm "
                     f"(narrowest {_g(float(by['narrowest_gap_mm']))} mm)")
    said = f"{n:,} of these cannot be longer on this part at this size"
    return said + (": " + ", ".join(parts) + "." if parts else ".")


#: RESULT-4 / PLAN-hex18: a value at a typed limit, to one part in a hundred thousand of it, is at the limit - inside
#: it. The report's count and the result screen's (render/quality_spread.ask_spread) both read past_target; the same
#: share as engines/solid_shape.AT_PART (contracts/solver_limits.AT_PART), so a typed limit, the run's own limits and
#: a solver's limits agree on what is AT a limit.
AT_LIMIT_TOL = _SOLVER_AT_PART


def past_target(values, op: str, target: float):
    """Which `values` are past a typed limit `target` ("<=": a most, ">=": a least), a value at it to AT_LIMIT_TOL
    counted inside. A boolean array."""
    import numpy as np
    v = np.asarray(values, dtype=float)
    t = float(target)
    e = AT_LIMIT_TOL * max(1.0, abs(t))
    return v < t - e if op == ">=" else v > t + e


def limit_row(lim: Mapping, values, n: int) -> dict:
    """One quality limit against the built mesh: `values` the figure of every element the limit applies to, `n`
    all the elements of the mesh (the share a limit allows is of all of them). {"applied", "outside" (past the
    target), "outside_pct", "beyond" (past the outer limit), "share", "worst", "met", "delivered"}."""
    _d, _range, unit, _name = MEASURES[str(lim["measure"])]
    target, outer, share = float(lim["target"]), lim.get("outer"), float(lim.get("share") or 0.0)
    least = lim["op"] == ">="
    outside = int(past_target(values, lim["op"], target).sum())
    beyond = int(past_target(values, lim["op"], float(outer)).sum()) if outer is not None else 0
    worst = float(values.min() if least else values.max()) if len(values) else None
    out: dict = {"applied": True, "outside": outside, "outside_pct": pct(outside, n), "beyond": beyond,
                 "share": share, "worst": float(f"{worst:.6g}") if worst is not None else None,
                 "limit_target": target, "limit_outer": float(outer) if outer is not None else None,
                 "met": bool(outside <= share * n + 1e-9 and beyond == 0)}
    side = "under" if least else "over"
    if not outside:
        out["delivered"] = "every element is inside it"
    else:
        said = f"{share_words(outside, n)} are {side} {_g(target)}{unit}"
        if outer is not None:
            said += f", {beyond:,} of them {side} {_g(outer)}{unit}" if beyond else f", none {side} {_g(outer)}{unit}"
        out["delivered"] = said + (f"; the worst is {_g(worst)}{unit}" if worst is not None else "")
    return out


#: NOTE-14: a limit the user did not say how strict it is - an edge length is a target (criteria lists state lengths
#: as targets, the meshes made to them break them in places; every route already reports them with the share
#: outside, never as missed), every other limit is held as written (a stated allowance is that limit's own
#: flexibility: hard at the outer value, flexible inside the allowance), and a count is held
STRICT_DEFAULT = {"global": "flexible", "min_edge": "flexible", "max_edge": "flexible", "near_wall": "flexible"}


def strictness(row: Mapping) -> str:
    """NOTE-14: how strict a requirement row is - the user's word ("hard" / "flexible", row["strictness"]) when they
    gave one, else the default for its kind (STRICT_DEFAULT; "hard" for a quality limit or a count). '' for a row that
    is no limit (an element kind, a control, a layer)."""
    f = str(row.get("field") or "")
    if row.get("strictness") in STRICTNESS:
        return str(row["strictness"])
    if f in STRICT_DEFAULT:
        return STRICT_DEFAULT[f]
    return "hard" if f.startswith(("limit:", "cells:")) else ""


#: WORD-tmp5: how strict a limit is, said after the row's figures ("..., the worst 22°. You said this limit is loose.")
LOOSE_TAIL = ". You said this limit is loose"
HARD_TAIL = ". You said this limit is hard"


def _strict_report(r: dict) -> None:
    """NOTE-14 on a measured row, from the strictness the user SAID (row "strictness"): a flexible limit outside is a
    target told with how many and by how much - never "not met"; a hard edge length is judged (met only with no
    element outside). A row with no strictness said is as every route reports it. NOTE-14 (amended): a shell's
    quality limit (a row the route marked `aim`) is an aim unless the user said it is hard - outside what they allowed
    it is told with its shares (within, in the band, beyond), never "not met"; said hard, it is judged as before."""
    said = r.get("strictness")
    if str(r.get("field") or "").startswith("cells:"):
        # NOTE-new6: a count is judged by the one count rule; "around" is its band, never a flexible limit
        return
    if r.get("aim"):
        if said == "hard":
            r["aim"] = False
        else:
            if r.get("met") is False:
                r.update(met=None, target=True)
            return
    # WORD-tmp5: how strict, said after the figures in plain words - never a bare "flexible - " / "hard - " in front
    if said == "flexible" and r.get("met") is False:
        r.update(met=None, target=True, flexible=True, delivered=f"{r.get('delivered')}{LOOSE_TAIL}")
    elif said == "flexible" and r.get("target") and r.get("met") is None:
        r.update(flexible=True, delivered=f"{r.get('delivered')}{LOOSE_TAIL}")
    elif said == "hard" and r.get("met") is None and r.get("target") and r.get("outside") is not None:
        r.update(met=int(r.get("outside") or 0) == 0, target=False, hard=True,
                 delivered=f"{r.get('delivered')}{HARD_TAIL}")


#: FEAREQ-new2 (amends NOTE-new2): a size for the whole mesh is met when the typical element - measured where the
#: size is the size (the solid away from its refined zones, the shell on its flats) - is within this share of it
#: either way (it was 1.5 times either way: 2.5 mm built for 2 mm was told "met")
GLOBAL_MET_BAND = 0.10
#: NOTE-14: built this many times finer than the size asked, the size is told finer than asked, with why (finer_global)
FAR_FINER = 1.5


def global_met(asked_mm: float, typical_mm: float) -> bool:
    """FEAREQ-new2: whether the whole mesh's typical element meets the size asked for it (within GLOBAL_MET_BAND)."""
    return asked_mm > 0 and abs(typical_mm - asked_mm) <= GLOBAL_MET_BAND * asked_mm * (1 + 1e-9)


def finer_global(row: Mapping, asked_mm: float, typical_mm: float, extent_mm: float) -> dict | None:
    """NOTE-14 on a size for the whole mesh that came out far finer than asked (under half of it): the row says the
    same true thing the plan does - what was asked, what was built, and why it is finer (the part is smaller than the
    size, or its walls, holes and curves need smaller elements to keep their shape). Flexible (the default for a size)
    it is information, never "not met"; hard it is told not met, with the same why. None when it is not that far finer
    (NOTE-new2: under the size over FAR_FINER; it was under half of it, so 2.2 mm for 4 mm was told "met")."""
    if not (asked_mm > 0 and 0 < typical_mm < asked_mm / FAR_FINER):
        return None
    across = (f"your part is {_g(extent_mm)} mm across, so " if 0 < extent_mm < 3.0 * asked_mm else "")
    said = (f"elements are about {_g(typical_mm)} mm, finer than the {_g(asked_mm)} mm asked: {across}its walls, holes "
            "and curves need smaller elements to keep their shape")
    if strictness(row) == "hard":
        return {"met": False, "delivered": said}
    return {"met": None, "finer_than_asked": True, "delivered": said}


def carried(row: Mapping) -> dict:
    """NOTE-14: what a route's report row carries over from its requirement row: the strictness the user said."""
    return {**({"strictness": row["strictness"]} if row.get("strictness") in STRICTNESS else {}),
            # VER-mark12: a mark's ask is reported in the mark's own row (mark_rows), not in the notes' count
            **({"mark": int(row["mark"])} if row.get("mark") else {}),
            **({"spot": True} if row.get("spot") else {})}


def finish_report(rows: list[dict], n: int, definitions: str) -> dict:
    """The report every route gives: its rows, each with the elements outside what was asked (`excess`: 0 when
    met - what the result's row and the verdict read), how many were met and missed, and how the figures are
    measured."""
    # VER-shmark7: a row said word for word by an earlier row is told once (c05, 10 Dec: one mark on a flat face and a
    # hole's wall read "Finer elements at the place you marked: not fully met - ..." twice, and the count said 2)
    seen: set[tuple] = set()
    once = []
    for r in rows:
        # VER-mark36: the mark's NUMBER is in the key - two marks asking the same thing in the same words are two rows
        key = (str(r.get("asked") or ""), str(r.get("delivered") or ""), r.get("met"), int(r.get("mark") or 0))
        if key[0] and key in seen:
            continue
        seen.add(key)
        once.append(r)
    rows[:] = once
    for r in rows:
        _strict_report(r)
        r["excess"] = 0 if r["met"] is not False else max(
            1, int(r.get("beyond") or 0),
            int(r.get("outside") or 0) - int(math.floor(float(r.get("share") or 0.0) * n + 1e-9)))
    return {"rows": rows, "met": sum(1 for r in rows if r["met"] is True),
            "missed": sum(1 for r in rows if r["met"] is False), "definitions": definitions}


#: NOTE-10: the fields the flow route reads that a solid or a shell mesh answers on its own terms
FLOW_FIELDS = ("near_wall", "local", "cells:target", "cells:ceiling", "cells:floor", *(f"layers:{w}" for w in LAYERS))

#: NOTE-new6: ONE COUNT RULE ON EVERY ROUTE (solid, shell, flow). "About / around / roughly N" (a target) is met when
#: the delivered mesh is within COUNT_BAND of N either way; "at most N" (a ceiling) when it has N or fewer; "at least
#: N" (a floor) when it has N or more. Outside, it is not met - said with the count built and why - and how strict the
#: user said it is never moves it ("around" is the band itself). 15%: the planners aim at N itself (FEA within 5%,
#: the flow planners on their calibrated estimates), and a wider band let real misses read as met (25% held 0.76 N as
#: met; the flow route's 0.75-1.33 N held a third over). The shell plan's re-aim and the FEA plan's line use it too.
COUNT_BAND = 0.15
#: NOTE-new6: "exactly N" is held to this share; a tolerance the user typed with the count ("500k +/- 5%") is theirs
COUNT_EXACT = 0.02
_COUNT_OWN = re.compile(r"(?:±|\+/-|\+-|\bwithin\b|\bplus or minus\b)\s*(\d+(?:\.\d+)?)\s*(?:%|percent\b)", re.I)
_COUNT_EXACTLY = re.compile(r"\b(?:exact(?:ly)?|precisely)\b", re.I)


def count_tolerance(kind: str = "", quote: str = "") -> float:
    """NOTE-new6: the share an "about N" count may miss by and still be met - the same on every kind of mesh (solid,
    shell, flow): COUNT_BAND, unless the user's own words with the count (`quote`) give a tolerance ("+/- 5%",
    "within 10%") or say "exactly" (COUNT_EXACT)."""
    q = str(quote or "")
    m = _COUNT_OWN.search(q)
    if m:
        return max(0.0, float(m.group(1)) / 100.0)
    if _COUNT_EXACTLY.search(q):
        return COUNT_EXACT
    return COUNT_BAND


def count_quote(req: Mapping | None, field: str) -> str:
    """The user's words for the count row `field` of a requirement set ('' when none)."""
    return next((str(r.get("quote") or "") for r in (req or {}).get("rows") or []
                 if isinstance(r, Mapping) and r.get("field") == field), "")


def count_met(built: float, asked: float, what: str = "target", *, band: float | None = None) -> bool:
    """NOTE-new6: whether `built` elements or cells meet a count of `asked` of kind `what` ("target", "ceiling",
    "floor"; a field "cells:<what>" is read too) - a target within `band` (COUNT_BAND by default; count_tolerance
    for the user's own words) either way, a ceiling or a floor one-sided. True with nothing asked."""
    w = str(what or "target").split(":", 1)[-1]
    b, a = float(built or 0), float(asked or 0)
    if a <= 0:
        return True
    if w == "ceiling":
        return b <= a
    if w == "floor":
        return b >= a
    share = COUNT_BAND if band is None else float(band)
    return abs(b - a) <= share * a * (1.0 + 1e-9)


def count_row(field: str, asked: float, built: int, *, unit: str = "cells", why: str = "", quote: str = "") -> dict:
    """NOTE-new6: a count's row on the delivered mesh, the same on every route: met inside the rule (count_met, with
    the band the user's words `quote` give), else not met with the count built against the count asked and `why`
    (the route's own reason, in plain words)."""
    n, a = int(built or 0), int(round(float(asked or 0)))
    one = unit[:-1] if unit.endswith("s") else unit
    if n <= 0:
        return {"applied": True, "met": None, "delivered": f"the {one} count was not measured"}
    if count_met(n, a, field, band=count_tolerance(quote=quote)):
        return {"applied": True, "measured": n, "met": True, "delivered": f"the mesh has {n:,} {unit}"}
    w = str(field).split(":", 1)[-1]
    if w == "ceiling":
        said = f"{n:,} {unit}, over your limit of {a:,}"
    elif w == "floor":
        said = f"{n:,} {unit}, under your minimum of {a:,}"
    else:
        said = f"{n:,} {unit} of the {a:,} asked"
    return {"applied": True, "measured": n, "met": False, "delivered": said + (f": {why}" if why else ""),
            **({"why": why} if why else {})}


def tell_count_why(rep: Mapping | None, why: str) -> None:
    """NOTE-new6: a route that learns why its count was missed only after the report was made (the shell's re-aim)
    adds it to the missed count rows that carry no reason yet."""
    for r in (rep or {}).get("rows") or [] if isinstance(rep, Mapping) else []:
        if (why and isinstance(r, dict) and str(r.get("field") or "").startswith("cells:") and r.get("met") is False
                and not r.get("why")):
            r.update(why=why, delivered=f"{r.get('delivered')}: {why}")


#: NOTE-new1: the kind of FEA mesh the run builds ("solid", "shell", "mixed"), kept on the reading it says
HERE_KEY = "mesh_as"
_NO_LAYERS_HERE = "a solid or shell mesh has no boundary layers or wall cells; they are a CFD setting"


def not_on_route(field: str, route: str, here: str = "", row: Mapping | None = None, req: Mapping | None = None) -> str:
    """Why a row of `field` cannot be applied on this route at all - the same reason the result's row gives - else
    "": on a solid or shell (route "fea") boundary layers and a size at the walls; on any route a control every one of
    the route's lanes declares NotHere (contracts/mesh_controls: files in millimetres). NOTE-new1: with the kind of
    FEA mesh the run builds (`here`, "solid" or "shell") and the row, what that kind never takes (a skew limit on a
    solid's tetrahedra, a thickness on either: engines/fea_requirements and shell_requirements never_here)."""
    f = str(field or "")
    if f.startswith(NOT_PLACED):
        return NOT_PLACED_WHY            # NOTE-34: typed with a pick, placed nowhere (_picked_kinds)
    if route == "fea" and (f == "near_wall" or f.startswith("layers:")):
        return _NO_LAYERS_HERE
    if route == "fea" and here in ("solid", "shell") and row is not None:
        if here == "solid":
            from meshpipeline.engines.fea_requirements import never_here
        else:
            from meshpipeline.engines.shell_requirements import never_here
        why = never_here(row, req)
        if why:
            return why
    if f.startswith("control:") and route in ("fea", "flow"):
        c = _MC.CONTROLS.get(f.split(":", 1)[1])
        lanes = [ln for ln, (_e, r) in _MC.LANES.items() if r == route]
        got = [c.lanes.get(ln) for ln in lanes] if c else []
        if got and all(isinstance(x, _MC.NotHere) for x in got):
            return str(got[0].why)  # type: ignore[union-attr]
    return ""


def elements_row(field: str, req: Mapping, n: int, kind: str, *, why: str = "") -> dict | None:
    """A flow field (FLOW_FIELDS) on a solid or a shell mesh of `n` elements: a count is measured against what
    was asked (NOTE-new6, count_row - `why`: the plan's reason when it is missed); a size in a place is the
    sizes-per-part step's; boundary layers and a size at the walls are not built on this kind of mesh - told. None
    for any other field."""
    if field.startswith("cells:"):
        asked = float(((req.get("cells") or {}).get(field.split(":", 1)[1])) or 0.0)
        return count_row(field, asked, int(n), unit="elements", why=why, quote=count_quote(req, field))
    if field == "local" and kind == "shell":
        # SHMESH-26: a shell handed no parts reading (a mixed mesh's shell, a surface file) does not size one named
        # place - never told as applied. The shell route's own row is engines/shell_places.row (SHMESH-52)
        return {"applied": False, "met": None,
                "delivered": "not applied - a size in one named place is not applied on this shell yet; the whole "
                             "shell takes the sizes asked for the whole mesh"}
    if field == "local":
        return {"applied": True, "met": None,
                "delivered": "sizes in a named place are set part by part (see the lines about your parts)"}
    if field == "near_wall" or field.startswith("layers:"):
        return {"applied": False, "met": None,
                "delivered": f"not applied - a {kind} mesh has no boundary layers or wall cells; they are a "
                             "CFD setting"}
    return None


def line(row: Mapping) -> str:
    """One requirement as the user reads it after the mesh: what was asked, then what was delivered. Never "met"
    unless it was measured and reached."""
    asked = str(row.get("asked") or "")
    asked = asked[:1].upper() + asked[1:]
    if row.get("from") == "stage":
        # the shell line's own choice (engines/meshing_standard STD-4)
        asked += " (chosen on the stage)"
    elif row.get("from"):
        # a run with a team meshing standard (engines/meshing_standard): each row says where it came from
        asked += f" (from your {row['from']})"
    # (what was delivered may be a whole sentence of its own: one full stop, never two - dev, 11 Dec, "... with the
    # sizes you set..")
    tail = str(row.get("delivered") or "").rstrip()
    tail = tail[:-1] if tail.endswith(".") and not tail.endswith("..") else tail
    if row.get("met") is True:
        return f"{asked}: met" + (f" - {tail}." if tail and tail != "every element is inside it" else ".")
    if row.get("met") is False:
        # NOTE-new6: a count is one number - met or not met, never "not fully"
        how = "not met" if str(row.get("field") or "").startswith("cells:") else "not fully met"
        return f"{asked}: {how} - {tail if row.get('delivered') is not None else None}."
    return f"{asked}: {tail if row.get('delivered') is not None else None}."


# NOTE-33: EVERY ASK ENDS IN EXACTLY ONE OF THREE: met; met differently (the next best, a setting not measured, a
# shell's aim, a limit said flexible, finer than asked with its why - each said how, with its number); not met (said
# why - measured and missed, not applied, or not checked at all). There is no fourth bucket: "applied as a setting"
# is met differently, never met, and never silently nothing.
MET, DIFFERENTLY, NOT_MET = "met", "met_differently", "not_met"
#: what a row of a report that could not be worked out says (engines/fea_requirements.unchecked)
UNCHECKED_WORDS = "could not be checked on the built mesh"


def bucket(row: Mapping) -> str:
    """NOTE-33: which of the three a report row is (MET, DIFFERENTLY, NOT_MET). Pure."""
    if row.get("unchecked"):
        return NOT_MET
    if row.get("aim_not_reached"):
        return DIFFERENTLY             # SHELL-new1: a shell's aim not reached is told as what it is
    if row.get("met") is True:
        return MET
    if row.get("met") is False:
        return NOT_MET
    if row.get("applied") is False and not row.get("already_finer"):
        return NOT_MET
    return DIFFERENTLY


def asks_tally(rep: Mapping | None) -> dict:
    """WORD-tmp1: THE ONE COUNT OF THE TYPED ASKS a finished run reads - the headline, the review line and the closing
    message all count from here: {"total": the things someone typed (a row we proposed ourselves, `proposed`, is no ask
    of theirs), "missed": those the built mesh did not meet - measured and not met, or not applied at all}. A shell's
    aim not reached (SHELL-new1: met None) and a limit the user said is flexible are not misses: they are told as what
    they are. {"total": 0, "missed": 0} with nothing typed."""
    # VER-mark24: a mark's ask is counted once, by the change's own rows (final_result.marks_not_made_words) - never
    # here too (case 6, 10 Dec: one mark read "1 of the 3 things you asked for was not met")
    rows = [r for r in ((rep or {}).get("rows") or [] if isinstance(rep, Mapping) else [])
            if isinstance(r, Mapping) and r.get("proposed") is not True and not r.get("mark")]
    missed = [r for r in rows if bucket(r) == NOT_MET]
    unchecked = sum(1 for r in missed if r.get("unchecked"))
    return {"total": len(rows), "missed": len(missed), **({"unchecked": unchecked} if unchecked else {})}


def report_words(rep: Mapping | None) -> list[str]:
    """A report in plain words, one line per requirement ([] with none)."""
    return [line(r) for r in (rep or {}).get("rows") or []]


def told_status(r: Mapping) -> tuple[str, str, str]:
    """(how a row that is told, not judged, stands; its status in plain words; its measured figure in words) for a
    requirement row with no met / not met: an edge-length target with its share outside, the nearest there is, a
    setting applied, or not applied. NOTE-14: a limit the user said is flexible, outside in places, is "Flexible" -
    never "Met", never "not met" - with the share outside (of a quality limit: "outside", it may bound either way).
    A shell's aim (NOTE-14 amended) past what was allowed is "Nearly all" (or "Most"), with the share past it."""
    if r.get("aim") and r.get("target"):
        return "aim", str(r.get("aim_status") or "Nearly all"), str(r.get("aim_shown") or "")
    if r.get("aim_not_reached"):
        # SHELL-new1: a shell's edge length missed is an aim not reached - told with the share outside, never "not met"
        side = "under" if str(r.get("field") or "") == "min_edge" else "over"
        return "aim", "Aim not reached", f"{float(r.get('outside_pct') or 0.0):g}% of elements {side}"
    if r.get("target"):
        share = float(r.get("outside_pct") or 0.0)
        f = str(r.get("field") or "")
        side = "under" if f == "min_edge" else "outside" if f.startswith("limit:") else "over"
        status = ("Flexible" if r.get("flexible") else "Target, not met") if r.get("outside") else "Met"
        return "target", status, f"{share:g}% of elements {side}" if r.get("outside") else "0 outside"
    if r.get("finer_than_asked"):
        # NOTE-14: a size the part's shape built far finer than asked (finer_global), with the size built
        built = r.get("measured")
        return "finer", "Finer than asked", f"about {_g(float(built))} mm" if isinstance(built, (int, float)) else ""
    if r.get("nearest"):
        return "nearest", "Nearest there is", ""
    if r.get("already_finer"):
        # NOTE-xx: a place asked finer with no number that the rules had already made finer: nothing changed
        built = r.get("measured")
        return ("already", "Already finer - nothing changed",
                f"about {_g(float(built))} mm" if isinstance(built, (int, float)) else "")
    if r.get("applied") is False:
        return "not_applied", "Not applied", ""
    if r.get("differently"):
        # NOTE-33 / NOTE-40: the next best, made and said how (a part kept solid with no plate in it, ...)
        return "differently", "Met differently", ""
    return "setting", "Applied (a setting)", ""


def _asked_label(r: Mapping) -> str:
    """A row's label in the result's list: where it came from - the stage, the notes or settings, or (NOTE-xx, a row
    nobody typed: `proposed`) the default, never "You asked"."""
    came = str(r.get("from") or "")
    if r.get("proposed") is True:
        return f"{DEFAULT_LEAD}: {r.get('asked')}"
    return (f"Chosen on the stage: {r.get('asked')}" if came == "stage"
            else f"Your {came} ask: {r.get('asked')}" if came else f"You asked: {r.get('asked')}")


def asked_rows(quality: Mapping | None, *, source: str = "your notes", told: bool = False) -> list[dict]:
    """THE USER'S OWN REQUIREMENTS as rows of the result's and the verdict's one list of limits (quality.json's
    "requirements", written by the route that measured them): each measured as the elements outside what was
    asked (0 when met), with the plain line that says asked against delivered (`said`). One not reached is a
    note - the mesh is delivered - never a failure. `told` (the report's own list): EVERY typed ask has its row, met
    or not - one with nothing to judge it by (an edge-length target past its share, the nearest there is, a setting,
    not applied) too, with its status and figure in plain words (`told`, `status`, `shown`), never judged (measured 0)
    and never a verdict's limit (m485w round 15: the table showed only the asks that passed)."""
    rep = (quality or {}).get("requirements")
    out = []
    for r in (rep.get("rows") if isinstance(rep, Mapping) else None) or []:
        if not isinstance(r, Mapping):
            continue
        # NOTE-14: a limit the user said is flexible, outside in places, and a size built far finer than asked are
        # told like any target - information, never a verdict's limit (both read "0 | exactly 0 | Met", case F1)
        if r.get("met") not in (True, False):
            if not told:
                continue
            kind, status, shown = told_status(r)
            label = _asked_label(r)
            out.append({"key": f"asked_{r.get('id')}", "label": label, "op": "==", "limit": 0, "measured": 0,
                        "said": line(r), "source": source, "told": kind, "status": status, "shown": shown})
            continue
        came = str(r.get("from") or "")
        label = _asked_label(r)
        out.append({"key": f"asked_{r.get('id')}",
                    "label": label,
                    "op": "==", "limit": 0, "measured": int(r.get("excess") or 0), "said": line(r),
                    "source": ("the stage" if came == "stage" else source.replace("your notes", f"your {came}", 1))
                    if came else source})
    return out


def ask_said(r: Mapping) -> str:
    """One ask of the closing message's list: what was asked, where it came from, its outcome in the result's own
    words, and what was built ("Aspect ratio under 5 (from your notes): not fully met - 0.0163% of elements (137) are
    over 5."). An ask with nothing to judge it by says its status (`told_status`: "nearest there is", "target, not
    met", ...)."""
    said = line(r)
    built = str(r.get("delivered") or "")
    if r.get("met") in (True, False) or not built:
        return said
    # (line(): "<asked><from>: <delivered>." - delivered without its own full stop when it is a sentence)
    built = built.rstrip()
    built = built[:-1] if built.endswith(".") and not built.endswith("..") else built
    head = said[:len(said) - len(built) - 3]
    status = told_status(r)[1].lower()
    built = built.replace("a target - ", "", 1)     # the status says so
    # (a limit said loose or hard says so after its figures, WORD-tmp5: no "flexible - " in front of them)
    told = built.lower().startswith(status) or built.endswith((LOOSE_TAIL, HARD_TAIL))
    return f"{head}: {built}." if told else f"{head}: {status} - {built}."


def asks_said(rep: Mapping | None) -> str:
    """Every ask of the report, one after another (`ask_said`); "" with none. Said after `summary` in the closing
    message, whole: the user reads each thing asked for with its outcome."""
    return " ".join(ask_said(r) for r in (rep or {}).get("rows") or []
                    if isinstance(r, Mapping) and r.get("asked") and r.get("proposed") is not True
                    and not r.get("mark"))


_ABOUT = re.compile(r"^(.*?)\s+(?:are|is)\s+about\s+[\d.]+\s*mm$")


def _judged(said: str, direction: str, before: float, after: float) -> tuple[str, str]:
    """VER-mark21: (status, words) of a mark asked finer or coarser with both sizes measured and no size aimed at - done
    when it moved by mark_measure.CHANGED_SHARE or more the way asked, not done otherwise, said with both numbers
    ("elements on the flat face went from about 0.083 mm to about 0.17 mm")."""
    from meshpipeline.engines.mark_measure import _g as g
    from meshpipeline.engines.mark_measure import judge
    verdict = judge(before, after, direction)
    m = _ABOUT.match(" ".join(str(said or "").split()))
    head = m.group(1) if m else (str(said or "").strip() or "elements there")
    if verdict == "changed":
        return "done", f"{head} went from about {g(before)} mm to about {g(after)} mm"
    if verdict == "other_way":
        return "not_done", f"{head} went the other way: about {g(before)} mm before, about {g(after)} mm now"
    return "not_done", f"{head} kept their size: about {g(before)} mm before, about {g(after)} mm now"


def mark_rows(rep: Mapping | None, *, spot_kinds: tuple[str, ...] = ()) -> list[dict]:
    """VER-mark12 / VER-mark13: the report's rows that are a mark's ask, as the mark's row of the result
    (engines/mark_rework.RESULTS: {ordinal, kind, status, said, measured}). Done only when the numbers show it: met, or a
    size measured at or under (over, for coarser) the size aimed at; partly when built but short of it, or when a spot
    marked by a click was sized on the whole face (`spot_kinds`: the asks this route sizes inside the spot's ball - the
    others are made on the whole face, and said so). [] with none."""
    out = []
    for r in (rep or {}).get("rows") or []:
        if not isinstance(r, Mapping) or not r.get("mark"):
            continue
        coarser = bool(r.get("coarser"))
        kind = "coarser" if coarser else "size"
        got, target, before = r.get("measured"), r.get("target_mm"), r.get("before_mm")
        said = str(r.get("delivered") or "")
        if r.get("applied") is False:
            status = "not_done"
        elif r.get("met") is True:
            status = "done"
        elif r.get("met") is False:
            status = "partly"
        elif got is not None and target:
            ok = float(got) >= 0.75 * float(target) if coarser else float(got) <= 1.3 * float(target)
            status = "done" if ok else "partly"
            if not ok:
                said += f" - short of the {_g(float(target))} mm aimed at"
        elif got is not None and before and (r.get("mark_ask") or ("coarser" if coarser else "")) in ("finer", "coarser"):
            # VER-mark21: no size aimed at, but the size the last mesh had there IS known - judged by the two measures
            # (mark_measure.judge), never said "not known"
            status, said = _judged(said, str(r.get("mark_ask") or "coarser"), float(before), float(got))
        else:
            status = "partly"
            said += (" (not measured on the built mesh)" if got is None else
                     "; the size the last mesh had there is not known, so the change is not confirmed")
        if r.get("spot") and status != "not_done" and kind not in spot_kinds and not r.get("at_spot"):
            status = "partly"
            said += "; made on the whole face, not only the spot you marked"
        measured = []
        if got is not None:
            measured.append({"what": "element size at the mark", "before": before, "after": float(got), "unit": "mm"})
        out.append({"ordinal": int(r["mark"]), "kind": kind, "status": status, "said": said.strip(),
                    "measured": measured, "rule": "VER-mark12",
                    **({"why": said.strip()} if status == "not_done" else {})})
    return out


def closing(said: str, rep: Mapping | None) -> str:
    """The closing message's requirements remark: the short count line (`summary`, led by where the asks came
    from), then every ask with its outcome (`asks_said`). Recorded whole (contracts/user_notes.record_remark)."""
    return " ".join(x for x in (said, asks_said(rep) if said else "") if x)


def summary(rep: Mapping | None, *, kind: str = "mesh", not_applied: int | list | tuple = 0) -> str:
    """The short line the closing message carries ("From your notes: ..."): how many of the things asked for there
    are, by outcome (counts only; `closing` adds each ask with what was built), and how many things the notes say
    about the mesh that no setting of ours matches (`not_applied`, NOTE-8). "" with nothing to say."""
    # VER-mark12: a mark's ask is said once, in the mark's own row of the result (mark_rows), never counted here too
    every = [r for r in (rep or {}).get("rows") or [] if isinstance(r, Mapping) and not r.get("mark")]
    # NOTE-xx: ONLY WHAT SOMEONE TYPED IS "YOU ASKED FOR": a row nobody typed (`proposed`, our own default - a flow
    # condition the plan assumed, say) is listed apart as ours; with nothing typed there is no count line at all
    rows = [r for r in every if r.get("proposed") is not True]
    ours = defaults_said([r for r in every if r.get("proposed") is True])
    named = []
    if isinstance(not_applied, (list, tuple)):
        # NOTE-xx: the things not applied are NAMED in the line itself - "(listed with the result)" named nothing
        # (3 Dec, a shell run: "two rows around every hole" said only in the run box)
        named = [str(w).removeprefix("Not applied: ").rstrip(".") for w in not_applied if str(w).strip()]
        not_applied = len(named)
    extra = (f"{not_applied} other thing{'' if not_applied == 1 else 's'} your notes say about the mesh could not "
             + (f"be applied: {'; '.join(named)}" if named else "be applied (listed with the result)")) \
        if not_applied else ""
    if not rows:
        alone = (extra + ".").replace(" other thing", " thing") if extra else ""
        return " ".join(x for x in (alone, ours) if x)
    # NOTE-33: EVERY LINE THE USER WROTE IS COUNTED IN ONE OF THREE: met, met differently, not met (`bucket`) - each
    # ask with what was built, the next best's how and the miss's why, is said after it (`asks_said`, never cut).
    # "Of the 2 things you asked for: 0 met; 1 applied as a setting; 1 finer than asked" read as a pass (dev, 11 Dec)
    n = len(rows)
    got = [bucket(r) for r in rows]
    met, other, missed = got.count(MET), got.count(DIFFERENTLY), got.count(NOT_MET)
    out = f"Of the {n} thing{'' if n == 1 else 's'} you asked for: {met} met"
    if other:
        out += f", {other} met differently"
    if missed:
        out += f", {missed} not met"
    if extra:
        out += f". {extra}"
    return out + "." + (f" {ours}" if ours else "")


def defaults_said(rows: list) -> str:
    """NOTE-xx: the rows nobody typed (`proposed`), said apart as the defaults ("Defaults, not typed by you:
    inlet velocity 2 m/s; outlet pressure 0 Pa."); "" with none. Pure."""
    asked = [str(r.get("asked") or "").strip().rstrip(".") for r in rows if isinstance(r, Mapping)]
    asked = [a for a in asked if a]
    if not asked:
        return ""
    return f"{DEFAULT_LEAD}{'' if len(asked) == 1 else 's'}, not typed by you: {'; '.join(asked)}."


#: the most lines said live before meshing (the rest are in the plan's words on the result)
MAX_LIVE = 14
_LIVE = (("=", " is "), ("<", " under "), (">", " over "), ("{", "("), ("}", ")"), ("`", "'"), ("_", " "))


def _lines_of(sec: Mapping | None, fields: tuple[str, ...]) -> set[str]:
    """The "From your ..." lines words() says for the rows of these fields."""
    rows = ((sec or {}).get("requirements") or {}).get("rows") or [] if isinstance(sec, Mapping) else []
    return {f"From your {r.get('from') or 'notes'}: {r.get('asked')}." for r in rows
            if isinstance(r, Mapping) and str(r.get("field") or "").startswith(fields)}


#: the lines that tell back the user's own words, quoted ("Not applied: "..." - ...")
_TOLD_LEADS = ("Not applied", NOT_MESH_LEAD, GUIDANCE_LEAD)
_QUOTED = re.compile(r'"([^"]+)"')


def live_quotes(line: str) -> tuple[str, ...]:
    """The user's own words a told line quotes (the narration guard judges only our words around them); () for any
    other line - a line of ours that quotes nothing of the user's is judged whole."""
    w = str(line or "")
    return tuple(_QUOTED.findall(w)) if w.startswith(_TOLD_LEADS) else ()


def live_words(sec: Mapping | None, *, told_elsewhere: tuple[str, ...] = ()) -> list[str]:
    """words(), fit for the live commentary (contracts/narration's guard takes no "=", "<", ">" or snake_case: a
    quote of the user's own line is said with those spelled out). At most MAX_LIVE lines. `told_elsewhere`: fields
    the route says itself, with their outcome (the FEA plan's element count, PLAN-fea-27) - one line per fact."""
    gone = _lines_of(sec, told_elsewhere) if told_elsewhere else set()
    out = []
    for w in words(sec):
        if w in gone:
            continue
        for a, b in _LIVE:
            w = w.replace(a, b)
        out.append(" ".join(w.split()))
    if len(out) > MAX_LIVE:
        out = [*out[:MAX_LIVE - 1], f"And {len(out) - MAX_LIVE + 1} more from your notes, listed with the result."]
    return out


# #
# asking
# #

class _Blank:
    """A reading that read nothing (VER-mark3: the marks' own asks still stand on it)."""

    class _Call:
        name = TOOL
        arguments = json.dumps({"stated_unit": "none", "sizes": [], "counts": [], "layers": [], "local": [],
                                "physics": [], "element_kind": [], "limits": [], "other": [], "controls": [],
                                "strictness": [], "applies_to": {"whole": [], "lines": []}})

    tool_calls = (_Call(),)


async def decide(state: Mapping, *, route: str = "", job_id: str = "", run=None, enabled: bool = True,
                 wait_s: float = TIMEOUT_S) -> dict:
    """The reading for this run: section "none" (no words to read, or the step off - no model asked, NOTE-9),
    "used", or why nothing was applied. Never raises (but a fenced worker's stale publish)."""
    if not enabled or not wanted(state):
        return section("none")
    msgs = await asyncio.to_thread(messages_for, state, route=route, vision=sees_pictures())
    t = tool()
    key = _key(msgs, t)
    notes = notes_text(state)
    user_id = str((state or {}).get("user_id") or "")

    def answered(rr, source: str) -> dict | None:
        args = _args_of(rr) if rr is not None else None
        if args is None:
            return None
        req, dropped, not_applied = check(args, notes, route)
        # NOTE-17: what was typed with picked faces is for those faces (never the global size)
        from meshpipeline.contracts.user_notes import own_notes
        req = bind_picks(req, own_notes((state or {}).get("user_notes") or []), cells=route == FLOW)
        if route == FLOW:
            # CFDREQ-64: boundary layers typed with faces picked are for those faces, never every wall
            from meshpipeline.engines import cfd_layers_here as LH
            not_applied = LH.scope(req, own_notes((state or {}).get("user_notes") or []), not_applied)
            # VER-mark26: a mark's own layer or cell ask is met at the mark after the mesher and told on its row
            not_applied = mark_told(not_applied, own_notes((state or {}).get("user_notes") or []))
        # VER-mark16: "finer overall" asked on a delivered mesh with no mark is a step of the whole mesh's size (on
        # the routes that apply it; elsewhere it stays told as not applied)
        if route in WHOLE_CHANGE_ROUTES:
            not_applied = whole_change(req, not_applied, own_notes((state or {}).get("user_notes") or []))
        return section("used", requirements=req, dropped=dropped, not_applied=not_applied, key=key, source=source)

    def without(status: str, why: str) -> dict:
        """The AI gave no usable reading just now: its SAVED reading of these same words when there is one (the
        result never depends on the AI being available), else nothing applied, and said."""
        from meshpipeline.contracts.decision_cache import recorded_answer

        saved = answered(recorded_answer("builder", messages=msgs, tools=[t], tool_choice=_choice(t), job_id=job_id,
                                         user_id=user_id), "saved")
        if saved is not None:
            saved["note"] = f"The AI was not available just now ({why}); its saved reading of these same words was used."
            return saved
        marked = answered(_Blank(), "marks")
        got = requirements_of(marked) or {}
        if marked is not None and (got.get("local") or got.get(MARK_LOCAL) or got.get(WHOLE_CHANGE)):
            # VER-mark3: a mark's typed ask (finer, coarser, a size there) is met even with no reading of the words;
            # VER-mark20: so is a step of the whole mesh asked on a delivered mesh ("a bit finer overall") - read in code
            marked["note"] = (f"The AI was not available just now ({why}); what each mark asked, and a step of the "
                              "whole mesh's size, were still applied.")
            return marked
        logger.warning("mesh requirements: no reading (%s) and none saved - nothing applied - job_id=%s", why, job_id)
        return section(status, key=key, source="rules (nothing saved)", note=UNREAD_WORDS)

    if wait_s < MIN_WAIT_S:
        return without("no_time", "no time to spare")
    from meshpipeline.contracts import execution_guard as _fence
    from meshpipeline.contracts import model_inference as llm_router

    # FENCE: a fenced worker must not spend provider budget on a run a newer generation owns
    await _fence.assert_still_owner("mesh requirements")
    try:
        rr = await asyncio.wait_for(llm_router.call_builder_model(
            msgs, tools=[t], tool_choice=_choice(t), job_id=job_id, user_id=user_id),
            timeout=min(TIMEOUT_S, float(wait_s)))
    except StaleExecutionPublish:
        raise
    except Exception as exc:  # noqa: BLE001 - the AI never fails a run
        return without("failed", type(exc).__name__)
    note = getattr(run, "note_plan_round", None)
    if callable(note):
        note(rr)
    if getattr(rr, "failure_marker", ""):
        return without("failed", str(rr.failure_marker))
    got = answered(rr, "model")
    return got if got is not None else without("invalid", "it gave no reading")


__all__ = ["NO_SETTING_MATCHES", "not_applied_line", "FILE", "KINDS", "KIND_WORDS", "PREFERRED_WORDS", "kind_in_words",
           "prefers_quads", "MAX_LIVE", "asked_rows", "change_of", "not_applied_words", "finish_report", "limit_row", "line", "live_words",
           "pct", "report_words", "share_words", "summary", "MEASURES", "RULE_NOTHING", "RULE_NOT_APPLIED", "RULE_READ", "SHAPES", "SIZES", "SYSTEM",
           "TOOL", "UNITS_MM", "UNREAD_WORDS", "check", "decide", "decisions", "empty", "is_empty", "limit_words",
           "messages_for", "notes_text", "read", "requirements_of", "section", "tool", "wanted", "words", "write"]
