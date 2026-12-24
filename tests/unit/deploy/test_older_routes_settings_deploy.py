# Responsibility: Pin the wave-5 settings/deploy clean-out: one broker address, the provider keys a new environment is
#   seeded with, and a local consumer for the study queue.
# Guards: the deploy scripts state no CELERY_* copy of REDIS_URL (Celery reads those itself and they override the
#   app's broker), seed-secrets.sh copies the shipped routes' provider key, and the compose stack drains
#   `study_workers` (a study's turns otherwise sat in the queue forever on the local stack).
from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[3]
SCRIPTS = REPO / "deploy" / "gcp" / "scripts"
WORKER = REPO / "deploy" / "gcp" / "worker"


def test_no_deploy_script_states_a_second_broker_address():
    for path in (SCRIPTS / "create-api-service.sh", WORKER / "startup.sh"):
        text = path.read_text(encoding="utf-8")
        assert "CELERY_BROKER_URL=" not in text and "CELERY_RESULT_BACKEND=" not in text, path.name
    # a live API revision that still carries the old copies drops them on the next rollout, not refuses it
    api = (SCRIPTS / "create-api-service.sh").read_text(encoding="utf-8")
    assert "OPT_IN_DROPPABLE+=(CELERY_BROKER_URL CELERY_RESULT_BACKEND)" in api


def test_a_retired_snapshot_flag_on_a_live_api_is_dropped_not_refused():
    # prod-api carried MESH_PROGRESSIVE_SNAPSHOT_ENABLED after #620 removed it; v0.2.24's deploy refused to roll over it
    api = (SCRIPTS / "create-api-service.sh").read_text(encoding="utf-8")
    assert "OPT_IN_DROPPABLE+=(MESH_PROGRESSIVE_SNAPSHOT_ENABLED)" in api
    assert not re.search(r'"MESH_PROGRESSIVE_SNAPSHOT_ENABLED=', api)


def test_the_app_names_its_broker_from_redis_url_alone():
    from meshpipeline.adapters.pipeline_execution import celery_app as mod
    src = Path(mod.__file__).read_text(encoding="utf-8")
    assert "broker=provcfg.redis_connection_url()" in src and "backend=provcfg.redis_connection_url()" in src


def test_a_new_environment_is_seeded_with_the_shipped_routes_provider_key():
    text = (SCRIPTS / "seed-secrets.sh").read_text(encoding="utf-8")
    copies = re.findall(r'^copy_secret "\$\{(\w+)\}" (\w+) "[^"]*"( optional)?$', text, re.MULTILINE)
    by_key = {key: (container, bool(opt)) for container, key, opt in copies}
    assert by_key["OPENAI_API_KEY"] == ("OPENAI_SECRET", False)
    # still bound by default on the API and the fleet, so an empty container would stop them
    assert by_key["DEEPINFRA_API_KEY"] == ("DEEPINFRA_SECRET", False)
    # bound only once a slug names its container: reported when absent, never a reason to stop
    assert by_key["ANTHROPIC_API_KEY"] == ("ANTHROPIC_SECRET", True)


def test_the_compose_stack_drains_the_study_queue():
    from meshpipeline.adapters.pipeline_execution.celery_app import celery_app
    assert celery_app.conf.task_routes["worker.tasks.study_worker_turn"] == {"queue": "study_workers"}
    services = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    drains = {name for name, svc in services.items()
              if "study_workers" in " ".join(str(svc.get("command", "")).split())}
    assert drains == {"worker-study"}
    svc = services["worker-study"]
    command = " ".join(str(svc["command"]).split())
    assert re.search(r"--queues\s+(\S+)", command).group(1) == "study_workers"
    assert "--prefetch-multiplier 1" in command and "--hostname study@%h" in command
    assert svc["build"]["target"] == "pipeline"
    assert "GOOGLE_APPLICATION_CREDENTIALS" not in (svc.get("environment") or {})
    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    assert "docker compose build $(COMPOSE_QUIET) api worker worker-geometry worker-talk worker-study" in makefile
