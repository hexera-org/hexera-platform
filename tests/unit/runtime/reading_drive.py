# Responsibility: What the reading's own program is given in test_reading_child.py: a store both processes see, and stand-ins for a
#   reading that dies or takes memory step by step. Run as a program: a machine's check slots both held, and a reading asked for.
# Boundaries: imported by that program (runtime/reading_child), which starts fresh: nothing patched in the test reaches it but this.
#   The workers are real celery ones on an in-memory broker (the unit tier stands in for celery itself).
from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterator, MutableMapping
from pathlib import Path
from urllib.parse import quote, unquote

from tests.object_store_double import InMemoryObjectStore

WHERE = "READING_DRIVE"          # (the folder of the test, in this program's environment)
STEP_MB, STEPS, STEP_S = 40, 8, 0.4
WORK_S = 4.0


class _OnDisk(MutableMapping):
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def _of(self, key: str) -> Path:
        return self.folder / quote(key, safe="")

    def __getitem__(self, key: str) -> bytes:
        try:
            return self._of(key).read_bytes()
        except FileNotFoundError:
            raise KeyError(key) from None

    def __setitem__(self, key: str, value: bytes) -> None:
        tmp = self.folder.parent / f"{os.getpid()}-{time.monotonic_ns()}"
        tmp.write_bytes(value)
        tmp.replace(self._of(key))

    def __delitem__(self, key: str) -> None:
        self._of(key).unlink()

    def __iter__(self) -> Iterator[str]:
        return (unquote(p.name) for p in self.folder.iterdir())

    def __len__(self) -> int:
        return len(list(self.folder.iterdir()))


def store(folder: Path) -> InMemoryObjectStore:
    got = InMemoryObjectStore()
    got._objects = _OnDisk(folder / "store")
    return got


def _here() -> Path:
    return Path(os.environ[WHERE])


def _said(words: str) -> None:
    with (_here() / "said.txt").open("a") as f:
        f.write(words + "\n")


def compose(folder: str) -> None:
    """The real reading, of the file the test left there."""
    os.environ[WHERE] = folder
    import meshpipeline.settings.runtime as rtcfg
    from meshpipeline.application import engineer_chat
    from meshpipeline.application import engineer_part as EP
    from meshpipeline.contracts import object_storage
    here = _here()
    object_storage.set_object_store(store(here))
    rtcfg.JOBS_DIR = str(here / "jobs")
    EP._sha = lambda source: "a" * 64
    EP._upload = lambda sid, src: str(here / "part.step")
    EP.bound_unit = EP._stored_check = EP._understanding = lambda sid: None
    engineer_chat.wake_reading = lambda sid, state: _said(f"{sid} {state}")
    _said(f"nice {os.getpriority(os.PRIO_PROCESS, 0)} group {int(os.getpgid(0) == os.getpid())}")


def compose_dies(folder: str) -> None:
    os._exit(1)


def compose_takes_memory(folder: str) -> None:
    """A reading that takes STEP_MB every STEP_S, STEPS times, and says when it begins and ends."""
    compose(folder)
    from meshpipeline.application import engineer_part as EP

    def grows(*, session_id: str, folder: str, **_k) -> dict:
        _said(f"{session_id} begins")
        held = []
        for _ in range(STEPS):
            held.append(os.urandom(1 << 20) * STEP_MB)
            time.sleep(STEP_S)
        _said(f"{session_id} ends")
        return {"state": "done"}
    EP.preread = grows


def compose_works(folder: str) -> None:
    """A reading that needs WORK_S of the processor, and says when it begins and ends."""
    compose(folder)
    from meshpipeline.application import engineer_part as EP

    def works(*, session_id: str, folder: str, **_k) -> dict:
        _said(f"{session_id} begins")
        while time.process_time() < WORK_S:
            sum(range(10_000))
        _said(f"{session_id} ends")
        return {"state": "done"}
    EP.preread = works


def main() -> dict:
    from celery.contrib.testing.worker import start_worker
    from tests.unit.runtime.talk_worker_drive import Redis

    from meshpipeline.adapters.pipeline_execution import celery as tasks
    from meshpipeline.adapters.pipeline_execution import geometry_running, lost_talk
    from meshpipeline.application import engineer_part as EP
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.application import reading_stop
    from meshpipeline.runtime import celery_worker
    redis, over, begun = Redis(), threading.Event(), {}
    geometry_running._default_client = lost_talk._default_client = lambda: redis
    reading_stop.stopped = lambda sid: False
    celery_worker._compose_thread_worker = lambda: None

    def holds(name: str):
        return lambda *a, **k: (begun.setdefault(name, time.monotonic()), over.wait(60), {})[2]
    GC.run_geometry_check, GC.run_geometry_naming = holds("check"), holds("naming")
    EP.set_reader(lambda **k: (begun.setdefault("reading", time.monotonic()), {"state": "done"})[1], None)
    app = celery_worker.celery_app
    app.conf.update(broker_url="memory://", result_backend="cache+memory://", broker_transport_options={},
                    result_backend_transport_options={})

    def until(there, seconds: float = 20.0) -> None:
        end = time.monotonic() + seconds
        while not there() and time.monotonic() < end:
            time.sleep(0.02)
    asked = {"session_id": "s1", "owner_id": "u1", "source": {"source_id": "s1"}}
    with start_worker(app, pool="threads", concurrency=2, perform_ping_check=False, queues=["geometry_checks"], shutdown_timeout=60), \
            start_worker(app, pool="threads", concurrency=8, perform_ping_check=False, queues=["engineer_talk"], shutdown_timeout=60):
        tasks.scout_geometry.apply_async(kwargs={**asked, "interpretation": None})
        tasks.name_geometry.apply_async(kwargs={**asked, "interpretation": None})
        until(lambda: len(begun) == 2)
        held, t0 = sorted(begun), time.monotonic()
        tasks.engineer_preread.apply_async(kwargs={**asked, "session_id": "s2", "sha": "a"})
        until(lambda: "reading" in begun)
        out = {"held": held, "still_held": not over.is_set(),
               "began_after_s": round(begun["reading"] - t0, 2) if "reading" in begun else None}
        over.set()
    return out


def sweeps() -> dict:
    """The chat's worker started as its command line starts it: whether it sweeps for lost work once it is ready."""
    from celery.worker import state

    from meshpipeline.adapters.mesh_execution import access_check, vm_sweep
    from meshpipeline.adapters.pipeline_execution import celery as tasks
    from meshpipeline.runtime import celery_worker, idle_retire, metrics_server, worker_liveness
    for where, name in ((access_check, "run_at_start"), (vm_sweep, "run_forever"), (idle_retire, "start_idle_retire"),
                        (metrics_server, "start_worker_metrics_server"), (worker_liveness, "start_presence")):
        setattr(where, name, lambda *a, **k: None)
    celery_worker._compose_thread_worker = lambda: None
    swept, out = threading.Event(), {}
    tasks.sweep_lost_work = lambda: (swept.set(), {})[1]

    def look() -> None:
        out["swept"] = swept.wait(30)
        state.should_stop = 0
    threading.Thread(target=look, daemon=True).start()
    app = celery_worker.celery_app
    app.conf.update(broker_url="memory://", result_backend="cache+memory://", broker_transport_options={},
                    result_backend_transport_options={})
    app.Worker(pool="threads", concurrency=2, queues=["engineer_talk"], hostname="talk@drive", loglevel="ERROR").start()
    return out


if __name__ == "__main__":
    import sys
    print("DRIVEN " + json.dumps({"main": main, "sweeps": sweeps}[(sys.argv[1:] or ["main"])[0]]()), flush=True)
