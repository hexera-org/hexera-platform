"""CI hands the unit tests out in parts, any files together: two of one name in folders that are no packages cannot be loaded
by one pytest, and the whole part of the suite ends there (23 Dec: 1 part of 8, no test of it run)."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

UNIT = Path(__file__).resolve().parents[1]


def test_no_two_unit_test_files_share_a_name():
    named = defaultdict(list)
    for p in UNIT.rglob("test_*.py"):
        if not (p.parent / "__init__.py").exists():
            named[p.name].append(str(p.relative_to(UNIT)))
    assert not {n: sorted(at) for n, at in named.items() if len(at) > 1}
