"""application/lease_keeper: a job is never lost to its own long step.

dev-areen, 25 Oct: helmholtz_coil, odri_biped, ox_mc_laser and ender3_full stopped logging inside the
builder's surface preparation - a long CPU-bound step on the run's event loop - and the lease beat,
a task on that same loop, stopped with it. The lease lapsed, the job was re-run into the same step,
and it ended as "worker lost" (ender3_full: a poison job). The keeper is a process of its own that
renews the lease while the worker is still working, and never for a worker that is stuck."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from meshpipeline.application import lease_keeper as lk

_linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                 reason="the worker's CPU is read from /proc")


def test_the_keeper_only_watches_while_the_beat_runs():
    assert lk.decide(beat_age_s=1.0, life_age_s=5000.0, fresh_s=135.0, stall_s=900.0) == "watch"


def test_a_silent_beat_on_a_working_worker_is_renewed_for():
    assert lk.decide(beat_age_s=400.0, life_age_s=10.0, fresh_s=135.0, stall_s=900.0) == "renew"
    # a beat that never marked at all is silent too
    assert lk.decide(beat_age_s=None, life_age_s=10.0, fresh_s=135.0, stall_s=900.0) == "renew"


def test_a_stuck_worker_is_left_to_lose_its_lease():
    assert lk.decide(beat_age_s=2000.0, life_age_s=901.0, fresh_s=135.0, stall_s=900.0) == "hold"


def test_one_slow_beat_never_sends_the_keeper_in():
    assert lk.fresh_window(60) == 135.0


def test_a_run_without_a_lease_has_no_keeper(monkeypatch):
    assert lk.start(None, interval_s=60) is None
    monkeypatch.setattr(lk, "ENABLED", False)
    assert lk.start(object(), interval_s=60) is None


def test_a_keeper_that_cannot_start_never_stops_the_run(monkeypatch):
    def _boom(*a, **k):
        raise OSError("no fork")
    monkeypatch.setattr(lk.subprocess, "Popen", _boom)
    own = type("O", (), {"job_id": "j", "execution_generation": 1, "worker_token": "t"})()
    assert lk.start(own, interval_s=60) is None


# the real thing: a worker process, its keeper, and the three phases a run goes through

_PROBE = textwrap.dedent("""
    import json, os, time
    def renew(cfg):
        with open(os.environ["KEEPER_PROBE_OUT"], "a") as fh:
            fh.write(json.dumps({"t": time.monotonic(), "job": cfg["ownership"]["job_id"]}) + "\\n")
        return os.environ.get("KEEPER_PROBE_OWNED", "1") == "1"
    def hold(cfg):
        with open(os.environ["KEEPER_PROBE_OUT"] + ".held", "a") as fh:
            fh.write(cfg["ownership"]["job_id"] + "\\n")
        raise RuntimeError("a hold that fails costs the job nothing")
    def recover(cfg):
        with open(os.environ["KEEPER_PROBE_OUT"] + ".recover", "a") as fh:
            fh.write(json.dumps({"t": time.monotonic(), "job": cfg["ownership"]["job_id"],
                                 "generation": cfg["ownership"]["execution_generation"]}) + "\\n")
        return {"claim_ended": True}
""")

_WORKER = textwrap.dedent("""
    import json, sys, time, uuid
    from meshpipeline.application import lease_keeper as lk
    from meshpipeline.persistence.lease import ExecutionOwnership
    own = ExecutionOwnership(job_id=uuid.uuid4(), execution_generation=1, worker_token=uuid.uuid4(),
                             backend="test", pipeline_deadline_at=None)
    k = lk.start(own, interval_s=0.2, stall_s=2.0, fresh_s=1.5, renew="keeper_probe:renew",
                 recover="keeper_probe:recover", hold="keeper_probe:hold")
    marks = {"keeper_pid": k.proc.pid, "job": str(own.job_id)}
    # 1. THE BEAT RUNS: the in-process beat marks the keeper every tick
    t = marks["beating"] = time.monotonic()
    while time.monotonic() - t < 2.5:
        k.mark_alive(); time.sleep(0.1)
    # 2. ONE LONG CPU-BOUND STEP holds the loop: no beat, but the CPU is busy
    t = marks["busy"] = time.monotonic()
    while time.monotonic() - t < 4.0:
        sum(range(10000))
    marks["keeper_alive_after_busy"] = k.proc.poll() is None
    # 3. STUCK: no beat and no CPU
    marks["stuck"] = time.monotonic()
    time.sleep({stuck_s})
    marks["end"] = time.monotonic()
    if {exit_hard}:
        marks["died"] = time.monotonic()
        print(json.dumps(marks), flush=True)
        import os; os._exit(0)
    k.stop()
    marks["keeper_rc"] = k.proc.returncode
    print(json.dumps(marks), flush=True)
""")


def _run_worker(tmp_path: Path, *, stuck_s: float = 5.0, owned: bool = True,
                exit_hard: bool = False) -> tuple[dict, list[float]]:
    (tmp_path / "keeper_probe.py").write_text(_PROBE)
    out = tmp_path / "renewals.jsonl"
    env = {**os.environ, "KEEPER_PROBE_OUT": str(out), "KEEPER_PROBE_OWNED": "1" if owned else "0",
           "PYTHONPATH": os.pathsep.join([str(tmp_path), *[p for p in sys.path if p]])}
    script = _WORKER.replace("{stuck_s}", str(stuck_s)).replace("{exit_hard}", str(exit_hard))
    proc = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True,
                          timeout=120)
    assert proc.returncode == 0, proc.stderr
    marks = json.loads(proc.stdout.strip().splitlines()[-1])
    times = ([json.loads(line)["t"] for line in out.read_text().splitlines()]
             if out.exists() else [])
    return marks, times


@_linux_only
def test_a_worker_busy_in_one_long_step_keeps_its_lease_and_a_stuck_one_does_not(tmp_path):
    marks, renewals = _run_worker(tmp_path)
    beating = [t for t in renewals if marks["beating"] <= t < marks["busy"]]
    busy = [t for t in renewals if marks["busy"] + 1.6 <= t < marks["stuck"]]
    # the stall window is 2 s from the last sign of life; one poll and a margin after it
    stuck_late = [t for t in renewals if marks["stuck"] + 3.5 <= t <= marks["end"]]
    assert beating == [], f"the keeper renewed while the in-process beat was running: {marks} {renewals}"
    assert len(busy) >= 2, f"the keeper did not hold the lease through the busy step: {marks} {renewals}"
    assert stuck_late == [], f"the keeper kept renewing for a worker with no sign of life: {marks} {renewals}"
    # the job's mesh machines are held with its lease: that step stops the thread that holds them too
    assert (tmp_path / "renewals.jsonl.held").read_text().split() == [marks["job"]] * len(renewals)
    assert marks["keeper_alive_after_busy"] and marks["keeper_rc"] == 0


@_linux_only
def test_the_keeper_holds_the_job_s_machines_as_the_job_does(monkeypatch):
    from meshpipeline.adapters.mesh_execution import gce_vm
    held: list[str] = []
    monkeypatch.setattr(gce_vm, "renew_job_hold", lambda job, **_kw: held.append(job))
    monkeypatch.setattr(gce_vm.provcfg, "GCP_PROJECT_ID", "p")
    monkeypatch.setattr(gce_vm.provcfg, "GCP_MESH_BUCKET", "b")
    assert lk._resolve(lk.DEFAULT_HOLD)({"ownership": {"job_id": "job-1"}}) and held == ["job-1"]


def test_a_lease_that_is_no_longer_ours_ends_the_keeper(tmp_path):
    marks, renewals = _run_worker(tmp_path, stuck_s=0.2, owned=False)
    assert len(renewals) == 1                    # one renewal answered "not yours", then it stopped
    assert marks["keeper_alive_after_busy"] is False


# A WORKER TOLD TO SHUT DOWN (dev-areen, 22 Dec 2026, dev-areen-workers-vntn): the machine is gone 25 s later, and the
# run on it was never handed back. Here the machine gives 8 s, so the run has 4 to stop by itself.

_SHUT_DOWN = textwrap.dedent("""
    import json, os, sys, threading, time, uuid
    from pathlib import Path
    from meshpipeline.application import lease_keeper as lk
    from meshpipeline.contracts.worker_drain import set_drain_probe
    from meshpipeline.persistence.lease import ExecutionOwnership
    mark = Path(sys.argv[1])
    set_drain_probe(mark.exists, lambda: (str(mark),))
    own = ExecutionOwnership(job_id=uuid.uuid4(), execution_generation=4, worker_token=uuid.uuid4(),
                             backend="test", pipeline_deadline_at=None)
    k = lk.start(own, interval_s=60, hand_back="keeper_probe:hand_back")
    if sys.argv[2] == "ended": k.stop()
    threading.Timer(1.0, mark.touch).start()
    t = time.monotonic()
    while time.monotonic() - t < 1.0: time.sleep(0.05)
    told = time.monotonic()
    while sys.argv[2] == "sees" and not mark.exists(): time.sleep(0.05)
    while sys.argv[2] != "sees" and time.monotonic() - told < 10.0: sum(range(1000000))    # one long step: it looks at nothing
    if sys.argv[2] != "ended": k.stop()
    print(json.dumps({"job": str(own.job_id), "told": told, "rc": k.proc.returncode}), flush=True)
""")
_HAND_BACK = textwrap.dedent("""
    import json, os, time
    def hand_back(cfg):
        with open(os.environ["KEEPER_PROBE_OUT"], "a") as fh:
            fh.write(json.dumps({"t": time.monotonic(), **cfg["ownership"]}) + "\\n")
        if os.environ.get("KEEPER_PROBE_FAILS") and len(open(os.environ["KEEPER_PROBE_OUT"]).readlines()) < 2:
            raise ConnectionError("the database is busy")
        return {"status": "handed_back"}
""")


def _shut_down(tmp_path: Path, how: str = "running", fails: str = "") -> tuple[dict, list[dict]]:
    (tmp_path / "keeper_probe.py").write_text(_HAND_BACK)
    out = tmp_path / "handed.jsonl"
    env = {**os.environ, "KEEPER_PROBE_OUT": str(out), "KEEPER_PROBE_FAILS": fails, "WORKER_STOP_SECONDS": "8",
           "PYTHONPATH": os.pathsep.join([str(tmp_path), *[p for p in sys.path if p]])}
    proc = subprocess.run([sys.executable, "-c", _SHUT_DOWN, str(tmp_path / "draining"), how], env=env,
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    return (json.loads(proc.stdout.strip().splitlines()[-1]),
            [json.loads(line) for line in out.read_text().splitlines()] if out.exists() else [])


@_linux_only
def test_a_worker_told_to_shut_down_hands_its_job_back_though_its_run_sees_nothing(tmp_path):
    told, handed = _shut_down(tmp_path)
    assert len(handed) == 1, handed
    assert handed[0]["job_id"] == told["job"] and handed[0]["execution_generation"] == 4
    after = handed[0]["t"] - told["told"]
    assert 3.5 < after < 8.0, f"handed back after {after:.1f} s: the run has 4 s to stop by itself, the machine 8 in all"
    assert told["rc"] == 0


@_linux_only
def test_a_run_that_stops_by_itself_hands_its_job_back_itself(tmp_path):
    # its own hand-back first keeps what the run has made: the keeper's is only for a run that does not get there
    _, handed = _shut_down(tmp_path, "sees")
    assert handed == []


@_linux_only
def test_a_hand_back_that_fails_is_tried_again(tmp_path):
    _, handed = _shut_down(tmp_path, fails="1")
    assert len(handed) == 2


@_linux_only
def test_a_run_that_ended_before_the_shutdown_is_never_handed_back(tmp_path):
    _, handed = _shut_down(tmp_path, "ended")
    assert handed == []


def test_the_keeper_looks_at_the_mark_the_worker_writes(monkeypatch, tmp_path):
    # the main process writes it, the pool process running the job names it for the keeper
    from meshpipeline.contracts import worker_drain as contract
    from meshpipeline.runtime import worker_drain as wd
    monkeypatch.setattr(wd.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(contract, "_probe", None)
    monkeypatch.setattr(contract, "_marks", None)
    assert contract.drain_marks() == ()
    contract.set_drain_probe(wd.drain_requested, wd.drain_marks)
    assert not contract.drain_requested()
    assert str(wd.request_drain(pid=os.getppid())) in contract.drain_marks() and contract.drain_requested()


def _gone(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return True
    return state in ("Z", "X")


@_linux_only
def test_a_keeper_never_outlives_its_worker(tmp_path):
    marks, _ = _run_worker(tmp_path, stuck_s=0.2, exit_hard=True)
    deadline = time.monotonic() + 10.0
    while not _gone(int(marks["keeper_pid"])) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert _gone(int(marks["keeper_pid"])), "the keeper kept running after its worker died"


def _recoveries(tmp_path: Path) -> list[dict]:
    f = tmp_path / "renewals.jsonl.recover"
    return [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []


@_linux_only
def test_a_worker_that_dies_mid_run_is_reported_at_once_for_its_own_claim(tmp_path):
    # dev, 3 Dec: the worker process died in the review and the job waited forty minutes for its
    # lease. The keeper sees the death the moment its stdin closes without the run saying "stop".
    marks, _ = _run_worker(tmp_path, stuck_s=0.2, exit_hard=True)
    deadline = time.monotonic() + 10.0
    while not _recoveries(tmp_path) and time.monotonic() < deadline:
        time.sleep(0.1)
    got = _recoveries(tmp_path)
    assert len(got) == 1, f"the keeper did not report its dead worker exactly once: {got}"
    assert got[0]["job"] == marks["job"] and got[0]["generation"] == 1
    assert got[0]["t"] - marks["died"] < 5.0, "the death took more than a moment to be reported"


@_linux_only
def test_a_run_that_ends_normally_is_never_reported_as_a_death(tmp_path):
    marks, _ = _run_worker(tmp_path, stuck_s=0.2)
    time.sleep(1.0)
    assert marks["keeper_rc"] == 0 and _recoveries(tmp_path) == []


@pytest.mark.parametrize("why, told, died", [
    ("stopped", True, False),        # the run ended and said so
    ("stopped", False, True),        # stdin closed without a word: the worker died
    ("parent_gone", False, True),    # the parent changed under the keeper
    ("parent_gone", True, True),
    ("lost", False, False),          # the lease is no longer ours: nothing to recover
])
def test_what_counts_as_a_worker_that_died(why, told, died):
    assert lk.worker_died(why, told) is died


def test_a_recovery_that_fails_never_raises(monkeypatch):
    monkeypatch.setattr(lk, "_resolve", lambda target: (lambda cfg: (_ for _ in ()).throw(OSError("db"))))
    lk.recover_lost_run({"ownership": {"job_id": "j"}, "recover": "x:y"})


def test_the_worker_token_never_reaches_the_command_line(monkeypatch):
    seen: dict = {}

    class _P:
        pid = 1

        def __init__(self, args, **kw):
            seen["args"] = args
            self.stdin = type("I", (), {"write": lambda s, b: seen.setdefault("stdin", b),
                                        "flush": lambda s: None})()
    monkeypatch.setattr(lk.subprocess, "Popen", _P)
    import uuid
    token = uuid.uuid4()
    own = type("O", (), {"job_id": uuid.uuid4(), "execution_generation": 2, "worker_token": token,
                         "backend": "celery", "pipeline_deadline_at": None})()
    k = lk.start(own, interval_s=60)
    assert k is not None and str(token) not in " ".join(seen["args"])
    assert str(token) in seen["stdin"].decode()
    import shutil

    from meshpipeline.contracts import progress_clock
    progress_clock.set_marks(remote=None, progress=None)
    shutil.rmtree(k.workdir)
