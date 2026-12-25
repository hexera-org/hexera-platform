# Responsibility: Pin that a job whose conversation has no mesh machine asks for one the moment it starts (RUN-20): beside the
# run, one a job, held and given back like any other, and told once when none can be had.
# Boundaries: Compute Engine and the bucket are test_machine_before_proceed's stand-ins; the executor, the take-over and what
# the builds ask are the platform's own.
from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.unit.engines import test_machine_before_proceed as BEFORE
from tests.unit.engines.test_machine_before_proceed import Cloud

from meshpipeline.adapters.mesh_execution import gce_vm as G
from meshpipeline.adapters.mesh_execution import vm_sweep as S
from meshpipeline.adapters.mesh_execution.cloud_run_client import CloudRunMeshExecutor
from meshpipeline.application import execution_fence
from meshpipeline.application import native_submission as NS
from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.contracts import mesh_machine as MM
from meshpipeline.contracts import mesh_progress
from meshpipeline.engines import build_machine as BM

M, M2 = MM.READY_MACHINES
BUILD = ("meshpipeline.engineer.routes.gmsh_fea", ["build", "/x/builds/b1/job.json"])
NONE = "No fast machine is free right now, so your mesh is built on a smaller one"


@pytest.fixture
def cloud(monkeypatch):
    c = Cloud(monkeypatch)
    for known in ("_had", "_given", "_replaced"):
        monkeypatch.setattr(G, known, type(getattr(G, known, set()))(), raising=False)
    c.answer = threading.Event()                    # (Compute Engine's answer to an insert, when a test holds it back)
    c.answer.set()
    insert = c.insert

    def answered(**kw):
        assert c.answer.wait(20)
        ref = insert(**kw)
        for vm in c.vms.values():                   # (a machine is described with its disk's size beside the disk)
            vm["disks"][0].setdefault("diskSizeGb", vm["disks"][0]["initializeParams"]["diskSizeGb"])
        return ref
    monkeypatch.setattr(G, "_insert", answered)
    monkeypatch.setattr(ME, "_executor", NS.ClaimingMeshExecutor(CloudRunMeshExecutor()))
    monkeypatch.setattr(execution_fence, "current_ownership", lambda: SimpleNamespace(job_id="job-1"))
    return c


def _wait(true, limit=10.0):
    end = time.monotonic() + limit
    while not true():
        assert time.monotonic() < end, "it did not come"
        time.sleep(0.01)


def _up(cloud):
    """The machine asked for has booted and pulled its image."""
    _wait(lambda: cloud.vms)
    cloud.say_ready()


def _idle(cloud):
    """The conversation's machine ended itself: nobody wrote for longer than it waits."""
    G.warm_session_vm("s1", MM.READY_MACHINES)
    cloud.vms.clear()
    cloud.asked.clear()


@pytest.mark.parametrize("before", [lambda c: None, _idle], ids=["never had one", "ended itself"])
def test_a_job_that_finds_no_machine_asks_for_one_and_its_next_build_runs_on_it(cloud, before):
    """dev-areen, 23 Dec: Proceed 55 minutes after the last message; every build of the run went to the 4-core worker."""
    before(cloud)
    cloud.answer.clear()
    with ME.taking_over("job-1", "s1"):
        t0 = time.monotonic()
        assert BM.machine_for(*BUILD) == ""                         # the first build begins at once, where it always did
        assert time.monotonic() - t0 < 2.0
        cloud.answer.set()
        _up(cloud)
        assert BM.machine_for(*BUILD) == M                          # ... and the next one on the machine
    vm, = cloud.vms.values()
    meta = G._meta(vm)
    assert vm["labels"]["job"] == G.job_label("job-1") and cloud.asked == [M]
    assert meta["hold-lease"] == G.hold_url("job-1") and meta["hold-stale"] == str(G.WARM_IDLE_S) and "mesh-run" not in meta


def test_it_is_held_by_its_job_and_goes_the_way_of_every_job_s_machine(cloud):
    with ME.taking_over("job-1", "s1"):
        _up(cloud)
        vm, = cloud.vms.values()
        assert "job-1" in cloud.holds                               # (renewed from now by hold_job_machines, as any)
        ask = {"bucket": "b", "result_written": lambda *a: False, "owner": lambda r: None}
        later = time.time() + S.OWNER_GRACE_S + 60
        assert S.decide(vm, now=later, hold_age=lambda j: 30.0, job_live=lambda j: True, **ask) == ""
        assert S.decide(vm, now=later, hold_age=lambda j: 30.0, job_live=lambda j: False, **ask)
        held, _free = G._held_vm("another-name", "job-1", M, meta={"mesh-run": "r1", "engine": "gmsh"}, timeout=3600)
        assert held is not None and len(cloud.vms) == 1             # its run is handed to it, no second one started
        assert G.warm_session_vm("s1", MM.READY_MACHINES) == "taken"
        cloud.hand(vm, {"mesh-run": ""})
    ME.release_job_machines("job-1")
    assert not vm["labels"]["job"] and G._meta(vm)["hold-stale"] == str(G.WARM_IDLE_S)
    assert G.adopt_session_vm("job-2", "s1") == M and len(cloud.vms) == 1 and not cloud.gone


def test_never_two_for_one_job(cloud, monkeypatch):
    with ME.taking_over("job-1", "s1"):
        _up(cloud)
    # taken up again by another worker, in a job that has a machine by either name
    with ME.taking_over("job-1", "s1"):
        pass
    assert len(cloud.vms) == 1 and cloud.asked == [M]
    # one the conversation has is taken over, none asked for
    cloud.vms.clear()
    cloud.asked.clear()
    G.warm_session_vm("s2", MM.READY_MACHINES)
    with ME.taking_over("job-2", "s2"):
        pass
    assert len(cloud.vms) == 1 and cloud.asked == [M]
    # a turn of the conversation starts one in the very moment the job asks
    cloud.vms.clear()
    cloud.answer.clear()
    with ME.taking_over("job-3", "s3"):
        time.sleep(0.05)
        cloud.renew(G.warm_holder("s3"))
        cloud.insert(name=G.instance_name("", M, G.warm_holder("s3")), holder=G.warm_holder("s3"), machine=M, warm=True,
                     image="i", account="a", input_uri="", output_uri="", engine="cfd", timeout=0, disk_gb=100)
        cloud.answer.set()
    vm, = cloud.vms.values()
    assert vm["labels"]["job"] == G.job_label("job-3")


def test_a_run_that_needs_a_machine_of_its_own_waits_for_the_answer_and_then_has_that_one(cloud):
    cloud.answer.clear()
    threading.Timer(0.3, cloud.answer.set).start()
    with ME.taking_over("job-1", "s1"):
        ref = G.trigger_vm(input_uri="gs://b/i", output_uri="gs://b/o/1", engine="bodyfit", timeout=3600, operation_key="k",
                           decision={"machine": M}, holder="job-1")
    vm, = cloud.vms.values()
    assert ref.instance_name.endswith("/" + vm["name"]) and cloud.asked == [M]


def test_another_job_of_the_conversation_keeps_its_machine(cloud):
    with ME.taking_over("job-1", "s1"):
        _up(cloud)
    with ME.taking_over("job-2", "s1"):
        pass
    vm, = cloud.vms.values()
    assert vm["labels"]["job"] == G.job_label("job-1") and cloud.asked == [M]


def test_the_next_type_is_asked_for_when_the_first_is_refused(cloud):
    cloud.refuse = {M}
    with ME.taking_over("job-1", "s1"):
        _up(cloud)
        assert BM.machine_for(*BUILD) == M2
    assert cloud.asked == [M, M2]


@pytest.mark.parametrize("known", ["before the first build", "while it runs", "a flow case"])
def test_when_none_can_be_had_the_run_goes_on_and_the_user_reads_it_once(cloud, tmp_path, known):
    from meshpipeline.contracts import narration
    cloud.refuse = True
    cloud.answer.clear()
    said: list = []
    with ME.taking_over("job-1", "s1"), mesh_progress.relaying(said.append):
        if known != "while it runs":
            cloud.answer.set()
            ME.machine_settled()
        assert not said                                             # (nothing is built yet)
        for _build in range(3):
            if known == "a flow case":
                assert MM.use_ready(tmp_path, "job-1") is None
            else:
                assert BM.machine_for(*BUILD) == ""
        cloud.answer.set()
        ME.machine_settled()
    assert [s["key"] for s in said] == ["no_machine"] and narration.stage_words("no_machine")[1] == NONE
    assert not cloud.vms and cloud.asked[:2] == [M, M2]
    assert narration.plain(NONE) == NONE


def test_a_flow_case_waits_for_one_that_boots_as_before_and_leaves_a_late_one_for_the_next(cloud, monkeypatch, tmp_path):
    waits: list[float] = []

    def sleep(s):
        waits.append(s)
        if boots and sum(waits) >= 20:
            cloud.say_ready()
    monkeypatch.setattr(G.ready_machine, "__kwdefaults__", {"sleep": sleep})
    boots = True
    with ME.taking_over("job-1", "s1"):
        assert (MM.use_ready(tmp_path, "job-1") or {}).get("machine") == M and sum(waits) == 20
        boots = False
        cloud.ready.clear()
        waits.clear()
        (tmp_path / "b").mkdir()
        assert MM.use_ready(tmp_path / "b", "job-1") is None and sum(waits) == G.READY_WAIT_S
        assert len(cloud.vms) == 1
        cloud.say_ready()
        assert MM.use_ready(tmp_path / "b", "job-1")["machine"] == M


def test_no_machine_is_asked_for_where_none_is_of_use(cloud, monkeypatch):
    with ME.taking_over("job-1", "s1", ask=False):                  # a repair that builds no mesh
        pass
    with ME.taking_over("job-1", ""):                               # a run of no conversation
        pass
    monkeypatch.setattr(ME, "job_given_up", lambda *, fresh=False: ME.CANCELLED_BY_OWNER)
    with ME.taking_over("job-1", "s1"):                             # stopped before it began
        pass
    monkeypatch.undo()
    said: list = []
    monkeypatch.setattr(ME, "_executor", NS.ClaimingMeshExecutor(CloudRunMeshExecutor()))
    monkeypatch.setattr(G.provcfg, "GCP_MESH_BUCKET", "")
    with ME.taking_over("job-1", "s1"), mesh_progress.relaying(said.append):    # a stack without mesh machines
        assert BM.machine_for(*BUILD) == ""
    assert not cloud.asked and not cloud.vms and not said


def test_an_answer_that_never_came_starts_no_second_one_and_says_nothing(cloud, monkeypatch):
    asked: list[tuple[str, str]] = []

    def lost(**kw):
        asked.append((kw["machine"], kw["name"]))
        raise G.SubmissionIndeterminate("transport")
    monkeypatch.setattr(G, "_insert", lost)
    said: list = []
    with ME.taking_over("job-1", "s1"), mesh_progress.relaying(said.append):
        ME.machine_settled()
        assert BM.machine_for(*BUILD) == ""
    assert {m for m, _name in asked} == {M} and len(set(asked)) == 1 and not said     # (one name: never a second beside it)


@pytest.fixture
def clock(cloud, monkeypatch):
    """Time that passes at once, and machines that end themselves as the startup script does: by their hold and its age."""
    gone = [0.0]
    stand_in = SimpleNamespace(**{n: getattr(time, n) for n in ("monotonic", "sleep")}, time=lambda: time.time() + gone[0])
    monkeypatch.setattr(G, "time", stand_in)
    monkeypatch.setattr(BEFORE, "time", stand_in)
    renewed = {G.hold_url(h): h for h in ("job-1", G.warm_holder("s1"))}

    def on(minutes, *, held=None):
        for _ in range(minutes):
            gone[0] += 60
            if held:
                _wait(lambda: cloud.holds[held][0] >= stand_in.time() - 1.0)       # (its thread renews it every minute)
            for name, vm in list(cloud.vms.items()):
                meta = G._meta(vm)
                if stand_in.time() - cloud.holds[renewed[meta["hold-lease"]]][0] >= int(meta["hold-stale"]):
                    del cloud.vms[name], cloud.ready[G.READY_PREFIX + name]
    return on


def test_a_machine_stays_while_a_mesh_step_is_on_or_due_and_its_idle_time_otherwise(cloud, clock):
    """dev-areen, 23 Dec: 7 to 11 minutes of reading before the first build, and the machine was gone. 24 Dec: one stood idle
    through an hour in which nothing was due on it."""
    G.warm_session_vm("s1", MM.READY_MACHINES)
    cloud.say_ready()
    long = 4 * G.WARM_IDLE_S // 60
    with ME.hold_job_machines("job-1", every_s=0.005), ME.taking_over("job-1", "s1"):
        ME.machine_settled()
        clock(long, held="job-1")                                   # the part is read: its first mesh step is due
        assert BM.machine_for(*BUILD) == M and ME.machine_due(False)
        with ME._on_the_machine():
            clock(long, held="job-1")                               # ... and is on
        ME.machine_due(True)
        clock(long, held="job-1")                                   # its mesh is to be measured and solved on
        assert cloud.asked == [M] and len(cloud.vms) == 1
        _let_go(cloud)                                              # nothing is due: Opus thinks, or cannot be reached
        clock(G.WARM_IDLE_S // 60 - 2)
        assert BM.machine_for(*BUILD) == M
        ME.machine_due(True)
        clock(long, held="job-1")                                   # (a step came in time)
        _let_go(cloud)
        clock(G.WARM_IDLE_S // 60)
        assert not cloud.vms and cloud.asked == [M]
    with ME.hold_job_machines("job-1", due=False, every_s=0.005):   # a run that builds no mesh
        assert not ME.machine_due(False)


def _let_go(cloud):
    assert ME.machine_due(False)
    _wait(lambda: cloud.holds["job-1"].idle)


def test_a_worker_that_takes_a_run_over_finds_the_machine_the_one_before_had(cloud):
    """What a job had is known to the worker that gave it; the next one finds the job's machine by the job's name on it."""
    body = G.instance_body(name="mesh-big-own", zone="r-a", machine=M, image="i", account="a", input_uri="gs://b/in",
                           output_uri="gs://b/out", engine="bodyfit", timeout=1000, disk_gb=200, holder="job-1")
    cloud.vms["mesh-big-own"] = {**body, "id": "77", "zone": "r-a", "status": "RUNNING"}
    assert not G.had("job-1") and G.ready_machine("job-1") == M == G.had("job-1")


def _lost(cloud):
    _up(cloud)
    cloud.vms.clear()
    cloud.ready.clear()


def _refused(cloud):
    cloud.refuse = True


@pytest.mark.parametrize("before", [_lost, _refused], ids=["lost before any build", "refused at Proceed"])
def test_every_build_that_goes_without_asks_for_one_for_the_next(cloud, before):
    if before is _refused:
        before(cloud)
    with ME.taking_over("job-1", "s1"):
        ME.machine_settled()
        if before is _lost:
            before(cloud)
        assert BM.machine_for(*BUILD) == ""                         # this one begins at once, here
        ME.machine_settled()
        cloud.refuse = False
        if not cloud.vms:
            assert BM.machine_for(*BUILD) == ""
        _up(cloud)
        asked = len(cloud.asked)
        assert [BM.machine_for(*BUILD) for _ in range(3)] == [M] * 3
    assert len(cloud.asked) == asked and len(cloud.vms) == 1


@pytest.mark.parametrize(("before", "on"), [(_up, M), (_refused, ""), (_lost, "")], ids=["it is up", "it never had one", "it is lost"])
@pytest.mark.parametrize("module", sorted(BM.READS_A_MESH))
def test_what_only_reads_a_mesh_has_no_machine_started_for_it(cloud, before, on, module):
    """It takes the job's machine while that is up, and else begins beside the worker: nothing is asked for on its account."""
    if before is _refused:
        before(cloud)
    with ME.taking_over("job-1", "s1"):
        ME.machine_settled()
        if before is not _refused:
            _up(cloud)
            assert BM.machine_for(*BUILD) == M              # (its mesh was made there)
            before(cloud)
        cloud.refuse, asked, there = False, len(cloud.asked), len(cloud.vms)
        assert BM.machine_for(module, [*BM.PROGRAMS[module], BUILD[1][-1]]) == on
        ME.machine_settled()
        assert len(cloud.asked) == asked and len(cloud.vms) == there == bool(on)


def test_a_job_that_was_stopped_or_has_ended_asks_for_none(cloud, monkeypatch):
    before = threading.active_count()
    with ME.taking_over("job-1", "s1"):
        ME.machine_settled()
        _lost(cloud)
        monkeypatch.setattr(ME, "job_given_up", lambda *, fresh=False: ME.CANCELLED_BY_OWNER)
        assert BM.machine_for(*BUILD) == ""
        ME.machine_settled()
        assert cloud.asked == [M] and not cloud.vms
        monkeypatch.setattr(ME, "job_given_up", lambda *, fresh=False: None)
    assert BM.machine_for(*BUILD) == ""                             # (after the run's end nothing asks any more)
    assert cloud.asked == [M] and not cloud.vms and threading.active_count() <= before


def test_one_asked_for_again_and_never_used_goes_the_way_of_the_job_s_machine(cloud):
    """What it costs at most: the rest of the run, and then the minutes its conversation's machine waits for the user."""
    with ME.taking_over("job-1", "s1"):
        ME.machine_settled()
        _lost(cloud)
        assert BM.machine_for(*BUILD) == ""
        _up(cloud)
    vm, = cloud.vms.values()
    ME.release_job_machines("job-1")
    assert not vm["labels"]["job"] and G._meta(vm)["hold-stale"] == str(G.WARM_IDLE_S) and len(cloud.vms) == 1


def test_a_machine_that_still_boots_is_the_job_s_and_no_second_one_is_asked_for(cloud):
    with ME.taking_over("job-1", "s1"):
        for _build in range(3):
            assert BM.machine_for(*BUILD) == ""
            ME.machine_settled()
        _up(cloud)
        assert BM.machine_for(*BUILD) == M
    assert cloud.asked == [M] and len(cloud.vms) == 1


@pytest.mark.parametrize("taken", [False, True], ids=["one of its own", "its conversation's"])
@pytest.mark.parametrize(("refuse", "line"), [(False, "machine_gone"), (True, "no_machine")], ids=["a new one starts", "none left"])
def test_one_lost_before_any_build_is_told_in_one_line(cloud, taken, refuse, line):
    from meshpipeline.contracts import narration
    if taken:
        G.warm_session_vm("s1", MM.READY_MACHINES)
    said: list = []
    with ME.taking_over("job-1", "s1"), mesh_progress.relaying(said.append):
        ME.machine_settled()
        _lost(cloud)
        cloud.refuse = refuse
        assert not said
        for _build in range(3):
            assert BM.machine_for(*BUILD) == ""
            ME.machine_settled()
    assert [s["key"] for s in said] == [line]
    words = narration.stage_words(line)[1]
    assert narration.plain(words) == words and "smaller one" in words


def test_one_lost_after_it_was_seen_up_is_known_as_that_by_the_run_that_starts_the_next(cloud):
    run = {"input_uri": "gs://b/i", "engine": "gmsh", "timeout": 3600, "holder": "job-1"}
    with ME.taking_over("job-1", "s1"):
        _up(cloud)
        assert BM.machine_for(*BUILD) == M
        G.trigger_vm(**run, output_uri="gs://b/o/1", operation_key="k1", decision={"machine": M})
        assert not G.replaced("job-1") and len(cloud.vms) == 1                          # (it is there)
        _lost(cloud)
        assert BM.machine_for(*BUILD) == M and not cloud.vms                            # this build waits for its like
        G.trigger_vm(**run, output_uri="gs://b/o/2", operation_key="k2", decision={"machine": M})
        assert len(cloud.vms) == 1 and G.replaced("job-1") and not G.replaced("job-1")  # told once
        cloud.vms.clear()
        G.trigger_vm(**run, output_uri="gs://b/o/3", operation_key="k3", decision={"machine": "c2d-standard-112"})
        assert not G.replaced("job-1")                                                  # a bigger one was asked for: none lost


def test_a_machine_that_only_could_not_be_listed_is_not_called_lost(cloud, monkeypatch):
    said: list = []
    with ME.taking_over("job-1", "s1"), mesh_progress.relaying(said.append):
        _up(cloud)
        ME.machine_settled()
        monkeypatch.setattr(G, "list_vms", lambda session=None: [])
        assert BM.machine_for(*BUILD) == ""
        ME.machine_settled()
        assert not said and cloud.asked == [M] and len(cloud.vms) == 1


def test_every_job_goes_through_the_one_place_that_asks():
    """Proceed, "Mesh again", a change of a finished mesh, a change run that follows a run: each is a job, every job is run by
    run_pipeline, and its one way into the graph takes the machine over or asks for one."""
    import meshpipeline
    src = Path(meshpipeline.__file__).parent
    users = sorted(p.relative_to(src).as_posix() for p in src.rglob("*.py")
                   if "taking_over(" in p.read_text(encoding="utf-8") and p.name != "mesh_execution.py")
    assert users == ["application/pipeline_run.py"]
    run = (src / "application/pipeline_run.py").read_text(encoding="utf-8")
    assert run.count("taking_over(job_id, session_id") == 1 and run.count("await _invoke_with_heartbeat(graph)") >= 1
    owned = run[run.index("async def _invoke_with_heartbeat"):]
    # (the one run past it is a run nobody owns: a test's or a lab's)
    assert owned.index("if ownership is None") < owned.index("run_to_end(graph") < owned.index("taking_over(job_id")
