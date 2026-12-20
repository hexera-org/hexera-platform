# Responsibility: Lock the intake to its standard questionnaire - drive every route through a matrix of user behaviours (and of model misbehaviours) and assert the exact sequence of steps the chat shows.
# Boundaries: the real chat route, message authority, intake turn, executor and gates, in process; the database, the object store, the geometry worker and the dispatch are stood in for, and the model is a scripted stand-in (good, or misbehaving on purpose). No network, no model.
"""THE STANDARD QUESTIONNAIRE, LOCKED (agents/intake/flow), on the route it still runs on: the kept FEA shell.

    FEA shell     purpose -> (Opus hands the shell over) -> stage -> confirmed -> plan -> started

Every conversation is on a real upload (lead decision 10, 20 Dec: no fixture dodges the ownership check). On a CAD
upload an FEA solid and every 3D flow are Opus's from the upload on - each message its turn, no questionnaire of the
intake's (test_older_routes_intake_before_plan, test_older_routes_chat_opus_turn) - so the 3D CFD sequences (plan ->
flow_question, the far field, through or around) are no longer locked here; Opus's side is (_opus_world).

Each case below is one way a user (or a model) could take a chat off that sequence. The assertion is
on step ids, never prose, so a future change that adds a question, repeats a step, skips one, falls
back to a chat line where a box was meant, or shows the application's own words as the user's fails
here.
"""
from __future__ import annotations

import json
import re
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from tests.unit.agents.intake import flow_steps as FS

import meshpipeline.agents.intake.approval as ap
from meshpipeline.agents.intake import flow
from meshpipeline.agents.intake import message as msg
from meshpipeline.agents.intake.admission_token import CONFIRM_REQUIREMENTS_ASK
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import geometry_hold as gh
from meshpipeline.application import purpose_map as pm
from meshpipeline.application import shell_check
from meshpipeline.application.geometry_confirmation import (
    CONFIRMED_MARK,
    fea_confirmation_message,
    with_declaration,
)
from meshpipeline.contracts import user_notes as un

SID = uuid.UUID("5eed0000-1111-4222-8333-444455556666")
P, S, C, A, F, PL, ST, ANS, PC, FK = (flow.PURPOSE, flow.STAGE, flow.CONFIRMED, flow.ANALYSIS, flow.FLOW_QUESTION,
                                      flow.PLAN, flow.STARTED, FS.ANSWER, FS.PURPOSE_CLARIFY, flow.FLOW_KIND)

FEA_DECL = fea_confirmation_message(SimpleNamespace(
    part="Bracket", bodies=1, fea_connection="", clean_summary="The geometry is clean.",
    size_mm=[60.0, 50.0, 10.0], unit="mm", unit_fixed=False))
INTERNAL_DECL = (
    f"{CONFIRMED_MARK} the file is the fluid volume itself (Elbow), input_kind fluid-domain; the fluid flows "
    "through it. Openings: inlet (inlet), 40 mm across at (0, 0, 0) mm; outlet (outlet), 40 mm across at "
    "(100, 60, 0) mm. A point inside the flow: (50, 10, 0) mm. Part size: 100 x 60 x 40 mm. "
    "The file is in millimetres.")
EXTERNAL_DECL = (
    f"{CONFIRMED_MARK} the file is a solid body (Car), input_kind solid-body; the fluid flows around it. "
    "No openings: the fluid flows around the whole body. The fluid travels along +x. Reference length: "
    "4000 mm along the flow. Far-field margins in reference lengths: 5 upstream, 10 downstream, 5 to each "
    "side, 5 above. The part is free in the flow; every far-field face is open. Part size: 4000 x 1800 x "
    "1400 mm. The file is in millimetres.")
#: "REPAIR CAD ONLY" chosen on the stage (geometry_confirmation.REPAIR_CHOICE_WORDS): an internal-flow part whose
#: openings were never named - a mesh plan could not be built from it, and a repair plan needs none of it
REPAIR_SAID = "Repair: repair the CAD only (repair_goal standalone) - deliver the fixed STEP, no mesh."
REPAIR_INTERNAL_DECL = (
    f"{CONFIRMED_MARK} the file is the fluid volume itself (Elbow), input_kind fluid-domain; the fluid flows "
    f"through it. Part size: 100 x 60 x 40 mm. The file is in millimetres. {REPAIR_SAID}")
#: the openings the stage stores with an internal declaration (geometry_confirmation.patches_from)
INTERNAL_PATCHES = [{"name": "inlet", "type": "inlet", "diameter_mm": 40.0, "near_mm": [0.0, 0.0, 0.0]},
                    {"name": "outlet", "type": "outlet", "diameter_mm": 40.0, "near_mm": [100.0, 60.0, 0.0]},
                    {"name": "wall", "type": "wall"}]
#: words a chat on the FEA route never shows in any line the application wrote
CFD_WORDS = re.compile(r"\b(cells?|layers?|layer count|inlet|outlet|far[- ]?field|flow|fluid|y\+|prism)\b", re.I)


# ------------------------------------------------------------------------------- the stand-ins ----

class _Repo:
    """The session repository over one in-memory session."""

    def __init__(self, world):
        self.w = world

    async def get_for_update(self, db, session_id):
        return self.w.session

    async def get_for_owner(self, db, session_id, owner_id, organization_id=""):
        return self.w.session

    async def append_message(self, db, session_id, role, content, *, extra=None):
        self.w.session.messages = [*self.w.session.messages, {"role": role, "content": content, **(extra or {})}]

    async def set_messages(self, db, session_id, messages):
        self.w.session.messages = list(messages)

    async def set_intake_gate(self, db, session_id, gate):
        self.w.session.intake_gate = dict(gate or {})

    async def set_user_notes(self, db, session_id, notes):
        self.w.session.user_notes = un.merge(self.w.session.user_notes, notes)

    async def append_intake_event(self, db, session_id, event):
        pass

    async def release_job(self, db, session_id):
        self.w.session.job_id = None

    async def bind_geometry_interpretation(self, db, session_id, iid):
        self.w.session.geometry_interpretation_id = iid

    def __getattr__(self, name):
        column = {"set_request_txt": "request_txt", "set_review_brief_txt": "review_brief_txt",
                  "set_intake_patches": "intake_patches", "set_dimensionality": "dimensionality",
                  "set_requested_mesh_fidelity": "requested_mesh_fidelity", "set_purpose": "purpose",
                  "set_input_kind": "input_kind", "set_mesh_engine": "mesh_engine", "set_task_label": "domain",
                  "set_engine_params": "engine_params"}.get(name)
        if column is None:
            raise AttributeError(name)

        async def _set(db, session_id, value):
            setattr(self.w.session, column, value)
        return _set


def _resp(tool=None, args=None, text=""):
    from meshpipeline.contracts.model_inference import ModelRoundResult, ToolCallRequest
    calls = (ToolCallRequest(id=f"m-{tool}", name=tool, arguments=json.dumps(args or {})),) if tool else ()
    return ModelRoundResult(tool_calls=calls, assistant_text=text,
                            finish_reason="tool_calls" if calls else "stop")


class _Model:
    """A stand-in intake model: it reads the conversation and the turn's tool results and does what a
    good model does - unless `bad` names a misbehaviour to commit once."""

    def __init__(self, bad: str = ""):
        self.bad, self.done_bad, self.calls = bad, False, 0
        #: the case's dimensionality, as the model reads it from the stage (a kept 2D flow submits 2D)
        self.dim = "3D"
        # CFDREQ-37: the sentence that says typed conditions back is written by the model too - it decides no step,
        # so it is counted apart; what it answers ("" = nothing usable: the plain sentence is said)
        self.reply_calls, self.said_back = 0, ""

    def _misbehave(self, kind):
        if self.bad == kind and not self.done_bad:
            self.done_bad = True
            return True
        return False

    async def __call__(self, *, messages, job_id, user_id, name, tools=None):
        from meshpipeline.agents.intake import conditions_reply
        if name == conditions_reply.MODEL_NAME:
            self.reply_calls += 1
            return _resp(text=self.said_back)
        if tools is None:
            # (any other call without tools is not this stand-in's to answer: it fails, as it always did)
            raise TypeError("the stand-in intake model takes tools")
        self.calls += 1
        if self.bad == "fails":
            raise RuntimeError("the model is down")
        convo = [m for m in messages if m.get("role") in ("user", "assistant")]
        said = [m for m in convo if m.get("role") == "user"]
        latest = str(said[-1]["content"]) if said else ""
        nudged = latest.startswith("[SYSTEM]")
        tools_now = [m for m in messages if m.get("role") == "tool"]
        decl = flow.latest_declaration(convo)
        fea = flow.route_of(convo) == flow.ROUTE_FEA
        if tools_now:
            return self._tool_step(str(tools_now[-1]["content"]), convo, decl, fea)
        user_said = latest if not nudged else str(next(
            (m["content"] for m in reversed(said) if not str(m["content"]).startswith("[SYSTEM]")), ""))
        if self._misbehave("empty"):
            return _resp(text="")
        if fea:
            if self._misbehave("fea_asks_loads"):
                return _resp(text="What loads and supports should I apply, and which material is it?")
            if self._misbehave("own_notes_question"):
                return _resp(text=un.QUESTION)
            if flow.asks_something(user_said) and not nudged:
                return _resp(text="Every face is kept as a named group, so you set it up in your own solver.")
            return _resp("propose_engine_selection", {"engine": "Gmsh"})
        # CFD (and before any route): the model only answers what was asked
        if flow.asks_something(user_said) and not nudged:
            planned = any(flow.PLAN in FS.step_of(m.get("content")) for m in convo if m.get("role") == "assistant")
            if planned:
                return _resp(text="The run sizes the mesh from the part; the plan shows what it will be.")
            if not decl:
                return _resp(text="I mesh parts for CFD and FEA.")
            return _resp(text="y⁺ is how far the first cell sits from the wall, in wall units.")
        if self._misbehave("cfd_second_question"):
            return _resp(text="How many prism layers do you want on the walls?")
        if self._misbehave("own_notes_question"):
            return _resp(text=un.QUESTION)
        return _resp("propose_engine_selection", {"engine": "Gmsh"})

    def _case(self, decl, fea):
        if fea:
            return {"purpose": "Structural / FEA", "input_kind": "Solid body", "patches": []}
        if "flows through it" in decl:
            return {"purpose": "internal_cfd", "input_kind": "fluid-domain",
                    "patches": [{"name": "inlet", "type": "inlet", "diameter_mm": 40, "near_mm": [0, 0, 0]},
                                {"name": "outlet", "type": "outlet", "diameter_mm": 40, "near_mm": [100, 60, 0]},
                                {"name": "wall", "type": "wall"}]}
        return {"purpose": "external_cfd", "input_kind": "solid-body",
                "patches": [{"name": "car", "type": "wall"}, {"name": "farfield", "type": "farfield"}]}

    def _tool_step(self, last, convo, decl, fea):
        case = self._case(decl, fea)
        if "Engines that can:" in last:
            engine = last.split("Engines that can:", 1)[1].split(".")[0].split(",")[0].strip()
            return _resp("propose_engine_selection", {"engine": engine})
        got = re.search(r"^(?:.*\n\n)?(\S[^\n]*?) is (?:SELECTED|already selected)", last, re.S)
        if got or "is SELECTED" in last:
            engine = got.group(1) if got else "Gmsh"
            self.engine = engine
            return _resp("preview_selected_admission", {"selected_engine": engine, "dimensionality": self.dim,
                                                        "engine_params": flow._engine_defaults(_key(engine)),
                                                        **case})
        if '"preview_token"' in last:
            token = json.loads(last.split("\n\n")[-1])["preview_token"]
            quotes = [str(m["content"]) for m in convo if m.get("role") == "user" and re.search(r"\d", str(m["content"]))
                      and not str(m["content"]).startswith("[SYSTEM]")]
            args = {"domain": "test case", "dimensionality": self.dim, "mesh_engine": self.engine,
                    "engine_source": "suggested_confirmed", "engine_params": flow._engine_defaults(_key(self.engine)),
                    "request_txt": ("A complete summary of the requirements the user confirmed for this case, with "
                                    "every stated value and the mesh requirements, in plain words."),
                    "review_brief_txt": "A valid mesh, every boundary present, well-shaped cells, features kept.",
                    "preview_token": token, **case}
            if not fea and case["purpose"] == "external_cfd":
                args.update(flow_axis="+x", reference_length_m=4.0,
                            requested_extents={"upstream": 5, "downstream": 10, "lateral": 5, "vertical": 5})
            if quotes:
                args["user_note_quotes"] = quotes
            return _resp("submit_requirements", args)
        raise AssertionError(f"the stand-in model did not expect this tool result: {last[:300]}")


def _key(engine_display: str) -> str:
    from meshpipeline.agents.intake import vocabulary as _vocab
    return _vocab.normalize_tool_args({"mesh_engine": engine_display})["mesh_engine"]


#: THE PART'S UPLOAD (sessions are created only by an upload, and its row loads with the session): a STEP the generic
#: part check reads - so the real ownership check (engineer_chat.owns) decides whose part this is, nothing patched over
#: it (lead decision 10, 20 Dec)
STEP_NAME = "bracket.step"
#: the route Opus says it does not mesh, per kept route, and its one line saying so
KEPT_ANALYSIS = {"shell": "fea", "2d": "cfd"}
HANDED_OVER = "That is not a mesh I make here; the older route sets it up from your next message."


class World:
    """One conversation, driven through the real chat route, on a real upload.

    `kept` puts it on a KEPT ROUTE (no Opus path yet), as production gets there: the user's first message is Opus's to
    read (engineer_chat.early_route: Opus owns every upload until it says otherwise); Opus says the mesh asked for is
    not one it makes (set_route with opus_meshes false) and the intake's rules answer from the next message on.
    "shell": the FEA shell route - the stage settles the part as a shell (shell_check.stage_choice). With no `kept`
    the world is Opus's from the upload on, and every message goes to Opus."""

    def __init__(self, monkeypatch, model, kept: str = ""):
        import meshpipeline.contracts.model_inference as llm_router
        from meshpipeline.agents.intake import measured_choice
        from meshpipeline.api.v1 import chat as chatmod
        from meshpipeline.api.v1.upload import UPLOAD_ACKNOWLEDGEMENT
        from meshpipeline.application import geometry_check as gc
        from meshpipeline.application import part_matches
        from meshpipeline.contracts import object_storage
        from meshpipeline.persistence.repositories import session_repository as srmod

        self.model, self.confirmed, self.queued, self.dispatched, self.errors = model, False, False, False, []
        self.read_to = None         # (the conversation up to the press; what the press says is not a step)
        #: the stored geometry check, as application/geometry_check.read_check serves it ({} until a "named" step)
        self.check: dict = {}
        self.shown: list[tuple[str, str]] = []          # what the console drew: (role, text)
        self.session = SimpleNamespace(
            id=SID, owner_id="alice", job_id=None, geometry_source_id=uuid.uuid4(),
            geometry_interpretation_id=uuid.uuid4(), intake_gate={}, geometry_source=None,
            messages=[{"role": "assistant", "content": UPLOAD_ACKNOWLEDGEMENT}],
            request_txt="", review_brief_txt="", domain="", mesh_engine="", engine_params={},
            intake_patches=[], dimensionality="", purpose="", input_kind="", requested_mesh_fidelity=None,
            user_notes=[])
        self.session.geometry_source = SimpleNamespace(
            id=self.session.geometry_source_id, owner_id="alice", object_key=f"uploads/{STEP_NAME}", sha256="0" * 64,
            size_bytes=1000, original_filename=STEP_NAME, suffix_hint="")
        self.kept, self.opus, self._monkeypatch = kept, None, monkeypatch
        if kept == "shell":
            from meshpipeline.application import shell_check
            monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "shell")
        if kept == "2d":
            model.dim = "2D"
        self.shown.append(("assistant", UPLOAD_ACKNOWLEDGEMENT))
        repo = _Repo(self)
        monkeypatch.setattr(srmod, "SessionRepository", lambda: repo)

        @asynccontextmanager
        async def _db():
            async def _commit():
                return None
            yield SimpleNamespace(commit=_commit)
        monkeypatch.setattr(chatmod, "get_db", _db)
        from meshpipeline.api.v1 import chat_card
        monkeypatch.setattr(chat_card, "get_db", _db)
        self.repo, self.db = repo, _db
        # the hold lets the chat go once the part is confirmed, or once the naming has landed (a ready check)
        monkeypatch.setattr(gh, "hold_applies",
                            lambda sid: None if self.confirmed or self.check.get("status") == "ready"
                            else ("wait" if self.queued else "queue"))

        def _queue(*a, **k):
            self.queued = True
            return True
        monkeypatch.setattr(gh, "queue_naming", _queue)

        def _reopen(sid):
            self.confirmed, self.queued, self.restaged = False, False, self.restaged + 1
        self.restaged = 0
        monkeypatch.setattr(gh, "reopen_stage", _reopen)
        monkeypatch.setattr(gh, "stage_can_reopen", lambda sid: True)

        async def _none(*a, **k):
            return None

        async def _blank(*a, **k):
            return ""

        monkeypatch.setattr(gh, "interpretation_payload", _none)
        monkeypatch.setattr(gh, "upload_check_mode", _blank)
        monkeypatch.setattr(gh, "stored_thermal", lambda sid: (False, ""))
        monkeypatch.setattr(gh, "stage_settles_unit", lambda sid: False)
        monkeypatch.setattr(gh, "measured_size_mm", lambda sid: None)
        monkeypatch.setattr(part_matches, "view", lambda *a, **k: None)
        monkeypatch.setattr(measured_choice, "staged_upload", lambda *a, **k: "")
        monkeypatch.setattr(gc, "read_check", lambda sid: self.check)

        self.objects = objects = {}

        class _Kept:
            """The store in memory (the part's card is kept there)."""

            def get_bytes(self, *, object_key):
                if object_key.endswith("/owed.json"):
                    # (no Opus in this world: whether it put a plan up cannot be read, and the word rules stand)
                    raise object_storage.StorageError("no record of Opus's here")
                if object_key not in objects:
                    raise object_storage.ObjectNotFound(object_key)
                return objects[object_key]

            def exists(self, *, object_key):
                return object_key in objects

            def upload_file(self, *, local_path, object_key, content_type=None, metadata=None):
                objects[object_key] = local_path.read_bytes()
        monkeypatch.setattr(object_storage, "get_object_store", lambda: _Kept())

        async def _dispatch(session, session_repo, owner_id, session_id, **kw):
            self.dispatched = True
            return SimpleNamespace(status=None, ok=True, message="Mesh generation started.", job_id=uuid.uuid4())
        monkeypatch.setattr(ap, "confirm_pending_approval", _dispatch)
        monkeypatch.setattr(llm_router, "call_intake_model", model)
        # the session's upload, as the press reads it when it makes Opus's own record of a plan the older intake made
        # on a part that is Opus's at the press (agents/intake/message.arm_for_press, clean-out intake R5)
        from tests._geometry_support import source_ref

        from meshpipeline.application import geometry_materializer as gm

        async def _source(db, session, owner_id):
            return source_ref(owner_id="alice", filename="part.step", source_id=str(session.geometry_source_id))
        monkeypatch.setattr(gm, "source_ref_for_session", _source)

    # the user's two inputs
    async def say(self, text: str):
        from fastapi import HTTPException

        from meshpipeline.api.schemas.chat import ChatMessageIn
        from meshpipeline.api.v1.chat import chat_message
        self.shown.append(("user", text))
        handing_over = bool(self.kept) and self.opus is None
        if handing_over:
            # (the first message on the upload is Opus's: it reads the ask, and its line is the chat's answer)
            self.opus = OpusChat(self, self._monkeypatch, reply=HANDED_OVER)
        try:
            out = await chat_message(ChatMessageIn(session_id=SID, content=text), owner_id="alice",
                                     organization_id="")
        except HTTPException as exc:
            self.errors.append(exc.status_code)
            return None
        if handing_over:
            # Opus's set_route on that message: a mesh it does not make - the older route answers from the next one
            self.session.messages = pm.with_route_set(self.session.messages, KEPT_ANALYSIS[self.kept], opus=False)
            reply = (await self.opus.poll()).get("reply") or ""
            self.shown.append(("assistant", reply))
            return out
        self.shown.append(("assistant", out.reply))
        return out

    async def named(self, facts: dict):
        """THE NAMING LANDS, then the stage reads the check (api/v1/geometry.get_check): the flow-kind record is
        written as the naming writes it - the real authority over the part's facts and the user's words so far
        (application/flow_kind.decide; no pictures here) - and the one question is asked when it is due."""
        import logging

        from meshpipeline.application import flow_kind as fk
        facts = dict(facts)
        facts["flow_kind"] = fk.decide(facts, words=gh.purpose_from(self.session.messages))
        self.check = {"status": "ready", "named": True, "facts": facts}
        asked = await msg.ask_flow_kind(SID, "alice", facts=facts, session_repo=self.repo, db_factory=self.db,
                                        logger=logging.getLogger("test"))
        if asked:
            self.shown.append(("assistant", asked))
        return asked

    async def proceed_on_stage(self, declaration: str, patches=None):
        """The panel's Proceed, as api/v1/geometry.confirm_check ends: the declaration replaces any earlier
        one, then one chat turn runs for the user - whose words the console never draws."""
        from fastapi import HTTPException

        from meshpipeline.api.schemas.chat import ChatMessageIn
        from meshpipeline.api.v1.chat import chat_message
        self.session.messages = with_declaration(self.session.messages, declaration)
        self.session.intake_patches = list(patches if patches is not None else
                                           (INTERNAL_PATCHES if declaration == INTERNAL_DECL else []))
        self.confirmed = True
        self.shown.append(("assistant", declaration))
        try:
            out = await chat_message(ChatMessageIn(session_id=SID, content=gh.CONTINUE_TEXT), owner_id="alice",
                                     organization_id="")
        except HTTPException as exc:      # the route keeps the confirmation; the next message resumes
            self.errors.append(exc.status_code)
            return None
        if out.reply:
            self.shown.append(("assistant", out.reply))
        return out

    async def card(self):
        """The part's live card, as the page reads it at any moment (GET /chat/card)."""
        from meshpipeline.api.v1 import chat_card
        return (await chat_card.read_card(SID, owner_id="alice", organization_id="")).card

    async def press(self):
        """PROCEED ON THE PART'S CARD, the one thing that starts a run (Areen, 18 Dec). An engineer session's plan is on
        the card from Opus's turn: with no Opus in this world it is put up here as that turn would."""
        import time as _time

        from meshpipeline.api.v1 import chat_card
        from meshpipeline.application import engineer_chat as EC
        self.read_to = len(self.session.messages)
        card = await self.card()
        if card is None and EC.applies(self.session):
            opus_plan_up(_time.time())
            card = await self.card()
        assert card is not None and card.can_approve, (card, "no card to press")
        return await chat_card.approve_card(SID, chat_card.PressIn(id=card.id, revision=card.revision),
                                            owner_id="alice", organization_id="", plan="")

    def steps(self) -> list[str]:
        read = FS.steps(self.session.messages[:self.read_to])
        return [*read, ST] if self.dispatched else read


def opus_plan_up(began, plan: bool = True) -> None:
    """The end of a turn of Opus's, for the card (engineer_chat._plan_card): its plan stands, or it has none."""
    from meshpipeline.application import engineer_chat as EC
    EC._plan_card(str(SID), SimpleNamespace(s={"plan_to_build": plan, "card_plan": "2 mm tets", "engine": "gmsh"}, t={}),
                  began)


class OpusChat:
    """OPUS ON THIS CHAT, scripted: every message the route hands to the engineer runs `turn(session, text)` (the tools
    Opus would call, on its turn as engineer/session.py keeps it) and answers `reply`; `poll` is the console fetching
    that reply. The record objects live in an in-memory store. Everything after the turn is the real code."""

    def __init__(self, world, monkeypatch, turn=None, reply="Opening the part check again."):
        import time as _time

        from meshpipeline.application import chat_extras as CX
        from meshpipeline.application import engineer_chat as EC
        from meshpipeline.contracts import geometry_check as seam
        from meshpipeline.contracts import object_storage
        self.world, self.turn, self.reply, self.asked, self.key = world, turn, reply, [], ""
        self.objects = objects = {}

        class _Store:
            def get_bytes(self, *, object_key):
                if object_key not in objects:
                    raise object_storage.ObjectNotFound(object_key)
                return objects[object_key]

            def exists(self, *, object_key):
                return object_key in objects

            def upload_file(self, *, local_path, object_key, content_type=None, metadata=None):
                objects[object_key] = local_path.read_bytes()

            def delete_object(self, *, object_key):
                objects.pop(object_key, None)
        store = _Store()
        monkeypatch.setattr(object_storage, "get_object_store", lambda: store)
        #: False: a turn stays "thinking" until finish() - the worker has not answered yet
        self.at_once, self.proceed, self.open = True, True, []
        if ap.is_live((world.session.intake_gate or {}).get("approval")):
            # (the plan step was reached before Opus was put on this chat: its first answer, with its plan, stands)
            EC._write_owed(str(SID), {"key": "first", "status": "done", "reply": "The plan.", "plan": "2 mm tets",
                                      "proceed": True, "since": _time.time()})
            opus_plan_up(_time.time())

        def enqueue(**kw):
            self.asked.append(kw)
            self.key = kw["key"]
            self.open.append(kw)
            if self.at_once:
                self.finish()

        def finish():
            kw = self.open.pop(0)
            lead = SimpleNamespace(session_id=str(SID), role="lead", brief=None, s={"plan_to_build": True},
                                   t={"mode": "talk", "running": False, "words": kw["text"], "context": {}})
            began = _time.time()
            CX.begin_turn(str(SID), kw["key"])
            try:
                self.said = self.turn(lead, kw["text"]) if self.turn else None
            finally:
                CX.end_turn(str(SID), kw["key"])
            opus_plan_up(began, self.proceed)
            # (as after a plan turn whose plan still stands: the record's flag says a plan waits to be built; each
            # turn writes its own slot - an answer is never dropped for a newer message)
            EC._settle(str(SID), kw["key"], {"key": kw["key"], "status": "done", "reply": self.reply, "plan": "",
                                             "proceed": self.proceed, "since": _time.time()})
        self.finish = finish
        monkeypatch.setattr(seam, "_engineer_talk_enqueuer", enqueue)

    async def poll(self, key=None):
        from meshpipeline.api.v1.chat import engineer_reply
        return await engineer_reply(SID, key or self.key, owner_id="alice", organization_id="")


async def _opus_world(monkeypatch, script, *, reply="Opus answers.", turn=None, analysis="fea", plan=True):
    """OPUS'S PART FROM THE UPLOAD ON (a STEP the stage settled as a solid: Opus's FEA solid): Opus is on the chat
    before the first message, so every message - the stage's Proceed included - is its turn (world.opus)."""
    from tests._geometry_support import source_ref

    from meshpipeline.application import geometry_materializer as GM
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")
    world = World(monkeypatch, _Model())
    world.opus = OpusChat(world, monkeypatch, turn, reply=reply)
    world.opus.proceed = plan          # (False: Opus answers with no plan yet - the plan follows the part check)
    upload = source_ref(source_id=str(world.session.geometry_source_id), owner_id="alice", filename=STEP_NAME)

    async def _ref(db, session, owner):     # (the upload's row, as the database would serve it)
        return upload
    monkeypatch.setattr(GM, "source_ref_for_session", _ref)
    for kind, value in script:
        if kind == "say":
            routed = pm.opus_route(world.session.messages)[0] != pm.OPUS_UNSAID
            await world.say(value)
            if not routed:
                # Opus's set_route on the words that say what the mesh is for (api/v1/chat._route_set applies it)
                world.session.messages = pm.with_route_set(world.session.messages, analysis)
        else:
            await world.proceed_on_stage(value)
    assert EC.owns(world.session)
    return world


async def _run(monkeypatch, script, *, bad="", said_back="", kept=""):
    world = World(monkeypatch, _Model(bad), kept=kept)
    world.model.said_back = said_back
    world.answers = []
    for kind, value in script:
        if kind == "say":
            world.answers.append(await world.say(value))
        elif kind == "press":
            await world.press()
        elif kind == "named":
            await world.named(value)
        else:
            await world.proceed_on_stage(value)
    return world


# --------------------------------------------------------------------------------- the matrix ----

#: THE KEPT FEA SHELL'S ASK, said first on the upload: Opus reads it and hands it over (KEPT_ANALYSIS) - every case below
#: starts so; what the intake's rules then do, from the next message on, is what is locked here
SHELL = "FEA shell mesh of this bracket"
#: the stage's confirmation of the part it settled as a shell (shell_check.declaration_words, api/v1/geometry)
SHELL_DECL = fea_confirmation_message(SimpleNamespace(
    part="Bracket", bodies=1, fea_connection="", clean_summary="The geometry is clean.",
    size_mm=[60.0, 50.0, 10.0], unit="mm", unit_fixed=False, fea_mesh_as="shell",
    mesh_as_summary=shell_check.declaration_words({"mesh_as": "shell"})))
REPAIR_SHELL_DECL = f"{SHELL_DECL} {REPAIR_SAID}"
#: (the 3D flow cases and the cases whose first words set no route are not here: on a CAD upload those are Opus's from
#: the upload on - tests/unit/agents/intake/test_older_routes_intake_before_plan.py and
#: tests/unit/api/test_older_routes_chat_opus_turn.py lock that every such turn is Opus's - and no kept flow route is
#: reached through this chat: the stage's confirmation writes the flow's purpose, and the part is Opus's again)
CASES = {
    # FEA shell (the kept route). RENDER FIRST (10 Dec): the analysis is never asked - static unless the words say
    # another - so the plan follows the confirmation, and an analysis typed later is a change at the plan
    "fea_standard": ([("say", SHELL), ("stage", SHELL_DECL), ("press", "")],
                     "", [P, ANS, C, PL, ST]),
    "fea_two_at_once": ([("say", "Static stress FEA of this bracket, as a shell"), ("stage", SHELL_DECL),
                         ("press", "")], "", [P, ANS, C, PL, ST]),
    "fea_typed_analysis": ([("say", "stress analysis of the shell"), ("stage", SHELL_DECL), ("press", "")],
                           "", [P, ANS, C, PL, ST]),
    "fea_off_script_at_analysis": ([("say", SHELL), ("stage", SHELL_DECL),
                                    ("say", "what is the difference between modal and static?"),
                                    ("say", "Buckling"), ("press", "")], "", [P, ANS, C, PL, ANS, PL, ST]),
    "fea_off_script_at_plan": ([("say", SHELL), ("stage", SHELL_DECL),
                                ("say", "what element type will it use?"), ("press", "")],
                               # CHAT-llm3: the answer steers back in its own words, no plan line pasted
                               "", [P, ANS, C, PL, ANS, ST]),
    "fea_hedge_at_plan": ([("say", SHELL), ("stage", SHELL_DECL), ("say", "maybe"),
                           ("press", "")], "", [P, ANS, C, PL, PL, ST]),
    "fea_change_mind_analysis": ([("say", SHELL), ("stage", SHELL_DECL),
                                  ("say", "make it buckling"), ("press", "")], "", [P, ANS, C, PL, PL, ST]),
    "fea_coming_soon": ([("say", SHELL), ("stage", SHELL_DECL), ("say", "Fatigue (coming soon)"),
                         ("press", "")], "", [P, ANS, C, PL, PL, ST]),
    "fea_spec_pasted_early": ([("say", "FEA static stress of this shell. Spec: 2 mm elements near the 4 bolt holes, "
                                       "5 kN on the tab"),
                               ("stage", SHELL_DECL), ("press", "")], "", [P, ANS, C, PL, ST]),
    # a message while the stage is drawn is the intake's hold line (Opus handed the part over on the first)
    "fea_message_while_drawing": ([("say", SHELL), ("say", "hello?"), ("stage", SHELL_DECL),
                                   ("press", "")], "", [P, ANS, S, C, PL, ST]),
    "fea_analysis_with_words_model_asks_loads": (
        [("say", SHELL), ("stage", SHELL_DECL), ("say", "static stress, it is bolted down at the base"),
         ("press", "")], "fea_asks_loads", [P, ANS, C, PL, ANS, ST]),
    "fea_model_asks_its_own_notes_question": (
        [("say", SHELL), ("stage", SHELL_DECL), ("say", "static stress, it is bolted down at the base"),
         ("press", "")], "own_notes_question", [P, ANS, C, PL, ANS, ST]),
    "fea_model_says_nothing_at_plan": (
        [("say", SHELL), ("stage", SHELL_DECL), ("say", "what element type will it use?"),
         ("press", "")], "empty", [P, ANS, C, PL, PL, ST]),
    "fea_model_says_nothing_at_analysis": (
        [("say", SHELL), ("stage", SHELL_DECL), ("say", "what does modal mean?"),
         ("press", "")], "empty", [P, ANS, C, PL, PL, ST]),
    # "this solid, everything else a shell": shell + solid, the shell route's
    "fea_said_by_the_model_words": ([("say", "I want this to be solid, everything else a shell"),
                                     ("stage", SHELL_DECL), ("press", "")], "", [P, ANS, C, PL, ST]),
    # "Repair CAD only" (CRS v5 beta): the plan follows the confirmation - no analysis asked, and no model turn
    "repair_only_fea": ([("say", SHELL), ("stage", REPAIR_SHELL_DECL), ("press", "")], "", [P, ANS, C, PL, ST]),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(CASES))
async def test_every_chat_follows_the_standard_questionnaire(monkeypatch, name):
    script, bad, expected = CASES[name]
    world = await _run(monkeypatch, script, bad=bad, kept="shell")
    assert not EC.owns(world.session), "the kept route's chat was read as Opus's"
    assert world.errors == []
    # THE ORDER IS NEVER THE MODEL'S: a chat with no question in it never calls the model at all
    if not any(flow.asks_something(v) for k, v in script if k == "say"):
        assert world.model.calls == 0, (name, world.model.calls)
    assert world.steps() == expected, (name, world.steps(), [m["content"][:90] for m in world.session.messages])


@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(CASES))
async def test_no_chat_shows_a_retired_line_the_stages_words_as_the_users_or_a_cfd_word_on_fea(monkeypatch, name):
    script, bad, _ = CASES[name]
    world = await _run(monkeypatch, script, bad=bad, kept="shell")
    assistant = [t for r, t in world.shown if r == "assistant"]
    # the old notes chat question and the old three-line confirmation are never said
    assert not any(un.QUESTION in t or CONFIRM_REQUIREMENTS_ASK in t or "Shall I proceed" in t for t in assistant)
    # a button press is never drawn as the user's words
    assert gh.CONTINUE_TEXT not in [t for r, t in world.shown if r == "user"]
    if flow.route_of(world.session.messages) == flow.ROUTE_FEA:
        # every line the APPLICATION wrote on an FEA chat speaks FEA (the model's own answers are checked by
        # fea_wording; a declaration is the stage's card)
        # (from the FEA stage on: a chat that came from CFD said CFD words while it was CFD)
        read = FS.read_messages(world.session.messages)
        start = max((i for i, (_m, st_) in enumerate(read) if C in st_), default=0)
        for got, steps in read[start:]:
            # (the purpose questions come before any route: they name both)
            if got.get("role") == "assistant" and not {ANS, C, P, PC} & set(steps):
                assert not CFD_WORDS.search(str(got["content"])), got["content"]


@pytest.mark.asyncio
async def test_the_fea_plan_is_the_applications_when_the_answer_leaves_nothing_to_read(monkeypatch):
    world = await _run(monkeypatch, [("say", SHELL), ("stage", SHELL_DECL)], kept="shell")
    # RENDER FIRST: the stage's Proceed gets the plan without a model and without a question - static stress, the
    # analysis nobody named
    assert world.model.calls == 0
    assert world.session.messages[-1]["content"] == ap.PROCEED_ASK
    assert world.session.purpose == "structural" and world.session.mesh_engine
    assert "static" in world.session.request_txt.lower()
    assert ap.is_live(world.session.intake_gate.get("approval"))


@pytest.mark.asyncio
@pytest.mark.parametrize("said,decl", [("check this shell part for stress", REPAIR_SHELL_DECL)])
async def test_a_repair_only_plan_is_a_repair_plan_and_asks_nothing_a_mesh_needs(monkeypatch, said, decl):
    from meshpipeline.application.intake_brief import build_brief

    # (RENDER FIRST: words that say nothing of the simulation are answered by the intake's model, not a fixed
    # question - so the opening here says which path, and the plan after the stage still needs no model)
    world = await _run(monkeypatch, [("say", said), ("stage", decl)], kept="shell")
    assert world.model.calls == 0
    payload = world.session.intake_gate["approval"]["payload"]
    assert payload["repair_goal"] == "standalone"
    assert "No mesh is made" in world.session.request_txt and world.session.intake_patches in ([], None)
    # nothing after the confirmation asks about flow, openings, labels or the analysis
    msgs = world.session.messages
    at = [FS.step_of(m["content"]) for m in msgs].index((C,))
    after = [str(m["content"]) for m in msgs[at + 1:] if m.get("role") == "assistant"]
    # ...and the plan's own line asks for no mesh requirements: it is the repair's
    assert after == [ap.REPAIR_PROCEED_ASK], after
    assert "mesh" not in ap.REPAIR_PROCEED_ASK.lower()
    assert FS.step_of(ap.REPAIR_PROCEED_ASK) == (PL,)
    assert flow.plan_line(msgs) == ap.REPAIR_PROCEED_ASK and flow.plan_line() == ap.PROCEED_ASK
    # the card is a repair plan: what we check, what we may change, when a change waits, what you get
    brief = build_brief(world.session)
    assert brief["repair_goal"] == "standalone"
    assert [r["label"] for r in brief["repair_plan"]] == ["What we'll check", "What we may change", "Review",
                                                          "You get"]
    assert "0.1 mm" in brief["repair_plan"][2]["text"]


def test_a_repair_only_run_is_accepted_in_the_repairs_own_words():
    said = ap.accepted_line("part.step", "j-1", {"goal": "standalone"})
    assert said == "We'll repair your CAD and give you a fixed STEP file. File: part.step." and "j-1" not in said
    assert "mesh" not in said.lower()
    assert ap.accepted_line("part.step", "j-1", {"goal": "meshing"}) == "Started the mesh of part.step."
    assert ap.accepted_line("part.step", "j-1", None) == "Started the mesh of part.step."


def test_the_repair_plan_says_when_a_change_waits_and_follows_the_auto_accept_choice():
    from meshpipeline.application.intake_brief import auto_accept_of, repair_plan_rows

    assert "wait for your approval" in repair_plan_rows()[2]["text"]
    assert "without asking" in repair_plan_rows(auto_accept=True)[2]["text"]
    bypass = SimpleNamespace(messages=[{"role": "assistant", "content": f"{REPAIR_INTERNAL_DECL} Repairs are "
                                        "accepted without review (auto_accept_repairs)."}])
    assert auto_accept_of(bypass) is True
    assert auto_accept_of(SimpleNamespace(messages=[{"role": "assistant", "content": REPAIR_INTERNAL_DECL}])) is False


@pytest.mark.asyncio
async def test_a_changed_analysis_is_the_one_the_new_plan_carries(monkeypatch):
    world = await _run(monkeypatch, [("say", SHELL), ("stage", SHELL_DECL), ("say", "Static stress"),
                                     ("say", "make it buckling")], kept="shell")
    assert world.session.domain == "Bracket Buckling FEA"
    assert "buckling analysis" in world.session.request_txt
    assert world.session.messages[-1]["content"].startswith("Changed from the last summary")
    # CFDREQ-37: the typed analysis is said back before the plan line (the code's sentence: no model here)
    assert "\n\nOkay, a buckling analysis.\n\n" + ap.PROCEED_ASK in world.session.messages[-1]["content"]


@pytest.mark.asyncio
async def test_a_change_of_analysis_after_the_stage_opens_the_stage_again(monkeypatch):
    # clean-out rule 3: Opus reads the words and opens the part check again itself (its reopen_part_check)
    from meshpipeline.engineer.ws_tools import study_lead as T
    world = await _opus_world(monkeypatch, [("say", "FEA"), ("stage", FEA_DECL)])
    opus = world.opus
    opus.turn = lambda s, text: T.reopen_part_check(
        s, {"said": text, "why": "the mesh is for CFD", "analysis": "internal_cfd"})
    sent = await world.say("actually it is CFD, air flowing through it")
    assert sent.reply_later and world.restaged == 0 and opus.said["opens"] is True
    out = await opus.poll()
    assert out["restage"] is True and world.restaged == 1 and world.model.calls == 0
    # (R6/R19: no line of ours is put beside Opus's own reply - Opus says it opens again; nothing asked in chat)
    assert "then" not in out and not any(m.get("content") == gh.HOLD_REPLY for m in world.session.messages)
    assert not flow.latest_declaration(world.session.messages)     # the old confirmation is withdrawn
    assert pm.reading_for(world.session.messages).route == pm.ROUTE_FLOW


@pytest.mark.asyncio
@pytest.mark.parametrize("script,open_step,buttons,plan", [
    # RENDER FIRST: an FEA part's plan follows its stage at once - no analysis question in between
    ([("say", SHELL), ("stage", SHELL_DECL)], PL, False, True),
    ([("say", "FEA modal analysis of this shell"), ("stage", SHELL_DECL)], PL, False, True),
])
async def test_a_reload_mid_intake_serves_the_conversation_and_its_open_step(monkeypatch, script, open_step, buttons,
                                                                            plan):
    # the page restores an unfinished conversation from the history: its messages, the open step's
    # buttons, and the plan card when a plan stands (apps/console/public/static/js/main.js openSession, one drawing path)
    from meshpipeline.api.v1 import chat as chatmod
    world = await _run(monkeypatch, script, kept="shell")
    assert not EC.owns(world.session)
    history = await chatmod.get_chat_history(SID, owner_id="alice", organization_id="")
    assert FS.steps(history["messages"])[-1] == open_step
    assert bool(history["choices"]) is buttons
    assert (history["brief"] or {}).get("proceed_ask") == (ap.PROCEED_ASK if plan else None)
    assert history["job_id"] is None


@pytest.mark.asyncio
async def test_a_repair_only_plan_cards_proceed_line_is_the_one_the_chat_said(monkeypatch):
    # the console finds the plan line in the chat by the card's proceed_ask (apps/console/public/static/js/render/stage.js): both are the
    # repair's, and a yes or a hedge at the plan is answered with it too
    from meshpipeline.agents.intake import message as msgmod
    from meshpipeline.api.v1 import chat as chatmod
    world = await _run(monkeypatch, [("say", SHELL), ("stage", REPAIR_SHELL_DECL)], kept="shell")
    history = await chatmod.get_chat_history(SID, owner_id="alice", organization_id="")
    assert (history["brief"] or {}).get("proceed_ask") == ap.REPAIR_PROCEED_ASK
    assert world.session.messages[-1]["content"] == ap.REPAIR_PROCEED_ASK
    assert msgmod._plan_line(world.session.messages) == ap.REPAIR_PROCEED_ASK
    assert ap.ends_with_proceed_ask("Changed: x.\n\n" + ap.REPAIR_PROCEED_ASK)
    assert ap.ends_with_proceed_ask(ap.PROCEED_ASK) and not ap.ends_with_proceed_ask("Proceed?")


def test_the_plan_line_follows_a_goal_changed_in_the_chat_like_the_card_does():
    # the card reads the submitted plan's repair_goal before the stage's (intake_brief.repair_goal_of): so does the line
    repair_stage = [{"role": "assistant", "content": REPAIR_INTERNAL_DECL}]
    mesh_stage = [{"role": "assistant", "content": INTERNAL_DECL}]
    assert flow.plan_line(mesh_stage, {"repair_goal": "standalone"}) == ap.REPAIR_PROCEED_ASK
    assert flow.plan_line(repair_stage, {"repair_goal": "meshing"}) == ap.PROCEED_ASK
    assert flow.plan_line(repair_stage, {}) == ap.REPAIR_PROCEED_ASK
    assert flow.plan_line(mesh_stage, None) == ap.PROCEED_ASK


@pytest.mark.asyncio
async def test_a_spec_pasted_early_is_kept_word_for_word_on_the_plan(monkeypatch):
    first = "FEA shell mesh. Spec: 2 mm elements near the 4 bolt holes, 5 kN on the tab"
    spec = "Static stress. Spec: 2 mm elements near the 4 bolt holes, 5 kN on the tab"
    # (the first message is Opus's to read, as every first message on an upload: the spec said on the kept route is
    # the next one)
    world = await _run(monkeypatch, [("say", first), ("say", spec), ("stage", SHELL_DECL)], kept="shell")
    assert [n["text"] for n in un.clean(world.session.user_notes)][-1:] == [spec]


@pytest.mark.asyncio
async def test_words_at_the_plan_start_nothing_and_the_reply_points_to_proceed(monkeypatch):
    """ONLY THE CARD'S PROCEED STARTS ANYTHING (Areen, 18 Dec): "go", "yes", "looks good" at an FEA solid's plan start
    nothing - each is Opus's to answer (it points to Proceed on the card: its prompt, card_rule.PRESS_ONLY), never a
    word rule's; the press then starts the run."""
    world = await _opus_world(monkeypatch, [("say", "FEA"), ("stage", FEA_DECL)],
                              reply="Nothing has started: press Proceed on the card to build it.")
    opus = world.opus
    for words in ("Proceed", "yes", "okay go", "looks good"):
        await world.say(words)
        got = await opus.poll()
        assert not world.dispatched, words
        assert opus.asked[-1]["text"] == words and "Proceed" in got["reply"], (words, got)
    await world.press()
    assert world.dispatched


@pytest.mark.asyncio
async def test_the_plan_card_carries_its_proceed_and_the_history_never_shows_the_stages_turn(monkeypatch):
    import time as _time

    from meshpipeline.api.v1 import chat as chatmod
    world = await _opus_world(monkeypatch, [("say", "FEA"), ("stage", FEA_DECL)])
    opus_plan_up(_time.time())               # (the plan is on the card from Opus's turn)
    brief = await chatmod._brief(world.session, "alice")
    assert brief == chatmod.opus_brief()     # (Opus's part: the one live card carries the Proceed, the brief nothing)
    assert gh.CONTINUE_TEXT in [m["content"] for m in world.session.messages]   # the model still reads it
    history = await chatmod.get_chat_history(SID, owner_id="alice", organization_id="")
    assert gh.CONTINUE_TEXT not in [m["content"] for m in history["messages"]]
    assert history["card"]["kind"] == "plan" and history["card"]["button"] == "Proceed"


@pytest.mark.asyncio
async def test_the_stage_turn_needs_no_model_so_a_model_failure_cannot_silence_it(monkeypatch):
    world = await _run(monkeypatch, [("say", SHELL), ("stage", SHELL_DECL)], bad="fails", kept="shell")
    assert world.errors == [] and FS.steps(world.session.messages) == [P, ANS, C, PL]


def test_the_stage_turn_is_the_applications_in_every_reader():
    assert un.system_written(gh.CONTINUE_TEXT) and gh.CONTINUE_TEXT in un.SYSTEM_TURNS
    assert flow.plain_step_answer(gh.CONTINUE_TEXT)


def test_every_application_step_has_one_fixed_line():
    assert gh.WAIT_REPLY == gh.HOLD_REPLY == gh.FEA_WAIT_REPLY
    assert gh.HOLD_REPLY.endswith(pm.FEA_HOLD)
    assert FS.step_of(ap.PROCEED_ASK) == (PL,)
    assert FS.step_of("Changed from the last summary: analysis.\n\n" + ap.PROCEED_ASK) == (PL,)
    assert FS.step_of("A short answer.\n\n" + pm.ANALYSIS_QUESTION) == (ANS, A)
    assert FS.step_of("A short answer.\n\n" + pm.DOMAIN_QUESTION) == (ANS, PC)
    assert FS.step_of(flow.FLOW_KIND_QUESTION) == (FK,)
    # render first (10 Dec): through or around is one plain sentence, no buttons; the old wording still reads as asked
    assert flow.FLOW_KIND_QUESTION == "Is the flow through it or around it?"
    assert pm.choices_for(flow.FLOW_KIND_QUESTION) == []
    assert FS.step_of("Is the flow through the inside or around the outside?") == (FK,)
    assert pm.choices_for("A short answer.\n\n" + pm.ANALYSIS_QUESTION) == pm.choices_for(pm.ANALYSIS_QUESTION)


# ------------------------------------------------------------------------- through or around ----
#: WHAT THE MEASURING STEP READ, as the naming finds it: a straight convex bar with two flat ends - the fluid inside a
#: straight pipe, or a bar in a cross-flow; the flow-kind authority cannot tell (FLOW-2: undecided)
BAR = {"body_kind": "bar", "flow": "internal", "input_kind": "fluid-domain", "size_mm": [40.0, 40.0, 200.0],
       "openings": [{"id": 1, "role": "inlet", "normal": [0, 0, -1], "centroid_mm": [20, 20, 0], "diameter_mm": 40.0},
                    {"id": 2, "role": "outlet", "normal": [0, 0, 1], "centroid_mm": [20, 20, 200], "diameter_mm": 40.0}]}
THROUGH, AROUND = (send for _label, send in flow.FLOW_KIND_CHOICES)


def test_the_seam_reads_the_record_only_once_the_naming_has_landed(monkeypatch):
    from meshpipeline.application import flow_kind as fk
    from meshpipeline.application import geometry_check as gc
    facts = {**BAR, "flow_kind": fk.decide(BAR)}
    for stored, seen in (({"status": "scouted", "named": False, "facts": facts}, False),
                         ({"status": "ready", "named": True, "facts": facts}, True),
                         ({"status": "ready", "named": True, "facts": {**facts, "check_mode": "thermal"}}, False),
                         ({}, False)):
        monkeypatch.setattr(gc, "read_check", lambda sid, s=stored: s)
        assert bool(flow.geometry_flow_facts(str(SID))) is seen, stored
    # a question about the flow states nothing
    assert flow.stated_flow_kind(facts, [{"role": "user", "content": "is the flow through it?"}]) is None
    assert flow.stated_flow_kind(facts, [{"role": "user", "content": THROUGH}])["kind"] == "internal"
    assert flow.stated_flow_kind({}, [{"role": "user", "content": THROUGH}]) is None


def test_the_flow_kind_question_is_one_string_and_its_buttons_are_the_users_stated_words():
    from meshpipeline.application import flow_kind as fk
    assert flow.FLOW_KIND_QUESTION is fk.QUESTION
    assert [fk.words_reading(send).kind for _l, send in flow.FLOW_KIND_CHOICES] == ["internal", "external"]
    assert all(fk.words_reading(send).tier == "said" for _l, send in flow.FLOW_KIND_CHOICES)
