#!/usr/bin/env bash
# A ported text rule must read a long message whole, as Python's `re` does. fancy-regex stops after a million steps and a
# port that takes "no match" from that answers wrongly without a word (found 2026-12-20: an engine named at the end of a
# 400 KB message was missed). For each crate that uses fancy-regex, recorded calls with a sentence in them are made again
# with that sentence behind and before a long filler; the original and the built port must agree. A call the original
# itself needs over 4 s for is left out and counted.
#   rust/tools/check_long_texts.sh [crate ...]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - "$@" <<'PY'
import glob, importlib, json, logging, os, random, signal, sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
logging.disable(logging.CRITICAL)
sys.path[:0] = ["src"]
FILL = "x " * 200_000


class Slow(Exception):
    pass


def stop(*_):
    raise Slow


def longest(v, path=()):
    """The place of the longest str in the arguments."""
    if isinstance(v, str):
        return (len(v), path)
    kids = v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else ()
    return max((longest(x, (*path, k)) for k, x in kids), key=lambda t: t[0], default=(0, path))


def put(v, path, f):
    if not path:
        return f(v)
    v = dict(v) if isinstance(v, dict) else list(v)
    v[path[0]] = put(v[path[0]], path[1:], f)
    return v


def call(fn, a, k):
    try:
        got = fn(*a, **k)
        # the bindings give a frozenset back as a set
        return "ok", repr(sorted(got) if isinstance(got, (set, frozenset)) else got)
    except Slow:
        raise
    except Exception as e:  # noqa: BLE001 - the error is the answer
        return "error", type(e).__name__, str(e)


def run(crate):
    meta = json.load(open(f"rust/{crate}/rust-anything.json"))
    source = next(s for s in json.dumps(meta).split('"') if s.startswith("src/meshpipeline/") and s.endswith(".py"))
    sys.path.insert(0, f"rust/{crate}/python")
    old = importlib.import_module(source[4:-3].replace("/", "."))
    new = importlib.import_module(crate.replace("-", "_"))
    rows, by = [json.loads(x) for x in open(f"rust/{crate}/inputs.jsonl") if "$" not in x], {}
    for r in rows:
        r.setdefault("kwargs", {})
        n, path = longest([r["args"], r["kwargs"]])
        if n >= 8 and hasattr(old, r["fn"]) and hasattr(new, r["fn"]):
            by.setdefault(r["fn"], []).append((r, path))
    n, slow, bad = 0, 0, []
    signal.signal(signal.SIGALRM, stop)
    for fn, all_ in by.items():
        for r, path in random.Random(1).sample(all_, min(12, len(all_))):
            for name, f in (("behind", lambda s: FILL + s), ("before", lambda s: s + " " + FILL)):
                a, k = put([r["args"], r["kwargs"]], path, f)
                signal.alarm(4)
                try:
                    want = call(getattr(old, fn), a, k)
                except Slow:
                    slow += 1
                    continue
                finally:
                    signal.alarm(0)
                n += 1
                got = call(getattr(new, fn), a, k)
                if want != got:
                    bad.append((crate, fn, name, str(r["args"])[:80], str(want)[-60:], str(got)[-60:]))
    return crate, n, slow, bad


if __name__ == "__main__":
    # body-names-rs is parked (rust/MAP.md); domain-extent-gate-rs and final-result-rs read whole requests elsewhere
    crates = sys.argv[1:] or sorted(os.path.dirname(t)[5:] for t in glob.glob("rust/*-rs/Cargo.toml")
                                    if "fancy-regex" in open(t).read() and "body-names" not in t
                                    and os.path.exists(os.path.dirname(t) + "/inputs.jsonl"))
    wrong = []
    with get_context("fork").Pool(2, maxtasksperchild=1) as pool:
        for crate, n, slow, bad in pool.imap_unordered(run, crates):
            print(f"{crate}: {n} calls compared, {len(bad)} differ, {slow} left out as slow in Python", flush=True)
            wrong += bad
    for b in wrong[:12]:
        print("  ", b)
    sys.exit(1 if wrong else 0)
PY
