#!/usr/bin/env bash
# rust/engineering-text-rs writes the module's ASCII-only (`re.ASCII`) patterns as explicit classes and walks the
# text by code point. Every code point c is put where one of those classes decides (before and after a caret and an
# underscore, inside a script, a word, a file name, a path, a $...$ and a range, as whitespace in math), then random
# strings of the markup's own pieces are compared. The original and the built port must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import random, sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/engineering-text-rs/python"]
from meshpipeline.contracts.engineering_text import plain as P
from engineering_text_rs import plain as R

FORMS = (r"\(a{c}b_{c} x^{{{c}}} 2{c}m\) {c}^2 {c}_{{x}} y^{c} {c}y+{c} k-omega{c}", r"{c}10-20{c} a.st{c} {c}b.stl{c} /a{c}/b ${c}$ $x={c}$ \{c}z")
PIECES = [r"\(", r"\)", "$", "$$", r"\[", r"\]", "^", "_", "{", "}", "\\", "10", "5", " ", "x", "y+", "-", "–", r"\frac", r"\rho",
          r"\text", r"\sqrt", "[", "]", "`", "```", "/", "a.stl", "k-omega", "=", "°", "C", "+", "(", ")", "\n", "ρ", "~", "&", ",", "NACA ", "http://", "é"]


def run(part):
    kind, lo, hi = part
    n, bad = 0, []
    rng = random.Random(lo)
    for i in range(lo, hi):
        if kind == "cp":
            if 0xD800 <= i < 0xE000:
                continue
            texts = [f.replace("{c}", chr(i)).replace("{{", "{").replace("}}", "}") for f in FORMS]
        else:
            texts = ["".join(rng.choices(PIECES, k=rng.randint(2, 24)))]
        for t in texts:
            n += 1
            a, b = P(t), R(t)
            if a != b:
                bad.append((t, a, b))
    return n, bad


if __name__ == "__main__":
    step = 0x4000
    parts = [("cp", i, min(i + step, 0x110000)) for i in range(0, 0x110000, step)]
    parts += [("fuzz", i, i + 10000) for i in range(0, 400000, 10000)]
    n, bad = 0, []
    with get_context("fork").Pool(2) as pool:
        for k, b in pool.imap_unordered(run, parts):
            n += k
            bad += b
    print(n, "calls compared,", len(bad), "differ", bad[:5])
    sys.exit(1 if bad else 0)
PY
