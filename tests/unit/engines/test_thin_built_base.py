# Responsibility: Verify CFDREQ-49: snappyHexMesh's thin bands are priced at the highest band cost measured on its own meshes.
# Boundaries: engines/thin_body's own numbers; no mesher runs.
from __future__ import annotations

from meshpipeline.engines import thin_body as TB

# (planned band cells, built cells less the same body without bands): the lab's snappyHexMesh meshes and the
# aircraft's two attempts of 30 Nov (attempt 2 less attempt 1)
SNAPPY_BANDS_MEASURED = {"00111789": (717_946, 517_693), "00046824": (1_988_144, 1_649_461),
                         "00054680": (1_220_895, 1_217_411), "00116175": (1_919_454, 2_180_472),
                         "00049962": (5_996_349 - 1_228_838, 8_491_418 - 2_786_596),
                         "aircraft": (6_260_000 - 1_580_000, 8_726_958 - 4_883_554)}


def test_snappy_bands_are_priced_at_the_highest_measured_cost():
    ratios = [built / planned for planned, built in SNAPPY_BANDS_MEASURED.values()]
    assert max(ratios) <= TB.SNAPPY_BAND_SCALE < max(ratios) + 0.05
    assert TB.SNAPPY_BAND_SCALE < TB.CFMESH_BAND_SCALE
