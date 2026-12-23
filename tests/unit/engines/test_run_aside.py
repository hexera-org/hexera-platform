# Responsibility: Pin a run of no job (the inside of a mesh just delivered) on its conversation's mesh machine: lent only
#   while no job has it and only where it fits, stopped and cleared the moment the next Proceed takes the machine, never
#   the end of that machine, and never a word about the job the worker is on meanwhile.
# Boundaries: Compute Engine, Cloud Storage and time are stood in for (test_machine_before_proceed's Cloud,
#   test_mesh_on_a_vm's exchange); what the run does there is tests/unit/workspace/test_inside_on_machine.py's.
from __future__ import annotations

import json
import time

import pytest
from tests.unit.engines import test_machine_before_proceed as P
from tests.unit.engines import test_mesh_on_a_vm as X

from meshpipeline.adapters.mesh_execution import cloud_run_client as C
from meshpipeline.adapters.mesh_execution import gce_vm as G
from meshpipeline.application.native_submission import ClaimingMeshExecutor
from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.contracts import mesh_machine as MM
from meshpipeline.contracts import progress_clock

RUN = {"input_uri": "gs://b/i", "output_uri": "gs://b/o", "engine": "flow_inside", "timeout": 60}


@pytest.fixture
def over(monkeypatch) -> dict[str, bool]:
    """Which runs are over, by their id; one not named still goes on."""
    out: dict[str, bool] = {}
    monkeypatch.setattr(G, "_last_run", lambda v: (
        not (r := G._meta(v).get("mesh-run", "").partition("|")[0]) or out.get(r, False), 0.0))
    return out


@pytest.fixture
def cloud(monkeypatch, over):
    c = P.Cloud(monkeypatch)
    G.warm_session_vm("s1", MM.READY_MACHINES)
    c.say_ready()
    return c


def _vm(cloud) -> dict:
    return next(iter(cloud.vms.values()))


def _meets(monkeypatch, cloud, over, *, stops: bool = True) -> list[float]:
    """Time passes, and the machine ends a run it was told to stop (or does not)."""
    waits: list[float] = []

    def look(s):
        waits.append(s)
        asked = G._meta(_vm(cloud)).get("mesh-stop")
        if stops and asked:
            over[asked] = True
    monkeypatch.setattr(G.time, "sleep", look)
    return waits


# ============================================================================================== whose machine, and when
def test_it_goes_to_the_conversation_s_machine_and_keeps_it_no_longer_than_it_would_have_stayed(cloud):
    before = dict(cloud.holds)
    ref, machine = G.lend_session_vm("s1", **RUN, gib=1.0)
    meta = G._meta(_vm(cloud))
    assert machine == P.M and ref.lent and meta["mesh-run"].startswith(f"{ref.run}|gs://b/i|gs://b/o|flow_inside|")
    assert cloud.holds == before and not _vm(cloud)["labels"].get("job") and len(cloud.vms) == 1


@pytest.mark.parametrize("why", ["a job has it", "too small", "idle", "still booting", "busy", "another conversation",
                                 "a job took it since it was read"])
def test_it_is_lent_only_while_nobody_needs_it_and_where_it_fits(cloud, over, monkeypatch, why):
    gib = 1e6 if why == "too small" else 1.0
    if why == "a job has it":
        G.adopt_session_vm("job-1", "s1")
    elif why == "idle":
        old = time.time() - G.WARM_IDLE_S
        cloud.holds[G.warm_holder("s1")] = (old, old)
    elif why == "still booting":
        cloud.ready.clear()
    elif why == "busy":
        cloud.hand(_vm(cloud), {"mesh-run": "r1|i|o"})
    elif why == "a job took it since it was read":
        monkeypatch.setattr(G, "_hand_over", lambda vm, meta, as_read=False: not as_read)
    was = G._meta(_vm(cloud))
    assert G.lend_session_vm("s2" if why == "another conversation" else "s1", **RUN, gib=gib) is None
    assert G._meta(_vm(cloud)) == was and not cloud.gone


# ============================================================================================================= Proceed
@pytest.mark.parametrize("still_on", [True, False])
def test_proceed_has_the_machine_at_once_as_if_nothing_had_run_on_it(cloud, over, monkeypatch, still_on):
    ref, _machine = G.lend_session_vm("s1", **RUN, gib=1.0)
    over[ref.run] = not still_on
    waits = _meets(monkeypatch, cloud, over)
    assert G.adopt_session_vm("job-1", "s1") == P.M
    assert sum(waits) == (G.STOP_LOOK_S if still_on else 0)
    meta = G._meta(_vm(cloud))
    assert not any(meta[k] for k in ("mesh-run", "mesh-stop", "input-uri", "output-uri"))
    assert G.ready_machine("job-1") == P.M
    held, _free = G._held_vm("other", "job-1", P.M, meta={"mesh-run": "r2", "engine": "bodyfit"}, timeout=3600)
    assert held is not None and len(cloud.vms) == 1 and not cloud.gone


def test_a_run_that_will_not_stop_costs_the_job_that_machine_never_its_mesh(cloud, over, monkeypatch):
    G.lend_session_vm("s1", **RUN, gib=1.0)
    waits = _meets(monkeypatch, cloud, over, stops=False)
    assert G.adopt_session_vm("job-1", "s1") == "" and sum(waits) == G.STOP_WAIT_S and not cloud.vms


def test_a_machine_at_work_is_not_ending_itself_however_long_the_conversation_was_idle(cloud, over, monkeypatch):
    """Its own look at its hold comes only between two runs (gce_vm.STARTUP_SCRIPT)."""
    G.lend_session_vm("s1", **RUN, gib=1.0)
    old = time.time() - 2 * G.WARM_IDLE_S
    cloud.holds[G.warm_holder("s1")] = (old, old)
    _meets(monkeypatch, cloud, over)
    assert G.adopt_session_vm("job-1", "s1") == P.M and not cloud.gone


# ======================================================================================================== the exchange
@pytest.fixture
def executor(cloud, over, monkeypatch, tmp_path):
    """The mesh executor as the worker has it, over the stood-in cloud: `ends` is how a run that is handed over ends."""
    box = type("Box", (), {})()
    box.bucket, box.own, box.ends = X._Bucket(), [], {"rc": 0, "timed_out": False, "inside": {"bytes": 7}}
    monkeypatch.setattr(C, "require_cloudrun_config", lambda: None)
    monkeypatch.setattr(C, "worker_room", lambda *a, **k: None)
    monkeypatch.setattr("meshpipeline.adapters.mesh_execution.gcs_exchange.storage_client",
                        lambda: type("S", (), {"bucket": lambda self, n: box.bucket})())

    def ran(output_uri):
        from meshpipeline.artifact_keys import result_key_beside
        key = output_uri[len("gs://b/"):]
        box.bucket.store |= {key: X._out_tar(), result_key_beside(key): json.dumps(box.ends).encode()}

    def hand(vm, meta, *, as_read=False):
        if meta.get("mesh-run"):
            over[meta["mesh-run"].partition("|")[0]] = True
            ran(meta["output-uri"])
        return cloud.hand(vm, meta)

    def start(on_vm, bucket, in_key, out_key, *, timeout, **kw):
        box.own.append(on_vm)
        ran(f"gs://{bucket}/{out_key}")
        return C.CloudRunOperationReference("projects/p/locations/r/operations/o1"), None, timeout
    monkeypatch.setattr(G, "_hand_over", hand)
    monkeypatch.setattr(C, "_start_or_fall_back", start)
    was = ME._executor
    ME.set_mesh_executor(ClaimingMeshExecutor(C.CloudRunMeshExecutor()))
    box.ws = tmp_path / "ws"
    box.ws.mkdir()
    yield box
    ME.set_mesh_executor(was)


def test_its_result_comes_home_and_the_machine_stays(executor, cloud):
    assert ME.has_machines()
    out = ME.run_aside(executor.ws, engine="flow_inside", timeout=60, session_id="s1")
    assert (out["rc"], out["inside"], out["ran_on"]["machine"], out["given_way"]) == (0, {"bytes": 7}, P.M, False)
    assert not cloud.gone and not executor.own and not executor.bucket.store and not G._meta(_vm(cloud)).get("mesh-stop")


def test_one_stopped_for_a_proceed_says_so(executor, cloud):
    executor.ends = {"rc": -3, "vm_ended": {"why": G.END_STOPPED, "exit_code": "137"}}
    out = ME.run_aside(executor.ws, engine="flow_inside", timeout=60, session_id="s1")
    assert out["given_way"] and out["rc"] != 0 and not cloud.gone


@pytest.mark.parametrize("only_there", [True, False])
def test_with_no_machine_of_its_conversation_it_has_its_own_when_it_may(executor, cloud, only_there):
    cloud.vms.clear()
    out = ME.run_aside(executor.ws, engine="flow_inside", timeout=60, session_id="s1", only_there=only_there)
    assert (out["rc"] == 0, len(executor.own)) == ((False, 0) if only_there else (True, 1))
    assert not out["given_way"] and not executor.bucket.store


def test_it_says_nothing_of_the_job_the_worker_is_on(executor, monkeypatch, tmp_path):
    marks = [tmp_path / "remote", tmp_path / "progress"]
    progress_clock.reset()
    progress_clock.set_marks(remote=str(marks[0]), progress=str(marks[1]))
    try:
        ME.run_aside(executor.ws, engine="flow_inside", timeout=60, session_id="s1")
        with progress_clock.aside():
            progress_clock.remote_heard()
        assert progress_clock.seconds_since() is None and not any(m.exists() for m in marks)
        progress_clock.touch()
        assert progress_clock.seconds_since() is not None and marks[1].exists()
    finally:
        progress_clock.set_marks(remote=None, progress=None)
        progress_clock.reset()


def test_without_a_cloud_there_are_no_machines(monkeypatch):
    monkeypatch.setattr(C.provcfg, "GCP_PROJECT_ID", "")
    assert not C.CloudRunMeshExecutor().has_machines()
    was = ME._executor
    ME.set_mesh_executor(None)
    try:
        assert not ME.has_machines()
    finally:
        ME.set_mesh_executor(was)
