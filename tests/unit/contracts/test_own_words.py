# Responsibility: Verify that the warnings of libraries are never taken for a program's own last words, on every route that tells them.
# Boundaries: text and small files only.
# Collaborates with: contracts/own_words.py, tests/unit/engines/test_every_program_forced*.py (the same in whole runs).
from __future__ import annotations

from types import SimpleNamespace

from meshpipeline.contracts.own_words import own_words

WARNS = ("/usr/lib/python3.12/site-packages/meshpipeline/engines/bodyfit/internal_mesh.py:1064: PyVistaDeprecationWarning: "
         "This filter is deprecated. Use `select_interior_points` instead.\n"
         "  sel = pv.PolyData(pts).select_enclosed_points(shell, tolerance=1e-9, check_surface=False)\n")
OWN = "Info    : Tetrahedrizing 812 nodes...\n"


def test_only_the_warning_and_its_line_of_source_go():
    assert own_words(OWN + WARNS) == OWN and own_words(WARNS + OWN) == OWN and own_words(WARNS) == ""
    assert own_words(WARNS.splitlines(keepends=True)[0] + OWN) == OWN                 # (a warning with no source to show)
    kept = "Traceback (most recent call last):\n  File \"a.py\", line 3, in f\n    g()\nValueError: no room\n"
    assert own_words(kept) == kept and own_words("--> FOAM Warning : in cell 7\n  at (1 2 3)\n") == "--> FOAM Warning : in cell 7\n  at (1 2 3)\n"


def test_no_route_tells_a_warning_as_the_last_a_program_wrote(tmp_path):
    from meshpipeline.engineer.routes import base
    from meshpipeline.engines import checkmesh_validity as CV
    from meshpipeline.engines.bodyfit import runner as BR
    from meshpipeline.engines.netgen import runner as NR
    from meshpipeline.engines.snappy import stages as ST
    log = tmp_path / "log"
    log.write_text(OWN + WARNS)
    said = [base.ended("The mesher", -9, log), base.ended("The mesher", 1, log), BR._last_said(log, 0), NR._last_line(log), ST.last_words(OWN + WARNS),
            CV.ended_words(SimpleNamespace(returncode=-9, stdout=OWN + WARNS, stderr=""), "gmshToFoam")]
    assert all("812 nodes" in s and "Deprecation" not in s and "select_enclosed" not in s for s in said), said
    log.write_text(WARNS)
    assert BR._last_said(log, 0) == "" and "only warnings" in base.ended("The mesher", -9, log)
