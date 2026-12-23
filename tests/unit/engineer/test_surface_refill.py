# Responsibility: a closed triangle surface that crosses itself at a spot is cut out and closed again there only
#   (engineer/surface_refill), on small shapes made here.
from __future__ import annotations

import numpy as np

from meshpipeline.engineer import surface_refill as RF
from meshpipeline.engineer import surface_remesh as SR


def ball(n: int = 24) -> tuple[np.ndarray, np.ndarray]:
    """A round ball of radius 10: rings of n points between two poles."""
    a = np.linspace(0, np.pi, n // 2 + 1)[1:-1]
    b = np.linspace(0, 2 * np.pi, n, endpoint=False)
    p = [[0, 0, 10.0]] + [[10 * np.sin(u) * np.cos(v), 10 * np.sin(u) * np.sin(v), 10 * np.cos(u)] for u in a for v in b]
    p.append([0, 0, -10.0])
    t = [[0, 1 + j, 1 + (j + 1) % n] for j in range(n)]
    for i in range(len(a) - 1):
        for j in range(n):
            q, r = 1 + i * n + j, 1 + i * n + (j + 1) % n
            t += [[q, q + n, r + n], [q, r + n, r]]
    s = 1 + (len(a) - 1) * n
    t += [[s + j, len(p) - 1, s + (j + 1) % n] for j in range(n)]
    return np.array(p), np.array(t)


def test_a_spot_pushed_through_the_far_side_is_cut_out_and_closed():
    p, t = ball(40)
    p[:, 2] *= 0.1                                            # a lens 2 mm thick
    was = SR.volume(p, t)
    at = int(np.argmin(np.linalg.norm(p - [4.0, 0, 0.9], axis=1)))
    p[at, 2] = -1.5                                           # one point through its other side
    assert len(RF.crossing_pairs(p, t)) > 0
    face = np.arange(len(t))
    t2, f2, did = RF.mend(p, t, face)
    assert did["left"] == 0 and did["spots"] >= 1
    assert SR.closed(t2) and len(RF.crossing_pairs(p, t2)) == 0
    assert abs(SR.volume(p, t2) / was - 1) < 0.03
    assert len(f2) == len(t2)
    # everything away from the two spots is as it was
    same = {tuple(x) for x in t.tolist()} & {tuple(x) for x in t2.tolist()}
    assert len(same) > 0.8 * len(t)


def test_a_sound_surface_is_left_as_it_is():
    p, t = ball()
    t2, _f, did = RF.mend(p, t, np.zeros(len(t), int))
    assert did == {"spots": 0, "cut_share": 0.0, "left": 0, "slits": []}
    assert (t2 == t).all()


def test_a_surface_that_crosses_itself_all_over_is_not_cut_away():
    p, t = ball()
    p = p + np.random.default_rng(1).normal(0, 6, p.shape)
    t2, _f, did = RF.mend(p, t, np.zeros(len(t), int))
    assert did["left"] > 0 and did["cut_share"] <= RF.AREA_SHARE
    assert SR.closed(t2) or (t2 == t).all()


def test_a_place_the_volume_mesher_names_is_opened_and_closed_again():
    p, t = ball(40)
    at = p[t[500]].mean(axis=0)
    t2, f2, did = RF.mend_at(p, t, np.zeros(len(t), int), at[None, :])
    assert did["spots"] == 1 and SR.closed(t2) and len(RF.crossing_pairs(p, t2)) == 0
    assert tuple(t[500]) not in {tuple(x) for x in t2.tolist()} and len(f2) == len(t2)


def test_the_place_is_read_from_the_meshers_own_words(tmp_path):
    from meshpipeline.engines.mesher_log import stopped_at

    log = tmp_path / "build.log"
    log.write_text("Info : x\nPLC Error:  A segment and a facet intersect at point (3.59468,-0.0414148,8.2e-05).\n")
    assert stopped_at(log) == [3.59468, -0.0414148, 8.2e-05]
    log.write_text("Error : PLC Error:  A segment and a facet intersect at point\n")
    assert stopped_at(log) is None


def test_after_a_mend_only_the_spots_are_searched_and_the_same_crossings_are_found(monkeypatch):
    rng = np.random.default_rng(7)
    p, t = ball(48)
    p[:, 2] *= 0.1
    for at in ([4.0, 0, 0.9], [-5.0, 2, 0.8], [0.0, -6, 0.8]):
        p[int(np.argmin(np.linalg.norm(p - at, axis=1))), 2] = -1.5
    pairs = RF.crossing_pairs(p, t)
    assert len(pairs) > 6
    for _ in range(6):                          # (some of the crossing triangles cut out, the rest left to cross)
        take = np.zeros(len(t), dtype=bool)
        take[rng.choice(np.unique(pairs), 4, replace=False)] = True
        t2, _f, _n, _done, was = RF._reclose(p, t, np.zeros(len(t), int), take)
        assert (t2[was >= 0] == t[was[was >= 0]]).all() and (was < 0).any()
        searched = []
        every = RF.crossing_pairs
        monkeypatch.setattr(RF, "crossing_pairs", lambda x, u, every=every: (searched.append(len(u)), every(x, u))[1])
        got = RF._pairs_after(p, t2, was, pairs)
        monkeypatch.setattr(RF, "crossing_pairs", every)
        assert np.array_equal(got, RF.crossing_pairs(p, t2)) and searched[0] < len(t2)
