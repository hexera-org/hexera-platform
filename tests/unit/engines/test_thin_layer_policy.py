# Responsibility: Verify the thin-feature layer policy - classification to per-region layer
# counts, the authored dict fragments, and the pinned no-thin-features regression.
# Boundaries: the policy and the dict this system authors; the mesher's response is the
# validation campaign's subject (rig-gated).
from __future__ import annotations

import numpy as np

from meshpipeline.cad.thin_features import ThinFeatureField
from meshpipeline.engines.snappy import snappy_runner as R

# a recommendation exactly as recommend_refinement shapes it, with easy numbers:
# base_cell 1/24, level 2 -> intended wall cell 1/96 ~ 0.0104 m
REC = {"base_cell": 1.0 / 24, "surface_level": (2, 2), "afford_level": 3,
       "feature_level": 3, "feature_level_true": 3, "budget_capped": False,
       "distance_bands": [(0.0625, 2), (0.25, 1)], "resolve_feature_angle": 35.0,
       "min_feature": 0.001, "surface_area": 1.0, "cells_across_min_feature": 8}
STRATEGY = {"n_layers": 5, "last_layer_rel": 0.35, "max_cells": 2_000_000}


def field_of(thickness, sharp=None):
    t = np.asarray(thickness, dtype=float)
    return ThinFeatureField(
        thickness_m=t,
        sharp=np.asarray(sharp, dtype=bool) if sharp is not None else np.zeros(len(t), bool),
        area_m2=np.ones(len(t)), measured=True)


def mixed_field(n_normal=90, n_thin=6, n_razor=4):
    # 0.03 sits between razor_below (~0.0104) and thin_below (~0.052); 0.005 under razor_below
    return field_of([np.inf] * n_normal + [0.03] * n_thin + [0.005] * n_razor)


# -- the plan-independent scale ---------------------------------------------------------------


# -- counts and the ladder --------------------------------------------------------------------


# -- policy planning --------------------------------------------------------------------------


# -- reconcile against what was actually staged -----------------------------------------------


# -- the authored artefacts -------------------------------------------------------------------


def _workspace(tmp_path):
    (tmp_path / "system").mkdir(parents=True, exist_ok=True)
    return tmp_path


ANALYSIS = {"bbox_min": [0.0, 0.0, 0.0], "bbox_max": [1.0, 1.0, 1.0],
            "extent": [1.0, 1.0, 1.0], "diag": 1.7320508, "L": 1.0,
            "surface_area": 6.0, "min_feature": 0.05, "curvature_hi": 0.05}


def test_escalated_overrides_reach_the_dict(tmp_path):
    ws = _workspace(tmp_path)
    R.render_snappy_case(
        ws, surface_name="body", feature_file="body.eMesh", analysis=ANALYSIS,
        recommendation=REC, domain_min=[-4, -3, -3], domain_max=[7, 4, 4],
        strategy=STRATEGY, surface_regions=["body", "body_razor"],
        layer_counts={"body": 5, "body_razor": 0},
        layer_overrides={"min_thickness_rel": 0.01, "max_thickness_to_medial": 0.3})
    text = (ws / "system" / "snappyHexMeshDict").read_text()
    assert "body { nSurfaceLayers 5; }" in text
    assert "body_razor { nSurfaceLayers 0; }" in text
    assert "minThickness 0.01;" in text
    assert "maxThicknessToMedialRatio 0.3;" in text
    assert "addLayers true;" in text, "one region still requests layers"


def test_an_all_zero_count_table_turns_the_layer_stage_off(tmp_path):
    ws = _workspace(tmp_path)
    R.render_snappy_case(
        ws, surface_name="body", feature_file="body.eMesh", analysis=ANALYSIS,
        recommendation=REC, domain_min=[-4, -3, -3], domain_max=[7, 4, 4],
        strategy=STRATEGY, layer_counts={"body": 0})
    assert "addLayers false;" in (ws / "system" / "snappyHexMeshDict").read_text()


# -- THE REGRESSION PIN: no thin features -> byte-identical authored case ---------------------

GOLDEN_SNAPPY_DICT = (
    'FoamFile{ version 2.0; format ascii; class dictionary; object snappyHexMeshDict; }\n'
    '\ncastellatedMesh true; snap true; addLayers true;\n'
    'geometry { body.stl { type triSurfaceMesh; name body; } }\n'
    'castellatedMeshControls { maxLocalCells 2000000; maxGlobalCells 2000000; minRefinementCells 10;\n'
    '  maxLoadUnbalance 0.10; nCellsBetweenLevels 3; features ( { file "body.eMesh"; level 5; } );\n'
    '  refinementSurfaces { body { level (4 4); } } resolveFeatureAngle 35;\n'
    '  refinementRegions { body { mode distance; levels ((0.0625 4) (0.25 3)); } }\n'
    '  locationInMesh (-3.78 -2.86 -2.86); allowFreeStandingZoneFaces true; }\n'
    'snapControls { nSmoothPatch 3; tolerance 2.0; nSolveIter 50; nRelaxIter 8; nFeatureSnapIter 15;\n'
    '  implicitFeatureSnap false; explicitFeatureSnap true; multiRegionFeatureSnap false; }\n'
    'addLayersControls { relativeSizes true; layers { body { nSurfaceLayers 5; } }\n'
    '  expansionRatio 1.2; finalLayerThickness 0.35; minThickness 0.05; nGrow 0; featureAngle 130;\n'
    '  slipFeatureAngle 30; nRelaxIter 8; nSmoothSurfaceNormals 2; nSmoothNormals 3; nSmoothThickness 10;\n'
    '  maxFaceThicknessRatio 0.5; maxThicknessToMedialRatio 0.5; minMedialAxisAngle 90;\n'
    '  layerTerminationAngle -180;\n'
    '  nBufferCellsNoExtrude 0; nLayerIter 50; nRelaxedIter 0; }\n'
    'meshQualityControls { maxNonOrtho 65; maxBoundarySkewness 20; maxInternalSkewness 4; maxConcave 80;\n'
    '  minVol 1e-13; minTetQuality 1e-13; minArea -1; minTwist 0.02; minDeterminant 0.001;\n'
    '  minFaceWeight 0.02; minVolRatio 0.01; minTriangleTwist -1; nSmoothScale 4; errorReduction 0.75;\n'
    '  relaxed { maxNonOrtho 68; maxInternalSkewness 4; minTetQuality -1e30; } }\n'
    'mergeTolerance 1e-6; debug 0;\n')


def test_no_thin_features_authors_the_byte_identical_historical_dict(tmp_path):
    # Captured from the renderer BEFORE the thin-feature layer policy existed (fixed inputs).
    # A geometry with no thin features - policy None, no counts, no overrides - must author
    # EXACTLY this case: the policy is an addition at thin features, never a drift elsewhere.
    # Re-captured once when the background grid became cubic (snappy_runner.background_grid):
    # the 11 x 7 x 7 box was 82 x 83 x 83 (cells 1.6x longer along x) at level 3; it is now
    # 66 x 42 x 42 cubic cells at level 4 - the same 0.0104 wall cell the recommender intends,
    # on every axis instead of only two. And once more when layerTerminationAngle -180 joined the
    # layer controls (snappy_runner.LAYER_TERMINATION_ANGLE): a setting every case gets, measured
    # to keep layers snappy used to drop before any quality check had looked at them - and when
    # "balanced" split its bars by stage (snappy_runner.balanced_quality): the snap keeps the tet
    # check, the layer stage relaxes it from its first iteration.
    ws = _workspace(tmp_path)
    summary = R.render_snappy_case(
        ws, surface_name="body", feature_file="body.eMesh", analysis=ANALYSIS,
        recommendation=REC, domain_min=[-4.0, -3.0, -3.0], domain_max=[7.0, 4.0, 4.0],
        strategy=STRATEGY)
    assert (ws / "system" / "snappyHexMeshDict").read_text() == GOLDEN_SNAPPY_DICT
    assert summary == {"divisions": [66, 42, 42], "surface_level": [4, 4], "feature_level": 5,
                       "location_in_mesh": [-3.78, -2.86, -2.86], "max_cells": 2000000,
                       "n_layers": 5, "domain_min": [-4.0, -3.0, -3.0],
                       "domain_max": [7.0, 4.0, 4.0]}, (
        "the no-policy summary carries exactly the historical keys - no layer_counts leak")
