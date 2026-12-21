# Responsibility: Build the plan the application submits itself - the submit_requirements arguments for an FEA part, a flow part or a repair-only part, from what the user confirmed and said - and run the turn that submits it.
# Owns: the case a plan is built from, its request, review brief and domain words, the conditions sentence kept in a redone summary, and ScriptedPlanTurn.
# Boundaries: pure over the conversation, except ScriptedPlanTurn, which only ever calls the intake executor's own tools (every gate - selection, admission token, validation, approval - still applies). It stores nothing.
# Collaborates with: agents/intake/flow.py (what the conversation says), agents/intake/agent.py (runs the turn), agents/intake/executor.py (its tools).
"""THE PLAN, BY THE APPLICATION. The questionnaire (agents/intake/flow) knows what was confirmed and answered; this module writes
the plan from it, in fixed words, and submits it through the executor's own tools."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from meshpipeline.agents.intake import flow
from meshpipeline.contracts import flow_conditions as _FC

_SIZE = re.compile(r"Part size: (\d+) x (\d+) x (\d+) mm")
_UNIT = re.compile(r"The file is in ([a-z]+)")
_BODIES = re.compile(r"(\d+) bodies\.")


def _declaration(messages) -> str:
    return flow.latest_declaration(messages)


def fea_part_words(messages) -> dict:
    """What the declaration says of the part: its name, size and unit, as written there."""
    from meshpipeline.application.geometry_confirmation import FEA_LEAD

    text = _declaration(messages)
    name = ""
    if FEA_LEAD in text:
        m = re.match(r"\s*\(([^()]*)\)", text.split(FEA_LEAD, 1)[1])
        name = m.group(1).strip() if m else ""
    else:
        m = flow.found(re.compile(r"the file is [^,(]*\(([^()]*)\), input_kind"), text)
        name = m.group(1).strip() if m else ""
    size = flow.found(_SIZE, text)
    unit = flow.found(_UNIT, text)
    bodies = flow.found(_BODIES, text)
    return {"name": name, "size": "x".join(size.groups()) if size else "",
            "unit": unit.group(1) if unit else "", "bodies": int(bodies.group(1)) if bodies else 1}


def _quotes(messages) -> list[str]:
    skip = flow.purpose_buttons() | flow.analysis_buttons() | flow.step_buttons() | {flow.stage_continue()}
    return [t for t in flow.user_texts(messages) if t not in skip and flow.found(flow.SPECIFIC_WORDS, t) is not None
            and not flow.found(flow.OK_WORDS, t)]


def _part_phrase(part: dict, default: str) -> tuple[str, str]:
    what = part["name"] or default
    size = f", {part['size'].replace('x', ' x ')} mm" if part["size"] else ""
    unit = f" (the file is in {part['unit']})" if part["unit"] else ""
    return what, f"{size}{unit}"


def fea_submission(messages, *, engine: str, engine_params: dict) -> dict:
    """The FEA plan's submit_requirements arguments, written by the application from the
    declaration and the analysis - the FEA path asks nothing else and invents nothing: no support,
    load or material is stated; every face is a named group for the user's solver. The user's own
    specific words are quoted, so they are kept as notes word for word."""
    from meshpipeline.application import purpose_map as pm
    from meshpipeline.application.shell_check import KEPT_SOLID_PLAN, declared_kept_solid, declared_shell, shell_summary

    part = fea_part_words(messages)
    analysis = flow.analysis_said(messages) or "static"
    label = pm.ANALYSIS_LABELS.get(analysis, "Static stress")
    soon = analysis not in pm.V1_ANALYSES
    what, where = _part_phrase(part, "the assembly" if part["bodies"] > 1 else "the part")
    # NOTE-spec7: a shell of a solid part says, in one sentence, that what cannot be a shell stays solid and is named
    kept = f" {KEPT_SOLID_PLAN}" if declared_kept_solid(messages) else ""
    mesh = (f"The mesh is {shell_summary(messages)}.{kept}" if declared_shell(messages) else
            "The mesh is a solid mesh of second-order 10-node elements (element_order 2) with every face kept as "
            "a named group.")
    analysis_words = (f"{label} analysis (coming soon - meshed as for static stress)" if soon
                      else f"{label.lower()} analysis")
    request = (f"Structural FEA of {what}{where}, confirmed by the user on the FEA stage. "
               f"The user will run a {analysis_words}. {mesh} "
               "No supports, loads or materials were stated in the chat: the user sets them in their own "
               "solver on the named faces. The user's own words are kept as notes, word for word.")
    review = ("The part is meshed whole, with no region missing. Every face of the part is present as a "
              "named group. Elements are well shaped, with no inverted or degenerate elements. Thin walls "
              "and small features are kept.")
    domain = " ".join(f"{part['name'] or ('assembly' if part['bodies'] > 1 else 'part')} {label} FEA".split()[:8])
    out = {"domain": domain[:80], "request_txt": request, "review_brief_txt": review, "patches": [],
           "dimensionality": "3D", "purpose": _display("PURPOSE", "structural"),
           "input_kind": _display("INPUT_KIND", "solid-body"),
           "mesh_engine": engine, "engine_source": "suggested_confirmed", "engine_params": dict(engine_params)}
    quotes = _quotes(messages)
    if quotes:
        out["user_note_quotes"] = quotes
    return out


#: THE REPAIR-ONLY CASE. The run meshes nothing (graph: a standalone repair ends at node_repair_deliver), but a plan
#: still crosses the same engine, admission and approval gates as every other. The solid-part shape is the one that
#: needs nothing a mesh asks for - no openings, patches, far field or flow conditions - so a part confirmed on the
#: flow stage is planned the same way, and the customer is asked none of it.
REPAIR_CASE = {"purpose": "structural", "input_kind": "solid-body", "patches": [], "extra": {},
               "repair_only": True}


def repair_submission(messages, *, engine: str, engine_params: dict) -> dict:
    """The repair-only plan's submit_requirements arguments, written by the application: repair the CAD, hand back a
    STEP and a repair report, mesh nothing. `repair_goal` carries the choice into the run (pipeline/repair_goal)."""
    part = fea_part_words(messages)
    what, where = _part_phrase(part, "the assembly" if part["bodies"] > 1 else "the part")
    request = (f"Repair the CAD of {what}{where} only, as the user chose on the geometry stage: check it for problems "
               "that stop it meshing, repair what can be repaired, and hand back the repaired STEP with a repair "
               "report. No mesh is made. The user's own words are kept as notes, word for word.")
    review = ("The repaired part is one valid solid per body, with no problem left that the repair could fix, and no "
              "change larger than the review threshold applied without the user's approval.")
    domain = " ".join(f"{part['name'] or 'part'} CAD repair".split()[:8])
    out = {"domain": domain[:80], "request_txt": request, "review_brief_txt": review, "patches": [],
           "dimensionality": "3D", "purpose": _display("PURPOSE", "structural"),
           "input_kind": _display("INPUT_KIND", "solid-body"), "repair_goal": "standalone",
           "mesh_engine": engine, "engine_source": "suggested_confirmed", "engine_params": dict(engine_params)}
    quotes = _quotes(messages)
    if quotes:
        out["user_note_quotes"] = quotes
    return out


_AXIS = re.compile(r"The fluid travels along ([+-][xyz])\.")
_REF = re.compile(r"Reference length: (\d+(?:\.\d+)?) mm")
_MARGINS = re.compile(r"Far-field margins in reference lengths: ([\d.]+) upstream, ([\d.]+) downstream, "
                      r"([\d.]+) to each side, ([\d.]+) above\.")
_KIND = re.compile(r"input_kind (body-surface|fluid-domain|solid-body); the fluid flows (through|around) it\.")


_OPENINGS = re.compile(r"Openings: ([^\n]*?)\.(?: |$)")
_OPENING_ROW = re.compile(r"^([^\s;(]+) \((inlet|outlet)\)")
_ACROSS = re.compile(r"(\d+(?:\.\d+)?) mm across")
_CENTRE_BODY = re.compile(r"round a (\d+(?:\.\d+)?) mm centre body")
_WIDE = re.compile(r", (\d+(?:\.\d+)?) x (\d+(?:\.\d+)?) mm")
_AT = re.compile(r"at \((-?\d+(?:\.\d+)?), (-?\d+(?:\.\d+)?), (-?\d+(?:\.\d+)?)\) mm")


def _with_declared_openings(patches: list[dict], declaration: str) -> list[dict]:
    """A plan REDONE for an internal flow (CFDREQ-37: conditions typed at the plan card) is built from the patches the
    first plan stored, which keep only each opening's name and role; its size and place are the stage's, written in
    the declaration ("inlet (inlet), 40 mm across at (0, 0, 0) mm"). Each inlet or outlet with neither is given them
    back from there, by name - so the redone plan binds the openings exactly as the first one did."""
    rows = flow.found(_OPENINGS, declaration)
    if not rows:
        return patches
    said: dict[str, dict] = {}
    for row in rows.group(1).split("; "):
        head = _OPENING_ROW.match(row.strip())
        if not head:
            continue
        got: dict = {}
        if (m := flow.found(_ACROSS, row)):
            got["diameter_mm"] = float(m.group(1))
            if (c := flow.found(_CENTRE_BODY, row)):
                got["inner_diameter_mm"] = float(c.group(1))
        elif (m := flow.found(_WIDE, row)):
            got.update(width_mm=float(m.group(1)), height_mm=float(m.group(2)))
        if (m := flow.found(_AT, row)):
            got["near_mm"] = [float(v) for v in m.groups()]
        said[head.group(1)] = got
    out = []
    for p in patches:
        known = any(p.get(k) for k in ("diameter_mm", "area_mm2", "width_mm", "near_mm"))
        extra = said.get(str(p.get("name"))) if p.get("type") in ("inlet", "outlet") and not known else None
        out.append({**p, **extra} if extra else p)
    return out


def cfd_case(messages, intake_patches) -> dict | None:
    """What the CFD plan is built from: the purpose, the kind, the patches and (external flow) the
    far field, all as the user confirmed them on the stage. None when the declaration does not carry
    what a plan needs (a flow direction left open, an internal flow with no opening) - the model then
    reads the conversation, as it always did."""
    text = _declaration(messages)
    kind = flow.found(_KIND, text)
    if not kind:
        return None
    if kind.group(2) == "through":
        patches = _with_declared_openings([dict(p) for p in intake_patches or () if isinstance(p, dict)], text)
        if not any(p.get("type") == "inlet" for p in patches) or not any(p.get("type") == "outlet" for p in patches):
            return None
        return {"purpose": "internal_cfd", "input_kind": kind.group(1), "patches": patches, "extra": {}}
    axis, ref, margins = flow.found(_AXIS, text), flow.found(_REF, text), flow.found(_MARGINS, text)
    if not axis:
        return None
    patches = [{"name": "wall", "type": "wall"}, {"name": "farfield", "type": "farfield"}]
    if "The part stands on the ground." in text:
        patches.insert(1, {"name": "ground", "type": "wall"})
    extra: dict = {"flow_axis": axis.group(1)}
    if ref and margins:
        extra.update(reference_length_m=float(ref.group(1)) / 1000.0, requested_extents=dict(zip(
            ("upstream", "downstream", "lateral", "vertical"), (float(v) for v in margins.groups()), strict=True)))
    return {"purpose": "external_cfd", "input_kind": kind.group(1), "patches": patches, "extra": extra}


def cfd_submission(messages, case: dict, *, engine: str, engine_params: dict) -> dict:
    """The CFD plan's submit_requirements arguments, written by the application from the stage's
    declaration and the conditions the user gave (or accepted). Nothing is invented: a value the
    user left to the proposal is said to be the proposal; their own words are kept as notes."""
    part = fea_part_words(messages)
    ext = case["purpose"] == "external_cfd"
    got = flow.flow_conditions(messages)
    what, where = _part_phrase(part, "the part")
    band = "y⁺ ≈ 1" if got["wall"] == "resolved" else "y⁺ 30–300"
    left = [w for w, said in (("the fluid", got["said_fluid"]), ("its speed", got["said_speed"]),
                              ("the wall treatment", got["said_wall"])) if not said]
    names = ", ".join(str(p.get("name")) for p in case["patches"])
    ports = ""
    if not ext:
        ports = " Openings: " + "; ".join(
            f"{p['name']} ({p['type']}" + (f", {float(p['diameter_mm']):.0f} mm across" if p.get("diameter_mm") else "")
            + ")" for p in case["patches"] if p.get("type") in ("inlet", "outlet")) + "."
    far = ""
    if ext:
        x = case["extra"]
        far = f" The flow travels along {x['flow_axis']}."
        if x.get("requested_extents"):
            e = x["requested_extents"]
            far += (f" Far-field margins in reference lengths of {x['reference_length_m']:g} m: {e['upstream']:g} upstream, "
                    f"{e['downstream']:g} downstream, {e['lateral']:g} to each side, {e['vertical']:g} above.")
    # CFDREQ-8: the conditions as ONE sentence the run reads back (contracts/flow.flow_conditions) - the first layer is
    # sized from them, or the sentence says why it keeps the mesher's own sizing
    said = _FC.sentence(got["fluid"], got["speed"], got["wall"], internal=not ext, patches=case["patches"],
                        wall_said=bool(got["said_wall"]))
    request = (f"{'External' if ext else 'Internal'} flow {'around' if ext else 'through'} {what}{where}, confirmed "
               f"by the user on the geometry stage. {said}{ports}{far} "
               + (f"{_FC.ACCEPTED_LEAD} {', '.join(left)}. " if left else "")
               + "The user's own words are kept as notes, word for word.")
    review = (f"The fluid region is meshed whole. Every boundary patch is present: {names}. Near-wall prism "
              f"layers cover the walls for {band}. Cell sizes grade smoothly from the walls into the "
              + ("flow and out to the far field, which encloses the body without clipping it." if ext
                 else "core of the passage, with the openings resolved."))
    domain = " ".join(f"{part['name'] or 'part'} {'external' if ext else 'internal'} flow".split()[:8])
    out = {"domain": domain[:80], "request_txt": request, "review_brief_txt": review,
           "patches": case["patches"], "dimensionality": "3D",
           "purpose": _display("PURPOSE", case["purpose"]), "input_kind": _display("INPUT_KIND", case["input_kind"]),
           "mesh_engine": engine, "engine_source": "suggested_confirmed", "engine_params": dict(engine_params),
           **case["extra"]}
    if not ext and any("near_mm" in p for p in case["patches"]):
        out["port_details_note"] = "captured"
    quotes = _quotes(messages)
    if quotes:
        out["user_note_quotes"] = quotes
    return out


def with_conditions_sentence(messages, args: dict) -> dict:
    """CFDREQ-8: A SUMMARY REDONE IN THE MODEL'S OWN WORDS KEEPS THE CONDITIONS. The application's plan carries the
    conditions as one fixed sentence the run reads back (contracts/flow.flow_conditions); a note at the plan card ("use
    snappyHexMesh") had the model submit a new summary in its own words, the sentence was gone, and the run sized
    the layers as if no conditions step had been answered (job 9a7fcd14: relative layers, no conditions row). When
    the conversation answered the conditions and the request carries no such sentence, it is added - the user's own
    answer, as cfd_submission writes it. `args` itself otherwise."""
    msgs = [m for m in messages or () if isinstance(m, dict)]
    request = str(args.get("request_txt") or "")
    if not flow.cfd_declared(msgs) or not flow.conditions_answered(msgs):
        return args
    patches = [p for p in args.get("patches") or () if isinstance(p, dict)]
    got = flow.flow_conditions(msgs)
    stored = _FC.read(request, patches)
    if stored is not None:
        # CFDREQ-37: a summary that carries the conditions keeps them - unless what the user said last differs (a
        # summary the model redid in its own words after "make it 50 m/s" copied the old sentence): what was typed
        # gets built, so the sentence is rewritten with it
        stale = ((got["said_fluid"] and _FC.fluid_key(got["fluid"]) != stored["fluid"])
                 or (got["said_speed"] and " ".join(got["speed"].split()).lower()
                     != " ".join(str(stored["speed_words"]).split()).lower())
                 or (got["said_wall"] and got["wall"] != stored["wall"]))
        if not stale:
            return args
        request = _FC.without(request)
    said = _FC.sentence(got["fluid"], got["speed"], got["wall"], internal=flow.flow_kind_of(msgs) == "internal",
                        patches=patches, wall_said=bool(got["said_wall"]))
    return {**args, "request_txt": f"{request.rstrip()} {said}{_left_to_proposal(got)}".strip()}


def _left_to_proposal(got: dict) -> str:
    """The plan's words for what the user left to the proposal (cfd_submission's own clause, which the run reads: an
    accepted wall treatment is no ask of theirs - engines/cfd_requirements.with_conditions, CFDREQ-8)."""
    left = [w for w, said in (("the fluid", got["said_fluid"]), ("its speed", got["said_speed"]),
                              ("the wall treatment", got["said_wall"])) if not said]
    return f" {_FC.ACCEPTED_LEAD} {', '.join(left)}." if left else ""


def _engine_defaults(engine: str) -> dict:
    try:
        from meshpipeline.engines.registry import get_spec
        return {p.key: p.default for p in get_spec(engine).intake_params if getattr(p, "default", None)}
    except Exception:  # noqa: BLE001 - an engine without declared defaults takes none
        return {}


#: What the model may call while it answers a question: tools that read, or settle the engine the plan
#: names (the engine is chosen, never asked) - never the admission check or the submission, which put
#: a step in front of the user
READ_ONLY_TOOLS = frozenset({"web_search", "recommend_compatible_engines", "propose_engine_selection",
                             "confirm_engine_selection", "look_up_mesh"})


@dataclass
class ScriptedPlanTurn:
    """THE PLAN, SUBMITTED BY THE APPLICATION. In flow.MODE_PLAN the turn's rounds are the application's:
    propose the route's mesher, preview the exact payload, submit it - through the intake executor's
    own tools, so every gate applies; a refusal hands the rest of the turn back to the model, with
    every result in hand. In an answer mode the model is offered no tool that changes anything.
    `run_plan` submits the plan directly after a turn the model answered in (agent.py)."""

    exec_state: Any
    messages: list
    model: Any
    mode: str = flow.MODE_FREE
    intake_patches: list = field(default_factory=list)
    active: bool = False
    rounds: int = 0
    handed_back: bool = False
    used: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.active = self.mode == flow.MODE_PLAN

    def _call(self, name: str, args: dict):
        from meshpipeline.contracts.model_inference import ModelRoundResult, ToolCallRequest
        self.rounds += 1
        self.used.append(name)
        return ModelRoundResult(
            tool_calls=(ToolCallRequest(id=f"app-{self.rounds}-{name}", name=name, arguments=json.dumps(args)),),
            assistant_text="", finish_reason="tool_calls")

    def _case(self) -> dict | None:
        from meshpipeline.application.geometry_confirmation import fea_declared
        if flow.repair_only(self.messages):
            return dict(REPAIR_CASE)
        if fea_declared(self.messages):
            return {"purpose": "structural", "input_kind": "solid-body", "patches": [], "extra": {}}
        return cfd_case(self.messages, self.intake_patches)

    def next_call(self, last_result: str) -> tuple[str, dict] | None:
        """The application's next tool call (name, arguments), from the last tool result; None when the
        plan is submitted or a gate refused it."""
        from meshpipeline.agents.intake import engine_selection as es
        st = self.exec_state
        case = self._case()
        if case is None:
            return None
        last = self.used[-1] if self.used else ""
        if not last:
            return "propose_engine_selection", {
                "engine": _vocab_display("gmsh" if case["purpose"] == "structural" else "snappy")}
        if (last == "propose_engine_selection" and "Engines that can:" in last_result
                and self.used.count("propose_engine_selection") < 2):
            able = last_result.split("Engines that can:", 1)[1].split(".")[0].split(",")[0].strip()
            return "propose_engine_selection", {"engine": able}
        sel = st.selection or {}
        engine = str(sel.get("engine") or "")
        if last == "propose_engine_selection":
            if es.state_of(sel) != es.CONFIRMED or not engine:
                return None
            return "preview_selected_admission", {
                "selected_engine": _vocab_display(engine), "purpose": _display("PURPOSE", case["purpose"]),
                "input_kind": _display("INPUT_KIND", case["input_kind"]), "dimensionality": "3D",
                "patches": case["patches"], "engine_params": _engine_defaults(engine)}
        if last == "preview_selected_admission":
            try:
                token = str(json.loads(last_result.split("\n\n")[-1]).get("preview_token") or "")
            except (ValueError, AttributeError):
                token = ""
            if not token:
                return None
            params = _engine_defaults(engine)
            args = (repair_submission(self.messages, engine=_vocab_display(engine), engine_params=params)
                    if case.get("repair_only") else
                    fea_submission(self.messages, engine=_vocab_display(engine), engine_params=params)
                    if case["purpose"] == "structural" else
                    cfd_submission(self.messages, case, engine=_vocab_display(engine), engine_params=params))
            return "submit_requirements", {**args, "preview_token": token}
        return None

    async def run_plan(self, executor) -> bool:
        """THE PLAN, SUBMITTED DIRECTLY through the executor's own tools (after a turn the model only
        answered in). True when it was submitted."""
        self.used, result = [], ""
        while True:
            call = self.next_call(result)
            if call is None:
                return self.exec_state.submit_args is not None
            name, args = call
            self.used.append(name)
            result = (await executor.run(name, args)).content
            if name == "submit_requirements":
                return self.exec_state.submit_args is not None

    async def __call__(self, *, messages, tools, job_id, user_id, tool_choice="auto"):
        # the provider's own signature, never **kwargs: a round offers a reasoning sink only to a
        # provider that names one, and the intake's does not
        if self.active:
            last = next((str(m.get("content") or "") for m in reversed(list(messages or []))
                         if isinstance(m, dict) and m.get("role") == "tool"), "")
            call = self.next_call(last)
            if call is not None:
                return self._call(*call)
            self.active, self.handed_back = False, True
        if self.mode in (flow.MODE_ANSWER, flow.MODE_ANSWER_THEN_PLAN) and not self.handed_back:
            # AN ANSWER IN WORDS: no tool that changes anything is offered - the order is not the model's
            tools = [t for t in tools or () if (t.get("function") or {}).get("name") in READ_ONLY_TOOLS]
            got = await self.model(messages=messages, tools=tools, job_id=job_id, user_id=user_id,
                                   tool_choice=tool_choice)
            kept = tuple(c for c in got.tool_calls if c.name in READ_ONLY_TOOLS)
            if len(kept) != len(got.tool_calls):
                # a call to a tool it was not offered is never run: its words are the answer
                import dataclasses
                return dataclasses.replace(got, tool_calls=kept, finish_reason=got.finish_reason if kept else "stop")
            return got
        return await self.model(messages=messages, tools=tools, job_id=job_id, user_id=user_id,
                                tool_choice=tool_choice)


def _display(kind: str, key: str) -> str:
    from meshpipeline.agents.intake import vocabulary as _vocab
    return _vocab.to_display(getattr(_vocab, kind), key)


def _vocab_display(engine_or_key: str) -> str:
    from meshpipeline.agents.intake import vocabulary as _vocab
    return _vocab.to_display(_vocab.ENGINE, engine_or_key)


__all__ = ["READ_ONLY_TOOLS", "REPAIR_CASE", "ScriptedPlanTurn", "cfd_case", "cfd_submission", "fea_part_words",
           "fea_submission", "repair_submission", "with_conditions_sentence"]
