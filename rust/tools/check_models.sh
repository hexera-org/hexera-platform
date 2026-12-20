#!/usr/bin/env bash
# The model layer (rust/model-inference) against Python's (adapters/model_inference, contracts/model_inference,
# model_routing, model_capacity, inference_telemetry, the breakers), through a fake provider.
#
# rust/tools/fake_models.py speaks the Anthropic Messages API and the OpenAI chat-completions and Responses APIs
# from a script per scenario (text, tool calls, usage, 429s with and without Retry-After, 500/503/529, a stream
# error event, a timeout, a dropped connection, malformed and empty bodies, refusals, server-side fallback
# blocks) and logs every request. The scenarios (rust/tools/model_scenarios.py) run through both drivers
# (rust/tools/check_models_driver.py on the real Python layer, rust/model-inference/examples/check_driver.rs on
# the crate) with the same environment, seeds and recorded-sleep clock. Compared per scenario: the requests the
# provider received (method, path, the headers that matter with credentials masked, the JSON body, the order and
# count, retries included), the results (text, tool calls, usage, markers, the raised class and text), the
# sleeps between attempts, the reasoning handed to the sink, the telemetry records (timing fields left out:
# when a call ran and how long it took are never the same twice) and the breaker states. Then the config checks:
# the settings each side reads from the same environment (route summary, missing credentials, unpriced models)
# or the first refusal, class and text.
#
# Needs the stack's Redis on 127.0.0.1:6379 (the Redis capacity and telemetry scenario uses its db 9, keys
# under modelcheck:). Exit 0 when every scenario and config check agrees.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
FAKE_PORT="${MODELS_FAKE_PORT:-18350}"
CAPPED="$ROOT/rust/capped.sh"
PY="$ROOT/.venv/bin/python"
export CAP_CPU="${CAP_CPU:-200%}" CAP_MEM="${CAP_MEM:-4G}" CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}"
OUT="$(mktemp -d -p /tmp/claude-1000/s/762642848952/scratchpad models.XXXX)"

if (exec 3<>/dev/tcp/127.0.0.1/"$FAKE_PORT") 2>/dev/null; then
  echo "port $FAKE_PORT is already in use: stop that server first (or set MODELS_FAKE_PORT)" >&2; exit 2
fi
if ! (exec 3<>/dev/tcp/127.0.0.1/6379) 2>/dev/null; then
  echo "no Redis on 127.0.0.1:6379: start the recording stack first" >&2; exit 2
fi
PIDS=()
cleanup() { for p in "${PIDS[@]}"; do kill "$p" 2>/dev/null || true; done; }
trap cleanup EXIT

(cd "$ROOT/rust/model-inference" && "$CAPPED" cargo build --examples -q)
RUST_DRIVER="$ROOT/rust/model-inference/target/debug/examples/check_driver"

"$CAPPED" python3 -I "$ROOT/rust/tools/fake_models.py" "$FAKE_PORT" > "$OUT/fake.log" 2>&1 &
PIDS+=($!)
for _ in $(seq 1 50); do (exec 3<>/dev/tcp/127.0.0.1/"$FAKE_PORT") 2>/dev/null && break; sleep 0.1; done

python3 -I "$ROOT/rust/tools/model_scenarios.py" > "$OUT/scenarios.json"
# the whole configuration both sides see: made-up keys, every provider pointed at the fake
BASE=(PATH=/usr/bin:/bin HOME="$HOME"
      OPENAI_API_KEY=test-key DEEPINFRA_API_KEY=test-key DEEPSEEK_API_KEY=test-key ANTHROPIC_API_KEY=test-key
      OPENAI_BASE_URL="http://127.0.0.1:$FAKE_PORT/openai/v1"
      DEEPINFRA_BASE_URL="http://127.0.0.1:$FAKE_PORT/deepinfra/v1/openai"
      DEEPSEEK_BASE_URL="http://127.0.0.1:$FAKE_PORT/deepseek/v1"
      ANTHROPIC_BASE_URL="http://127.0.0.1:$FAKE_PORT/anthropic"
      CIRCUIT_FAILURE_THRESHOLD=2 CIRCUIT_RECOVERY_SECONDS=1
      REDIS_URL=redis://127.0.0.1:6379/9 REDIS_KEY_PREFIX=modelcheck:)

status=0
for profile in $(python3 -I -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1]))["profiles"]))' "$OUT/scenarios.json"); do
  mapfile -t OVER < <(python3 -I -c 'import json,sys; [print(f"{k}={v}") for k,v in json.load(open(sys.argv[1]))["profiles"][sys.argv[2]].items()]' "$OUT/scenarios.json" "$profile")
  "$CAPPED" env -i "${BASE[@]}" "${OVER[@]}" "$PY" "$ROOT/rust/tools/check_models_driver.py" \
    "$OUT/scenarios.json" "$profile" "$FAKE_PORT" > "$OUT/python-$profile.jsonl" 2> "$OUT/python-$profile.log"
  "$CAPPED" env -i "${BASE[@]}" "${OVER[@]}" "$RUST_DRIVER" \
    "$OUT/scenarios.json" "$profile" "$FAKE_PORT" > "$OUT/rust-$profile.jsonl" 2> "$OUT/rust-$profile.log"
  echo "== profile $profile"
  "$CAPPED" env -i "${BASE[@]}" "$PY" "$ROOT/rust/tools/check_models_driver.py" --compare \
    "$OUT/python-$profile.jsonl" "$OUT/rust-$profile.jsonl" || status=1
done
echo "== config checks"
"$CAPPED" env -i "${BASE[@]}" "$PY" "$ROOT/rust/tools/check_models_driver.py" --config-compare \
  "$OUT/scenarios.json" "$RUST_DRIVER" || status=1

scen=$(cat "$OUT"/python-*.jsonl | wc -l)
echo "outputs in $OUT"
if [ "$status" -eq 0 ]; then
  echo "check_models: $scen scenarios and every config check agree"
else
  echo "check_models: DIFFERENCES (see above)"
fi
exit "$status"
