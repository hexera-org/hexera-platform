# Responsibility: Verify that a run whose worker is lost goes on from its last good step: the step graph and its routes are the
#   product's own, the worker is a real process killed for real, and the database, the queue's record and the store are real.
# Boundaries: what the steps do inside is stood in for here (each writes a file and says when it ran); the engineer's own
#   builds are killed in tests/unit/engineer/test_a_build_goes_on.py.
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.asyncio

if not os.getenv("DATABASE_URL") or not os.getenv("MINIO_ENDPOINT") or not os.getenv("REDIS_URL"):
    pytest.skip("real PostgreSQL, Redis and MinIO endpoints are required", allow_module_level=True)

pytest.importorskip("langgraph.checkpoint.postgres.aio")

from tests.integration.test_crash_takeover_replay import _job, _seed  # noqa: E402


@pytest.fixture(autouse=True)
def _composed():
    from meshpipeline.runtime.composition import install_adapters
    install_adapters()


_CHILD = r"""
import asyncio, dataclasses, hashlib, json, os, signal, sys, time
from pathlib import Path

job_id, workspace, kwargs_json = sys.argv[1:4]
from meshpipeline.runtime.composition import install_adapters
install_adapters()

import meshpipeline.pipeline.graph as G
import meshpipeline.settings.runtime as rtcfg
from meshpipeline.pipeline.geometry_state import geometry_path, materialized

DIE_AT, LEDGER = os.environ.get("DIE_AT", ""), Path(os.environ["LEDGER"])


def ran(step, **more):
    with LEDGER.open("a") as fh:
        fh.write(json.dumps({"step": step, **more}) + "\n")


def dies(step):
    if os.environ.get("GIVES_BACK") == step:
        from meshpipeline.contracts import worker_drain
        worker_drain.set_drain_probe(lambda: True)       # (the machine is about to be taken: the run is stopped and given back)
        return
    if DIE_AT == step:
        time.sleep(float(os.environ.get("SETTLES", "0")))    # (what was saved before this step gets to the store)
        if os.environ.get("DIE_ALONE") == "1":
            os._exit(9)                                  # the worker's process alone: its lease keeper lives on
        os.killpg(0, signal.SIGKILL)                     # the whole machine


async def intake(state):
    ran("intake"); dies("intake")
    return {}


async def engine(state):
    ran("engine"); dies("engine")
    return {"run_owner": "opus"}


async def inspect(state):
    ran("inspect"); dies("inspect")
    return {"repair_status": "reported", "repair_report": {"defects": 1}}


async def repair(state):
    ran("repair"); dies("repair")
    was = materialized(state)
    new = Path(was.path).with_name("repaired.step")
    new.write_bytes(Path(was.path).read_bytes() + b"\nrepaired\n")
    ref = dataclasses.replace(was.ref, sha256=hashlib.sha256(new.read_bytes()).hexdigest(), size_bytes=new.stat().st_size)
    got = dataclasses.replace(was, ref=ref, local_path=new)
    return {"geometry": got.to_state(), "repair_lineage": {"original": was.ref.identity(), "repaired": ref.identity()}}


async def admission(state):
    ran("admission"); dies("admission")
    return {}


async def builder(state):
    if os.environ.get("GIVES_BACK") == "builder":
        ran("builder"); dies("builder")
        await asyncio.sleep(120)
    ran("builder", reads=Path(geometry_path(state)).read_bytes().endswith(b"repaired\n"))
    ws = rtcfg.WORKSPACE_BASE / job_id / f"generation_{state['execution_generation']}" / "attempt_1"
    (ws / "engineer" / "builds" / "b1").mkdir(parents=True, exist_ok=True)
    (ws / "engineer" / "builds" / "b1" / "mesh.msh").write_bytes(b"a mesh" * 1000)
    (ws / "engineer" / "builds" / "b1" / "result.json").write_text('{"ok": true}')
    (ws / "constant" / "polyMesh").mkdir(parents=True, exist_ok=True)      # (as the chosen build is laid into the run's folder)
    (ws / "constant" / "polyMesh" / "boundary").write_text("1 ( body { type wall; nFaces 5; startFace 0; } )")
    (ws / "mesh_quality.json").write_text('{"cells": 7}')
    dies("builder")
    return {"openfoam_workspace": str(ws), "retry_count": 1}


async def executor(state):
    ws = Path(state["openfoam_workspace"])
    ran("executor", mesh=(ws / "engineer" / "builds" / "b1" / "mesh.msh").is_file(),
        own=f"generation_{state['execution_generation']}" in str(ws))
    dies("executor")
    return {"executor_success": True}


async def reviewer(state):
    ran("reviewer"); dies("reviewer")
    return {"reviewer_verdict": "PASS", "outcome_message": "done"}


if os.environ.get("BUILT_BY_OPUS"):
    from meshpipeline.pipeline import opus_run
    opus_run.builds = lambda state: bool((state or {}).get("openfoam_workspace"))
if os.environ.get("VERSION_BEFORE"):                     # (its states say nothing of what was asked, or how far the folder was kept)
    from meshpipeline.application import fenced_checkpointer as FC
    of_now = FC.FencedCheckpointer.checkpoint_identity
    FC.FencedCheckpointer.checkpoint_identity = lambda self, **k: {
        n: v for n, v in of_now(self, **k).items() if n not in ("settings", "files", "lost")}

for name, fn in (("node_intake", intake), ("node_engine_select_owned", engine), ("node_repair_inspect", inspect),
                 ("node_repair_attempt", repair), ("node_geometry_admission", admission), ("node_builder", builder),
                 ("node_executor", executor), ("node_reviewer", reviewer)):
    setattr(G, name, fn)

from meshpipeline.application.pipeline_run import run_pipeline
print("RESULT " + json.dumps({"result": run_pipeline(**json.loads(kwargs_json))}, default=str))
"""

STEPS = ["intake", "engine", "inspect", "repair", "admission", "builder", "executor", "reviewer"]


async def _worker(job_id: str, root: Path, *, die_at: str = "", alone: bool = True, machine: str = "a", settles: float = 0,
                  **env_too: str):
    """One worker, as a process of its own, started with what the job was launched with."""
    from meshpipeline.persistence.models import SimulationJob
    from meshpipeline.persistence.session import dispose_engine, get_db
    async with get_db() as db:
        kwargs = dict((await db.get(SimulationJob, uuid.UUID(job_id))).dispatch_payload)
    await dispose_engine()
    disk = root / machine
    for d in ("ws", "data/jobs", "data/corpus"):
        (disk / d).mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PIPELINE_EXECUTION_ID": f"e-{uuid.uuid4()}", "WORKSPACE_BASE": str(disk / "ws"),
           "LEDGER": str(root / "ledger.jsonl"), "DIE_AT": die_at, "DIE_ALONE": "1" if alone else "0", "SETTLES": str(settles),
           "DATA_ROOT": str(disk / "data"), "JOBS_DIR": str(disk / "data/jobs"), "CORPUS_DIR": str(disk / "data/corpus"), **env_too}
    ran = subprocess.run([sys.executable, "-c", _CHILD, job_id, str(disk / "ws"), json.dumps(kwargs, default=str)],
                         cwd=disk, start_new_session=True, capture_output=True, text=True, timeout=300, env=env)
    if logs := os.environ.get("KEEP_WORKER_LOGS"):
        with open(Path(logs) / f"{job_id}.log", "a") as fh:
            fh.write(f"==== {die_at}\n{ran.stdout}\n{ran.stderr}\n")
    return ran


def _ran(root: Path) -> list[dict]:
    path = root / "ledger.jsonl"
    return [json.loads(ln) for ln in path.read_text().splitlines()] if path.exists() else []


def _lines(job_id: str) -> list[str]:
    """What the user read of machines and programs, in order."""
    from meshpipeline.adapters._shared.redis_client import sync_client
    from meshpipeline.events.channels import log_key_for
    events = [json.loads(e) for e in sync_client().lrange(log_key_for(job_id), 0, -1)]
    return [e["text"] for e in events if e.get("type") == "note" and str(e.get("text")).startswith(("The machine", "The program"))]


GOES_ON = "The machine was lost, going on from the {}."
STARTS_AGAIN = "The machine was lost, so the run starts again from the beginning."


def _went_on(dies_at: str) -> str:
    return GOES_ON.format("finished mesh" if dies_at in ("executor", "reviewer") else "last finished step")


@pytest.mark.parametrize("dies_at", STEPS)
async def test_a_run_whose_worker_died_goes_on_from_its_last_good_step(tmp_path, dies_at):
    job_id, _geom = await _seed(f"goes-on-{dies_at}", tmp_path, launched=True)
    first = await _worker(job_id, tmp_path, die_at=dies_at)
    assert first.returncode == 9, first.stderr[-2000:]
    second = await _worker(job_id, tmp_path)
    assert second.returncode == 0, second.stderr[-3000:]
    ran = _ran(tmp_path)
    assert [r["step"] for r in ran] == [*STEPS[:STEPS.index(dies_at) + 1], *STEPS[STEPS.index(dies_at):]]
    assert all(r["reads"] for r in ran if r["step"] == "builder"), "the build read the part as it came, not as it was repaired"
    assert all(r["mesh"] and r["own"] for r in ran if r["step"] == "executor"), "the finished mesh was not there"
    assert (await _job(job_id))["status"] in ("succeeded", "failed"), "the run did not end"   # (no real mesh here to hand over)
    assert _lines(job_id) == [_went_on(dies_at)], "one plain line, and only one"


@pytest.mark.parametrize("dies_at", STEPS)
async def test_a_run_whose_machine_is_gone_with_its_disk_goes_on_from_its_last_good_step(tmp_path, dies_at):
    job_id, _geom = await _seed(f"machine-gone-{dies_at}", tmp_path, launched=True)
    first = await _worker(job_id, tmp_path, die_at=dies_at, settles=3, alone=False)
    assert first.returncode == -9, first.stderr[-2000:]
    shutil.rmtree(tmp_path / "a")                      # (every worker's folder has the same name, and the next one's is empty)
    await _lease_runs_out(job_id)
    second = await _worker(job_id, tmp_path)
    assert second.returncode == 0, second.stderr[-3000:]
    ran = _ran(tmp_path)
    assert [r["step"] for r in ran] == [*STEPS[:STEPS.index(dies_at) + 1], *STEPS[STEPS.index(dies_at):]]
    assert all(r["reads"] for r in ran if r["step"] == "builder"), "the build read the part as it came, not as it was repaired"
    assert all(r["mesh"] and r["own"] for r in ran if r["step"] == "executor"), "the finished mesh was not there"
    assert (await _job(job_id))["status"] in ("succeeded", "failed"), "the run did not end"
    assert not _kept_of(job_id), "something of a run that is over was left in the store"


async def _lease_runs_out(job_id: str) -> None:
    from datetime import UTC, datetime, timedelta

    from meshpipeline.persistence.models import SimulationJob
    from meshpipeline.persistence.session import dispose_engine, get_db
    async with get_db() as db:
        (await db.get(SimulationJob, uuid.UUID(job_id))).lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()
    await dispose_engine()


def _kept_of(job_id: str) -> list[str]:
    from meshpipeline.contracts.object_storage import get_object_store
    store = get_object_store()
    return [o.object_name for o in store._client().list_objects(store._bucket, prefix=f"jobs/{job_id}/run/", recursive=True)]


async def test_a_run_that_gets_further_each_time_is_taken_up_as_often_as_it_takes(tmp_path):
    from meshpipeline.settings.runtime import CELERY_MAX_REDELIVERIES
    job_id, _geom = await _seed("many-machines", tmp_path, launched=True)
    lost = ["engine", "repair", "builder", "executor", "reviewer"]
    assert len(lost) > CELERY_MAX_REDELIVERIES
    for step in lost:
        assert (await _worker(job_id, tmp_path, die_at=step)).returncode == 9
    last = await _worker(job_id, tmp_path)
    assert last.returncode == 0, last.stderr[-3000:]
    ran = [r["step"] for r in _ran(tmp_path)]
    assert {s: ran.count(s) for s in STEPS} == {s: 2 if s in lost else 1 for s in STEPS}
    assert (await _job(job_id))["status"] in ("succeeded", "failed")
    assert _lines(job_id) == [_went_on(s) for s in lost]


#: the step that ends its worker twice -> what still runs after it, and whether the run ends there with an error of its own
TWICE = {"engine": ([], True), "inspect": (["repair", "admission", "builder", "executor", "reviewer"], False),
         "repair": (["admission", "builder", "executor", "reviewer"], False), "admission": ([], True), "builder": ([], True),
         "executor": (["reviewer"], False), "reviewer": ([], False)}


@pytest.mark.parametrize("dies_at", TWICE)
async def test_a_step_that_ended_two_workers_is_named_and_not_run_a_third_time(tmp_path, dies_at):
    from meshpipeline.contracts import ended_twice
    after, ends = TWICE[dies_at]
    job_id, _geom = await _seed(f"twice-{dies_at}", tmp_path, launched=True)
    for _ in range(2):
        assert (await _worker(job_id, tmp_path, die_at=dies_at)).returncode == 9
    third = await _worker(job_id, tmp_path, BUILT_BY_OPUS="1")
    assert (third.returncode != 0) is ends, third.stderr[-3000:]
    ran = [r["step"] for r in _ran(tmp_path)]
    assert ran == [*STEPS[:STEPS.index(dies_at)], dies_at, dies_at, *after]
    node = {"engine": "node_engine_select", "inspect": "node_repair_inspect", "repair": "node_repair_attempt",
            "admission": "node_geometry_admission"}.get(dies_at, f"node_{dies_at}")
    assert _lines(job_id) == [_went_on(dies_at), ended_twice.said(node)]
    assert (await _job(job_id))["status"] in ("succeeded", "failed")


async def test_a_worker_that_gives_its_run_back_was_not_lost(tmp_path):
    job_id, _geom = await _seed("given-back", tmp_path, launched=True)
    for _ in range(3):
        back = await _worker(job_id, tmp_path, GIVES_BACK="builder")
        assert back.returncode == 0 and "handed_back" in back.stdout or "handback_unqueued" in back.stdout, back.stderr[-3000:]
    last = await _worker(job_id, tmp_path)
    assert last.returncode == 0, last.stderr[-3000:]
    assert [r["step"] for r in _ran(tmp_path)] == [*STEPS[:5], *["builder"] * 4, "executor", "reviewer"]
    assert _lines(job_id) == ["The program was restarted, going on from the last finished step."] * 3


@pytest.mark.parametrize("dies_at", ["repair", "executor"])
async def test_a_run_begun_by_the_version_before_starts_again_and_says_so(tmp_path, dies_at):
    """A deploy is a loss of the worker too: what the version before saved does not say what it was asked, so nothing of it is used."""
    job_id, _geom = await _seed(f"version-before-{dies_at}", tmp_path, launched=True)
    assert (await _worker(job_id, tmp_path, die_at=dies_at, VERSION_BEFORE="1")).returncode == 9
    second = await _worker(job_id, tmp_path)
    assert second.returncode == 0, second.stderr[-3000:]
    assert [r["step"] for r in _ran(tmp_path)] == [*STEPS[:STEPS.index(dies_at) + 1], *STEPS]
    assert _lines(job_id) == [STARTS_AGAIN]
