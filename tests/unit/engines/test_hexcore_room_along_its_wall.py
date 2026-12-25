# Responsibility: the cells along the wall of a room left out of an external mesh go with the room (enclosed_air._sides).
from __future__ import annotations

import numpy as np

from meshpipeline.engines.bodyfit import enclosed_air as EA


def test_the_cells_on_a_rooms_wall_go_with_the_room_and_the_neck_stays_outside():
    # a channel of cells 0..9 (0-4 outside, 5-9 room) and under each a wall cell 10..19 joined to it and to its neighbour
    a = np.r_[np.arange(9), np.arange(10), np.arange(10, 19)]
    b = np.r_[np.arange(1, 10), np.arange(10, 20), np.arange(11, 20)]
    room = np.zeros(20, bool)
    room[5:10] = True
    sure = np.arange(20) < 10
    assert np.flatnonzero(EA._sides(a, b, room, sure)).tolist() == [5, 6, 7, 8, 9, 15, 16, 17, 18, 19]
    # two wall cells deep: each takes the side it is nearest to, and one no cell reaches stays
    a2, b2 = np.r_[a, np.arange(10, 20)], np.r_[b, np.arange(20, 30)]
    got = EA._sides(a2, b2, np.r_[room, np.zeros(11, bool)], np.r_[sure, np.zeros(11, bool)])
    assert np.flatnonzero(got).tolist() == [5, 6, 7, 8, 9, *range(15, 20), *range(25, 30)]


def test_a_cell_both_sides_reach_at_once_stays_outside():
    got = EA._sides(np.array([0, 1]), np.array([1, 2]), np.array([False, False, True]), np.array([True, False, True]))
    assert got.tolist() == [False, False, True]
