# Responsibility: Verify NOTE-26 at the kept shell plan step: what a typed requirement does to the plan's count is said
#       after the reply - the cost kept with the checklist's reading (application/plan_cost: on a stage-sized part the
#       shell's own count, shell_side), said only when worth saying, as a code-written sentence, and the count row
#       showing the new estimate. The count line is driven on a kept shell's session (kept_part: its upload, Opus's
#       set_route with opus_meshes false, the stage's settled shell), so the real ownership check
#       (part_matches.count_owed -> engineer_chat.owns) says kept; on Opus's part the same landed cost says nothing.
# Boundaries: pure over views and costs given as data; the checklist's store is a dict and the check a fake; no model
#       call, no mesher, no object store.
from __future__ import annotations

import asyncio

import pytest
from tests.unit.agents.intake import kept_part as KP

from meshpipeline.agents.intake import plan_reply as PR
from meshpipeline.agents.intake import plan_talk as PT
from meshpipeline.application import part_matches as PM
from meshpipeline.application import plan_cost as PC
from meshpipeline.contracts import user_notes as UN
from meshpipeline.engines import mesh_requirements as MR


def _cost(before=700_000, after=2_900_000, tb=8, ta=25, bigger=False):
    return {"rule": "NOTE-26", "before": {"elements": before, "minutes": tb + 4, "usual_minutes": tb, "standard": True},
            "after": {"elements": after, "minutes": ta + 9, "usual_minutes": ta, "standard": not bigger},
            "factor": round(after / before, 2), "bigger_machine": bigger}


def _notes(*texts):
    return UN.clean([UN.make(t, source=UN.SOURCE_CHAT, turn=i + 1) for i, t in enumerate(texts)])


def _fillet_view(notes, cost):
    nid = str(UN.own_notes(notes)[-1]["id"])
    row = {"note": nid, "quote": "finer at the fillets", "words": "finer at the fillets", "size": "finer",
           "parts": ["Feature_1"], "parts_text": "the fillets"}
    return PM.with_cost({"status": "done", "rows": [row], "unsure": []}, cost), nid


def test_the_rule_id_is_cited():
    assert PC.RULE == "NOTE-26" and PT.COST_RULE == "NOTE-26"


@pytest.mark.parametrize("before,after,bigger,said", [
    (700_000, 2_900_000, False, True),       # four times: said
    (1_000_000, 1_300_000, False, True),     # just past a quarter
    (1_000_000, 1_200_000, False, False),    # inside the estimate's own error
    (1_000_000, 700_000, False, True),       # coarser by more than a quarter
    (1_000_000, 1_100_000, True, True),      # a bigger machine is always said
])
def test_it_is_said_only_when_worth_saying(before, after, bigger, said):
    assert PC.worth_saying(_cost(before, after, bigger=bigger)) is said
    assert not PC.worth_saying(None) and not PC.worth_saying({"before": {"elements": 0}, "after": {"elements": 5}})


def test_the_plain_sentence_says_the_elements_before_and_after_and_no_minutes():
    # no minutes: the time models held do not cover the whole wait (the C5 knuckle: "3 minutes", 8.5 taken)
    assert PT.cost_line(_cost()) == "That takes it from about 0.7 million to about 2.9 million elements."
    assert PT.cost_line(_cost(1_000_000, 10_400_000, 9, 96, bigger=True)) == (
        "That takes it from about 1.0 million to about 10 million elements, and it needs a bigger machine.")
    assert PT.cost_line(_cost(9_600, 27_000, 1, 1)) == "That takes it from about 9,600 to about 27,000 elements."


def test_the_reply_never_carries_the_cost():
    """The C5 knuckle, 26 Nov: replies of 47, 31 and 24 s while the cost was planned. The reply says what was set;
    the count is its own line after it (count_owed)."""
    notes = _notes("finer at the fillets")
    view, nid = _fillet_view(notes, _cost())
    assert "That takes it" not in PT.reply_for(notes[-1], view, note_id=nid)
    assert "what_it_costs" not in PR.facts(notes[-1], view, note_id=nid)


def test_the_count_line_is_floor_worded_when_the_ai_step_gave_no_decision():
    assert PT.cost_line({**_cost(), "floor": True}) == (
        "That takes it from about 0.7 million to at least about 2.9 million elements.")


def kept_shell(monkeypatch, notes, messages, *, status: str = "awaiting_confirmation"):
    """A kept shell's session at its plan step (see the header): the plan stands, Proceed not pressed (CHAT-N1: the
    count line is said only then). The real check says it is not Opus's."""
    # Opus's set_route (opus_meshes false) rides on the user's first message
    session = KP.session(messages=[*KP.opus_off(messages[:1]), *messages[1:]], purpose="structural",
                         user_notes=notes, intake_gate={"approval": {"status": status}})
    KP.assert_kept(session)
    return session


def opus_part(notes, messages):
    """The same plan step on a part Opus owns (no set_route handing it over): the real check says Opus's."""
    from meshpipeline.application import engineer_chat as EC
    session = KP.session(messages=list(messages), purpose="structural", user_notes=notes, geometry_source=KP.step_upload("part.step"),
                         intake_gate={"approval": {"status": "awaiting_confirmation"}})
    assert EC.owns(session)
    return session


def landed(monkeypatch, session, cost) -> dict:
    """The checklist's reading of the session's notes, kept with its cost landed (part_matches' own store, a dict):
    the real part_matches.count_owed reads it. Returns the store."""
    from meshpipeline.application import geometry_check as GC
    store: dict = {}
    table = [{"id": "Feature_1"}]
    monkeypatch.setattr(PM, "_read", lambda sid, name: store.get(name))
    monkeypatch.setattr(PM, "_write", lambda sid, name, payload: store.__setitem__(name, payload))
    monkeypatch.setattr(GC, "read_check", lambda sid: {"facts": {}})
    monkeypatch.setattr(PM, "parts_seen", lambda check: {"route": PM.ROUTE_FEA, "table": table, "pictures": []})
    key = PM.key_of(PM.notes_of(session.user_notes, session.request_txt), table)
    store[PM.MATCHES] = {"key": key, "status": "done", "cost": dict(cost)}
    return store


class _Repo:
    def __init__(self, session):
        self.session, self.appended = session, []

    async def get_for_owner(self, db, sid, owner, organization_id=""):
        return self.session

    async def append_message(self, db, sid, role, text):
        self.appended.append((role, text))
        self.session.messages.append({"role": role, "content": text})


class _Db:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def commit(self):
        pass


def _count_line(monkeypatch, session, view):
    repo = _Repo(session)
    monkeypatch.setattr(PM, "view", lambda s, owner_id="": view)
    from meshpipeline.agents.intake import reply_writer as RW
    monkeypatch.setattr(RW, "model_plan", lambda s, v=None: {})      # the stage's own plan
    monkeypatch.setattr(RW, "card_sets_nothing", lambda s, words: False)  # the card reads the words as setting this

    def run():
        return asyncio.run(PR.count_owed(session, owner_id="u1", session_repo=repo, db_factory=_Db))
    return repo, run


SET = [{"role": "user", "content": "finer at the fillets"},
       {"role": "assistant", "content": "Set a finer mesh at the fillets."}]


def test_the_count_line_follows_the_reply_once_and_only_for_the_notes_as_they_stand(monkeypatch):
    notes = _notes("finer at the fillets")
    view, nid = _fillet_view(notes, _cost())
    session = kept_shell(monkeypatch, notes, list(SET))
    store = landed(monkeypatch, session, view["cost"])
    monkeypatch.setattr(PR, "owed_note", lambda s: None)
    repo, run = _count_line(monkeypatch, session, view)
    assert run() == "That takes it from about 0.7 million to about 2.9 million elements."
    assert repo.appended == [("assistant", "That takes it from about 0.7 million to about 2.9 million elements.")]
    assert store[PM.COUNT_SAID]["key"] == store[PM.MATCHES]["key"] and run() == ""      # once
    # the reply to the newest requirement is still owed: the reply comes first
    store.pop(PM.COUNT_SAID)
    monkeypatch.setattr(PR, "owed_note", lambda s: {"text": "x"})
    assert run() == "" and PM.COUNT_SAID not in store
    # too small to say: nothing said, and never asked again
    monkeypatch.setattr(PR, "owed_note", lambda s: None)
    small, _ = _fillet_view(notes, _cost(1_000_000, 1_100_000))
    store[PM.MATCHES]["cost"] = small["cost"]
    repo, run = _count_line(monkeypatch, session, small)
    assert run() == "" and repo.appended == [] and store[PM.COUNT_SAID]["key"] == store[PM.MATCHES]["key"]
    # the notes changed since that cost: never said
    store.pop(PM.COUNT_SAID)
    session.user_notes = _notes("finer at the fillets", "and 2 mm on the whole part")
    assert run() == "" and repo.appended == []


def test_no_count_line_on_opus_s_part(monkeypatch):
    """Opus reads every word on its part and plans its own mesh: a cost landed in the checklist's store is never said
    there (part_matches.count_owed answers None on Opus's part, before its tripwire)."""
    notes = _notes("finer at the fillets")
    view, _nid = _fillet_view(notes, _cost())
    session = opus_part(notes, list(SET))
    store = landed(monkeypatch, session, view["cost"])
    monkeypatch.setattr(PR, "owed_note", lambda s: None)
    assert PM.count_owed(session) is None
    repo, run = _count_line(monkeypatch, session, view)
    assert run() == "" and repo.appended == [] and PM.COUNT_SAID not in store


def test_the_count_row_shows_the_new_estimate(monkeypatch):
    notes = _notes("keep it under 1.5 million elements")
    got = PM.with_counts({"status": "done", "rows": [], "unsure": []}, notes, flow=False)
    got = PM.with_cost(got, _cost(700_000, 1_400_000))
    (row,) = got["rows"]
    assert row["size"] == "at most 1.5 million elements" and row["estimate"] == "Planned: about 1.4 million elements"
    assert PM.with_cost(got, None) is got


def test_a_count_is_costed():
    rows = PT.count_rows({"text": "keep it under 1.5 million elements"}, flow=False)
    assert PC.wanted(None, rows) and not PC.wanted({"status": "none"}, [])
    # a requirement only the notes' own reading holds (a size on a picked face) is costed too; the standard's alone is not
    req = {**MR.empty(), "rows": [{"id": "r1", "field": "local", "from": "notes"}],
           "local": [{"id": "r1", "what": "size", "mm": 2.0, "faces": ["Face_6"]}]}
    assert PC.wanted({"status": "none"}, [], MR.section("used", requirements=req))
    std = {**req, "rows": [{"id": "s1", "field": "local", "from": "settings"}]}
    assert not PC.wanted({"status": "none"}, [], MR.section("used", requirements=std))
    assert PC.wanted({"status": "used", "entries": [{"ask": "refine"}]}, [])


def test_nothing_is_costed_without_the_stages_sized_plan(monkeypatch):
    from meshpipeline.application import geometry_check as GC
    monkeypatch.setattr(GC, "read_check", lambda sid: {"source": {"x": 1}, "facts": {}})
    called = []
    monkeypatch.setattr(PC, "_measured", lambda *a, **k: called.append(1))
    section = {"status": "used", "entries": [{"ask": "refine", "parts": ["Feature_1"]}]}
    assert PC.for_reading("s1", section, []) is None and not called
    # and nothing to cost: not even the check is read - the reading keeps a marker, so the next one knows the plan
    # before it was the team's standard alone
    monkeypatch.setattr(GC, "read_check", lambda sid: pytest.fail("read"))
    assert PC.for_reading("s1", {"status": "none"}, []) == {"rule": "NOTE-26", "status": PC.NOTHING}
