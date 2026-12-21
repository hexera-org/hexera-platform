#!/usr/bin/env bash
# rust/engine-text-rs runs the module's regexes with Python's classes (Unicode 15.0 `\d`, `\w`/`\b`, `\s`), `_sre`'s
# IGNORECASE classes, its simple-lowercase backreference and `str.lower()`. Every code point c is put where one of
# those rules decides: beside a tool name ([\w-] around it), inside one (the k, s and i classes, lower() of the name),
# in the repeated "mesh"/"fill" (the backreference), between doubled articles (\s, \b), in a mesher's prefix ([...]
# tags, isspace) and before an exception's class - the original and the built port must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/engine-text-rs/python"]
from meshpipeline.contracts import engine_text as P
import engine_text_rs as R
bad, n = [], 0
for cp in range(0x110000):
    if 0xD800 <= cp < 0xE000:
        continue
    c = chr(cp)
    calls = (("without_tool_names", (c + "snappy",), {}), ("without_tool_names", ("snappy" + c,), {}),
             ("without_tool_names", ("cfme" + c + "h ran",), {}), ("without_tool_names", ("bloc" + c + "mesh",), {}),
             ("without_tool_names", ("ftetw" + c + "ld",), {}), ("without_tool_names", ("a mesh me" + c + "h",), {}),
             ("without_tool_names", ("fill f" + c + "ll",), {}), ("without_tool_names", ("the" + c + "the gmsh",), {}),
             ("plain_reason", (c + "gmsh stopped: oops",), {}), ("plain_reason", ("[" + c + "] gmsh error: oops",), {}),
             ("plain_reason", ("x" + c + "Error: y",), {}), ("known", ("MemoryError" + c,), {}),
             ("known", ("SIG" + c + "EGV",), {}), ("engine_words", ("BLOC" + c + "MESH",), {"article": "a"}),
             ("engine_words", (c + "gmsh" + c,), {"article": "a"}))
    for fn, args, kw in calls:
        n += 1
        a, b = getattr(P, fn)(*args, **kw), getattr(R, fn)(*args, **kw)
        if a != b:
            bad.append((hex(cp), fn, args, a, b))
print(n, "calls compared,", len(bad), "differ", bad[:5])
sys.exit(1 if bad else 0)
PY
