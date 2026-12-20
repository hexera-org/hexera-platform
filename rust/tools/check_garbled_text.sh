#!/usr/bin/env bash
# rust/garbled-rs matches Python's `\s` and `\b` by hand. Every code point c is put where only those classes decide
# the verdict - "Need avoid unclear.<c>x" (flagged when c is whitespace: `(?=\s|$)`) and "<c>roughly it 5" (flagged
# when c is not a word character: `\b`) - and the original's `flaw_parts` and the built port must agree on each.
# Needs the port built (`rust-anything build rust/garbled-rs`). Exit 0 when every one agrees.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
sys.path[:0] = ["src", "rust/garbled-rs/python"]
from meshpipeline.agents.intake.garbled import flaw_parts as py
from garbled_rs import flaw_parts as rs
bad, n = [], 0
for cp in range(0x110000):
    if 0xD800 <= cp < 0xE000:
        continue
    c = chr(cp)
    for text in (f"Need avoid unclear.{c}x", f"{c}roughly it 5"):
        n += 1
        a, b = py(text), rs(text)
        if a != (tuple(b) if b is not None else None):
            bad.append((hex(cp), text, a, b))
print(n, "texts compared,", len(bad), "differ", bad[:5])
sys.exit(1 if bad else 0)
PY
