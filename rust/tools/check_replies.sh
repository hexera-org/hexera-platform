#!/usr/bin/env bash
# rust/reply-rules-rs, rust/step-ack-rs and rust/conditions-reply-rs guard the sentences the intake's model writes and read
# what an answer was taken as. Every code point c is put inside and beside the words that decide, and random conversations,
# plans and replies made of the modules' own words are read whole. The originals and the built ports must agree on each.
# Seconds; FULL=1 reads every assigned code point and more random texts (about two minutes).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import logging
import os
import random
import re
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/reply-rules-rs/python", "rust/step-ack-rs/python", "rust/conditions-reply-rs/python"]
logging.disable(50)
import conditions_reply_rs
import reply_rules_rs
import step_ack_rs
from meshpipeline.agents.intake import conditions_reply as C
from meshpipeline.agents.intake import flow as F
from meshpipeline.agents.intake import reply_rules as RR
from meshpipeline.agents.intake import step_ack as S
from meshpipeline.application import geometry_confirmation as GC
from meshpipeline.application import purpose_map as PM
from meshpipeline.contracts import flow_conditions as FC

PORT = {RR: reply_rules_rs, S: step_ack_rs, C: conditions_reply_rs}


def same(calls):
    n, bad = 0, []
    for mod, fn, arg, kw in calls:
        n, got = n + 1, []
        for m in (mod, PORT[mod]):
            try:
                got.append(repr(getattr(m, fn)(*arg, **kw)))
            except Exception as e:  # noqa: BLE001 - the error is part of the answer
                got.append(f"{type(e).__name__}: {e}")
        if got[0] != got[1] and not (fn == "numbers" and eval(got[0]) == eval(got[1])):
            bad.append((mod.__name__[-16:], fn, str(arg)[:400], str(kw), *got))
    return n, bad


ACK = S.facts("purpose", words="x", route="flow", flow="external")
STATIC = S.facts("analysis", words="x", analysis="static", analysis_label="Static stress")
TAKEN = {"how": "typed", "taken": {"fluid": "air at 20 °C", "speed": "40 m/s", "wall": "wall functions"}, "from_their_words": ["speed"],
         "not_taken": [{"words": "35 °C", "why": "temperature"}], "sizing": ""}
PLAN = FC.sentence("air at 20 °C", "40 m/s", "functions", internal=False)


def points(part):
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        say = lambda t: [{"role": "user", "content": t}]
        yield RR, "numbers", (f"4{c}5 1,{c}20 {c}",), {}
        yield RR, "cites_a_rule", (f"{c}NOTE-1{c}, A{c}-2",), {}
        yield RR, "is_banned", (f"{c}as an a{c}",), {}
        yield RR, "is_filler", (f"not{c}ed got{c}it {c}noted{c}",), {}
        yield S, "check", (f"A CFD{c}mesh {c}around the part{c}, no {c}hell", ACK), {}
        yield S, "check", (f"stat{c}c stress{c}modal", STATIC), {}
        yield S, "before_stage_line", (f"GEOMETRY CHECK (drawing your part): {c}x{c}", "Ok."), {}
        yield C, "check", (f"A{c}r at 20 °C, 40{c}m/s, wall{c}functions, not 35{c}", TAKEN), {}
        yield C, "check", (f"air at 20 °C, 40 m/s, {c}wall functions, 35 isn{c}t{c}", TAKEN), {}
        yield C, "facts", (say(f"3{c}5 °{c}C,{c}4{c}0 m/s an{c} {c}7{c}"), PLAN), {"first_plan": True}
        yield C, "facts", (say(f"a{c}r, 2{c}m/s with 9{c}"), PLAN), {"first_plan": True}


def words(*mods):
    """The words of the modules' own patterns, each spelled one way."""
    out = set()
    for mod in mods:
        for rx in vars(mod).values():
            for one in (rx.values() if isinstance(rx, dict) else [rx]):
                if isinstance(one, re.Pattern):
                    out |= set(re.findall(r"[a-z]{2,}", re.sub(r"\\[a-z]|\(\?[:!=<]+", " ", one.pattern)))
    return sorted(out)


def fuzz(seed):
    r = random.Random(seed)
    few = lambda *a: r.choice(a)
    cond = words(FC) + ["20 °C", "40 m/s", "2,5 m/s", "air", "water", "68 °F", "293.15 K", "90 km/h", ",", ";", "and", "with", "but", "40", "wall functions", "resolve the wall", "y+ 1", "y+ 30", "degrees", "at", "fine", "?"] * 3
    said = words(S, C, RR) + ["CFD", "FEA", "shell", "mesh", "through the part", "around the part", "static stress", "modal", "20 °C", "40 m/s", "wall functions", "a resolved wall", "air", "water", "not", ".", ",", "3", "?", "NOTE-1"] * 2
    text = lambda ws, k: " ".join(r.choice(ws) for _ in range(r.randint(1, k)))
    asks = [F.conditions_question([]), PM.ANALYSIS_QUESTION, GC.CONFIRMED_MARK + " " + GC.FEA_LEAD + ", x.", "plan\n\n" + F.plan_line(), "hello"]
    users = ["ok", "go", "Static stress", "modal please", "fatigue", F.stage_continue(), F.CONDITIONS_CHOICES[1][1], "", GC.CONFIRMED_MARK + " x; the fluid flows through it.", GC.CONFIRMED_MARK + " " + GC.FEA_LEAD + ", x.", "what is modal?"]
    files = (None, {}, {"meshed_as": "shell"}, {"meshed_as": "shell", "no_closed_solid": True, "surface_reading": "é"}, {"meshed_as": "solid"})
    for _ in range(2500):
        msgs = [few({"role": "assistant", "content": few(*asks)}, {"role": "user", "content": few(text(cond, 6), few(*users))}) for _ in range(r.randint(0, 5))] + [{"role": "user", "content": few(text(cond, 7), text(cond, 3), few(*users))}]
        plan = FC.sentence(few("air at 20 °C", "water at 20 °C", "oil", text(cond, 2)), few("40 m/s", "2,5 m/s", text(cond, 2)), few("functions", "resolved"), internal=few(True, False), wall_said=few(True, False)) + few("", f" {FC.ACCEPTED_LEAD} the fluid.", f" {FC.ACCEPTED_LEAD} the fluid, its speed and the wall treatment.")
        first = {"first_plan": few(True, False)}
        yield C, "how_given", (msgs,), first
        yield C, "facts", (msgs, plan), first
        f = C.facts(msgs, plan, **first)
        a = S.facts(few("purpose", "purpose", "flow_kind", "analysis"), words=text(said, 6), route=few("flow", "fea", "electronics", ""), flow=few("internal", "external", ""), analysis=few("static", "modal", "thermal", ""), analysis_label=few("", "Static stress"), the_file=few(*files))
        yield S, "analysis_facts", (msgs, {"request_txt": few("static stress", "a vibration (modal) analysis, fatigue", text(said, 5))}), {}
        for mod, fact in ((S, a), (C, f)):
            if fact is None:
                continue
            own = fact["plain_version_that_is_exactly_right"]
            ws = own.split(" ")
            ws[r.randrange(len(ws))] = r.choice(said)
            for reply in (text(said, 8), own, " ".join(ws), own + " " + r.choice(said)):
                yield mod, "check", (reply, fact), {}
            yield mod, "plain", (fact,), {}
            yield mod, "messages_for", (fact,), {}


def run(part):
    return same(fuzz(part) if isinstance(part, str) else points(part))


if __name__ == "__main__":
    # every code point up to `whole`, every `step`th past it (long runs of letters under one rule)
    whole, step, seeds = (0x32400, 16, 20) if os.environ.get("FULL") else (0x3400, 97, 5)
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
