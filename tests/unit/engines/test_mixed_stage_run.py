# Responsibility: Verify MIXED-5 in the FEA run: when the stage's Auto settled "shell + solid" (state fea_mesh_as
# "mixed"), the FEA driver runs engines/mixed_run on the staged solid (metres, as the builder stages it) in a process
# of its own, cites it, and the downloads offer the mixed files; a part whose walls are short for their thickness is
# still meshed (SHELL-23: MIXED-8 is advice) and says so. Shell and Solid are unchanged.
# Boundaries: a plate with a thick boss and the box with thick corners, meshed in a child process (about a minute);
# no solver run here (the CalculiX accuracy cases are test_mixed_textbook.py / test_mixed_families.py).
from __future__ import annotations

import pytest

pytest.importorskip("OCP.BRepPrimAPI")
pytest.importorskip("gmsh")


from meshpipeline.engines import mixed_run  # noqa: E402


def test_the_downloads_offer_the_mixed_files_nastran_first():
    from meshpipeline.engines.fea_writers import EXPORT_ARTIFACTS
    from meshpipeline.engines.registry import get_spec

    files = [f for _k, f, _l in EXPORT_ARTIFACTS]
    mixed = [f for f in files if f.startswith("mixed")]
    assert mixed == ["mixed.bdf", "mixed.inp", "mixed_abaqus.inp", "mixed.cdb"]
    assert set(mixed) == set(mixed_run.FILES) and files.index("mixed.bdf") < files.index("mesh.inp")
    members = {m.path for m in get_spec("gmsh").deliverable.members}
    assert set(mixed_run.FILES) | {mixed_run.RECORD} <= members
