# Responsibility: THE JOB HOLDS NOTHING THAT IS NOT ON THE CARD, IN THE CHAT OR MEASURED (the approved pipeline's steps 2 and
#   4, Areen, 22 Dec: "Only the card and the chat count, plus facts measured from the file"): whatever an older path, an
#   earlier run or another plan left on the session's row, in its approval, in the part check's saved answers or in the
#   team's settings, the run made by the card's Proceed is the same run.
# Boundaries: the harness of test_plan_is_the_card (real card, press and approval record). The columns are read off the
#   table itself, so a new one is held to the rule unasked.
# ruff: noqa: F811 - the fixtures are imported from the harness
from __future__ import annotations

import copy
import json
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import inspect

from meshpipeline.agents.intake import approval as ap
from meshpipeline.application import card_form as CF
from meshpipeline.application import card_part as CARD
from meshpipeline.application import card_rule as CR
from meshpipeline.application import geometry_check as gc
from meshpipeline.persistence.models import ChatSession

from .test_card_part import CAR, LIES, part  # noqa: F401
from .test_live_card_rule import live  # noqa: F401
from .test_plan_is_the_card import AROUND, STRESS, THROUGH, _facts, around, chat, stress, through, tube  # noqa: F401
from .test_study_lead_proceed_route import SID, route  # noqa: F401

#: what a session's row may give a run: who it belongs to, the chat itself, the uploaded file and what was measured of it
GIVES = {"id": "whose", "owner_id": "whose", "organization_id": "whose", "job_id": "the run going", "created_at": "when",
         "updated_at": "when", "name": "the chat's title",
         "messages": "the chat", "llm_metadata": "the chat", "attachments": "the chat",
         "geometry_source": "the file", "geometry_source_id": "the file", "geometry_interpretation_id": "measured",
         "geometry_interpretation": "measured"}
#: told apart run by run, never a setting
OF_THIS_RUN = {"job_id", "approved_snapshot_id"}


def _left_behind(python_type) -> object:
    """Something an older path could have left in a column of this type, never what this plan says."""
    return {str: "LEFT-BEHIND", dict: {"left": "LEFT-BEHIND", "mesh_engine": "cfmesh", "purpose": "internal_cfd"},
            list: [{"name": "LEFT-BEHIND", "type": "inlet", "text": "LEFT-BEHIND", "left": "LEFT-BEHIND"}],
            bool: True, int: 7, float: 7.5, uuid.UUID: uuid.uuid4()}.get(python_type, "LEFT-BEHIND")


def _columns() -> dict[str, object]:
    """Every column of a session's row and the kind of value it holds, read off the table."""
    out: dict[str, object] = {}
    for c in inspect(ChatSession).columns:
        said = str(ChatSession.__annotations__.get(c.key, ""))
        out[c.key] = list if "[list" in said else dict if "[dict" in said else c.type.python_type
    return out


async def _dispatched(row) -> dict:
    """What the queue is given for the approval the press just wrote."""
    from tests._geometry_support import interpretation_ref

    from meshpipeline.application import geometry_materializer as GM
    snap = row.intake_gate["approval"]
    ref = await GM.source_ref_for_session(None, row, "alice")
    payload = ap._build_dispatch_payload(
        job_id=uuid.uuid4(), owner_id="alice", session_id=SID, session=row, snapshot=snap, source_ref=ref,
        interp_ref=interpretation_ref(geometry_source_id=str(ref.source_id)), meshing_standard={"left": "LEFT-BEHIND"},
        repair_goal=ap.repair_goal_for(ap.builder_payload(snap), {"goal": "standalone", "auto_accept_repairs": False},
                                       bypass_allowed=False, chosen="off"))
    out = json.loads(json.dumps(payload, default=str))
    out["geometry_interpretation"].pop("interpretation_id")
    return {k: v for k, v in out.items() if k not in OF_THIS_RUN}


CASES = {"round it": ("external", AROUND, around), "through it": ("internal", THROUGH, through), "stress": ("external", STRESS, stress)}


@pytest.mark.parametrize("kind", CASES)
async def test_what_an_older_path_left_behind_never_reaches_the_run(chat, kind):
    guess, words, rounds = CASES[kind]
    chat.check(_facts(guess))
    await chat.say(words, *rounds())
    await chat.press()
    first = await _dispatched(chat.row)
    chat.failed_run()
    cols = _columns()
    assert {"intake_patches", "engine_params", "mesh_engine", "user_notes", "review_brief_txt"} <= set(cols)
    chat.check(_facts(guess))
    await chat.say(words, *rounds())
    for name, python_type in cols.items():
        if name not in GIVES:
            setattr(chat.row, name, copy.deepcopy(_left_behind(python_type)))
    chat.row.intake_gate = {"approval": {"id": "old", "status": ap.AWAITING, "payload": {
        "mesh_engine": "cfmesh", "purpose": "internal_cfd", "engine_params": {"left": "LEFT-BEHIND"}, "request_txt": "LEFT-BEHIND",
        "user_notes": [{"text": "LEFT-BEHIND"}], "patches": [{"name": "LEFT-BEHIND", "type": "inlet"}]}}}
    gc._store_json(gc.check_object_key(str(SID), "confirmed.json"), {
        "flow": "internal", "input_kind": "fluid-domain", "goal": "standalone", "auto_accept_repairs": True, "scale_to_m": 0.0254,
        "purpose_text": "LEFT-BEHIND", "openings": [{"id": 1, "role": "outlet", "name": "LEFT-BEHIND"}]})
    await chat.press()
    second = await _dispatched(chat.row)
    assert "LEFT-BEHIND" not in json.dumps(second)
    assert second == first, {k: (first.get(k), second.get(k)) for k in {*first, *second} if first.get(k) != second.get(k)}


@pytest.mark.parametrize("open_", sorted(c["op"] for c in LIES))
async def test_a_card_with_a_row_still_open_makes_no_job(part, open_):
    """Nothing is put in the place of what nobody set: Proceed is refused with what is missing, and no run exists."""
    card = await part.up(CAR, lies=[c for c in LIES if c["op"] != open_])
    assert not card["can_approve"] and card["missing"] and card["missing_row"]
    with pytest.raises(HTTPException) as no:
        await part.live.press()
    assert "not set" in str(no.value.detail).lower() and part.live.jobs == [], no.value.detail
    row = CR.front(str(SID))
    with pytest.raises(ValueError, match="(?i)not set"):
        CARD.run_of(row["form"], row["part"])
    # (the same card with all of it set does make one)
    await part.up(CAR)
    await part.live.press()
    assert part.live.jobs == [SID]


def test_every_column_a_run_may_read_is_named_with_what_it_is():
    """A column that is gone leaves the list; one that is new is garbage to the test above until it is named here."""
    assert set(GIVES) - set(_columns()) <= {"geometry_source", "geometry_interpretation"}, set(GIVES) - set(_columns())


def test_no_mesher_the_card_can_name_builds_a_run_without_opus():
    """gmsh for a flow has a plan of its own that Opus neither builds nor sees: the press refuses it, as it does every mesher
    that has no way of Opus's to make this mesh."""
    from meshpipeline.application import card_part as CARD
    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.engineer.catalog import ENGINES
    from meshpipeline.engines import registry
    named = {*ENGINES, *registry.ENGINE_CATALOG}
    made = refused = 0
    for analysis, purpose in PLAN.RUN_PURPOSE.items():
        flow = PLAN.ANALYSES[analysis][1]
        for asked in named:
            try:
                engine = CARD.mesher_of({"settings": [{"key": "mesher", "value": asked}]}, analysis)
            except ValueError:
                refused += 1
                continue
            state = {"purpose": purpose, "flow_topology": flow or "", "engine": engine, "dimensionality": "3D"}
            pick = getattr(registry.ENGINE_CATALOG[engine], "build_driver_for", None)
            assert pick is not None and pick(state) is not None, f"{asked} on a {analysis} card runs {engine} with no Opus"
            made += 1
    assert made and refused


# ------------------------------------------------------------------------------ what Opus sets about the part is a row
_HOLE = {"shape": "circle", "diameter_mm": 10.0, "normal": [0, 0, 1]}


def _measured(flow: str) -> dict:
    """A part of which the check asks everything it can ask, with its answers as it would guess them."""
    holes = [{**_HOLE, "id": i, "role": r, "set": True, "centroid_mm": [0, 0, 50.0 * i]} for i, r in ((1, "inlet"), (2, "outlet"))]
    return {"flow": flow, "input_kind": "body-surface", "size_mm": [40.0, 40.0, 200.0], "scale_to_m": 0.001, "unit": "mm",
            "seed_point_mm": [0, 0, 100], "openings": holes, "holes": [],
            "leaks": {"found": True, "count": 3, "widest_mm": 0.4, "close_up_to_mm": 0.4},
            "perforated": {"holes": 12, "holes_openings": [{**h, "id": h["id"] + 10} for h in holes]},
            "air_region": {"answer": 0}}


#: a value for each thing the tool takes, other than what the part has: from its schema
def _another(name: str, spec: dict, has) -> list:
    return ([v for v in spec["enum"] if v != has] if spec.get("enum") else
            {"boolean": [False, True], "number": [0.7, 333.0]}[spec["type"]])


def _settable() -> dict[str, dict]:
    from meshpipeline.engineer import ws_registry as REG
    REG.load_all()
    spec = REG.registered("set_stage_inputs").spec
    return {k: v for k, v in spec["function"]["parameters"]["properties"].items() if k not in ("said", "why")}


@pytest.mark.parametrize("flow", ["external", "internal"])
@pytest.mark.parametrize("name", sorted(_settable()))
def test_what_opus_sets_about_the_part_and_the_run_takes_is_on_the_card(name, flow, monkeypatch):
    """Whatever set_stage_inputs can set: a run that gets something else because of it comes from a card that says so."""
    from meshpipeline.application import card_part as CARD
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    stage, roles = _measured(flow), {"openings": {"1": {"role": "inlet"}, "2": {"role": "outlet"}}}
    form = {"settings": [{"key": "mesher", "value": "bodyfit"}]} if flow == "internal" else (
        CF.plan_form({"engine": "bodyfit", "controls": LIES, "card_plan": "Hexahedra round it."}, purpose="cfd", flow=flow))

    def both(p):
        part = {"analysis": f"{flow}_cfd", "stage": p, "unit": "mm", "scale_to_m": 0.001}
        run = json.loads(json.dumps(CARD.run_of(form, part), default=str))
        run["record"].pop("confirmed_at")
        return run, json.dumps(CARD.live_rows(None, form, part), default=str)
    kept: list[dict] = []
    monkeypatch.setattr(SI, "_common", lambda *a, **k: ("sid", "said", ""))
    monkeypatch.setattr(SI, "_stage", lambda sid: (stage, ""))
    monkeypatch.setattr(SI, "_held", lambda sid: {})
    monkeypatch.setattr(SI, "_keep", lambda sid, inputs, *a: kept.append(inputs) or {"kept": True})
    def with_(inputs):
        p = json.loads(json.dumps(stage))
        SI._apply(p, {**roles, **inputs}, 0.001)
        return both(p)
    run, rows = with_({})
    for value in _another(name, _settable()[name], stage.get(name)):
        if "refused" in SI.set_stage_inputs(None, {name: value}):
            continue
        run2, rows2 = with_(kept[-1])
        assert run2 == run or rows2 != rows, f"{name}={value} changes what the run gets, and no row of the card says it"
