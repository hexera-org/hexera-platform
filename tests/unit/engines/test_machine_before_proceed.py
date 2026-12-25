# Responsibility: Pin the machine made ready before Proceed (RUN-20): one per conversation, kept by its turns, ending
# itself when they stop whatever became of the app, taken over by the job, and never in the way when late or refused.
# Boundaries: Compute Engine, Cloud Storage and time are stood in for; the startup script runs under bash with its
# commands stood in for (test_mesh_vm_cleanup's shims).
from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest
from tests.unit.engines import test_mesh_vm_cleanup as V

from meshpipeline.adapters.mesh_execution import gce_vm as G
from meshpipeline.adapters.mesh_execution import vm_sweep as S
from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.contracts import mesh_machine as MM

M = MM.READY_MACHINES[0]


class Cloud:
    """The region's VMs and the bucket's holds, as Compute Engine and Cloud Storage would answer."""

    def __init__(self, monkeypatch):
        self.vms: dict[str, dict] = {}
        self.holds: dict[str, tuple[float, float]] = {}
        self.ready: dict[str, bytes] = {}
        self.gone: list[str] = []
        self.refuse: bool | set[str] = False            # every type, or the ones named
        self.asked: list[str] = []
        monkeypatch.setattr(G.provcfg, "GCP_PROJECT_ID", "p")
        monkeypatch.setattr(G.provcfg, "GCP_REGION", "r")
        monkeypatch.setattr(G.provcfg, "GCP_MESH_BUCKET", "b")
        monkeypatch.setattr(G, "_job_container", lambda: ("reg/img", "sa"))
        monkeypatch.setattr(G, "list_vms", lambda session=None: list(self.vms.values()))
        monkeypatch.setattr(G, "describe_vm", lambda n, session=None: self.vms.get(n))
        monkeypatch.setattr(G, "_insert", self.insert)
        monkeypatch.setattr(G, "delete_vm", self.delete)
        monkeypatch.setattr(G, "_read_hold_or_none", self.holds.get)
        monkeypatch.setattr(G, "renew_job_hold", self.renew)
        monkeypatch.setattr(G, "_hand_over", self.hand)
        monkeypatch.setattr(G, "_set_labels", lambda vm, x: vm["labels"].update(x) is None)
        self.over: set[str] = set()                     # the jobs that have ended
        monkeypatch.setattr("meshpipeline.persistence.repositories.native_submission_repository.job_live",
                            lambda job: job not in self.over)
        monkeypatch.setattr("meshpipeline.adapters.mesh_execution.gcs_exchange.download_exchange_bytes",
                            lambda key, bucket=None: self.ready.get(key))

    def renew(self, holder, *, now=None, force=False, due=None):
        t = time.time()
        self.holds[holder] = G.Hold(t, self.holds.get(holder, (t, t))[1], due is False)

    def insert(self, *, name, holder, machine, warm=False, **kw):
        self.asked.append(machine)
        if self.refuse is True or machine in (self.refuse or ()):
            raise G.MachineRefused("no quota")
        if name in self.vms:
            raise G._NameTaken(name)
        body = G.instance_body(name=name, zone="r-a", machine=machine, holder=holder, warm=warm, **kw)
        self.vms[name] = {**body, "id": "77", "zone": "r-a", "status": "RUNNING",
                          "creationTimestamp": datetime.now(UTC).isoformat()}
        return G._ref(self.vms[name])

    def delete(self, ref, *, why):
        self.gone.append(why)
        self.vms.pop(ref.instance_name.rsplit("/", 1)[-1], None)
        return True

    def hand(self, vm, meta, *, as_read=False):
        have = {i["key"]: i["value"] for i in vm["metadata"]["items"]} | meta
        vm["metadata"]["items"] = [{"key": k, "value": v} for k, v in have.items()]
        return True

    def say_ready(self):
        for n in self.vms:
            self.ready[G.READY_PREFIX + n] = b"77"


@pytest.fixture
def cloud(monkeypatch):
    return Cloud(monkeypatch)


def test_one_machine_per_conversation_kept_by_its_turns(cloud):
    assert [G.warm_session_vm("s1", MM.READY_MACHINES) for _ in range(3)] == ["started", "renewed", "renewed"]
    assert len(cloud.vms) == 1
    vm = next(iter(cloud.vms.values()))
    meta = G._meta(vm)
    assert "mesh-run" not in meta and meta["hold-stale"] == "600" and meta["mesh-image"] == "reg/img"
    assert vm["scheduling"]["instanceTerminationAction"] == "DELETE" and int(vm["scheduling"]["maxRunDuration"]["seconds"])


def test_the_job_takes_it_and_its_run_starts_on_it(cloud):
    G.warm_session_vm("s1", MM.READY_MACHINES)
    assert G.adopt_session_vm("job-1", "s1") == M
    cloud.say_ready()
    assert G.ready_machine("job-1") == M
    held, _free = G._held_vm("mesh-big-other", "job-1", M, meta={"mesh-run": "r1", "engine": "bodyfit"}, timeout=3600)
    assert held is not None and len(cloud.vms) == 1 and not cloud.gone
    assert G.warm_session_vm("s1", MM.READY_MACHINES) == "taken"


def _job(vm) -> str:
    return vm["labels"]["job"]


def _ran(cloud, monkeypatch, *, done):
    """The conversation's machine with its job's run on it, over (`done`) or meshing."""
    G.warm_session_vm("s1", MM.READY_MACHINES)
    G.adopt_session_vm("job-1", "s1")
    cloud.say_ready()
    vm = next(iter(cloud.vms.values()))
    cloud.hand(vm, {"mesh-run": "r1|i|o", "output-uri": "gs://b/o", "input-uri": "gs://b/i"})
    over = {"r1": done}
    monkeypatch.setattr(G, "_last_run", lambda v: (over.get(G._meta(v).get("mesh-run", "").partition("|")[0], True), 0.0))
    return vm, over


def test_the_jobs_end_gives_it_back_and_the_next_proceed_takes_it_again(cloud, monkeypatch):
    vm, _over = _ran(cloud, monkeypatch, done=True)
    assert G.release_job_vms("job-1") == 0 and not cloud.gone
    meta = G._meta(vm)
    assert not vm["labels"]["job"] and not meta["mesh-run"] and meta["hold-stale"] == str(G.WARM_IDLE_S)
    assert meta["hold-lease"] == G.hold_url(G.warm_holder("s1"))
    ask = {"bucket": "b", "result_written": lambda *a: False, "owner": lambda r: None, "job_live": lambda j: False}
    assert S.decide(vm, now=time.time() + S.WARM_STALE_S + 60, hold_age=lambda j: 30.0, **ask) == ""
    assert G.warm_session_vm("s1", MM.READY_MACHINES) == "renewed"
    assert G.adopt_session_vm("job-2", "s1") == M and G.ready_machine("job-2") == M
    held, _free = G._held_vm("other", "job-2", M, meta={"mesh-run": "r2", "engine": "gmsh"}, timeout=3600)
    assert held is not None and len(cloud.vms) == 1 and not cloud.gone


def test_a_run_given_up_is_stopped_and_the_machine_kept(cloud, monkeypatch):
    vm, over = _ran(cloud, monkeypatch, done=False)
    assert G.stop_run(G._ref(vm)) and G._meta(vm)["mesh-stop"] == "r1"
    monkeypatch.setattr(G.time, "sleep", lambda s: None)
    waits: list[float] = []
    assert G._give_back(vm, sleep=lambda s: (waits.append(s), over.update(r1=True))) and len(waits) == 1


def test_proceed_right_after_a_stop_takes_the_same_machine(cloud, monkeypatch):
    """dev-areen, 22 Dec: the user stopped a build and pressed Proceed a minute later; the stopped job never gave the
    machine back, and the new job ran on the smaller one."""
    vm, over = _ran(cloud, monkeypatch, done=False)
    waits: list[float] = []

    def look(s):                                          # the machine ends the run it was told to stop
        waits.append(s)
        if G._meta(vm).get("mesh-stop") == "r1":
            over["r1"] = True
    monkeypatch.setattr(G.time, "sleep", look)
    monkeypatch.setattr(G._take_back, "__kwdefaults__", {"sleep": look})
    assert G.adopt_session_vm("job-2", "s1") == ""        # job-1 is still running: its machine stays with it
    assert _job(vm) == "job-1" and not G._meta(vm).get("mesh-stop") and not waits
    cloud.over.add("job-1")
    assert G.adopt_session_vm("job-2", "s1") == M
    assert _job(vm) == "job-2" and not G._meta(vm)["mesh-run"] and len(cloud.vms) == 1 and not cloud.gone
    assert 0 < sum(waits) <= G.STOP_WAIT_S
    # the first job's own stop arrives now, with the second one's run on the machine: that run is left alone
    cloud.hand(vm, {"mesh-run": "r2|i|o"})
    assert G.stop_run(G.VmReference(G._ref(vm).instance_name, run="r1")) and not G._meta(vm)["mesh-stop"]
    assert G.release_job_vms("job-1") == 0 and _job(vm) == "job-2" and not cloud.gone


def test_a_turn_after_a_stop_takes_it_back_and_a_run_that_will_not_stop_keeps_it(cloud, monkeypatch):
    vm, over = _ran(cloud, monkeypatch, done=True)
    cloud.over.add("job-1")
    assert G.warm_session_vm("s1", MM.READY_MACHINES) == "renewed" and not _job(vm) and not cloud.gone
    vm, over = _ran(cloud, monkeypatch, done=False)
    waits: list[float] = []
    assert not G._take_back("s1", sleep=waits.append) and sum(waits) == G.STOP_WAIT_S
    assert G._meta(vm)["mesh-stop"] == "r1" and _job(vm) == "job-1" and not cloud.gone


def test_a_machine_another_job_took_meanwhile_is_never_given_back_or_deleted(cloud, monkeypatch):
    vm, _over = _ran(cloud, monkeypatch, done=True)
    as_listed = {**vm, "labels": dict(vm["labels"])}      # read by the first job's end...
    vm["labels"]["job"] = "job-2"                         # ...and taken by the next one before it is changed
    monkeypatch.setattr(G, "list_vms", lambda session=None: [as_listed])
    monkeypatch.setattr(G, "_hand_over", lambda v, meta, session=None, as_read=False: v is vm)
    assert G.release_job_vms("job-1") == 0 and _job(vm) == "job-2" and not cloud.gone


def test_a_machine_changed_since_it_was_read_is_not_written_over(monkeypatch):
    import types
    posts: list[str] = []
    monkeypatch.setattr("meshpipeline.adapters.mesh_execution.cloud_run_client._access_token", lambda: "t")
    monkeypatch.setattr(G, "describe_vm", lambda n, session=None: {"name": n, "zone": "z", "metadata": {}})
    s = types.SimpleNamespace(post=lambda url, **kw: posts.append(url) or types.SimpleNamespace(status_code=412))
    assert not G._hand_over({"name": "n", "zone": "z"}, {"a": "1"}, session=s, as_read=True) and len(posts) == 1
    assert not G._hand_over({"name": "n", "zone": "z"}, {"a": "1"}, session=s) and len(posts) == 3


def test_one_still_meshing_or_too_old_is_deleted_at_the_jobs_end(cloud, monkeypatch):
    vm, over = _ran(cloud, monkeypatch, done=False)
    assert G.release_job_vms("job-1") == 1 and not cloud.vms
    vm, over = _ran(cloud, monkeypatch, done=True)
    vm["creationTimestamp"] = datetime.fromtimestamp(time.time() - G.HOLD_LIFETIME_S - 7200, UTC).isoformat()
    assert G.release_job_vms("job-1") == 1 and not cloud.vms


def test_only_a_conversations_machine_is_kept_by_a_stop(cloud):
    assert not G.stop_run(G.VmReference("projects/p/zones/z/instances/gone"))
    G.warm_session_vm("s1", MM.READY_MACHINES)
    vm = next(iter(cloud.vms.values()))
    assert not G.stop_run(G._ref(vm))                       # no run on it
    cloud.hand(vm, {"mesh-run": "r1|i|o"})
    vm["labels"].pop(G.WARM_LABEL)
    assert not G.stop_run(G._ref(vm))                       # a job's own machine


@pytest.mark.parametrize("why", ["refused", "never asked", "late", "stopped"])
def test_without_it_the_run_goes_where_it_always_went(cloud, monkeypatch, tmp_path, why):
    cloud.refuse = why == "refused"
    if why != "never asked":
        G.warm_session_vm("s1", MM.READY_MACHINES)
    G.adopt_session_vm("job-1", "s1")
    for vm in cloud.vms.values():
        if why == "stopped":
            vm["status"] = "TERMINATED"
        if why == "late":               # (it never came up: one that only boots stays, test_machine_at_proceed)
            vm["creationTimestamp"] = datetime.fromtimestamp(time.time() - G.READY_WITHIN_S - 1, UTC).isoformat()
    waits: list[float] = []
    monkeypatch.setattr(ME, "ready_machine", lambda j: G.ready_machine(j, sleep=waits.append))
    assert MM.use_ready(tmp_path, "job-1") is None and MM.read(tmp_path) is None
    assert not cloud.vms and sum(waits) <= G.READY_WAIT_S


def test_an_idle_one_is_never_taken(cloud):
    G.warm_session_vm("s1", MM.READY_MACHINES)
    old = time.time() - G.WARM_IDLE_S + 10
    cloud.holds[G.warm_holder("s1")] = (old, old)
    assert G.adopt_session_vm("job-1", "s1") == "" and not cloud.vms


def test_a_small_case_uses_it_and_a_bigger_machine_is_kept(monkeypatch, tmp_path):
    monkeypatch.setattr(ME, "ready_machine", lambda j: M)
    got = MM.use_ready(tmp_path, "j")
    assert got["machine"] == M and MM.read(tmp_path)["where"] == "gce" and MM.fallback(got) is not None
    MM.write(tmp_path, MM.for_cells(60e6))
    assert MM.use_ready(tmp_path, "j") is None
    # a case that fell back once is made into every case after it: the run's machine is looked for again at each of them
    MM.write(tmp_path, {**MM.choose(process_gib=1, workspace_gib=1), "why": "vm_unavailable"})
    assert MM.use_ready(tmp_path, "j")["machine"] == M == MM.read(tmp_path)["machine"]
    # ...and one whose mesher does not fit it stays where it was
    MM.write(tmp_path, {**MM.choose(process_gib=1, workspace_gib=1), "why": "vm_unavailable", "process_gib": 500.0})
    assert MM.use_ready(tmp_path, "j") is None


def test_the_sweep_takes_one_that_did_not_end_itself(cloud):
    G.warm_session_vm("s1", MM.READY_MACHINES)
    vm = next(iter(cloud.vms.values()))
    ask = {"bucket": "b", "result_written": lambda *a: False, "owner": lambda r: None, "job_live": lambda j: None}
    later = time.time() + S.WARM_STALE_S + 60
    assert S.decide(vm, now=later, hold_age=lambda j: 30.0, **ask) == ""
    assert S.decide(vm, now=later, hold_age=lambda j: S.WARM_STALE_S + 60.0, **ask)
    assert S.decide(vm, now=later, hold_age=lambda j: 9e9, **{**ask, "bucket": "another"}) == ""
    assert S.decide({**vm, "status": "TERMINATED"}, now=later, hold_age=lambda j: 0.0, **ask)


@pytest.mark.skipif(V.BASH is None, reason="bash runs the startup script")
def test_the_machine_ends_itself_ten_minutes_after_the_last_turn(tmp_path):
    env, log = V._shims(tmp_path, delete_code="200", container_runs_s=0, held_until=2200)
    (tmp_path / "run").write_text("")
    curl = tmp_path / "bin" / "curl"
    curl.write_text(curl.read_text().replace(
        "  *upload/storage*)", '  *attributes/ready-url*) echo -n https://up.example/ready ;;\n'
        '  *attributes/hold-stale*) echo -n 600 ;;\n  *attributes/mesh-image*) echo -n reg/img ;;\n'
        "  *upload/storage*)"))
    script = tmp_path / "startup.sh"
    script.write_text(G.STARTUP_SCRIPT)
    V.subprocess.run([V.BASH, str(script)], env=env, timeout=120, check=False, capture_output=True)
    calls = log.read_text()
    assert "docker pull reg/img" in calls and "https://up.example/ready" in calls
    assert calls.index("docker pull reg/img") < calls.index("https://up.example/ready")
    assert "docker run" not in calls and "-X DELETE" in calls
    ended = int((tmp_path / "clock").read_text())
    assert 2200 + 500 <= ended <= 2200 + 600 + 400, ended      # (the end's own pause included)


def test_a_refused_type_is_followed_by_the_next_and_still_one_machine(cloud, tmp_path, monkeypatch):
    """dev-areen, 22 Dec: 984 of the region's 1,000 C2D vCPUs were in use, and two of three conversations got nothing."""
    first, second = MM.READY_MACHINES
    cloud.refuse = {first}
    assert G.warm_session_vm("s1", MM.READY_MACHINES) == "started" and cloud.asked == [first, second]
    cloud.refuse = False                                    # there is room again: the machine it has is kept
    assert G.warm_session_vm("s1", MM.READY_MACHINES) == "renewed" and len(cloud.vms) == 1
    cloud.say_ready()
    assert G.adopt_session_vm("job-1", "s1") == second and G.ready_machine("job-1") == second
    # a plan sent to the first type by its size runs on the one its job has, instead of asking for a second machine
    monkeypatch.setattr(ME, "ready_machine", G.ready_machine)
    MM.write(tmp_path, MM.for_time(MM.choose(process_gib=8.0, workspace_gib=2.0), planned_s=60.0, wall_s=3600.0, cells=4e6))
    assert MM.read(tmp_path)["machine"] == first
    assert MM.use_ready(tmp_path, "job-1")["machine"] == second == MM.read(tmp_path)["machine"]
    # one that needs another machine keeps it
    MM.write(tmp_path, MM.choose(process_gib=200.0, workspace_gib=20.0))
    assert MM.use_ready(tmp_path, "job-1") is None


def test_the_second_type_is_as_big_as_the_first_and_of_another_quota():
    a, b = (MM._by_name(n) for n in MM.READY_MACHINES)
    assert a.cpus == b.cpus and a.memory_gib == b.memory_gib and a.name.split("-")[0] != b.name.split("-")[0]


def test_an_answer_that_never_came_is_not_followed_by_a_second_machine(cloud, monkeypatch):
    def lost(**kw):
        cloud.asked.append(kw["machine"])
        raise G.SubmissionIndeterminate("it may exist")
    monkeypatch.setattr(G, "_insert", lost)
    assert G.warm_session_vm("s1", MM.READY_MACHINES) == "none" and cloud.asked == [M]


@pytest.mark.parametrize("deletes", [True, False])
def test_the_change_after_the_machine_ended_itself_starts_another(cloud, monkeypatch, deletes):
    """Its name is taken until it is gone: the asking waits for that, on its own thread, instead of leaving the user
    without one until the change after."""
    G.warm_session_vm("s1", MM.READY_MACHINES)
    old = next(iter(cloud.vms.values()))
    old["status"], looks = "STOPPING", []
    monkeypatch.setattr(G, "delete_vm", lambda ref, *, why: cloud.gone.append(why) or True)

    def sleep(_s):
        looks.append(1)
        if deletes and len(looks) == 3:
            cloud.vms.clear()
    monkeypatch.setattr(G.time, "sleep", sleep)
    monkeypatch.setattr(G._gone, "__kwdefaults__", {"sleep": sleep})
    said = G.warm_session_vm("s1", MM.READY_MACHINES)
    if deletes:
        assert said == "started" and len(cloud.vms) == 1 and next(iter(cloud.vms.values())) is not old and len(looks) == 3
    else:
        assert said == "none" and list(cloud.vms.values()) == [old] and len(looks) == G.GONE_WAIT_S / G.GONE_LOOK_S
