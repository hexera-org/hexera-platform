# Responsibility: OPUS'S VERSION, FAMILY AND GCI TOOLS (workspace package 06, spec F11, F15, 6.6, 6.7): the version card,
#   the mesh-family card and the fixes inside a running family, the GCI from the user's own solver numbers, and the hook
#   that saves a family's set when it ends (a study's winner is offered by Opus itself, with propose_version).
# Owns: the tool specs and handlers propose_version, propose_family, fix_family, compute_gci; the study_ended hook; the
#   lead's prompt text about versions and families.
# Boundaries: Opus chooses every name, number, note, bundle, ratio and what stays fixed; these handlers check and carry
#   out through application/version_service.py and application/gci.py. No tool here saves a version or starts a family:
#   only the card's Proceed does (application/card_press.py). A handler reads only session.session_id and session.role.
# Collaborates with: engineer/ws_registry.py (tool, prompt, hook, emit_card), application/study_lead.py (the wake after
#   a family's round), application/card_rule.py, engineer/tools.py (_tool).
from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from meshpipeline.application import card_builds as BUILDS
from meshpipeline.application import gci as G
from meshpipeline.application import version_service as VS
from meshpipeline.engineer import tools as TL
from meshpipeline.engineer import ws_registry as R
from meshpipeline.engineer.tools import _tool
from meshpipeline.engineer.ws_tools import _commands as CMD

logger = logging.getLogger(__name__)

_NUMS = {"type": "array", "items": {"type": "number"}}
PROPOSE_VERSION = _tool(
    "propose_version",
    "Offer to save a build as a version (a tagged mesh to hand off). It becomes the part's one "
    "card; call it again to change it. Only its Proceed button saves the version; no words do, and you have no tool that "
    "does. You choose: the name (the part's or the user's word for it, e.g. "
    "'Wing'), the number (a minor step such as 1.1 -> 1.2 for a settings change, a major step such as 1.2 -> 2.0 for "
    "a new CAD revision; the user can say otherwise), a one-line note of what changed and why, the bundle and the key "
    "numbers. The card's rows come from the record.",
    {"name": {"type": "string"},
     "build": {"type": "integer", "description": "the build number, e.g. 14"},
     "number": {"type": "string", "description": "major.minor, e.g. '1.2'"},
     "note": {"type": "string"},
     "bundle": {"type": "array", "items": {"type": "string"},
                "description": "what goes in: output labels from look_build's outputs, or kinds (mesh, bundle, "
                               "report, settings, pictures), or 'all'"},
     "key_numbers": {"type": "array", "items": {"type": "string"},
                     "description": "fact keys whose measured values the card shows, e.g. ['cells', 'worst_shape']"}},
    ["name", "build", "number", "bundle"],
    {"name": "Wing", "build": 14, "number": "1.2", "note": "finer at the trailing edge", "bundle": ["all"],
     "key_numbers": ["cells", "worst_shape"]})

PROPOSE_FAMILY = _tool(
    "propose_family",
    "Put a mesh family on the card, for a mesh-independence check: coarse, medium and fine meshes (3 unless the user "
    "asks for another number: more are added with extend_family) with one refinement ratio per direction (1.3 or "
    "more: about 2.2 x the cells per step in 3D). " + VS.FAIR_SET_FACTS + " PLAN IT RIGHT THE FIRST TIME: "
    "the sizes step by the ratio you give, and nothing is meshed before Proceed, so on a fresh part the counts are "
    "known after the builds. The step measured from them is often a little under the ratio of the sizes (lab parts "
    "with sizes 1.3 apart measured 1.17 to 1.29). A later round sizes a level from the real counts. ON A FRESH PART "
    "call it straight away, from your own plan: commands are the medium mesh's (its sizes, layers, engine) and cells "
    "is about how many cells it will have. No mesh is needed first. Code scales every size for the other two, and all three "
    "build at the same time. When a delivered build of this part should be one of the three, give it as base_build: it "
    "is used as it is and only the other two are built. It becomes the part's one card; call it again to change it. "
    "Only its Proceed button starts it; no words do. You choose the ratio and what stays fixed (for CFD usually the "
    "first-layer height, so the y+ estimate does not move). EVERY LEVEL IS LOOKED AT AND FIXED: each level's worker "
    "fixes its bad spots with commands every level can take, and the same fix then goes on every level, so the levels "
    "stay comparable. Untouched, build-once levels (bad spots left as they are) ONLY when the user's own words ask for "
    "that: give those words as as_set_said, and say plainly that the bad spots stay. One press covers the three "
    "meshes and up to 3 rebuilds, " + VS.REBUILDS_ONLY + " (a level's fix not on the others, a step under 1.3, a "
    "failed mesh): your message says that in words. When the builds are done you are woken with the real counts, "
    "each level's bad spots and its fix.",
    {"base_build": {"type": "integer", "description": "only when a delivered build is to be one of the three"},
     "ratio": {"type": "number", "description": "refinement ratio per direction, e.g. 1.3"},
     "commands": {"type": "array", "items": TL.COMMAND,
                  "description": "the full commands of the base_as member, each flat with op a plain string: on a "
                                 "fresh part your plan's own, with its size; with base_build, that build's settings "
                                 "as look_record lists them (look_plan: the commands set now), copied as they are"},
     "cells": {"type": "integer", "description": "about how many cells the base_as member will have (on a fresh "
                                                 "part; with base_build its real count is used)"},
     "keep": {"type": "array", "items": {"type": "string"},
              "description": "what stays fixed, as fact keys (e.g. 'first_layer_mm') or short words"},
     "count": {"type": "integer", "enum": [3], "description": "3 (coarse, medium, fine); a 4th or more is added "
                                                              "with extend_family"},
     "base_as": {"type": "string", "enum": list(VS.ROLES),
                 "description": "which member the commands (or the base build) are (default medium)"},
     "name": {"type": "string", "description": "the part's name for the set, e.g. 'Wing'"},
     "as_set_said": {"type": "string", "description": "ONLY when the user asked for untouched, build-once meshes: "
                     "their own words from this message. Left out, every level is looked at and fixed"}},
    ["ratio", "commands"],
    {"ratio": 1.3, "commands": [{"op": "size", "where": ["all"], "size_mm": 2.5},
                                {"op": "size", "where": ["F12"], "size_mm": 0.8}, {"op": "growth", "rate": 1.3}],
     "cells": 200000, "base_as": "medium", "name": "Bracket"})

FIX_FAMILY = _tool(
    "fix_family",
    "Put a running family right when a mesh breaks the fair-set rules: give a level the family's shared fix (the "
    "levels were fixed differently), a step under 1.3, or a mesh that did not build - or even out steps when the user "
    "asked for equal ones. The named meshes are built again, each with the shared fix (every setting any level's fix "
    "added) and its size scaled from its own real count. " + VS.IN_PLACE_FACT + " " + VS.FAIR_SET_FACTS + " It is inside what the user "
    "approved (the builds the card said), so it needs no new card. Never ask the user to start over.",
    {"study": {"type": "string", "description": "the family's study id; left out, this part's open family"},
     "roles": {"type": "array", "items": {"type": "string", "enum": list(VS.ROLES)}, "description": "the levels built again"},
     "in_place": {"type": "array", "description": "the levels whose finished mesh is changed where it stands, one build each",
                  "items": {"type": "object", "required": ["role", "what"], "properties": {
                      "role": {"type": "string", "enum": list(VS.ROLES)},
                      "what": {"type": "string", "description": "what is to be put right on this level's mesh, and where"}}}},
     "fix": {"type": "array", "items": TL.COMMAND,
             "description": "your own commands for bad spots no level's fix cleared, written in the medium mesh's "
                            "sizes: they join the shared fix and every level gets them scaled"},
     "remove": {"type": "array", "items": {"type": "object", "required": ["op"], "properties": {
                    "op": {"type": "string", "enum": list(TL.COMMAND_OPS), "description": "a plain string"},
                    "where": TL.COMMAND["properties"]["where"]}},
                "description": "settings to take out of the shared fix, each named as the shared fix lists it: its op "
                               "and places (e.g. {\"op\": \"size\", \"where\": [\"F3\"]}); every rebuilt level "
                               "drops it and no level's fix brings it back. Name the levels to rebuild in roles"},
     "why": {"type": "string", "description": "one line the user reads on the round: which fair-set rule the mesh "
                                               "broke (or that the user asked for equal steps)"}},
    ["why"],
    {"roles": ["coarse", "fine"], "fix": [{"op": "size", "where": ["E7"], "size_mm": 0.4}],
     "why": "the medium level's fix at E7 goes on the other two"})

EXTEND_FAMILY = _tool(
    "extend_family",
    "Add a mesh to a mesh family this part already has, finished or still building, when the user asks for one more "
    "(\"add a finer one at 1.8 mm\"). It puts up ONE card that adds to the SAME family: its study, its next round, "
    "its budget raised by the meshes added, saved in its set with the others. Never propose_study or propose_family "
    "for it. Give each new mesh its size_mm when the user gave one (their number as it is), else its scale (every "
    "size of the family's base mesh x scale; the fine mesh's scale / the ratio is one step finer). It becomes the "
    "part's one card; only its Proceed button starts it. When it is built you are woken with the real counts.",
    {"study": {"type": "string", "description": "the family's study id; left out, this part's newest family"},
     "members": {"type": "array", "items": {"type": "object", "properties": {
         "size_mm": {"type": "number", "description": "the size the user asked for, in mm"},
         "scale": {"type": "number", "description": "every size of the base mesh x this, when no size was given"},
         "role": {"type": "string", "description": "its short name on the card, e.g. 'extra fine'"}}},
         "description": "one per mesh to add: size_mm or scale"}},
    ["members"], {"members": [{"size_mm": 1.8, "role": "extra fine"}]})

COMPUTE_GCI = _tool(
    "compute_gci",
    "Grid convergence index (Celik et al. 2008) from the user's OWN solver numbers, one per mesh of a family (e.g. "
    "lift 812, 826, 831). Gives the observed order, the extrapolated value and the GCI of the fine and medium meshes. "
    "Hexera never makes the solver numbers. Give h (each mesh's cell size, from the family table) or the cell counts.",
    {"values": {**_NUMS, "description": "the user's solver results, one per mesh"},
     "h": {**_NUMS, "description": "each mesh's cell size, in the order of values"},
     "cells": {**_NUMS, "description": "or each mesh's cell count, in the order of values"},
     "dims": {"type": "integer", "enum": [2, 3], "description": "3 for a volume mesh (default), 2 for a shell or 2D mesh"}},
    ["values"], {"values": [812, 826, 831], "cells": [210000, 460000, 1010000], "dims": 3})

R.prompt(
    "Versions. A version is a build saved under a name and number to hand off (its mesh files, report, settings and "
    "pictures, kept even when builds are cleaned up). Offer one with propose_version when the user asks to tag, save "
    "or hand off a mesh, and at the end of a study for its winner. It saves only when they press "
    "Proceed on its card. With no delivered mesh there is nothing to save: just say so. For a mesh-independence "
    "check, or when the user asks for coarse, medium and fine or several tries of one mesh, propose_family: ONE card "
    "for all of them, straight away, on a fresh part too. One more mesh in a family they already have (finished or building) is "
    "extend_family: it adds to that family, never a new study. A count on its card is worked out from a mesh already "
    "built, so say 'about'; on a fresh part the card has sizes and no counts, so name none: the cells are known after "
    "the builds. The finished card shows the real ones. Say the budget in words: the three meshes, each looked at and "
    "fixed, and the builds past them ('3 meshes, plus up to 3 rebuilds, only if a mesh breaks the fair-set rules'). " + VS.FAIR_SET_FACTS + " "
    "A family is 3 meshes unless the user asks for another number. Every level "
    "is looked at and its bad spots fixed, the same fix on every level; untouched levels only when the user's own "
    "words ask for that, and then say plainly the bad spots stay. When the round ends, if the levels were fixed "
    "differently or a step is under 1.3, say so and decide on fix_family (one line why). With no builds left, say plainly what stays "
    "(which level, where, how many) and what it would take ('one more build per level; say if you want it'); never "
    "promise to come back to it. If the user "
    "gives one solver result per family mesh, call compute_gci with them; never invent a solver number.",
    roles=("lead",))


def _refused(text: str) -> dict:
    return {"error": text}


def _card_up(session_id: str, kind: str, ref: str, card: dict, form: dict | None = None) -> None:
    """This is what the part's one live card says now (`form`: the same as a form - application/card_form)."""
    from meshpipeline.application import card_rule as CR
    R.emit_card(session_id, card)
    CR.put_up(session_id, kind, ref, card["title"], rows=card.get("rows") or [], form=form)


_WAITS = "Nothing has started: only the Proceed button on the card starts it. Say so in one short line."


@R.tool(PROPOSE_VERSION, lists=("talk",), roles=("lead",))
async def propose_version(session: Any, args: dict) -> dict:
    try:
        got = await VS.propose(session.session_id, name=args.get("name") or "", build=int(args.get("build") or 0),
                               number=str(args.get("number") or ""), note=str(args.get("note") or ""),
                               bundle=args.get("bundle") or [], key_numbers=args.get("key_numbers") or [])
    except VS.VersionError as e:
        return _refused(str(e))
    _card_up(str(session.session_id), "version", got["proposal"], got["card"])
    return {"on_the_card": "the version", "proposal": got["proposal"], "warnings": got["warnings"], "next": _WAITS}


@R.tool(PROPOSE_FAMILY, lists=("talk",), roles=("lead",))
async def propose_family(session: Any, args: dict) -> dict:
    untouched = str(args.get("as_set_said") or "").strip()
    if untouched:
        from meshpipeline.engineer.ws_tools.study_lead import untouched_refused
        refused = untouched_refused(session, untouched)
        if refused:
            return _refused(refused)
    commands, bad = CMD.read(args.get("commands"), "commands")
    if bad:
        return _refused(bad)
    kept: dict[str, Any] = {}
    if not args.get("base_build"):               # (the other levels of a delivered build are that build's own settings)
        (commands,), kept = CMD.for_builds(session, [commands])
        if bad := CMD.flow_open(session, [commands]):
            return _refused(bad)
    try:
        got = await VS.propose_family(session.session_id, base_build=int(args.get("base_build") or 0) or None,
                                      ratio=float(args.get("ratio") or 0), commands=commands,
                                      keep=args.get("keep") or [], count=int(args.get("count") or 3),
                                      base_as=str(args.get("base_as") or "medium"), name=args.get("name"),
                                      cells=args.get("cells"), mode="as_set" if untouched else "fix",
                                      of=BUILDS.plan_of(session))
    except (VS.VersionError, ValueError, TypeError) as e:
        return _refused(str(e))
    from meshpipeline.application import study_lead as LEAD
    from meshpipeline.engineer.ws_tools import lead_promises as LP
    LEAD.adopt(str(session.session_id), got["study"], "family",
               **({"as_set_said": untouched} if untouched else {}))       # (its rounds wake this chat)
    _card_up(str(session.session_id), "family", got["study"], got["card"], form=got.get("form"))
    LP.must_say(session, got["budget_words"], spare=got["spare"])
    return {"on_the_card": "the mesh family", "study": got["study"], "rows": got["card"]["rows"],
            "warnings": got["warnings"], "say": LEAD.say_words(got["mode"], got["budget_words"]), "next": _WAITS, **kept}


@R.tool(EXTEND_FAMILY, lists=("talk",), roles=("lead",))
async def extend_family(session: Any, args: dict) -> dict:
    from meshpipeline.application import study_lead as LEAD
    sid = str(session.session_id)
    study = str(args.get("study") or "") or await asyncio.to_thread(LEAD.latest_family, sid)
    if not study:
        return _refused("this part has no mesh family to add to: propose_family makes one")
    try:
        got = await VS.propose_extension(sid, study, members=args.get("members") or [])
    except (VS.VersionError, ValueError, TypeError) as e:
        return _refused(str(e))
    _card_up(sid, "family", got["study"], got["card"])
    return {"on_the_card": "the family with the mesh added", "study": got["study"], "rows": got["card"]["rows"],
            "warnings": got["warnings"], "next": _WAITS}


@R.tool(FIX_FAMILY, lists=("talk",), roles=("lead",))
async def fix_family(session: Any, args: dict) -> dict:
    from meshpipeline.application import study_lead as LEAD
    sid = str(session.session_id)
    fix, bad = CMD.read(args.get("fix"), "fix")
    if bad:
        return _refused(bad)
    try:
        study = await asyncio.to_thread(LEAD.current_study, sid, args.get("study") or None, kind="family")
        told: list[str] = []
        spots = {str(x.get("role") or ""): str(x.get("what") or "") for x in args.get("in_place") or [] if isinstance(x, dict)}
        briefs, roles = await VS.family_fix_briefs(sid, study["id"], args.get("roles") or [], fix,
                                                   notes=told, remove=args.get("remove") or [],
                                                   **({"in_place": spots} if spots else {}))
        got = await asyncio.to_thread(LEAD.start_round, session, study, briefs, str(args.get("why") or ""))
        await VS.family_fix_started(sid, study["id"], roles, got["builds"])
    except (VS.VersionError, LEAD.Refused) as e:
        return _refused(str(e))
    return {"building": dict(zip(roles, got["builds"], strict=False)), "budget": got["budget"],
            **({"shared_fix": " ".join(told)} if told else {}),
            "next": "you are woken when they are done. Say one short line, then stop."}


@R.tool(COMPUTE_GCI, lists=("talk", "look", "running"), roles=("lead",))
def compute_gci(session: Any, args: dict) -> dict:
    values = [float(v) for v in args.get("values") or []]
    dims = int(args.get("dims") or 3)
    try:
        if args.get("h"):
            h = [float(x) for x in args["h"]]
        elif args.get("cells"):
            h = G.relative_sizes([float(c) for c in args["cells"]], dims=dims)
        else:
            return _refused("give h (each mesh's cell size) or the cell counts, one per value")
        got = G.compute_gci(values, h)
    except (G.GciError, ValueError) as e:
        return _refused(str(e))
    return got.as_dict()


# ------------------------------------------------------------------------------------------------------------- hooks
_threads: set[threading.Thread] = set()


async def _logged(coro: Any, what: str) -> None:
    try:
        await coro
    except Exception:  # noqa: BLE001 - one bad hook never ends a turn, a study or a job
        logger.warning("versions: %s failed", what, exc_info=True)


def _run(coro: Any, what: str) -> threading.Thread | None:
    """Run the hook's work to its end: here when no loop is running; else on its own thread and loop, so a caller's
    loop that closes first (a task's asyncio.run) can never cancel a family's save half way. The study engine calls
    study_ended through the sync run_hooks, from either place."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(_logged(coro, what))
        return None
    def work() -> None:
        try:
            asyncio.run(_logged(coro, what))
        finally:
            _threads.discard(threading.current_thread())

    th = threading.Thread(target=work, name="versions-hook", daemon=False)
    _threads.add(th)
    th.start()
    return th


async def _study_ended(study_id: str) -> None:
    # (a family's table card only: a study's winner is Opus's to offer with propose_version, never a code-made card -
    # lead decision 4, application R6)
    for sid, card in await VS.study_ended(str(study_id)):
        R.emit_card(sid, card)


@R.hook("study_ended")
def on_study_ended(study_id: str) -> threading.Thread | None:
    """A family saves its set and shows its table."""
    return _run(_study_ended(study_id), f"the study_ended hook (study {study_id})")


__all__ = ["compute_gci", "extend_family", "fix_family", "on_study_ended", "propose_family", "propose_version"]
