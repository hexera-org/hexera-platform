# Responsibility: A MESH TRAVELS WITHOUT LOSS (22 Dec): every arrangement of its numbers reads back to the very same bytes,
#   whatever the numbers are; a solid's elements put in their travelling order are the same elements facing the same way;
#   and a build's view sent as the mesh travels is the payload the JSON form sends, its part first.
# Boundaries: the server's own reader; the page's is tests/ui/test_mesh_comes_in.py.
from __future__ import annotations

import base64
import gzip
import json
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.api.v1 import mesh_reply as R
from meshpipeline.application.held_payload import Held
from meshpipeline.render import mesh_wire as MW

RNG = np.random.default_rng(7)


def _cells(sizes, points: int) -> np.ndarray:
    return np.concatenate([np.concatenate([[n], RNG.integers(0, points, n)]) for n in sizes]).astype("<u4")


def _tets(n: int, points: int) -> np.ndarray:
    return np.array([RNG.choice(points, 4, replace=False) for _ in range(n)], dtype=np.int64)


ARRAYS = {
    "planes": [RNG.normal(size=901).astype("<f4"), np.array([np.nan, np.inf, -np.inf, 0.0, -0.0, 1e-45], "<f4"),
               np.array([], "<f4"), np.array([-1, 0, 2 ** 31 - 1, -2 ** 31], "<i4")],
    "xyz": [RNG.normal(size=(500, 3)).astype("<f4"), np.array([[-1, 1e30, 0], [1, -1e30, -0.0]], "<f4")],
    "polys": [_cells([4] * 50 + [3, 5, 12, 4, 3], 400), _cells([3], 3), np.array([3, 9, 8, 7, 2, 0, 9], "<u4")],
    "raw": [np.arange(7, dtype=np.uint8)],
    "tets": [_tets(300, 90).astype("<u4")],
}


@pytest.mark.parametrize("code", sorted(MW.CODES))
def test_every_arrangement_reads_back_to_the_same_bytes(code):
    there, back = MW.CODES[code]
    for a in ARRAYS[code]:
        out = there(a.tobytes())
        assert len(out) == MW.length(code, a.nbytes)
        assert back(out) == a.tobytes(), (code, a[:8])


def test_a_solid_in_its_travelling_order_is_the_same_solid():
    pts = RNG.normal(size=(90, 3))
    tets = _tets(300, 90)
    near, order, t = MW.in_order(pts, tets)
    assert sorted(near.tolist()) == list(range(90)) and sorted(order.tolist()) == list(range(300))
    P = pts[near]
    assert np.array_equal(np.sort(near[t], axis=1), np.sort(tets[order], axis=1))      # the same corners

    def volume(p, q):
        a, b, c, d = (p[q[:, k]] for k in range(4))
        return np.einsum("ij,ij->i", np.cross(b - a, c - a), d - a)
    assert np.allclose(volume(P, t), volume(pts, tets[order]))                          # and the same way round
    assert (np.diff(t[:, 0]) >= 0).all() and (t[:, :1] < t[:, 1:]).all()


def _payload(n: int = 3000) -> dict:
    def b64(a):
        return base64.b64encode(np.asarray(a).tobytes()).decode()
    quads = np.concatenate([np.full((n, 1), 4), RNG.integers(0, 2 * n, (n, 4))], axis=1)
    face = {"aspect_ratio_b64": b64(RNG.random(n).astype("<f4")), "cell_faces_b64": b64(RNG.integers(4, 9, 6001).astype("u1"))}
    return {"surface": {"kind": "polymesh", "note": "a long sentence " * 400, "place_index": {"rows": [1]},
                        "quality_fields": {"metrics": {"aspect_ratio": {"limit": 5.0}}, "patches": {"wall": face, "in": {}}},
                        "patches": [{"name": "wall", "points_b64": b64(RNG.random((2 * n, 3)).astype("<f4")),
                                     "polys_b64": b64(quads.astype("<u4"))},
                                    {"name": "in", "positions_b64": b64(RNG.random((400, 9)).astype("<f4"))},
                                    {"name": "tiny", "positions_b64": b64(np.zeros(9, "<f4"))}]}}


async def _body(reply) -> bytes:
    return b"".join([c async for c in reply.body_iterator])


@pytest.mark.anyio
@pytest.mark.parametrize("gz", [True, False])
async def test_the_view_travels_as_the_payload_it_is_and_the_part_goes_first(gz):
    raw = json.dumps(_payload()).encode()

    async def sent(accept: str):
        held = Held(raw)
        surface = {k: v for k, v in held.data["surface"].items() if k != "place_index"}
        r = R.mesh_reply(SimpleNamespace(headers={"accept": accept, "accept-encoding": "gzip" if gz else ""}), held, surface)
        assert "Accept" in r.headers["vary"] and (r.headers.get("content-encoding") == "gzip") is gz
        b = await _body(r)
        return r.media_type, gzip.decompress(b) if gz else b
    kind, plain = await sent("*/*")
    assert kind == "application/json"
    want = json.loads(plain)
    kind, packed = await sent(f"{MW.MEDIA_TYPE}, application/json")
    assert kind == MW.MEDIA_TYPE
    body, arrays = MW.read(packed)
    head = json.loads(packed[8:8 + int.from_bytes(packed[4:8], "little")])
    assert [p["at"][0] == "patches" for p in head["parts"]] == [True] * head["first"] + [False] * (len(head["parts"]) - head["first"])
    assert head["first"] == 3 and len(head["parts"]) == 5
    for at, b in arrays.items():
        o = body
        for k in at[:-1]:
            o = o[k]
        assert o[at[-1]] is None
        o[at[-1]] = base64.b64encode(b).decode()
    assert body == want and body["patches"][2]["positions_b64"] and body["note"].startswith("a long sentence")
