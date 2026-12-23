# ruff: noqa: F811 - the fixture `route` is imported from the harness
# Responsibility: Areen's item (live walks, 20 Dec, sessions 292172ad and b18633c2): pressing a card's Proceed never
#   puts "Proceed", or any words the user did not type, into the conversation as their message - not in the chat
#   history (the session's messages), not in what Opus is handed as their words, not in the engineer record's list of
#   what they said (the quote check). The press is the consent, recorded on the card; the run still starts. One test per
#   source: the plan press (message.arm_for_press, at the plan step and before it), a card_press._say press (a study),
#   the send-back press (api/v1/simulation, tested in tests/unit/api/test_older_routes_sendback_opus.py), and the
#   engineer's build turn a press starts (engines/fea_engineer.build_turn_input + engineer/session.turn `pressed`).
# Boundaries: the harness of test_study_lead_proceed_route (the REAL chat route, card record, card press and message
#   authority; the database, Opus's turn and the queue behind the approval authority are faked).
from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

from tests._geometry_support import source_ref, source_row

import meshpipeline.application.study_service as SS
from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import message as msg
from meshpipeline.application import engineer_chat as EC
from meshpipeline.engines import fea_engineer as FE

from .test_study_lead_proceed_route import JOB, SID, _study, plan_up, route  # noqa: F401

STEP = source_ref(owner_id="alice", filename="bracket.step", source_id="22222222-2222-4222-8222-222222222222")


def _user_words(row) -> list[str]:
    return [str(m.get("content")) for m in row.messages if isinstance(m, dict) and m.get("role") == "user"]


async def test_the_plan_cards_press_starts_the_run_and_writes_no_user_message(route):
    before = _user_words(route.repo.row)
    plan_up()
    got = await route.press()
    assert route.jobs == [SID] and got.job_id == JOB, "the press did not start the run"
    assert _user_words(route.repo.row) == before, "the press was written as the user's message"
    assert not [m for m in route.repo.row.messages if m.get("role") == "user" and m.get("content") == "Proceed"]
    # the press itself re-armed the plan it dispatched: a new id and expiry, the press's time recorded, and a summary
    # withdrawn later is answerable by the user's next typed message
    plan = route.repo.row.intake_gate["approval"]
    assert plan["id"] != "a1" and plan.get("pressed_at") and plan["rearmed_count"] == 1
    assert plan["expected_confirmation_msg_count"] == len(before) + 1


async def test_a_press_before_the_plan_step_makes_the_record_and_writes_no_user_message(monkeypatch):
    # (no intake approval yet: the press makes the record of the plan Opus made from the route it set)
    from meshpipeline.application import geometry_materializer as GM
    said = [{"role": "user", "content": "FEA please"}, {"role": "assistant", "content": "Here is the plan."}]
    row = SimpleNamespace(id=SID, owner_id="alice", job_id=None, purpose="", messages=list(said),
                          geometry_source=source_row(STEP), intake_gate={}, intake_patches=[], dimensionality="")

    class Repo:
        async def get_for_update(self, db, sid):
            return row

        async def get_for_owner(self, db, sid, owner, organization_id=None):
            return row

        async def append_message(self, db, sid, role, text, extra=None):
            row.messages.append({"role": role, "content": text, **dict(extra or {})})

        async def set_intake_gate(self, db, sid, gate):
            row.intake_gate = gate

        async def set_purpose(self, db, sid, v):
            return None

        set_dimensionality = set_input_kind = set_intake_patches = set_purpose

    @asynccontextmanager
    async def db():
        class _D:
            async def commit(self):
                return None
        yield _D()

    async def no_run(db, **kw):
        return None

    async def ref(db, session, owner):
        return STEP
    kept = []

    async def keep(inbound, db, *, messages, **kw):
        kept.append([m.get("content") for m in messages])
        return []
    monkeypatch.setattr(EC, "early_route", lambda s: EC.EARLY_FEA)
    monkeypatch.setattr(GM, "source_ref_for_session", ref)
    monkeypatch.setattr(msg, "_last_run", no_run)
    monkeypatch.setattr(msg, "keep_asks_since_run", keep)
    why, held = await msg.arm_for_press(SID, "alice", session_repo=Repo(), db_factory=db,
                                        plan={"analysis": "fea", "mesher": "gmsh"})
    assert why == "" and held is row
    assert row.messages == said, "the press was written into the conversation"
    gate = row.intake_gate
    ok, why = ap.verify(gate["approval"], owner_id="alice", session_id=str(SID), selection=gate["selection"])
    assert ok, why


def test_the_asks_since_the_last_run_are_read_with_no_press_turn():
    # the run's id rides on the message the run started after (the plan's reply now, no "Proceed" turn); the last
    # message typed before the press is read too - no turn is "being answered" at a press
    messages = [{"role": "user", "content": "FEA please"},
                {"role": "assistant", "content": "Here is the plan.", "job_id": "run-1"},
                {"role": "user", "content": "how did it go?"},
                {"role": "user", "content": "make it finer around the holes"}]
    assert [m["content"] for _t, m in msg.asks_since_run(messages)] == ["how did it go?",
                                                                         "make it finer around the holes"]


async def test_a_studys_press_says_what_started_and_writes_no_user_message(route):
    before = _user_words(route.repo.row)
    plan_up()
    st = _study(route)
    got = await route.press()
    assert got.study_id == st and SS.get_study(st).status == "running", "the study's press did not start it"
    assert _user_words(route.repo.row) == before, "the press was written as the user's message"
    last = route.repo.row.messages[-1]
    assert last["role"] == "assistant" and last["content"].startswith("The study has started")


def test_the_build_turn_a_press_starts_tells_the_press_and_keeps_no_words():
    # with no words typed since the plan, on a part that was talked about: the press is told, never words of theirs
    assert FE.build_turn_input("", "\nfacts", chatted=True, first_words="Mesh this part for FEA.") == \
        ("", FE.PRESSED_TOLD + "\nfacts")
    # words typed for the run are theirs alone; the run's facts are code's text, told in the fact slot (wave 12)
    assert FE.build_turn_input("finer at the holes", "\nfacts", chatted=True, first_words="x") == \
        ("finer at the holes", "facts")
    # a check's refusal handed back is told the same way, with or without words - never as the user's words, and
    # never as a press nobody made
    assert FE.build_turn_input("finer", "\nfacts", chatted=True, first_words="x", back="[refused]") == \
        ("finer", "[refused]\nfacts")
    assert FE.build_turn_input("", "\nfacts", chatted=True, first_words="x", back="[refused]") == \
        ("", "[refused]\nfacts")
    # a run nobody talked to is told the kind's first words as its job, never as words of the user's (wave 12)
    assert FE.build_turn_input("", "\nfacts", chatted=False, first_words="Mesh this part for FEA.") == \
        ("", FE.NO_CHAT_TOLD.format(job="Mesh this part for FEA.") + "\nfacts")


def test_the_turn_text_of_a_press_is_never_the_users_words():
    from meshpipeline.engineer import prompts as PR
    text = PR.turn_text("", None, False, None, pressed=FE.PRESSED_TOLD)
    assert PR.TURN_LEAD not in text and text.startswith("[Nobody typed this turn.] " + FE.PRESSED_TOLD)
    assert PR.turn_text("go finer", None, False, None, pressed=FE.PRESSED_TOLD).startswith(PR.TURN_LEAD + "go finer")
    # with words, the app's text is told after them, marked as nobody's typing (wave 12 decision 1)
    both = PR.turn_text("go finer", None, False, None, pressed="\n[facts]")
    assert both.startswith(PR.TURN_LEAD + "go finer\n[The app tells this with their message; they did not type it.] "
                           "[facts]")


def test_the_send_back_press_and_the_apps_own_turns_reach_opus_as_told_never_as_typed(monkeypatch, tmp_path):
    # (api/v1/simulation._to_opus asks with pressed=True: the talk turn tells its text as a fact, engineer/session.talk
    # `pressed`; a turn the app queued by kind is the same; a typed message stays the user's words)
    from .test_chatflow_turns import World
    world = World(monkeypatch, tmp_path)
    world.reading = "done"
    seen = {}

    async def talk(here, **k):
        seen[k["text"]] = k["nobody_typed"]
        return "ok", "", None, False
    monkeypatch.setattr(world.EC, "_talk", talk)
    world.EC.ask(world.session, owner_id="alice", text="[They pressed Proceed on a change card]", pressed=True)
    world.EC.ask(world.session, owner_id="alice", text="make it finer")
    world.EC.ask(world.session, owner_id="alice", text=world.EC.PART_READ_TEXT, kind=world.EC.PART_READ_KIND)
    world.work()
    assert seen == {"[They pressed Proceed on a change card]": True, "make it finer": False,
                    world.EC.PART_READ_TEXT: True}


def test_what_the_app_did_for_a_message_goes_to_the_turn_apart_from_the_users_words(monkeypatch, tmp_path):
    # (api/v1/chat._told: the part check opened again - ask keeps it in the turn's slot, never joined to the text)
    from .test_chatflow_turns import World
    world = World(monkeypatch, tmp_path)
    world.reading = "done"
    seen = []

    async def talk(here, **k):
        seen.append((k["text"], k["told"]))
        return "ok", "", None, False
    monkeypatch.setattr(world.EC, "_talk", talk)
    world.EC.ask(world.session, owner_id="alice", text="make it finer", told="[the part check is open again]")
    world.work()
    assert seen == [("make it finer", "[the part check is open again]")]
