#!/usr/bin/env python3
"""The scenarios rust/tools/check_models.sh runs through both model layers (Python's and rust/model-inference).

Prints one JSON document: {"profiles": {name: {env...}}, "scenarios": [...], "config_checks": [...]}. Both drivers
read the same document, so a scenario exists once. A scenario names its profile (the environment the process
runs with), the capacity controller, whether the breakers start fresh, and a list of steps; a step is a role
call (the contract functions of contracts/model_inference.py) with its arguments and the answers the fake
provider gives it, or a real pause (circuit recovery). Made-up content only.
"""
from __future__ import annotations

import json

TOOL = {"type": "function", "function": {
    "name": "set_mesh", "description": "Set the mesh size.",
    "parameters": {"type": "object", "properties": {"size": {"type": "number"}, "unit": {"type": "string"}},
                   "required": ["size"], "additionalProperties": False}}}
TOOL_LOOSE = {"type": "function", "function": {
    "name": "look_up", "description": "Look a fact up.",
    "parameters": {"type": "object", "properties": {"query": {"type": "string", "minLength": 1}},
                   "required": ["query"]}}}
SCHEMA = {"name": "inspect_site", "description": "Inspect one repair site.",
          "parameters": {"type": "object", "properties": {"site": {"type": "integer"}}, "required": ["site"]}}
#: what the chat writer's callers pass (agents/intake/reply_writer: definitions, not ToolSchema objects)
SCHEMA_DEF = {"type": "function", "function": SCHEMA}

SYS = {"role": "system", "content": "You are a careful meshing assistant."}
USER = {"role": "user", "content": "Mesh the bracket at 2 mm."}
PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg=="

profiles = {
    # the shipped routes (every role on openai's Responses API), budgets shortened only where a scenario
    # needs a real timeout or a quick breaker
    "openai": {
        "INTAKE_MAX_ATTEMPTS": "2", "INTAKE_TIMEOUT": "1.0",
    },
    # every protocol: chat completions (deepinfra, streamed for the builder, not for intake), anthropic for the reviewer,
    # planner, summarizer and the chat writer
    "mixed": {
        "BUILDER_PROVIDER": "deepinfra", "BUILDER_MODEL": "zai-org/GLM-5.2",
        "INTAKE_PROVIDER": "deepinfra", "INTAKE_MODEL": "deepseek-ai/DeepSeek-V4-Flash", "INTAKE_MAX_ATTEMPTS": "2",
        "VISUAL_REVIEWER_PROVIDER": "anthropic", "VISUAL_REVIEWER_MODEL": "claude-opus-5-5",
        "PLANNER_PROVIDER": "anthropic", "PLANNER_MODEL": "claude-opus-5-5",
        "SEARCH_SUMMARIZER_PROVIDER": "anthropic", "SEARCH_SUMMARIZER_MODEL": "claude-opus-5-5",
        "SHELL_FIXER_PROVIDER": "deepinfra", "SHELL_FIXER_MODEL": "Qwen/Qwen3-VL-235B-A22B-Thinking",
        "CHAT_PROVIDER": "anthropic", "CHAT_MODEL": "claude-opus-5-5", "CHAT_MAX_TOKENS": "900",
        "MODEL_PRICE_OVERRIDES": "deepinfra:custom/Model=1.5,2.5,0.5",
        "MODEL_DOMAIN_BUDGETS": "anthropic:default:claude-opus-5-5=3",
    },
    # the decision cache (contracts/decision_cache.py) over the stack's object store, in a bucket of its own that the
    # check empties and removes; the shipped openai routes
    "decisions": {"MINIO_BUCKET": "modelcheck-decisions"},
    # the cross-reads: each side replays the records the OTHER side wrote in profile "decisions"
    "decisions_cross": {"MINIO_BUCKET": "modelcheck-decisions"},
    # an object store that cannot be reached: nothing is kept, every lookup fails, the model is asked
    "decisions_nostore": {"MINIO_BUCKET": "modelcheck-decisions", "MINIO_ENDPOINT": "127.0.0.1:1"},
    # anthropic with the server-side fallback off, thinking shown, no headroom
    "anthropic": {
        "BUILDER_PROVIDER": "anthropic", "BUILDER_MODEL": "claude-opus-5-5",
        "INTAKE_PROVIDER": "anthropic", "INTAKE_MODEL": "claude-opus-5-5",
        "ANTHROPIC_FALLBACKS": "off", "ANTHROPIC_THINKING_DISPLAY": "summarized",
        "ANTHROPIC_THINKING_HEADROOM_TOKENS": "0", "BUILDER_EFFORT": "max", "PLANNER_CACHE_TTL": "5m",
    },
}


# ---------------------------------------------------------------------------------- answers ---
def js(body, status=200, headers=None):
    out = {"status": status, "json": body}
    if headers:
        out["headers"] = headers
    return out


def oa_err(status, message, etype="server_error", code=None, headers=None):
    return js({"error": {"message": message, "type": etype, "param": None, "code": code}}, status, headers)


def an_err(status, etype, message, headers=None, error_code=None):
    err = {"type": etype, "message": message}
    if error_code:
        err["details"] = {"error_code": error_code}
    return js({"type": "error", "error": err, "request_id": "req_fake"}, status, headers)


def usage_r(inp=120, out=40, cached=0, writes=0, w30=0, reasoning=None):
    u = {"input_tokens": inp, "output_tokens": out, "total_tokens": inp + out,
         "input_tokens_details": {"cached_tokens": cached}}
    if writes:
        u["input_tokens_details"]["cache_write_tokens"] = writes
        u["input_tokens_details"]["cache_write_tokens_details"] = {"ttl_30m_tokens": w30}
    if reasoning is not None:
        u["output_tokens_details"] = {"reasoning_tokens": reasoning}
    return u


def response(output, usage=None, status="completed", incomplete=None):
    r = {"id": "resp_fake", "object": "response", "created_at": 1700000000, "model": "gpt-5.6-terra",
         "status": status, "output": output, "usage": usage or usage_r()}
    if incomplete:
        r["incomplete_details"] = {"reason": incomplete}
    return r


def r_text(text):
    return {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}]}


def r_call(name, args, call_id="call_1"):
    return {"type": "function_call", "id": "fc_1", "call_id": call_id, "name": name, "arguments": args,
            "status": "completed"}


def r_reason(text):
    return {"type": "reasoning", "id": "rs_1", "summary": [{"type": "summary_text", "text": text}]}


def r_stream(resp, deltas=(), terminal="response.completed"):
    ev = [{"event": "response.created", "data": {"type": "response.created", "sequence_number": 0,
                                                 "response": {**resp, "status": "in_progress", "output": []}}}]
    for i, d in enumerate(deltas):
        ev.append({"event": "response.reasoning_summary_text.delta",
                   "data": {"type": "response.reasoning_summary_text.delta", "delta": d, "item_id": "rs_1",
                            "output_index": 0, "summary_index": 0, "sequence_number": i + 1}})
    if terminal:
        ev.append({"event": terminal, "data": {"type": terminal, "response": resp, "sequence_number": 99}})
    return {"status": 200, "sse": ev}


def chat(content=None, tool_calls=None, finish="stop", usage=None, reasoning=None):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    if reasoning is not None:
        msg["reasoning_content"] = reasoning
    body = {"id": "chatcmpl-fake", "object": "chat.completion", "created": 1700000000, "model": "fake",
            "choices": [{"index": 0, "message": msg, "finish_reason": finish}]}
    if usage is not False:
        body["usage"] = usage or {"prompt_tokens": 90, "completion_tokens": 12, "total_tokens": 102}
    return js(body)


def c_chunk(delta, finish=None, usage=None, choices=True):
    body = {"id": "chatcmpl-fake", "object": "chat.completion.chunk", "created": 1700000000, "model": "fake",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}] if choices else []}
    if usage is not None:
        body["usage"] = usage
    return {"data": body}


def c_stream(chunks):
    return {"status": 200, "sse": [*chunks, {"data": "[DONE]"}]}


def a_events(blocks, stop="end_turn", usage=None, delta_usage=None, model="claude-opus-5-5", stop_details=None):
    """An Anthropic stream: blocks are (start_block, [deltas])."""
    ev = [{"event": "message_start", "data": {"type": "message_start", "message": {
        "id": "msg_fake", "type": "message", "role": "assistant", "model": model, "content": [],
        "stop_reason": None, "stop_sequence": None,
        "usage": usage or {"input_tokens": 50, "output_tokens": 1, "cache_read_input_tokens": 0,
                           "cache_creation_input_tokens": 0}}}},
          {"event": "ping", "data": {"type": "ping"}}]
    for i, (start, deltas) in enumerate(blocks):
        ev.append({"event": "content_block_start", "data": {"type": "content_block_start", "index": i,
                                                            "content_block": start}})
        for d in deltas:
            ev.append({"event": "content_block_delta", "data": {"type": "content_block_delta", "index": i,
                                                                "delta": d}})
        ev.append({"event": "content_block_stop", "data": {"type": "content_block_stop", "index": i}})
    md = {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
          "usage": delta_usage or {"output_tokens": 30}}
    if stop_details is not None:
        md["delta"]["stop_details"] = stop_details
    ev.append({"event": "message_delta", "data": md})
    ev.append({"event": "message_stop", "data": {"type": "message_stop"}})
    return {"status": 200, "sse": ev}


def a_text(text, chunks=2):
    step = max(1, len(text) // chunks)
    parts = [text[i:i + step] for i in range(0, len(text), step)]
    return ({"type": "text", "text": "", "citations": None}, [{"type": "text_delta", "text": p} for p in parts])


def a_thinking(text, sig="c2lnbmF0dXJl"):
    return ({"type": "thinking", "thinking": "", "signature": ""},
            [{"type": "thinking_delta", "thinking": text[:5]}, {"type": "thinking_delta", "thinking": text[5:]},
             {"type": "signature_delta", "signature": sig}])


def a_tool(name, json_parts, tid="toolu_01"):
    return ({"type": "tool_use", "id": tid, "name": name, "input": {}},
            [{"type": "input_json_delta", "partial_json": p} for p in json_parts])


# -------------------------------------------------------------------------------- scenarios ---
scenarios: list[dict] = []


def scenario(name, profile, steps, *, capacity="local", fresh=True, cache=None, store_listed=True):
    sc = {"name": name, "profile": profile, "capacity": capacity, "fresh_breakers": fresh, "steps": steps}
    if cache is not None:
        # the role calls go through CachingModelRouter(router, model_of=_route_model) in this mode; each step also
        # reports the records in the store (key and bytes; emptied when the scenario starts) and the job's decisions
        # (decisions_for). An unreachable store is neither emptied nor listed.
        sc["cache"] = cache
        sc["store_listed"] = store_listed
    scenarios.append(sc)


def call(fn, args, answers, *, sink=False, scope="", models=None):
    out = {"call": fn, "args": args, "answers": answers, "reasoning_sink": sink, "scope": scope}
    if models:
        out["models"] = models  # model_of answers these for these steps (a model change is a new key)
    return out


CONV = [SYS, USER]
TOOLS = [TOOL]

# ---- openai (Responses) ----
done = response([r_reason("Pick 2 mm."), r_text("Setting it."), r_call("set_mesh", '{"size": 2}')],
                usage_r(300, 60, cached=100, reasoning=25))
scenario("openai_builder_stream_tools", "openai", [
    call("call_builder_model", {"messages": CONV, "tools": TOOLS, "job_id": "job-0001-abcd", "user_id": "u1"},
         [r_stream(done, ["Thinking ", "about size."])], sink=True)])
scenario("openai_builder_forced_tool", "openai", [
    call("call_builder_model", {"messages": CONV, "tools": TOOLS, "parallel_tool_calls": False,
                                "tool_choice": {"type": "function", "function": {"name": "set_mesh"}}},
         [r_stream(response([r_call("set_mesh", '{"size": 2, "unit": "mm"}')]))])])
scenario("openai_builder_incomplete", "openai", [
    call("call_builder_model", {"messages": CONV, "tools": TOOLS},
         [r_stream(response([r_reason("long")], status="incomplete", incomplete="max_output_tokens"),
                   terminal="response.incomplete")])])
scenario("openai_builder_429_retry_after_then_ok", "openai", [
    call("call_builder_model", {"messages": CONV, "tools": TOOLS},
         [oa_err(429, "Rate limit reached", "requests", headers={"retry-after": "2"}),
          oa_err(429, "Rate limit reached", "requests", headers={"retry-after-ms": "1500"}),
          r_stream(response([r_text("ok")]))])])
scenario("openai_intake_429_exhausted", "openai", [
    call("call_intake_model", {"messages": CONV, "job_id": "j2"},
         [oa_err(429, "Rate limit reached", "requests")] * 3
         + [oa_err(429, "Rate limit reached", "requests", headers={"retry-after": "7"})] * 3)])
scenario("openai_intake_500_then_ok", "openai", [
    call("call_intake_model", {"messages": CONV, "name": "RepairInvestigator"},
         [oa_err(500, "The server had an error"), js(response([r_text("Hello there.")]))])])
scenario("openai_intake_timeout_then_ok", "openai", [
    call("call_intake_model", {"messages": CONV},
         [{"sleep": 2.0, **js(response([r_text("late")]))}, js(response([r_text("on time")]))])])
scenario("openai_intake_malformed_body", "openai", [
    call("call_intake_model", {"messages": CONV}, [{"status": 200, "raw": "{not json"}])])
scenario("openai_intake_empty_output", "openai", [
    call("call_intake_model", {"messages": CONV}, [js(response([])), js(response([]))])])
scenario("openai_intake_max_tokens", "openai", [
    call("call_intake_model", {"messages": CONV, "max_tokens": 5000, "name": "BriefReader"},
         [js(response([r_text("brief")], usage_r(10, 5)))])])
scenario("openai_summarizer_quota", "openai", [
    call("call_summarizer_model", {"messages": CONV, "job_id": "j3"},
         [oa_err(429, "You exceeded your current quota", "insufficient_quota", code="insufficient_quota")] * 3)])
scenario("openai_summarizer_bad_request", "openai", [
    call("call_summarizer_model", {"messages": CONV},
         [oa_err(400, "Invalid 'input': sk-abcdefghijklmnop1234 is not allowed", "invalid_request_error")])])
scenario("openai_summarizer_deadline", "openai", [
    call("call_summarizer_model", {"messages": CONV},
         [oa_err(429, "slow down", "requests", headers={"retry-after": "30"})] * 3)])
scenario("openai_stream_failed", "openai", [
    call("call_reviewer_with_tools", {"messages": CONV, "tools": TOOLS},
         [{"status": 200, "sse": [
             {"event": "response.created", "data": {"type": "response.created", "sequence_number": 0,
                                                    "response": response([], status="in_progress")}},
             {"event": "response.failed", "data": {"type": "response.failed", "sequence_number": 1,
                                                   "response": {**response([], status="failed"),
                                                                "error": {"code": "server_error",
                                                                          "message": "boom"}}}}]}] * 3)])
scenario("openai_stream_no_terminal", "openai", [
    call("call_shell_fixer", {"messages": CONV, "tools": TOOLS},
         [r_stream(response([]), ["a"], terminal=None)] * 2)])
scenario("openai_stream_error_event", "openai", [
    call("call_planner_model", {"messages": CONV, "tools": TOOLS, "effort": "low"},
         [{"status": 200, "sse": [{"data": {"error": {"message": "upstream broke", "type": "server_error"}}}]},
          r_stream(response([r_text("planned")]))])])
scenario("openai_breaker_opens_then_recovers", "openai", [
    call("call_summarizer_model", {"messages": CONV}, [oa_err(503, "unavailable")] * 6),
    call("call_summarizer_model", {"messages": CONV}, [oa_err(503, "unavailable")] * 6),
    call("call_summarizer_model", {"messages": CONV}, []),
    call("call_summarizer_model", {"messages": CONV}, []),
    {"pause": 1.2},
    call("call_summarizer_model", {"messages": CONV}, [js(response([r_text("back")]))]),
])
scenario("openai_capacity_refused", "openai",
         [call("call_intake_model", {"messages": CONV}, [])], capacity="refuse")
scenario("openai_summarizer_queue_deadline", "openai",
         [call("call_summarizer_model", {"messages": CONV}, [])], capacity="refuse")
scenario("openai_intake_500_should_not_retry", "openai", [
    call("call_intake_model", {"messages": CONV},
         [oa_err(500, "do not retry", headers={"x-should-retry": "false"}),
          oa_err(500, "still failing", headers={"x-should-retry": "false"})])])
scenario("openai_redis_capacity_and_telemetry", "openai", [
    call("call_intake_model", {"messages": CONV, "job_id": "redis-job", "name": "RepairReview"},
         [js(response([r_text("stored")]))]),
    call("call_intake_model", {"messages": CONV, "job_id": "redis-job"},
         [oa_err(400, "bad", "invalid_request_error")]),
], capacity="redis")
scenario("openai_capacity_broken", "openai",
         [call("call_builder_model", {"messages": CONV, "tools": TOOLS}, [])], capacity="raise")
scenario("openai_capacity_missing", "openai",
         [call("call_summarizer_model", {"messages": CONV}, [])], capacity="none")
scenario("openai_propose_priced", "openai", [
    call("call_repair_v4_propose", {"messages": [SYS, {"role": "user", "content": [
        {"type": "text", "text": "Fix this."}, {"type": "image_url", "image_url": {"url": PNG, "detail": "high"}}]}],
        "tools": TOOLS, "route": "openai:gpt-6-astra", "job_id": "job-propose-1", "cache_key": "crs-v5",
        "max_output_tokens": 1000, "tool_choice": "required"},
         [js(response([r_call("set_mesh", '{"size": 1}')], usage_r(2000, 300, cached=500, writes=800, w30=600)))])])
scenario("openai_propose_unpriced", "openai", [
    call("call_repair_v4_propose", {"messages": CONV, "tools": TOOLS, "route": "openai:gpt-7-unknown"}, [])])
scenario("openai_propose_bad_route", "openai", [
    call("call_repair_v4_propose", {"messages": CONV, "tools": TOOLS, "route": "gpt-6-astra"}, [])])
scenario("openai_propose_exhausted", "openai", [
    call("call_repair_v4_propose", {"messages": CONV, "tools": TOOLS, "route": "openai:gpt-5.6-terra"},
         [oa_err(500, "err")] * 6)])
scenario("openai_chat_with_tools", "openai", [
    call("call_chat_model", {"messages": CONV, "tools": [SCHEMA_DEF], "user_id": "u9"},
         [js(response([r_text("A reply.")]))], scope="tournament:writer")])
scenario("openai_repair_review_tools", "openai", [
    call("call_repair_review_model", {"messages": CONV, "tools_schema": [SCHEMA], "user_id": "u5",
                                      "job_id": "j5"},
         [js(response([r_call("inspect_site", '{"site": 3}', "call_9")]))])])
scenario("openai_repair_review_plain", "openai", [
    call("call_repair_review_model", {"messages": CONV + [
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_9", "type": "function", "function": {"name": "inspect_site", "arguments": '{"site": 3}'}}]},
        {"role": "tool", "tool_call_id": "call_9", "name": "inspect_site", "content": '{"ok": true}'}]},
         [js(response([r_text("Looks fine.")]))])])
scenario("openai_reviewer_images", "openai", [
    call("call_reviewer_with_tools", {"messages": [SYS, {"role": "user", "content": [
        {"type": "text", "text": "Judge this view."},
        {"type": "image_url", "image_url": {"url": PNG, "detail": "low"}},
        {"type": "image_url", "image_url": {"url": "https://example.com/v.png"}}]}], "tools": TOOLS},
         [r_stream(response([r_text("PASS")]))])])

# ---- mixed: chat completions + anthropic ----
scenario("mixed_builder_chat_stream", "mixed", [
    call("call_builder_model", {"messages": CONV, "tools": TOOLS, "job_id": "job-chat-1"}, [c_stream([
        c_chunk({"role": "assistant", "content": ""}),
        c_chunk({"reasoning_content": "Consider "}),
        c_chunk({"reasoning_content": "2 mm."}),
        c_chunk({"content": "Setting."}),
        c_chunk({"tool_calls": [{"index": 0, "id": "call_a", "type": "function",
                                 "function": {"name": "set_mesh", "arguments": "{\"si"}}]}),
        c_chunk({"tool_calls": [{"index": 0, "function": {"arguments": "ze\": 2}"}}]}),
        c_chunk({"tool_calls": [{"index": 1, "function": {"name": "set_mesh", "arguments": "{}"}}]}),
        c_chunk({}, finish="tool_calls"),
        c_chunk({}, usage={"prompt_tokens": 400, "completion_tokens": 50, "total_tokens": 450,
                           "prompt_tokens_details": {"cached_tokens": 128},
                           "completion_tokens_details": {"reasoning_tokens": 20}}, choices=False)])], sink=True)])
scenario("mixed_builder_402", "mixed", [
    call("call_builder_model", {"messages": CONV, "tools": TOOLS},
         [js({"detail": "You need positive balance to do inference"}, 402)])])
scenario("mixed_builder_503_exhausted", "mixed", [
    call("call_builder_model", {"messages": CONV, "tools": TOOLS}, [oa_err(503, "overloaded")] * 9)])
scenario("mixed_shell_fixer_stream_text", "mixed", [
    call("call_shell_fixer", {"messages": CONV, "tools": TOOLS, "job_id": "j7"}, [c_stream([
        c_chunk({"role": "assistant", "content": "No change "}), c_chunk({"content": "needed."}),
        c_chunk({}, finish="stop")])])])
# the cache-hit count under the name DeepSeek's own API used is no longer read
scenario("mixed_intake_cache_hit_name", "mixed", [
    call("call_intake_model", {"messages": CONV, "tools": TOOLS}, [
        chat("Hi.", usage={"prompt_tokens": 70, "completion_tokens": 4, "total_tokens": 74,
                           "prompt_cache_hit_tokens": 64}, reasoning="")])])
scenario("mixed_intake_no_choices", "mixed", [
    call("call_intake_model", {"messages": CONV}, [
        js({"id": "x", "object": "chat.completion", "created": 1, "model": "m", "choices": []}),
        chat(None, tool_calls=[{"id": "c1", "type": "function",
                                "function": {"name": "set_mesh", "arguments": "{\"size\": 3}"}}],
             finish="tool_calls", usage=False)])])
scenario("mixed_reviewer_anthropic", "mixed", [
    call("call_reviewer_with_tools", {"messages": [SYS, {"role": "user", "content": [
        {"type": "text", "text": "Judge."}, {"type": "image_url", "image_url": {"url": PNG, "detail": "high"}},
        {"type": "image_url", "image_url": {"url": "https://example.com/v.jpg"}}]}],
        "tools": [TOOL, TOOL_LOOSE], "job_id": "job-rev-9", "parallel_tool_calls": False},
         [a_events([a_thinking("I should check the size."), a_text("Checking the view."),
                    a_tool("set_mesh", ['{"size":', ' 2.5, "unit": "mm"}'])], stop="tool_use",
                   usage={"input_tokens": 100, "output_tokens": 1, "cache_read_input_tokens": 2000,
                          "cache_creation_input_tokens": 300, "cache_creation": {"ephemeral_5m_input_tokens": 200,
                                                                                 "ephemeral_1h_input_tokens": 100}},
                   delta_usage={"output_tokens": 77})], sink=True)])
scenario("mixed_reviewer_529_then_ok", "mixed", [
    call("call_reviewer_with_tools", {"messages": CONV, "tools": TOOLS},
         [an_err(529, "overloaded_error", "Overloaded"), a_events([a_text("PASS")])])])
scenario("mixed_reviewer_429_retry_after", "mixed", [
    call("call_reviewer_with_tools", {"messages": CONV, "tools": TOOLS},
         [an_err(429, "rate_limit_error", "Too many", headers={"retry-after": "20"}), a_events([a_text("ok")])])])
scenario("mixed_reviewer_spend_limit", "mixed", [
    call("call_reviewer_with_tools", {"messages": CONV, "tools": TOOLS},
         [an_err(429, "rate_limit_error", "Spend limit reached", error_code="enforced_spend_limit_reached")])])
scenario("mixed_reviewer_refusal", "mixed", [
    call("call_reviewer_with_tools", {"messages": CONV, "tools": TOOLS},
         [a_events([a_text("I can't")], stop="refusal", stop_details={"type": "refusal", "category": "cyber"})])])
scenario("mixed_reviewer_bad_tool_json", "mixed", [
    call("call_reviewer_with_tools", {"messages": CONV, "tools": TOOLS},
         [a_events([a_tool("set_mesh", ['{"size": x}'])], stop="tool_use"),
          a_events([a_tool("set_mesh", ['{"unit": "mm"}'], "toolu_02")], stop="tool_use")])])
scenario("mixed_reviewer_truncated_tool", "mixed", [
    call("call_reviewer_with_tools", {"messages": CONV, "tools": TOOLS},
         [a_events([a_text("Partial"), a_tool("set_mesh", ['{"size": 2, "unit": "m'])], stop="max_tokens")])])
scenario("mixed_reviewer_connection_drop", "mixed", [
    call("call_reviewer_with_tools", {"messages": CONV, "tools": TOOLS},
         [{"close": True}, a_events([a_text("after drop")])])])
scenario("mixed_reviewer_400_credit", "mixed", [
    call("call_reviewer_with_tools", {"messages": CONV, "tools": TOOLS},
         [an_err(400, "invalid_request_error", "Your credit balance is too low to access the API.")])])
scenario("mixed_summarizer_error_event_then_ok", "mixed", [
    call("call_summarizer_model", {"messages": CONV, "job_id": "j-sum"},
         [{"status": 200, "sse": [{"event": "message_start", "data": {"type": "message_start", "message": {
             "id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": [],
             "stop_reason": None, "usage": {"input_tokens": 5, "output_tokens": 0}}}},
             {"event": "error", "data": {"type": "error", "error": {"type": "overloaded_error",
                                                                    "message": "Overloaded"}}}]},
          a_events([a_text("Summary: fine.")])])])
scenario("mixed_summarizer_400", "mixed", [
    call("call_summarizer_model", {"messages": CONV},
         [an_err(400, "invalid_request_error", "messages: at least one message is required")])])
scenario("mixed_summarizer_empty", "mixed", [
    call("call_summarizer_model", {"messages": CONV},
         [a_events([], stop="end_turn")] * 2)])
scenario("mixed_planner_marks_and_replay", "mixed", [
    call("call_planner_model", {"messages": [
        SYS, USER, {"role": "system", "content": "", "effort_mark": "low"},
        {"role": "assistant", "content": "Done.", "provider_replay": {
            "protocol": "anthropic", "model": "claude-opus-5-5", "steer": "Continue.",
            "content": [{"type": "thinking", "thinking": "t", "signature": "s1"},
                        {"type": "text", "text": "Done."}]}},
        {"role": "user", "content": "Now plan the layers."},
        {"role": "system", "content": "", "effort_mark": "high"},
        {"role": "system", "content": "Mid-conversation note."},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "toolu_x", "type": "function", "function": {"name": "set_mesh", "arguments": "{\"size\": 1}"}}]},
        {"role": "tool", "tool_call_id": "toolu_x", "name": "set_mesh", "content": [
            {"type": "text", "text": "ok"}, {"type": "image_url", "image_url": {"url": PNG}}]},
        {"role": "tool", "tool_call_id": "toolu_y", "content": None},
        {"role": "assistant", "content": "Thinking aloud."}],
        "tools": [TOOL, TOOL_LOOSE], "tool_choice": "required", "effort": "medium", "job_id": "planjob"},
         [a_events([a_tool("look_up", ['{"query": "layers"}'])], stop="tool_use")], sink=True)])
scenario("mixed_planner_forced_not_called", "mixed", [
    call("call_planner_model", {"messages": CONV, "tools": TOOLS,
                                "tool_choice": {"type": "function", "function": {"name": "set_mesh"}}},
         [a_events([a_text("I would rather talk.")])] * 3)])
scenario("mixed_planner_thinking_only_max_tokens", "mixed", [
    call("call_planner_model", {"messages": CONV, "tools": TOOLS, "tool_choice": "none"},
         [a_events([a_thinking("deep thought ...")], stop="max_tokens")])])
scenario("mixed_planner_fallback_blocks", "mixed", [
    call("call_planner_model", {"messages": CONV, "tools": TOOLS},
         [a_events([a_thinking("declined thought"), a_tool("set_mesh", ['{"size": 9}'], "toolu_old"),
                    ({"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-sonnet-5-5"}}, []),
                    a_text("Served by the fallback.")],
                   delta_usage={"output_tokens": 40, "iterations": [
                       {"type": "message", "input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 3,
                        "cache_creation_input_tokens": 4},
                       {"type": "fallback_message", "input_tokens": 12, "output_tokens": 35,
                        "cache_creation_input_tokens": 6, "cache_creation": {"ephemeral_5m_input_tokens": 2}}]})])])
scenario("mixed_chat_writer_anthropic", "mixed", [
    call("call_chat_model", {"messages": CONV, "tools": [SCHEMA_DEF], "name": "ChatReply", "job_id": "c1"},
         [a_events([a_text("Your mesh is ready.")])])])
scenario("mixed_summarizer_budget_override", "mixed",
         [call("call_summarizer_model", {"messages": CONV}, [])], capacity="refuse")
scenario("mixed_repair_review_no_tools", "mixed", [
    call("call_repair_review_model", {"messages": CONV, "name": "RepairPackageReview"},
         [chat("Approved.")])])
scenario("mixed_propose_custom_price", "mixed", [
    call("call_repair_v4_propose", {"messages": CONV, "tools": TOOLS, "route": "deepinfra:custom/Model",
                                    "max_output_tokens": 99999},
         [chat(None, tool_calls=[{"id": "c1", "type": "function",
                                  "function": {"name": "set_mesh", "arguments": "{\"size\": 4}"}}],
               finish="tool_calls", usage={"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100,
                                           "prompt_tokens_details": {"cached_tokens": 200}})])])

# a route with a standby (no shipped role declares a standby circuit group, so it is built directly)
STANDBY_ROUTE = {"role": "builder", "primary": {"provider": "deepinfra", "model": "zai-org/GLM-5.2",
                                                "circuit_group": "sb-primary"},
                 "standby": {"provider": "anthropic", "model": "claude-opus-5-5", "circuit_group": "sb-standby"},
                 "timeout_s": 30.0, "max_attempts": 1, "backoff_base_s": 1.0, "backoff_max_s": 4.0,
                 "concurrency_budget": 2, "queue_deadline_s": 5.0}
scenario("mixed_standby_failover", "mixed", [
    call("route_stream", {"route": STANDBY_ROUTE, "messages": CONV, "tools": TOOLS, "job_id": "fo-1"},
         [oa_err(500, "primary down")] * 3 + [a_events([a_text("standby answered")])])])
scenario("mixed_standby_after_open_circuit", "mixed", [
    call("route_stream", {"route": STANDBY_ROUTE, "messages": CONV, "tools": TOOLS},
         [oa_err(500, "down")] * 3 + [an_err(500, "api_error", "also down")]),
    call("route_stream", {"route": STANDBY_ROUTE, "messages": CONV, "tools": TOOLS},
         [oa_err(500, "down")] * 3 + [a_events([a_text("standby ok")])]),
    call("route_stream", {"route": STANDBY_ROUTE, "messages": CONV, "tools": TOOLS},
         [a_events([a_text("standby while primary is open")])]),
])
scenario("mixed_standby_not_on_defect", "mixed", [
    call("route_stream", {"route": STANDBY_ROUTE, "messages": CONV, "tools": TOOLS},
         [oa_err(401, "bad key", "invalid_api_key")])])

# ---- anthropic everywhere, fallback off ----
scenario("anthropic_builder_stream", "anthropic", [
    call("call_builder_model", {"messages": CONV + [{"role": "assistant", "content": "Previous answer."}],
                                "tools": TOOLS, "job_id": "abcdefghijk"},
         [a_events([a_thinking("summarized thinking"), a_text("Here.")])], sink=True)])
scenario("anthropic_intake_effort_low", "anthropic", [
    call("call_intake_model", {"messages": [{"role": "user", "content": [
        {"type": "text", "text": ""}, "plain string part", {"type": "image_url", "image_url": {"url": "data:image/jpg;base64,AAAA"}}]}]},
         [a_events([a_text("Seen.")])])])
scenario("anthropic_intake_bad_image", "anthropic", [
    call("call_intake_model", {"messages": [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/tiff;base64,AAAA"}}]}]}, [])])
scenario("anthropic_pause_turn", "anthropic", [
    call("call_intake_model", {"messages": CONV}, [a_events([a_text("x")], stop="pause_turn")] * 5)])

# ---- the decision cache ----
def recorded(args):
    """recorded_answer(step, messages=..., tools=..., tool_choice=..., job_id=..., user_id=...): no provider call."""
    return {"call": "recorded_answer", "args": args, "answers": [], "reasoning_sink": False, "scope": ""}


def corrupt(text):
    """Overwrite every record in the store with these bytes."""
    return {"corrupt": text}


def seed(name, step):
    """Put the records the OTHER side kept after step `step` of scenario `name` (profile decisions) into the store."""
    return {"seed": {"scenario": name, "step": step}}


OWNER, OWNER2 = "owner-1", "owner-2"
ANSWER = r_stream(response([r_text("Setting it."), r_call("set_mesh", '{"size": 2}')]))
BUILD = {"messages": CONV, "tools": TOOLS, "job_id": "dc-job-1", "user_id": OWNER}


def b(**over):
    return {**BUILD, **over}


def turn(text):
    return [SYS, {"role": "user", "content": text}]


NOISY_A = turn("Mesh job 123e4567-e89b-12d3-a456-426614174000 at 2026-12-20T10:11:12Z from /tmp/ws_abc123/part.step, "
               "view https://store.example/v.png?X-Amz-Signature=aaaa, run deadbeefcafe0001, "
               f"picture {PNG}")
NOISY_B = turn("Mesh job 99999999-0000-4000-8000-123456789abc at 2026-12-21T01:02:03.456+01:00 from /var/x/ws_zz9988/part.step, "
               "view https://store.example/v.png?X-Amz-Signature=bbbb, run 0123456789abcdef, "
               f"picture {PNG}")
REVIEW_CONV = CONV + [
    {"role": "assistant", "content": None, "tool_calls": [
        {"id": "call_9", "type": "function", "function": {"name": "inspect_site", "arguments": '{"site": 3}'}}]},
    {"role": "tool", "tool_call_id": "call_9", "name": "inspect_site", "content": '{"ok": true, "face": "f12"}'}]


def review_conv(call_id, content):
    return CONV + [
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": "inspect_site", "arguments": '{"site": 3}'}}]},
        {"role": "tool", "tool_call_id": call_id, "name": "inspect_site", "content": content}]


scenario("dc_builder_store_then_replay", "decisions", [
    call("call_builder_model", b(), [ANSWER]),
    call("call_builder_model", b(), []),
    recorded({"step": "builder", "messages": CONV, "tools": TOOLS, "tool_choice": "auto", "job_id": "dc-job-1",
              "user_id": OWNER}),
    recorded({"step": "builder", "messages": CONV, "tools": TOOLS, "tool_choice": "auto", "job_id": "dc-job-1",
              "user_id": OWNER2}),
    recorded({"step": "builder", "messages": CONV, "tools": TOOLS, "tool_choice": "auto", "job_id": "dc-job-1",
              "user_id": ""}),
], cache="reuse")
scenario("dc_builder_misses", "decisions", [
    call("call_builder_model", b(job_id="dc-job-2"), [ANSWER]),
    call("call_builder_model", b(job_id="dc-job-2", messages=turn("Mesh the bracket at 3 mm.")), [ANSWER]),
    call("call_builder_model", b(job_id="dc-job-2", tools=[TOOL_LOOSE]), [ANSWER]),
    call("call_builder_model", b(job_id="dc-job-2"), [ANSWER], models={"builder": "openai:gpt-other"}),
    call("call_builder_model", b(job_id="dc-job-2", user_id=OWNER2), [ANSWER]),
    call("call_builder_model", b(job_id="dc-job-2", tool_choice="required"), [ANSWER]),
    call("call_builder_model", b(job_id="dc-job-2", messages=[
        {"role": "system", "content": "You are a careful meshing assistant. v2"}, USER]), [ANSWER]),
    # run noise only: the same question, answered from the record
    call("call_builder_model", b(job_id="dc-job-2", messages=NOISY_A), [ANSWER]),
    call("call_builder_model", b(job_id="dc-job-2", messages=NOISY_B), []),
    # and the first question again, still kept
    call("call_builder_model", b(job_id="dc-job-2"), []),
], cache="reuse")
scenario("dc_not_kept", "decisions", [
    call("call_intake_model", {"messages": CONV, "job_id": "dc-job-3", "user_id": OWNER},
         [oa_err(400, "bad", "invalid_request_error")]),
    call("call_intake_model", {"messages": CONV, "job_id": "dc-job-3", "user_id": OWNER},
         [oa_err(400, "bad", "invalid_request_error")]),
    call("call_intake_model", {"messages": CONV, "job_id": "dc-job-3", "user_id": OWNER},
         [js(response([r_text("   ")]))]),
    call("call_intake_model", {"messages": CONV, "job_id": "dc-job-3", "user_id": OWNER},
         [js(response([r_text("Cut off mid")], status="incomplete", incomplete="max_output_tokens"))]),
    call("call_builder_model", b(job_id="dc-job-3", user_id=""), [ANSWER]),
    call("call_builder_model", b(job_id="dc-job-3", user_id=""), [ANSWER]),
    call("call_builder_model", b(job_id="", user_id=""), [ANSWER]),
], cache="reuse")
scenario("dc_not_replayable", "decisions", [
    call("call_builder_model", b(job_id="dc-job-4"),
         [r_stream(response([r_call("set_mesh", '{"size": 2, "preview_TOKEN": "pt-1"}')]))]),
    call("call_builder_model", b(job_id="dc-job-4"),
         [r_stream(response([r_call("set_mesh", '{"size": 2, "preview_TOKEN": "pt-2"}')]))]),
    recorded({"step": "builder", "messages": CONV, "tools": TOOLS, "tool_choice": "auto", "job_id": "dc-job-4",
              "user_id": OWNER}),
    call("call_builder_model", b(job_id="dc-job-4", messages=turn("Where is it kept?")),
         [r_stream(response([r_text("At /srv/runs/abc/out.msh, run 123e4567-e89b-12d3-a456-426614174000.")]))]),
    call("call_builder_model", b(job_id="dc-job-4", messages=turn("Where is it kept?")),
         [r_stream(response([r_text("Still there.")]))]),
], cache="reuse")
scenario("dc_record_mode", "decisions", [
    call("call_builder_model", b(job_id="dc-job-5"), [ANSWER]),
    call("call_builder_model", b(job_id="dc-job-5"), [ANSWER]),
    recorded({"step": "builder", "messages": CONV, "tools": TOOLS, "tool_choice": "auto", "job_id": "dc-job-5",
              "user_id": OWNER}),
], cache="record")
scenario("dc_off_mode", "decisions", [
    call("call_builder_model", b(job_id="dc-job-6"), [ANSWER]),
    call("call_builder_model", b(job_id="dc-job-6"), [ANSWER]),
    recorded({"step": "builder", "messages": CONV, "tools": TOOLS, "tool_choice": "auto", "job_id": "dc-job-6",
              "user_id": OWNER}),
], cache="off")
FORCED = {"type": "function", "function": {"name": "set_mesh"}}
PLAN = {"messages": CONV, "tools": TOOLS, "job_id": "dc-job-7", "user_id": OWNER}
scenario("dc_planner_effort", "decisions", [
    call("call_planner_model", {**PLAN, "effort": "low"}, [ANSWER]),
    call("call_planner_model", {**PLAN, "effort": "high"}, [ANSWER]),
    call("call_planner_model", {**PLAN, "effort": "low"}, []),
    call("call_planner_model", PLAN, [ANSWER]),
    call("call_planner_model", {**PLAN, "effort": "low", "tool_choice": FORCED},
         [r_stream(response([r_call("set_mesh", '{"size": 2}')]))]),
    call("call_planner_model", {**PLAN, "effort": "low", "tool_choice": FORCED}, []),
    call("call_planner_model", {**PLAN, "tool_choice": FORCED}, [r_stream(response([r_call("set_mesh", '{"size": 2}')]))]),
], cache="reuse")
IMAGES = [SYS, {"role": "user", "content": [
    {"type": "text", "text": "Judge this view."}, {"type": "image_url", "image_url": {"url": PNG, "detail": "low"}},
    {"type": "image_url", "image_url": {"url": "https://example.com/v.png?sig=1"}}]}]
scenario("dc_every_kept_kind", "decisions", [
    call("call_intake_model", {"messages": CONV, "job_id": "dc-job-8", "user_id": OWNER, "name": "BriefReader",
                               "max_tokens": 5000}, [js(response([r_text("brief")]))]),
    call("call_intake_model", {"messages": CONV, "job_id": "dc-job-8", "user_id": OWNER, "name": "BriefReader",
                               "max_tokens": 5000}, []),
    call("call_intake_model", {"messages": CONV, "job_id": "dc-job-8", "user_id": OWNER}, [js(response([r_text("hi")]))]),
    call("call_chat_model", {"messages": CONV, "tools": [SCHEMA_DEF], "job_id": "dc-job-8", "user_id": OWNER},
         [js(response([r_text("A reply.")]))]),
    call("call_chat_model", {"messages": CONV, "job_id": "dc-job-8", "user_id": OWNER}, []),
    call("call_reviewer_with_tools", {"messages": IMAGES, "tools": TOOLS, "job_id": "dc-job-8", "user_id": OWNER},
         [r_stream(response([r_text("PASS")]))]),
    call("call_reviewer_with_tools", {"messages": IMAGES, "tools": TOOLS, "job_id": "dc-job-8", "user_id": OWNER}, []),
    call("call_shell_fixer", {"messages": CONV, "tools": TOOLS, "job_id": "dc-job-8", "user_id": OWNER},
         [r_stream(response([r_call("set_mesh", '{"size": 1}')]))]),
    call("call_shell_fixer", {"messages": CONV, "tools": TOOLS, "job_id": "dc-job-8", "user_id": OWNER}, []),
], cache="reuse")
RR = {"tools_schema": [SCHEMA], "user_id": OWNER, "job_id": "dc-job-9"}
scenario("dc_repair_review_trace", "decisions", [
    call("call_repair_review_model", {**RR, "messages": review_conv("call_9", '{"ok": true, "face": "f12"}')},
         [js(response([r_text("Site 3 is fine.")]))]),
    # another run's call id: the same investigation, replayed
    call("call_repair_review_model", {**RR, "messages": review_conv("call_77abcdef", '{"ok": true, "face": "f12"}')}, []),
    # one tool result differs: another question
    call("call_repair_review_model", {**RR, "messages": review_conv("call_9", '{"ok": true, "face": "f13"}')},
         [js(response([r_text("Site 3 differs.")]))]),
    call("call_repair_review_model", {"messages": CONV, "user_id": OWNER, "job_id": "dc-job-9", "name": "PackageReview"},
         [js(response([r_text("Approved.")]))]),
    call("call_repair_review_model", {"messages": CONV, "user_id": OWNER, "job_id": "dc-job-9", "name": "PackageReview"},
         []),
    call("call_repair_review_model", {"messages": CONV, "job_id": "dc-job-9"}, [js(response([r_text("Approved.")]))]),
    call("call_repair_review_model", {"messages": CONV, "job_id": "dc-job-9"}, [js(response([r_text("Approved.")]))]),
], cache="reuse")
scenario("dc_never_kept_kinds", "decisions", [
    call("call_summarizer_model", {"messages": CONV, "job_id": "dc-job-10"}, [js(response([r_text("Summary.")]))]),
    call("call_summarizer_model", {"messages": CONV, "job_id": "dc-job-10"}, [js(response([r_text("Summary.")]))]),
    call("call_repair_v4_propose", {"messages": CONV, "tools": TOOLS, "route": "openai:gpt-6-astra",
                                    "job_id": "dc-job-10", "user_id": OWNER},
         [js(response([r_call("set_mesh", '{"size": 1}')]))]),
    call("call_repair_v4_propose", {"messages": CONV, "tools": TOOLS, "route": "openai:gpt-6-astra",
                                    "job_id": "dc-job-10", "user_id": OWNER},
         [js(response([r_call("set_mesh", '{"size": 1}')]))]),
], cache="reuse")
scenario("dc_unreadable_records", "decisions", [
    call("call_builder_model", b(job_id="dc-job-11"), [ANSWER]),
    corrupt("{not json"),
    call("call_builder_model", b(job_id="dc-job-11"), [ANSWER]),
    call("call_builder_model", b(job_id="dc-job-11"), []),
    corrupt("[1, 2]"),
    recorded({"step": "builder", "messages": CONV, "tools": TOOLS, "tool_choice": "auto", "job_id": "dc-job-11",
              "user_id": OWNER}),
    call("call_builder_model", b(job_id="dc-job-11"), [ANSWER]),
    corrupt('{"result": "not a dict"}'),
    call("call_builder_model", b(job_id="dc-job-11"), [ANSWER]),
    corrupt("{}"),
    call("call_builder_model", b(job_id="dc-job-11"), [ANSWER]),
], cache="reuse")
WORDS = "Gr\u00f6\u00dfe 2 mm \u2014 fertig \u2713 \U0001d4c1"
scenario("dc_non_ascii", "decisions", [
    call("call_builder_model", b(job_id="dc-job-12", messages=turn("Wie gro\u00df? \u2014 \U0001d4c1")),
         [r_stream(response([r_text(WORDS)]))]),
    call("call_builder_model", b(job_id="dc-job-12", messages=turn("Wie gro\u00df? \u2014 \U0001d4c1")), []),
], cache="reuse")
# each side replays what the other wrote (seeded from the other side's profile "decisions" output)
scenario("dcx_builder_across", "decisions_cross", [
    seed("dc_builder_store_then_replay", 0),
    call("call_builder_model", b(job_id="dcx-job-1"), []),
    recorded({"step": "builder", "messages": CONV, "tools": TOOLS, "tool_choice": "auto", "job_id": "dcx-job-1",
              "user_id": OWNER}),
], cache="reuse")
scenario("dcx_trace_across", "decisions_cross", [
    seed("dc_repair_review_trace", 0),
    call("call_repair_review_model", {**RR, "job_id": "dcx-job-2",
                                      "messages": review_conv("call_5", '{"ok": true, "face": "f12"}')}, []),
], cache="reuse")
scenario("dcx_non_ascii_across", "decisions_cross", [
    seed("dc_non_ascii", 0),
    call("call_builder_model", b(job_id="dcx-job-3", messages=turn("Wie gro\u00df? \u2014 \U0001d4c1")), []),
], cache="reuse")
scenario("dcx_planner_across", "decisions_cross", [
    seed("dc_planner_effort", 4),
    call("call_planner_model", {**PLAN, "job_id": "dcx-job-4", "effort": "low"}, []),
    call("call_planner_model", {**PLAN, "job_id": "dcx-job-4", "effort": "low", "tool_choice": FORCED}, []),
], cache="reuse")
scenario("dc_store_unreachable", "decisions_nostore", [
    call("call_builder_model", b(job_id="dc-job-13"), [ANSWER]),
    call("call_builder_model", b(job_id="dc-job-13"), [ANSWER]),
    recorded({"step": "builder", "messages": CONV, "tools": TOOLS, "tool_choice": "auto", "job_id": "dc-job-13",
              "user_id": OWNER}),
], cache="reuse", store_listed=False)

config_checks = [
    {"BUILDER_STANDBY_PROVIDER": "openai"},
    {"BUILDER_STANDBY_PROVIDER": "anthropic", "BUILDER_STANDBY_MODEL": "claude-opus-5-5"},
    {"BUILDER_TIMEOUT": "soon"},
    {"INTAKE_MAX_ATTEMPTS": "2.5"},
    {"BUILDER_CONCURRENCY_BUDGET": "0"},
    {"ANTHROPIC_FALLBACKS": "maybe"},
    {"ANTHROPIC_THINKING_DISPLAY": "full"},
    {"BUILDER_TEMPERATURE": "2.5"},
    {"BUILDER_TOP_P": "0"},
    {"PLANNER_MAX_TOKENS": "-1"},
    {"INTAKE_EFFORT": "extreme"},
    {"CHAT_MAX_TOKENS": "-5"},
    {"BUILDER_MAX_TOKENS": "lots"},
    {"REVIEWER_TOP_K": "1.5"},
    {"ANTHROPIC_THINKING_HEADROOM_TOKENS": " 1_000 "},
    {"SEARCH_SUMMARIZER_TEMPERATURE": "warm"},
    {"CIRCUIT_FAILURE_THRESHOLD": "x"},
    {"INTAKE_MAX_ROUNDS": "0"},
    {"SHELL_FIXER_QUEUE_DEADLINE": "1e400"},
    {"VISUAL_REVIEWER_MAX_ATTEMPTS": " 4 "},
    {"OPENAI_API_KEY": ""},
    {"WEB_SEARCH_PROVIDER": "tavily"},
    {"WEB_SEARCH_PROVIDER": "bing"},
    {"BUILDER_MODEL": "gpt-9-unpriced", "PLANNER_PROVIDER": "deepseek", "PLANNER_MODEL": "deepseek-v4-pro"},
    {"PLANNER_PROVIDER": "deepinfra", "PLANNER_MODEL": "zai-org/GLM-5.2"},
    {"MODEL_DOMAIN_BUDGETS": "openai:default:gpt-5.6-terra=12; deepseek:default:x=4"},
    {"MODEL_DOMAIN_BUDGETS": "openai:default:gpt-5.6-terra=12; deepinfra:default:x=4"},
    {"MODEL_DOMAIN_BUDGETS": "openai:gpt=3"},
    {"MODEL_DOMAIN_BUDGETS": "openai:default:gpt-5.6-luna=0"},
    {"MODEL_PRICE_OVERRIDES": "openai:gpt-6-astra=1,2"},
    {"MODEL_PRICE_OVERRIDES": "acme:model=1,2,3"},
    {"MODEL_PRICE_OVERRIDES": "openai:gpt-9-unpriced=1,2,3", "BUILDER_MODEL": "gpt-9-unpriced"},
    {"MINIO_BUCKET": "Bad_Bucket"},
    # names Python no longer reads: a stale value changes nothing
    {"SNAPPY_THIN_LAYER_POLICY": "maybe", "SNAPPY_THIN_AREA_FLOOR": "9", "SNAPPY_SEAL_CAVITIES": "maybe",
     "MAX_SNAPPY_ATTEMPTS": "x", "PLANNER_TOTAL_TIMEOUT_SECONDS": "0", "BUILDER_NULL_CHOICES_SLEEP": "x"},
    {"INTAKE_STANDBY_PROVIDER": "openai", "INTAKE_STANDBY_MODEL": "gpt-5.6-luna"},
    # the decision cache's mode and the model each step is keyed by (runtime/composition._route_model)
    {"AI_DECISION_CACHE": " Record "},
    {"AI_DECISION_CACHE": ""},
    {"AI_DECISION_CACHE": "sometimes"},
    {"CHAT_PROVIDER": "anthropic", "CHAT_MODEL": "claude-opus-5-5", "SHELL_FIXER_PROVIDER": "deepinfra",
     "SHELL_FIXER_MODEL": "Qwen/Qwen3-VL-235B-A22B-Thinking", "PLANNER_PROVIDER": "anthropic",
     "PLANNER_MODEL": "claude-opus-5-5", "VISUAL_REVIEWER_PROVIDER": "anthropic",
     "VISUAL_REVIEWER_MODEL": "claude-opus-5-5"},
    {"CHAT_MODEL": "gpt-5.6-luna"},
]

if __name__ == "__main__":
    print(json.dumps({"profiles": profiles, "scenarios": scenarios, "config_checks": config_checks}, indent=1))
