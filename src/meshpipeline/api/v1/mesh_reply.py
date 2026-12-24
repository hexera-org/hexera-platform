# Responsibility: ONE BUILD'S VIEW AS A REPLY: to the page that asks for it so, as the mesh travels (render/mesh_wire: its
#   numbers as numbers, the part first); to any other caller, the same payload as JSON.
# Owns: which arrangement each of a payload's arrays goes in, and which of them the first picture needs.
# Boundaries: it changes no value; the payload is the route's. The stored numbers are read one array at a time, as they
#   are sent.
# Collaborates with: application/held_payload.py (the stored payload), render/mesh_wire.py (the form),
#   api/middleware/pieces.py (sending it), api/v1/simulation.py and api/v1/workspace/surface.py (the routes).
from __future__ import annotations

import base64
from typing import Any

from meshpipeline.api.middleware.pieces import in_pieces
from meshpipeline.application.held_payload import Held
from meshpipeline.render import mesh_wire as MW

#: an array's arrangement by its key; any other holds one 4-byte number a face. (A triangle's corners are stored three
#: points at a time, each point as often as it is used: gzip finds those by itself. A key of bytes is left as it is)
HOW = {"points_b64": "xyz", "polys_b64": "polys", "positions_b64": "raw", "cell_faces_b64": "raw", "state_b64": "raw"}


def _bytes_of(text: memoryview) -> int:
    n = len(text)
    return n // 4 * 3 - (bytes(text[-2:]).count(b"="))


def _part(at: tuple, text: memoryview) -> MW.Part:
    n = _bytes_of(text)
    code = HOW.get(str(at[-1]), "planes")
    if n % 4:
        code = "raw"
    return MW.Part(at=at, code=code, bytes=MW.length(code, n), read=lambda: base64.b64decode(text))


def mesh_reply(request, held: Held, body: Any):
    """`body` (made from `held.data`) as this caller reads it, in pieces."""
    also = {"Vary": "Accept, Accept-Encoding"}
    if MW.MEDIA_TYPE not in request.headers.get("accept", ""):
        return in_pieces(request, held.pieces(body), media_type="application/json", headers=also)
    facts, texts = held.lifted(body, "_b64")
    parts = [_part(at, text) for at, text in texts]
    drawn = [p for p in parts if p.at[0] == "patches"]
    return in_pieces(request, MW.framed(held.pieces(facts), drawn + [p for p in parts if p.at[0] != "patches"],
                                        first=len(drawn)), media_type=MW.MEDIA_TYPE, headers=also)


__all__ = ["mesh_reply"]
