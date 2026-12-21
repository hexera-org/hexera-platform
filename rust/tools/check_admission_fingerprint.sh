#!/usr/bin/env bash
# rust/admission-token-rs hashes Python's own `json.dumps(..., sort_keys=True)` text, so one different character is a
# different approval. Every code point is hashed as a key and a value and run through the request digest (NFC, Unicode
# 15.0), and random floats (every exponent, exact ties between two shortest spellings, integers past 2^53) and random
# nested payloads are hashed. The original and the built port must agree on each. Exit 0 on agreement.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import math, random, struct, sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/admission-token-rs/python"]
from meshpipeline.agents.intake import admission_token as P
import admission_token_rs as R


def value(rng, depth=0):
    k = rng.randrange(12)
    if depth < 4 and k == 0:
        return {rng.choice("abzAZ_é\uffff\U00010000") + str(rng.randrange(20)): value(rng, depth + 1) for _ in range(rng.randrange(6))}
    if depth < 4 and k == 1:
        return [value(rng, depth + 1) for _ in range(rng.randrange(6))]
    if k == 2:
        return rng.choice([None, True, False, -0.0, 0.0, 0, "", math.inf, -math.inf, math.nan])
    if k == 3:
        return rng.randrange(-2 ** 62, 2 ** 62)
    if k == 4:
        return round(rng.uniform(-5000, 5000), rng.randrange(6))
    if k == 5:
        return rng.randrange(2 ** 40, 2 ** 53) + rng.choice([0.25, 0.5, 0.75, 0.125, 0.0])
    if k == 6:
        return "".join(chr(rng.choice([rng.randrange(0x20, 0x7F), rng.randrange(0xD7FF), rng.randrange(0x10000, 0x110000)])) for _ in range(rng.randrange(8)))
    return struct.unpack("<d", rng.randbytes(8))[0]


def run(part):
    kind, lo, hi = part
    rng, n, bad = random.Random(lo), 0, []
    for i in range(lo, hi):
        if kind == "cp":
            if 0xD800 <= i < 0xE000:
                continue
            c = chr(i)
            calls = [("fingerprint", {c: "a" + c, "b" + c: 1}), ("approved_request_digest", f"e{c} {c}\u0301x{c}")]
        else:
            calls = [("fingerprint", {"a": value(rng), "b": [value(rng) for _ in range(4)]})]
        for fn, arg in calls:
            n += 1
            a, b = getattr(P, fn)(arg), getattr(R, fn)(arg)
            if a != b:
                bad.append((fn, arg, a[:8], b[:8]))
    return n, bad


if __name__ == "__main__":
    parts = [("cp", i, min(i + 0x4000, 0x110000)) for i in range(0, 0x110000, 0x4000)]
    parts += [("fuzz", i, i + 10000) for i in range(0, 600000, 10000)]
    n, bad = 0, []
    with get_context("fork").Pool(2) as pool:
        for k, b in pool.imap_unordered(run, parts):
            n += k
            bad += b
    print(n, "hashes compared,", len(bad), "differ", bad[:4])
    sys.exit(1 if bad else 0)
PY
