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
    monkeypatch.setattr(G, "_had", {}, raising=False)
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
    assert meta["hold-lease"] == G.hold_url("job-1") and meta["hold-stale"] == str(G.HOLD_STALE_S) and "mesh-run" not in meta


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
    assert not cloud.vms and cloud.asked == [M, M2]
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
    asked: list[str] = []

    def lost(**kw):
        asked.append(kw["machine"])
        raise G.SubmissionIndeterminate("transport")
    monkeypatch.setattr(G, "_insert", lost)
    said: list = []
    with ME.taking_over("job-1", "s1"), mesh_progress.relaying(said.append):
        ME.machine_settled()
        assert BM.machine_for(*BUILD) == ""
    assert asked == [M] and not said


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
