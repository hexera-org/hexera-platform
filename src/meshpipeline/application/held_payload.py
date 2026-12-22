# Responsibility: A STORED VIEWER PAYLOAD HELD ONCE. A mesh's payload is a few kilobytes of facts and many megabytes of
#   packed numbers (base64 text). Reading it whole, changing a fact and writing it out again made four or five copies
#   of those megabytes in the server for each browser that opened the mesh. Here the long texts stay where they are in
#   the stored bytes; only the facts are read, changed by the route as before, and the reply is put together from both.
# Owns: Held (read, and pieces); held_data and held_pieces, the same as plain data with a fixed stand-in (for the Rust port).
# Boundaries: JSON in, JSON out; it knows no key of the payload. A long text is a stand-in while held: a caller that
#   needs its value reads the whole payload instead (json.loads(held.raw)).
# Collaborates with: render/grid_payload.py and application/build_mesh.py (read), the mesh routes (serve).
from __future__ import annotations

import json
import secrets
from collections.abc import Iterator
from typing import Any

#: a text this long is left in the stored bytes (a shorter one costs nothing to read)
LONG = 4096
#: how much of a long text is handed on at once
PIECE = 1024 * 1024


class Held:
    """`raw`: the stored JSON. `data`: it as Python holds it, each long text a stand-in the routes may move or drop."""

    def __init__(self, raw: bytes, token: str | None = None) -> None:
        self.raw = raw
        self._at: list[tuple[int, int]] = []
        self._mark = f"held-{secrets.token_hex(8) if token is None else token}-"
        out, done, i = [], 0, raw.find(b'"')
        while i >= 0:
            end = raw.find(b'"', i + 1)
            while end >= 0 and _escaped(raw, end):
                end = raw.find(b'"', end + 1)
            if end < 0:
                break                       # not JSON: json.loads says so below
            if end - i > LONG:
                out += [raw[done:i], f'"{self._mark}{len(self._at)}"'.encode()]
                self._at.append((i + 1, end))
                done = end + 1
            i = raw.find(b'"', end + 1)
        self.data: Any = json.loads(b"".join([*out, raw[done:]]))

    def pieces(self, body: Any) -> Iterator[bytes]:
        """`body` (made from `data`) as JSON bytes, every stand-in the stored text it stands for."""
        text = json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        return self._pieces(text)

    def _pieces(self, text: bytes) -> Iterator[bytes]:
        mark, view, at = f'"{self._mark}'.encode(), memoryview(self.raw), 0
        while (i := text.find(mark, at)) >= 0:
            end = text.index(b'"', i + len(mark))
            a, b = self._at[int(text[i + len(mark):end])]
            yield text[at:i + 1]
            for k in range(a, b, PIECE):
                yield bytes(view[k:min(k + PIECE, b)])
            at = end
        yield text[at:]


def _escaped(raw: bytes, i: int) -> bool:
    """Whether the quote at `i` is written with a backslash (an odd run of them before it)."""
    n = 0
    while raw[i - 1 - n:i - n] == b"\\":
        n += 1
    return n % 2 == 1


#: the stand-ins' token in `held_data` and `held_pieces`, so the same stored bytes always give the same data
FIXED = "0" * 16


def held_data(raw: bytes) -> Any:
    """`Held(raw).data`, each long text the stand-in `held-<FIXED>-<n>`."""
    return Held(raw, FIXED).data


def held_pieces(raw: bytes, body: Any) -> bytes:
    """`Held(raw).pieces(body)` joined, `body` made from `held_data(raw)`."""
    return b"".join(Held(raw, FIXED).pieces(body))


__all__ = ["LONG", "Held", "held_data", "held_pieces"]
