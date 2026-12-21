# Responsibility: Verify the one ownership check (decision 3, 20 Dec) at the stage before the plan step (no intake
#   approval, no job): engineer_chat.owns / early_route on the REAL purpose_map.opus_route - no word table decides whose
#   part it is, its shell or solid, or its flow kind; only Opus's set_route, the stage's settled choice and the file do.
#   The kept shell / 2D routes are entered when Opus says so (set_route opus_meshes false) or the stage settled a shell,
#   and keep working there. Beside it: the shell check's word readers, the stage's rule sizing and the background
#   mid-surface stop on Opus's part; an unreadable OPUS_STAGE marker reads no word; the run's shell-or-solid and
#   change_spec.opus_reads agree with pipeline/opus_run.owns.
# Boundaries: unit-level, with an in-memory object store; no model is asked (a mesh_as model call fails the test).
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest

from meshpipeline.application import change_spec as CS
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import geometry_check as gc
from meshpipeline.application import mesh_as
from meshpipeline.application import pipeline_run as PR
from meshpipeline.application import purpose_map as pm
from meshpipeline.application import shell_check as sc
from meshpipeline.contracts import object_storage
from meshpipeline.pipeline import opus_run

SID = uuid.UUID("aaaa1111-2222-4222-b222-cccccccccccc")
STEP = SimpleNamespace(suffix_hint=".step", original_filename="bracket.step")
STL = SimpleNamespace(suffix_hint=".stl", original_filename="duct.stl")
ECXML = SimpleNamespace(suffix_hint=".ecxml", original_filename="board.ecxml")


class _Store:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.broken = False

    def get_bytes(self, *, object_key):
        if self.broken:
            raise OSError("store down")
        if object_key not in self.objects:
            raise object_storage.ObjectNotFound(object_key)
        return self.objects[object_key]

    def upload_file(self, *, local_path, object_key, **_):
        self.objects[object_key] = open(local_path, "rb").read()

    def delete_object(self, *, object_key):
        self.objects.pop(object_key, None)

    def exists(self, *, object_key):
        return object_key in self.objects


@pytest.fixture
def store(monkeypatch):
    s = _Store()
    monkeypatch.setattr(object_storage, "get_object_store", lambda: s)

    def no_model(*a, **k):
        raise AssertionError("no model reads the words here")
    monkeypatch.setattr(mesh_as, "read_mesh_as_sync", no_model)
    return s


def _confirmed(store: _Store, mesh_as_value: str, **extra) -> None:
    store.objects[sc.key(str(SID), "confirmed.json")] = json.dumps({"fea_mesh_as": mesh_as_value, **extra}).encode()


def _session(words=(), *, ref=STEP, notes=(), **kw) -> SimpleNamespace:
    """A session before its plan step: an upload, the user's words, no approval, no job."""
    messages = [{"role": "user", "content": w} for w in words]
    base = {"id": SID, "owner_id": "alice", "job_id": None, "purpose": "", "dimensionality": "", "messages": messages,
            "geometry_source": ref, "intake_gate": {}, "intake_patches": [], "user_notes": list(notes)}
    return SimpleNamespace(**{**base, **kw})


def _set(session, analysis: str, *, opus: bool = True):
    """Opus's set_route kept on the user's latest message (as api/v1/chat._route_set applies it)."""
    session.messages = pm.with_route_set(session.messages, analysis, opus=opus)
    return session


# ------------------------------------------------------------------------------- no word table decides the owner
@pytest.mark.parametrize("ref", [STEP, STL])
@pytest.mark.parametrize("words", [
    "a shell model with CQUAD4 for Femap",
    "2D plane stress model of this bracket",
    "mid-surface mesh, keep the thick regions solid",
    "coolant flow through this manifold",
    "CFD, air flowing around this car",
    "static stress analysis of this bracket",
    "what is this part?",
])
def test_with_nothing_set_by_opus_every_upload_is_opus_s_with_the_route_open(store, words, ref):
    row = _session([words], ref=ref)
    assert EC.owns(row) is True
    assert EC.early_route(row) == EC.EARLY_UNSAID           # (Opus reads the words and sets the route itself)
    assert EC.early_through(row) is False                   # (no word pattern reads through or around)
    assert EC.purpose_of(row) == "fea" and EC.flow_of(row) == {}


def test_a_shell_word_in_a_note_never_takes_the_part_off_opus(store):
    row = _set(_session(["FEA of this bracket"], notes=[{"text": "mesh it as a shell"}]), "fea")
    assert EC.owns(row) and EC.early_route(row) == EC.EARLY_FEA
    # ...nor after Proceed: the structural solid with its plan, a shell asked in a note (Opus reads it, and hands over)
    row.purpose, row.intake_gate = "structural", {"approval": {"payload": {"purpose": "structural"}}}
    assert EC.solid_path(row) and EC.applies(row) and EC.owns(row)


@pytest.mark.parametrize(("analysis", "ref", "want", "through"), [
    ("fea", STEP, EC.EARLY_FEA, False),
    ("external_cfd", STEP, EC.EARLY_CFD, False),
    ("internal_cfd", STEP, EC.EARLY_CFD, True),       # internal CFD from CAD
    ("internal_cfd", STL, EC.EARLY_CFD, True),        # ...and from a triangle file
    ("external_cfd", STL, EC.EARLY_CFD, False),
    ("cfd", STL, EC.EARLY_UNSAID, False),             # a flow, through or around not set yet: Opus asks
])
def test_the_route_opus_set_is_the_route(store, analysis, ref, want, through):
    row = _set(_session(["here is my part, please mesh it"], ref=ref), analysis)
    assert EC.owns(row) and EC.early_route(row) == want and EC.early_through(row) is through
    assert EC.purpose_of(row) == ("fea" if analysis == "fea" else "cfd" if want == EC.EARLY_CFD else "fea")
    if through:
        assert EC.flow_of(row)["flow_topology"] == "internal"


def test_words_after_opus_set_the_route_never_change_it_by_rule(store):
    row = _set(_session(["FEA of this bracket"]), "fea")
    row.messages.append({"role": "user", "content": "use shell elements, CQUAD4, plane stress"})
    assert EC.early_route(row) == EC.EARLY_FEA and EC.owns(row)
    row = _set(_session(["the water flowing through this pipe"], ref=STL), "internal_cfd")
    row.messages.append({"role": "user", "content": "actually the air flows around it"})
    assert EC.early_through(row) is True                    # (until Opus sets it again: it reads that message)


# ------------------------------------------------------------------------------------------ the kept routes
@pytest.mark.parametrize("words", ["a shell model with CQUAD4 for Femap", "2D plane stress model of this bracket"])
def test_opus_off_puts_the_part_on_its_kept_route(store, words):
    row = _set(_session([words]), "fea", opus=False)
    assert EC.owns(row) is False and EC.early_route(row) is None
    # ...and a later word of the kept route's own (read off Opus's part) keeps it there
    row.messages.append({"role": "user", "content": "run a static stress analysis with 5 mm shells"})
    assert EC.owns(row) is False


@pytest.mark.parametrize("words", ["actually it's CFD, air flowing around it", "make it a solid mesh instead"])
def test_a_kept_route_hands_back_to_opus_when_the_user_asks_for_what_opus_meshes(store, words):
    row = _set(_session(["a shell model with CQUAD4"]), "fea", opus=False)
    row.messages.append({"role": "user", "content": words})
    assert EC.owns(row) is True and EC.early_route(row) == EC.EARLY_UNSAID     # (Opus reads it and sets the route)


@pytest.mark.parametrize("kind", ["shell", "mixed"])
def test_a_shell_the_stage_settled_is_the_kept_route(store, kind):
    _confirmed(store, kind)
    row = _set(_session(["FEA of this bracket"]), "fea")
    assert EC.owns(row) is False and EC.early_route(row) is None and not EC.solid_path(row)
    assert sc.stage_choice(str(SID)) == kind and sc.confirmed_choice(str(SID))[0] == kind


def test_the_file_still_decides_a_thermal_model_and_no_upload(store):
    assert EC.owns(_session(["cool this board"], ref=ECXML)) is False
    assert EC.owns(_session(["FEA please"], ref=None)) is False


# ------------------------------------------------------------------------------------- the shell check's readers
def test_the_shell_word_readers_stop_on_opus_s_part(store, monkeypatch):
    started = []
    monkeypatch.setattr(sc, "start", lambda *a, **k: started.append(a) or True)
    facts = {gc.MESH_AS_KEY: {"value": "", "by": "", "why": ""}, "source_format": "step"}
    said = [{"role": "user", "content": "mesh it as a shell please"}]
    assert sc.view_for(str(SID), facts, said, owned=True) is None
    assert sc.start_if_asked(str(SID), "alice", facts=facts, messages=said, owned=True) is False
    # with no caller's answer the marker the check keeps in step with owns decides
    gc.keep_opus_stage(str(SID), {})
    assert sc.view_for(str(SID), facts, said) is None
    assert sc.start_if_asked(str(SID), "alice", facts=facts, messages=said) is False and started == []
    # the kept shell route still reads them
    gc.keep_opus_stage(str(SID), None)
    assert sc.view_for(str(SID), facts, said)["said"] == pm.MESH_SHELL
    assert sc.start_if_asked(str(SID), "alice", facts=facts, messages=said) is True and len(started) == 1


def test_an_unreadable_marker_reads_no_word(store):
    store.broken = True
    assert gc.read_opus_stage(str(SID)) == {}
    assert sc.opus_owned(str(SID)) is True


def test_the_rule_sizing_never_runs_on_opus_s_part(store):
    shell = {gc.MESH_AS_KEY: {"value": pm.MESH_SHELL, "by": "table", "why": "shell words"}}
    gc.keep_opus_stage(str(SID), {})
    assert gc.rule_sizing_due(str(SID), shell) is False
    gc.keep_opus_stage(str(SID), None)
    assert gc.rule_sizing_due(str(SID), shell) is True
    assert gc.rule_sizing_due(str(SID), {}) is False
    _confirmed(store, "shell")
    assert gc.rule_sizing_due(str(SID), {}) is True


def test_the_naming_measures_nothing_on_opus_s_part_and_measures_once_it_leaves_opus(store, monkeypatch):
    """Areen, 21 Dec ("Dont include anything that'll slow it down"): on SIM1, 9 bodies, the naming's joins took ~30 s
    of the geometry slot Opus's own reading shares, for a record Opus's plan and build never read."""
    import inspect

    from meshpipeline.cad.fea_measure import FACT_KEY
    gc.keep_opus_stage(str(SID), {})
    monkeypatch.setattr(gc, "naming_is_fea", lambda *a, **k: True)
    src = {"source": {"suffix_hint": ".step"}}
    assert gc._start_early_fea(str(SID), src, "FEA", None) is None
    branch = inspect.getsource(gc._name_after_wait)
    assert "if opus is None else {\"measured\": False, \"why\": OPUS_NOT_MEASURED}" in branch
    assert "read_opus_stage(session_id) is None" in inspect.getsource(gc._run_scout)        # (no part_seen look)
    ready = {"status": gc.STATUS_READY, "facts": {FACT_KEY: {"measured": False, "why": gc.OPUS_NOT_MEASURED}}}
    assert gc.measured_for_opus_only(ready)
    assert not gc.measured_for_opus_only({**ready, "status": gc.STATUS_SCOUTED})      # (once: re-run under way)
    assert not gc.measured_for_opus_only({"status": gc.STATUS_READY, "facts": {FACT_KEY: {"measured": True}}})
    gc.keep_opus_stage(str(SID), None)


# -------------------------------------------------------------------------------------------------- the run
SOLID = {"purpose": "structural", "dimensionality": "3D"}


def test_the_run_on_opus_s_solid_reads_no_note_by_rule(store):
    shell_note = [{"text": "mesh it as a shell"}]
    assert PR.mesh_as_for_run(str(SID), SOLID, shell_note) == ("solid", "", True)
    _confirmed(store, "shell")
    assert PR.mesh_as_for_run(str(SID), SOLID, shell_note) == ("shell", "", False)     # the kept shell route
    # a 2D part is the builder loop's (no Opus path): its notes still ask for a shell there
    _confirmed(store, "solid")
    assert PR.mesh_as_for_run(str(SID), {**SOLID, "dimensionality": "2D"}, shell_note)[2] is False


@pytest.mark.parametrize("state", [
    SOLID, {**SOLID, "fea_mesh_as": "shell"}, {**SOLID, "fea_mesh_as": "mixed"},
    {"purpose": "external_cfd"}, {"purpose": "internal_cfd"}, {"purpose": "thermal"}, None,
])
def test_change_spec_reads_agree_with_the_run_s_owner(state):
    assert CS.opus_reads(state) is opus_run.owns(state)
