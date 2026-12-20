#!/usr/bin/env python3
"""The Python side of rust/tools/check_models.sh: run the scenarios of one profile through the real Python
model layer (contracts/model_inference.py -> adapters/model_inference/router.py), against the fake provider.

Usage: check_models_driver.py <scenarios.json> <profile> <fake_port>   (scenario results, one JSON per line)
       check_models_driver.py --clear-store                            (empty and remove MINIO_BUCKET's records)
       check_models_driver.py --config <scenarios.json>                (the config checks, one JSON per line)
       check_models_driver.py --config-one                             (the settings of this environment)
       check_models_driver.py --compare <python.jsonl> <rust.jsonl>    (one result line per scenario)
       check_models_driver.py --config-compare <scenarios.json> <rust check_driver binary>

The process environment is the whole configuration: the repository's .env is never read (its loader is made
unimportable before meshpipeline is imported, so settings/env.py takes its ImportError path).

Determinism, through seams that change nothing in the code under test:
  - routing's jitter: `routing.random` is replaced by a seeded random.Random (routing calls random.uniform);
  - the openai SDK's retry jitter: `openai._base_client.random` by a seeded Random's .random;
  - every sleep the layer takes between attempts (routing's asyncio.sleep, the openai SDK's anyio.sleep) is
    recorded and returns at once, and advances a virtual clock that routing's budget reads (`routing.time`).
The Rust driver uses the same seeds through the same seams (rust/model-inference's Clock and PyRandom).
  - the decision cache's wall clock: `decision_cache.time` reads DECISION_TIME (the Rust driver gives
    CachingModelRouter the same through its wall-clock seam).

A scenario with a "cache" mode runs through CachingModelRouter(router, model_of=_route_model), with the object store
of this environment (MINIO_BUCKET is a bucket of the check's own); a "seed" step reads the records the other side
listed from the file MODELCHECK_SEED names.
"""
from __future__ import annotations

import sys

sys.modules["dotenv"] = None  # type: ignore[assignment]  # never the repo's .env

import asyncio  # noqa: E402
import json  # noqa: E402
import random  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
import urllib.request  # noqa: E402

ROUTING_SEED = 1234
SDK_SEED = 5678
#: what time.time() reads in contracts/decision_cache.py (a decision's "at", a record's "stored_at")
DECISION_TIME = 1766232000.37
#: where the decision cache keeps its records (contracts/decision_cache.PREFIX, under it)
DECISION_PREFIX = "decision-cache/"


def ctl(port: int, path: str, body: object | None = None) -> dict:
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                 data=None if body is None else json.dumps(body).encode(),
                                 method="GET" if body is None else "POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


class VirtualClock:
    def __init__(self) -> None:
        self.offset = 0.0
        self.sleeps: list[list] = []

    def monotonic(self) -> float:
        return time.monotonic() + self.offset

    def sleeper(self, who: str):
        async def sleep(seconds, *_a, **_k):
            self.sleeps.append([who, float(seconds)])
            self.offset += max(0.0, float(seconds))
            await asyncio.sleep(0)
        return sleep


def result_dict(r) -> dict:
    return {
        "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in r.tool_calls],
        "assistant_text": r.assistant_text, "reasoning_text": r.reasoning_text,
        "reasoning_tokens": r.reasoning_tokens, "finish_reason": r.finish_reason,
        "input_tokens": r.input_tokens, "cached_input_tokens": r.cached_input_tokens,
        "output_tokens": r.output_tokens, "cache_write_tokens": r.cache_write_tokens,
        "cache_write_30m_tokens": r.cache_write_30m_tokens,
        "provider": {"attempts": r.provider.attempts, "provider": r.provider.provider, "model": r.provider.model},
        "failure_marker": r.failure_marker, "provider_replay": r.provider_replay,
    }


def _minio():
    import os
    from minio import Minio
    return Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"),
                 access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
                 secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False,
                 region=os.environ.get("MINIO_REGION", "us-east-1")), os.environ["MINIO_BUCKET"]


def store_keys() -> list[str]:
    from minio.error import S3Error
    client, bucket = _minio()
    try:
        return sorted(o.object_name for o in client.list_objects(bucket, prefix=DECISION_PREFIX, recursive=True))
    except S3Error as exc:
        if exc.code == "NoSuchBucket":
            return []
        raise


def store_dump() -> list[list[str]]:
    """Every record in the store: [object key, its bytes as text]."""
    client, bucket = _minio()
    out = []
    for key in store_keys():
        resp = client.get_object(bucket, key)
        try:
            out.append([key, resp.read().decode()])
        finally:
            resp.close()
            resp.release_conn()
    return out


def store_put(key: str, text: str) -> None:
    import io
    client, bucket = _minio()
    data = text.encode()
    client.put_object(bucket, key, io.BytesIO(data), len(data), content_type="application/json")


def store_clear(remove_bucket: bool = False) -> None:
    client, bucket = _minio()
    for key in store_keys():
        client.remove_object(bucket, key)
    if remove_bucket and client.bucket_exists(bucket):
        client.remove_bucket(bucket)


def seeded_records(seed_path: str, scenario: str, step: int) -> list[list[str]]:
    """The records the other side's driver listed after step `step` of `scenario`."""
    for line in open(seed_path):
        d = json.loads(line)
        if d["name"] == scenario:
            return d["steps"][step]["stored"]
    raise KeyError(f"no scenario {scenario} in {seed_path}")


def run_profile(path: str, profile: str, port: int) -> None:
    from meshpipeline.adapters._shared import resilience
    from meshpipeline.adapters.inference_telemetry.redis import RedisInferenceTelemetrySink
    from meshpipeline.adapters.model_capacity.local import LocalCapacityController
    from meshpipeline.adapters.model_capacity.redis import RedisCapacityController
    from meshpipeline.redis_keys import k
    from meshpipeline.adapters.model_inference import router, routing
    from meshpipeline.contracts import inference_telemetry as tel
    from meshpipeline.contracts import model_capacity
    from meshpipeline.contracts import model_inference as mi
    from meshpipeline.contracts.model_routing import ModelRoute, RetryPolicy, RouteTarget
    import openai._base_client as oai_base

    from meshpipeline.adapters.object_storage.factory import build_object_store
    from meshpipeline.contracts import decision_cache as dc
    from meshpipeline.contracts import object_storage
    from meshpipeline.runtime.composition import _route_model
    import os

    doc = json.load(open(path))
    mi.set_model_router(router)
    object_storage.set_object_store(build_object_store())
    dc.time = types.SimpleNamespace(time=lambda: DECISION_TIME)
    models: dict[str, str] = {}

    def model_of(step: str) -> str:
        return models.get(step) or _route_model(step)

    class Sink:
        def __init__(self) -> None:
            self.records: list[dict] = []

        def record(self, call) -> None:
            self.records.append(call.as_record())

    class Refusing:
        async def acquire(self, domain_key, limit, deadline_s):
            return None

        async def release(self, lease):
            return None

    class Broken:
        async def acquire(self, domain_key, limit, deadline_s):
            raise ConnectionError("admission store unreachable")

        async def release(self, lease):
            return None

    async def run_scenario(sc: dict) -> dict:
        clock = VirtualClock()
        routing.random = random.Random(ROUTING_SEED)
        routing.time = types.SimpleNamespace(monotonic=clock.monotonic)
        routing.asyncio = types.SimpleNamespace(wait_for=asyncio.wait_for, sleep=clock.sleeper("routing"),
                                                CancelledError=asyncio.CancelledError)
        oai_base.random = random.Random(SDK_SEED).random
        oai_base.anyio = types.SimpleNamespace(sleep=clock.sleeper("sdk"))
        if sc["fresh_breakers"]:
            resilience.reset_breakers()
        cap = sc["capacity"]
        controller = {"local": LocalCapacityController, "refuse": Refusing, "raise": Broken,
                      "redis": RedisCapacityController}.get(cap, lambda: None)()
        model_capacity.set_capacity_controller(controller)
        sink = Sink()
        redis_sink = RedisInferenceTelemetrySink() if cap == "redis" else None
        tel.set_inference_telemetry(redis_sink or sink)
        if redis_sink is not None:
            redis_sink._client().delete(k("inference:calls"), "job:redis-job:inference")
        cache = sc.get("cache")
        listed = bool(cache) and sc.get("store_listed", True)
        if cache:
            mi.set_model_router(dc.CachingModelRouter(router, model_of=model_of, mode=cache))
            if listed:
                store_clear()
        else:
            mi.set_model_router(router)
        steps = []
        for step in sc["steps"]:
            if "pause" in step:
                await asyncio.sleep(step["pause"])
                steps.append({"pause": step["pause"]})
                continue
            if "corrupt" in step:
                keys = store_keys()
                for key in keys:
                    store_put(key, step["corrupt"])
                steps.append({"corrupted": keys, "stored": store_dump()})
                continue
            if "seed" in step:
                records = seeded_records(os.environ["MODELCHECK_SEED"], step["seed"]["scenario"],
                                         step["seed"]["step"])
                for key, text in records:
                    store_put(key, text)
                steps.append({"seeded": records, "stored": store_dump()})
                continue
            models.clear()
            models.update(step.get("models") or {})
            ctl(port, "/_control/script", {"responses": step["answers"]})
            clock.sleeps.clear()
            sink.records.clear()
            reasoning: list[str] = []
            args = dict(step["args"])
            if step["reasoning_sink"]:
                args["on_reasoning"] = reasoning.append
            if "tools_schema" in args:
                args["tools"] = [mi.ToolSchema(**t) for t in args.pop("tools_schema")]
            out: dict
            try:
                with tel.scope(step["scope"]) if step["scope"] else _null():
                    if step["call"] == "route_stream":
                        spec = args.pop("route")
                        route = ModelRoute(
                            role=spec["role"], primary=RouteTarget(**spec["primary"]),
                            standby=RouteTarget(**spec["standby"]) if spec.get("standby") else None,
                            timeout_s=spec["timeout_s"],
                            retry=RetryPolicy(max_attempts=spec["max_attempts"],
                                              backoff_base_s=spec["backoff_base_s"],
                                              backoff_max_s=spec["backoff_max_s"]),
                            concurrency_budget=spec["concurrency_budget"],
                            queue_deadline_s=spec["queue_deadline_s"])
                        value = await router._run_glm_stream(
                            route, "Builder", args["messages"], args.get("tools"),
                            args.get("tool_choice", "auto"), args.get("job_id", ""), args.get("user_id", ""))
                    elif step["call"] == "recorded_answer":
                        value = dc.recorded_answer(**args)
                    else:
                        value = await getattr(mi, step["call"])(**args)
                if step["call"] == "recorded_answer":
                    out = {"recorded": None if value is None else result_dict(value)}
                elif isinstance(value, mi.ProposeReply):
                    out = {"propose": {"reply": result_dict(value.reply), "cost_usd": value.cost_usd,
                                       "provider": value.provider, "model": value.model}}
                else:
                    out = {"result": result_dict(value)}
            except Exception as exc:  # noqa: BLE001 - the class and text are what is compared
                out = {"raised": type(exc).__name__, "message": str(exc)}
                if isinstance(exc, routing.RouteExhausted):
                    out["route"] = {"category": exc.category.value, "phase": exc.phase.value,
                                    "attempts": exc.attempts, "provider": exc.provider, "model": exc.model}
            log = ctl(port, "/_control/log")
            out["requests"] = [{k: r[k] for k in ("method", "path", "headers", "body", "scripted")}
                               for r in log["requests"]]
            out["unused_answers"] = log["unused"]
            out["sleeps"] = list(clock.sleeps)
            out["reasoning_sink"] = reasoning
            out["telemetry"] = list(sink.records)
            if redis_sink is not None:
                # what the Redis sink kept (newest first), and the leases left in the domain's set
                out["telemetry"] = redis_sink.recent(100)
                out["redis_depth"] = await controller.depth("openai:default:gpt-5.6-luna")
            out["breakers"] = resilience.breaker_states()
            if cache:
                out["decisions"] = dc.decisions_for(step["args"].get("job_id", ""))
                if listed:
                    out["stored"] = store_dump()
            steps.append(out)
        return {"name": sc["name"], "steps": steps}

    async def main() -> None:
        for sc in doc["scenarios"]:
            if sc["profile"] != profile:
                continue
            print(json.dumps(await run_scenario(sc), sort_keys=True), flush=True)

    asyncio.run(main())


class _null:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def run_config(path: str) -> None:
    """One config check: the settings the model layer reads, imported the way a process imports them."""
    import os
    import subprocess

    doc = json.load(open(path))
    for env_over in doc["config_checks"]:
        env = {**os.environ, **env_over}
        p = subprocess.run([sys.executable, "-I", __file__, "--config-one"], env=env, capture_output=True,
                           text=True, timeout=120)
        line = p.stdout.strip().splitlines()[-1] if p.stdout.strip() else json.dumps({"stderr": p.stderr[-400:]})
        print(json.dumps({"env": env_over, "outcome": json.loads(line)}, sort_keys=True), flush=True)


def config_one() -> None:
    try:
        import meshpipeline.settings.providers  # noqa: F401
        from meshpipeline.adapters.model_inference import router  # noqa: F401
        from meshpipeline.adapters.model_inference import routes
        routes.all_routes()
        out = {"summary": routes.summary(), "missing": routes.missing_provider_credentials(),
               "providers": sorted(routes.enabled_llm_providers()), "unpriced": routes.unpriced_role_models(),
               "proposer_unpriced": routes.unpriced_proposer_models()}
        # the decision cache: its mode (refused at import) and the model each step is keyed by
        from meshpipeline.contracts import decision_cache
        from meshpipeline.runtime.composition import _route_model
        out["decision_cache"] = decision_cache.AI_DECISION_CACHE
        out["route_models"] = {step: _route_model(step) for step in (
            "builder", "planner", "intake", "repair_review", "reviewer", "shell_fixer", "chat", "summarizer")}
    except Exception as exc:  # noqa: BLE001
        out = {"error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(out, sort_keys=True))


#: per-call timing in a telemetry record: when it ran and how long it took, never the same twice
TIMING = ("started_at", "ended_at", "latency_s", "ttft_s", "queue_wait_s")


def _comparable(step: dict) -> dict:
    step = dict(step)
    step["telemetry"] = [{k: v for k, v in t.items() if k not in TIMING} for t in step.get("telemetry", [])]
    return step


def compare(py_path: str, rust_path: str) -> int:
    """One result line per scenario; the differing keys of a scenario that differs."""
    py = {d["name"]: d for d in map(json.loads, open(py_path))}
    rs = {d["name"]: d for d in map(json.loads, open(rust_path))}
    bad = 0
    for name in sorted(set(py) | set(rs)):
        if name not in py or name not in rs:
            bad += 1
            print(f"DIFF {name}: only in {'python' if name in py else 'rust'}")
            continue
        a = [_comparable(s) for s in py[name]["steps"]]
        b = [_comparable(s) for s in rs[name]["steps"]]
        calls = sum(1 for s in a if "pause" not in s)
        reqs = sum(len(s.get("requests", [])) for s in a)
        if a == b:
            print(f"same {name}: {calls} call(s), {reqs} provider request(s)")
            continue
        bad += 1
        print(f"DIFF {name}:")
        for i, (x, y) in enumerate(zip(a, b)):
            for key in sorted(set(x) | set(y)):
                if x.get(key) != y.get(key):
                    print(f"  step {i} {key}:\n    python: {json.dumps(x.get(key), sort_keys=True)[:2000]}"
                          f"\n    rust:   {json.dumps(y.get(key), sort_keys=True)[:2000]}")
        if len(a) != len(b):
            print(f"  steps: python {len(a)}, rust {len(b)}")
    return bad


def config_compare(path: str, rust_bin: str) -> int:
    """Each config check run as a fresh process on both sides, from the same environment."""
    import os
    import subprocess

    doc = json.load(open(path))
    bad = 0
    for over in [{}] + doc["config_checks"]:
        env = {**os.environ, **over}
        outs = []
        for cmd in ([sys.executable, "-I", __file__, "--config-one"], [rust_bin, "--config-one"]):
            p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
            last = p.stdout.strip().splitlines()[-1] if p.stdout.strip() else ""
            outs.append(json.loads(last) if last else {"no output": p.stderr[-400:]})
        tag = json.dumps(over, sort_keys=True)
        if outs[0] == outs[1]:
            o = outs[0]
            told = o.get("error") or (f"route summary equal, missing={o.get('missing')}, "
                                      f"unpriced={o.get('unpriced')}, proposer_unpriced={o.get('proposer_unpriced')}, "
                                      f"decision_cache={o.get('decision_cache')}, route_models={o.get('route_models')}")
            print(f"same config {tag}: {told[:600]}")
        else:
            bad += 1
            print(f"DIFF config {tag}:\n    python: {json.dumps(outs[0])[:1500]}\n    rust:   {json.dumps(outs[1])[:1500]}")
    return bad


if __name__ == "__main__":
    if sys.argv[1] == "--clear-store":
        store_clear(remove_bucket=True)
        sys.exit(0)
    if sys.argv[1] == "--config":
        run_config(sys.argv[2])
    elif sys.argv[1] == "--config-one":
        config_one()
    elif sys.argv[1] == "--compare":
        sys.exit(1 if compare(sys.argv[2], sys.argv[3]) else 0)
    elif sys.argv[1] == "--config-compare":
        sys.exit(1 if config_compare(sys.argv[2], sys.argv[3]) else 0)
    else:
        run_profile(sys.argv[1], sys.argv[2], int(sys.argv[3]))
