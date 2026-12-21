#!/usr/bin/env bash
# rust/shell-thickness-rs runs the module's regexes with Python's classes (Unicode 15.0 `\d`, `\w`/`\b`, `\s` as
# str.isspace), `_sre`'s IGNORECASE cases (k and U+212A, s and U+17F, i and U+130/U+131, µ/μ/Μ, in a class too), `$`
# before a final newline, `float()` of any script's digits and `str.lower()` of a unit. Every code point c is put where
# one of those rules decides: as a digit or a decimal separator, as whitespace between the words, beside a unit (the
# [A-Za-z0-9µμ] class, the non-length units after it, the case-sensitive `t =` form), inside a keyword's or a unit's
# letters (the k, s, i and µ classes, the unit's lower()), in a range's dash, after "layer", around a gauge number -
# the original and the built port must agree on each. Two processes share the code points.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/shell-thickness-rs/python"]
from multiprocessing import Pool

TEXTS = ("thickness {c} mm", "{c} mm thick", "1{c}5 mm thick", "2{c} thick", "thickness{c}2{c}mm", "2{c}mm{c}thick",
         "t{c}={c}2", "16{c}gauge", "thickness 2 mm{c}", "thickness 2 {c}", "t = 2{c}", "t = 2 m{c}", "thic{c}ness 2 mm",
         "thickne{c}s 2", "th{c}ckness 2", "2 {c}m thick", "2 m{c}ls thick", "2 mil{c} thick", "2 {c}nch plate",
         "thickness 2 {c}ec", "thickness 2 {c}Pa", "thickness 2 m{c}n", "layer{c}1 mm thick", "2{c}3 mm thick",
         "2-{c}3 mm thick", "16{c}ga", "gauge 16{c}", "gauge{c}2 mm", "2 mm{c}plate", "2 mm plate{c}elements",
         "2 mm plate{c}", "{c}t = 2")


def check(span):
    from meshpipeline.contracts import shell_thickness as P
    import shell_thickness_rs as R
    bad, n = [], 0
    for cp in range(*span):
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        calls = [("read_text_data", (t.format(c=c),)) for t in TEXTS]
        calls += [("read_data", ([c, c + "2 mm thick"],)), ("texts_of", ({"request_txt": c, "user_notes": [{"text": c}]},)),
                  ("words", (c,)), ("words", ("1" + c,))]
        for fn, args in calls:
            n += 1
            try:
                a = getattr(P, fn)(*args)
            except Exception as e:  # noqa: BLE001 - the error is compared
                a = f"{type(e).__name__}: {e}"
            try:
                b = getattr(R, fn)(*args)
            except Exception as e:  # noqa: BLE001 - the error is compared
                b = f"{type(e).__name__}: {e}"
            if a != b:
                bad.append((hex(cp), fn, args, a, b))
    return n, bad


if __name__ == "__main__":
    spans = [(i, min(i + 0x8000, 0x110000)) for i in range(0, 0x110000, 0x8000)]
    with Pool(2) as pool:
        results = pool.map(check, spans)
    n = sum(r[0] for r in results)
    bad = [b for r in results for b in r[1]]
    print(n, "calls compared,", len(bad), "differ", bad[:5])
    sys.exit(1 if bad else 0)
PY
