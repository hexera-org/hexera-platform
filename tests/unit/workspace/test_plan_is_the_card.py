# Responsibility: Verify THE CARD IS THE ONE PLAN (Areen, 22 Dec: "if Opus interprets your message and you say internal flow or
#   external flow, it will make the card either for internal flow or external flow"): a message that means another
#   analysis makes the part's one card that kind of card in the same turn, and Proceed gives the run what that revision of
#   the card says - whatever the part check guessed, an earlier plan set or a failed run left on the session.
# Boundaries: real: Opus's session with its tools (engineer/session, recorded model replies), the turn that binds it
#   (engineer_chat._talk), the plan's record, the part check's drawing of it, the card's routes, the press and the approval
#   record. The harness of test_live_card_rule stands in for the database row and the queue behind the approval. The part
#   is a tube made here, read by the real reader; which holes it has is given as the check measures them.
# ruff: noqa: F811 - the fixtures `live` and `route` are imported from the harness
from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from tests.unit.engineer.recorded import Recorded, checker_passes, reply
from tests.unit.said_route import said_route

from meshpipeline.agents.intake import approval as ap
from meshpipeline.api.v1 import chat_card
from meshpipeline.application import card_part as CARD
from meshpipeline.application import card_press as CP
from meshpipeline.application import card_rule as CR
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import engineer_part
from meshpipeline.application import geometry_check as gc
from meshpipeline.application import geometry_confirmation as CONF
from meshpipeline.application import plan_record as PLAN
from meshpipeline.contracts.workspace import LiveCard

from .test_live_card_rule import live  # noqa: F401
from .test_study_lead_proceed_route import SID, route  # noqa: F401

R_OUT, R_IN, LENGTH = 20.0, 15.0, 200.0
AROUND, THROUGH, STRESS = "the air goes round it", "water goes through it", "I need the stress in it"
SHEET, PLANE, FLOW_2D = "stress in it as thin sheet, 5 mm wall", "just its section, stress in 2D", "air round its section only, in 2D"


def _facts(guess: str, roles=("inlet", "outlet")) -> dict:
    """The tube as the check measures it, with the flow and the roles it would guess."""
    hole = {"shape": "circle", "diameter_mm": 2 * R_IN}
    return {"body_kind": "bar", "flow": guess, "input_kind": "body-surface", "scale_to_m": 0.001, "unit": "mm",
            "size_mm": [2 * R_OUT, 2 * R_OUT, LENGTH], "seed_point_mm": [0, 0, LENGTH / 2], "notes": [],
            "openings": [{**hole, "id": 1, "role": roles[0], "normal": [0, 0, -1], "centroid_mm": [0, 0, 0]},
                         {**hole, "id": 2, "role": roles[1], "normal": [0, 0, 1], "centroid_mm": [0, 0, LENGTH]}]}


@pytest.fixture(scope="module")
def tube(tmp_path_factory):
    import gmsh
    path = tmp_path_factory.mktemp("tube") / "tube.step"
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        a = gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, LENGTH, R_OUT)
        b = gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, LENGTH, R_IN)
        gmsh.model.occ.cut([(3, a)], [(3, b)])
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    return path


@pytest.fixture
def chat(live, tube, tmp_path, monkeypatch):
    """One conversation about the tube: say(words, *model rounds) is a turn, press() the card's Proceed."""
    import meshpipeline.application.geometry_materializer as GM
    here = tmp_path / "chat"
    here.mkdir()
    repo, unit = live.repo, {"unit": "mm", "scale_to_metres": 0.001}
    row = repo.row
    row.job_id, row.purpose, row.intake_gate, row.request_txt, row.input_kind = None, "", {}, "", ""
    row.messages, row.dimensionality = [], ""

    async def put_messages(db, sid, value):
        repo.row.messages = value
    monkeypatch.setattr(repo, "set_messages", put_messages, raising=False)
    monkeypatch.setattr(engineer_part, "bound_unit", lambda sid: dict(unit))
    monkeypatch.setattr(engineer_part, "_upload", lambda sid, source: str(tube))
    from meshpipeline.contracts.geometry_source import GeometrySourceRef
    ref = GeometrySourceRef.from_payload({
        "source_id": str(row.geometry_source_id), "owner_id": "alice", "object_key": "geometry/tube.step",
        "sha256": "0" * 64, "size_bytes": 10, "original_filename": "tube.step", "suffix_hint": ".step",
        "detected_format": "step"})

    async def uploaded(db, session, owner_id):
        return ref
    monkeypatch.setattr(GM, "source_ref_for_session", uploaded)
    #: what is stood in for: the model, which plays these rounds back
    model = SimpleNamespace(rounds=[], last=None)

    def engineer(*a):
        model.last = Recorded(model.rounds)
        return model.last
    monkeypatch.setattr("meshpipeline.engineer.ports.router_engineer", engineer)
    monkeypatch.setattr("meshpipeline.engineer.ports.router_checker", lambda *a: checker_passes())

    def check(facts):
        """The part check's own file, as a finished naming leaves it: measured, with its guess."""
        vision = {"part": "a tube", "openings": [], "confidence": 0.9}
        gc._store_json(gc.check_object_key(str(SID), "scout.json"), {
            "status": "ready", "named": True, "written_at": 1.0, "facts": copy.deepcopy(facts), "vision": vision,
            "proposal": gc._proposal(copy.deepcopy(facts), vision, words="", opus={}), "purpose_text": "",
            "opus_stage": {}, "snapshots": []})

    async def say(words, *rounds):
        row.messages.append({"role": "user", "content": words})
        model.rounds = list(rounds)
        route = EC.turn_route(row)
        EC.mark_early(str(SID), route)
        purpose, flow = EC._route_now(str(SID), EC.purpose_of(row), EC.flow_of(row) or None)
        got = await EC._talk(here, session_id=str(SID), owner_id="alice", text=words, faces=[], source=None,
                             purpose=purpose, flow=flow)
        assert model.last.replies == [], "Opus did not get to its reply"
        from meshpipeline.engineer import record as REC
        REC.save(here, str(SID))                       # (as the worker does after each turn: engineer_chat.run_talk)
        return got[0]

    async def press():
        got = await live.press()
        assert live.jobs, got
        return json.loads(json.dumps(row.intake_gate["approval"]["payload"]))

    def failed_run():
        """The run ended without a mesh: the session is free again, everything that run was given still on it."""
        row.job_id = None
        live.jobs.clear()
        CR.withdraw(str(SID))

    async def save(ops):
        card = await live.card()
        return await chat_card.save_card(SID, chat_card.SaveIn(id=card["id"], revision=card["revision"], ops=ops),
                                         owner_id="alice", organization_id="")
    return SimpleNamespace(say=say, press=press, card=live.card, check=check, failed_run=failed_run, row=row, save=save,
                           live=live, model=model)


def _sets(analysis, words):
    return reply(("set_route", {"said": words, "why": "what they said the flow does", "analysis": analysis}))


def _plan(text):
    return reply(("reply", {"message": f"Here is the plan. {text}", "plan": text}))


#: how far the far field reaches, in body lengths
FAR = {"upstream": 4, "downstream": 9, "sides": 3, "top": 2.5}


def lies(direction="+z", up="+y", on=False):
    """How the flow meets the tube, as Opus sets it in every plan round a part."""
    seen = {"from": "derived", "how": "the tube's own length lies along the stream"}
    return reply(("set_flow", {"direction": direction, "sources": {"direction": seen}}),
                 ("set_ground", {"up": up, "on": on, "sources": {"up": seen, "on": seen}}),
                 ("set_domain", {"unit": "lengths", **FAR, "sources": dict.fromkeys(FAR, seen)}))


def around(words=AROUND):
    return [_sets("external_cfd", words), lies(), _plan("Hexahedra round the tube.")]


def through(words=THROUGH, **openings):
    return [_sets("internal_cfd", words),
            reply(("set_stage_openings", {"said": words, "why": "in at one end, out at the other",
                                          **(openings or {"as_suggested": True})})),
            _plan("Hexahedra inside the tube.")]


def stress(words=STRESS):
    return [_sets("fea", words), _plan("Second-order tetrahedra.")]


def as_setting(analysis, words, kind, *engine, **more):
    """The same analysis with "Mesh as" set by Opus: a setting of that card, never a kind of its own."""
    return [_sets(analysis, words), *engine, reply(("set_mesh_as", {"as": kind, "where": ["all"], "why": "what they said", **more})),
            _plan("As they said.")]


def _keys(card):
    LiveCard.model_validate(card)
    return {r["key"] for r in card["form"]["settings"]}


def is_around(card, payload=None):
    keys = _keys(card)
    assert card["form"]["goal"]["flow"] == "external" and card["can_approve"], card["missing"]
    assert {"part.reference", "flow.direction", "ground", "domain.upstream", "domain.top"} <= keys
    assert not keys & {"part.opening", "part.file"}
    if payload is not None:
        rows = {r["key"]: r["value"] for r in card["form"]["settings"]}
        assert (payload["purpose"], payload["patches"], payload["input_kind"]) == ("external_cfd", [], "body-surface")
        assert payload["flow_axis"] == rows["flow.direction"]
        assert payload["requested_extents"] == {"upstream": rows["domain.upstream"], "lateral": rows["domain.sides"],
                                                "downstream": rows["domain.downstream"], "vertical": rows["domain.top"]}


def is_through(card, payload=None):
    keys = _keys(card)
    assert card["form"]["goal"]["flow"] == "internal" and card["can_approve"], card["missing"]
    assert "part.opening" in keys and not keys & {"part.reference", "flow.direction", "ground", "domain.upstream"}
    if payload is not None:
        roles = {r["where"][0]: r["value"] for r in card["form"]["settings"] if r["key"] == "part.opening"}
        file = next(r["value"] for r in card["form"]["settings"] if r["key"] == "part.file")
        assert payload["purpose"] == "internal_cfd" and payload["input_kind"] == file
        ports = [p["type"] for p in payload["patches"] if p["type"] != "wall"]
        assert sorted(ports) == sorted(roles.values()) == ["inlet", "outlet"]
        assert not [k for k in ("flow_axis", "reference_length_m", "requested_extents") if payload.get(k)]


def is_fea(card, payload=None):
    assert card["form"]["goal"]["analysis"] == "fea" and card["can_approve"], card["missing"]
    assert not {k for k in _keys(card) if k.startswith(("domain.", "flow.")) or k in ("part.flow", "part.opening",
                                                                                       "part.reference", "ground")}
    if payload is not None:
        assert (payload["purpose"], payload["patches"], payload["mesh_engine"]) == ("structural", [], "gmsh")


def _set_as(is_kind, value):
    def check(card, payload=None):
        is_kind(card, payload)
        assert {r["value"] for r in card["form"]["settings"] if r["key"] == "mesh_as"} == {value}
        assert [c["as"] for c in run_commands() if c["op"] == "mesh_as"] == [value]
    return check


def run_commands():
    """The commands a run starts from: the conversation's record, restored as the run's own drive restores it."""
    import tempfile
    from pathlib import Path

    from meshpipeline.engines.fea_engineer import REC
    with tempfile.TemporaryDirectory() as at:
        assert REC.restore(str(SID), Path(at))
        return json.loads((Path(at) / "session.json").read_text())["controls"]


KIND = {"external": (around, is_around), "internal": (through, is_through), "fea": (stress, is_fea),
        "sheet": (lambda w=SHEET: as_setting("fea", w, "thin_sheet", thickness_mm=5.0,
                                                    sources={"thickness_mm": {"from": "user", "quote": "5 mm wall"}}), _set_as(is_fea, "thin_sheet")),
        "plane": (lambda w=PLANE: as_setting("fea", w, "plane_stress"), _set_as(is_fea, "plane_stress")),
        "flow_2d": (lambda w=FLOW_2D: as_setting("external_cfd", w, "flow_2d", lies("+x"), reply(("set_engine", {
            "engine": "cfmesh", "meaning": w, "why": "2D is its own"}))), _set_as(is_around, "flow_2d"))}
WORDS = {"external": AROUND, "internal": THROUGH, "fea": STRESS, "sheet": SHEET, "plane": PLANE, "flow_2d": FLOW_2D}


# ------------------------------------------------------------------------------------- said once: whatever was guessed
@pytest.mark.parametrize("guess", ["external", "internal"])
@pytest.mark.parametrize("said", list(KIND))
async def test_what_was_said_is_the_card_and_the_run_whatever_the_check_guessed(chat, said, guess):
    chat.check(_facts(guess))
    rounds, is_kind = KIND[said]
    await chat.say(WORDS[said], *rounds())
    card = await chat.card()
    is_kind(card)
    is_kind(card, await chat.press())


# ------------------------------------------------------------------------------------ then another: the same one card
@pytest.mark.parametrize("ran", [False, True], ids=["before-a-run", "after-a-failed-run"])
@pytest.mark.parametrize(("first", "then"), [("internal", "external"), ("external", "internal"), ("fea", "external"),
                                             ("internal", "fea"), ("fea", "internal"), ("external", "fea"),
                                             ("fea", "sheet"), ("sheet", "internal"), ("plane", "external"),
                                             ("external", "flow_2d"), ("flow_2d", "sheet")])
async def test_actually_it_is_another_changes_the_card_in_that_turn_and_back(chat, first, then, ran):
    chat.check(_facts("internal" if "internal" in (first, then) else "external"))
    ids = set()
    for kind in (first, then, first):
        rounds, is_kind = KIND[kind]
        words = f"actually {WORDS[kind]}"
        await chat.say(words, *rounds(words))
        card = await chat.card()
        is_kind(card)
        ids.add(card["id"])
        if ran:
            is_kind(card, await chat.press())
            chat.failed_run()
    if not ran:
        assert len(ids) == 1                                  # (one card that changes, never a second)
        is_kind(card, await chat.press())


# ----------------------------------------------------------------------------------------------- what the card lacks
async def test_a_flow_through_with_no_outlet_says_so_before_proceed_and_nothing_starts(chat):
    chat.check(_facts("external", roles=("inlet", "inlet")))
    await chat.say(THROUGH, *through(openings=[{"id": 1, "role": "inlet"}]))
    card = await chat.card()
    assert not card["can_approve"] and "outlet" in card["missing"] and card["missing_row"] == CARD.OPENING
    values = {r["where"][0]: r["value"] for r in card["form"]["settings"] if r["key"] == "part.opening"}
    assert values == {"1": "inlet", "2": ""}                  # (the check's guess is shown as no choice of anyone's)
    got = (await chat.save([{"op": "set", "key": "part.opening", "where": ["2"], "value": "outlet"}])).card
    assert got.can_approve and got.id == card["id"] and got.revision > card["revision"]
    is_through(got.model_dump(mode="json"), await chat.press())


async def test_the_flow_changed_on_the_card_waits_for_opus_s_plan_and_nothing_old_can_start(chat):
    chat.check(_facts("external"))
    await chat.say(AROUND, *around())
    got = (await chat.save([{"op": "set", "key": "part.flow", "value": "internal"}])).card
    assert not got.can_approve and PLAN.analysis(PLAN.read(str(SID))) == PLAN.INTERNAL
    assert got.missing == CARD.PLAN_OF_OTHER.format(had=PLAN.WHAT[PLAN.EXTERNAL], now=PLAN.WHAT[PLAN.INTERNAL])
    (asked,) = chat.live.asked
    assert asked["kind"] == CARD.REPLAN_KIND
    await chat.say(THROUGH, *through()[1:])
    card = await chat.card()
    is_through(card, await chat.press())


async def test_what_was_set_for_a_flow_around_never_comes_back_with_it(chat):
    """A direction and a length are that plan's: the next flow around the part starts from what is measured."""
    chat.check(_facts("external"))
    await chat.say(AROUND, *around())
    first = {r["key"]: r["value"] for r in (await chat.card())["form"]["settings"]}
    saved = (await chat.save([{"op": "set", "key": "part.reference", "value": 77.0},
                              {"op": "set", "key": "flow.direction", "value": "-y"},
                              {"op": "set", "key": "domain.upstream", "value": 9}])).card.model_dump(mode="json")
    payload = await chat.press()
    is_around(saved, payload)
    assert (payload["flow_axis"], payload["reference_length_m"]) == ("-y", pytest.approx(0.077))
    assert payload["requested_extents"]["upstream"] == 9
    chat.failed_run()
    await chat.say(THROUGH, *through())
    await chat.say(AROUND, *around())
    card = await chat.card()
    assert {r["key"]: r["value"] for r in card["form"]["settings"]} == first
    payload = await chat.press()
    is_around(card, payload)
    assert not payload.get("reference_length_m")


def _ports(payload):
    return {p["name"]: p for p in payload["patches"] if p["type"] != "wall"}


@pytest.mark.parametrize("theirs", [False, True], ids=["opus_set_it", "the_user_set_it"])
async def test_the_openings_opus_put_a_run_on_are_the_next_card_s_and_never_over_the_user_s_own(chat, theirs):
    """In a run Opus corrects the openings (fix_openings): one resized where it is, one moved, a hole closed. The next
    plan is made from what the mesh was made with - except what the user set themselves, which stays."""
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    chat.check(_facts("internal"))
    await chat.say(THROUGH, *through())
    if theirs:
        SI.user_openings(str(SID), [{"id": 2, "role": "outlet"}], 0.001)
    before = (await chat.press())["patches"]
    first, last = (next(p for p in before if p["type"] == t) for t in ("inlet", "outlet"))
    moved = [0.0, 80.0, 90.0]
    after = [{**first, "diameter_mm": 12.0}, {**last, "near_mm": moved, "diameter_mm": 8.0},
             *(p for p in before if p["type"] == "wall")]
    SI.run_openings(str(SID), before, after, [{"at_mm": [0.0, -80.0, 50.0], "diameter_mm": 3.0}])
    assert not SI.openings_due(SI._stage(str(SID))[0])
    chat.failed_run()

    await chat.say("again", _plan("Hexahedra inside the tube."))
    card = await chat.card()
    is_through({**card, "form": {**card["form"], "settings": [
        r for r in card["form"]["settings"] if r["key"] != "part.opening" or r["value"] != "not_an_opening"]}})
    ports = _ports(await chat.press())
    assert set(ports) == {first["name"], last["name"]}
    assert ports[first["name"]]["diameter_mm"] == 12.0 and ports[first["name"]]["near_mm"] == first["near_mm"]
    assert ports[last["name"]] == (last if theirs else {**last, "near_mm": moved, "diameter_mm": 8.0})
    shut = [h for h in CONF.confirmed_closed_holes(str(SID)) if h["near_mm"] == [0.0, -80.0, 50.0]]
    assert [h["diameter_mm"] for h in shut] == [3.0]


# -------------------------------------------------------------------------------- the next run, from the last one's card
@pytest.fixture
def run(chat, monkeypatch):
    """The press's run as the database has it: go(status) makes the session hold it, going or over."""
    from meshpipeline.persistence.repositories.job_repository import JobRepository

    from .test_study_lead_proceed_route import JOB
    now = {"status": ""}

    async def job(self, db, job_id):
        return SimpleNamespace(id=job_id, status=now["status"], final_result=None, started_at=1.0)
    monkeypatch.setattr(JobRepository, "get_internal", job)

    def go(status):
        now["status"] = status
        if status in ("queued", "running"):
            chat.row.job_id = JOB
        chat.live.jobs.clear()
    return go


async def _change(card):
    return (await chat_card.change_card(SID, chat_card.ChangeIn(id=card["id"], revision=card["revision"]),
                                        owner_id="alice", organization_id="")).card


@pytest.mark.parametrize("ended", ["success", "failed", "cancelled"])
async def test_after_a_run_its_card_and_the_openings_on_the_part_are_changed_for_the_next_one(chat, run, ended, monkeypatch):
    """The run's own card, once its run is over: Change makes the same plan wait again, with what the run put right on
    the openings; an opening changed, added and taken away on the part and a row changed on the card are the next run."""
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    chat.check(_facts("internal"))
    await chat.say(THROUGH, *through())
    first = _ports(await chat.press())
    run("running")
    going = await chat.card()
    assert going["state"] == "approved" and not going["can_change"]
    with pytest.raises(HTTPException) as no:
        await _change(going)
    assert no.value.status_code == 409 and no.value.detail["message"] == CP.RUN_GOING
    assert CR.front(str(SID))["state"] == CR.APPROVED and chat.row.job_id

    run(ended)
    over = await chat.card()
    assert over["state"] == "approved" and over["can_change"]
    said = len(chat.row.messages)
    back = await _change(over)
    assert back.state == "waiting" and back.id != over["id"] and back.can_approve and not back.can_change
    assert back.form.saved == LiveCard.model_validate(over).form.saved
    assert (await _change(over)).id == back.id                      # (a second click finds it back already)
    assert chat.row.job_id is None and not chat.live.jobs and len(chat.row.messages) == said

    # on the part: one taken away, one turned round, one added; on the card: a row
    inlet, outlet = (next(p for p in first.values() if p["type"] == t) for t in ("inlet", "outlet"))
    ids = {tuple(o["centroid_mm"]): o["id"] for o in _facts("internal")["openings"]}
    SI.user_openings(str(SID), [
        {"id": ids[tuple(inlet["near_mm"])], "gone": True}, {"id": ids[tuple(outlet["near_mm"])], "role": "inlet"},
        {"id": 9, "role": "outlet", "add": {"shape": "circle", "centroid_mm": [0.0, 20.0, 60.0], "normal": [0, 1, 0],
                                            "diameter_mm": 6.0}}], 0.001)
    mesher = next(r for r in (await chat.card())["form"]["settings"] if r["key"] == "mesher")
    other = next(a["value"] for a in mesher["allowed"] if a["value"] != mesher["value"])
    await chat.save([{"op": "set", "key": "mesher", "value": other}])
    made = await chat.press()
    ports = _ports(made)
    assert made["mesh_engine"] == other
    assert {tuple(p["near_mm"]): p["type"] for p in ports.values()} == {
        tuple(outlet["near_mm"]): "inlet", (0.0, 20.0, 60.0): "outlet"}


async def test_a_message_opus_was_stopped_on_is_said_before_the_card_starts_without_it(chat, monkeypatch):
    """The user stopped Opus on their newest message: the card says it may not have it, a press that never saw that starts
    nothing, and the user's Proceed on the card that says it starts it. A Save or a plan after it leaves nothing to say."""
    chat.check(_facts("internal"))
    await chat.say(THROUGH, *through())
    assert (await chat.card())["note"] == ""
    at = CR.front(str(SID))["at"]
    monkeypatch.setattr(EC, "owed", lambda sid: {"key": "k2", "status": EC.STOPPED, "since": at + 5.0})
    card = await chat.card()
    assert card["note"] == CP.OPUS_STOPPED and card["can_approve"] and not card["missing"]
    with pytest.raises(HTTPException) as no:
        await chat.live.press()
    assert no.value.detail["message"] == CP.OPUS_STOPPED and not chat.live.jobs
    assert no.value.detail["card"]["note"] == CP.OPUS_STOPPED and CR.front(str(SID))["state"] == CR.WAITING
    await chat_card.approve_card(SID, chat_card.PressIn(id=card["id"], revision=card["revision"], noted=True),
                                 owner_id="alice", organization_id="", plan="free")
    assert chat.live.jobs
    # (nobody typed the stopped turn: nothing of the user's is missing)
    from meshpipeline.application import chat_extras as CX
    monkeypatch.setattr(CX, "unasked", lambda sid, key: {"key": key})
    assert EC.stopped_on(str(SID)) == 0.0


async def test_a_save_after_the_stopped_message_leaves_nothing_to_say(chat, monkeypatch):
    chat.check(_facts("internal"))
    await chat.say(THROUGH, *through())
    at = CR.front(str(SID))["at"]
    monkeypatch.setattr(EC, "owed", lambda sid: {"key": "k2", "status": EC.STOPPED, "since": at + 0.001})
    assert (await chat.card())["note"] == CP.OPUS_STOPPED
    row = next(r for r in (await chat.card())["form"]["settings"] if r["key"] == "part.opening")
    got = await chat.save([{"op": "set", "key": "part.opening", "where": row["where"],
                            "value": "outlet" if row["value"] == "inlet" else "inlet"}])
    assert got.card.note == ""


async def test_a_session_from_before_the_record_keeps_what_it_was_confirmed_with(chat):
    chat.check(_facts("external"))
    chat.row.messages = said_route([{"role": "user", "content": THROUGH}], "internal_cfd")
    openings = [{**o, "role": r, "name": n} for o, r, n in zip(_facts("internal")["openings"], ("outlet", "inlet"),
                                                               ("hot out", "cold in"), strict=True)]
    gc._store_json(gc.check_object_key(str(SID), "confirmed.json"), {
        "flow": "internal", "input_kind": "body-surface", "openings": openings, "scale_to_m": 0.001})
    CARD.settle_record(chat.row)
    part = CARD.part_of(str(SID))
    assert part["analysis"] == PLAN.INTERNAL
    assert {p["name"]: p["type"] for p in CARD.run_of(None, part)["patches"]} == {
        "hot out": "outlet", "cold in": "inlet", "wall": "wall"}


async def test_the_older_intake_s_plan_is_never_what_opus_s_card_starts(chat):
    chat.check(_facts("internal"))
    await chat.say(AROUND, *around())
    chat.row.intake_gate = {"approval": {"id": "old", "status": ap.AWAITING, "payload": {
        "mesh_engine": "cfmesh", "purpose": "internal_cfd", "patches": [{"name": "inlet", "type": "inlet"}]}}}
    chat.row.intake_patches, chat.row.input_kind = [{"name": "inlet", "type": "inlet"}], "fluid-domain"
    is_around(await chat.card(), await chat.press())
    assert chat.row.intake_patches == [] and chat.row.input_kind == "body-surface"


async def test_mesh_as_changed_and_back_is_one_row_and_leaves_the_rest_of_the_card(chat):
    """Solid, then thin sheet, then 2D, then solid, each in a message of its own: one card, one "Mesh as" row, and the
    size said at the start still on it (Areen, 22 Dec: changing it must not reset the rest of the card)."""
    chat.check(_facts("external"))
    size = reply(("set_size", {"where": ["all"], "size_mm": 3.0, "sources": {"size_mm": {"from": "user", "quote": "3 mm"}}}))
    await chat.say(f"{STRESS}, 3 mm elements", _sets("fea", STRESS), size, _plan("Tetrahedra."))
    first = await chat.card()

    def shown(card):
        return {(r["key"], tuple(r["where"] or ())): r["value"] for r in card["form"]["settings"]}
    for kind in ("thin_sheet", "plane_stress", "solid"):
        await chat.say(f"make it {kind}", *as_setting("fea", kind, kind)[1:])
        card = await chat.card()
        assert card["id"] == first["id"] and [r["value"] for r in card["form"]["settings"] if r["key"] == "mesh_as"] == [kind]
        assert shown(card)[("size.base", ())] == 3.0
        assert [c["as"] for c in run_commands() if c["op"] == "mesh_as"] == [kind]
    assert shown(card) == shown(first)


@pytest.mark.parametrize("kind", ["thin_sheet", "mix", "plane_stress"])
async def test_from_the_words_through_the_card_to_the_mesh_of_a_real_part(chat, tmp_path, monkeypatch, kind):
    """The whole way, only the model's turns played back: the user says what to mesh it as, Opus sets it on the card, a
    size is changed on the card and saved, Proceed, and the run's own build on a real part is that mesh at the saved size."""
    from tests import shell_fixtures as sf
    from tests.unit.engineer.recorded import decide
    from tests.unit.engineer.test_engineer_live import _Run, _stage

    from meshpipeline.contracts import narration
    from meshpipeline.engines import fea_engineer as FE
    from meshpipeline.pipeline import opus_run as OR
    chat.check(_facts("external"))
    size = reply(("set_size", {"where": ["all"], "size_mm": 8.0, "sources": {"size_mm": {"from": "user", "quote": "8 mm"}}}))
    await chat.say(f"{STRESS}, 8 mm elements, {kind}", *as_setting("fea", STRESS, kind, size))
    row = next(r for r in (await chat.card())["form"]["settings"] if r["key"] == "mesh_as")
    assert row["value"] == kind and row["editable"]
    await chat.save([{"op": "set", "key": "size.base", "value": 5.0}])
    payload = await chat.press()

    async def asay(*a, **k):
        return True
    monkeypatch.setattr(narration, "asay", asay)
    monkeypatch.setattr("meshpipeline.pipeline.engine_select.say_chosen", asay)
    chat.model.rounds = [reply(("build", {})), reply(("look_views", {"show": ["iso"]}), decide("deliver")),
                         reply(("report", {"message": "Done."}))]
    ws = tmp_path / "ws"
    _stage(sf.write_step({"mix": sf.plate_with_boss}.get(kind, sf.plate_with_hole)(), tmp_path / "part.step"), ws)
    state = {"purpose": payload["purpose"], "session_id": str(SID), OR.RUN_OWNER: OR.OWNER_OPUS, "job_id": "j1", "user_notes": []}
    ok, marker, _outcome = await FE.drive(ws, state, job_id="j1", publish=SimpleNamespace(), run=_Run())
    assert ok, marker
    s = json.loads((ws / FE.ENGINEER_DIR / "session.json").read_text())
    built = list(s["builds"].values())[-1]
    # Opus's own mesh, from its first build: Proceed is the approval, nothing asked for the plan again
    assert s["turns"][-1]["best"] in s["builds"] and len(chat.model.last.requests) == 3
    assert [ln["target"] for ln in s["turns"][-1]["lines"] if ln["id"].startswith("P")] == [5.0]
    assert [c["as"] for c in built["controls"] if c["op"] == "mesh_as"] == [kind]
    assert [c["size_mm"] for c in built["controls"] if c["op"] == "size"] == [5.0]
    n = built["numbers"]
    assert 0.6 * 5 <= n["size_mm"]["median"] <= 1.4 * 5, n["size_mm"]
    assert ("tetrahedra" in n["kinds"]) is (kind == "mix") and {"quads", "triangles"} & set(n["kinds"]), n["kinds"]
    assert ("TYPE=CPS" if kind == "plane_stress" else "TYPE=S4") in (ws / "mesh.inp").read_text()


async def test_openings_the_tool_corrects_in_a_run_are_the_next_card_s_and_run_s(chat, run, tube, tmp_path):
    """The run's own staging and Opus's fix_openings themselves, no part of them stood in for: the check measured the
    far end in the wrong place, the run's fluid is not found there, Opus moves it, and the next card has it moved."""
    import shutil

    from tests._geometry_support import interpretation_ref, source_ref

    from meshpipeline.agents.builder import attempt as A
    from meshpipeline.contracts.geometry_source import MaterializedGeometry
    from meshpipeline.contracts.geometry_units import LengthUnit
    from meshpipeline.engineer.ws_tools import openings as O
    far = [0.0, 0.0, LENGTH]
    facts = _facts("internal")
    facts["openings"][1]["centroid_mm"] = [0.0, 0.0, LENGTH + 400]
    facts["holes"] = [{"shape": "circle", "diameter_mm": 2 * R_IN, "normal": [0, 0, 1], "centroid_mm": far}]
    chat.check(facts)
    await chat.say(THROUGH, *through())
    payload = await chat.press()
    run("running")
    outlet = next(p["name"] for p in payload["patches"] if p["type"] == "outlet")
    ws = tmp_path / "ws"
    ws.mkdir()
    file = Path(shutil.copy(tube, tmp_path / "tube.step"))
    ref = source_ref(filename=file.name, local_file=file)
    geo = MaterializedGeometry(ref=ref, local_path=file, interpretation=interpretation_ref(
        geometry_source_id=ref.source_id, unit=LengthUnit.millimetre))
    state = {"purpose": payload["purpose"], "input_kind": payload["input_kind"], "intake_patches": payload["patches"],
             "engine": "bodyfit", "flow_topology": "internal", "geometry": geo.to_state(), "engine_params": {}}
    A._stage_part(geo, ws, "bodyfit", state)
    A._stage_declared(ws, geo, state, "bodyfit")
    going = SimpleNamespace(base=str(ws), state=state, job_id="", staged_record="")
    opus = SimpleNamespace(session_id=str(SID), t={"mode": "build"}, _route=lambda: going, _look_id=lambda *a: "L1")
    got = await O.fix_openings(opus, {"change": [{"name": outlet, "at_mm": far}], "why": "the outlet is the open far end"})
    got = got[0] if isinstance(got, tuple) else got
    assert got["ok"], got

    run("failed")
    back = await _change(await chat.card())
    # (the place it was read at first is one of the holes the run closes)
    rows = [(r.label, r.value) for r in back.form.settings if r.key == "part.opening" and not r.fold]
    assert back.can_approve and sorted(v for _label, v in rows) == ["inlet", "outlet"], rows
    after = _ports(await chat.press())
    assert after[outlet]["near_mm"] == far and len(after) == 2
