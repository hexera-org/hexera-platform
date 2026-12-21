# Responsibility: Verify the worker fleet's settings object is written afresh from .env.example on every fleet deploy,
# never carries a name settings/inventory.REMOVED retires, and keeps the object it replaces beside it.
# Boundaries: drives create-worker-fleet.sh against a fake gcloud whose bucket is a local folder; what startup.sh does
# with the object on boot is tests/unit/deploy/test_worker_store_from_metadata.py's.
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from tests.unit.deploy.test_scaling_knob_ownership import _FAKE_CURL, _FAKE_GCLOUD, _FLEET_ENV

REPO = Path(__file__).parents[3]
SCRIPTS = REPO / "deploy" / "gcp" / "scripts"
TEMPLATE = (REPO / ".env.example").read_text(encoding="utf-8")

#: storage reads and writes go to a local folder standing for the bucket; everything else is the shared fake
_STORAGE = r"""#!/usr/bin/env bash
GS="${FAKE_GS:?}"
at(){ case "$1" in gs://*) printf '%s\n' "${GS}/${1#gs://}";; *) printf '%s\n' "$1";; esac; }
case "$1 $2 $3" in
  "storage objects describe") [ -f "$(at "$4")" ]; exit $? ;;
esac
case "$1 $2" in
  "storage cp") d="$(at "$4")"; mkdir -p "$(dirname "${d}")"; cp "$(at "$3")" "${d}"; exit $? ;;
  "storage cat") cat "$(at "$3")"; exit $? ;;
esac
exec "$(dirname "$0")/gcloud_base" "$@"
"""


@pytest.fixture
def deploy(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("gcloud_base", _FAKE_GCLOUD), ("gcloud", _STORAGE), ("curl", _FAKE_CURL)):
        (bin_dir / name).write_text(body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    gs = tmp_path / "gs"

    def _deploy(extra: dict | None = None):
        env_file = tmp_path / "generated.env"
        env_file.write_text("\n".join(f"{k}={v}" for k, v in {**_FLEET_ENV, **(extra or {})}.items()) + "\n",
                            encoding="utf-8")
        done = subprocess.run(
            ["bash", str(SCRIPTS / "create-worker-fleet.sh")], capture_output=True, text=True,
            env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_GCP_STATE": str(tmp_path / "state"),
                 "FAKE_GS": str(gs), "DEPLOY_ENV_FILE": str(env_file), "FAKE_MIG_RC": "1", "FAKE_AUTOSCALER": ""})
        assert done.returncode == 0, done.stderr[-3000:]
        return done.stdout + done.stderr

    return gs / "fake-bucket", _deploy


def _last(text: str, name: str) -> str | None:
    """The value docker's --env-file keeps: the last line for the name."""
    got = None
    for line in text.splitlines():
        if line.startswith(f"{name}="):
            got = line.split("=", 1)[1]
    return got


def test_a_stale_object_is_replaced_and_kept_beside_it(deploy):
    bucket, run = deploy
    bucket.mkdir(parents=True)
    stale = "ENV=dev\nFEA_AI=1\nCFD_WRAP_ENABLED=true\nPLANNER_CONCURRENCY_BUDGET=32\n"
    (bucket / "worker.env").write_text(stale, encoding="utf-8")
    said = run()
    written = (bucket / "worker.env").read_text(encoding="utf-8")
    # the retired switches are gone, and the template's current defaults are what the workers read
    assert _last(written, "FEA_AI") is None and _last(written, "CFD_WRAP_ENABLED") is None
    assert written.startswith(TEMPLATE)
    assert _last(written, "PLANNER_CONCURRENCY_BUDGET") == _last(TEMPLATE, "PLANNER_CONCURRENCY_BUDGET")
    # the object it replaced is kept, and the changed names (never values) are said
    assert (bucket / "worker.env.previous").read_text(encoding="utf-8") == stale
    assert "FEA_AI" in said and "worker.env.previous" in said
    assert "=1" not in said.split("names changed:", 1)[1].splitlines()[0]


def test_a_missing_object_is_written_from_the_template(deploy):
    bucket, run = deploy
    run()
    written = (bucket / "worker.env").read_text(encoding="utf-8")
    assert written.startswith(TEMPLATE) and not (bucket / "worker.env.previous").exists()


def test_the_environment_and_region_are_this_deploys(deploy):
    bucket, run = deploy
    run({"APP_ENV": "prod"})
    written = (bucket / "worker.env").read_text(encoding="utf-8")
    assert _last(written, "ENV") == "prod"
    assert _last(written, "GCP_REGION") == _FLEET_ENV["GCP_REGION"]


def test_the_template_carries_no_retired_name():
    # the deploy refuses to publish one; the generated template must never hand it one
    import sys

    sys.path.insert(0, str(REPO / "src"))
    from meshpipeline.settings.inventory import retired_reason

    names = {line.split("=", 1)[0].strip() for line in TEMPLATE.splitlines()
             if "=" in line and not line.lstrip().startswith("#")}
    assert not [n for n in names if retired_reason(n)]
