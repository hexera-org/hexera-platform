#!/usr/bin/env bash
# rust/geometry-declaration-rs reads the stage's declaration back from a conversation. Every code point c is put in an
# opening's name, beside its role, after the unit, in a quoted line and in the words that correct the stage. The original and
# the built port must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/geometry-declaration-rs/python"]
from meshpipeline.application import geometry_declaration as P
import geometry_declaration_rs as R


def run(part):
    n, bad = 0, []
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        said = lambda text: [{"role": "assistant", "content": f"{P.CONFIRMED_MARK} {text}"}]
        case = said("a tube, input_kind body-surface; the fluid flows through it.")
        for fn, *arg in (("declared_unit", said(f"The file is in metres{c}")), ("check_said_of", said(f'{P.CHECK_MARK} "a{c}" "{c}b".')),
                         ("declared_case", [*case, {"role": "user", "content": f"flu{c}d{c}volume"}]), ("declared_case", [*case, {"role": "user", "content": f"{c}another{c}box{c}"}]),
                         ("roles_reason_of", said(f"Openings: x{c}a (inlet); b (outlet).{c}{P.ROLES_MARK} {c}why{c}."), [{"name": f"x{c}a", "role": "inlet"}, {"name": "b", "type": "outlet"}])):
            n += 1
            a, b = getattr(P, fn)(*arg), getattr(R, fn)(*arg)
            if a != b:
                bad.append((hex(cp), fn, arg, a, b))
    return n, bad


if __name__ == "__main__":
    # every code point, but every 16th past the last assigned letters (one rule for all of them)
    cps = [c for c in range(0x110000) if c < 0x32400 or c % 16 == 0]
    n, bad = 0, []
    with get_context("fork").Pool(2) as pool:
        for k, b in pool.imap_unordered(run, [cps[i:i + 2000] for i in range(0, len(cps), 2000)]):
            n += k
            bad += b
    print(n, "calls compared,", len(bad), "differ", bad[:5])
    sys.exit(1 if bad else 0)
PY
