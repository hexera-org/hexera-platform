# Responsibility: The "Your model" panel drawn from a kept reading and the part's facts (NOTE-spec3, NOTE-52): the spec as
# the user sees it (the reading with their edits on top, its bodies named as the Parts list names them), each row's
# point and outline on the part, the key of the words a reading was made for, what the plan takes from a held reading,
# and the record kept when the words are read.
# Boundaries: pure; reads the record and the facts it is given, stores nothing, asks no model.
# Collaborates with: application/model_spec.py (view, read_now, plan_kinds, plan_sizes: it imports these names back),
# contracts/model_spec.py; rust/model-spec-view-rs is checked against this module.
"""THE "YOUR MODEL" PANEL FROM A KEPT READING: text moved unchanged out of application/model_spec.py."""
from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping, Sequence

from meshpipeline.contracts import body_names as BN
from meshpipeline.contracts import model_spec as MS
from meshpipeline.contracts.plan_words import plan_engine_words


def key_of(words: list[dict], facts: Mapping | None) -> str:
    return hashlib.sha256(json.dumps({"w": words, "f": facts}, sort_keys=True, default=str).encode()).hexdigest()[:20]


def _ids(facts: Mapping | None) -> list[str]:
    return [str(b["id"]) for b in (facts or {}).get("bodies") or []]


def spec_of(record: Mapping, facts: Mapping | None = None) -> dict:
    """The reading with the user's edits on top (NOTE-spec3), checked; its bodies named as the Parts list names them
    (NOTE-52, with_body_names)."""
    spec = MS.with_edits(record.get("read") or MS.empty(), record.get("edits") or [],
                         bodies=_ids(facts) if facts else None)
    return with_body_names(spec, facts) if facts else spec


def file_names(facts: Mapping | None) -> dict[str, str]:
    """Each body's own name from the file, where it reads as one (contracts/body_names.readable)."""
    return {k: n for k, v in BN.of_rows((facts or {}).get("bodies")).items() if (n := BN.readable(v))}


def with_body_names(spec: Mapping, facts: Mapping | None) -> dict:
    """NOTE-52: the spec's bodies and its card rows about parts carry the name the Parts list shows - the file's own
    name - where they carried none or only an id ("Part_6"), so every line written from the spec (the treatment rows,
    the joins, the chat's turn) names a body as the Parts list does. A name the reading or the user gave stays. Pure."""
    names = file_names(facts)
    out = copy.deepcopy(dict(spec))
    if not names:
        return out
    for bid, b in (out.get("bodies") or {}).items():
        if isinstance(b, dict) and str(bid) in names and BN.is_id_said(b.get("name")):
            b["name"] = names[str(bid)]
    known = {**names, **BN.of_spec(out)}
    for r in out.get("brief") or []:
        about = r.get("about") if isinstance(r, dict) else None
        if (isinstance(about, dict) and about.get("kind") == "part" and about.get("ids")
                and BN.is_id_said(about.get("name"))):
            about["name"] = BN.listed([str(i) for i in about["ids"]], known)
    return out


def centres_of(facts: Mapping | None) -> dict[str, list[float]]:
    """A point on each body (its box's middle) and each hole group (its holes' middle), mm - where the card's row
    points on the part when it is hovered."""
    out: dict[str, list[float]] = {}
    for b in (facts or {}).get("bodies") or []:
        box = b.get("box_mm")
        if isinstance(box, list) and len(box) == 2:
            out[str(b["id"])] = [round((float(lo) + float(hi)) / 2, 3) for lo, hi in zip(box[0], box[1], strict=False)]
        for h in b.get("holes") or []:
            cs = [c for c in h.get("centres_mm") or [] if isinstance(c, list) and len(c) == 3]
            if cs and h.get("id"):
                out[str(h["id"])] = [round(sum(c[i] for c in cs) / len(cs), 3) for i in range(3)]
    return out


def boxes_of(facts: Mapping | None) -> dict[str, list[list[float]]]:
    """Each body's box and each hole group's (its holes' centres, widened by a hole's radius), mm - outlined on the
    part while the card's row about it is pointed at."""
    out: dict[str, list[list[float]]] = {}
    for b in (facts or {}).get("bodies") or []:
        box = b.get("box_mm")
        if isinstance(box, list) and len(box) == 2:
            out[str(b["id"])] = [[float(v) for v in box[0]], [float(v) for v in box[1]]]
        for h in b.get("holes") or []:
            cs = [c for c in h.get("centres_mm") or [] if isinstance(c, list) and len(c) == 3]
            if cs and h.get("id"):
                r = float(h.get("diameter_mm") or 0.0) / 2
                out[str(h["id"])] = [[round(min(c[i] for c in cs) - r, 3) for i in range(3)],
                                     [round(max(c[i] for c in cs) + r, 3) for i in range(3)]]
    return out


def _view(record: Mapping, facts: Mapping | None, *, status: str) -> dict:
    spec = spec_of(record, facts)
    parts = [{"id": b["id"], "name": b.get("name") or ""} for b in (facts or {}).get("bodies") or []]
    edited = [str(e.get("path") or "") for e in record.get("edits") or [] if isinstance(e, Mapping)]
    out = {"status": status, **MS.view(spec, parts=parts, edited=edited, centres=centres_of(facts),
                                               boxes=boxes_of(facts)),
           "said_anything": MS.said_anything(spec),
           "by": str((record.get("read") or {}).get("by") or ""),
           "by_why": str((record.get("read") or {}).get("by_why") or "")}
    return out


def _held(record: Mapping | None) -> bool:
    """NOTE-spec30: whether a reading of the user's words is held (current or not)."""
    if not record:
        return False
    return isinstance(record.get("read"), Mapping) and bool(record.get("key"))


def treatments_held(record: Mapping, facts: Mapping | None) -> list[str]:
    """plan_kinds' reading of a held record: the treatments the spec sets, "leave_out" aside, sorted. Pure."""
    return sorted({str(v) for v in MS.treatments(spec_of(record, facts)).values()} - {"leave_out"})


def sizes_held(record: Mapping, facts: Mapping | None) -> dict[str, float]:
    """plan_sizes' reading of a held record: the element size set on each solid body that is meshed, mm. Pure."""
    spec = spec_of(record, facts)
    kinds = MS.treatments(spec)
    out: dict[str, float] = {}
    for bid, b in (spec.get("bodies") or {}).items():
        if not isinstance(b, Mapping) or kinds.get(str(bid)) not in ("solid", "solid_hex"):
            continue
        try:
            v = float(b.get("size_mm") or 0.0)
        except (TypeError, ValueError):
            continue
        if v > 0:
            out[str(bid)] = v
    return out


def read_record(record: Mapping, got: Mapping, key: str, *, route: str, at: float) -> tuple[dict, str]:
    """_read_into's record for a new reading `got` of the words `key` names (the edits the newer words overtook dropped,
    NOTE-spec3): (the record to keep, the one question when it is new). Pure."""
    edits = MS.edits_overtaken(record.get("edits") or [], record.get("read"), got)
    asked = list(record.get("asked") or [])
    question = str(got.get("question") or "")
    # NOTE-47: ONE QUESTION PER PLACE NOT FOUND, ASKED ONCE. The model words its question afresh on every reading, so
    # "Which body should remain solid?" came back as "Which body should be solid? Please click it." on the next,
    # unrelated message ("roughly how many elements is that now?") - the same place asked about turn after turn
    about = sorted({" ".join(str(r.get("quote") or "").lower().split()) for r in got.get("brief") or []
                    if isinstance(r, Mapping) and (r.get("about") or {}).get("kind") in ("part", "feature", "face")
                    and not (r.get("about") or {}).get("ids") and r.get("quote")})
    asked_about = list(record.get("asked_about") or [])
    ask = question if question and question not in asked and not (about and set(about) <= set(asked_about)) else ""
    if ask:
        asked.append(ask)
        asked_about.extend(q for q in about if q not in asked_about)
    out = {"key": key, "read": got, "edits": edits, "asked": asked[-20:], "at": at, "route": route,
           **({"asked_about": asked_about[-40:]} if asked_about else {})}
    return out, ask


def for_flow_run(spec: Mapping | None) -> dict | None:
    """NOTE-spec9: what a flow run takes from the spec - the mesh asks (options) and the brief's quotes for them; the
    FEA rows (connections, supports, loads, analyses, a body's shell or solid) belong to no flow mesh. CFDREQ-66: a
    body left out is the flow mesh's too (engines/flow_left_out takes it out of the CAD) - its name and treatment
    only. None when it asks nothing. Pure."""
    left = MS.left_out(spec) if isinstance(spec, Mapping) else []
    if not isinstance(spec, Mapping) or not (spec.get("options") or left):
        return None
    out = MS.empty()
    if spec.get("options"):
        out["options"] = copy.deepcopy(dict(spec["options"]))
    if spec.get("brief"):
        out["brief"] = copy.deepcopy(list(spec["brief"]))
    if left:
        bodies = spec.get("bodies") or {}
        out["bodies"] = {pid: {"name": (bodies.get(pid) or {}).get("name"), "treatment": "leave_out"} for pid in left}
    return out


#: NOTE-spec17 (11 Dec): THE PLAN SAYS A MIX THE USER ASKED FOR. "This one solid, everything else a shell" showed on
#: the "Your model" card only; the plan card beside it said "Shell" on one run and "solid mesh" on the next.
_MIX_WORDS = {"shell": "shell", "solid": "solid", "solid_hex": "solid (hex)", "leave_out": "left out"}


def _named(ids: Sequence[str], names: Mapping[str, str]) -> str:
    """One or two parts by name (NOTE-52: as the Parts list names them), more by their count."""
    if len(ids) > 2:
        return f"{len(ids)} parts"
    return BN.listed(ids, names)


def mix_words(spec: Mapping | None, facts: Mapping | None) -> str:
    """NOTE-spec17: the plan card's "Mesh as" row for a model whose parts are said to be meshed differently - "Shell:
    5 parts; solid: Z_Panel". "" unless some part is said a shell and another something else (one kind for every part
    is the stage's own row). Pure."""
    said = MS.treatments(spec)
    if "shell" not in said.values() or len(set(said.values())) < 2:
        return ""
    names = {str(b["id"]): str(b.get("name") or "") for b in (facts or {}).get("bodies") or []}
    order = [i for i in names if i in said] + [i for i in said if i not in names]
    rows = []
    for kind, word in _MIX_WORDS.items():
        ids = [i for i in order if said[i] == kind]
        if ids:
            rows.append(f"{word}: {_named(ids, names)}")
    text = "; ".join(rows)
    return text[:1].upper() + text[1:]


#: NOTE-spec28: why, beside the engine on the run box's "Choosing the engine" (dev, 11 Dec: every brick run said
#: "Tetrahedral or shell mesh - it meshes any solid or thin-walled part", then "Engine: Swept hex mesh (bricks)")
RUN_HEX_WHY = "you asked for hexahedra; a part that cannot be hexahedra is meshed with tetrahedra"
RUN_MIX_WHY = "each part is meshed the way your model sets it"


def run_engine_line(spec: Mapping | None) -> str:
    """NOTE-spec28: the run box's engine line ("Mesh engine: <what it builds> - <why>") for a run whose model sets its
    parts to something other than all-tetrahedra or all-shell; "" when the engine's own line stands. Pure."""
    kinds = sorted(set(MS.treatments(spec).values()) - {"leave_out"})
    words = plan_engine_words(kinds)
    if not words:
        return ""
    why = RUN_HEX_WHY if set(kinds) <= {"solid_hex", "solid"} else RUN_MIX_WHY
    return f"Mesh engine: {words[0].upper()}{words[1:]} - {why}"


__all__ = ["RUN_HEX_WHY", "RUN_MIX_WHY", "_held", "_ids", "_named", "_view", "boxes_of", "centres_of", "file_names",
           "for_flow_run", "key_of", "mix_words", "read_record", "run_engine_line", "sizes_held", "spec_of",
           "treatments_held", "with_body_names"]
