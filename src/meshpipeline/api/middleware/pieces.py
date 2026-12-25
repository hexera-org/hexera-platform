# Responsibility: NO REPLY IS SENT WHOLE (22 Dec: a 1.5 M-element solid's section, 49 MB, came back as an empty 500).
#   A hosted front end refuses one reply over its own size (Cloud Run: 32 MiB) - but only a reply that states its length;
#   one sent in pieces has no limit there. So a body longer than one piece leaves without a Content-Length, in pieces,
#   whichever route made it: a mesh, its section, a colour, a report, a download.
# Owns: that rule (InPieces); and one reply made of pieces, compressed off the event loop (in_pieces).
# Boundaries: transport only - it never reads a body's meaning, and sets no size a reply may have.
# Collaborates with: api/app.py (installs it), apps/console/src/lib/product-api/proxy.ts (the relay), and the routes
#   that serve meshes (api/v1/simulation.py, api/v1/workspace/surface.py, api/v1/workspace/builds.py).
from __future__ import annotations

import zlib
from collections.abc import Iterable, Iterator, Mapping

from starlette.datastructures import MutableHeaders
from starlette.responses import StreamingResponse

#: how much of a body goes at once. Not a limit: a longer body is more pieces
PIECE = 1024 * 1024
#: gzip's quickest level: a mesh packs to within a tenth of the slowest one's size (22 Dec: 24.8 MB for 23.0 MB) in a
#: sixth of its time
LEVEL = 1
#: a reply made of many short chunks (a mesh of many faces) goes out this much at a time, not a chunk at a time
GATHER = 64 * 1024


class InPieces:
    """Every HTTP reply longer than one piece is sent in pieces, with no Content-Length. Installed inside the gzip
    middleware, which then packs it piece by piece too, instead of all of it in one go."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        start: dict | None = None

        async def pieces(message):
            nonlocal start
            if message["type"] == "http.response.start":
                start = message
                return
            if start is not None:
                h = MutableHeaders(raw=start["headers"])
                body = message.get("body", b"")
                if len(body) > PIECE or (body and int(h.get("content-length") or 0) > PIECE):
                    del h["content-length"]
                await send(start)
                start = None
            if len(message.get("body", b"")) <= PIECE:
                return await send(message)
            view, n = memoryview(message["body"]), len(message["body"])
            for at in range(0, n, PIECE):
                await send({"type": "http.response.body", "body": bytes(view[at:at + PIECE]),
                            "more_body": at + PIECE < n or message.get("more_body", False)})
        await self.app(scope, receive, pieces)


def _packed(chunks: Iterable[bytes]) -> Iterator[bytes]:
    z = zlib.compressobj(LEVEL, zlib.DEFLATED, 31)
    for c in chunks:
        yield z.compress(c)
    yield z.flush()


def _gathered(chunks: Iterable[bytes]) -> Iterator[bytes]:
    held: list[bytes] = []
    n = 0
    for c in chunks:
        held.append(c)
        n += len(c)
        if n >= GATHER:
            yield b"".join(held)
            held, n = [], 0
    yield b"".join(held)


def in_pieces(request, chunks: Iterable[bytes], *, media_type: str, headers: Mapping[str, str] | None = None
              ) -> StreamingResponse:
    """`chunks` as one reply of any length, each sent as it is ready; packed on the way for a caller that takes gzip.
    The work is done on a worker thread, so a long reply never holds the others up."""
    h = {"Vary": "Accept-Encoding", **(headers or {})}
    if "gzip" in request.headers.get("accept-encoding", ""):
        chunks, h = _packed(chunks), {**h, "Content-Encoding": "gzip"}
    return StreamingResponse(_gathered(chunks), media_type=media_type, headers=h)


__all__ = ["GATHER", "LEVEL", "PIECE", "InPieces", "in_pieces"]
