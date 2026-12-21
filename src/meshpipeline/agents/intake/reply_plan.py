# Responsibility: THE PLAN AS THE CHAT IS TOLD IT (CHAT-llm11..llm13, CHAT-N11, CHAT-F5): the plan's numbers as they stand
#       now, the engine and elements the user's model makes, what the part check settled, and one story of the elements.
# Boundaries: pure over plain data (the card, the check's record, the model's kinds and sizes); it plans nothing.
# Collaborates with: agents/intake/reply_writer.py (which re-exports it and reads the data), contracts/plan_words.py
#                    (the engine's and the elements' words), agents/intake/reply_guard.py (the stage's stored record).
"""THE PLAN, SAID ONCE: every fact the chat gets on the plan is the card's - never an older costing said as the plan now,
never tetrahedra beside a model of bricks."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from meshpipeline.agents.intake.reply_guard import INTERNAL_MARKS, is_internal
from meshpipeline.contracts import element_words as EW
from meshpipeline.contracts import plan_words

_TREATMENT_WORDS = {"shell": "a shell (mid-surface, plate elements)", "solid": "a solid (tetrahedra)",
                    "solid_hex": "a solid, hex asked", "leave_out": "left out of the mesh"}
_JOINED = re.compile(r"Parts connected: (bonded|contact|not joined)")


def part_check_of(conversation: Sequence[Any], each_part: Mapping | None = None) -> dict | None:
    """CHAT-llm11: what the part check settled, from the stage's stored record, in fields the model can say in its own
    words - never the record's text. With each part's treatment set (`each_part`), the record's one "meshed as" for
    the whole model is left out: the parts' own treatments say it. None before the part is confirmed. Pure."""
    decl = next((str(m.get("content") or "") for m in reversed(list(conversation or ()))
                 if is_internal(m) and str(m.get("content") or "").lstrip().startswith(INTERNAL_MARKS[0])), "")
    if not decl:
        return None
    body = decl.split(":", 1)[1].strip() if ":" in decl else decl
    out: dict[str, Any] = {"confirmed": True}
    if body.startswith("a solid part for structural analysis"):
        out["for"] = "structural analysis (FEA)"
    elif body.startswith("the thermal model"):
        out["for"] = "electronics cooling (thermal)"
    elif "the fluid flows through it" in body:
        out["for"] = "a flow through the part (CFD)"
    elif "the fluid flows around it" in body:
        out["for"] = "a flow around the part (CFD)"
    n = re.search(r"\b(\d+) bodies\.", body)
    if n:
        out["bodies"] = int(n.group(1))
    j = _JOINED.search(body)
    if isinstance(each_part, Mapping) and each_part.get("how_parts_are_joined"):
        # CHAT-llm12: a shell-and-solid model is joined by ties, whatever the record's one word for the parts says
        out["parts_joined"] = "as each_part.how_parts_are_joined says (ties, not shared nodes)"
    elif j:
        out["parts_joined"] = {"bonded": "bonded where they touch (shared nodes)",
                               "contact": "contact where they touch (each part meshed on its own)",
                               "not joined": "not joined - the parts do not touch"}[j.group(1)]
    size = re.search(r"Part size: ([\d.]+ x [\d.]+ x [\d.]+ mm)", body)
    if size:
        out["size"] = size.group(1)
    if each_part:
        out["meshed_as"] = "each part as the user set it (each_part)"
    elif "Meshed as: shell where thin" in body:
        out["meshed_as"] = "shell where thin, solid where thick"
    elif "Meshed as: a shell" in body:
        out["meshed_as"] = "a shell (mid-surface, plate elements)"
    elif out.get("for") == "structural analysis (FEA)":
        out["meshed_as"] = _STAGE_TETS
    clean = re.search(r"Clean check: ([^.]*)", body)
    if clean:
        out["clean_check"] = clean.group(1).strip()
    return out


#: CHAT-llm12: the plan with their newest words, before its numbers land - in the plan card's own words (NOTE-50: the
#: card's base row says "updating for what you typed" and shows no count meanwhile)
PLAN_UPDATING = "being worked out now - the plan card says it is updating for what they typed and shows no count yet"
PLAN_NOT_COSTED = "could not be worked out; the run works its count out when it starts"


def _pending_words(state: str) -> str:
    return PLAN_NOT_COSTED if state == "could not be worked out" else PLAN_UPDATING


def plan_now(view: Mapping | None, plan: Mapping | None = None, *, set_now: bool = False,
             cost: str = "current") -> dict:
    """CHAT-llm11: THE PLAN AS IT STANDS NOW, for the reply - the plan with the user's requirements so far (the cost
    the reading keeps, application/plan_cost: what the card is redrawn from), never the check's first plan once a
    requirement has moved it. When this message set something and that plan is not worked out yet, the first plan is
    given only as what it was before, with the new one said to be coming. Pure."""
    state = cost

    def _m(v: Any) -> dict:
        return dict(v) if isinstance(v, Mapping) else {}
    held = _m((view or {}).get("cost"))
    after = _m(held.get("after"))
    p = _m(after.get("plan"))
    before = _m(held.get("before"))
    if after.get("elements") or p:
        out: dict[str, Any] = {}
        if after.get("elements"):
            out["elements" if not held.get("floor") else "elements_at_least"] = int(after["elements"])
        for k, name in (("base_mm", "size_mm"), ("finest_mm", "finest_mm"), ("finest_where", "finest_where"),
                        ("edges_mm", "edges_mm"), ("element", "element"), ("from_you", "set_by_the_user"),
                        ("not_applied", "not_matched_by_any_setting"), ("sizes_mm", "sizes_mm")):
            if p.get(k) not in (None, "", [], {}):
                out[name] = p[k]
        if before.get("elements"):
            out["elements_before_this_message"] = int(before["elements"])
        if state != "current":
            # CHAT-llm12: the cost on the view is an older reading's - the plan with their newest words is not known
            # (still being worked out, or it could not be worked out), so it is never said as the plan now
            out.pop("elements_before_this_message", None)
            return {"last_worked_out_plan": out, "with_their_newest_requirement": _pending_words(state)}
        out["planned"] = "with the user's requirements so far - the plan the card shows"
        return out
    first = plan_numbers(plan)
    pending = _pending_words(state)
    if set_now and first and not first.get("not_known_yet"):
        return {"before_this_message": {k: v for k, v in first.items() if k != "planned"},
                "with_this_message": pending}
    if state != "current" and first and not first.get("not_known_yet"):
        # CHAT-llm12: their newest requirement is not in these numbers yet (a turn after it, before its cost lands)
        return {"last_worked_out_plan": {k: v for k, v in first.items() if k != "planned"},
                "with_their_newest_requirement": pending}
    return first


#: CHAT-llm13 (dev, 11 Dec, ae02afd5: "FEA, static stress, hex mesh, 4 mm on the whole part" was answered "Say go ... to
#: create the quadratic tetrahedral mesh ... 10-node (quadratic) tetrahedra" beside a card saying "Engine: hex mesh
#: (bricks where the part sweeps)"): THE PLAN THE CHAT IS TOLD IS THE CARD'S. When the user's model makes parts of
#: bricks (or shells beside solids), the plan names that engine and those elements, as the card does (the same source:
#: model_spec.plan_kinds / plan_sizes, the notes' whole-mesh ask); the tetrahedral costing's count, element and
#: default sizes are kept apart, plainly labelled as not this plan
TET_ONLY = ("elements", "elements_at_least", "elements_before_this_message", "element_order", "element", "time",
            "finest_mm", "finest_where", "coarsest_mm", "parts_mm")
NOT_THIS_PLAN = ("the tetrahedral costing the part check made - NOT this plan: the user's model makes these parts of "
                 "{what}, so this count, element and these default sizes do not apply; never say them as the plan")
BRICK_SIZE_LATER = "worked out from the part when the run starts (the hexahedra are not sized by the tetrahedral plan)"

#: CHAT-N11: THE PLAN CARD AS THE USER SEES IT, in the writer's facts at the plan step - from the card's own source
#: (application/intake_brief.build_brief), so the chat can never name another engine than the card. Dev, 12 Dec (yacht,
#: "external CFD", "which mesher will you use, and why?"): the card read "Engine: hex core" and the chat answered "a
#: snapped cube mesh", its reasons general knowledge about snappyHexMesh
RULE_CARD_SAID = "CHAT-N11"
ENGINE_NOT_CHOSEN = ("not chosen yet: the app picks it from the part check once the check is done and confirmed, and "
                     "the plan card names it then - say that; never name an engine before the card does")

#: CHAT-N11: the part check's state as the screen shows it (the yacht's answer said "the part check is still being
#: drawn" under a card made from the finished, confirmed check)
CHECK_DRAWN = "being drawn on screen: nothing is chosen or set yet"
CHECK_FAILED = "did not finish"

CHECK_DONE = "done; shown on the part panel; it goes on by itself, there is nothing for the user to press or confirm"
CHECK_PLANNING = "done and confirmed by the user; the plan is being made now"
CHECK_PLANNED = "done and confirmed by the user; the plan card is on screen"


def with_card_engine(part: Mapping | None, card: Mapping | None) -> dict:
    """CHAT-N11: the part's facts with the loose-surface meshing told for the card's engine alone (its Checked line),
    never the other engines' way beside it once the card names one. Unchanged otherwise. Pure."""
    part = dict(part or {})
    mostly = part.get("mostly_loose_surfaces")
    engine = str((card or {}).get("engine") or "")
    if not isinstance(mostly, Mapping) or not engine or engine == ENGINE_NOT_CHOSEN:
        return part
    line = str((card or {}).get("checked_line") or "")
    how = {f"with {engine} (the plan card's engine)": line} if line else {}
    part["mostly_loose_surfaces"] = {**{k: v for k, v in mostly.items()
                                        if k != "how_it_is_meshed_for_flow_around_it"},
                                     **({"how_it_is_meshed_for_flow_around_it": how} if how else {})}
    return part


def with_model_engine(plan: Mapping | None, model: Mapping | None) -> dict:
    """CHAT-llm13: `plan` (plan_now / plan_numbers) as the card says it for a model of bricks or of shells and solids: the
    engine and elements the model makes, the size it sets (its own size on a part, else the size typed for the whole
    mesh, else the plan's size when the user typed it, else worked out at the run), and the tetrahedral costing's own
    figures under tetrahedral_costing_not_this_plan. Unchanged with no such model. Pure."""
    plan = dict(plan or {})
    kinds = set((model or {}).get("kinds") or ())
    engine = plan_words.plan_engine_words(sorted(kinds))
    if not engine and (model or {}).get("reading"):
        return _while_read(plan)
    if not engine:
        return plan
    element = plan_words.plan_element_words(sorted(kinds))
    what = "hexahedra" if "solid_hex" in kinds else "shells and solids"
    sizes = sorted(float(v) for v in ((model or {}).get("sizes") or {}).values() if v)
    whole = (model or {}).get("whole_mm")

    def one(p: Mapping) -> dict:
        p = dict(p)
        tet = {k: p.pop(k) for k in TET_ONLY if k in p}
        p["engine"] = engine
        p["element"] = element
        # CHAT-F5 (dev, 11 Dec, e1289dce: "what will the mesh be?" -> "Second-order 10-node tetrahedral elements"):
        # the notes' reading matched "hex mesh" to no setting of ITS OWN (plan_now's not_matched_by_any_setting), and
        # the model took that as no bricks; the user's model makes them, so that quote is applied - by the model
        unmatched = [str(q) for q in p.get("not_matched_by_any_setting") or ()]
        mine = [q for q in unmatched if _MODEL_WORDS[what].search(q)]
        if mine:
            rest = [q for q in unmatched if q not in mine]
            if rest:
                p["not_matched_by_any_setting"] = rest
            else:
                p.pop("not_matched_by_any_setting", None)
            p["applied_by_your_model"] = {"quotes": mine, "what_this_is": APPLIED_BY_MODEL.format(what=what)}
        if "solid_hex" in kinds:
            typed = "sizes" in set(p.get("set_by_the_user") or ())
            if sizes:
                p["size_mm"] = sizes[-1]
                if sizes[0] < sizes[-1]:
                    p["finest_mm"] = sizes[0]
            elif whole:
                p["size_mm"] = float(whole)
            elif not typed:
                tet["size_mm"] = p.pop("size_mm", None)
                p["size"] = BRICK_SIZE_LATER
        tet = {k: v for k, v in tet.items() if v not in (None, "", [], {})}
        if tet:
            p["tetrahedral_costing_not_this_plan"] = {**tet, "what_this_is": NOT_THIS_PLAN.format(what=what)}
        return p
    nested = [k for k in ("last_worked_out_plan", "before_this_message") if isinstance(plan.get(k), Mapping)]
    if nested:
        for k in nested:
            plan[k] = one(plan[k])
        plan.setdefault("engine", engine)
        plan.setdefault("element", element)
        return plan
    return one(plan)


#: CHAT-F5: the words the user's model answers - a quote the notes' reading matched to no setting is applied by it
_MODEL_WORDS = {"hexahedra": EW.HEX_RX,                    # CHAT-N2: the one shared set of hex words
                "shells and solids": re.compile(r"\bshell|mid-?surface|\bplate", re.I)}
APPLIED_BY_MODEL = ("these words ARE applied: the user's model (the 'Your model' card) makes these parts {what}, which "
                    "is the plan's engine - the notes' reading matched them to no setting of its own, which does not "
                    "mean they are left out")
#: CHAT-F5: the plan while the user's words are read into their model for the first time
ENGINE_BEING_READ = ("being read from the user's words into their model now - the plan card shows the engine and the "
                     "elements in a moment; say that, and never name tetrahedra or any element as the plan meanwhile")
DEFAULT_NOT_PLAN = ("the default tetrahedral costing, made before the user's words were read into their model - it may "
                    "not be this plan (their words may ask for hexahedra or shells); never say it as the plan")


def _while_read(plan: Mapping) -> dict:
    """CHAT-F5: the plan while the words are read for the first time - its engine and elements said as being read, the
    tetrahedral costing kept apart as possibly not this plan. Pure."""
    def one(p: Mapping) -> dict:
        p = dict(p)
        tet = {k: p.pop(k) for k in TET_ONLY if k in p}
        p["engine_and_elements"] = ENGINE_BEING_READ
        if tet:
            p["tetrahedral_costing_not_this_plan"] = {**tet, "what_this_is": DEFAULT_NOT_PLAN}
        return p
    plan = dict(plan or {})
    nested = [k for k in ("last_worked_out_plan", "before_this_message") if isinstance(plan.get(k), Mapping)]
    for k in nested:
        plan[k] = one(plan[k])
    return plan if nested else one(plan)


def plan_numbers(plan: Mapping | None) -> dict:
    """The plan's own numbers (application/fea_check.planned_sizes), as the reply may say them. Pure."""
    plan = dict(plan or {})
    keep = ("coarsest_mm", "parts_mm", "finest_mm", "finest_where", "elements", "time", "element_order")
    out = {k: plan[k] for k in keep if plan.get(k)}
    if out.get("element_order"):
        # CHAT-llm12: the element the plan card shows, from the plan itself (never told from elsewhere)
        out["element"] = plan_words.tetrahedra_words(int(out["element_order"]))
    if out:
        out["planned"] = "by the part check, before the user's own requirements"
    elif plan.get("why"):
        out["not_known_yet"] = str(plan["why"])
    return out


def _plan_element(plan: Any) -> str:
    """The element the plan as it stands holds, wherever plan_now put it ("" when it holds none). Pure."""
    if not isinstance(plan, Mapping):
        return ""
    if plan.get("element"):
        return str(plan["element"])
    for k in ("last_worked_out_plan", "before_this_message"):
        if isinstance(plan.get(k), Mapping) and plan[k].get("element"):
            return str(plan[k]["element"])
    return ""


ONE_SOLID = "a solid (its elements are the plan's: plan.element)"
#: the part check's own words for an FEA solid (part_check_of) - the stage's default, not the user's model
_STAGE_TETS = "a solid (tetrahedra)"
#: a plan element that is not all tetrahedra (bricks, or plates beside solids)
_NOT_ALL_TETS = re.compile(r"brick|\bhex|plate|shell", re.I)


def _plan_reading(plan: Any) -> bool:
    """CHAT-F5: whether the plan's engine and elements are still being read from the user's words (_while_read). Pure."""
    if not isinstance(plan, Mapping):
        return False
    return any(isinstance(p, Mapping) and p.get("engine_and_elements") == ENGINE_BEING_READ
               for p in (plan, plan.get("last_worked_out_plan"), plan.get("before_this_message")))


def one_story(b: Mapping) -> dict:
    """CHAT-llm12: THE NOTE TELLS ONE STORY OF THE ELEMENTS. The element a part is meshed with is the plan's (plan
    .element): a part's treatment never says another ("a solid, hex asked" beside a plan of tetrahedra made the chat say
    the plan was hex, then correct itself - dev, 11 Dec). A part treatment that then says no more than the plan does (one
    solid, no shells, nothing left out, no joins) is not given at all. Pure."""
    out = dict(b)
    part: dict = dict(out["part"]) if isinstance(out.get("part"), Mapping) else {}
    each = part.get("each_part")
    element = _plan_element(out.get("plan"))
    check_ = part.get("part_check")
    if isinstance(check_, Mapping) and check_.get("meshed_as") == _STAGE_TETS and (
            _plan_reading(out.get("plan")) or _NOT_ALL_TETS.search(element)):
        # CHAT-F5 (dev, 11 Dec, e1289dce): the stage's own "a solid (tetrahedra)" for an FEA part beside a plan of
        # bricks (or one whose elements are still being read) - the chat said "Second-order 10-node tetrahedral
        # elements" under a card of bricks. The part is a solid; its elements are the plan's
        part = {**part, "part_check": {**check_, "meshed_as": ONE_SOLID}}
        out["part"] = part
    if not isinstance(each, Mapping) or not element:
        return out
    rows = []
    for row in each.get("each_part") or ():
        row = dict(row)
        if row.get("meshed_as") == _TREATMENT_WORDS["solid_hex"] and not any(
                w in element.casefold() for w in ("hex", "brick")):
            row["meshed_as"] = ONE_SOLID
        rows.append(row)
    plain_solid = all(str(r.get("meshed_as") or "").startswith("a solid") for r in rows)
    if plain_solid and not each.get("joins") and not each.get("parts_with_none_said"):
        part = {k: v for k, v in part.items() if k != "each_part"}
        if isinstance(part.get("part_check"), Mapping) and str(part["part_check"].get("meshed_as") or "").startswith(
                "each part"):
            part["part_check"] = {**part["part_check"], "meshed_as": ONE_SOLID}
    else:
        part = {**part, "each_part": {**each, "each_part": rows}}
    out["part"] = part
    return out


def model_engine_block(model: Mapping | None) -> str:
    """CHAT-llm13: what the intake loop is told when the user's model makes bricks (or shells and solids): the plan's
    engine and elements as the card names them, over the FEA block's default tetrahedra. "" with no such model. Pure."""
    plan = with_model_engine({}, model)
    if plan.get("engine_and_elements"):
        return ("\n\n## THE PLAN'S ENGINE AND ELEMENTS: " + ENGINE_BEING_READ + ". The FEA notes' 'quadratic 10-node "
                "tetrahedra' and the request's element order are the default for an all-tetrahedral part, not "
                "necessarily this plan.\n")
    if not plan.get("engine"):
        return ""
    said = {k: v for k, v in plan.items() if k in ("engine", "element", "size_mm", "finest_mm", "size")}
    return ("\n\n## THE PLAN'S ENGINE AND ELEMENTS (the user's model, as the plan card names them): "
            + json.dumps(said, ensure_ascii=False)
            + ". This is what the plan builds: say this engine and these elements. The FEA notes' 'quadratic 10-node "
              "tetrahedra' - and the request's 'second-order 10-node elements (element_order 2)' - are the default "
              "for an all-tetrahedral part, not this plan; a tetrahedral count or element is never this plan's; a "
              "checklist line saying the hex or shell words were 'not applied' means no setting of the notes' "
              "reading matched them - the user's model applies them.\n")


def plan_card_block(card: Mapping | None, check: Mapping | None = None) -> str:
    """CHAT-N11: what the intake loop is told at the plan step - the plan card as it is on screen and the part check's
    state, the same facts the reply writer gets. "" with no card engine and no check. Pure."""
    said = {k: v for k, v in (card or {}).items() if k != "rule"}
    if not said.get("engine") and not check:
        return ""
    st = {k: v for k, v in (check or {}).items() if k != "rule"}
    return ("\n\n## THE PLAN CARD ON SCREEN (" + RULE_CARD_SAID + "): " + json.dumps(said, ensure_ascii=False)
            + (". THE PART CHECK: " + json.dumps(st, ensure_ascii=False) if st else "")
            + ". Asked which engine or mesher, name the card's engine and give why from these lines; never another "
              "mesher, never reasons from general knowledge about one.\n")


def moved_on_plain(card: Mapping, state: Mapping) -> str:
    """CHAT-N11: the true line when the model cannot answer a message the check moved on from: where the check is and
    the card's engine (none named before the card names one). Pure."""
    s = str((state or {}).get("state") or "")
    engine = str((card or {}).get("engine") or "")
    head = "The part check is done and confirmed" if s in (CHECK_PLANNED, CHECK_PLANNING) else "The part check is done"
    if engine and engine != ENGINE_NOT_CHOSEN:
        why = str((card or {}).get("checked_line") or "").rstrip(".")
        return f"{head}. The plan on the card uses {engine}" + (f": {why[:1].lower()}{why[1:]}." if why else ".")
    return f"{head}; the plan is being made now, and the card will name the engine."


__all__ = ["RULE_CARD_SAID", "ENGINE_NOT_CHOSEN", "CHECK_DRAWN", "CHECK_FAILED", "CHECK_DONE", "CHECK_PLANNING",
           "CHECK_PLANNED", "PLAN_UPDATING", "PLAN_NOT_COSTED", "plan_now", "TET_ONLY", "NOT_THIS_PLAN",
           "BRICK_SIZE_LATER", "with_card_engine", "with_model_engine", "APPLIED_BY_MODEL", "ENGINE_BEING_READ",
           "DEFAULT_NOT_PLAN", "plan_numbers", "ONE_SOLID", "one_story", "part_check_of", "plan_card_block",
           "model_engine_block", "moved_on_plain"]
