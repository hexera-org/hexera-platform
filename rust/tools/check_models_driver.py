#!/usr/bin/env python3
"""The Python side of rust/tools/check_models.sh: run the scenarios of one profile through the real Python
model layer (contracts/model_inference.py -> adapters/model_inference/router.py), against the fake provider.

Usage: check_models_driver.py <scenarios.json> <profile> <fake_port>   (scenario results, one JSON per line)
       check_models_driver.py --config <scenarios.json>                (the config checks, one JSON per line)

The process environment is the whole configuration: the repository's .env is never read (its loader is made
unimportable before meshpipeline is imported, so settings/env.py takes its ImportError path).

Determinism, through seams that change nothing in the code under test:
  - routing's jitter: `routing.random` is replaced by a seeded random.Random (routing calls random.uniform);
  - the openai SDK's retry jitter: `openai._base_client.random` by a seeded Random's .random;
  - every sleep the layer takes between attempts (routing's asyncio.sleep, the openai SDK's anyio.sleep) is
    recorded and returns at once, and advances a virtual clock that routing's budget reads (`routing.time`).
The Rust driver uses the same seeds through the same seams (rust/model-inference's Clock and PyRandom).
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


def run_profile(path: str, profile: str, port: int) -> None:
    from meshpipeline.adapters._shared import resilience
    from meshpipeline.adapters.model_capacity.local import LocalCapacityController
    from meshpipeline.adapters.model_inference import router, routing
    from meshpipeline.contracts import inference_telemetry as tel
    from meshpipeline.contracts import model_capacity
    from meshpipeline.contracts import model_inference as mi
    from meshpipeline.contracts.model_routing import ModelRoute, RetryPolicy, RouteTarget
    import openai._base_client as oai_base

    doc = json.load(open(path))
    mi.set_model_router(router)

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
        model_capacity.set_capacity_controller(
            {"local": LocalCapacityController, "refuse": Refusing, "raise": Broken}.get(cap, lambda: None)())
        sink = Sink()
        tel.set_inference_telemetry(sink)
        steps = []
        for step in sc["steps"]:
            if "pause" in step:
                await asyncio.sleep(step["pause"])
                steps.append({"pause": step["pause"]})
                continue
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
                    else:
                        value = await getattr(mi, step["call"])(**args)
                if isinstance(value, mi.ProposeReply):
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
            out["breakers"] = resilience.breaker_states()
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
    except Exception as exc:  # noqa: BLE001
        out = {"error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(out, sort_keys=True))


if __name__ == "__main__":
    if sys.argv[1] == "--config":
        run_config(sys.argv[2])
    elif sys.argv[1] == "--config-one":
        config_one()
    else:
        run_profile(sys.argv[1], sys.argv[2], int(sys.argv[3]))
