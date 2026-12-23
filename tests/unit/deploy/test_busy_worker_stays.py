# Responsibility: Verify a deploy never takes a worker VM away from a job - a busy worker keeps its VM to the end of its
#                 run while the deploy ends well, an idle one moves, a silent one is recreated - with the settings both sites use.
# Boundaries: the real fleet stage against a simulated instance group whose clock is moved by the script's own `sleep`;
#             nothing reaches a cloud.
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).parents[3]
FLEET = REPO / "deploy" / "gcp" / "scripts" / "create-worker-fleet.sh"

# THE DEFECT THIS PINS. dev-areen, 2026-12-22 14:16:27 PST: a deploy waited fifteen minutes for dev-areen-workers-vntn
# to move, could not tell "busy with a long run" from "not working at all", switched the group to a proactive roll, and
# the group deleted the VM with a user's FEA run on it.

_IMAGE = "us-central1-docker.pkg.dev/fake-proj/mesh/app@sha256:c0ffee"
_START = 1_800_000_000

#: The simulated group. `vms` maps a name to: tpl, run (seconds of work left), says (what its watchdog does: `held`,
#: `old` - alive, but from before it told what it holds -, `stopped`, `never`, `denied`), moves (it recycles itself once
#: idle, runtime/idle_retire.py), idle (seconds without work), away (seconds until a recreated VM works again).
_WORLD = r'''
import json, os
PATH = os.path.join(os.environ["FAKE_GCP_STATE"], "world.json")
BOOT, RECYCLE_IDLE = 240, 120
def load(): return json.load(open(PATH))
def save(w): json.dump(w, open(PATH, "w"))
def gone(w, name, why):
    vm = w["vms"][name]
    if vm["run"] > 0: w["killed"].append([w["now"], name, why, vm["run"]])
    vm.update(tpl=w["template"], run=0, says="held", idle=0, away=BOOT, id=str(int(vm.get("id", "1")) + 1))
def second(w):
    w["now"] += 1
    for name, vm in w["vms"].items():
        if vm["away"] > 0: vm["away"] -= 1; continue
        if vm["run"] > 0:
            vm["run"] -= 1; vm["idle"] = 0
            if vm["run"] == 0: w["finished"].append([w["now"], name])
        else: vm["idle"] += 1
        old = vm["tpl"] != w["template"]
        others_away = any(v["away"] for v in w["vms"].values())
        if old and w["policy"] == "PROACTIVE" and not others_away: gone(w, name, "the group's own roll")
        elif old and vm["moves"] and vm["idle"] >= RECYCLE_IDLE and not others_away: gone(w, name, "itself")
'''
_GCLOUD = r'''#!/usr/bin/env python3
import os, sys
sys.path.insert(0, os.environ["FAKE_GCP_BIN"])
from fakeworld import *
import json
w = load(); argv = sys.argv[1:]; args = " ".join(argv)
with open(os.path.join(os.environ["FAKE_GCP_STATE"], "calls.log"), "a") as fh: fh.write(f"{w['now']} {args}\n")
def has(s): return s in args
def after(flag): return argv[argv.index(flag) + 1]
def out(s): print(s); sys.exit(0)
if has("instance-templates create"): w["made"] = after("create"); save(w); sys.exit(0)
if has("instance-templates describe"):
    if has("self-retire"): out("v1")
    sys.exit(1)
if has("--update-policy-type"): w["policy"] = after("--update-policy-type").upper(); save(w); sys.exit(0)
if has("rolling-action start-update"):
    w["template"] = after("--version").split("=", 1)[1]; w["policy"] = after("--type").upper(); save(w); sys.exit(0)
if has("recreate-instances"): gone(w, after("--instances"), "the deploy"); save(w); sys.exit(0)
if has("list-instances"):
    out(json.dumps([{"name": n, "id": v.get("id", "1"), "instanceStatus": "STAGING" if v["away"] > 60 else "RUNNING",
                     "currentAction": "RECREATING" if v["away"] > 60 else "NONE",
                     "version": {"instanceTemplate": "https://x/instanceTemplates/" + v["tpl"]}} for n, v in w["vms"].items()]))
if has("get-guest-attributes"):
    vm = w["vms"][after("get-guest-attributes")]
    if vm["says"] == "denied": print("PERMISSION_DENIED", file=sys.stderr); sys.exit(1)
    if vm["says"] == "never" or vm["away"]: print("ERROR: 404 not found", file=sys.stderr); sys.exit(1)
    image = os.environ["FAKE_APP_IMAGE"] if vm["tpl"] == w["template"] else "app@sha256:old"
    rows = {"heartbeat": str(w["now"] - (4000 if vm["says"] == "stopped" else 12))}
    for label in ("worker", "geometry", "talk", "study"):
        rows[label + "-image"], rows[label + "-health"] = image, "healthy"
        if vm["says"] == "held": rows[label + "-held"] = "1" if label == vm.get("on", "worker") and vm["run"] else "0"
    out(json.dumps([{"namespace": "hexera", "key": k, "value": v} for k, v in rows.items()]))
if has("instance-groups managed describe"):
    if has("autoscalingPolicy.mode"): out("ONLY_SCALE_OUT")
    if has("status.autoscaler"): out("zones/us-central1-a/autoscalers/t-workers-eyms")
    if has("updatePolicy.type"): out(w["policy"])
    if has("instanceTemplate"): out(w["template"])
    sys.exit(0)
if has("get-serial-port-output"): out("Linux version 6.1.0")
if has("auth print-access-token"): out("fake-token")
if has("storage buckets describe") and has("--raw"): out("224734058693")
sys.exit(0)
'''
_SLEEP = r'''#!/usr/bin/env python3
import os, sys
sys.path.insert(0, os.environ["FAKE_GCP_BIN"])
from fakeworld import *
w = load()
for _ in range(int(float(sys.argv[1]))): second(w)
save(w)
'''
_DATE = r'''#!/usr/bin/env python3
import os, sys
if sys.argv[1:] != ["+%s"]: os.execv("/usr/bin/date", ["date", *sys.argv[1:]])
sys.path.insert(0, os.environ["FAKE_GCP_BIN"])
from fakeworld import *
print(load()["now"])
'''
_CURL = r'''#!/usr/bin/env bash
case "$*" in *"-X PATCH"*) ;; *instanceGroupManagers*) printf '%s' '{"updatePolicy":{"type":"OPPORTUNISTIC"}}' ;; esac
exit 0
'''
# nothing about the roll is set here: what counts is what the script does with the numbers both sites run it with
_ENV = {
    "APP_IMAGE": _IMAGE, "DEPLOYMENT_ID": "t", "GCP_PROJECT_ID": "fake-proj", "GCP_PROJECT_NUMBER": "224734058693",
    "GCP_REGION": "us-central1", "MESH_SERVICE_ACCOUNT": "t-mesh", "REDIS_URL": "redis://10.0.0.3:6379",
    "WORKER_ENV_URI": "gs://fake-bucket/worker.env", "WORKER_MIG": "t-workers", "MIGRATE_DB_HOST": "10.0.0.5",
    "WORKER_MIG_ZONE": "us-central1-a", "WORKER_SERVICE_ACCOUNT": "t-worker",
}


def _vm(run: int = 0, says: str = "held", moves: bool = True, tpl: str = "t-workers-tpl-old", **more) -> dict:
    return {"tpl": tpl, "run": run, "says": says, "moves": moves, "idle": 0, "away": 0, **more}


@pytest.fixture
def deploy(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "fakeworld.py").write_text(_WORLD, encoding="utf-8")
    for name, body in (("gcloud", _GCLOUD), ("sleep", _SLEEP), ("date", _DATE), ("curl", _CURL)):
        (bin_dir / name).write_text(body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)

    def _run(vms: dict, policy: str = "OPPORTUNISTIC", extra: dict | None = None):
        state = tmp_path / f"state{len(list(tmp_path.glob('state*')))}"
        state.mkdir()
        world = state / "world.json"
        world.write_text(json.dumps({"now": _START, "template": "t-workers-tpl-old", "policy": policy, "vms": vms,
                                     "killed": [], "finished": []}), encoding="utf-8")
        env_file = state / "generated.env"
        env_file.write_text("".join(f"{k}={v}\n" for k, v in {**_ENV, **(extra or {})}.items()), encoding="utf-8")
        clean = {k: v for k, v in os.environ.items() if not k.startswith("WORKER_")}
        env = {**clean, "PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_GCP_STATE": str(state),
               "FAKE_GCP_BIN": str(bin_dir), "FAKE_APP_IMAGE": _IMAGE, "DEPLOY_ENV_FILE": str(env_file), "ASSUME_YES": "1"}
        done = subprocess.run(["bash", str(FLEET)], capture_output=True, text=True, timeout=600, env=env)

        def later(seconds: int) -> dict:
            subprocess.run([str(bin_dir / "sleep"), str(seconds)], env=env, check=True)
            return json.loads(world.read_text(encoding="utf-8"))
        return done, json.loads(world.read_text(encoding="utf-8")), (state / "calls.log").read_text(encoding="utf-8"), later
    return _run


def test_a_run_longer_than_the_deploys_patience_keeps_its_worker_to_its_end(deploy):
    done, world, calls, later = deploy({"t-workers-vntn": _vm(run=40 * 60)})
    assert done.returncode == 0, done.stderr
    assert world["now"] - _START < 20 * 60, "the deploy waited for the run"
    assert world["killed"] == [] and world["vms"]["t-workers-vntn"]["run"] > 0
    assert "recreate-instances" not in calls and "proactive" not in calls
    # it says who still runs the old version, and that nothing has to be done
    assert "t-workers-vntn: on t-workers-tpl-old" in done.stderr and "busy, 1 task in hand" in done.stderr
    assert "moves to the new version by itself" in done.stderr and "every VM is on" not in done.stdout
    # the run ends on its own worker, and then that worker moves by itself
    world = later(40 * 60)
    assert world["killed"] == [] and [name for _, name in world["finished"]] == ["t-workers-vntn"]
    assert world["vms"]["t-workers-vntn"]["tpl"] == world["template"] != "t-workers-tpl-old"


@pytest.mark.parametrize("on", ["worker", "geometry", "talk", "study"])
def test_any_work_in_hand_keeps_the_worker(deploy, on):
    done, world, calls, _ = deploy({"t-workers-a": _vm(run=3600, on=on)})
    assert done.returncode == 0, done.stderr
    assert world["killed"] == [] and "recreate-instances" not in calls


def test_a_worker_that_cannot_say_what_it_holds_is_left_alone(deploy):
    # the workers running when this rule is first deployed: their watchdog is from before it
    done, world, calls, _ = deploy({"t-workers-a": _vm(run=3600, says="old")})
    assert done.returncode == 0, done.stderr
    assert world["killed"] == [] and "recreate-instances" not in calls
    assert "does not say whether it has a job in hand" in done.stderr


def test_the_idle_ones_move_and_the_busy_one_is_the_only_one_left(deploy):
    done, world, calls, _ = deploy({"t-workers-a": _vm(), "t-workers-busy": _vm(run=2 * 3600), "t-workers-c": _vm()})
    assert done.returncode == 0, done.stderr
    assert world["killed"] == [] and "recreate-instances" not in calls
    assert {n for n, v in world["vms"].items() if v["tpl"] != world["template"]} == {"t-workers-busy"}


def test_a_short_job_is_waited_for_and_every_worker_lands(deploy):
    done, world, calls, _ = deploy({"t-workers-a": _vm(run=300)})
    assert done.returncode == 0, done.stderr
    assert "every VM is on" in done.stdout and world["killed"] == [] and "recreate-instances" not in calls


def test_only_a_worker_nobody_vouches_for_is_recreated(deploy):
    # its watchdog stopped; the busy one beside it is not touched
    done, world, calls, _ = deploy({"t-workers-dead": _vm(says="stopped", moves=False), "t-workers-busy": _vm(run=2 * 3600)})
    assert done.returncode == 0, done.stderr
    recreates = [ln for ln in calls.splitlines() if "recreate-instances" in ln]
    assert len(recreates) == 1 and "--instances t-workers-dead" in recreates[0]
    assert int(recreates[0].split()[0]) - _START >= 900          # not before its time to come back is over
    assert world["killed"] == [] and "its watchdog stopped reporting" in done.stderr


def test_an_idle_worker_that_cannot_move_itself_is_recreated_one_at_a_time(deploy):
    # a worker whose right to recreate itself is missing (403) is idle for good on the old version
    done, world, calls, _ = deploy({"t-workers-a": _vm(moves=False), "t-workers-b": _vm(moves=False)})
    assert done.returncode == 0, done.stderr
    at = [int(ln.split()[0]) for ln in calls.splitlines() if "recreate-instances" in ln]
    assert len(at) == 2 and at[1] - at[0] >= 240                 # the first one works again before the second goes
    assert world["killed"] == [] and "every VM is on" in done.stdout


def test_a_worker_whose_state_cannot_be_read_is_never_recreated(deploy):
    done, world, calls, _ = deploy({"t-workers-a": _vm(run=2 * 3600, says="denied")})
    assert done.returncode != 0 and "cannot be read" in done.stderr
    assert "recreate-instances" not in calls and world["vms"]["t-workers-a"]["tpl"] == "t-workers-tpl-old"


def test_a_group_left_proactive_is_set_right_before_its_template_changes(deploy):
    # as the deploy of 22 Dec left dev-areen's group: the first change of its template would take busy VMs again
    done, world, calls, _ = deploy({"t-workers-a": _vm(run=2 * 3600)}, policy="PROACTIVE")
    assert done.returncode == 0, done.stderr
    assert world["policy"] == "OPPORTUNISTIC" and world["killed"] == []
    lines = calls.splitlines()
    held = next(i for i, ln in enumerate(lines) if "--update-policy-type opportunistic" in ln)
    assert held < next(i for i, ln in enumerate(lines) if "rolling-action start-update" in ln)


def test_a_fleet_whose_workers_do_not_move_themselves_says_what_to_do(deploy):
    done, world, calls, _ = deploy({"t-workers-a": _vm(run=2 * 3600, moves=False)}, extra={"WORKER_SELF_RETIRE": "false"})
    assert done.returncode == 0, done.stderr
    assert world["killed"] == [] and "run this stage again once they are idle" in done.stderr
