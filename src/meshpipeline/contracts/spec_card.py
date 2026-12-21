# Responsibility: THE CARD'S ROWS OF A MODEL SPEC (NOTE-spec5, spec6, spec11): what the spec asks of a run, each setting as a
#   plain row with what became of it, the panel's bodies, and the lines saying what the solver file will carry.
# Boundaries: pure over plain data; a row says "applied" only when something does it.
# Collaborates with: contracts/model_spec.py (which re-exports it), contracts/body_names.py (a body as the Parts list
#   says it), engines/model_route.py and model_deck.py (what the deck writer writes: DECK_WRITTEN).
from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from meshpipeline.contracts import body_names as BN
from meshpipeline.contracts.spec_edits import (
    get_at,
)
from meshpipeline.contracts.spec_fields import (
    CARRIED_BY_NOTES,
    MATERIAL_WORDS,
    OPTION_ACTIONS,
    STATUSES,
    TREATMENTS,
    _path,
)

BODY_KEYS = ("name", "treatment", "thickness_mm", "material", "element_order", "size_mm")

#: the panel's plain words
TREATMENT_WORDS = {"shell": "Shell", "solid": "Solid", "solid_hex": "Solid (hex)", "leave_out": "Left out", None: "Auto"}
ANALYSIS_WORDS = {"modal": "Modal", "static": "Static", "buckling": "Buckling",
                  "frequency_response": "Frequency response", "random": "Random vibration", "thermal": "Thermal"}

#: what each analysis becomes in a Nastran deck (said on the panel; the deck writer writes it)
SOL = {"modal": "SOL 103", "static": "SOL 101", "buckling": "SOL 105", "frequency_response": "SOL 111",
       "random": "SOL 111 + RANDPS", "thermal": "SOL 153"}


# #
# WHAT THE SOLVER FILE REALLY CARRIES (NOTE-spec11): a piece of the model that lives only in the deck (the bolts, the
# supports, the loads, the analysis, the materials) is "applied" only when the deck writer writes it into the file the
# user downloads. Until then its row says plainly that it is not in the file, and no sentence says the file joins the
# bodies. One set below is the truth for the card, the reader and the result alike.
# #

#: the pieces the model route's deck writer (engines/model_route, model_deck) writes into the delivered file today -
#: for a model it builds (builds_model): forces and contact are not written yet
DECK_WRITTEN: frozenset[str] = frozenset({"bolts", "supports", "gravity", "analysis", "materials"})


#: why a written piece is not in this model's file: the model route builds only a model with bolts, supports, loads or
#: a hex body (builds_model); a plain shell or solid run delivers the mesh
NOT_BUILT_WHY = ("not in the solver file: the analysis model is written when your model has bolts, supports or a "
                 "load - the file holds the mesh only")
#: why a piece is not in the file yet, in plain words (the card's "Not possible yet" reason)
NOT_IN_FILE = {
    "bolts": "not in the solver file yet - it holds the mesh only, so these parts are not joined in it",
    "contact": "not in the solver file yet - it holds the mesh only, so these parts are not joined in it",
    "supports": "not in the solver file yet - it holds the mesh only; add the supports before you solve",
    "gravity": "not in the solver file yet - it holds the mesh only; add the load before you solve",
    "forces": "not in the solver file yet - it holds the mesh only; add the load before you solve",
    "loads": "not in the solver file yet - it holds the mesh only; add the load before you solve",
    "analysis": "not in the solver file yet - it holds the mesh only; add the solution cards before you solve",
    "materials": "not in the solver file yet - each part names a material number for you to fill in",
}


def builds_model(spec: Mapping | None) -> bool:
    """Whether the run builds the analysis model (engines/model_route.wanted): a connection, a support, a load or a hex
    body asked - only then are the deck's pieces written."""
    if not isinstance(spec, Mapping):
        return False
    return bool(spec.get("connections") or spec.get("constraints") or spec.get("loads")
                or "solid_hex" in treatments(spec).values())


def in_file(piece: str | None, spec: Mapping | None = None) -> bool:
    """Whether the delivered solver file carries this deck piece (NOTE-spec11): one the writer writes, in a model the
    run builds (`spec` given; without it, only whether the writer writes it). None (not a deck piece) is True."""
    if piece is None:
        return True
    return piece in DECK_WRITTEN and (spec is None or builds_model(spec))


def pieces_of(path: str, value: Any = None) -> list[str]:
    """The deck pieces one setting asks for ("connections" with a bolt -> bolts; "loads" with gravity -> gravity;
    "options.modes" -> analysis; "bodies.<id>.material" -> materials). A bonded join is a mesh tie, not a deck piece."""
    p = _path(path)
    if not p:
        return []
    rows = value if isinstance(value, list) else [value] if isinstance(value, Mapping) else []
    if p[0] == "connections":
        kinds = {str(r.get("kind")) for r in rows if isinstance(r, Mapping)} if len(p) == 1 else {"bolt"}
        return [x for k, x in (("bolt", "bolts"), ("contact", "contact")) if k in kinds]
    if p[0] == "constraints":
        return ["supports"] if (rows or len(p) > 1) else []
    if p[0] == "loads":
        kinds = {str(r.get("kind")) for r in rows if isinstance(r, Mapping)}
        return sorted({"gravity" if k == "grav" else "forces" if k == "force" else "loads" for k in kinds}) or (
            ["loads"] if len(p) > 1 else [])
    if p[0] == "analysis":
        return ["analysis"] if value else []
    if p[0] == "options" and len(p) == 2 and p[1] in ("modes", "freq_max_hz"):
        return ["analysis"]
    if p[0] == "bodies" and len(p) == 3 and p[2] == "material" and value not in (None, ""):
        return ["materials"]
    return []


def asked_of_file(path: str, value: Any, spec: Mapping | None) -> list[str]:
    """pieces_of, read against the model (NOTE-spec11b, 11 Dec): naming the analysis alone ("mesh this for stress") in
    a model the run does not build asks for a mesh made for that analysis, not for solver cards - so it asks nothing
    of the file and its row is applied. Only while the writer does write the analysis for a model it builds: when it
    writes none, NOTE-spec11's plain reason stands. Modes, loads, supports and bolts still ask for the file."""
    if _path(path) == ["analysis"] and "analysis" in DECK_WRITTEN and not builds_model(spec):
        return []
    return pieces_of(path, value)


def not_in_file(pieces: Iterable[str], spec: Mapping | None = None) -> str:
    """The plain reason a row is not in the file yet ("" when every piece is written)."""
    missing = [x for x in pieces if not in_file(x, spec)]
    if not missing:
        return ""
    return NOT_IN_FILE[missing[0]] if missing[0] not in DECK_WRITTEN else NOT_BUILT_WHY


NO_SETTING_WHY = "no setting for this in the model yet - kept with your notes"


# #
# what it asks of a run
# #

def said_anything(spec: Mapping | None) -> bool:
    """Whether the spec asks anything of the mesh or the deck (NOTE-9: nothing said, nothing changes)."""
    if not isinstance(spec, Mapping):
        return False
    bodies = spec.get("bodies") or {}
    return bool(spec.get("analysis") or spec.get("faces") or spec.get("connections") or spec.get("constraints")
                or spec.get("loads") or spec.get("shell_elements") or spec.get("options")
                or any(any(v not in (None, "") for k, v in (b or {}).items() if k != "name") for b in bodies.values()))


def treatments(spec: Mapping | None) -> dict[str, str]:
    """Body id -> the treatment said for it (bodies with none said are left out: the route's own)."""
    return {str(k): str(v["treatment"]) for k, v in ((spec or {}).get("bodies") or {}).items()
            if isinstance(v, Mapping) and v.get("treatment") in TREATMENTS}


def mesh_as(spec: Mapping | None) -> str:
    """What kind of FEA mesh the spec asks: "shell" when any body is to be a shell (the shell route keeps the others
    solid in the same model), "solid" when bodies are said and none is a shell, "" when it says nothing of it."""
    t = set(treatments(spec).values())
    if "shell" in t:
        return "shell"
    if t & {"solid", "solid_hex"}:
        return "solid"
    return ""


def kept_solid(spec: Mapping | None) -> dict[str, str]:
    """Bodies the shell route keeps 3D (solid or solid_hex) - by id."""
    return {k: v for k, v in treatments(spec).items() if v in ("solid", "solid_hex")}


def left_out(spec: Mapping | None) -> list[str]:
    return sorted((k for k, v in treatments(spec).items() if v == "leave_out"), key=_order)


def per_body(spec: Mapping | None, key: str) -> dict[str, Any]:
    """Body id -> one field said for it (size_mm, thickness_mm, material, element_order)."""
    return {str(k): v[key] for k, v in ((spec or {}).get("bodies") or {}).items()
            if isinstance(v, Mapping) and v.get(key) not in (None, "")}


def face_sizes(spec: Mapping | None) -> dict[str, float]:
    return {str(k): float(v["size_mm"]) for k, v in ((spec or {}).get("faces") or {}).items()
            if isinstance(v, Mapping) and v.get("size_mm") is not None}


def _order(pid: str) -> tuple[int, str]:
    m = re.match(r"^Part_(\d+)$", str(pid))
    return (int(m.group(1)), "") if m else (10**9, str(pid))


# #
# plain words: the panel's rows, and what each deck will carry
# #

def _mm(v: Any) -> str:
    x = float(v)
    return f"{x:g} mm"


def body_line(bid: str, b: Mapping) -> str:
    """'Shell · 10 mm · Aluminium · 1st order' - what one body becomes, the parts said only."""
    bits = [TREATMENT_WORDS.get(b.get("treatment"), "Auto")]
    if b.get("thickness_mm") is not None:
        bits.append(_mm(b["thickness_mm"]))
    if b.get("material"):
        bits.append(MATERIAL_WORDS.get(str(b["material"]), str(b["material"]).capitalize()))
    if b.get("element_order") in (1, 2):
        bits.append("1st order" if b["element_order"] == 1 else "2nd order")
    if b.get("size_mm") is not None:
        bits.append(f"{_mm(b['size_mm'])} elements")
    return " · ".join(bits)


def name_of(bid: str, spec: Mapping, names: Mapping[str, str] | None = None) -> str:
    """A body by its spec name, else its file name, else "part k" as the Parts list says it (NOTE-52)."""
    b = BN.name_in(bid, spec.get("bodies") or {}) or {}      # keyed "6" or "Part_6"
    own = str(b.get("name") or "") if isinstance(b, Mapping) else ""
    return own if own and not BN.is_id_said(own) else BN.said(bid, names)


def _where(at: Any, spec: Mapping, names: Mapping[str, str] | None) -> str:
    if isinstance(at, list):
        return f"{len(at)} place{'s' if len(at) != 1 else ''}"
    t = str(at or "")
    for lead, words in (("bolts_of:", "the bolts of "), ("central_node_of:", "a central node of "),
                        ("holes_of:", "the holes of ")):
        if t.startswith(lead):
            rest = t[len(lead):]
            return words + _named(rest, spec, names)
    return "the bolt holes" if t == "holes" else _named(t, spec, names)


def _named(text: str, spec: Mapping, names: Mapping[str, str] | None) -> str:
    """Body ids in a place's words read as the bodies' names."""
    return re.sub(r"\bPart_\d+\b", lambda m: name_of(m.group(0), spec, names), text)


def connection_line(c: Mapping, spec: Mapping, names: Mapping[str, str] | None = None) -> str:
    a, b = (name_of(x, spec, names) for x in (c.get("between") or ["?", "?"])[:2])
    kind = {"bolt": "Bolted", "bonded": "Bonded", "contact": "Contact"}.get(str(c.get("kind")), "Joined")
    el = f" · {c['element']}" if c.get("element") else ""
    return f"{kind}: {a} – {b} at {_where(c.get('at'), spec, names)}{el}"


def constraint_line(c: Mapping, spec: Mapping, names: Mapping[str, str] | None = None) -> str:
    via = " through one RBE2" if c.get("via") == "rbe2" else " through one RBE3" if c.get("via") == "rbe3" else ""
    dofs = "all 6 DOF" if c.get("dofs") == "123456" else f"DOF {c.get('dofs')}"
    return f"SPC {dofs} at {_where(c.get('at'), spec, names)}{via}"


def load_line(load: Mapping) -> str:
    if load.get("kind") == "grav":
        axes = [a.upper() for a in load.get("axes") or []]
        each = ", ".join(axes)
        sub = f", {len(axes)} subcases" if load.get("separate_subcases") and len(axes) > 1 else ""
        return f"Gravity {float(load.get('g') or 1.0):g} g in {each}{sub}"
    return f"{str(load.get('kind')).capitalize()} {load.get('value', '')}".strip()


def analysis_line(spec: Mapping) -> str:
    return " + ".join(ANALYSIS_WORDS.get(a, a) for a in spec.get("analysis") or []) or ""


NOT_IN_FILE_LINE = " - not in the file yet"


def deck_lines(spec: Mapping, names: Mapping[str, str] | None = None) -> list[str]:
    """What the Nastran file carries beyond the mesh, one plain line each (the panel's "The solver file"); a line the
    writer does not write yet ends "- not in the file yet" (NOTE-spec11), never listed as written."""
    out: list[str] = []

    def line(text: str, pieces: Iterable[str]) -> None:
        out.append(text + ("" if not not_in_file(pieces, spec) else NOT_IN_FILE_LINE))

    bolts = [c for c in spec.get("connections") or [] if c.get("element") == "CBUSH"]
    if bolts:
        line(f"CBUSH spring at each bolt hole on {len(bolts)} join{'s' if len(bolts) != 1 else ''} "
             "(forces and moments read per bolt)", ["bolts"])
    for c in spec.get("constraints") or []:
        line(("RBE2 from the bolt holes to one central node, SPC " + str(c.get("dofs")) + " there")
             if c.get("via") == "rbe2" else f"SPC {c.get('dofs')} at {_where(c.get('at'), spec, names)}", ["supports"])
    for load in spec.get("loads") or []:
        if load.get("kind") == "grav":
            axes = load.get("axes") or []
            line(f"GRAV {float(load.get('g') or 1.0):g} g along {', '.join(a.upper() for a in axes)}"
                 + (" - one subcase each" if load.get("separate_subcases") and len(axes) > 1 else ""), ["gravity"])
    for a in spec.get("analysis") or []:
        line(f"{SOL.get(a, a)} ({ANALYSIS_WORDS.get(a, a).lower()})", ["analysis"])
    for key, v in (spec.get("options") or {}).items():
        if key in OPTION_ACTIONS:
            line(OPTION_ACTIONS[key][1]["deck"](v), pieces_of(f"options.{key}", v))
    mats = sorted({str(b.get("material")) for b in (spec.get("bodies") or {}).values() if b.get("material")})
    if mats:
        line("MAT1 " + ", ".join(MATERIAL_WORDS.get(m, m) for m in mats), ["materials"])
    return out


def _deck_status(pieces: Iterable[str], spec: Mapping | None) -> dict:
    """NOTE-spec11: a row whose pieces are not all in the solver file is "not possible yet", saying so."""
    why = not_in_file(pieces, spec)
    return {"status": "not_possible", "why": why} if why else {}


#: a count across one feature: kept and shown, no mesher lane places it yet
ACROSS_FEATURE_WHY = ("kept in your model's settings; the mesher has no count for one feature yet, so the size there "
                      "comes from your other sizes")
#: NOTE-spec4: a hex body is swept by the model route (engines/model_route) - bricks, first order
HEX_ORDER_NEXT_BEST = "swept as 8-node hexahedra (CHEXA) - the hex mesh is first order"
SHELL_ORDER_NEXT_BEST = "written as first-order shells (CQUAD4 / CTRIA3) - second-order shells are not written yet"
SOLID_ORDER_NEXT_BEST = "meshed with 10-node tetrahedra - 4-node ones are too stiff to trust"
LEAVE_OUT_ON_SOLID = "a solid mesh keeps every body - it is meshed with the rest"


def _without(rows: list, drop: Iterable[int]) -> list:
    gone = set(drop)
    return [copy.deepcopy(r) for i, r in enumerate(rows) if i not in gone]


def requirements(spec: Mapping, *, parts: Iterable[Mapping] = (), names: Mapping[str, str] | None = None,
                 edited: Iterable[str] = (), centres: Mapping[str, list] | None = None,
                 boxes: Mapping[str, list] | None = None, outcome: Mapping | None = None) -> list[dict]:
    """NOTE-spec5: the card's REQUIREMENT ROWS - every setting the spec holds, each as {target: {kind: model | body |
    bodies | face | feature, ids, name}, what (plain words), status (applied | next_best | not_possible) and why,
    source (said | clicked | proposed), key (the action), edit (how the card changes it), remove (the field without it),
    at_mm (where it is on the part), key_row (shown first; proposed rows go under More)}. A body setting shared by
    several bodies is one row. An ask the spec has no field for is a row too, "not possible yet", with its reason -
    never hidden. `edited`: the paths the user set on the card; `centres`: target id -> a point on it (mm); `boxes`:
    target id -> its box [lo, hi] (mm), outlined on the part while the row is pointed at. `outcome`: what a run made
    of the asks (model_spec_outcome.json "rows": {"bodies": {id: {"treatment", "status", "why"}}}) - a body's row
    then says what was made, not what was planned."""
    if spec.get("brief"):
        return _brief_requirements(spec, parts=parts, names=names, edited=edited, centres=centres, boxes=boxes)
    made = dict((outcome or {}).get("bodies") or {})
    bodies_spec = spec.get("bodies") or {}
    order = [str(p.get("id")) for p in parts if p.get("id") and not str(p.get("id")).startswith("Feature_")]
    order += sorted((k for k in bodies_spec if k not in order), key=_order)
    nm = {pid: name_of(pid, spec, names) for pid in order}
    nm.update({k: v for k, v in (names or {}).items() if k not in nm})
    edits = {str(p) for p in edited}
    tops = {p.split(".", 1)[0] for p in edits}
    at = dict(centres or {})
    box = dict(boxes or {})
    rows: list[dict] = []

    def add(kind, ids, what, key, *, status="applied", why="", source="said", edit=None, remove=None, name=None):
        ids = list(ids)
        label = name or ("Whole model" if kind == "model" else nm.get(ids[0], ids[0]) if len(ids) == 1
                         else "All parts" if order and set(ids) == set(order)
                         else ", ".join(nm.get(i, i) for i in ids[:3]) + (f" and {len(ids) - 3} more"
                                                                           if len(ids) > 3 else ""))
        if remove is not None:
            # how the card takes the row away: the edits to send
            remove = {"edits": [{"path": p, "value": None} for p in remove["paths"]] if "paths" in remove
                      else [{"path": remove["path"], "value": remove["value"]}]}
        rows.append({"target": {"kind": kind if len(ids) <= 1 or kind != "body" else "bodies", "ids": ids,
                                "name": label},
                     "what": what, "status": status, "why": why, "source": source, "key": key, "edit": edit,
                     "remove": remove, "at_mm": next((at[i] for i in ids if i in at), None),
                     "boxes_mm": [box[i] for i in ids if i in box],
                     "key_row": source != "proposed" or status != "applied"})

    def src(top: str) -> str:
        return "clicked" if top in tops else "said"

    # the whole model
    an = list(spec.get("analysis") or [])
    for a in an:
        add("model", [], f"{ANALYSIS_WORDS.get(a, a)} analysis ({SOL.get(a, a)})", "analysis", source=src("analysis"),
            **_deck_status(asked_of_file("analysis", an, spec), spec), remove={"path": "analysis", "value": [x for x in an if x != a]})
    for key, v in (spec.get("options") or {}).items():
        if key in OPTION_ACTIONS:
            name, a = OPTION_ACTIONS[key]
            add("model", [], a["row"](v), name, source="clicked" if f"options.{key}" in edits else "said",
                **(_deck_status(pieces_of(f"options.{key}", v), spec) if key != "elements_across"
                   else {"status": "next_best", "why": ACROSS_FEATURE_WHY}),
                remove={"path": f"options.{key}", "value": None})
    loads = list(spec.get("loads") or [])
    for i, load in enumerate(loads):
        add("model", [], load_line(load), "loads", source=src("loads"), **_deck_status(pieces_of("loads", [load]), spec),
            remove={"path": "loads", "value": _without(loads, [i])})
    if spec.get("shell_elements"):
        add("model", [], "Quad shells" if spec["shell_elements"] == "quads" else "Triangle shells", "shell_elements",
            source=src("shell_elements"), edit={"kind": "shell_elements", "paths": ["shell_elements"],
                                                "value": spec["shell_elements"]})
    conns = list(spec.get("connections") or [])
    groups: dict[tuple, list[int]] = {}
    for i, c in enumerate(conns):
        groups.setdefault((c.get("kind"), c.get("element")), []).append(i)
    for (kind, element), idx in groups.items():
        n = len(idx)
        word = {"bolt": "Bolted", "bonded": "Bonded", "contact": "Contact"}.get(str(kind), "Joined")
        how = {"CBUSH": ", each bolt a CBUSH spring", "RBE2": ", each joint an RBE2",
               "MPC": ", tied"}.get(str(element), f", {element}" if element else "")
        add("model", [], f"{word} joins between touching parts: {n}{how}", "connections", source=src("connections"),
            **_deck_status(pieces_of("connections", [conns[i] for i in idx]), spec),
            remove={"path": "connections", "value": _without(conns, idx)})
    cons = list(spec.get("constraints") or [])
    places = spec.get("places") or {}
    for i, c in enumerate(cons):
        where = str(c.get("at") or "")
        m = re.match(r"^(central_node_of|bolts_of|holes_of):(.+)$", where)
        place = m.group(2) if m else where
        kind = "feature" if place.startswith("Feature_") else "face" if "_Face_" in place or place.startswith("Face_") \
            else "body"
        pl = places.get(place) or {}
        pname = (f"{pl.get('name')} on {nm.get(str(pl.get('part')), pl.get('part'))}" if pl.get("name") and pl.get("part")
                 else None) if kind == "feature" else None
        if kind == "feature" and pl.get("ring"):
            pname = f"Bolt circle on {nm.get(str(pl.get('part')), pl.get('part'))}" if pl.get("part") else "Bolt circle"
        ways = None
        if m and m.group(1) in ("central_node_of", "bolts_of"):
            centre = _without(cons, []); centre[i].update(at=f"central_node_of:{place}", via="rbe2")  # noqa: E702
            each = _without(cons, []); each[i].update(at=f"bolts_of:{place}", via=None)  # noqa: E702
            ways = {"kind": "ways", "paths": ["constraints"], "now": "centre" if m.group(1) == "central_node_of"
                    else "bolts", "centre": centre, "bolts": each}
        dofs = "all 6 DOF" if c.get("dofs") == "123456" else f"DOF {c.get('dofs')}"
        what = (f"Held ({dofs}) at one centre node, RBE2 to the bolts" if c.get("via") == "rbe2" and m
                else f"Held ({dofs}) at each bolt" if m and m.group(1) == "bolts_of" else constraint_line(c, spec, nm))
        add(kind, [place], what, "constraints", source=src("constraints"), edit=ways, name=pname,
            **_deck_status(["supports"], spec), remove={"path": "constraints", "value": _without(cons, [i])})
    # each body: one row per setting, shared settings once
    route = mesh_as(spec)
    shared: dict[tuple, dict] = {}

    def body(pid, key, what, value, *, status="applied", why="", source="said", edit=None):
        k = (key, json.dumps(value, sort_keys=True, default=str), what, status, source)
        if k not in shared:
            shared[k] = {"ids": [], "what": what, "key": key, "status": status, "why": why, "source": source,
                         "edit": edit, "value": value}
        shared[k]["ids"].append(pid)

    for pid in order:
        b = bodies_spec.get(pid) or {}
        t = b.get("treatment")
        def own(f: str, pid: str = pid) -> str:
            return "clicked" if f"bodies.{pid}.{f}" in edits else "said"
        if t:
            # NOTE-spec4: hex is swept by the model route; a run that could not sweep says so in its outcome
            status, why = (("next_best", LEAVE_OUT_ON_SOLID) if t == "leave_out" and route == "solid"
                           else ("applied", ""))
            got = made.get(pid) or {}
            if got.get("status") in STATUSES and got.get("treatment") == t:
                status, why = str(got["status"]), str(got.get("why") or "")
            what = {"shell": "Shell (mid-surface)", "solid": "3D solid", "solid_hex": "3D solid, hex (swept hexahedra)",
                    "leave_out": "Left out of the mesh"}[t]
            body(pid, "treatment", what, t, status=status, why=why, source=own("treatment"),
                 edit={"kind": "treatment"})
        elif route:
            body(pid, "treatment", "Shell (mid-surface)" if route == "shell" else "3D solid", route,
                 source="proposed", edit={"kind": "treatment"})
        eff = t or route
        if b.get("material"):
            body(pid, "material", MATERIAL_WORDS.get(str(b["material"]), str(b["material"]).capitalize()),
                 b["material"], source=own("material"), edit={"kind": "material"},
                 **_deck_status(pieces_of(f"bodies.{pid}.material", b["material"]), spec))
        if b.get("thickness_mm") is not None:
            body(pid, "thickness", f"Wall {_mm(b['thickness_mm'])}", b["thickness_mm"], source=own("thickness_mm"),
                 edit={"kind": "thickness"})
        o = b.get("element_order")
        if o in (1, 2):
            status, why = (("next_best", SHELL_ORDER_NEXT_BEST) if eff == "shell" and o == 2 else
                           ("next_best", HEX_ORDER_NEXT_BEST) if eff == "solid_hex" and o == 2 else
                           ("next_best", SOLID_ORDER_NEXT_BEST) if eff == "solid" and o == 1 else
                           ("applied", ""))
            body(pid, "element_order", "1st-order elements" if o == 1 else "2nd-order elements", o, status=status,
                 why=why, source=own("element_order"), edit={"kind": "order"})
        elif eff == "shell":
            body(pid, "element_order", "1st-order shells (CQUAD4 / CTRIA3)", 1, source="proposed",
                 edit={"kind": "order"})
        elif eff == "solid_hex":
            body(pid, "element_order", "8-node hexahedra (CHEXA)", 1, source="proposed", edit={"kind": "order"})
        elif eff == "solid":
            body(pid, "element_order", "10-node tetrahedra", 2, source="proposed", edit={"kind": "order"})
        if b.get("size_mm") is not None:
            body(pid, "size", f"Elements {_mm(b['size_mm'])}", b["size_mm"], source=own("size_mm"),
                 edit={"kind": "size"})
    field = {"treatment": "treatment", "material": "material", "thickness": "thickness_mm",
             "element_order": "element_order", "size": "size_mm"}
    for r in shared.values():
        ed = dict(r["edit"] or {})
        ed.update(paths=[f"bodies.{pid}.{field[r['key']]}" for pid in r["ids"]], value=r["value"])
        add("body", r["ids"], r["what"], r["key"], status=r["status"], why=r["why"], source=r["source"], edit=ed,
            remove={"paths": ed["paths"]} if r["source"] != "proposed" else None)
    # faces (picked on the part)
    for fid, f in (spec.get("faces") or {}).items():
        if f.get("size_mm") is not None:
            part = fid.rsplit("_Face_", 1)[0] if "_Face_" in fid else (order[0] if order else "")
            rows.append({"target": {"kind": "face", "ids": [fid], "name": f"{fid.replace('_', ' ')}"},
                         "what": f"Elements {_mm(f['size_mm'])}", "status": "applied", "why": "", "source": "clicked",
                         "key": "size", "edit": {"kind": "size", "paths": [f"faces.{fid}.size_mm"],
                                                 "value": f["size_mm"]},
                         "remove": {"edits": [{"path": f"faces.{fid}", "value": None}]}, "at_mm": at.get(part),
                         "key_row": True})
    # asks with no field: shown, never hidden, never faked
    for s in spec.get("said") or []:
        if s.get("status") == "not_possible" or (s.get("status") == "next_best" and not s.get("applied_as")):
            add("model", [], str(s.get("text") or ""), None, status=s["status"], source="said",
                why=str(s.get("why") or "not a setting the model knows yet"))
    rank = {"model": 0, "feature": 1, "body": 2, "bodies": 2, "face": 3}
    first = {pid: i for i, pid in enumerate(order)}
    rows.sort(key=lambda r: (rank.get(r["target"]["kind"], 9),
                             min((first.get(i, 10**6) for i in r["target"]["ids"]), default=0)
                             - (1000 if r["target"]["kind"] == "bodies" and len(r["target"]["ids"]) == len(order)
                                else 0)))
    for k, r in enumerate(rows):
        r["id"] = f"R{k + 1}"
    return rows


_EDIT_KIND = {"treatment": "treatment", "material": "material", "thickness_mm": "thickness",
              "element_order": "order", "size_mm": "size"}


def _gap(spec: Mapping, sets: list[Mapping]) -> str:
    """What the platform cannot do yet of a row's settings, in plain words ("" when it does all of them)."""
    route = mesh_as(spec)
    for s in sets:
        p, v = _path(str(s.get("path") or "")), s.get("value")
        if p[:1] == ["bodies"] and len(p) == 3:
            t = (spec.get("bodies") or {}).get(p[1], {}).get("treatment") or route
            if p[2] == "treatment" and v == "leave_out" and route == "solid":
                return LEAVE_OUT_ON_SOLID
            if p[2] == "element_order" and v == 2 and t == "shell":
                return SHELL_ORDER_NEXT_BEST
            if p[2] == "element_order" and v == 1 and t == "solid":
                return SOLID_ORDER_NEXT_BEST
            if p[2] == "element_order" and v == 2 and t == "solid_hex":
                return HEX_ORDER_NEXT_BEST
    return not_in_file((x for s in sets for x in asked_of_file(str(s.get("path") or ""), s.get("value"), spec)), spec)


def _brief_edit(spec: Mapping, sets: list[Mapping]) -> dict | None:
    """The control a brief row gets on the card: one per row, when its settings are one field of one or more bodies,
    or the shell element shape."""
    paths = [str(s.get("path") or "") for s in sets]
    ps = [_path(p) for p in paths]
    if ps and all(p[:1] == ["bodies"] and len(p) == 3 for p in ps) and len({p[2] for p in ps}) == 1 \
            and ps[0][2] in _EDIT_KIND:
        return {"kind": _EDIT_KIND[ps[0][2]], "paths": paths, "value": get_at(spec, paths[0])}
    if paths == ["shell_elements"]:
        return {"kind": "shell_elements", "paths": paths, "value": spec.get("shell_elements")}
    return None


def _brief_requirements(spec: Mapping, *, parts: Iterable[Mapping], names: Mapping[str, str] | None,
                        edited: Iterable[str], centres: Mapping[str, list] | None,
                        boxes: Mapping[str, list] | None) -> list[dict]:
    """NOTE-spec6: the card's rows when the model read a brief - each of its rows (what it is about, the point, how much
    the user weighed it, the words it came from, what became of it), then the user's own settings on the card and our
    proposed defaults (the typed-field rows of NOTE-spec5 that are not the brief's)."""
    parts = list(parts)
    plain = {k: v for k, v in spec.items() if k not in ("brief", "said")}
    edited = list(edited)
    typed = requirements(plain, parts=parts, names=names, edited=edited, centres=centres, boxes=boxes)
    brief = [r for r in spec.get("brief") or [] if isinstance(r, Mapping)]
    from_brief = {str(s.get("path")) for r in brief for s in r.get("set") or []}
    order = [str(p.get("id")) for p in parts if p.get("id")]
    nm = {pid: name_of(pid, spec, names) for pid in order}
    for pk, pv in (spec.get("places") or {}).items():
        on = nm.get(str(pv.get("part") or ""), "")
        nm[pk] = f"{pv.get('name') or pk}" + (f" on {on}" if on else "")
    nm.update(names or {})
    at, box = dict(centres or {}), dict(boxes or {})
    rows: list[dict] = []
    for r in brief:
        about = r.get("about") or {}
        kind, ids = str(about.get("kind") or "model"), [str(i) for i in about.get("ids") or []]
        if kind == "part":
            tkind = "body" if len(ids) == 1 else "bodies" if ids else "unplaced"
        else:
            tkind = {"model": "model", "general": "general", "feature": "feature", "face": "face"}.get(kind, "model")
            if kind in ("feature", "face") and not ids:
                tkind = "unplaced"
        if tkind == "model":
            name = "Whole model"
        elif tkind == "general":
            name = "General"
        elif tkind == "unplaced":
            name = f"Not found yet: {about.get('name') or 'a part you named'}"
        elif order and tkind == "bodies" and set(ids) == set(order):
            name = "All parts"
        elif tkind == "face" and str(about.get("name") or "").endswith("you picked"):
            name = str(about["name"])                   # NOTE-38: the group of a row the pick placed
        elif tkind == "feature" and r.get("carried") == CARRIED_BY_NOTES and about.get("name"):
            name = str(about["name"])                   # NOTE-54: the holes or flanges bound, by their sizes
        else:
            name = ", ".join(nm.get(i, i.replace("_", " ")) for i in ids[:3]) + (
                f" and {len(ids) - 3} more" if len(ids) > 3 else "")
        status, why = str(r.get("status") or "noted"), str(r.get("why") or "")
        sets = list(r.get("set") or [])
        gap = _gap(spec, sets) if status == "applied" else ""
        if gap:
            status, why = ("not_possible" if gap in (*NOT_IN_FILE.values(), NOT_BUILT_WHY) else "next_best"), gap
        if status == "applied" and not sets and r.get("carried") != CARRIED_BY_NOTES:
            status, why = "not_possible", NO_SETTING_WHY        # said to be done, but nothing does it: never faked
        if status in ("next_best", "not_possible") and not why:
            why = NO_SETTING_WHY
        rows.append({"target": {"kind": tkind, "ids": ids, "name": name}, "what": str(r.get("point") or ""),
                     "status": status, "why": why, "source": "said", "weight": r.get("weight") or "stated",
                     "quote": str(r.get("quote") or ""), "from": str(r.get("source") or ""),
                     "key": (_path(str(sets[0]["path"]))[0] if sets else None), "edit": _brief_edit(spec, sets),
                     "remove": {"edits": [{"path": f"brief.{r.get('id')}", "value": None}]},
                     "at_mm": next((at[i] for i in ids if i in at), None), "boxes_mm": [box[i] for i in ids if i in box],
                     "key_row": r.get("weight") != "passing", "brief": str(r.get("id") or "")})
    # the user's own settings on the card (not a brief row's), and our proposed defaults
    for t in typed:
        paths = set((t.get("edit") or {}).get("paths") or [])
        if t["source"] == "proposed" or (t["source"] == "clicked" and not paths & from_brief):
            rows.append(t)
    rank = {"model": 0, "general": 1, "feature": 2, "body": 3, "bodies": 3, "face": 4, "unplaced": 5}
    weigh = {"stressed": 0, "stated": 1, "passing": 2}
    first = {pid: i for i, pid in enumerate(order)}
    rows.sort(key=lambda r: (rank.get(r["target"]["kind"], 9),
                             min((first.get(i, 10**6) for i in r["target"]["ids"]), default=0),
                             weigh.get(r.get("weight") or "stated", 1), r["source"] == "proposed"))
    for k, r in enumerate(rows):
        r["id"] = f"R{k + 1}"
    return rows


def view(spec: Mapping, *, parts: Iterable[Mapping] = (), names: Mapping[str, str] | None = None,
         edited: Iterable[str] = (), centres: Mapping[str, list] | None = None,
         boxes: Mapping[str, list] | None = None, outcome: Mapping | None = None) -> dict:
    """The panel's rows. `parts`: the model's bodies in order ({"id", "name"}) - every body is listed, said or not, so
    the user sees what each will be."""
    bodies = spec.get("bodies") or {}
    rows = []
    seen = set()
    for p in parts:
        pid = str(p.get("id") or "")
        if not pid or pid.startswith("Feature_"):
            continue
        seen.add(pid)
        b = {**dict.fromkeys(BODY_KEYS), **(bodies.get(pid) or {})}
        rows.append({"id": pid, "name": str(b.get("name") or p.get("name") or pid), **{k: b.get(k) for k in BODY_KEYS
                                                                                       if k != "name"},
                     "line": body_line(pid, b)})
    for pid in sorted((k for k in bodies if k not in seen), key=_order):
        b = {**dict.fromkeys(BODY_KEYS), **bodies[pid]}
        rows.append({"id": pid, "name": str(b.get("name") or pid), **{k: b.get(k) for k in BODY_KEYS if k != "name"},
                     "line": body_line(pid, b)})
    nm: dict[str, str] = {str(r["id"]): str(r["name"]) for r in rows}
    nm.update(names or {})
    return {"rows": requirements(spec, parts=parts, names=names, edited=edited, centres=centres, boxes=boxes,
                                 outcome=outcome),
            "bodies": rows,
            "faces": [{"id": k, **v} for k, v in (spec.get("faces") or {}).items()],
            "shell_elements": spec.get("shell_elements"),
            "connections": [{**c, "line": connection_line(c, spec, nm)} for c in spec.get("connections") or []],
            "constraints": [{**c, "line": constraint_line(c, spec, nm)} for c in spec.get("constraints") or []],
            "loads": [{**load, "line": load_line(load)} for load in spec.get("loads") or []],
            "analysis": list(spec.get("analysis") or []), "analysis_line": analysis_line(spec),
            "deck": deck_lines(spec, nm), "said": list(spec.get("said") or []),
            "question": str(spec.get("question") or "")}


__all__ = ["BODY_KEYS", "TREATMENT_WORDS", "ANALYSIS_WORDS", "SOL", "DECK_WRITTEN", "NOT_BUILT_WHY", "NOT_IN_FILE",
           "builds_model", "in_file", "pieces_of", "asked_of_file", "not_in_file", "NO_SETTING_WHY", "said_anything",
           "treatments", "mesh_as", "kept_solid", "left_out", "per_body", "face_sizes", "body_line", "name_of",
           "connection_line", "constraint_line", "load_line", "analysis_line", "NOT_IN_FILE_LINE", "deck_lines",
           "ACROSS_FEATURE_WHY", "HEX_ORDER_NEXT_BEST", "SHELL_ORDER_NEXT_BEST", "SOLID_ORDER_NEXT_BEST",
           "LEAVE_OUT_ON_SOLID", "requirements", "view"]
