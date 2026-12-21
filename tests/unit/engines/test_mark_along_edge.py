# Responsibility: Pin VER-mark33's reading: a mark asked finer ALONG AN EDGE is read as "along": "edge" by the mark
# reader alone (no word rule), and engines/mesh_requirements.along_edge takes it from that reading only.
# Boundaries: pure - the mark reader's checked answer, no model call, no mesh.
from __future__ import annotations

from meshpipeline.application import mark_intent as MI
from meshpipeline.engines import mesh_requirements as MR


def _ask(**kw) -> dict:
    """A spot 3 mm in radius on the thin end of the wedge (x = 0), half way along it."""
    return {"ordinal": 1, "kind": "finer", "factor": 0.5, "size_mm": None, "center_m": [0.0, 0.001, 0.016],
            "radius_m": 0.003, "faces": [], "picked": False, "words": "", **kw}


def test_the_reader_says_along_an_edge_and_no_word_rule_reads_it_when_no_model_read_them():
    assert MI._one({"kind": "finer", "factor": 0.5, "along": "edge"}, "solid") == {"kind": "finer", "factor": 0.5,
                                                                                   "along": "edge"}
    assert "along" not in MI._one({"kind": "coarser", "factor": 2.0, "along": "edge"}, "solid")
    assert "along" not in MI._one({"kind": "finer", "factor": 0.5, "along": "edge"}, "flow")
    assert "along" not in MI._one({"kind": "finer", "factor": 0.5}, "solid")
    items = [{"mark": 1, "words": "finer along this edge", "where": "a spot", "rules": "finer"}]
    assert '"along": "edge"' in MI.messages(items, route="solid")[0]["content"]
    assert '"along"' not in MI.messages(items, route="shell")[0]["content"]
    assert MR.along_edge(_ask(along="edge"))
    assert not MR.along_edge(_ask()) and not MR.along_edge(_ask(words="finer here"))
    # (fea.md R6, 19 Dec: the `_ALONG` word rule is gone - "along" is the reading's alone; unread, the spot)
    assert not MR.along_edge(_ask(words="make it finer along the trailing edge"))
    assert not MR.along_edge(_ask(words="2 mm on the whole rim", kind="size", size_mm=2.0))
    # the model read the mark and did not say along: its reading stands
    assert not MR.along_edge(_ask(words="finer, not along the edge", understood="Finer at this spot."))
    assert not MR.along_edge(_ask(kind="coarser", factor=2.0, along="edge"))
