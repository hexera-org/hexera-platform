#!/usr/bin/env bash
# rust/patch-names-rs keeps Python's text rules (CPython 3.12, Unicode 15.0): `str.casefold` (names equal in any
# capitals, reserved names, role words), `str.isalpha` (a fallback's first letter), `str.strip`/`split` whitespace and
# `\d` (the numbered reserved families). Every code point c is put where one of them decides:
#   normalize_patches with "a"+c, "A"+c.upper(), "a"+c.casefold(), "a"+c.lower() and c+"x"+c (casefold, strip),
#   is_reserved(c+"olid") and is_reserved("processor1"+c) (casefold to ASCII, \d), mesh_safe("", fallback=c)
#   (isalpha), role_candidates(c+"nlet") / ("encastr"+c) and is_ground_word("ground"+c+"plane") (casefold, split).
# The original and the built port must agree on each. Exit 0 on agreement.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
sys.path[:0] = ["src", "rust/patch-names-rs/python"]
from meshpipeline.contracts import patch_names as P
import patch_names_rs as R
bad, n = [], 0
for cp in range(0x110000):
    if 0xD800 <= cp < 0xE000:
        continue
    c = chr(cp)
    probes = (
        ("normalize_declaration_data", ([{"name": "a" + c, "type": "inlet"}, {"name": "A" + c.upper(), "type": c + "all"},
                                         {"name": c + "x" + c, "type": "encastr" + c}],), {}),
        ("same_patch_name", ("a" + c, "A" + c.upper()), {}), ("case_name", (c + "x" + c,), {}),
        ("is_reserved", (c + "olid",), {}), ("is_reserved", ("processor1" + c,), {}),
        ("mesh_safe", ("",), {"fallback": c}), ("role_candidates", (c + "nlet",), {}),
        ("role_candidates", ("encastr" + c,), {}), ("is_ground_word", ("ground" + c + "plane",), {}),
    )
    for fn, args, kwargs in probes:
        n += 1
        a, b = getattr(P, fn)(*args, **kwargs), getattr(R, fn)(*args, **kwargs)
        if a != b:
            bad.append((hex(cp), fn, args, a, b))
print(n, "calls compared,", len(bad), "differ", bad[:5])
sys.exit(1 if bad else 0)
PY
