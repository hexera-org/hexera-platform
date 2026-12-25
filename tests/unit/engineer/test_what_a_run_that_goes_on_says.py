# Responsibility: Verify that every line a run says of a lost machine is one the page shows (contracts/narration.plain leaves the others out).
# Boundaries: the words only; that they are said is test_a_build_goes_on.py's and tests/integration/test_a_run_goes_on.py's.
from __future__ import annotations

import pytest

from meshpipeline.application import run_goes_on as RUN
from meshpipeline.contracts import ended_twice as ET
from meshpipeline.contracts import narration as N
from meshpipeline.engineer import goes_on as GO
from meshpipeline.engines.fea_engineer import EngineerJob

OPUS_STEPS = [GO.MEASURING, GO.BUILDING, GO.ASKING, GO.COMPARING, GO.CHECKING, GO.SOLVING, GO.WRITING, GO.WRITING_MESH]
ALL_FILES = EngineerJob().other_files("b1/mesh.msh", {"controls": [{"op": "exports", "formats": ["unv"]}]})


@pytest.mark.parametrize("line", [
    RUN.STARTS_AGAIN, *[line.format(what=w) for line in (GO.LINE, GO.BACK_LINE) for w in (GO.FINISHED, GO.LAST_STEP)],
    *[GO.TWICE_LINE.format(step=s) for s in OPUS_STEPS], *[ET.SAID.format(step=s) for s in ET.STEPS.values()],
    GO.ONLY_THE_MESH_SAID.format(files=", ".join(ALL_FILES[:-1]) + " and " + ALL_FILES[-1])])
def test_the_page_shows_it(line):
    assert N.plain(line) == line


def test_a_mesh_with_no_other_files_leaves_none_out():
    assert len(ALL_FILES) == 3 and len(EngineerJob().other_files("b1/mesh.msh", {})) == 2
