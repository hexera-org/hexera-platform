#!/usr/bin/env bash
# rust/reply-did-rs, reply-guard-rs and change-reply-rs: what a chat turn did, the truth check of its reply, and a change
# request's own check. Every code point c is put inside and beside the words, sizes and claims their patterns read, and
# random turns are read whole, the messages made from the cards' own words. The originals and the built ports must agree.
# Under a minute; FULL=1 reads every assigned code point and more random turns.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import os
import random
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/reply-did-rs/python", "rust/reply-guard-rs/python", "rust/change-reply-rs/python"]
import change_reply_rs
import reply_did_rs
import reply_guard_rs
from meshpipeline.agents.intake import change_reply as C
from meshpipeline.agents.intake import reply_did as D
from meshpipeline.agents.intake import reply_guard as G

PORT = {C: change_reply_rs, D: reply_did_rs, G: reply_guard_rs}
SET2 = {"did_this_turn": [{"what": "2 mm", "status": "set"}], "plan": {"elements": 360324}}
CARD = {"has": "a new run is on the card; it has not started"}


def said(m, fn, arg, kw):
    try:
        return repr(getattr(m, fn)(*arg, **kw))
    except Exception as e:  # noqa: BLE001 - the error is part of the answer
        return f"{type(e).__name__}: {e}"


def same(calls):
    n, bad = 0, []
    for m, fn, arg, kw in calls:
        n += 1
        a, b = said(m, fn, arg, kw), said(PORT[m], fn, arg, kw)
        if a != b:
            bad.append((fn, str(arg)[:500], str(kw)[:100], a[:300], b[:300]))
    return n, bad


def points(part):
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        for t in (f"I{c}ve set{c}3{c}mm{c}.{c}It is now set{c}", f"I've s{c}t 2{c}5 m{c}m on it", f"The plan{c}has 40{c}0 el{c}ments{c}", f"n{c}t set; I've set 2 mm. w{c}en it is set{c}"):
            yield G, "check", (t, SET2), {}
        yield G, "check", (f"Now{c}I've set it", {}), {}
        yield G, "leaks", (f"a{c}input{c}kind{c} solid{c}body{c}, {c}input_kind{c} sol{c}d-body",), {}
        yield G, "without_internal", (f"{c}One\n{c}\ninput_kind\n\n{c}",), {}
        yield G, "is_internal", ({"content": f"{c}GEOMETRY CHECK (drawing your part):"},), {}
        rows = [{"quote": f"2{c}mm {c}on it", "target": {"kind": "unplaced", "name": f"a:{c}b{c}"}}]
        yield D, "did_from_card", (rows, f"please 2mm{c} on it"), {}
        yield D, "their_asks", ({"rows": [{"quote": f"{c}wh{c}t size"}, {"quote": f"what{c}size"}, {"quote": f"{c}is it"}]},), {}
        yield D, "agree_with_plan", ([{"what": f"3{c}mm{c}1{c}2 mm", "status": "set"}], {"planned": 1, "size_mm": 9, "not_matched_by_any_setting": [f"x{c}"]}), {}
        yield D, "did_from_turn", ([{"asked": f"{c}a{c}", "status": "not_placed", "why": f"not poss{c}ble"}],), {}
        for t in (f"a new{c}run {c}starts{c}", f"re{c}mesh", f"st{c}rt the m{c}sh", f"the rest{c}of it stays{c}", f"won{c}t change", f"the new run; proc{c}ed"):
            yield C, "own_check", (t, {"what_happens": CARD["has"]}), {}


def turns(seed):
    r = random.Random(seed)
    few = lambda *a: r.choice(a)
    words = ["2 mm", "0.5 mm", "1.50 mm", "40k", "1.2 million elements", "360324 elements", "99 elements", "the plan has", "comes to", "I've set", "I applied", "is now set", "are set", "when", "not", "never", "if", "once", "it will be", "you'll get", "your mesh", ".", "?", ";", ",", "elements",
             "finer at the bore", "Face 3", "a new run", "starts", "the rest", "stays", "proceed", "nothing has started", "input_kind", "should", "on it", "20 m/s", "5 µm", "30 °C", "no", "remesh", "has been changed", "2 x 3 mm", "٣ mm", "haven't", "n’t"]
    text = lambda k: "".join(r.choice(words) + few(" ", " ", " ", "", "\n\n") for _ in range(r.randint(0, k)))
    part = lambda **k: {n: v() for n, v in k.items() if r.random() < .8}
    some = lambda make, k: [make() for _ in range(r.randint(0, k))]
    status = lambda: few("set", "set", "set_differently", "kept_for_the_run", "not_placed", "waiting_for_a_click", "not_possible", "nothing_to_set", None)
    num = lambda: few(0.5, 1.5, 2, 2.6, 2.61, 3, 11.5, 1e-7, 360324, None, "2 mm", True)
    for _ in range(2500):
        q = text(4)
        near = lambda: few(q, q.upper(), q[: len(q) // 2], f"please {q}", text(3), "", None)
        row = lambda: part(quote=near, words=near, what=near, status=lambda: few("applied", "next_best", "not_possible", "noted", None), why=lambda: few("", "no setting.", None), target=lambda: few(None, {"kind": "unplaced", "name": near()}, {"kind": "face", "name": "Face 3"}))
        did = some(lambda: part(what=near, status=status, where=lambda: few("Face 3", "", None), why=lambda: few("", "nearest is 1.50 mm", None)), 3)
        rows = some(row, 4)
        plan = few(None, part(planned=lambda: "yes", size_mm=num, sizes_mm=lambda: some(num, 3), finest_mm=num, edges_mm=lambda: {"a": num()}, not_matched_by_any_setting=lambda: some(near, 2)))
        card = few(None, part(status=lambda: few("ready", "ready", "stale", "none"), rows=lambda: rows, view=lambda: {"rows": rows}))
        for fn, arg in (("did_from_card", (rows, q)), ("did_by_card", (did, card, q)), ("downgrade_by_card", (did, rows, q)), ("card_rows_for", (rows, q)), ("rows_of_card", (card,)), ("agree_with_plan", (did, plan)), ("plain_of", (did,)), ("still_reading", (did,)), ("their_asks", ({"rows": rows},)),
                        ("did_from_turn", (some(lambda: part(asked=near, quote=near, status=lambda: few("set", "waiting", "not_placed", "x"), why=lambda: few("", "Not possible: x", None)), 3),))):
            yield D, fn, arg, {}
        reply = text(12)
        yield G, "check", (reply, part(did_this_turn=lambda: did, plan=lambda: {"elements": num()}, words=near)), {"conversation": few([], [{"role": "user", "content": near()}], None)}
        yield G, "without_internal", (reply,), {}
        facts = part(what_happens=lambda: few("nothing starts: no", "a new run is on the card; it has not started", "a second look; has not started", ""), cannot_at_a_spot=lambda: few(None, {"nothing_starts": few(True, False)}, "x"), applied=lambda: rows, flow_limit=near, marks_not_used=lambda: few("", 2))
        yield C, "own_check", (reply, facts), {}
        yield C, "did_of", (facts,), {}


def run(part):
    return same(turns(part) if isinstance(part, str) else points(part))


if __name__ == "__main__":
    # every code point up to `whole`, every `step`th past it (long runs of letters under one rule)
    whole, step, seeds = (0x32400, 16, 40) if os.environ.get("FULL") else (0x3400, 211, 8)
    cps = [c for c in range(0x110000) if c < whole or c % step == 0]
    n, bad = 0, []
    with get_context("fork").Pool(2) as pool:
        for k, b in pool.imap_unordered(run, [f"seed {i}" for i in range(seeds)] + [cps[i:i + 1000] for i in range(0, len(cps), 1000)]):
            n += k
            bad += b
    print(n, "calls compared,", len(bad), "differ")
    for b in bad[:6]:
        print(b)
    sys.exit(1 if bad else 0)
PY
