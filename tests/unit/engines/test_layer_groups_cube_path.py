# Responsibility: Verify CFDREQ-64 layers on chosen faces hold on the hex core's own columns. Each column is its group's own stack cut at its count, and groups of one count taper to a bare face with every layer instead of a stair of steps.
# Boundaries: pure numpy; no mesher.
from __future__ import annotations

import numpy as np

from meshpipeline.engines.bodyfit import prism_layers as PL

GROUPS = {"layer_groups": [{"id": "C7", "faces": ["F1"], "count": 5, "first_m": 1e-4, "growth": 1.1,
                            "file": "layer_group_1.stl"},
                           {"id": "C8", "faces": ["F3"], "count": 5, "first_m": 1e-4, "growth": 1.3,
                            "file": "layer_group_2.stl"}],
          "layers_rest": 0}


def test_a_column_a_count_lower_keeps_its_groups_own_levels():
    # the stack planned at 0.1 mm growing 1.3 (the fastest group); a group asking 0.1 mm at 1.1 holds its own levels,
    # and a column stepped down to c layers holds the first c of them - the same levels as its full neighbour (before:
    # a count-4 column was squeezed to 0.418 mm against its neighbour's 4th level at 0.464, and the step's cells lay
    # flat on tilted prisms: 395 faces past 70 degrees on the gentle group's border)
    H = PL.stack_heights(0.1, 1.3, 5)
    own = PL.stack_heights(0.1, 1.1, 5)
    s = np.r_[0.0, 0.03, H[1:] / H[-1]]
    st = PL.LayerStack(V=np.zeros((len(s), 3)), T=np.zeros((0, 3), np.int64), D=np.zeros((len(s), 3)), s=s, H=H,
                       layered=np.zeros(0, bool), stepped=True, own=np.tile([0.1, 1.1], (len(s), 1)))
    hz = st.heights(np.arange(len(s)))
    assert np.allclose(hz[0], 0.0)
    assert np.allclose(hz[1], PL.stepped_heights(H, [0.03])[0])          # thinner than one layer: as planned
    for c in range(1, 6):
        row = hz[c + 1]
        assert np.allclose(row[: c + 1], own[: c + 1]) and np.allclose(row[c + 1:], own[c])
    # a group as tall as the stack, or none (first 0), is the planned stack as before
    st.own = np.tile([0.1, 1.3], (len(s), 1))
    assert np.allclose(st.heights(np.arange(len(s))), PL.stepped_heights(H, s))
    st.own = np.zeros((len(s), 2))
    assert np.allclose(st.heights(np.arange(len(s))), PL.stepped_heights(H, s))


def test_one_count_groups_taper_to_a_bare_face_with_every_layer():
    # a box half asked for layers (0.1 mm at 1.1 under a 1.3 stack), half bare: scaled whole, every layered column
    # keeps all 5 layers and its own growth; it comes down over a few cells towards the bare half, never in steps
    from tests.unit.engines.test_bodyfit_stepped_layers import _graded_box
    V, T = _graded_box(power=1.0)
    bare = V[:, 0] > 6.0
    own = np.column_stack([np.where(bare, 0.0, 0.1), np.full(len(V), 1.1)])
    st = PL.build(V, T, first=0.1, growth=1.3, n=5, bare_nodes=bare, own=own)
    live = st.s > 0
    assert live.any() and not live[bare].any()
    assert (st.counts()[live] == 5).all() and int(st.prism_live().sum()) == 5 * int(st.layered.sum())
    hz = st.heights(np.flatnonzero(live))
    dz = np.diff(hz, axis=1)
    assert (dz > 0).all()                                                  # no level collapsed: no step cells
    r = dz[:, 1:] / dz[:, :-1]
    assert (r > 1 - 1e-6).all() and (r < 1.1 + 1e-6).all()                # the group's own growth, or a slower one
    # each column the group's own first layer and count, its growth lowered to its scale
    own_h = PL.stack_heights(0.1, 1.1, 5)
    assert np.allclose(hz, PL.scaled_heights(own_h, st.s[live], PL.profile_table(own_h)))
    # beside the bare half: at most STEP_FOOT of the column, then up by NEIGHBOUR_RATIO a cell at most
    E = PL._edges(T)
    edge_nodes = np.unique(E[bare[E[:, 0]] != bare[E[:, 1]]].ravel())
    edge_nodes = edge_nodes[live[edge_nodes]]
    assert len(edge_nodes) and (st.s[edge_nodes] <= PL.STEP_FOOT + 1e-9).all()


def test_the_taper_is_a_foot_on_the_border_then_the_top_cell_flatness():
    # a row of wall nodes 1 mm apart, the first bare: the border column stands at STEP_FOOT of its stack, the next
    # rises at most TAPER_RISE x its distance from the border, and the third already holds the whole stack
    # (before: 0.15, 0.225, 0.34, 0.51, 0.76 by NEIGHBOUR_RATIO - five wall cells, the first layer thinner all along)
    V = np.c_[np.arange(6.0), np.zeros(6), np.zeros(6)]
    E = np.c_[np.arange(5), np.arange(1, 6)]
    s = np.r_[0.0, np.ones(5)]
    free = np.r_[True, np.zeros(5, bool)]
    rec: dict = {}
    got, band = PL.taper_caps(V, E, s, np.full(6, 0.61) * s, free, rec)
    assert got[1] == PL.STEP_FOOT
    assert abs(got[2] - (PL.STEP_FOOT * 0.61 + PL.TAPER_RISE * 1.0) / 0.61) < 1e-12
    assert np.allclose(got[3:], 1.0) and band.tolist() == [False, True, True, False, False, False]
    assert PL.TAPER_RISE == PL.STEP_BACK_FLAT and rec["taper_columns_capped"] == 2 and rec["taper_border_columns"] == 1
    # a taller stack (0.9 mm) tapers longer: (1 - foot) x height / rise = 1.7 mm, full again 2 mm from the border
    got2, _ = PL.taper_caps(V, E, s, np.full(6, 0.9) * s, free)
    assert got2[2] < got[2] < 1.0 and np.allclose(got2[3:], 1.0)


def test_the_route_reads_each_groups_taper_and_its_border():
    from tests.unit.engines.test_bodyfit_stepped_layers import _graded_box

    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
    V, T = _graded_box(power=1.0)
    on = (V[T][:, :, 0] <= 6.0 + 1e-9).all(axis=1)
    tri_group = np.where(on, 0, -1)
    node_on = np.zeros(len(V), bool)
    node_on[T[on].ravel()] = True
    bare = ~node_on
    own = np.column_stack([np.where(bare, 0.0, 0.1), np.full(len(V), 1.1)])
    rec: dict = {"layer_groups": {"groups": [{"id": "C7", "faces": ["F1"], "count": 5}]}}
    st = PL.build(V, T, first=0.1, growth=1.3, n=5, bare_nodes=bare, own=own, taper_to=bare,
                  rec=rec)
    spec = {"layer_groups": [{"id": "C7", "faces": ["F1"], "count": 5, "first_m": 1e-4, "growth": 1.1,
                              "file": "layer_group_1.stl"}], "layers_rest": 0, "layers_rest_faces": ["F2"]}
    BM.group_taper(spec, st, bare, tri_group, rec)
    row = rec["layer_groups"]["groups"][0]
    assert row["border"] == [{"group": "rest", "faces": ["F2"], "count": 0}]
    assert row["taper_nodes"] > 0 and row["taper_mm"] > 0
    # the thinnest first layer is the foot's (STEP_FOOT of the stack in as many even layers), the thickest at most the asked
    foot = PL.STEP_FOOT * PL.stack_heights(0.1, 1.1, 5)[-1] / 5
    assert 0 < row["first_min_mm"] <= foot + 1e-6 and row["first_max_mm"] <= 0.1 + 1e-9
    assert rec["layer_groups"]["taper_rule"] == "CFDREQ-64" and rec["layer_groups"]["taper_rise"] == PL.TAPER_RISE
