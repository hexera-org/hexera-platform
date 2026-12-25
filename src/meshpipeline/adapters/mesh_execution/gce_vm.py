# Responsibility: Run one mesh on a Compute Engine VM sized to fit it (contracts/mesh_machine), with the SAME image, service account and exchange contract as the Cloud Run mesh job - the VM runs the job's own container (meshpipeline.runtime.mesh_runner) with INPUT_URI / OUTPUT_URI / ENGINE / TIMEOUT, then deletes itself - or, held for its job (RUN-4), takes the job's next run and deletes itself once none comes.
# Boundaries: moves work only. Whether it runs here is decided above it (the workspace's mesh_machine.json); the result is read from the exchange exactly as a Cloud Run run's is (cloud_run_client._exchange).
# Collaborates with: cloud_run_client.py (dispatch, poll, collect), contracts/mesh_machine.py (which machine).
from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass
from typing import NamedTuple

import meshpipeline.settings.providers as provcfg
from meshpipeline.contracts.mesh_execution import SubmissionIndeterminate

logger = logging.getLogger(__name__)

#: The zones tried, in order, in the deployment's region (a zone out of a machine type moves on).
ZONE_SUFFIXES = ("a", "b", "c", "f")
#: The VM's boot image: Container-Optimized OS runs the mesh container and nothing else.
BOOT_IMAGE = "projects/cos-cloud/global/images/family/cos-stable"
#: Past the run's own timeout, how long the VM may live before Compute Engine deletes it anyway (it
#: boots, pulls the image and hands back the result in this time). Nothing is left running unpaid-for.
LIFETIME_MARGIN_S = 3600
#: The VM's disk: the workspace lives here (on Cloud Run it is in memory), at least this many GB.
MIN_DISK_GB = 200
#: The rule this route is (docs/RULES.md): the VM is the job.
RULE = "RUN-4"
#: Every VM this route starts carries this label, so an operator finds them all.
LABEL = "mesh-bigjob"

#: How long past its wall the mesh container may run on the VM before the VM stops it (the pull, the upload of
#: the input and the hand-back of the result fit in it); under LIFETIME_MARGIN_S, so the VM ends itself well
#: before Compute Engine's lifetime limit would.
CONTAINER_MARGIN_S = 1800
#: THE VM STOPS A MESH ONLY AT THE MACHINE'S WALL (RUN-4, contracts/native_time.VM_WALL_S: a VM has no wall, this
#: is the backstop for a mesher that never ends), never at the run's own timeout. The run's timeout is the
#: mesher's to read (TIMEOUT), and the hex core runs its routes to their end while they progress (INT-tmp48). The VM
#: used to stop the container at the run's timeout + CONTAINER_MARGIN_S: a true-size propeller's hex core, still working
#: in its second wrap 55 minutes in, was killed with no result (dev-areen job 4ee9e54f, 10 Dec), and the job ended on
#: "the service failed to take the job".
RULE_WALL = "RUN-4"
#: How the container ended, when it wrote no result of its own: said in its place (`vm_ended`), so the worker
#: reads it at once - not after WAIT_STALL_S of silence - and says it as what it was.
END_OUT_OF_MEMORY = "out_of_memory"
END_DEADLINE = "deadline"
END_EXIT = "exit"
END_MACHINE = "machine_stopped"
END_STOPPED = "stopped"
#: How many times the VM asks to delete itself, and the pause between asks, before it powers off instead.
SELF_DELETE_TRIES = 3

#: HELD FOR ITS JOB (RUN-4): a VM held by a job (contracts/mesh_execution.vm_hold) waits, its run done, for
#: the job's next run - a remesh, a step back down, a rerun - for as long as the job's meshing run needs it:
#: the run renews the hold (HOLDS_PREFIX/<job>, its time) every contracts VM_HOLD_RENEW_S while a mesh step is on or
#: due, and the VM ends itself once the hold is gone (released) or older than WARM_IDLE_S (nothing was due, or its
#: worker died): one idle time for every ready machine. Its next run is handed to it in its metadata and starts at
#: once on a machine that is up, its image already pulled.
#: Where a job's hold on its VMs is kept, in the exchange bucket.
HOLDS_PREFIX = "vm-holds/"
#: Compute Engine's lifetime limit for a held VM, at least (it cannot be moved once the VM is up): room for
#: the job's runs after the first. A run that would not fit in what is left of it goes to a new VM.
HOLD_LIFETIME_S = 6 * 3600
#: How often a VM waiting for its job's next run looks at its metadata.
HOLD_POLL_S = 15

#: READY BEFORE PROCEED (RUN-20; Areen, 22 Dec): a VM started for a CONVERSATION as soon as Opus has set a flow for it,
#: with no run yet: it boots, pulls the mesh image, says it is ready (READY_PREFIX) and waits. Every turn of the
#: conversation renews its hold; WARM_IDLE_S after the last one it ends itself, whatever became of the app. The job
#: that Proceed starts takes it over (adopt_session_vm) and holds it as any job holds its VM.
WARM_IDLE_S = 600
#: The label of a VM ready for a conversation (its holder, warm_holder); taken over, it carries its job's label too.
WARM_LABEL = "warm"
#: Where a VM says it is up with the image pulled, in the exchange bucket: <name>, holding its instance id.
READY_PREFIX = "vm-ready/"
#: A hold this close to WARM_IDLE_S is not trusted for another run: the VM may be ending itself.
WARM_EDGE_S = 60
#: How old a VM still booting may be for a flow run to wait for it, and how long the run waits at most (a VM is ready 45 to
#: 56 s after it is asked for: dev-areen, 22 Dec). Then the run goes where it always went; the VM is there for the job's next
#: one, and let go only past the first.
READY_WITHIN_S = 240
READY_WAIT_S = 90
#: A run on a conversation's VM that its job gives up is stopped by the VM itself (`mesh-stop`: the run's id), which looks
#: this often; the job's end waits this long for it before the VM goes back to its conversation.
STOP_LOOK_S = 1
STOP_WAIT_S = 30

#: What the VM runs at boot: the job's own container, run by run. Each run is ONE metadata value
#: (`mesh-run`: id|input|output|engine|timeout|contract|-|ranks|image, read in one request so a run
#: handed over meanwhile is never read half old, half new), with its workspace on disk, held to the run's
#: timeout plus CONTAINER_MARGIN_S. A VM held for its job (`hold-lease`: its hold's URL) then waits for the
#: job's next run and takes it, for as long as the hold is renewed; one with no holder ends after its one run,
#: as it always did. A hold that cannot be read keeps its last time: a passing network fault is not a release. THE VM ENDS
#: ITSELF however its last run ends - finished, failed, never started, or stopped at its deadline - whatever
#: became of the worker that started it (RUN-4): it asks to delete itself, and when that is refused (job
#: 6cb2d606, 28 Oct: its identity may not delete instances, and the silent `curl -sf` left a 16-core VM
#: billing for hours) it POWERS OFF, which needs no permission and stops the machine's billing. The worker's
#: sweep deletes a VM that stopped (vm_sweep.py); Compute Engine's lifetime limit is the last backstop.
STARTUP_SCRIPT = r"""#!/bin/bash
set -u
MD=http://metadata.google.internal/computeMetadata/v1
get() { curl -sf -H Metadata-Flavor:Google "$MD/$1"; }
token() { get instance/service-accounts/default/token | sed -E 's/.*"access_token":"([^"]+)".*/\1/'; }
say() { echo "[mesh-vm] $*"; logger -t mesh-vm "$*" 2>/dev/null || true; }
end_vm() {
  trap - EXIT
  NAME=$(get instance/name); ZONE=$(get instance/zone)
  for i in $(seq 1 __TRIES__); do
    TOKEN=$(get instance/service-accounts/default/token | sed -E 's/.*"access_token":"([^"]+)".*/\1/')
    CODE=$(curl -s -o /dev/null -w '%{http_code}' -X DELETE -H "Authorization: Bearer $TOKEN" \
      "https://compute.googleapis.com/compute/v1/$ZONE/instances/$NAME")
    case "$CODE" in
      2*|404) say "deleting itself (HTTP $CODE)"; sleep 300; break ;;
      *) say "self-delete refused (HTTP $CODE), try $i of __TRIES__"; sleep 20 ;;
    esac
  done
  say "powering off: a stopped VM bills no machine, and the worker's sweep deletes it"
  shutdown -h now || poweroff -f || echo o > /proc/sysrq-trigger
}
trap end_vm EXIT
mkdir -p /mnt/stateful_partition/work /mnt/stateful_partition/dockercfg
# the mesh container runs as the image's own user, not root: the workspace folder (its TMPDIR) must be
# writable by it, or OpenMPI cannot make its session folder and every parallel snappyHexMesh stops at
# once (job c06bb745: "/work/ompi.<host>.1000 - Permission denied")
chmod 1777 /mnt/stateful_partition/work
export HOME=/mnt/stateful_partition/dockercfg
PULLED=""
pull_image() {
  [ "$1" = "$PULLED" ] && return
  docker-credential-gcr configure-docker --registries="$(echo "$1" | cut -d/ -f1)" >/dev/null 2>&1 || true
  for i in 1 2 3; do docker pull "$1" && break; sleep 15; done
  PULLED=$1
}
# the run's own result, when its container wrote none (killed at the wall, out of memory, crashed): said in its
# place - never over one the mesher wrote (ifGenerationMatch=0: a result already there is kept, HTTP 412)
report_end() {
  B=${OUT#gs://}; BUCKET=${B%%/*}; KEY=${B#*/}; RES="${KEY%/*}/result.json"
  BODY="{\"rc\": -3, \"timed_out\": false, \"vm_ended\": {\"why\": \"$1\", \"exit_code\": \"$2\", \"rule\": \"__RULE__\", \"said\": \"$3\"}, \"log_tail\": \"[CLOUD_RUN_FAILED] $ENG: the mesh VM's container ended without a result ($1, exit code $2)\"}"
  CODE=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "Authorization: Bearer $(token)" \
    -H 'Content-Type: application/json' --data-binary "$BODY" \
    "https://storage.googleapis.com/upload/storage/v1/b/$BUCKET/o?uploadType=media&ifGenerationMatch=0&name=${RES//\//%2F}")
  case "$CODE" in
    2*) say "run $ID: its container ended without a result ($1, exit code $2) - said in its place" ;;
    412) ;;
    *) say "run $ID: its end ($1, exit code $2) could not be written (HTTP $CODE)" ;;
  esac
}
ooms() { dmesg 2>/dev/null | grep -ci 'out of memory' || true; }
# this machine is being taken away, or shut down: what ends in it now did not end by itself
going_down() {
  [ "$(get instance/preempted || true)" = "TRUE" ] || [ "$(systemctl is-system-running 2>/dev/null || true)" = "stopping" ]
}
run_one() {
  IFS='|' read -r ID IN OUT ENG T CON _OLD RANKS IMG WALL <<< "$1"
  case "$T" in ''|*[!0-9]*) T=0 ;; esac
  # the VM's stop is the machine's wall (a run value from before RUN-4's wall field: its timeout, as it was)
  case "$WALL" in ''|*[!0-9]*) WALL=$T ;; esac
  pull_image "$IMG"
  find /mnt/stateful_partition/work -mindepth 1 -delete 2>/dev/null || true
  END=$(( $(date +%s) + WALL + __MARGIN__ ))
  OOM0=$(ooms)
  WHY=""
  docker rm -f mesh >/dev/null 2>&1 || true
  say "run $ID: meshing"
# --cpus: every core of the VM, stated as the container's CPU QUOTA. The mesher sizes its parallel
# work by that quota (engines/determinism.snappy_ranks); without one it fell back to MESH_THREADS (8)
# and snappyHexMesh ran 8 ranks on a 16-, 32- or 64-core VM. Same machine type, same count.
# not --rm: how the container ended (out of memory, its exit code, the last it wrote) is read once it has, then it is removed
docker run -d --name mesh --cpus "$(nproc)" \
    -e INPUT_URI="$IN" -e OUTPUT_URI="$OUT" -e ENGINE="$ENG" -e TIMEOUT="$T" \
    -e HEXERA_MESH_CONTRACT="$CON" \
    -e MESH_SNAPPY_RANKS="$RANKS" \
    -e PYTHONFAULTHANDLER=1 \
    -e TMPDIR=/work -v /mnt/stateful_partition/work:/work \
    "$IMG" python -m meshpipeline.runtime.mesh_runner || say "the mesh container did not start"
  while [ "$(docker inspect -f '{{.State.Running}}' mesh 2>/dev/null)" = "true" ]; do
    if [ "$(date +%s)" -ge "$END" ]; then
      say "past the machine's wall (+ __MARGIN__ s): stopping the mesh"
      docker stop -t 60 mesh || docker kill mesh || true
      WHY=__DEADLINE__
      break
    fi
    # (its job gave the run up and keeps the VM: RUN-20, stop_run)
    if [ "$(get instance/attributes/mesh-stop || true)" = "$ID" ]; then
      say "run $ID: given up by its job"
      docker kill mesh || true
      WHY=__STOPPED__
      break
    fi
    # (the VM is free for its job's next run as soon as this one ends)
    timeout __LOOK__ docker wait mesh >/dev/null 2>&1 || sleep 1
  done
  read -r KILLED CODE <<< "$(docker inspect -f '{{.State.OOMKilled}} {{.State.ExitCode}}' mesh 2>/dev/null)"
  case "$CODE" in ''|*[!0-9-]*) CODE=unknown ;; esac
  if [ -z "$WHY" ]; then
    if [ "$KILLED" = "true" ] || { [ "$CODE" = "137" ] && [ "$(ooms)" -gt "$OOM0" ]; }; then
      WHY=__OOM__
    elif going_down; then
      WHY=__MACHINE__
    else
      WHY=__EXIT__
    fi
  fi
  # (the last it wrote goes with how it ended, before it is removed; in base64, so nothing in it can break the document)
  SAID=$(docker logs --tail 80 mesh 2>&1 | tail -c 6000 | base64 | tr -d '\n')
  docker rm -f mesh >/dev/null 2>&1 || true
  say "the mesh container has exited ($WHY, exit code $CODE)"
  report_end "$WHY" "$CODE" "$SAID"
}
LEASE=$(get instance/attributes/hold-lease || true)
HELD_AT=$(date +%s)
STALE=__STALE__
held() {
  # (read again each time: a VM ready for a conversation is handed to the job its Proceed started - RUN-20)
  L=$(get instance/attributes/hold-lease || true); [ -n "$L" ] && LEASE=$L
  S=$(get instance/attributes/hold-stale || true); case "$S" in ''|*[!0-9]*) ;; *) STALE=$S ;; esac
  [ -n "$LEASE" ] || return 1
  TOKEN=$(get instance/service-accounts/default/token | sed -E 's/.*"access_token":"([^"]+)".*/\1/')
  BODY=$(curl -s -w '|%{http_code}' -H "Authorization: Bearer $TOKEN" "$LEASE" || true)
  case "${BODY##*|}" in
    200) L=${BODY%%|*}; case "$L" in ''|*[!0-9]*) ;; *) HELD_AT=$L ;; esac ;;
    404) say "its job has released it"; return 1 ;;
  esac
  if [ $(( $(date +%s) - HELD_AT )) -ge "$STALE" ]; then
    say "its job has not renewed its hold in $STALE s"; return 1
  fi
}
LAST=""
READY=$(get instance/attributes/ready-url || true)
case "$READY" in https://*)
  # RUN-20: no run yet - the image first, then said, so a run is only ever handed to a VM that can start it at once
  if [ -z "$(get instance/attributes/mesh-run || true)" ]; then
    pull_image "$(get instance/attributes/mesh-image)"
    curl -s -o /dev/null -X POST -H "Authorization: Bearer $(token)" -H 'Content-Type: text/plain' \
      --data-binary "$(get instance/id)" "$READY"
  fi ;;
esac
while true; do
  RUN=$(get instance/attributes/mesh-run || true)
  if [ -n "$RUN" ] && [ "${RUN%%|*}" != "$LAST" ]; then
    LAST=${RUN%%|*}
    run_one "$RUN"
    HELD_AT=$(date +%s)
    continue
  fi
  held || break
  # (a run handed over is seen as it comes, not at the next look: the request ends when the metadata changes)
  curl -sf -o /dev/null -H Metadata-Flavor:Google \
    "$MD/instance/attributes/?recursive=true&wait_for_change=true&timeout_sec=__POLL__" || sleep __POLL__
done
""".replace("__TRIES__", str(SELF_DELETE_TRIES)).replace("__MARGIN__", str(CONTAINER_MARGIN_S)).replace(
    "__POLL__", str(HOLD_POLL_S)).replace("__STALE__", str(WARM_IDLE_S)).replace("__RULE__", RULE_WALL).replace(
    "__DEADLINE__", END_DEADLINE).replace("__OOM__", END_OUT_OF_MEMORY).replace("__EXIT__", END_EXIT).replace(
    "__STOPPED__", END_STOPPED).replace("__MACHINE__", END_MACHINE).replace("__LOOK__", str(STOP_LOOK_S))


@dataclass(frozen=True)
class VmReference:
    """projects/{p}/zones/{z}/instances/{name} - what a cancel deletes - and, for a VM HELD for its job (RUN-4),
    the run it was handed (`run`: run_id): one held VM takes several runs of its job. `lent`: a conversation's VM with a
    run of no job on it (lend_session_vm): that run may be stopped, the VM is never this run's to delete."""
    instance_name: str
    run: str = ""
    lent: bool = False

    @property
    def operation_name(self) -> str:
        # what the claim records as the provider reference: the instance, said as a GCE resource. Each claim's
        # reference is unique (uq_native_submission_claims_provider_reference), so a held VM's names its run too:
        # without it every pass after the first on the job's VM was refused at its claim (job c06bb745, 27 Nov:
        # "UniqueViolation ... provider_reference ... instances/mesh-big-fdf694fcb8a6c332ca27 already exists")
        return f"gce:{self.instance_name}" + (f"#{self.run}" if self.run else "")


def run_id(output_uri: str) -> str:
    """The id of one run (the `mesh-run` value's first field): its output's, so the same run handed over twice is
    run once."""
    return hashlib.sha256(output_uri.encode()).hexdigest()[:16]


def instance_name(operation_key: str, machine: str, holder: str = "") -> str:
    """A name derived from the operation (a replacement worker derives the same one) and the machine
    (a step up is a new VM): lower-case, under 63 characters. A VM HELD for its job (`holder`, RUN-4) is
    named by the job and the machine instead: every run of the job on that machine derives the same one."""
    ident = f"job:{holder}" if holder else operation_key
    digest = hashlib.sha256(f"{ident}|{machine}".encode()).hexdigest()[:20]
    return f"mesh-big-{digest}"


def job_label(holder: str) -> str:
    """The `job` label a held VM carries (a label value: lower-case letters, digits, - and _)."""
    return re.sub(r"[^a-z0-9_-]", "-", str(holder).lower())[:63]


def machine_wall_s(timeout: int) -> int:
    """Where the VM stops a mesh (RULE_WALL): the machine's wall (contracts/native_time.VM_WALL_S), or the run's
    timeout when that is longer - never sooner."""
    from meshpipeline.contracts.native_time import VM_WALL_S
    return max(int(timeout), int(VM_WALL_S))


def run_value(*, input_uri: str, output_uri: str, engine: str, timeout: int, contract: str,
              ranks: str, image: str) -> str:
    """The `mesh-run` metadata value the VM reads a run from (STARTUP_SCRIPT), one request for all of it. Its
    id is the run's output: the same run handed over twice is run once. The last field is where the VM stops the
    mesh (machine_wall_s), apart from the timeout the mesher reads."""
    rid = run_id(output_uri)
    # the seventh field's place is kept ("false"): a VM an older worker booted, held for its job up to
    # HOLD_LIFETIME_S, still reads the fields after it in the same places
    return "|".join([rid, input_uri, output_uri, engine, str(int(timeout)), contract,
                     "false", ranks, image, str(machine_wall_s(timeout))])


def _job_container() -> tuple[str, str]:
    """(image, service account) of the deployment's Cloud Run mesh job: the VM runs exactly what the
    job runs, as the identity the job runs as."""
    import requests as _rq

    from meshpipeline.adapters.mesh_execution.cloud_run_client import _access_token
    name = f"projects/{provcfg.GCP_PROJECT_ID}/locations/{provcfg.GCP_REGION}/jobs/{provcfg.CLOUDRUN_JOB}"
    resp = _rq.get(f"https://run.googleapis.com/v2/{name}", headers={"Authorization": f"Bearer {_access_token()}"},
                   timeout=60)
    if resp.status_code == 403:
        # said as what it is, with the grant (deploy/gcp create-worker-fleet.sh 2c; access_check at start)
        raise PermissionError(f"HTTP 403: this worker may not read the mesh job {provcfg.CLOUDRUN_JOB} (run.jobs.get), "
                              "which the big-machine route needs - grant it roles/run.viewer on the job")
    resp.raise_for_status()
    tpl = (resp.json().get("template") or {}).get("template") or {}
    image = str(((tpl.get("containers") or [{}])[0]).get("image") or "")
    account = str(tpl.get("serviceAccount") or "")
    if not image:
        raise RuntimeError("the Cloud Run mesh job names no image")
    return image, account


def run_metadata(*, image: str, input_uri: str, output_uri: str, engine: str, timeout: int) -> dict:
    """The metadata of one run, as the VM reads it (`mesh-run`) and as an operator and the sweep read it."""
    from meshpipeline.contracts.mesh_execution import MESH_EXCHANGE_VERSION

    # The rank pin, as on the Cloud Run route: the module that decides rank count runs in the container.
    try:
        import meshpipeline.engines.determinism as dcfg
        ranks = str(dcfg.MESH_SNAPPY_RANKS or "")
    except Exception:  # noqa: BLE001 - a sizing hint never stops a mesh being submitted
        ranks = ""
    meta = {"mesh-image": image, "input-uri": input_uri, "output-uri": output_uri, "engine": engine,
            "timeout": str(int(timeout)), "mesh-contract": str(MESH_EXCHANGE_VERSION),
            "mesh-snappy-ranks": ranks}
    meta["mesh-run"] = run_value(input_uri=input_uri, output_uri=output_uri, engine=engine, timeout=timeout,
                                 contract=str(MESH_EXCHANGE_VERSION), ranks=ranks, image=image)
    return meta


def instance_body(*, name: str, zone: str, machine: str, image: str, account: str, input_uri: str,
                  output_uri: str, engine: str, timeout: int, disk_gb: int, holder: str = "",
                  warm: bool = False, job: str = "") -> dict:
    """The instances.insert body (pure: tests read it). A VM held for its job (`holder`) waits for the job's
    next run while the job holds it (hold_url) and lives at least HOLD_LIFETIME_S; one with no holder ends with
    its run."""
    meta = {**run_metadata(image=image, input_uri=input_uri, output_uri=output_uri, engine=engine,
                           timeout=timeout),
            "hold-lease": hold_url(holder) if holder else "",
            "startup-script": STARTUP_SCRIPT}
    labels = {"purpose": LABEL, "engine": engine.lower()[:60]}
    if warm:
        # RUN-20: ready for a conversation (`holder`), no run on it: what waits is the image, and the hold's own limit
        meta = {k: v for k, v in meta.items() if k not in ("mesh-run", "input-uri", "output-uri")}
        meta |= {"hold-stale": str(WARM_IDLE_S), "ready-url": ready_url(name),
                 "exchange-bucket": str(provcfg.GCP_MESH_BUCKET or "")}
        labels[WARM_LABEL] = job_label(holder)
        if job:
            # (asked for by the conversation's job itself, ask_for_job_vm: the job's from its first moment)
            labels["job"] = job_label(job)
            meta |= {"hold-lease": hold_url(job), "hold-stale": str(WARM_IDLE_S)}
    elif holder:
        labels["job"] = job_label(holder)
    # the last backstop past the VM's own stop at the machine's wall (RULE_WALL)
    lifetime = machine_wall_s(timeout) + LIFETIME_MARGIN_S
    if holder:
        # (room for the longest run to START hours in: a run is only handed over when its whole wall still fits, and a
        # machine 20 minutes old was refused its job's next run)
        lifetime += HOLD_LIFETIME_S
    body: dict = {
        "name": name,
        "machineType": f"zones/{zone}/machineTypes/{machine}",
        "labels": labels,
        "disks": [{"boot": True, "autoDelete": True,
                   "initializeParams": {"sourceImage": BOOT_IMAGE, "diskSizeGb": str(int(disk_gb)),
                                        "diskType": f"zones/{zone}/diskTypes/pd-balanced"}}],
        "networkInterfaces": [{"network": "global/networks/default",
                               "accessConfigs": [{"type": "ONE_TO_ONE_NAT", "name": "External NAT"}]}],
        "metadata": {"items": [{"key": k, "value": v} for k, v in meta.items()]},
        "scheduling": {"automaticRestart": False, "onHostMaintenance": "TERMINATE",
                       "instanceTerminationAction": "DELETE",
                       "maxRunDuration": {"seconds": str(lifetime)}},
    }
    if account:
        body["serviceAccounts"] = [{"email": account, "scopes": ["https://www.googleapis.com/auth/cloud-platform"]}]
    return body


#: The states of a VM that may still take its job's next run.
LIVE = frozenset({"PROVISIONING", "STAGING", "RUNNING"})
#: How long a worker waits for a held VM it could not reuse to be gone before starting its replacement.
REPLACE_WAIT_S = 300


def _meta(vm: dict) -> dict[str, str]:
    return {str(i.get("key")): str(i.get("value") or "") for i in ((vm.get("metadata") or {}).get("items") or [])}


def _machine_of(vm: dict) -> str:
    return str(vm.get("machineType") or "").rsplit("/", 1)[-1]


def _ref(vm: dict) -> VmReference:
    return VmReference(f"projects/{provcfg.GCP_PROJECT_ID}/zones/{vm.get('zone')}/instances/{vm.get('name')}")


def _lifetime_left_s(vm: dict, now: float) -> float:
    """What is left of a VM's Compute Engine lifetime limit (maxRunDuration), in seconds; 0 when unreadable."""
    from datetime import datetime
    try:
        created = datetime.fromisoformat(str(vm.get("creationTimestamp"))).timestamp()
        limit = float(((vm.get("scheduling") or {}).get("maxRunDuration") or {}).get("seconds") or 0)
    except (TypeError, ValueError):
        return 0.0
    return created + limit - now


#: Renewals this close together keep a hold UNBROKEN (renew_job_hold): well inside WARM_IDLE_S, so a VM that
#: saw no gap this long cannot have ended itself.
HOLD_UNBROKEN_S = WARM_IDLE_S - WARM_EDGE_S
#: The jobs this process holds VMs for: only they renew a hold (a job that never took a VM writes nothing).
_HELD: set[str] = set()
#: the third field of a hold whose run needs no machine for now
_IDLE = "idle"


def hold_object(holder: str) -> str:
    return f"{HOLDS_PREFIX}{job_label(holder)}"


def hold_url(holder: str) -> str:
    """Where the VM reads its job's hold (the JSON API's media URL: the VM has curl and a token, no SDK)."""
    from urllib.parse import quote
    return (f"https://storage.googleapis.com/storage/v1/b/{provcfg.GCP_MESH_BUCKET}/o/"
            f"{quote(hold_object(holder), safe='')}?alt=media")


class Hold(NamedTuple):
    """`at`: when it was last renewed; `since`: since when it has been unbroken; `idle`: the run needs no machine for now, so
    whoever renews it for the run (the lease keeper, while the worker is stuck in one step) leaves it."""

    at: float
    since: float
    idle: bool = False


def _read_hold(holder: str) -> Hold | None:
    """The job's hold, or None when there is none. A read that fails for any other reason RAISES: unreadable is not
    released."""
    from meshpipeline.adapters.mesh_execution.gcs_exchange import download_exchange_bytes
    raw = download_exchange_bytes(hold_object(holder), bucket=str(provcfg.GCP_MESH_BUCKET or ""))
    if raw is None:
        return None
    at, since, idle = (*raw.decode("utf-8", "replace").split("|"), "", "")[:3]
    try:
        return Hold(float(at), float(since or at), idle == _IDLE)
    except ValueError:
        return None


def _read_hold_or_none(holder: str) -> Hold | None:
    try:
        return _read_hold(holder)
    except Exception as exc:  # noqa: BLE001 - not known: no hold to continue (a VM is then not reused)
        logger.warning("the hold of job %s could not be read (%s)", holder, type(exc).__name__)
        return None


def renew_job_hold(holder: str, *, now: float | None = None, force: bool = False, due: bool | None = None) -> None:
    """The job's meshing run still holds its VMs: write `<now>|<since>` to its hold, `since` carried over while
    the renewals are unbroken (HOLD_UNBROKEN_S apart at most). Only for a job that holds VMs: one that took a
    VM here (`force`), or whose hold is already there - a run adopted from a worker that handed the job on.
    `due` (contracts/mesh_execution.machine_due): False writes that nothing is due on them, and WARM_IDLE_S runs from now;
    not given (another process renews for the run) leaves a hold that says so as it is."""
    now = time.time() if now is None else now
    prev = _read_hold_or_none(holder)
    if not (force or holder in _HELD or prev is not None):
        return
    if due is None and not force and prev is not None and prev.idle:
        return
    _HELD.add(holder)
    from meshpipeline.adapters.mesh_execution.gcs_exchange import storage_client
    since = prev.since if prev is not None and now - prev.at <= HOLD_UNBROKEN_S else now
    storage_client().bucket(provcfg.GCP_MESH_BUCKET).blob(hold_object(holder)).upload_from_string(
        f"{int(now)}|{int(since)}" + (f"|{_IDLE}" if due is False else ""), content_type="text/plain")


def hold_since(holder: str, *, now: float | None = None) -> float | None:
    """Since when the job's hold on its VMs has been unbroken, or None when it is gone or stale."""
    now = time.time() if now is None else now
    hold = _read_hold_or_none(holder)
    if hold is None or now - hold[0] > HOLD_UNBROKEN_S:
        return None
    return hold[1]


def _last_run(vm: dict) -> tuple[bool, float | None]:
    """(whether the VM's current run is over - its result is written, or it was collected and its exchange
    released, input included - and seconds since it was last heard from: its beacon, or the result of a run that ended
    before its first; None when unknown), read from the exchange its metadata names. Never raises: unreadable reads as busy."""
    meta = _meta(vm)
    if (vm.get("labels") or {}).get(WARM_LABEL) and not meta.get("mesh-run"):
        return True, 0.0            # RUN-20: ready before Proceed, no run on it yet
    uri, in_uri = meta.get("output-uri", ""), meta.get("input-uri", "")
    if not uri.startswith("gs://"):
        return False, None
    bucket_name, _, key = uri[5:].partition("/")
    in_key = in_uri[5:].partition("/")[2] if in_uri.startswith(f"gs://{bucket_name}/") else ""
    try:
        from meshpipeline.adapters.mesh_execution.gcs_exchange import storage_client
        from meshpipeline.artifact_keys import progress_key_beside, result_key_beside
        bucket = storage_client().bucket(bucket_name)
        result = bucket.get_blob(result_key_beside(key))
        done = result is not None or bool(in_key and not bucket.blob(in_key).exists())
        heard = [b.updated.timestamp() for b in (result, bucket.get_blob(progress_key_beside(key)))
                 if getattr(b, "updated", None) is not None]
        return done, max(0.0, time.time() - max(heard)) if heard else None
    except Exception as exc:  # noqa: BLE001 - not known is busy: the VM is left alone
        logger.warning("mesh VM %s: its last run could not be read (%s)", vm.get("name"), type(exc).__name__)
        return False, None


def reusable(vm: dict, *, timeout: int, now: float | None = None, done: bool = True,
             idle_s: float | None = 0.0, held_since: float | None = 0.0) -> bool:
    """Whether a held VM may take a run of `timeout` seconds (pure: tests read it): it is up, its last run is
    over (`done`: never one still meshing - a run of a job taken over must not queue behind, or kill, a pass
    left to finish), it is still waiting for its next run (its job's hold unbroken, `held_since`, since its
    last run ended, `idle_s` ago by its beacon: a VM that saw its hold lapse may be ending itself, and a run it
    never reads would be lost to the never-heard wait), and the run fits, with its margin, in what is left of
    its lifetime limit."""
    now = time.time() if now is None else now
    return (str(vm.get("status") or "") in LIVE and done
            and idle_s is not None and held_since is not None and held_since <= now - idle_s
            and _lifetime_left_s(vm, now) >= int(timeout) + CONTAINER_MARGIN_S + 600)


def _hand_over(vm: dict, meta: dict, session=None, *, as_read: bool = False) -> bool:
    """Give a held VM its job's next run: its metadata is set to the run's (the VM reads `mesh-run` and
    starts it). True once Compute Engine took the change; a request whose answer never came is
    INDETERMINATE (the VM may be meshing it). `as_read`: only onto the VM as `vm` was read - one that somebody
    changed meanwhile (another job took it) is left as it is."""
    import requests as _rq

    from meshpipeline.adapters.mesh_execution.cloud_run_client import _access_token
    s = session or _rq
    path = _ref(vm).instance_name
    for _ in range(2):
        md = vm.get("metadata") or {}
        items = {str(i.get("key")): i.get("value") for i in (md.get("items") or [])}
        items.update(meta)
        body = {"fingerprint": md.get("fingerprint", ""),
                "items": [{"key": k, "value": v} for k, v in items.items()]}
        try:
            resp = s.post(f"https://compute.googleapis.com/compute/v1/{path}/setMetadata", json=body,
                          headers={"Authorization": f"Bearer {_access_token()}"}, timeout=60)
        except _rq.exceptions.RequestException as exc:
            raise SubmissionIndeterminate(
                f"handing a run to VM {vm.get('name')} failed in transport ({type(exc).__name__})") from None
        if 200 <= resp.status_code < 300:
            return True
        if resp.status_code != 412 or as_read:     # 412: its metadata moved meanwhile - read it again, once
            logger.warning("mesh VM %s did not take the run (HTTP %s)", vm.get("name"), resp.status_code)
            return False
        again = describe_vm(str(vm.get("name")), session=session)
        if again is None:
            return False
        vm = again
    return False


def _wait_gone(name: str, limit_s: int = REPLACE_WAIT_S) -> bool:
    """Whether the VM of this name is gone, waited for up to `limit_s`."""
    waited = 0
    while describe_vm(name) is not None:
        if waited >= limit_s:
            return False
        time.sleep(10)
        waited += 10
    return True


def _held_vm(name: str, holder: str, machine: str, *, meta: dict, timeout: int,
             disk_gb: int = 0) -> tuple[VmReference | None, bool]:
    """THE JOB'S VM, TAKEN AGAIN (RUN-4): (the VM held for this job on this machine, when it took the run;
    whether its name is free for a new one). The job's VM on ANOTHER machine - the run before a step up or
    back down - is released once its run is over: one VM per job. A VM still meshing is never deleted (a job
    taken over may have a pass left to finish on it), and never handed a run to queue behind that pass."""
    label = job_label(holder)
    taken = None                    # the VM the job took over from its conversation (RUN-20), on this machine
    for other in list_vms():
        if (other.get("labels") or {}).get("job") == label and other.get("name") != name:
            if taken is None and _machine_of(other) == machine and str(other.get("status") or "") in LIVE:
                taken = other
            elif str(other.get("status") or "") not in LIVE or _last_run(other)[0]:
                delete_vm(_ref(other), why=f"its job's next run is on a {machine}")
    vm = taken or describe_vm(name)
    if vm is None:
        if had(holder) == machine:
            _replaced.add(str(holder))
        return None, True
    up = str(vm.get("status") or "") in LIVE
    done, idle_s = _last_run(vm) if up else (True, None)
    since = hold_since(holder) if up and done else None
    disk = int(((vm.get("disks") or [{}])[0]).get("diskSizeGb") or 0)
    roomy = disk >= disk_gb or not vm.get("disks")              # a later pass may need a bigger workspace
    if roomy and reusable(vm, timeout=timeout, done=done, idle_s=idle_s, held_since=since) \
            and _hand_over(vm, meta):
        logger.warning("mesh for %s runs on the %s VM its job holds (%s, %s): no boot, no image pull",
                       meta.get("engine"), machine, vm.get("name"), RULE)
        return _ref(vm), False
    if up and not done:
        return None, False
    delete_vm(_ref(vm), why=f"it could not take its job's next run: {_not_reusable(vm, timeout, up, roomy, idle_s, since)}")
    return None, _wait_gone(name)


def _not_reusable(vm: dict, timeout: int, up: bool, roomy: bool, idle_s: float | None, since: float | None) -> str:
    """Why a held VM did not take its job's next run (_held_vm's conditions and reusable's, one by one), for the log."""
    now = time.time()
    if not up:
        return f"it is {str(vm.get('status') or 'gone').lower()}"
    if not roomy:
        return "its disk is too small for this one"
    if idle_s is None:
        return "nothing says when its last run was heard from"
    if since is None or since > now - idle_s:
        return f"its hold lapsed since its last run ended {idle_s:.0f} s ago"
    if (left := _lifetime_left_s(vm, now)) < int(timeout) + CONTAINER_MARGIN_S + 600:
        return f"it has {left:.0f} s of its lifetime left and the run may take {timeout} s"
    return "Compute Engine did not take the change"


class _NameTaken(Exception):
    """A held VM's name is taken by a VM that did not take this run."""


#: RUN-16: Compute Engine ACCEPTS an insert (HTTP 200, an operation) and refuses it a moment later in that operation
#: (job of the aircraft, 30 Nov: "Quota 'C2D_CPUS' exceeded. Limit: 100.0 in region us-central1" - and the run then
#: waited VM_START_S, 30 minutes, for a VM that never existed, three passes running). The operation is watched for
#: this long after the insert; its error is the answer.
INSERT_WATCH_S = 120
INSERT_POLL_S = 3.0
RULE_REFUSED = "RUN-16"
#: a refusal for the whole region: another zone of it does not help
_REGION_REFUSALS = ("QUOTA_EXCEEDED", "quotaExceeded", "Quota '")
#: a refusal for one zone: the next zone is tried
_ZONE_REFUSALS = ("ZONE_RESOURCE_POOL_EXHAUSTED", "does not exist in zone", "not available", "RESOURCE_AVAILABILITY",
                  "UNSUPPORTED_OPERATION", "STOCKOUT")


class MachineRefused(RuntimeError):
    """RUN-16: Compute Engine refused the machine (no quota in the region, none free in any zone) - told within
    seconds, so the run falls back (mesh_machine.fallback) or moves on, never waits for a VM that never came."""


def _operation_error(op: dict) -> str:
    errs = ((op or {}).get("error") or {}).get("errors") or []
    return "; ".join(f"{e.get('code', '')}: {e.get('message', '')}".strip(": ") for e in errs if isinstance(e, dict))


def _watch_insert(resp, *, token: str) -> str:
    """RUN-16: the error Compute Engine gave the accepted insert's operation ('' when it went on, or when there is no
    operation to read): read at once, then every INSERT_POLL_S until it is DONE or INSERT_WATCH_S has passed."""
    import requests as _rq
    try:
        op = resp.json()
    except Exception:  # noqa: BLE001 - an answer without an operation is the accepted insert as before
        return ""
    if not isinstance(op, dict):
        return ""
    waited = 0.0
    while True:
        err = _operation_error(op)
        if err or str(op.get("status") or "") == "DONE" or not op.get("selfLink") or waited >= INSERT_WATCH_S:
            return err
        time.sleep(INSERT_POLL_S)
        waited += INSERT_POLL_S
        try:
            got = _rq.get(str(op["selfLink"]), headers={"Authorization": f"Bearer {token}"}, timeout=30)
            if 200 <= got.status_code < 300:
                op = got.json()
        except Exception:  # noqa: BLE001 - a read that failed is read again; past the watch the insert stands
            logger.debug("VM insert operation not read", exc_info=True)


def _insert(*, name: str, holder: str, machine: str, image: str, account: str, input_uri: str,
            output_uri: str, engine: str, timeout: int, disk_gb: int, warm: bool = False, job: str = "") -> VmReference:
    import requests as _rq

    from meshpipeline.adapters.mesh_execution.cloud_run_client import _access_token
    last = ""
    for suffix in ZONE_SUFFIXES:
        zone = f"{provcfg.GCP_REGION}-{suffix}"
        body = instance_body(name=name, zone=zone, machine=machine, image=image, account=account,
                             input_uri=input_uri, output_uri=output_uri, engine=engine, timeout=timeout,
                             disk_gb=disk_gb, holder=holder, warm=warm, **({"job": job} if job else {}))
        url = f"https://compute.googleapis.com/compute/v1/projects/{provcfg.GCP_PROJECT_ID}/zones/{zone}/instances"
        try:
            resp = _rq.post(url, json=body, headers={"Authorization": f"Bearer {_access_token()}"}, timeout=60)
        except _rq.exceptions.RequestException as exc:
            raise SubmissionIndeterminate(
                f"{engine}: the VM request failed in transport ({type(exc).__name__}); it may exist") from None
        if 200 <= resp.status_code < 300:
            # RUN-16: accepted is not started - the operation says whether Compute Engine refused it after all
            refused = _watch_insert(resp, token=_access_token())
            if refused:
                last = f"{refused} in {zone}"
                logger.warning("mesh for %s: Compute Engine refused the %s VM in %s: %s (%s)", engine, machine, zone,
                               refused[:300], RULE_REFUSED)
                if any(k in refused for k in _REGION_REFUSALS):
                    raise MachineRefused(f"no {machine} VM could be started: {refused[:300]}")
                if any(k in refused for k in _ZONE_REFUSALS):
                    continue
                raise MachineRefused(f"no {machine} VM could be started: {refused[:300]}")
            ref = VmReference(f"projects/{provcfg.GCP_PROJECT_ID}/zones/{zone}/instances/{name}")
            logger.warning("mesh for %s runs on a %s VM in %s (%s, %s%s)", engine, machine, zone, name, RULE,
                           f", held for job {job or holder}" if holder else "")
            return ref
        if resp.status_code == 409:
            if holder:
                # a held VM is named by its job, not its run: the VM there is not running THIS run
                raise _NameTaken(name)
            # ALREADY THERE: a previous worker started this very run (same operation, same machine)
            return VmReference(f"projects/{provcfg.GCP_PROJECT_ID}/zones/{zone}/instances/{name}")
        text = resp.text[:400]
        last = f"HTTP {resp.status_code} in {zone}"
        if any(k in text for k in _ZONE_REFUSALS):
            continue
        if any(k in text for k in _REGION_REFUSALS):
            raise MachineRefused(f"no {machine} VM could be started: {text[:300]}")
        break
    raise MachineRefused(f"no {machine} VM could be started ({last})")


def trigger_vm(*, input_uri: str, output_uri: str, engine: str, timeout: int, operation_key: str,
               decision: dict, holder: str = "") -> VmReference:
    """Start the run on a VM. A run of a job that holds a VM on this machine is handed to it (RUN-4);
    otherwise one is started, each zone of the region tried in turn when one has no such machine free. When
    the job's VM is busy, or its name is not yet free, the run gets a VM of its own that ends with it. A
    request whose answer never came is INDETERMINATE (the VM may exist), never "not started"."""
    machine = str(decision.get("machine") or "")
    if not machine:
        raise RuntimeError("no machine named for a Compute Engine run")
    if holder:
        from meshpipeline.contracts.mesh_execution import machine_settled
        machine_settled()           # (one asked for at Proceed is there or refused by now: never a second one beside it)
    image, account = _job_container()
    disk_gb = max(MIN_DISK_GB, int(4 * float(decision.get("workspace_gib") or 0.0)) + 50)
    from functools import partial
    insert = partial(_insert, machine=machine, image=image, account=account, input_uri=input_uri,
                     output_uri=output_uri, engine=engine, timeout=timeout, disk_gb=disk_gb)
    unheld = instance_name(operation_key, machine)
    if not holder:
        return insert(name=unheld, holder="")
    name = instance_name(operation_key, machine, holder)
    # the run holds the job's VMs from now (a broken hold restarts its `since`: a VM idle across the gap is not
    # handed the run)
    renew_job_hold(holder, force=True)
    meta = run_metadata(image=image, input_uri=input_uri, output_uri=output_uri, engine=engine, timeout=timeout)
    held, free = _held_vm(name, holder, machine, meta=meta, timeout=timeout, disk_gb=disk_gb)
    # the job's VM takes many runs: each one's reference names its run (VmReference.operation_name)
    from dataclasses import replace
    if held is not None:
        return replace(held, run=run_id(output_uri))
    if free:
        try:
            return replace(insert(name=name, holder=holder), run=run_id(output_uri))
        except _NameTaken:
            pass
    logger.warning("mesh for %s runs on a %s VM of its own: the one job %s holds is busy or not yet gone",
                   engine, machine, holder)
    return insert(name=unheld, holder="")


def _zones() -> list[str]:
    return [f"{provcfg.GCP_REGION}-{s}" for s in ZONE_SUFFIXES]


def list_vms(session=None) -> list[dict]:
    """Every VM this route started in the deployment's project and region (LABEL), as Compute Engine
    describes it (name, zone, status, creationTimestamp, metadata). A zone that cannot be read is skipped,
    said; never raises."""
    import requests as _rq

    from meshpipeline.adapters.mesh_execution.cloud_run_client import _access_token
    s = session or _rq
    out: list[dict] = []
    for zone in _zones():
        url = (f"https://compute.googleapis.com/compute/v1/projects/{provcfg.GCP_PROJECT_ID}/zones/{zone}"
               f"/instances?filter=labels.purpose%3D{LABEL}")
        try:
            resp = s.get(url, headers={"Authorization": f"Bearer {_access_token()}"}, timeout=30)
            if resp.status_code == 404:
                continue
            resp.raise_for_status()
        except Exception as exc:  # noqa: BLE001 - one zone unread is one zone not swept this time
            logger.warning("mesh VMs in %s not listed: %s", zone, type(exc).__name__)
            continue
        for item in (resp.json() or {}).get("items") or []:
            out.append({**item, "zone": zone})
    return out


def describe_vm(name: str, session=None) -> dict | None:
    """The VM of this name in the region's zones as Compute Engine describes it (with its `zone`), or None."""
    import requests as _rq

    from meshpipeline.adapters.mesh_execution.cloud_run_client import _access_token
    s = session or _rq
    for zone in _zones():
        path = f"projects/{provcfg.GCP_PROJECT_ID}/zones/{zone}/instances/{name}"
        try:
            resp = s.get(f"https://compute.googleapis.com/compute/v1/{path}",
                         headers={"Authorization": f"Bearer {_access_token()}"}, timeout=30)
        except Exception as exc:  # noqa: BLE001 - not found this time; the sweep finds it later
            logger.info("mesh VM %s not looked up in %s: %s", name, zone, type(exc).__name__)
            continue
        if resp.status_code == 200:
            return {**(resp.json() or {}), "name": name, "zone": zone}
    return None


def find_vm(name: str, session=None) -> VmReference | None:
    """The VM of this name in the region's zones, or None (a worker collecting a run another worker started
    finds the VM by the name both derive: instance_name)."""
    vm = describe_vm(name, session=session)
    return None if vm is None else _ref(vm)


#: a machine in one of these runs nothing any more, or stops now: the run on it is over
DOWN = frozenset({"STOPPING", "STOPPED", "TERMINATED", "SUSPENDING", "SUSPENDED", "REPAIRING", "DEPROVISIONING"})
#: ... and one of these may still write a last word
_STILL_ENDING = frozenset({"STOPPING", "SUSPENDING", "DEPROVISIONING"})
#: Compute Engine has no machine of that name
NO_SUCH = "NO_SUCH_MACHINE"
#: one question may hold the look for the result up this long; one that got no answer is asked again only after ASK_AGAIN_S
ASK_TIMEOUT_S = 5.0
ASK_AGAIN_S = 30.0
#: how long an access token is used again (Google's metadata server gives none with less than five minutes left)
TOKEN_KEPT_S = 240.0


def status_of(ref: VmReference, *, token: str) -> str:
    """The run's machine as Compute Engine has it now: its status, NO_SUCH, or "" when the answer says neither (refused, too
    many questions, a fault of theirs). One question; raises when there was no answer at all."""
    import requests as _rq
    resp = _rq.get(f"https://compute.googleapis.com/compute/v1/{ref.instance_name}?fields=status",
                   headers={"Authorization": f"Bearer {token}"}, timeout=ASK_TIMEOUT_S)
    if resp.status_code == 404:
        return NO_SUCH
    return str((resp.json() or {}).get("status") or "") if resp.status_code == 200 else ""


class MachineWatch:
    """IS THE MACHINE OF A RUN STILL THERE, asked of Compute Engine at every look for the run's result. Only its own word that
    the machine is gone or stopped says so: with no answer nothing is known, and the run's own signs of life count
    (cloud_run_client.WAIT_STALL_S). `there`: it was seen up already; else a name nobody has yet is a machine still being made,
    for INSERT_WATCH_S."""

    def __init__(self, ref: VmReference, *, there: bool = False) -> None:
        self.ref, self._there, self._since = ref, there, time.time()
        self._token, self._token_at, self._ask_at = "", 0.0, 0.0

    def _ask(self) -> str:
        """status_of, with a token that is used again for a while."""
        from meshpipeline.adapters.mesh_execution.cloud_run_client import _access_token
        now = time.time()
        if not self._token or now - self._token_at >= TOKEN_KEPT_S:
            self._token, self._token_at = _access_token(), now
        return status_of(self.ref, token=self._token)

    def status(self) -> str:
        """The machine's status, "" with no answer. Never raises."""
        now = time.time()
        if now < self._ask_at:
            return ""
        try:
            said = self._ask()
        except Exception as exc:  # noqa: BLE001 - no answer, whatever kept it away
            logger.info("mesh VM %s: Compute Engine gave no answer (%s)", self.ref.instance_name.rsplit("/", 1)[-1],
                        type(exc).__name__)
            said = ""
        if not said:
            self._token, self._ask_at = "", now + ASK_AGAIN_S
        self._there = self._there or said in LIVE
        return said

    def lost(self) -> bool:
        said = self.status()
        return said in DOWN or (said == NO_SUCH and (self._there or time.time() - self._since >= INSERT_WATCH_S))

    def ended(self) -> bool:
        """It writes nothing more and its name is free: it is gone (or, lent and so not this run's to delete, stopped)."""
        said = self.status()
        return said == NO_SUCH or (self.ref.lent and said in DOWN - _STILL_ENDING)


def vm_of_run(output_uri: str) -> VmReference | None:
    """The machine that was handed this run, when one is found: how a worker that collects another's run knows it. None says
    nothing (a zone unread, a run on the mesh job)."""
    run = run_id(output_uri)
    vm = next((v for v in list_vms() if _meta(v).get("mesh-run", "").partition("|")[0] == run), None)
    return None if vm is None else _ref(vm)


def delete_vm(ref: VmReference, *, why: str) -> bool:
    """Delete a VM whose result nobody will collect. Best effort, never raises."""
    import requests as _rq

    from meshpipeline.adapters.mesh_execution.cloud_run_client import _access_token
    try:
        resp = _rq.delete(f"https://compute.googleapis.com/compute/v1/{ref.instance_name}",
                          headers={"Authorization": f"Bearer {_access_token()}"}, timeout=30)
    except Exception as exc:  # noqa: BLE001 - best effort; the VM's own lifetime limit deletes it anyway
        logger.warning("mesh VM %s NOT deleted (%s): %s", ref.instance_name.rsplit("/", 1)[-1], why,
                       type(exc).__name__)
        return False
    ok = 200 <= resp.status_code < 300 or resp.status_code == 404
    logger.warning("mesh VM %s %s (%s)", ref.instance_name.rsplit("/", 1)[-1],
                   "deleted" if ok else f"NOT deleted (HTTP {resp.status_code})", why)
    return ok


def warm_holder(session_id: str) -> str:
    return f"warm-{session_id}"


def ready_url(name: str) -> str:
    """Where a VM says it is ready (an upload the VM makes with curl and its token)."""
    from urllib.parse import quote
    return (f"https://storage.googleapis.com/upload/storage/v1/b/{provcfg.GCP_MESH_BUCKET}/o?uploadType=media&name="
            f"{quote(READY_PREFIX + name, safe='')}")


#: how long an ended machine's name is waited for (a deletion takes half a minute to a minute), and how often it is looked for
GONE_WAIT_S = 180
GONE_LOOK_S = 3


def _gone(name: str, *, sleep=time.sleep) -> bool:
    waited = 0
    while describe_vm(name) is not None:
        if waited >= GONE_WAIT_S:
            return False
        sleep(GONE_LOOK_S)
        waited += GONE_LOOK_S
    return True


def warm_session_vm(session_id: str, machines: tuple[str, ...]) -> str:
    """RUN-20: A VM READY FOR THIS CONVERSATION. Its hold is renewed; one is started when it has none. What was done:
    "renewed", "started", "taken" (its job has it) or "none" (Compute Engine refused every one of `machines`, tried in
    their order: the run goes where it always went). One per conversation: every turn derives the same name, whichever
    type it got, and Compute Engine takes a name once."""
    holder = warm_holder(session_id)
    name = instance_name("", machines[0], holder)
    vm = describe_vm(name)
    if _job_of(vm):
        vm = describe_vm(name) if _take_back(session_id) else vm
        if _job_of(vm):
            return "taken"
    renew_job_hold(holder, force=True)
    if vm is not None:
        if str(vm.get("status") or "") in LIVE and _room_for_a_run(vm):
            return "renewed"
        delete_vm(_ref(vm), why="it has stopped, or is too old for another run, and its conversation goes on")
        if not _gone(name):         # (asked on a thread of its own: its name is free once it is gone)
            return "none"
        renew_job_hold(holder, force=True)
    # (one that is there already was started by another turn of the conversation meanwhile)
    return {"started": "started", "there": "renewed"}.get(_start_ready(session_id, name, machines)[0], "none")


def _start_ready(session_id: str, name: str, machines: tuple[str, ...], *, job: str = "") -> tuple[str, str]:
    """A VM of the conversation with no run on it, of the first of `machines` Compute Engine does not refuse, `job`'s own when
    it is named: (what came of it: "started", "there" (its name is taken), "unknown" or "refused"; the machine asked for)."""
    image, account = _job_container()
    for machine in machines:
        try:
            _insert(name=name, holder=warm_holder(session_id), machine=machine, image=image, account=account, input_uri="",
                    output_uri="", engine="cfd", timeout=0, disk_gb=MIN_DISK_GB, warm=True, **({"job": job} if job else {}))
        except _NameTaken:
            return "there", machine
        except MachineRefused as exc:
            logger.warning("no %s VM for session %s: %s", machine, session_id, str(exc)[:300])
            continue
        except SubmissionIndeterminate as exc:      # (it may exist: never a second one beside it)
            logger.warning("whether a %s VM was started for session %s is not known: %s", machine, session_id,
                           str(exc)[:300])
            return "unknown", machine
        return "started", machine
    logger.warning("no VM is made ready for session %s: its run goes where it always went", session_id)
    return "refused", ""


def _room_for_a_run(vm: dict) -> bool:
    """Enough of its lifetime limit is left for a whole run (reusable's own bar)."""
    return _lifetime_left_s(vm, time.time()) >= machine_wall_s(0) + CONTAINER_MARGIN_S + 600


def _set_labels(vm: dict, labels: dict) -> bool:
    import requests as _rq

    from meshpipeline.adapters.mesh_execution.cloud_run_client import _access_token
    resp = _rq.post(f"https://compute.googleapis.com/compute/v1/{_ref(vm).instance_name}/setLabels",
                    json={"labels": {**(vm.get("labels") or {}), **labels},
                          "labelFingerprint": vm.get("labelFingerprint", "")},
                    headers={"Authorization": f"Bearer {_access_token()}"}, timeout=60)
    return 200 <= resp.status_code < 300


def _session_vms(session_id: str, *, taken: bool = False) -> list[dict]:
    """The conversation's VMs no job has, or (`taken`) the ones a job took."""
    label = job_label(warm_holder(session_id))
    return [v for v in list_vms() if (v.get("labels") or {}).get(WARM_LABEL) == label
            and bool((v.get("labels") or {}).get("job")) == taken]


def _job_over(job: str) -> bool:
    """The job of this label has ended (cancelled, failed or done). One that cannot be read has not."""
    from meshpipeline.persistence.repositories.native_submission_repository import job_live
    try:
        return job_live(job) is False
    except Exception as exc:  # noqa: BLE001 - not known: its VM is left with it
        logger.warning("whether job %s has ended could not be read (%s)", job, type(exc).__name__)
        return False


def _take_back(session_id: str, *, sleep=time.sleep) -> bool:
    """RUN-20: A JOB THAT ENDED WITHOUT GIVING THE CONVERSATION'S VM BACK (stopped by the user, fenced, its worker
    gone: only a run that finishes its own way does) has it taken from it, at the conversation's next turn or Proceed:
    its last run is told to stop, waited for up to STOP_WAIT_S, and the VM goes back (_give_back). A job still
    running keeps its VM. Whether one came back."""
    waited = 0
    while True:
        vm = next((v for v in _session_vms(session_id, taken=True) if str(v.get("status") or "") in LIVE), None)
        job = _job_of(vm)
        if vm is None or not _job_over(job):
            return False
        meta = _meta(vm)
        run = meta.get("mesh-run", "").partition("|")[0]
        try:
            if _last_run(vm)[0]:
                if _give_back(vm, sleep=sleep):
                    logger.warning("job %s ended with %s still its own: it goes back to its conversation (RUN-20)", job,
                                   vm.get("name"))
                    return True
            elif run and meta.get("mesh-stop") != run:
                _hand_over(vm, {"mesh-stop": run}, as_read=True)
        except SubmissionIndeterminate:
            logger.warning("mesh VM %s: whether it was told to stop is not known", vm.get("name"))
        if waited >= STOP_WAIT_S:
            return False
        sleep(STOP_LOOK_S)
        waited += STOP_LOOK_S


def lend_session_vm(session_id: str, *, input_uri: str, output_uri: str, engine: str, timeout: int,
                    gib: float) -> tuple[VmReference, str] | None:
    """RUN-20: A RUN OF NO JOB (the inside of a mesh just delivered) ON ITS CONVERSATION'S VM, while no job has it: (the VM
    with that run, its machine), or None when none is up and free with `gib` of memory to use. Its hold is not renewed: it
    ends itself when it would have. The next Proceed takes it, whatever runs on it (adopt_session_vm)."""
    from dataclasses import replace

    from meshpipeline.contracts.mesh_machine import held, usable_gib_of
    hold = _read_hold_or_none(warm_holder(session_id))
    if hold is None or time.time() - hold[0] > HOLD_UNBROKEN_S:
        return None                 # (it may be ending itself)
    for vm in _session_vms(session_id):
        machine = _machine_of(vm)
        if (str(vm.get("status") or "") in LIVE and _room_for_a_run(vm) and gib <= usable_gib_of(held(machine))
                and (_meta(vm).get("mesh-run") or _says_ready(vm)) and _last_run(vm)[0]
                and _hand_over(vm, run_metadata(image=_job_container()[0], input_uri=input_uri, output_uri=output_uri,
                                                engine=engine, timeout=timeout), as_read=True)):
            logger.warning("%s runs on the %s VM of its conversation (%s), until a job takes it", engine, machine,
                           vm.get("name"))
            return replace(_ref(vm), run=run_id(output_uri), lent=True), machine
    return None


#: a VM's metadata as if nothing had ever run on it
_NO_RUN = {"mesh-run": "", "mesh-stop": "", "input-uri": "", "output-uri": ""}


def _taken_back(name: str, *, sleep=None) -> bool:
    """The run of no job on a VM its job has just taken is told to stop and waited for, and the VM is as before it: the
    job's first run finds it ready. False when it did not stop in STOP_WAIT_S, or the VM is gone."""
    sleep, waited = sleep or time.sleep, 0
    vm = describe_vm(name)
    run = _meta(vm).get("mesh-run", "").partition("|")[0] if vm is not None else ""
    if vm is None or not run:
        return vm is not None
    if not _last_run(vm)[0]:
        _hand_over(vm, {"mesh-stop": run})
        while not _last_run(vm)[0]:
            if waited >= STOP_WAIT_S:
                return False
            sleep(STOP_LOOK_S)
            waited += STOP_LOOK_S
        logger.warning("the run of no job on %s has stopped for the job that took it (after about %d s)", name, waited)
    vm = describe_vm(name)
    return vm is not None and _hand_over(vm, _NO_RUN)


def adopt_session_vm(job_id: str, session_id: str) -> str:
    """RUN-20: THE JOB TAKES THE VM MADE READY FOR ITS CONVERSATION, before its first run: held by the job from now
    (its hold, its label), so it is used, renewed, released and swept as any job's VM. Its machine, or "" with none.
    A run of no job on it (lend_session_vm) is stopped at once.
    One that may be ending itself, or that would not be handed over, is deleted: never a second one beside the job's.
    One left with a job that has ended is taken back first (_take_back: Proceed right after a stop)."""
    out = ""
    _take_back(session_id)
    for vm in _session_vms(session_id):
        why = "its job needs one VM only"
        if not out and str(vm.get("status") or "") in LIVE:
            hold = _read_hold_or_none(warm_holder(session_id))
            if (hold is None or time.time() - hold[0] > HOLD_UNBROKEN_S) and _last_run(vm)[0]:
                why = "its conversation had been idle, and it may be ending itself"
            else:
                renew_job_hold(job_id, force=True)
                # (the VM reads the new hold at its next look; the old one stays good meanwhile, and is never deleted:
                # a VM between the two would read it as released)
                if _hand_over(vm, {"hold-lease": hold_url(job_id), "hold-stale": str(WARM_IDLE_S)}) \
                        and _set_labels(vm, {"job": job_label(job_id)}) and _taken_back(str(vm.get("name"))):
                    out = _machine_of(vm)
                    if _says_ready(vm):
                        _had[str(job_id)] = out
                    _given.add(str(job_id))
                    logger.warning("job %s takes the %s VM made ready for its conversation (%s, RUN-20)", job_id, out,
                                   vm.get("name"))
                    continue
                why = "it could not be handed to its job"
        delete_vm(_ref(vm), why=why)
    return out


def ask_for_job_vm(job_id: str, session_id: str, machines: tuple[str, ...]) -> str:
    """RUN-20: PROCEED FOUND NO VM OF ITS CONVERSATION (the user thought for longer than WARM_IDLE_S, or came back days later
    for a change): one is started for the job itself, as the upload or a turn would have started it, and goes the way of any
    VM a job took over. Its machine; "" when none can be had. The job has one VM and the conversation one: a job taken up
    again finds the VM it already has, one a turn starts in the same moment is taken over, and while another job of the
    conversation works on its VM there is none for this one."""
    label = job_label(job_id)
    mine = next((v for v in list_vms() if _job_of(v) == label and str(v.get("status") or "") in LIVE), None)
    if mine is not None:
        return _machine_of(mine)
    name = instance_name("", machines[0], warm_holder(session_id))
    vm = describe_vm(name)
    if _job_of(vm) and str((vm or {}).get("status") or "") in LIVE:
        return _machine_of(vm) if vm and _job_of(vm) == label else ""
    if vm is not None:
        if str(vm.get("status") or "") in LIVE and (took := adopt_session_vm(job_id, session_id)):
            return took
        delete_vm(_ref(vm), why="it has stopped, and its conversation's next run begins")
        if not _gone(name):
            return ""
    renew_job_hold(job_id, force=True)
    what, machine = _start_ready(session_id, name, machines, job=job_id)
    if what == "there":
        return adopt_session_vm(job_id, session_id)
    if what == "started":
        logger.warning("job %s found no VM of its conversation and has a %s starting (%s, RUN-20)", job_id, machine, name)
        if str(job_id) in _given:
            _replaced.add(str(job_id))
        _given.add(str(job_id))
    return machine          # (not known whether it started: nothing is said of it, and a build finds it if it did)


def _says_ready(vm: dict) -> bool:
    """The VM has said it is up with its image (its own instance id: a marker of an older VM of the name is not it)."""
    from meshpipeline.adapters.mesh_execution.gcs_exchange import download_exchange_bytes
    try:
        raw = download_exchange_bytes(READY_PREFIX + str(vm.get("name")), bucket=str(provcfg.GCP_MESH_BUCKET or ""))
    except Exception:  # noqa: BLE001 - not known: not ready
        return False
    return raw is not None and bool(vm.get("id")) and str(vm.get("id")) == raw.decode("utf-8", "replace").strip()


#: the machine type a job of this worker had up last: when it is gone, the job's next run asks for the same again (had)
_had: dict[str, str] = {}


#: the jobs of this worker that were given a machine, up or still starting, and those whose machine is gone with a new one asked
#: for in its place, until that is told (replaced)
_given: set[str] = set()
_replaced: set[str] = set()


def replaced(job_id: str) -> bool:
    """The machine this job was given is gone, and another is started in its place: said once a loss."""
    out = str(job_id) in _replaced
    _replaced.discard(str(job_id))
    return out


def had(job_id: str) -> str:
    """The machine type this job had up last, "" when none was."""
    return _had.get(str(job_id), "")


def ready_machine(job_id: str, *, sleep=time.sleep) -> str:
    """RUN-20: the machine of the VM this job took over, or of the one that took a lost one's place, when a run handed to it
    now starts at once; "" with none. One still booting is waited for (READY_WAIT_S), and then left for the job's next run;
    one that has stopped, or never came up (READY_WITHIN_S), is let go."""
    from meshpipeline.contracts.mesh_machine import READY_MACHINES
    label, waited = job_label(job_id), 0
    # (a run that goes on in another worker does not know what it had)
    its = (had(job_id),) if had(job_id) else READY_MACHINES
    while True:
        vm = next((v for v in list_vms() if (v.get("labels") or {}).get("job") == label
                   and ((v.get("labels") or {}).get(WARM_LABEL)
                        or (_meta(v).get("mesh-run") and _machine_of(v) in its))), None)
        if vm is None:
            return ""
        up = str(vm.get("status") or "") in LIVE
        if up and (_meta(vm).get("mesh-run") or _says_ready(vm)):
            _had[str(job_id)] = _machine_of(vm)
            return _machine_of(vm)
        age = _age_s(vm, time.time())
        if not up or age >= READY_WITHIN_S:
            delete_vm(_ref(vm), why="it was not ready when its job's run was")
            return ""
        if waited >= READY_WAIT_S:
            return ""
        sleep(5)
        waited += 5


def up_now(job_id: str) -> str:
    """The machine of the VM this job took over, when it is up with its image now; "" otherwise. Nothing is let go: a
    later build may still find it up."""
    label = job_label(job_id)
    vm = next((v for v in list_vms() if (v.get("labels") or {}).get("job") == label
               and str(v.get("status") or "") in LIVE), None)
    if vm is None or not (_meta(vm).get("mesh-run") or _says_ready(vm)):
        return ""
    _had[str(job_id)] = _machine_of(vm)
    return _machine_of(vm)


def _age_s(vm: dict, now: float) -> float:
    from datetime import datetime
    try:
        return now - datetime.fromisoformat(str(vm.get("creationTimestamp"))).timestamp()
    except ValueError:
        return float("inf")


def stop_run(ref: VmReference) -> bool:
    """RUN-20: the run on a conversation's VM is given up (cancelled, or the user took a mesh that was ready) and the VM is
    kept: it is told to stop that run. False when it is not such a VM or could not be told: the VM is then deleted.
    A VM that has gone back, or has another run by now (Proceed again right after a stop), is not touched: the run
    given up is over there."""
    vm = describe_vm(ref.instance_name.rsplit("/", 1)[-1])
    run = _meta(vm).get("mesh-run", "").partition("|")[0] if vm is not None else ""
    if vm is not None and (vm.get("labels") or {}).get(WARM_LABEL) and ref.run and run != ref.run:
        return True
    if vm is None or not run or not (vm.get("labels") or {}).get(WARM_LABEL):
        return False
    try:
        return _hand_over(vm, {"mesh-stop": run})
    except SubmissionIndeterminate:
        return False


def _job_of(vm: dict | None) -> str:
    """The label of the job that has this VM; "" when none has it, or it is gone."""
    return str(((vm or {}).get("labels") or {}).get("job") or "")


def _give_back(vm: dict, *, sleep=time.sleep) -> bool:
    """RUN-20: THE JOB HAS ENDED, AND ITS CONVERSATION GOES ON: the VM it took from it goes back, ready, and ends itself
    WARM_IDLE_S after the last turn. False (it is then deleted) when it is not one, still works, or has too little of its
    lifetime left for another run."""
    warm = str((vm.get("labels") or {}).get(WARM_LABEL) or "")
    meta = _meta(vm)
    if not warm or str(vm.get("status") or "") not in LIVE or not _room_for_a_run(vm):
        return False
    stopping = bool(meta.get("mesh-stop")) and meta["mesh-stop"] == meta.get("mesh-run", "").partition("|")[0]
    waited = 0
    while not _last_run(vm)[0]:
        if not stopping or waited >= STOP_WAIT_S:
            return False
        sleep(STOP_LOOK_S)
        waited += STOP_LOOK_S
    try:
        renew_job_hold(warm, force=True)
        free = {**_NO_RUN, "hold-lease": hold_url(warm), "hold-stale": str(WARM_IDLE_S)}
        if not _hand_over(vm, free, as_read=True):
            # (changed since it was read: once more while the same job has it - never over the job that took it since)
            again = describe_vm(str(vm.get("name")))
            if again is None or _job_of(again) != _job_of(vm) or not _hand_over(again, free, as_read=True):
                return False
            vm = again
        return _set_labels(vm, {"job": ""})
    except Exception as exc:  # noqa: BLE001 - then it is deleted, as any job's VM
        logger.warning("mesh VM %s did not go back to its conversation (%s)", vm.get("name"), type(exc).__name__)
        return False


def release_job_vms(holder: str, *, why: str = "its job has ended") -> int:
    """The job has ended (RUN-4): every VM held for it is deleted, but for the one its conversation lent it, which goes
    back (_give_back). Best effort, never raises; how many were deleted."""
    label = job_label(holder)
    _HELD.discard(holder)
    _had.pop(str(holder), None)
    _given.discard(str(holder))
    _replaced.discard(str(holder))
    mine = [vm for vm in list_vms() if (vm.get("labels") or {}).get("job") == label]
    back = [vm.get("name") for vm in mine if _give_back(vm)]
    if back:
        logger.warning("job %s has ended: %s goes back to its conversation (RUN-20)", holder, ", ".join(map(str, back)))
    else:       # (with one given back it is left to go stale: the VM may be reading it now, and gone means released)
        try:
            from meshpipeline.adapters.mesh_execution.gcs_exchange import storage_client
            storage_client().bucket(provcfg.GCP_MESH_BUCKET).blob(hold_object(holder)).delete()
        except Exception as exc:  # noqa: BLE001 - none to release, or not now: the VMs are deleted below anyway
            logger.info("the hold of job %s was not deleted (%s)", holder, type(exc).__name__)
    # (one its conversation has taken back meanwhile (_take_back) is no longer this job's to delete)
    return sum(1 for vm in mine if vm.get("name") not in back
               and (not (vm.get("labels") or {}).get(WARM_LABEL) or _job_of(describe_vm(str(vm.get("name")))) == label)
               and delete_vm(_ref(vm), why=why))


__all__ = ["CONTAINER_MARGIN_S", "HOLDS_PREFIX", "HOLD_LIFETIME_S", "LABEL", "SELF_DELETE_TRIES", "STARTUP_SCRIPT",
           "READY_PREFIX", "WARM_IDLE_S", "WARM_LABEL", "adopt_session_vm", "lend_session_vm", "ready_machine",
           "ready_url", "up_now",
           "stop_run", "warm_holder", "warm_session_vm", "VmReference", "delete_vm", "describe_vm", "find_vm", "instance_body", "instance_name", "job_label",
           "hold_object", "hold_since", "hold_url", "list_vms", "release_job_vms", "renew_job_hold", "reusable",
           "run_metadata", "run_value", "trigger_vm"]
