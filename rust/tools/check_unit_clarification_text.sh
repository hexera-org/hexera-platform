#!/usr/bin/env bash
# rust/unit-clarification-rs runs the module's regexes on `str.lower()` text with Python's classes (Unicode 15.0 `\d`,
# `\w`/`\b`/`\W`, `\s`) and strips with `str.isspace`. Every code point c is put where one of those rules decides:
# mentions_unit(c+"mm") / ("mm"+c) (\b), mentions_unit(c+"MM") / ("METR"+c+"S") (lower() and the respelling),
# classify_value(c+" mm") (\d), classify_value(c+"mm"+c) (strip), stated_unit_value(c+"is it metres") (\W),
# stated_unit_value("the file is in"+c+"metres") (\s) and only_states_unit("metres"+c+"thanks") (the word split) -
# the original and the built port must agree on each. Exit 0 on agreement.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/unit-clarification-rs/python"]
from meshpipeline.agents.intake import unit_clarification as P
import unit_clarification_rs as R
bad, n = [], 0
for cp in range(0x110000):
    if 0xD800 <= cp < 0xE000:
        continue
    c = chr(cp)
    for fn, args in (("mentions_unit", (c + "mm",)), ("mentions_unit", ("mm" + c,)), ("mentions_unit", (c + "MM",)),
                     ("mentions_unit", ("METR" + c + "S",)), ("classify_value", (c + " mm", None)),
                     ("classify_value", (c + "mm" + c, None)), ("stated_unit_value", (c + "is it metres",)),
                     ("stated_unit_value", ("the file is in" + c + "metres",)),
                     ("only_states_unit", ("metres" + c + "thanks",))):
        n += 1
        a, b = getattr(P, fn)(*args), getattr(R, fn)(*args)
        if a != b:
            bad.append((hex(cp), fn, args, a, b))
print(n, "calls compared,", len(bad), "differ", bad[:5])
sys.exit(1 if bad else 0)
PY
