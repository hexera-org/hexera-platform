# Responsibility: Verify ONLY THE CARD, THE CHAT AND WHAT IS MEASURED REACH A RUN (Areen, 22 Dec: "only the card counts ...
#   nothing saved from before may stand against it"): with every other place a setting was ever kept holding a wrong
#   value, Proceed gives the run exactly what it gives without them; and run code that begins to read a setting from
#   somewhere else fails here.
# Boundaries: the real card, press, approval record, dispatch payload and the run's own reads of the stores
#   (application/pipeline_run); test_plan_is_the_card's conversation stands in for the page and the model.
# ruff: noqa: F811 - the fixtures are imported from the harness
from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import meshpipeline
from meshpipeline.agents.intake import approval as ap
from meshpipeline.application import geometry_check as gc
from meshpipeline.application import geometry_confirmation as CONF
from meshpipeline.application import model_spec, shell_elements, surface_check, true_size
from meshpipeline.application import plan_record as PLAN
from meshpipeline.application.pipeline_run import mesh_as_for_run
from meshpipeline.contracts.object_storage import get_object_store

from .test_live_card_rule import live  # noqa: F401
from .test_plan_is_the_card import KIND, WORDS, _facts, chat, tube  # noqa: F401
from .test_study_lead_proceed_route import SID, route  # noqa: F401

WRONG_NOTES = [{"id": "n9", "text": "mesh it as a shell with 0.1 mm elements", "turn": 1}]
WRONG_PORTS = [{"name": "old in", "type": "inlet", "diameter_mm": 3.0}, {"name": "old out", "type": "outlet"},
               {"name": "bolted", "type": "fixed_support"}]


UPLOAD = {"owner_id": "alice", "object_key": "geometry/tube.step",
          "sha256": "0" * 64, "size_bytes": 10, "original_filename": "tube.step", "suffix_hint": ".step",
          "detected_format": "step"}


def _poison(row) -> None:
    """Every place a setting was ever kept beside the card, each with a value that is not the card's."""
    was = PLAN.analysis(PLAN.read(str(SID)))
    other = "internal_cfd" if was != "internal_cfd" else "external_cfd"
    row.purpose, row.input_kind, row.dimensionality = other, "fluid-domain", "2D"
    row.intake_patches, row.user_notes = [dict(p) for p in WRONG_PORTS], [dict(n) for n in WRONG_NOTES]
    row.request_txt, row.review_brief_txt = "Part size: 9 x 9 x 9 mm. A 2D shell.", "an older brief"
    wrong = {"mesh_engine": "cfmesh", "purpose": other, "patches": [dict(p) for p in WRONG_PORTS], "input_kind": "fluid-domain",
             "dimensionality": "2D", "flow_axis": "-z", "reference_length_m": 9.0, "user_notes": [dict(n) for n in WRONG_NOTES],
             "requested_extents": {"upstream": 99, "downstream": 99, "lateral": 99, "vertical": 99},
             "request_txt": "an older request", "engine_params": {"base_size": 0.1}, "mesh_fidelity": "fine"}
    row.intake_gate = {"approval": {"id": "old", "status": ap.AWAITING, "payload": wrong},
                       "selection": {"id": "oldsel", "engine": "cfmesh", "state": "confirmed"}}
    gc._store_json(gc.check_object_key(str(SID), "confirmed.json"), {
        "flow": "internal" if other == "internal_cfd" else "external", "input_kind": "fluid-domain", "unit": "in",
        "scale_to_m": 0.0254, "size_mm": [9, 9, 9], "up_axis": "-x", "flow_axis": "-z", "grounded": True, "openings": [
            {"id": 1, "role": "not_an_opening", "name": "old", "centroid_mm": [0, 0, 0], "diameter_mm": 3.0}],
        "reference_length_mm": 9000, "reference_length_typed": True, "close_leaks_mm": 7.0, "air_region": True,
        "check_mode": "shell", "fea_mesh_as": "shell", "fea_mesh_as_picked": "shell", "fea_shell_elements": "tri",
        "fea_shell_thickness_mm": 4.0, "check_said": ["something older"], "patches": [dict(p) for p in WRONG_PORTS],
        "repair_goal": "standalone", "repair_auto_accept": True})
    model_spec.save(str(SID), {"route": "fea", "key": "k", "spec": {"bodies": [{"as": "shell"}], "base_size_mm": 0.1}})
    # ...and the check guesses the other flow, with other roles, up and direction
    key = gc.check_object_key(str(SID), "scout.json")
    scout = json.loads(get_object_store().get_bytes(object_key=key))
    for guess in (scout["proposal"], scout["facts"]):
        guess.update(flow=PLAN.ANALYSES[other][1], purpose=other)
        for o in guess.get("openings") or []:
            if not o.get("set"):
                o["role"] = "outlet" if o.get("role") == "inlet" else "inlet"
    gc._store_json(key, scout)


def _run_reads(payload: dict) -> dict:
    """What application/pipeline_run reads beside the payload before it meshes, by its own functions."""
    sid = str(SID)
    state = {"purpose": payload["purpose"], "dimensionality": payload["dimensionality"], "session_id": sid,
             "geometry": {"source": {"original_filename": "tube.step", "detected_format": "step"}}}
    return {"air": CONF.confirmed_air_region(sid), "leaks": CONF.confirmed_leak_closing(sid),
            "said": CONF.confirmed_check_said(sid), "closed": CONF.confirmed_closed_holes(sid),
            "up": CONF.confirmed_up_axis(sid), "typed": CONF.confirmed_reference_length_typed(sid),
            "ports": CONF.confirmed_port_locations(sid), "names": CONF.confirmed_opening_names(sid),
            "mesh_as": mesh_as_for_run(sid, state, payload.get("user_notes")),
            "shell": shell_elements.confirmed(sid), "thickness": surface_check.confirmed_thickness(sid),
            "repair": CONF.confirmed_repair_goal(sid),
            "size": true_size.confirmed_size_mm(sid, payload["request_txt"]),
            "spec": model_spec.for_run(sid, state=state)}


def _dispatched(row) -> dict:
    """The payload the approval authority sends to the queue for the record the press made."""
    from tests._geometry_support import interpretation_ref

    from meshpipeline.contracts.geometry_source import GeometrySourceRef
    snap = row.intake_gate["approval"]
    ref = GeometrySourceRef.from_payload({**UPLOAD, "source_id": str(row.geometry_source_id)})
    got = ap._build_dispatch_payload(
        job_id="j", owner_id="alice", session_id=SID, session=SimpleNamespace(
            user_notes=getattr(row, "user_notes", None), llm_metadata=[], **{k: getattr(row, k, None) for k in (
                "purpose", "input_kind", "intake_patches", "dimensionality", "request_txt", "review_brief_txt")}),
        snapshot=snap, source_ref=ref, interp_ref=interpretation_ref(geometry_source_id=ref.source_id))
    return {k: v for k, v in json.loads(json.dumps(got, default=str)).items()
            if k not in ("approved_snapshot_id", "approved_intent_fingerprint", "geometry_interpretation")}


@pytest.mark.parametrize("kind", list(KIND))
async def test_with_every_other_copy_wrong_the_run_is_exactly_the_card_s(chat, kind):
    chat.check(_facts("external" if kind != "external" else "internal"))
    rounds, is_kind = KIND[kind]
    await chat.say(WORDS[kind], *rounds())
    clean_card = await chat.card()
    clean = await chat.press()
    want, reads = _dispatched(chat.row), _run_reads(clean)
    chat.failed_run()

    await chat.say(WORDS[kind], *rounds())
    _poison(chat.row)
    card = await chat.card()
    for shown in ("settings", "limits", "outputs", "goal"):         # (the page is shown none of it either)
        assert card["form"][shown] == clean_card["form"][shown]
    assert card["rows"] == clean_card["rows"]
    payload = await chat.press()
    is_kind(card, payload)
    got = _dispatched(chat.row)
    assert got == want and "user_notes" not in got
    assert _run_reads(payload) == reads
    assert reads["mesh_as"] == ("solid", "", True) and reads["spec"] is None and reads["closed"] == []


# -------------------------------------------------------------------------------- new run code that reads elsewhere
SRC = Path(meshpipeline.__file__).parent
#: a session's own columns that once were settings, and the check's files that hold the page's or the check's reading
COLUMNS = {"intake_patches", "input_kind", "dimensionality", "purpose", "user_notes", "request_txt", "review_brief_txt"}
#: where Proceed on Opus's card makes a run, and the turns' and studies' way to one: file -> functions that may read a
#: session column, each with why. Anything else in these files that reads one fails.
MAY_READ = {
    "application/card_press.py": {
        "sync_plan": "the kept routes' own card", "said_rows": "the kept routes' card",
        "_read_notes_first": "the kept routes' notes"},
    "application/card_part.py": {"settle_record": "one conversion of a session from before the record"},
    "application/card_rule.py": {},
    "application/pipeline_run.py": {}, "application/version_service.py": {}, "application/engineer_part.py": {},
    "engines/cfd_engineer.py": {}, "engines/fea_engineer.py": {}, "engineer/session.py": {},
    "agents/intake/approval.py": {"_build_dispatch_payload": "a kept route's notes"},
    "api/v1/simulation.py": {"_amended_brief": "what the parent was run with (_parent_intake), not the session"},
    "application/plan_record.py": {},
    "application/study_workers.py": {"_session_info": "named faces of a session from before the record", "read": "the same"},
    "application/engineer_chat.py": {
        "_route_state": "a session with no record (a kept route's)", "solid_path": "a kept route's",
        "flow_through": "a session with no record", "flow_of": "a session with no record",
        "_named_of": "a session with no record", "route_read": "a session with no record",
        "early_route": "a session with no record", "_plan_card": "the engineer's own job, not the row's",
        "_talk": "the engineer's own job, not the row's"},
}


def _readers(path: Path) -> set[str]:
    """The functions of `path` that read one of COLUMNS off a session row (attribute, or getattr by name)."""
    out = set()
    for top in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(top, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for n in ast.walk(top):
            name = n.attr if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load) else (
                n.args[1].value if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "getattr"
                and len(n.args) > 1 and isinstance(n.args[1], ast.Constant) else "")
            on = n.value if isinstance(n, ast.Attribute) else n.args[0] if name else None
            if name in COLUMNS and isinstance(on, ast.Name) and on.id in ("session", "row", "locked", "held"):
                out.add(top.name)
    return out


@pytest.mark.parametrize("file", list(MAY_READ))
def test_run_code_reads_no_setting_off_the_session(file):
    new = _readers(SRC / file) - set(MAY_READ[file])
    assert not new, (f"{file}: {sorted(new)} read a setting off the session. A run is made from the card's revision "
                     "(card_part.run_of) and what is measured from the file: read it there.")


#: who may read the check's confirmation file or its proposal in the run itself: the press writes that file anew from the card
RUN_FILES = ("application/pipeline_run.py", "engines/cfd_engineer.py", "engines/fea_engineer.py", "engineer/session.py",
             "application/study_workers.py", "application/version_service.py")


@pytest.mark.parametrize("file", RUN_FILES)
def test_the_run_never_reads_the_check_s_guess(file):
    text = (SRC / file).read_text(encoding="utf-8")
    tree = ast.parse(text)
    bad = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Constant) and n.value in ("scout.json", "confirmed.json")]
    bad += [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Name | ast.Attribute)
            and getattr(n, "id", getattr(n, "attr", "")) == "read_check"]
    assert not bad, f"{file}: lines {bad} read the part check's own reading in a run"


def test_the_press_writes_the_confirmation_whole(chat):
    """Nothing of an earlier confirmation is merged in: keep_confirmation replaces the file."""
    key = gc.check_object_key(str(SID), "confirmed.json")
    gc._store_json(key, {"fea_mesh_as": "shell", "flow": "internal"})
    gc.keep_confirmation(str(SID), {"check_mode": "fea"})
    assert CONF.confirmed_port_locations(str(SID)) == [] and mesh_as_for_run(str(SID), {
        "purpose": "structural", "geometry": {"source": {}}}, None)[0] == "solid"
