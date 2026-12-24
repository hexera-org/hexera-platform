# Responsibility: THE CHAT NEVER SAYS A MESH IS DELIVERED BEFORE THE RUN HANDED IT OVER (Areen, 22 Dec, dev-areen: in the review
#   step the chat said "mesh 4 delivered: 2,362,014 tetrahedra" and the page had nothing to download; each answer opened with
#   "This is just a question"): one run of our own is recorded with the real driver and answered at every moment - building,
#   rebuilding, chosen, in the checks, in the review, refused, handed over, failed, stopped, its machine lost, lost for good -
#   and the exact text Opus is given is read: the step the page shows, the mesh being gone over, what was handed over.
# Boundaries: real gmsh; FEA by its own job, CFD by its own job with gmsh standing in for the mesher (recorded_run.py). Recorded
#   replies: what the real model then says is not tested here.
# Collaborates with: recorded_run.py, engineer/session.py, engineer/handover.py, engineer/ws_tools/take_ready.py,
#   application/run_state.py.
from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

pytest.importorskip("gmsh")

from tests.unit.engineer.recorded import reply, result  # noqa: E402
from tests.unit.engineer.recorded_run import JOB, Run  # noqa: E402

ASKED = "is mesh 4 done? how many elements does it have"
#: the moments of a run that has not ended, with the step the page shows then
GOING = {"first build": "Creating the mesh", "rebuild": "Creating the mesh", "chosen": "Creating the mesh",
         "checks": "Reviewing the mesh", "review": "Reviewing the mesh", "refused": "Designing the mesh", "machine lost": None,
         "machine lost in a build": None, "started over": "Checking your CAD"}
#: ... of those, the ones Opus has chosen its mesh in and nothing sent it back
OPUS_CHOSE = ("chosen", "checks", "review")
#: how it can end with nothing handed over: the status the page shows
GAVE_NOTHING = {"failed": "Not delivered", "stopped": "Stopped", "lost for good": "Not delivered"}
CALLS_IT_DELIVERED = ("THE LAST DELIVERED MESH", "A MESH WAS DELIVERED")


@pytest.fixture(scope="module", params=["", "cfd"], ids=["fea", "cfd"])
def recorded(request, tmp_path_factory):
    mp = pytest.MonkeyPatch()
    try:
        run = Run(tmp_path_factory.mktemp("run"), request.param)
        run.record(mp)
        yield run
    finally:
        mp.undo()


def now(text: str) -> dict:
    """THE RUN NOW, as the turn's text carries it."""
    return json.JSONDecoder().raw_decode(text[text.index("THE RUN NOW, "):].split("): ", 1)[1])[0]


@pytest.mark.parametrize("moment", GOING)
def test_while_the_run_goes_on_nothing_is_called_delivered(recorded, moment):
    def minutes() -> float:
        return (datetime.now(UTC) - recorded.job.created_at).total_seconds() / 60
    before = minutes()
    got = recorded.ask(moment, ASKED)
    after = minutes()
    assert not [w for w in CALLS_IT_DELIVERED if w in got.text], got.text
    run = now(got.text)
    assert run["going"] is True and run["handed_over"] is False and run["their_build"] == "#4"
    # (the run was begun once for this whole file: what it has run for grows while the tests before this one run)
    # (told to a tenth of a minute, 0.05 either way, from a start that is kept to the whole second, up to 0.017 earlier)
    assert before >= 27 and before - 0.07 <= run["running_for"]["minutes"] <= after + 0.07
    assert (run.get("step") or {}).get("name") == GOING[moment]
    assert GOING[moment] is None or run["step"]["for"]["seconds"] >= 0
    assert ("in_review" in run) is (moment in OPUS_CHOSE)
    assert "nothing of it is theirs yet" in got.text


def test_in_the_review_opus_knows_the_mesh_being_gone_over_and_its_count(recorded):
    got = recorded.ask("review", ASKED)
    run = now(got.text)
    kept = got.session.s["builds"][run["in_review"]["build"]]
    assert run["in_review"]["elements"] == kept["elements"] > 0
    assert run["step"]["doing"] == "Looking at the mesh from every side"
    assert not run.get("ready") and not run.get("building")
    # and nothing it can look up says otherwise
    assert got.session.s["delivered"] is None and not got.session._user_meshes()


def test_the_true_answer_passes_the_number_check_and_reaches_the_user(recorded):
    """What Opus is now given is enough to answer with: the count, the step and the times are numbers it may say."""
    from meshpipeline.contracts.model_inference import is_effort_mark

    def truth(messages):
        said = [m for m in messages if not is_effort_mark(m)][-1]["content"]
        run = now(said if isinstance(said, str) else said[0]["text"])
        words = (f"Not yet: the mesh of {run['in_review']['elements']:,} elements is being reviewed, {run['running_for']['minutes']:g} "
                 "minutes into the run. You can take it when the run ends.")
        truth.words = words
        return reply(("reply", {"message": words, "about_run": "question"}))
    got = recorded.ask("review", ASKED, first=truth)
    assert len(got.eng.requests) == 1 and got.out.messages == [truth.words]


def test_the_ready_mesh_and_the_running_build_are_told_during_a_rebuild(recorded):
    run = now(recorded.ask("rebuild", ASKED).text)
    assert [r["build"] for r in run["ready"]] == ["b1"] and run["building"]["build"] == "b2"
    first = now(recorded.ask("first build", ASKED).text)
    assert first["ready"] == [] and first["building"]["build"] == "b1"


def test_a_refused_mesh_is_said_as_refused_and_the_run_as_building_again(recorded):
    run = now(recorded.ask("refused", ASKED).text)
    assert run["sent_back"] == ["3 elements are inside out"] and "in_review" not in run


@pytest.mark.parametrize("moment", ["machine lost", "machine lost in a build"])
def test_a_run_whose_machine_was_lost_waits_for_the_next_one(recorded, moment):
    """Nothing of the lost machine is told as going on: real Opus said "the 6 mm one is the one going to you" of a mesh that
    went with it, and a build that machine was making was still said to run."""
    run = now(recorded.ask(moment, ASKED).text)
    assert "taken back" in run["waits"] and run["waiting_for"]["seconds"] >= 0
    assert run["ready"] == [] and not {"step", "in_review", "building", "between_builds", "builds_so_far", "started_over"} & set(run)


def test_a_run_begun_again_on_another_machine_says_so(recorded):
    run = now(recorded.ask("started over", ASKED).text)
    assert "taken back" in run["started_over"]["why"] and run["ready"] == []
    assert not {"waits", "waiting_for", "in_review", "building", "builds_so_far"} & set(run)


def test_a_line_nobody_measured_is_said_as_that_and_as_no_miss(recorded):
    """Real Opus told the user a ready mesh "doesn't meet everything on your card yet": one line had no measure."""
    (ready,) = now(recorded.ask("rebuild", ASKED).text)["ready"]
    unmeasured = ready.get("not_measured", [])
    assert not ready.get("misses") and ready["meets_everything_asked"] is (not unmeasured)
    if recorded.flow:
        assert unmeasured == ["about 6 mm"]


def test_what_the_plan_alone_set_is_said_when_nobody_measured_it_and_never_counted_as_asked():
    from meshpipeline.engineer import asked_by as AB
    from meshpipeline.engineer import ready_mesh as RM
    size = {"id": "A1", "says": "about 6 mm", "kind": "asked", "source": AB.PLAN}
    layers = {"id": "A2", "says": "5 layers", "kind": "asked", "source": AB.WORDS}
    row = RM.row_of("b1", {"verdicts": {"A2": True}}, [size, layers])
    assert row["not_measured"] == ["about 6 mm"] and row["meets"] == ["5 layers"] and row["meets_everything_asked"] is True


def test_once_handed_over_the_mesh_is_the_delivered_one(recorded):
    got = recorded.ask("handed over", ASKED, running=False)
    assert "THE LAST DELIVERED MESH" in got.text and "HANDED NOTHING OVER" not in got.text
    # (it is called by its number in the Builds list: real Opus called build #4 "mesh 1")
    assert got.session.s["delivered"] == "b1" and got.session._user_meshes() == {"b1": 4} and '"their_build": "#4"' in got.text
    # a message sent during the run and answered after its end is told the end, not a run that goes on
    late = recorded.ask("handed over", ASKED)
    run = now(late.text)
    assert run["going"] is False and run["handed_over"] is True and "A RUN IS GOING NOW" not in late.text


@pytest.mark.parametrize("moment", GAVE_NOTHING)
def test_a_run_that_ended_with_nothing_is_neither_going_nor_delivered(recorded, moment):
    got = recorded.ask(moment, ASKED, running=False)
    assert not [w for w in CALLS_IT_DELIVERED if w in got.text], got.text
    assert "THE LAST RUN HANDED NOTHING OVER" in got.text and "they have no mesh" in got.text
    assert "A RUN IS GOING NOW" not in got.text and got.session.s["delivered"] is None
    late = recorded.ask(moment, ASKED)
    run = now(late.text)
    assert run["going"] is False and run["handed_over"] is False and run["status"] == GAVE_NOTHING[moment]
    assert "A RUN IS GOING NOW" not in late.text and not [w for w in CALLS_IT_DELIVERED if w in late.text]


def _had_b2(s: dict) -> None:
    """The same record on a part that had a mesh before this run: b2, handed over by an earlier job."""
    s["handover"]["before"] = "b2"
    s["turns"].insert(0, {"job": "earlier", "delivered": "b2", "builds": ["b2"]})


def test_with_an_earlier_mesh_that_one_is_the_users_until_the_new_one_is_handed_over(recorded):
    def delivered(text):
        i = text.index("changes only what the user said): ")
        return json.JSONDecoder().raw_decode(text[i:].split("): ", 1)[1])[0]["build"]
    got = recorded.ask("review", ASKED, record=_had_b2)
    assert delivered(got.text) == "b2" and now(got.text)["in_review"]["build"] == "b1"
    assert got.session._user_meshes() == {"b2": 1}
    got = recorded.ask("stopped", ASKED, running=False, record=_had_b2)
    assert delivered(got.text) == "b2" and "the mesh they have is still b2" in got.text
    got = recorded.ask("handed over", ASKED, running=False, record=_had_b2)
    assert delivered(got.text) == "b1" and got.session._user_meshes() == {"b2": 1, "b1": 4}


def test_it_is_said_once_and_the_record_stays_true(recorded):
    """The turn that finds the run gave nothing keeps that in the record: the next one starts from it and is not told again."""
    import asyncio

    from tests.unit.engineer.recorded import Recorded
    got = recorded.ask("failed", ASKED, running=False)
    s = got.session
    s.engineer = Recorded([reply(("reply", {"message": "Nothing yet."}))])
    with recorded.ledger():
        asyncio.run(s.talk("and now?"))
    from meshpipeline.contracts.model_inference import is_effort_mark
    said = [m for m in s.engineer.requests[0][0] if not is_effort_mark(m)][-1]["content"]
    assert "HANDED NOTHING OVER" not in (said if isinstance(said, str) else said[0]["text"])
    assert not s.s.get("handover") and s.s["builds"]["b1"]["not_handed_over"] == "not_delivered"


@pytest.mark.parametrize("moment", ["review", "failed"])
def test_the_record_opus_looks_up_says_who_has_which_mesh(recorded, moment):
    got = recorded.ask(moment, ASKED, ("look_record", {}), running=moment == "review")
    seen = result(got.eng.requests[1][0], "look_record")
    row = next(b for b in seen["builds"] if b["build"] == "b1")
    assert seen["delivered_now"] is None and row["user_mesh"] is None
    assert row["handed_over"].startswith("not yet" if moment == "review" else "never")
    turn = seen["turns"][0]
    assert turn["delivered"] is None and turn["chose"] == "b1"


def test_the_report_tool_never_tells_opus_the_mesh_was_delivered(recorded):
    got = recorded.ask("review", ASKED)
    (said,) = [json.loads(m["content"]) for m in got.sent if m.get("role") == "tool" and '"chosen"' in str(m.get("content"))]
    assert said["chosen"] == "b1" and said["handed_over"] is False
    assert '"delivered": "b1"' not in json.dumps(got.sent).replace('\\"', '"')


@pytest.mark.parametrize(("moment", "has"), [("review", "already_chosen"), ("handed over", "run_is_over"),
                                             ("stopped", "run_is_over")])
def test_taking_a_mesh_answers_by_how_the_run_really_stands(recorded, moment, has):
    from meshpipeline.engineer import ready_mesh as RM
    got = recorded.ask(moment, "just give me the mesh you have", ("take_ready_mesh", {"why": "they want it now"}))
    said = result(got.eng.requests[1][0], "take_ready_mesh")
    assert has in said and RM.taken(JOB) is None               # nothing was marked: there is no build to stop
    if has == "run_is_over":
        assert said["handed_over"] is (moment == "handed over")


def test_a_second_turn_of_the_same_run_knows_its_first_mesh_was_not_handed_over(recorded):
    got = recorded.again("refused", "[The product's check after your turn refused the mesh you chose.]")
    assert "THE MESH YOU CHOSE EARLIER IN THIS RUN" in got.text and "THE LAST DELIVERED MESH" not in got.text
    from meshpipeline.engines.fea_engineer import asked_words
    assert "Your last mesh is unchanged" not in asked_words(got.session)
    # and the same commands again are refused as that mesh's, never as "the mesh the user has"
    import asyncio

    from meshpipeline.engineer.session import TurnOutcome
    s = got.session
    # (what it says it builds is the page's number too: "Building mesh 4", never the count of the meshes given so far)
    assert s.t["their_number"] == 4 and s.doing_words("build") == "Building mesh 4…"
    s.t["echo"], s.s["controls"] = "The part at about 6 mm.", s.s["builds"]["b1"]["controls"]
    with recorded.ledger():
        said = asyncio.run(s._t_build({}, TurnOutcome()))["refused"]
    assert "b1, which you chose earlier in this run" in said and "the user has" not in said


def test_a_question_is_answered_and_nothing_asks_opus_to_say_what_kind_of_message_it_is(recorded):
    for moment in ("rebuild", "review"):
        said = recorded.ask(moment, ASKED).text.split("THE RUN NOW, from")[0]
        assert "its first words answer it" in said
        assert not [w for w in ("Say which", "question: just answer it", "Their message is kept") if w in said]
    # where a change goes is still said, for a change alone
    assert "it goes on the card when this run ends, for their Proceed" in said
    early = recorded.ask("first build", "make it finer", into="this").text
    assert "the run reads it before its first build" in early


def test_the_ledger_out_of_reach_is_said_as_not_known(recorded, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("no database")
    monkeypatch.setattr(recorded, "list_builds", broken)
    got = recorded.ask("review", ASKED)
    run = now(got.text)
    assert "handed_over" not in run and "could not be read" in got.text
    assert not [w for w in CALLS_IT_DELIVERED if w in got.text]
    got = recorded.ask("review", ASKED, running=False)
    assert "could not be read just now" in got.text and not [w for w in CALLS_IT_DELIVERED if w in got.text]


def test_the_mesh_of_the_page_is_marked_delivered_only_once_it_is(recorded):
    from meshpipeline.application import build_graph as BG
    for moment, want in (("review", False), ("failed", False), ("handed over", True)):
        recorded.go(moment)
        row = recorded.list_builds("s")[0]
        nodes = BG.graph_of(row, trace=BG.read_trace(JOB), events=BG.parse_events(recorded.log))["nodes"]
        assert bool([n for n in nodes if n.get("delivered")]) is want, moment


def test_the_pipeline_shows_no_mesher_running_while_the_run_has_no_machine(recorded):
    from meshpipeline.application import build_graph as BG
    for moment, runs in (("rebuild", [False, True]), ("machine lost in a build", [False])):
        recorded.go(moment)
        events = BG.parse_events(recorded.log)
        # (the log's `meshed` and the next `meshing`: b2 had begun; lost with its machine it is no build)
        assert [r["running"] for r in BG.mesher_runs(events)] == runs, moment


def test_a_turn_no_job_of_the_part_follows_hands_its_mesh_over_itself(recorded):
    """A study's worker (no job) and a run of no conversation (no row to read): the mesh is delivered when it is chosen."""
    from meshpipeline.engineer.session import TurnOutcome
    s = recorded.ask("review", ASKED).session
    for job, sid in (("", "s1"), ("j9", "")):
        s.job_id, s.session_id = job, sid
        s.s["handover"], s.s["delivered"], s.t = None, None, {"best": "b2"}
        s._mark_delivered(TurnOutcome())
        assert s.s["delivered"] == "b2" and not s.s["handover"]
