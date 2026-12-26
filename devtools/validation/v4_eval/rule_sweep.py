#!/usr/bin/env python3
# Responsibility: Re-score a finished wave under alternative definitions of "clean", without re-running it.
# Owns: the candidate rules (`RULES`), the consistent input/output application of one rule, and the table.
# Boundaries: it reads rows only (`*/shard-*/rows.jsonl`), never meshes and never writes to a run. It is a
#             QUESTION, not the scoreboard: `report.py` / `subset_compare.py` remain the only verdict of record.
"""What would the headline be if "clean" meant something else?

    python devtools/validation/v4_eval/rule_sweep.py <run out dir> [--dev-name dev_v5] [--clean-name clean_v5]

The target mesher (`product_fea`, owner rule 2) decides clean today, and on blockers_109 it TIMED OUT on 69 of 88
calls - so a large block of files is scored on the clock rather than on the geometry. This prints, for each
candidate rule, the headline it would produce WITH THE SAME RULE APPLIED TO THE INPUT, because a looser output rule
alone would quietly shrink the denominator instead of repairing anything. Clean-control regressions are counted
under each rule too: a rule that raises the headline and breaks a clean control is not a candidate.

Measured on 2026-12-22 (blockers_109, commit 2d3d5732a, production $5 budget): A 10 of 72 (14%),
D 25 of 68 (37%), B 12 of 86 (14%), C 22 of 55 (40%), every one with 0 clean-control regressions.
"""
from __future__ import annotations

import argparse
import glob
import json
from pathlib import Path
from typing import Any

#: a member result counts as a pass only on this exact status; "timeout/..." and "crashed/..." never do
MEMBER_OK = "pass"


def _passed(status: Any) -> bool:
    return str(status) == MEMBER_OK


def _timed_out(status: Any) -> bool:
    return str(status).startswith("timeout")


def members(row: dict, side: str) -> tuple[dict, str, dict]:
    """The side's (panel + diagnostics) members, the target's status, and every member that ANSWERED (a timeout is
    not an answer: it is the absence of one)."""
    m = dict(row.get(f"{side}_panel") or {})
    m.update(row.get(f"{side}_diagnostics") or {})
    target = str(row.get(f"{side}_target"))
    answered = {k: v for k, v in {**m, "product_fea": target}.items() if not _timed_out(v)}
    return m, target, answered


def clean_under(row: dict, side: str, rule: str) -> bool:
    """Is this side of the file clean under `rule`? Layer 1 (validity) binds under EVERY rule: a mesh-invalid
    output is the one hard floor (CRS rule 3) and no mesher vote may override it."""
    if not row.get(f"{side}_valid"):
        return False
    m, target, answered = members(row, side)
    if rule == "A":
        return _passed(target)
    if rule == "D":
        return _passed(target) or (_timed_out(target) and _passed(m.get("gmsh_prod")))
    if rule == "F":
        return _passed(target) or (_timed_out(target) and bool(answered) and all(_passed(v) for v in answered.values()))
    if rule == "B":
        return bool(answered) and sum(_passed(v) for v in answered.values()) * 2 > len(answered)
    if rule == "C":
        return _passed(target) or any(_passed(v) for v in m.values())
    if rule == "E":
        return bool(answered) and all(_passed(v) for v in answered.values()) and _passed(target)
    raise SystemExit(f"unknown rule {rule}")


RULES = {
    "A": "target passes (today's rule, owner 2026-12-05)",
    "D": "target passes, or it timed out while the production proxy passed",
    "F": "target passes, or it timed out and every mesher that answered passed",
    "B": "most meshers that answered pass",
    "C": "any mesher passes",
    "E": "every mesher passes (portable mode)",
}


def same_part(row: dict) -> bool:
    """The verifier wins over the metrics (CRS rule 3); with no verdict, the metrics decide."""
    v = row.get("verifier")
    if isinstance(v, dict) and v.get("verdict"):
        return str(v["verdict"]) == "same_part"
    sp = row.get("same_part")
    return bool(sp and sp.get("verdict") == MEMBER_OK)


def load(out_dir: Path, group: str) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for f in glob.glob(f"{out_dir}/*{group}*/shard-*/rows.jsonl"):
        for line in Path(f).read_text().splitlines():
            if not line.startswith("{"):
                continue
            row = json.loads(line)
            if row.get("arm") == "v5":
                rows[str(row.get("sha256", ""))[:12]] = row
    return rows


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("out", type=Path, help="a finished side's out/ directory")
    p.add_argument("--dev-name", default="dev_v5")
    p.add_argument("--clean-name", default="clean_v5")
    a = p.parse_args(argv)

    dev, control = load(a.out, a.dev_name), load(a.out, a.clean_name)
    if not dev:
        raise SystemExit(f"no v5 dev rows under {a.out}")
    conclusive = [r for r in dev.values() if not r.get("inconclusive")]
    print(f"{a.out}\n{len(conclusive)} conclusive dev rows, {len(control)} clean-control rows\n")
    print(f"{'rule':<5}{'input clean':>12}{'broken':>8}{'repaired':>10}{'rate':>7}{'control regressions':>21}   what it means")
    for rule, text in RULES.items():
        broken = [r for r in conclusive if not clean_under(r, "in", rule)]
        repaired = [r for r in broken if clean_under(r, "out", rule) and same_part(r)]
        regressions = [r for r in control.values()
                       if clean_under(r, "in", rule) and not clean_under(r, "out", rule)]
        rate = f"{100 * len(repaired) / len(broken):.0f}%" if broken else "-"
        print(f"{rule:<5}{len(conclusive) - len(broken):>12}{len(broken):>8}{len(repaired):>10}{rate:>7}"
              f"{len(regressions):>21}   {text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
