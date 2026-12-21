# Responsibility: THE CONVERSATIONAL REPLY WRITER (CHAT-llm1..llm6): one model call per chat turn that answers what the
#       user actually said, as a meshing and simulation expert, from the conversation, the part's facts, the plan's
#       numbers and the list of what the system really did with the message - then a narrow truth check, one
#       correction ask when a reply claims something not done, and the code's plain sentence only when the call fails.
# Owns: the turn brief (did-list, part facts, plan numbers, stage, next step), the writer's system prompt, the truth
#       guard, the retry, the fallback log and its counters, the did-list built from the plan step's checklist facts
#       and the "Your model" card's rows.
# Boundaries: it changes nothing - what was set is decided elsewhere (the checklist, the card, the approval authority)
#       and handed in as the did-list. The model is the intake's own (contracts/model_inference.call_intake_model).
#       Never raises.
"""ONE REPLY WRITER, MODEL FIRST (CHAT-llm1).

The chat used to answer a message with a sentence built in code ("I've set 5 mm elements on the whole part.",
"That doesn't set anything on the mesh, so nothing on the plan changes.") whenever a strict guard or a short clock
refused the model's. Now every turn after a user message is written by the model, the way an expert colleague
answers in chat:

- the model gets the conversation so far, the user's message (with the faces they picked, named as the screen names
  them), the part's facts (size, bodies, wall thickness, holes), the stage and route, the plan's numbers, and
  WHAT THE SYSTEM DID WITH THIS MESSAGE - the did-list: each item set / kept for the run / not placed / not possible
  / waiting for a click / nothing - plus what the user can do next;
- THE SYSTEM PROMPT (`SYSTEM_PROMPT`) says only who it is, what it can see, and to be truthful about the mesh. No
  length, tone, examples or required closing line (Areen, 11 Dec: "just make it feel like an actual LLM and
  meshing/sim expert"); nothing is appended to, swapped in or filtered out of what it writes;
- THE TRUTH CHECK (`check`) is mechanical and narrow - only claims that the app DID something: a "set / applied /
  changed" claim when the did-list set nothing, a length claimed as set that the did-list does not hold as set, and
  an element or cell count stated for this mesh that the note does not hold. Advice ("around 2 mm suits it"),
  general knowledge and textbook numbers are never checked. A miss is named to the model ONCE and its corrected
  reply is said as written (a miss still in it is logged and counted). The code's plain sentence is said only when
  the model call fails or times out - logged and counted in `STATS`.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar
from types import SimpleNamespace
from typing import Any

from meshpipeline.agents.intake.reply_did import (  # noqa: F401 - part of this module's names
    CARD_READING,
    CARD_STALE,
    KEPT,
    NOT_PLACED,
    NOT_POSSIBLE,
    NOTHING,
    SET,
    SET_DIFFERENTLY,
    SETS,
    SIZE_TOLERANCE,
    STATUSES,
    WAITING,
    agree_with_plan,
    card_rows_for,
    did_by_card,
    did_from_card,
    did_from_plan_facts,
    did_from_turn,
    downgrade_by_card,
    item,
    plain_of,
    rows_of_card,
    still_reading,
    their_asks,
)
from meshpipeline.agents.intake.reply_guard import (  # noqa: F401 - part of this module's names
    COUNT_FROM,
    INTERNAL_MARKS,
    check,
    is_internal,
    leaks,
    without_internal,
)
from meshpipeline.agents.intake.reply_note import (  # noqa: F401 - part of this module's names
    _PART_ID,
    HISTORY,
    HISTORY_CHARS,
    SYSTEM_PROMPT,
    _history,
    _part_block,
    brief,
    compose_system,
    face_words,
    messages_for,
    wants_mesh_views,
    wants_views,
    with_part_names,
)
from meshpipeline.agents.intake.reply_plan import (  # noqa: F401 - part of this module's names
    _MODEL_WORDS,
    _TREATMENT_WORDS,
    APPLIED_BY_MODEL,
    BRICK_SIZE_LATER,
    CHECK_DONE,
    CHECK_DRAWN,
    CHECK_FAILED,
    CHECK_PLANNED,
    CHECK_PLANNING,
    DEFAULT_NOT_PLAN,
    ENGINE_BEING_READ,
    ENGINE_NOT_CHOSEN,
    NOT_THIS_PLAN,
    ONE_SOLID,
    PLAN_NOT_COSTED,
    PLAN_UPDATING,
    RULE_CARD_SAID,
    TET_ONLY,
    model_engine_block,
    moved_on_plain,
    one_story,
    part_check_of,
    plan_card_block,
    plan_now,
    plan_numbers,
    with_card_engine,
    with_model_engine,
)

logger = logging.getLogger(__name__)

RULE = "CHAT-llm1"
#: the first try may take this long, the retry this long (the route's own 120 s per attempt is far longer)
TIMEOUT_S = 25.0
RETRY_TIMEOUT_S = 15.0
#: the name the call is traced under
MODEL_NAME = "ChatReply"

SOURCE_MODEL, SOURCE_RETRY, SOURCE_FALLBACK = "model", "model_retry", "fallback"
#: counted (not a source) when a corrected reply still claims something the did-list does not hold
SOURCE_MISSED = "still_missed"

#: how often each source was used since the process started, per place (measured, never shown)
STATS: dict[str, dict[str, int]] = {}


def _count(where: str, source: str) -> None:
    STATS.setdefault(where, {}).setdefault(source, 0)
    STATS[where][source] += 1


# #
# the did-list
# #


def turn_spec(session_id: str) -> dict | None:
    """The session's model spec with its card rows ("brief"), as engines/promises.turn_outcome reads it; None when
    there is none yet. Never raises."""
    try:
        from meshpipeline.application import model_spec as SPEC
        facts = SPEC._facts(str(session_id))
        if facts is None:
            return None
        return SPEC.spec_of(SPEC.load(str(session_id)), facts)
    except Exception as exc:  # noqa: BLE001 - the run's own rule for a typed size stands
        logger.info("chat reply: no model spec for the turn (%s)", type(exc).__name__)
        return None


def turn_did(note: Mapping, session_id: str) -> list[dict]:
    """What one message really set, by the card's account (engines/promises.turn_outcome); [] when it holds no ask
    from these words (the plan step's own facts then say it). Never raises."""
    try:
        from meshpipeline.engines import promises as PK
        return did_from_turn(PK.turn_outcome(note, turn_spec(session_id)))
    except Exception as exc:  # noqa: BLE001 - the plan step's facts alone
        logger.info("chat reply: no turn outcome (%s)", type(exc).__name__)
        return []


#: CHAT-llm12: the hard cap on the card's read of the newest message made for a reply (the reading's model call; past
#: it the reply goes with the card as it stands, its newest words said as still being read)
CARD_READ_CAP_S = 25.0


def card_view(session: Any) -> dict:
    """The "Your model" card as it stands (application/model_spec.view: no model call): {"status": "none"} off the FEA
    route, "stale" while the newest words are not read into it yet, "ready" with its rows. Never raises."""
    try:
        from meshpipeline.application import model_spec as SPEC
        got = SPEC.view(session)
        return dict(got) if isinstance(got, Mapping) else {"status": "none"}
    except Exception as exc:  # noqa: BLE001 - no card
        logger.info("chat reply: the card could not be read (%s)", type(exc).__name__)
        return {"status": "none"}


def read_card(session: Any) -> dict:
    """The card's read of the words as they stand, made here when nobody has made it yet - the same read the console's
    poll makes, shared with it (application/card_read: one model call per message). The reader's question is kept with
    the reading, never handed on. Blocking. Never raises."""
    try:
        from meshpipeline.application import card_read
        got = dict(card_read.read_shared(session) or {})
        got.pop("ask", None)
        if got.get("failed"):
            return {**card_view(session), "failed": True}
        return got
    except Exception as exc:  # noqa: BLE001 - the card as it stands
        logger.info("chat reply: the card was not read (%s)", type(exc).__name__)
        return card_view(session)


async def card_now(session: Any, *, cap_s: float | None = None) -> dict:
    """CHAT-llm12: THE CARD AS IT STANDS WITH THIS MESSAGE. The reply is written from the "Your model" card's rows; when
    the card has not read the newest words yet (status "stale") the reply makes that read itself (`read_card`, shared
    with the console's poll - no poll is waited for), within CARD_READ_CAP_S; a read that fails or runs past the cap
    leaves the card as it stands (stale: the newest words said as still being read). Never raises."""
    got = await asyncio.to_thread(card_view, session)
    if got.get("status") != CARD_STALE:
        return got
    try:
        got = await asyncio.wait_for(asyncio.to_thread(read_card, session),
                                     timeout=CARD_READ_CAP_S if cap_s is None else cap_s)
    except Exception as exc:  # noqa: BLE001 - past the cap: the card as it stands
        logger.info("chat reply: the card's read of the newest words did not finish in time (%s) - session=%s",
                    type(exc).__name__, getattr(session, "id", ""))
        got = await asyncio.to_thread(card_view, session)
    return got


def card_sets_nothing(session: Any, said: str) -> bool | None:
    """CHAT-llm12: whether the card holds these words as setting nothing (every row from them not placed or not
    possible): True / False; None while it is still reading them (or off its route: False). Never raises."""
    card = card_view(session)
    if card.get("status") == CARD_STALE:
        card = read_card(session)               # the same shared read the reply makes (no poll waited for)
    if card.get("status") == CARD_STALE:
        return None
    if card.get("status") != "ready":
        return False
    did = did_from_card(rows_of_card(card), said)
    return bool(did) and not any(i.get("status") in SETS for i in did)


def card_rows(session: Any) -> list[dict]:
    """The "Your model" card's rows as they stand (application/model_spec.view: no model call); [] when there is no
    card or it cannot be read."""
    try:
        from meshpipeline.application import model_spec as SPEC
        got = SPEC.view(session) or {}
        rows = got.get("rows") or (got.get("view") or {}).get("rows") or []
        return [dict(r) for r in rows if isinstance(r, Mapping)]
    except Exception as exc:  # noqa: BLE001 - no card: nothing to downgrade by
        logger.info("chat reply: the card could not be read (%s)", type(exc).__name__)
        return []


# #
# the part's facts
# #

def part_facts(session_id: str) -> dict:
    """What the geometry check measured, trimmed for a reply: each body's size, wall thickness and thin axis, its
    holes (diameter and how many). {} when nothing is measured yet. Never raises."""
    try:
        from meshpipeline.application import model_spec as SPEC
        got = SPEC._facts(str(session_id)) or {}
    except Exception as exc:  # noqa: BLE001 - no part facts: the reply goes without them
        logger.info("chat reply: the part facts could not be read (%s)", type(exc).__name__)
        seen = part_seen_of(str(session_id))
        return {"seen": seen} if seen else {}
    extra = _check_facts(str(session_id))
    bodies = []
    for b in list(got.get("bodies") or ())[:6]:
        if not isinstance(b, Mapping):
            continue
        row: dict[str, Any] = {"name": str(b.get("name") or b.get("id") or "")}
        if b.get("size_mm"):
            row["size_mm"] = [round(float(v), 2) for v in b["size_mm"] if isinstance(v, (int, float))]
        if b.get("thickness_mm"):
            try:
                wall = round(float(b["thickness_mm"]), 3)
                # (with no wall measured the check gives the box's smallest side: that is no wall)
                if not row.get("size_mm") or wall < 0.999 * min(row["size_mm"]):
                    row["typical_wall_mm"] = wall
            except (TypeError, ValueError):
                pass
        if b.get("thin_axis"):
            row["thin_along"] = b["thin_axis"]
        holes = [{"diameter_mm": h.get("diameter_mm"), "count": h.get("count")}
                 for h in b.get("holes") or () if isinstance(h, Mapping) and h.get("diameter_mm")]
        if holes:
            row["holes"] = holes[:8]
        if b.get("bore_diameters_mm"):
            row["bores_mm"] = list(b["bore_diameters_mm"])[:8]
        bodies.append(row)
    seen = part_seen_of(str(session_id))
    if not bodies:
        # a file of surfaces has no body: what the check read of the file still reaches the chat (SURF-20)
        bare = {k: extra[k] for k in ("the_file", "mostly_loose_surfaces", "edges_and_loose_faces") if extra.get(k)}
        return {**({"seen": seen} if seen else {}), **bare}
    out: dict[str, Any] = {"bodies": bodies, "body_count": len(got.get("bodies") or ())}
    if any("typical_wall_mm" in b for b in bodies):
        # CHAT-llm12: a body's typical wall is the middle of its walls, not its thinnest (the thinnest is
        # `thinnest_wall`, measured face by face)
        out["typical_wall_is"] = "the body's typical (middle) wall thickness - not its thinnest"
    if seen:
        out["seen"] = seen
    return {**out, **extra}


def part_seen_of(session_id: str) -> dict | None:
    """CHAT-llm9: what the part looks like, from the look the app took at its pictures after the upload
    (application/part_seen) - marked as an impression from pictures. None when there is none. Never raises."""
    try:
        from meshpipeline.application import part_seen as PS
        return PS.for_chat(PS.load(str(session_id)))
    except Exception as exc:  # noqa: BLE001 - the numbers alone
        logger.info("chat reply: no understanding of the part (%s)", type(exc).__name__)
        return None


def chat_sees_pictures() -> bool:
    """Whether the chat role's route takes pictures."""
    try:
        from meshpipeline.agents.intake.settings import chat_route
        from meshpipeline.contracts.model_routing import Capability
        return Capability.MULTIMODAL in chat_route().required_capabilities
    except Exception:  # noqa: BLE001 - not known: no pictures
        return False


def part_views(session_id: str, words: str, conversation: Sequence[Any] = ()) -> list[str]:
    """The part's views (data URLs) for this turn, when the chat route sees pictures and the turn is one they help.
    [] otherwise. Never raises."""
    if not session_id or not chat_sees_pictures() or not wants_views(words, conversation):
        return []
    try:
        from meshpipeline.application import part_seen as PS
        return PS.view_urls(str(session_id))
    except Exception:  # noqa: BLE001 - the words alone
        return []


def _check_facts(session_id: str) -> dict:
    """What else the stored part check measured, for describing the shape: its features by kind (bores, fillets,
    flat faces...) with their names, whether the CAD was found clean, and the check's own one-line reading when it has
    one. {} when there is nothing more. Never raises."""
    try:
        from meshpipeline.application.geometry_check import read_check
        from meshpipeline.application.part_matches import parts_seen
        check = read_check(session_id) or {}
        out: dict[str, Any] = {}
        kinds: dict[str, int] = {}
        names: list[str] = []
        for r in (parts_seen(check) or {}).get("table") or ():
            if isinstance(r, Mapping) and r.get("feature"):
                k = str(r.get("kind") or "feature")
                kinds[k] = kinds.get(k, 0) + int(r.get("count") or 1)
                if r.get("name") and len(names) < 12:
                    names.append(str(r["name"]))
        if kinds:
            out["features_by_kind"] = kinds
            out["feature_names"] = names
        # CHAT-llm12: THE THINNEST WALL, AS THE PART PANEL SHOWS IT (cad/fea_measure: rays along the inward normal
        # from every face) - its value and its face; the bodies' typical walls are labelled typical, never smallest
        from meshpipeline.cad.fea_measure import FACT_KEY
        rec = (check.get("facts") or {}).get(FACT_KEY)
        if isinstance(rec, Mapping):
            got_t = rec.get("thickness")
            thick: Mapping = got_t if isinstance(got_t, Mapping) else {}
            if thick.get("min_mm") is not None:
                out["thinnest_wall"] = {"mm": round(float(thick["min_mm"]), 2),
                                        **({"where": face_words(str(thick["face"]))} if thick.get("face") else {}),
                                        "measured": "the part check's wall measurement, as the part panel shows it"}
            counts = {str(k): int(v) for k, v in (rec.get("counts") or {}).items() if v}
            if counts:
                from meshpipeline.application.fea_check import hot_spot_words
                out["stress_raisers_found"] = hot_spot_words(counts)
        # PLAN-fea-46: THE OFFERS TO MESH OVER SMALL FEATURES, with their measured cost - said as the stage says them
        # ("meshed at the size around them"; never removed), taken by a yes in words or the stage's button
        from meshpipeline.application.fea_check import PLAN_FACT_KEY
        from meshpipeline.engines import fea_feature_offers as FO
        nxt = FO.next_run_offers(session_id, None, check.get("facts"))      # the plan the next run will mesh
        offers = FO.chat_facts(nxt if nxt is not None else
                               ((check.get("facts") or {}).get(PLAN_FACT_KEY) or {}).get("offers"))
        if offers:
            out["offers_to_mesh_over_small_features"] = {
                "offers": offers,
                "how_to_say_them": ("Say an offer in plain words: the features, about how much of the mesh they cost, "
                                    "that they can be meshed at the size around them, and its trade_off in one short "
                                    "sentence - every time you mention an offer or take a yes to one. Never recommend "
                                    "an offer yourself: state the cost and the trade-off and let the user decide. "
                                    "Never say a feature is removed or simplified away: it keeps its shape. The user takes one by saying yes to it in "
                                    "words, or by the 'Use the coarser size' button under Mesh size; keeping them fine "
                                    "is doing nothing. One is taken when the user's notes hold its ask on its faces.")}
        # CHAT-F3: THE PLAN'S OWN THINNEST WALL - a thin spot the panel's wall rays miss (exercise_jion: 1.68 mm on
        # Face_7 under a panel's 2 mm) is the thinnest wall said, with its face, its point and the planned count there
        from meshpipeline.application import mesh_lookup
        # PLAN-fea-45: a wall the size typed holds coarser is said at that size and the count it gives (a warning)
        planned = mesh_lookup.planned_thinnest_wall(mesh_lookup.kept_plan(session_id),
                                                    held=mesh_lookup.costed_held_walls(session_id))
        if planned and mesh_lookup.notes_state(session_id) == mesh_lookup.NOTES_PENDING:
            # CHAT-N8: the notes are being read or costed (or wait for the part's sizing): where the wall is and how
            # thick, never the earlier plan's size or count on it
            planned = mesh_lookup.wall_while_pending(planned)
        rays = out.get("thinnest_wall") or {}
        if planned.get("mm") and (not rays.get("mm") or float(planned["mm"]) < float(rays["mm"]) - 0.005):
            if rays:
                out["wall_rays_thinnest"] = rays
            out["thinnest_wall"] = planned
        # SURF-20: A FILE WITH NO CLOSED SOLID - the check's own reading (the part panel's "No closed solid" line):
        # its FEA mesh can only be a shell, and that is still an FEA mesh (dev, 11 Dec, sample_hard_top.3dm)
        from meshpipeline.application import surface_check
        from meshpipeline.application.fea_check import check_live
        file_fact = surface_check.chat_fact(check.get("facts") or {}, live=check_live(check))
        if file_fact:
            out["the_file"] = file_fact
        # LOOSE-1: solids with surfaces in no solid beside them - what a solid mesh leaves out, by share of the area
        from meshpipeline.application import loose_surface
        loose = loose_surface.chat_fact(check.get("facts") or {})
        if loose:
            out["surfaces_in_no_solid"] = loose
        # LOOSE-3: a model that is mostly loose surfaces - what it is and how it is meshed, the plan card's words
        mostly = loose_surface.chat_count_fact(check.get("facts") or {})
        if mostly:
            out["mostly_loose_surfaces"] = mostly
        # VIEW-1: the part's edges and loose faces, counted as the stage's Health view shows them
        from meshpipeline.cad import edge_health
        edges = edge_health.words((check.get("facts") or {}).get(edge_health.FACT_KEY))
        if edges:
            out["edges_and_loose_faces"] = edges
        prop = check.get("proposal") or {}
        if "defect_code" in prop:
            out["cad_clean"] = not prop.get("defect_code")
        said = prop.get("understanding")
        if isinstance(said, str) and 0 < len(said) <= 300:
            out["check_reads_it_as"] = said
        return out
    except Exception as exc:  # noqa: BLE001 - the bodies alone
        logger.info("chat reply: no extra check facts (%s)", type(exc).__name__)
        return {}


# #
# CHAT-llm11: what the part check settled, and each part's treatment, as the chat is told them
# #

#: CHAT-llm12: how a shell-and-solid model is joined, as the run builds it (engines/shell_links SHLINK-1/2,
#: engines/body_treatment TIED_WORDS): ties, never shared nodes - a model told only "bonded" said "sharing nodes"
MIX_JOINED = ("each solid part is tied to the shells where they meet by constraint equations (CalculiX / Abaqus "
              "*EQUATION, Nastran MPC, Ansys CE) - not by shared nodes; the result counts the ties. A solid that "
              "meets no shell edge or face is not tied, and bolted or contact joins are not tied either - the result "
              "says which")
_SHELLISH, _SOLIDISH = {"shell"}, {"solid", "solid_hex"}


def parts_as_set(session_id: str) -> dict | None:
    """CHAT-llm11: each part's treatment as the user's model sets it for the run (application/model_spec.for_run, the
    "Your model" card with the user's edits) - which part is a shell, which a solid, which left out - by the part's
    name, with the joins the model holds. None when the model sets no treatment. Never raises."""
    try:
        from meshpipeline.application import model_spec as SPEC
        from meshpipeline.contracts import model_spec as MS
        spec = SPEC.for_run(str(session_id))
        said = MS.treatments(spec)
        if not said:
            return None
        facts = SPEC._facts(str(session_id)) or {}
        names = {str(b.get("id")): str(b.get("name") or "") for b in facts.get("bodies") or () if isinstance(b, Mapping)}
        rows = [{"part": names.get(bid) or bid, "meshed_as": _TREATMENT_WORDS.get(kind, kind)}
                for bid, kind in said.items()]
        others = [n or bid for bid, n in names.items() if bid not in said]
        out: dict[str, Any] = {"each_part": rows[:24],
                               "from": "the user's model for the run (the 'Your model' card, with their edits)"}
        if others:
            out["parts_with_none_said"] = others[:24]
        joins = (spec or {}).get("connections")
        if joins:
            out["joins"] = joins[:12] if isinstance(joins, list) else joins
        kinds = set(said.values())
        if kinds & _SHELLISH and kinds & _SOLIDISH:
            out["how_parts_are_joined"] = MIX_JOINED
        return out
    except Exception as exc:  # noqa: BLE001 - the part check's words alone
        logger.info("chat reply: the parts' treatments were not read (%s)", type(exc).__name__)
        return None


def model_plan(session: Any, view: Mapping | None = None) -> dict:
    """What the user's model sets for the plan, from the card's own sources: {"kinds" (model_spec.plan_kinds), "sizes"
    (plan_sizes, mm by body), "whole_mm" (the notes' whole-mesh size ask, as the checklist reads it)}; {} when the model
    sets nothing the stage's own plan does not already say. Blocking; never raises."""
    try:
        from meshpipeline.application import model_spec as SPEC
        kinds = SPEC.plan_kinds(session)
        if not SPEC.plan_engine_words(kinds):
            # CHAT-F5: no reading held yet while the words are read for the first time (NOTE-spec30) - the plan's
            # engine is not known: never the tetrahedral default said as the plan meanwhile
            from meshpipeline.application import card_read
            return {"reading": True} if not kinds and card_read.first_read_pending(session) else {}
        out: dict[str, Any] = {"kinds": list(kinds), "sizes": dict(SPEC.plan_sizes(session))}
        if view is None:
            from meshpipeline.application import part_matches
            view = part_matches.view(session)
        for a in (view or {}).get("asks") or () if isinstance(view, Mapping) else ():
            if isinstance(a, Mapping) and a.get("field") == "global" and a.get("how") == "set":
                try:
                    mm = float(a.get("mm") or 0.0)
                except (TypeError, ValueError):
                    mm = 0.0
                if mm > 0:
                    out["whole_mm"] = mm
                    break
        return out
    except Exception as exc:  # noqa: BLE001 - the plan as the stage made it
        logger.info("chat reply: the model's plan was not read (%s)", type(exc).__name__)
        return {}


CARD_SAY = ("the engine is the card's: name only it, and say why from these lines (the ranking's own reasons, and what "
            "the card says it does with this part) - never another mesher, never general knowledge about one")


def ranking_reasons(session: Any, engine: str) -> list[str]:
    """CHAT-N11: why the ranking put `engine` first, in its own words - the kept recommendation's fit for it (its rule in
    words, its reason, its heads-up: engines/fitness.EngineFit, kept on the selection by agents/intake/executor); []
    when none is kept. Pure."""
    from meshpipeline.engines.fitness import RULE_WORDS
    gate = getattr(session, "intake_gate", None)
    sel = gate.get("selection") if isinstance(gate, Mapping) else None
    rec = sel.get("recommendation") if isinstance(sel, Mapping) else None
    fit = next((f for f in (rec or {}).get("fits") or () if isinstance(f, Mapping)
                and str(f.get("engine") or "") == str(engine)), None) if isinstance(rec, Mapping) else None
    if fit is None:
        return []
    out = [RULE_WORDS.get(str(fit.get("rule") or ""), ""), str(fit.get("reason") or ""),
           str(fit.get("heads_up") or "")]
    return [x.strip() for x in out if x and x.strip()]


def plan_card_said(session: Any) -> dict:
    """CHAT-N11: the plan card as it is on screen - its engine, what the card's Checked line says that engine does with
    this part, the ranking's reasons, its input and purpose - from the card's own builder; the engine said as not chosen
    yet when the card names none. Blocking (store reads); never raises."""
    try:
        from meshpipeline.application.intake_brief import build_brief
        card = build_brief(session) or {}
    except Exception as exc:  # noqa: BLE001 - said as not chosen: never a guess
        logger.info("chat reply: the plan card was not read (%s)", type(exc).__name__)
        card = {}
    if not card.get("engine") or not card.get("engine_label"):
        return {"rule": RULE_CARD_SAID, "engine": ENGINE_NOT_CHOSEN}
    out: dict[str, Any] = {"rule": RULE_CARD_SAID, "engine": str(card["engine_label"])}
    for key, said in (("purpose_label", "purpose"), ("input_kind_label", "input")):
        if card.get(key):
            out[said] = str(card[key])
    checked = next((str(c.get("label")) for c in card.get("checks") or () if isinstance(c, Mapping)
                    and c.get("id") == "engine_compatible" and c.get("status") == "pass" and c.get("label")), "")
    if checked:
        out["checked_line"] = checked
    why = ranking_reasons(session, str(card["engine"]))
    if why:
        out["why_this_engine"] = why
    out["say"] = CARD_SAY
    return out


# (19 Dec: there is no OK to press - the part goes on by itself once read: viewer/geometry_stage autoGo, and the
# server's own, application/check_by_itself; Opus told users three times to press one)


def check_confirmed(session_id: str, messages: Sequence[Any] = ()) -> bool:
    """Whether the user confirmed the part check: its stored confirmation, else its declaration in the conversation.
    Never raises."""
    from meshpipeline.application.geometry_confirmation import CONFIRMED_MARK
    if any(isinstance(m, Mapping) and m.get("role") == "assistant"
           and str(m.get("content") or "").startswith(CONFIRMED_MARK) for m in messages or ()):
        return True
    try:
        from meshpipeline.application.geometry_check import check_object_key
        from meshpipeline.contracts.object_storage import get_object_store
        get_object_store().get_bytes(object_key=check_object_key(str(session_id), "confirmed.json"))
        return True
    except Exception:  # noqa: BLE001 - ObjectNotFound, or no store: not confirmed
        return False


def check_state(session_id: str, messages: Sequence[Any] = (), *, planned: bool = False) -> dict:
    """CHAT-N11: the part check as it stands - {"state", "the_app_asked" (a question of the app's still waiting for an
    answer, its own words)}; {} with no check. `planned`: the plan is made (the session's request). Never raises."""
    try:
        from meshpipeline.application.geometry_check import read_check
        check = read_check(str(session_id))
    except Exception:  # noqa: BLE001 - nothing said of it
        return {}
    if not isinstance(check, Mapping):
        return {}
    status = str(check.get("status") or "")
    confirmed = check_confirmed(session_id, messages)
    state = (CHECK_PLANNED if planned else CHECK_PLANNING) if confirmed else \
        CHECK_DRAWN if status in ("pending", "scouted") else CHECK_FAILED if status == "failed" else CHECK_DONE
    out: dict[str, Any] = {"rule": RULE_CARD_SAID, "state": state}
    took = (check.get("progress") or {}).get("current") if isinstance(check.get("progress"), Mapping) else ""
    if confirmed or status not in ("pending", "scouted", "failed"):
        if isinstance(took, str) and took.startswith("Checked"):
            out["took"] = took
    if confirmed:
        said = [m for m in messages or () if isinstance(m, Mapping)]
        last = next((m for m in reversed(said) if m.get("role") == "assistant"), None)
        words = str((last or {}).get("content") or "")
        from meshpipeline.agents.intake.flow import is_conditions_question
        from meshpipeline.contracts.user_notes import system_written
        if words and not system_written(words) and ("?" in words or "tell me what to change" in words.lower()
                                                    or is_conditions_question(words)):
            out["the_app_asked"] = words[:400]
    return out


def reader_question(session_id: str) -> str:
    """CHAT-llm12: what the model reader (application/model_spec) still needs from a click on the part - its open
    question, kept with its reading. It is never posted as a bubble of its own; it is in the writer's note, for the
    model to mention when it matters, in its own words. "" when there is none. Never raises."""
    try:
        from meshpipeline.application import model_spec as SPEC
        got = SPEC.load(str(session_id)) if session_id else {}
        q = (got.get("read") or {}).get("question") if isinstance(got, Mapping) else ""
        return " ".join(str(q or "").split())[:300]
    except Exception as exc:  # noqa: BLE001 - none said
        logger.info("chat reply: no reader question (%s)", type(exc).__name__)
        return ""


# #
# the brief and the prompt
# #

#: when the message being answered reached the app (api/v1/chat sets it): how long it has waited is then a fact
MESSAGE_AT: ContextVar[float | None] = ContextVar("message_at", default=None)
PART_READ_ONCE = ("the part's file was read and measured once, after the upload. The measurements are kept and used for "
                  "every reply: a message does not read, measure or check the part again")
PART_BEING_READ = ("the part's file is being read and measured now. This happens once for an upload, not again for each "
                   "message")
NOT_KNOWN = "not known"


def about_this_app(session_id: str, *, now: float | None = None) -> dict:
    """THE TRUE FACTS ABOUT ITSELF a reply may be asked for (dev, 18 Dec, "why do u take so long to reply, what r u
    doing"): the part is read once, what the app is doing now, how long this message has waited. What is not known is
    said as not known. Never raises."""
    import time
    out: dict[str, Any] = {"this_reply": "you are writing it now, from the conversation and this note"}
    at = MESSAGE_AT.get()
    out["seconds_this_message_has_waited"] = max(0, round((now or time.time()) - at)) if at else NOT_KNOWN
    out["why_an_earlier_reply_took_long"] = NOT_KNOWN
    try:
        from meshpipeline.application.geometry_check import read_check
        check = read_check(str(session_id)) if session_id else None
        if isinstance(check, Mapping) and check.get("status"):
            working = check.get("status") in ("pending", "scouted")
            out["the_part"] = PART_BEING_READ if working else PART_READ_ONCE
            step = (check.get("progress") or {}).get("current") if isinstance(check.get("progress"), Mapping) else ""
            if working and step:
                out["happening_now"] = str(step)
    except Exception:  # noqa: BLE001 - said without it
        pass
    return out


# #
# the call
# #

async def _ask_model(messages: list[dict], *, job_id: str, user_id: str) -> str:
    from meshpipeline.contracts import model_inference as llm_router
    # CHAT-llm7: the chat writer's own role (the intake's model unless CHAT_MODEL / CHAT_PROVIDER / CHAT_EFFORT say)
    got = await llm_router.call_chat_model(messages=messages, job_id=job_id, user_id=user_id, name=MODEL_NAME)
    if not getattr(got, "ok", True):
        raise RuntimeError(str(getattr(got, "failure_marker", "") or "no answer"))
    return str(getattr(got, "assistant_text", "") or "").strip()


#: the model call (tests replace it: no live model there)
_ask = _ask_model


#: CHAT-llm13: how many look_up_mesh calls one reply may make before it must answer from what it has
MAX_LOOKUPS = 4


async def _round_model(messages: list[dict], *, tools: list[dict] | None, job_id: str, user_id: str) -> Any:
    from meshpipeline.contracts import model_inference as llm_router
    return await llm_router.call_chat_model(messages=messages, job_id=job_id, user_id=user_id, name=MODEL_NAME,
                                            tools=tools)


#: one model round that may call a tool (tests replace it: no live model there)
_round = _round_model


def asker_with_lookup(lookup: Callable[[Mapping], Any], *, max_calls: int = MAX_LOOKUPS) -> Callable:
    """CHAT-llm13: THE WRITER'S TOOL LOOP - an `ask` (as `_ask`) whose model may call look_up_mesh: each call is
    answered by `lookup(args)` (async, a dict) and the model asked again, until it writes its words (after
    `max_calls` it is asked with no tool). The answer is the model's words alone."""
    async def ask(messages: list[dict], *, job_id: str = "", user_id: str = "") -> str:
        from meshpipeline.agents.intake.agent import LOOK_UP_MESH_TOOL
        from meshpipeline.agents.loop.provider_round import assistant_turn
        msgs, calls = list(messages), 0
        while True:
            got = await _round(msgs, tools=[LOOK_UP_MESH_TOOL] if calls < max_calls else None, job_id=job_id,
                               user_id=user_id)
            if not getattr(got, "ok", True):
                raise RuntimeError(str(getattr(got, "failure_marker", "") or "no answer"))
            asked = list(getattr(got, "tool_calls", None) or ())
            if not asked or calls >= max_calls:
                return str(getattr(got, "assistant_text", "") or "").strip()
            msgs.append(assistant_turn(got))
            for c in asked:
                calls += 1
                try:
                    args = json.loads(c.arguments or "{}") if isinstance(c.arguments, str) else dict(c.arguments)
                except (TypeError, ValueError):
                    args = {}
                if c.name != "look_up_mesh":
                    res: Any = {"not_held": f"no tool named {c.name} here: answer in words"}
                elif calls > max_calls:
                    res = {"not_held": "look_up_mesh limit reached for this reply: answer from what you have"}
                else:
                    res = await lookup(args if isinstance(args, Mapping) else {})
                logger.info("chat reply: look_up_mesh %s", sorted(args) if isinstance(args, Mapping) else "?")
                msgs.append({"role": "tool", "tool_call_id": c.id,
                             "content": json.dumps(res, ensure_ascii=False, default=str)})
    return ask


def _clean(said: str) -> str:
    return str(said or "").strip()


async def with_part_check(b: Mapping, conversation: Sequence[Any] = (), session_id: str = "") -> dict:
    """CHAT-llm11: the note with what the part check settled (part.part_check) and each part's treatment as the user's
    model sets it (part.each_part) - so a mixed model is said as the parts really are, never as the stage's one
    "meshed as". The note unchanged when neither is known. Never raises."""
    out = dict(b)
    try:
        each = await asyncio.to_thread(parts_as_set, str(session_id)) if session_id else None
        check_ = part_check_of(conversation, each)
        if not each and not check_:
            return out
        part = dict(out.get("part") or {})
        if check_:
            part["part_check"] = check_
        if each:
            part["each_part"] = each
        out["part"] = part
    except Exception as exc:  # noqa: BLE001 - the note as it was
        logger.info("chat reply: no part check in the note (%s)", type(exc).__name__)
    return out


def part_names(session_id: str) -> dict[str, str]:
    """CHAT-llm12: each body's id and the name the user sees for it ({"Part_6": "Block"}); only real names (never an id
    for itself). {} when there are none. Never raises."""
    try:
        from meshpipeline.application import model_spec as SPEC
        facts = SPEC._facts(str(session_id)) or {}
        out = {}
        for b in facts.get("bodies") or ():
            if not isinstance(b, Mapping):
                continue
            bid, name = str(b.get("id") or ""), " ".join(str(b.get("name") or "").split())
            if bid and name and not _PART_ID.fullmatch(name) and name.casefold() != bid.casefold():
                out[bid] = name
        return out
    except Exception as exc:  # noqa: BLE001 - the note as it is
        logger.info("chat reply: no part names (%s)", type(exc).__name__)
        return {}


#: CHAT-llm12: the hard cap on the look at the part's pictures taken for a turn about the part
SEEN_CAP_S = 25.0
SEEN_PENDING = ("the app could not look at the part's pictures in time for this turn - what it looks like is not "
                "known from the numbers alone")
SEEN_WITH_TURN = "the part's renders come with this turn: what it looks like is in them"


def _has_pictures(session_id: str) -> bool:
    try:
        from meshpipeline.application import part_seen as PS
        from meshpipeline.application.geometry_check import read_check
        return bool(PS.pick_views((read_check(str(session_id)) or {}).get("snapshots")))
    except Exception:  # noqa: BLE001 - not known: no look
        return False


def _look_now(session_id: str, owner_id: str) -> dict | None:
    try:
        from meshpipeline.application import part_seen as PS
        return PS.for_chat(PS.look_now(session_id, owner_id, timeout_s=SEEN_CAP_S))
    except Exception:  # noqa: BLE001 - no look
        return None


async def with_part_seen(b: Mapping, conversation: Sequence[Any], session_id: str, *, owner_id: str = "",
                         cap_s: float | None = None) -> dict:
    """CHAT-llm12: A TURN ABOUT THE PART HAS ITS LOOK. Asked 25 s after the upload, "what can you tell me about this
    part?" was answered "I don't yet have a confirmed read of its shape" (dev, 11 Dec): the scout's look comes only
    after the part is fully measured, and the chat's route takes no pictures. When the turn is about the part, the part
    has pictures and no look is stored: with a chat that sees pictures its renders go with the turn (`part_views`);
    otherwise the look is taken now, on the pictures as they stand (application/part_seen.look_now - one vision call,
    capped at SEEN_CAP_S; the scout's later look then finds it stored). Only a look that fails is said as not known.
    Never raises."""
    out = dict(b)
    try:
        part = dict(out.get("part") or {})
        words = str((out.get("their_message") or {}).get("words") or "")
        if part.get("seen") or not session_id or not wants_views(words, conversation):
            return out
        if not await asyncio.to_thread(_has_pictures, session_id):
            return out
        seen = await asyncio.to_thread(part_seen_of, session_id)
        if not seen and chat_sees_pictures():
            part["seen_with_this_turn"] = SEEN_WITH_TURN
        elif not seen:
            try:
                seen = await asyncio.wait_for(asyncio.to_thread(_look_now, session_id, owner_id),
                                              timeout=SEEN_CAP_S if cap_s is None else cap_s)
            except Exception as exc:  # noqa: BLE001 - past the cap: not known this turn
                logger.info("chat reply: the look at the part did not finish in time (%s) - session=%s",
                            type(exc).__name__, session_id)
                seen = None
            if not seen:
                part["seen_pending"] = SEEN_PENDING
        if seen:
            part["seen"] = seen
        out["part"] = part
    except Exception as exc:  # noqa: BLE001 - the note as it was
        logger.info("chat reply: the part's look was not taken (%s)", type(exc).__name__)
    return out


async def write(b: Mapping, *, conversation: Sequence[Any] = (), fallback: str, where: str = "chat",
                session_id: str = "", user_id: str = "", ask_fn: Callable | None = None,
                extra_check: Callable[[str], str] | None = None, timeout_s: float = TIMEOUT_S,
                retry_timeout_s: float = RETRY_TIMEOUT_S,
                lookup: Callable[[Mapping], Any] | None = None) -> dict[str, str]:
    """The reply to one turn: {"text", "source" (model | model_retry | fallback), "why" (a miss still standing, or
    the failure), "raw"}. The model writes it as it likes; `check` (and `extra_check`, a caller's own truth check)
    may name a false claim about what the app did, which is sent back ONCE for the model to correct - its corrected
    reply is said as written, and a miss still in it is logged and counted, not replaced. `fallback` is said only
    when the model call itself fails or times out. Logged and counted under `where`. Never raises. `lookup` (async
    args -> dict): the model may call look_up_mesh this turn, answered by it (CHAT-llm13)."""
    # the tool loop rides the live model call; a caller or a test that replaced the words-only call keeps it
    ask = ask_fn or (asker_with_lookup(lookup) if lookup is not None and _ask is _ask_model else _ask)
    b = one_story(await with_part_check(b, conversation, session_id))
    b = {**b, "about_this_app": await asyncio.to_thread(about_this_app, str(session_id or ""))}
    if session_id:
        b = with_part_names(b, await asyncio.to_thread(part_names, str(session_id)))
        b = await with_part_seen(b, conversation, str(session_id), owner_id=str(user_id or ""))
    views: list[str] = []
    if session_id:
        # CHAT-llm9: the part's renders, on the turns they help and when the chat route sees pictures
        words = str((b.get("their_message") or {}).get("words") or "")
        views = await asyncio.to_thread(part_views, str(session_id), words, conversation)
    msgs = messages_for(b, conversation, views)
    raw, why = "", ""

    def _miss(text: str) -> str:
        got = check(text, b, conversation=conversation)
        if not got and extra_check is not None:
            try:
                got = extra_check(text) or ""
            except Exception as exc:  # noqa: BLE001 - a broken extra check refuses nothing
                logger.info("chat reply: extra check failed (%s)", type(exc).__name__)
        return got

    for attempt, cap in ((1, timeout_s), (2, retry_timeout_s)):
        try:
            raw = _clean(await asyncio.wait_for(ask(msgs, job_id=f"chat-reply-{session_id}", user_id=user_id),
                                                timeout=cap))
        except Exception as exc:  # noqa: BLE001 - the model call failed or ran out of time: the plain sentence
            why = f"no answer ({type(exc).__name__})"
            break
        miss = _miss(raw)
        if not raw:
            why = miss
            continue
        if attempt == 2 and leaks(raw):
            why = miss
            break                                 # the internal record is never said: the plain sentence instead
        if not miss or attempt == 2:
            if miss:
                _count(where, SOURCE_MISSED)
                logger.warning("chat reply: the corrected reply still claims something not done (%s, %s): %s - said "
                               "as written - session=%s", RULE, where, miss, session_id)
            source = SOURCE_MODEL if attempt == 1 else SOURCE_RETRY
            _count(where, source)
            logger.info("chat reply: written by the model (%s, %s, try %d) - session=%s", RULE, where, attempt,
                        session_id)
            return {"text": raw, "source": source, "why": miss, "raw": raw}
        why = miss
        logger.info("chat reply: the model's reply claims something not done (%s, %s): %s - asked once to correct "
                    "it - session=%s", RULE, where, why, session_id)
        msgs = [*msgs, {"role": "assistant", "content": raw},
                {"role": "user", "content": f"One thing in that reply isn't true: {why}. Please write your reply "
                                            "again with that corrected."}]
    _count(where, SOURCE_FALLBACK)
    logger.warning("chat reply: FALLBACK TEXT USED (%s, %s): %s - session=%s", RULE, where, why, session_id)
    said = str(fallback or "")
    return {"text": without_internal(said) if leaks(said) else said, "source": SOURCE_FALLBACK, "why": why, "raw": raw}


# #
# the plan step's next step, and the intake loop's block
# #

PLAN_NEXT = ("add any mesh requirement in the chat (a size, a finer spot, a count), click faces on the part and say "
             "what they need, or press Proceed on the card to start the mesh")
RUNNING_NEXT = ("watch the run in the box above; once it finishes they can ask about the result or ask for a change "
                "on it")
AFTER_RUN_NEXT = "look at the result, ask about it, or ask for a change on the finished mesh"


BEFORE_ROUTE_NEXT = ("say what the mesh is for in their own words (a flow through or around the part, or its "
                     "strength, stress or vibration), or click faces on the part and say what they need")


def intake_next_step_block(state: Mapping, part: Mapping | None = None) -> str:
    """CHAT-llm3: what the intake loop is told about where things stand - context, not steering (Areen, 11 Dec): the
    part's measured facts and, with the plan standing or before any route, what is on screen and what the user can
    do. The app adds nothing after the model's answer. `part`: part_facts."""
    from meshpipeline.agents.intake import approval as ap
    if ap.is_live((state.get("intake_gate") or {}).get("approval")):
        return (_part_block(part) + "\n\n## WHERE THINGS STAND: the mesh plan is on the card on screen, and it stays "
                f"as it is unless a tool you call changes it. The user can {PLAN_NEXT}. The app adds nothing after "
                "your reply.\n")
    try:
        from meshpipeline.application import purpose_map as pm
        settled = pm.reading_for(list(state.get("messages") or [])).settled
    except Exception:  # noqa: BLE001 - no reading: the part alone
        return _part_block(part)
    if settled:
        return _part_block(part)
    return (_part_block(part) + "\n\n## WHERE THINGS STAND: the part is on screen; no analysis is chosen yet and "
            "nothing is meshed. The app asks what the mesh is for only when they ask to start; until then they can "
            f"{BEFORE_ROUTE_NEXT}, whenever they like. The app adds nothing after your reply.\n")


#: CHAT-llm1: said when the model cannot reply to small talk or an off-topic message at the plan step
CHAT_FALLBACK = ("This chat covers this part's mesh only. Proceed on the card starts the mesh; requirements and "
                 "questions about the plan are read here.")
#: said to a message while a run is going, when the model cannot write the reply (no ids: CHAT-llm5)
RUNNING_FALLBACK = ("The mesh is still being made, so nothing can change in this run now. Watch it in the box above; "
                    "the result shows there when it finishes.")


def card_session_of(state: Mapping) -> Any:
    """CHAT-N11: the session as the card's builder reads it, from an intake turn's state. Pure."""
    from types import SimpleNamespace
    return SimpleNamespace(
        id=str(state.get("session_id") or ""), request_txt=state.get("request_txt"), purpose=state.get("purpose"),
        mesh_engine=state.get("engine") or state.get("mesh_engine"), input_kind=state.get("input_kind"),
        dimensionality=state.get("dimensionality"), domain=state.get("domain"), engine_params=state.get("engine_params"),
        intake_gate=state.get("intake_gate"), intake_patches=state.get("intake_patches"),
        messages=list(state.get("messages") or []), user_notes=list(state.get("user_notes") or []), job_id=None,
        intake_submitted=bool(state.get("request_txt")))


async def plan_lead(conversation: Sequence[Any], *, session_id: str = "", user_id: str = "",
                    ask_fn: Callable | None = None, notes: Sequence[Any] = ()) -> str:
    """CHAT-llm6: the model's own words on the plan just made for an FEA part, given the plan's numbers and the part's
    facts - said before the plan's line. "" when the plan's numbers are not known yet or the model cannot write it
    (the line alone stands, as before). Never raises."""
    try:
        from meshpipeline.application import fea_check
        plan = plan_numbers(await asyncio.to_thread(fea_check.planned_sizes, str(session_id)))
        if not plan or plan.get("not_known_yet"):
            return ""
        # CHAT-llm13: the plan as the card names it when the user's model makes bricks (or shells and solids)
        made = SimpleNamespace(id=str(session_id), messages=list(conversation or ()), user_notes=list(notes or ()),
                               request_txt="")
        plan = with_model_engine(plan, await asyncio.to_thread(model_plan, made))
        from meshpipeline.application import mesh_lookup
        if notes and await asyncio.to_thread(mesh_lookup.notes_state, str(session_id), made) not in (
                mesh_lookup.NOTES_NONE, mesh_lookup.NOTES_CURRENT, mesh_lookup.NOTES_NOT_COSTED):
            # CHAT-N8: what they typed is not in these numbers yet (it is being read and costed now): the plan's
            # figures are not said as the plan - the model says the sizes are being worked out with their words
            plan = {**{k: plan[k] for k in ("engine", "element") if plan.get(k)},
                    "sizes_with_their_notes": mesh_lookup.PLAN_PENDING}
        part = await asyncio.to_thread(part_facts, str(session_id))
        msgs = [m for m in conversation or () if isinstance(m, Mapping)]
        words = next((str(m.get("content") or "") for m in reversed(msgs) if m.get("role") == "user"), "")
        b = brief(words=words, stage="the mesh plan was just made and is on the card",
                  did=[item("made the mesh plan shown on the card", SET)], part=part, plan=plan,
                  facts={"what_this_message_is": "the words that go with the plan the app just made; the app's own "
                                                 "line follows them on screen: \"" + _proceed_ask() + "\""})
        got = await write(b, conversation=[*msgs, {"role": "user", "content": words}], fallback="",
                          where="plan_lead", session_id=session_id, user_id=user_id, ask_fn=ask_fn)
        return got["text"] if got["source"] != SOURCE_FALLBACK else ""
    except Exception as exc:  # noqa: BLE001 - the line alone stands
        logger.info("chat reply: no plan lead (%s) - session=%s", type(exc).__name__, session_id)
        return ""


def _proceed_ask() -> str:
    """The plan step's own line (approval.PROCEED_ASK), quoted to the writer as what follows its words."""
    from meshpipeline.agents.intake.approval import PROCEED_ASK
    return PROCEED_ASK


REVISION_STAGE = ("a finished mesh was delivered; their newest message asks for a change to it, and the app has just "
                  "made a new mesh plan with it for another run - on the card; nothing is meshed again until they "
                  "press Proceed on the card")
REVISION_NEW_PLAN = "a new mesh plan for another run, with their newest words"


async def revision_reply(conversation: Sequence[Any], session: Any, *, job_id: str = "", user_id: str = "",
                         ask_fn: Callable | None = None) -> str:
    """CHAT-llm12: THE REPLY TO A CHANGE ASKED AFTER DELIVERY. "make it finer around the bolt holes, about half the size
    there" was answered by the app's line alone ("Changed from the last run: the written requirements."). The reply is
    the model's: what will change and where, from what - given the delivered mesh as it measured (run_context), the
    card's rows for this message (the card read for it, shared with the console's poll) and the new plan's numbers.
    "" when the model cannot write it (the app's line stands). Never raises."""
    try:
        sid = str(getattr(session, "id", "") or "")
        msgs = [m for m in conversation or () if isinstance(m, Mapping)]
        words = next((str(m.get("content") or "") for m in reversed(msgs) if m.get("role") == "user"), "")
        if not sid or not words.strip():
            return ""
        card = await card_now(session)
        did = did_from_card(rows_of_card(card), words) if card.get("status") == "ready" else []
        if card.get("status") == CARD_STALE:
            did = [item(words, WAITING, why=CARD_READING)]
        did = [item(REVISION_NEW_PLAN, SET, how="the plan card shows it"), *did]
        from meshpipeline.application import fea_check, run_context
        delivered = await run_context.for_chat(str(job_id), sid) if job_id else {}
        plan = with_model_engine(plan_numbers(await asyncio.to_thread(fea_check.planned_sizes, sid)),
                                 await asyncio.to_thread(model_plan, session))
        part = await asyncio.to_thread(part_facts, sid)
        b = brief(words=words, stage=REVISION_STAGE, did=did, part=part, plan=plan,
                  facts={**({"the_delivered_mesh": delivered} if delivered else {}),
                         "what_this_message_is": "the reply to their change; the app's own line follows it on "
                                                 "screen: \"" + _proceed_ask() + "\""})
        got = await write(b, conversation=msgs, fallback="", where="revision", session_id=sid, user_id=user_id,
                          ask_fn=ask_fn)
        return got["text"] if got["source"] != SOURCE_FALLBACK else ""
    except Exception as exc:  # noqa: BLE001 - the app's line stands
        logger.info("chat reply: no revision reply (%s)", type(exc).__name__)
        return ""


async def while_checking(conversation: Sequence[Any], text: str, *, fallback: str, session_id: str = "",
                         user_id: str = "", ask_fn: Callable | None = None) -> str:
    """CHAT-llm5: the reply to words sent while the part check is being drawn - what they said answered first, then
    what is happening and what to do, kept as the part check's own step (it starts with the drawing mark, which the
    console holds the chat box on). `fallback`: the hold's own line. Never raises."""
    from meshpipeline.application.geometry_hold import DRAWING_MARK
    plain = str(fallback or "")
    said = plain[len(DRAWING_MARK):].strip() if plain.startswith(DRAWING_MARK) else plain
    try:
        part = await asyncio.to_thread(part_facts, str(session_id)) if session_id else {}
        # CHAT-N11: no engine is chosen while the part is drawn - said so, never a mesher guessed from the file
        facts = {"the_plan_card_on_screen": {"rule": RULE_CARD_SAID, "engine": ENGINE_NOT_CHOSEN},
                 "the_part_check": {"rule": RULE_CARD_SAID, "state": CHECK_DRAWN}}
        b = brief(words=text, stage="the part check is being drawn on screen; nothing is meshed yet",
                  did=[item(text, NOTHING, why="the part is still being checked; it goes on by itself once the "
                                               "check is done - there is nothing for the user to press or confirm")],
                  part=part, facts=facts, next_step=said, plain=said)
        got = await write(b, conversation=conversation, fallback="", where="checking", session_id=session_id,
                          user_id=user_id, ask_fn=ask_fn)
        if got["text"] and got["source"] != SOURCE_FALLBACK:
            return f"{DRAWING_MARK} {got['text']}"
    except Exception as exc:  # noqa: BLE001 - the hold's own line stands
        logger.info("chat reply: the part-check reply fell back (%s) - session=%s", type(exc).__name__, session_id)
    return plain


#: CHAT-N11: the stage of a message sent while the part was drawn, answered once the check had moved on meanwhile
MOVED_ON_STAGE = ("their message was sent while the part check was still being drawn; the check has finished since "
                  "(the_part_check says where it stands now) - answer it as things stand now")


def check_moved_on(session_id: str) -> bool:
    """CHAT-N11: whether the part check is no longer being drawn (done, or confirmed) - a reply written meanwhile on
    "being drawn" is not true any more. Never raises."""
    try:
        from meshpipeline.application import geometry_hold as gh
        return gh.hold_applies(str(session_id)) not in ("wait", "queue")
    except Exception:  # noqa: BLE001 - as written
        return False


#: the reply to words sent while only the file's unit holds the part check up
UNIT_STAGE = ("the part is measured; nothing is being drawn or worked out now. The app is waiting for one thing from the "
              "user: what unit the file's numbers are in")


async def unit_holds(conversation: Sequence[Any], text: str, *, question: str, session_id: str = "", user_id: str = "",
                     ask_fn: Callable | None = None) -> str:
    """Words that are no unit while the unit is all that is missing: answered by the writer, always ending on the unit
    question itself. Never raises."""
    try:
        part = await asyncio.to_thread(part_facts, str(session_id)) if session_id else {}
        b = brief(words=text, stage=UNIT_STAGE, part=part, did=[item(text, NOTHING, why="no unit was named")],
                  facts={"the_app_asks_after_your_reply": question})
        got = await write(b, conversation=conversation, fallback="", where="unit_holds", session_id=session_id,
                          user_id=user_id, ask_fn=ask_fn)
        if got["text"] and got["source"] != SOURCE_FALLBACK:
            return f"{got['text']}\n\n{question}"
    except Exception as exc:  # noqa: BLE001 - the question alone
        logger.info("chat reply: the unit reply fell back (%s) - session=%s", type(exc).__name__, session_id)
    return question


def run_facts(job: Any, *, now: Any = None) -> dict:
    """The run's real state for a reply (the job's own row): waiting to start or being made, and for how many minutes.
    {} when there is no row. Pure; never raises."""
    if job is None:
        return {}
    from datetime import UTC, datetime
    raw = getattr(job, "status", None)
    status = str(getattr(raw, "value", raw) or "")
    started = getattr(job, "started_at", None)
    out: dict[str, Any] = {"state": "being made" if started is not None and status == "running" else "waiting to start"}
    try:
        since = started or getattr(job, "created_at", None)
        if since is not None:
            mins = ((now or datetime.now(UTC)) - since).total_seconds() / 60.0
            out["minutes_so_far"] = max(0, int(round(mins)))
    except Exception:  # noqa: BLE001 - no clock: the state alone
        pass
    if int(getattr(job, "current_attempt", 0) or 0) > 1:
        out["note"] = "this is a second try of the run (the first stopped early)"
    return out


async def while_running(conversation: Sequence[Any], text: str, *, fallback: str = "", session_id: str = "",
                        user_id: str = "", ask_fn: Callable | None = None, run: Mapping | None = None) -> str:
    """CHAT-llm5: the reply to a message sent while the run is going - what they said answered first, then where the
    run really is (`run`: run_facts), that nothing in this run can change now and what they can do. `fallback`: the
    authority's own line. Never raises."""
    plain = fallback or RUNNING_FALLBACK
    try:
        b = brief(words=text, stage="the mesh is being made now",
                  did=[item(text, NOTHING, why="the run is already going; nothing in it can change now")],
                  facts={"the_run": dict(run)} if run else None, next_step=RUNNING_NEXT, plain=RUNNING_FALLBACK)
        got = await write(b, conversation=conversation, fallback=plain, where="running", session_id=session_id,
                          user_id=user_id, ask_fn=ask_fn)
        return got["text"]
    except Exception as exc:  # noqa: BLE001 - the plain line stands
        logger.info("chat reply: the running reply fell back (%s) - session=%s", type(exc).__name__, session_id)
        return plain


__all__ = ["AFTER_RUN_NEXT", "while_running", "CHAT_FALLBACK", "KEPT", "MODEL_NAME", "NOTHING", "NOT_PLACED",
           "NOT_POSSIBLE", "PLAN_NEXT", "SYSTEM_PROMPT", "RULE", "RUNNING_FALLBACK", "RUNNING_NEXT",
           "SET", "SOURCE_FALLBACK", "SOURCE_MISSED", "SOURCE_MODEL", "SOURCE_RETRY", "STATS", "STATUSES", "WAITING", "brief",
           "card_rows", "check", "compose_system", "did_from_plan_facts", "downgrade_by_card", "intake_next_step_block",
           "item", "messages_for", "part_facts", "plan_numbers", "write"]
