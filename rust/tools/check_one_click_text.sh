#!/usr/bin/env bash
# rust/one-click-rs capitalises a click's label as CPython 3.12's `str.upper()` does (Unicode 15.0). Every code point
# c starts a send text ("<c>x") and the original's `click` and the built port's must give the same label; whitespace
# characters are split away by both. Needs the port built (`rust-anything build rust/one-click-rs`). Exit 0 on agreement.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
sys.path[:0] = ["src", "rust/one-click-rs/python"]
from meshpipeline.contracts.one_click import click as py
from one_click_rs import click as rs
bad, n = [], 0
for cp in range(0x110000):
    if 0xD800 <= cp < 0xE000:
        continue
    n += 1
    text = chr(cp) + "x"
    if py(text) != rs(text):
        bad.append((hex(cp), py(text), rs(text)))
print(n, "code points compared,", len(bad), "differ", bad[:5])
sys.exit(1 if bad else 0)
PY
