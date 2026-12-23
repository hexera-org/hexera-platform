# Responsibility: Verify that EVERY ROW THE CARD CAN SHOW HAS A REAL BUILD THAT HOLDS IT (tests/card_rows_built.py, the lab's
#   runner): a row, line, limit or count added to a mesher's table (engineer/settable) with no way to read it back off a
#   finished mesh fails here, on the day it is added; and what the runner reads back is right on a mesh made by hand.
# Boundaries: no mesher is run here.
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest
from tests import card_rows_built as LAB
from tests.foam_fixtures import write_volume_polymesh

from meshpipeline.application import card_form as CF
from meshpipeline.engineer import controls as CTL
from meshpipeline.engineer import settable as ST

MESHERS = sorted(ST.MESHERS)
SCENE = {"parts": [{"id": "P1"}], "faces": [{"id": f"F{i}", "parts": ["P1"]} for i in range(1, 7)]}
NAMES = {"outer": ["F1"], "far_end": ["F2"], "narrow": ["F4"], "bores": ["F3", "F4", "F5"]}
HELD = [pytest.param(m, k, id=f"{'-'.join(m)}-{k}") for m in MESHERS for k in LAB.keys(*m) if not LAB.elsewhere(*m, k)]


def test_every_row_of_every_mesher_is_held_by_a_real_build():
    rows = {(m, k) for m in MESHERS for k in LAB.keys(*m)}
    without = sorted(k for m, k in rows if k not in LAB.CHECKS and not LAB.elsewhere(*m, k))
    assert not without, f"no way to read {without} back off a finished mesh: add it to tests/card_rows_built.CHECKS"
    assert set(LAB.CHECKS) <= {k for _m, k in rows}, "a check for a row no mesher has"


@pytest.mark.parametrize(("mesher", "key"), HELD)
def test_the_row_is_on_the_card_and_its_change_is_what_the_run_is_given(mesher, key):
    """The half of a lab row that needs no mesher: it is on the card, is changed there, and the run's record has it."""
    c = LAB.CHECKS[key]
    to = c.to({"domain.split_box": True, "count": 1e5}.get(key, 5.0)) if callable(c.to) else c.to
    given = CTL.in_force(LAB.changed(LAB.Desk(*mesher, SCENE, NAMES), key, to).s["controls"])
    if to is None:
        assert c.start["op"] in [x["op"] for x in given]
    elif c.member:
        assert c.member not in json.dumps(given)
    else:
        assert any(v == to and isinstance(v, bool) == isinstance(to, bool) for x in given for v in x.values()), given


def test_a_value_that_cannot_be_is_refused_by_the_lab_card_too():
    plan = LAB.Desk("gmsh", "", SCENE, NAMES).plan(LAB.CHECKS["elements.order"], None)
    with pytest.raises(CF.RowErrors):
        plan.change("size.base", -1.0)


def test_the_layers_are_read_off_the_cells_themselves(tmp_path, monkeypatch):
    """Four layers rising by 1.4 under equal cells, as boxes one over the other on the wall z = 0."""
    heights = [0.2, 0.28, 0.392, 0.5488, 1.0, 1.0, 1.0]
    n, zs = len(heights), np.concatenate([[0.0], np.cumsum(heights)])
    level = [[4 * i, 4 * i + 1, 4 * i + 2, 4 * i + 3] for i in range(n + 1)]
    sides = [([level[i][j], level[i][(j + 1) % 4], level[i + 1][(j + 1) % 4], level[i + 1][j]], i) for i in range(n) for j in range(4)]
    faces = [*level[1:n], level[0][::-1], level[n], *(f for f, _i in sides)]
    write_volume_polymesh(tmp_path / "case" / "constant" / "polyMesh", SimpleNamespace(
        points=np.array([[x, y, z] for z in zs for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))], float), n_internal=n - 1,
        face_flat=np.concatenate(faces), face_off=np.arange(len(faces) + 1) * 4, neighbour=np.arange(1, n),
        owner=np.array([*range(n - 1), 0, n - 1, *(i for _f, i in sides)]), patch_of=np.array([0] + [1] * (len(faces) - n)),
        patch_names=["wall", "far"]), {"wall": "wall"})
    monkeypatch.setattr(LAB.Built, "wall", property(lambda s: SimpleNamespace(C=np.array([[0.5, 0.5, 0.0]]))))
    b = LAB.Built(SimpleNamespace(applied=[], ok=False), tmp_path, "external")
    got = b.layers()
    assert (got["count"], got["first"], got["growth"]) == (4, pytest.approx(0.2), pytest.approx(1.4))
    assert got["total"] == pytest.approx(sum(heights[:4]))


def test_the_table_has_the_last_verdict_of_a_row(tmp_path):
    rows = [{"mesher": "snappy-external", "row": "growth", "verdict": "IGNORED"},
            {"mesher": "snappy-external", "row": "growth", "verdict": "arrives", "asked": 1.12, "built": 1.1234567, "own": 1.4}]
    (tmp_path / "snappy-external.jsonl").write_text("\n".join(map(json.dumps, rows)))
    assert "| growth | arrives (1.12: 1.123, own 1.4) |" in LAB.table(tmp_path)
