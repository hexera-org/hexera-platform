# Responsibility: The faceted-STEP census and reader scan a file in time linear in its size, however its lists are left open.
from __future__ import annotations

import time

from meshpipeline.cad.ingest import step_facets


def test_an_unclosed_loop_list_repeated_costs_linear_time(tmp_path):
    p = tmp_path / "open.step"
    p.write_bytes(b"ISO-10303-21;\nDATA;\n" + b"#1=EDGE_LOOP('',(#2,#3" * 300_000 + b";\n")
    t0 = time.time()
    c = step_facets.census(p)
    assert time.time() - t0 < 5
    assert c.loops == 0


def test_closed_loops_are_still_counted(tmp_path):
    p = tmp_path / "ok.step"
    p.write_bytes(b"DATA;\n#1=EDGE_LOOP('',(#2,#3,#4));\n#5=POLY_LOOP('',(#6,#7,#8,#9));\n")
    c = step_facets.census(p)
    assert c.loops == 2 and c.triangle_loops == 1
