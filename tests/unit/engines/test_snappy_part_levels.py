# Responsibility: Verify the flow route's labelled surface of a staged upload's named parts (engines/snappy/part_levels.surface_of): Part_k is the k-th non-empty solid in the file's order, in millimetres, as cad/part_words reads it.
# Boundaries: pure; no model, no mesher.
from __future__ import annotations

from meshpipeline.cad import part_words as PW
from meshpipeline.engines.snappy import part_levels as PL

TRI = [((0.0, 0.0, 0.0), (0.01, 0.0, 0.0), (0.0, 0.01, 0.0))]


def test_the_parts_are_the_files_named_solids_in_order():
    surface, record, by_id = PL.surface_of({"fins": TRI, "empty": [], "duct": TRI})
    assert by_id == {"Part_1": "fins", "Part_2": "duct"}
    assert surface.names == ["Part_1_Face_1", "Part_2_Face_1"] and len(surface.tris) == 2
    assert abs(float(surface.xyz.max()) - 10.0) < 1e-9          # millimetres
    table = PW.part_table(record, surface)
    assert [r["name"] for r in table] == ["fins", "duct"]
