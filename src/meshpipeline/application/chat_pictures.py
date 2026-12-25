# Responsibility: WHERE OPUS'S POSTED PICTURES ARE KEPT (brief item 6): one PNG per picture in the part's own folder of
#   the object store (sessions/<sid>/chat_pictures/<name>.png), and the url the chat shows it by
#   (api/v1/workspace/surface.part_picture serves it, behind the part's tenant check).
# Owns: the key, the name rule, put / get / url.
# Boundaries: storage only; what is drawn is Opus's code's (sandbox/picture_jail), what is posted is
#   engineer/ws_tools/pictures.py's. A bad name is never a key (no path outside the folder).
from __future__ import annotations

import re

NAME = re.compile(r"^p-[a-f0-9]{16}$")


def key(session_id: str, name: str) -> str:
    if not NAME.match(str(name)):
        raise ValueError("not a picture name")
    return f"sessions/{session_id}/chat_pictures/{name}.png"


def url(session_id: str, name: str) -> str:
    return f"/api/v1/parts/{session_id}/pictures/{name}.png"


def put(session_id: str, name: str, png: bytes) -> str:
    """The picture kept; its url."""
    from meshpipeline.render.grid_payload import _put_bytes
    _put_bytes(key(session_id, name), png, "image/png")
    return url(session_id, name)


def get(session_id: str, name: str) -> bytes | None:
    """The kept picture, or None (a bad name is none)."""
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        k = key(session_id, name)
    except ValueError:
        return None
    store = get_object_store()
    if not store.exists(object_key=k):
        return None
    return store.get_bytes(object_key=k)


__all__ = ["NAME", "get", "key", "put", "url"]
