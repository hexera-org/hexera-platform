# Responsibility: OPUS DRAWS ITS OWN PICTURES FOR THE CHAT (brief item 6, Areen's feedback point 5, 21 Dec): two tools.
#   `draw_picture` runs Python Opus wrote (numpy, matplotlib, the `hexera` data helper and its close-up renderer) over
#   this session's own record, LOCKED DOWN (sandbox/picture_jail.py), and gives the pictures back to Opus to look at and
#   fix; `post_picture` puts one of them in the reply with a short caption (kept in the object store, sent to the chat
#   as a `picture` card: the image alone, no rows, no buttons).
# Owns: the two tools' specs and prompt line, the switch (OPUS_PICTURES), the copy of the session's record the code
#   reads (builds, studies, the part's CAD facts and edges, the chosen builds' surfaces and spreads), the drawn pictures
#   waiting to be posted.
# Boundaries: Opus decides WHETHER a picture helps and writes WHAT it draws; code never draws a number of its own, and
#   the data the code sees is the record, copied - never a path into the store or the repository. OFF unless
#   OPUS_PICTURES=1, and the tools are offered only when this machine also builds the whole jail and it holds
#   (gate / startup_self_test: picture_jail.self_test, probed once per process, its outcome logged) - FAIL CLOSED; a
#   run checks it again (draw_picture refuses when the jail is not available).
# Collaborates with: engineer/ws_registry.py (tool, prompt, emit_card), sandbox/picture_jail.py (the run),
#   application/chat_pictures.py (the kept PNG and its url), application/build_ledger.py, application/build_mesh.py,
#   application/build_spreads.py, application/study_lead.py, application/geometry_check.py (the data).
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections import OrderedDict
from typing import Any

from meshpipeline.engineer import ws_registry as R
from meshpipeline.engineer.tools import _tool
from meshpipeline.settings.env import optional_env

logger = logging.getLogger(__name__)

#: the switch: the tools are offered only when OPUS_PICTURES=1 AND the jail's self-test passes on this machine (gate)
FLAG = "OPUS_PICTURES"
#: builds whose mesh surfaces one run may read
MAX_BUILDS = 4
#: the most bytes of record copied into one run
MAX_DATA_BYTES = 400 * 1024 ** 2
#: drawn pictures kept for post_picture, per session, and for how long
KEEP, KEEP_S = 8, 30 * 60
#: the builds that delivered a mesh (application/build_mesh.WITH_MESH)
WITH_MESH = ("passed", "notes", "concerns", "not_reviewed")


def enabled() -> bool:
    """The switch as set (OPUS_PICTURES): whether this environment asks for pictures. Whether they are ON is gate()."""
    # (a value that is not one of these is off: fail closed, never an error that stops the chat)
    return optional_env("OPUS_PICTURES", "off").strip().lower() in ("1", "true", "yes", "on")


def gate() -> tuple[bool, str]:
    """FAIL CLOSED: pictures are on only when the switch is on AND this machine's kernel builds the whole jail and it
    holds (sandbox/picture_jail.self_test: Landlock, seccomp, limits; no network, no system files, no other process,
    nothing inherited) - probed once per process. (on, why it is off)."""
    if not enabled():
        return False, f"{FLAG} is off"
    try:
        from meshpipeline.sandbox import picture_jail as J
        return J.available()
    except Exception as exc:  # noqa: BLE001 - no jail: no pictures
        return False, f"the jail could not be checked: {type(exc).__name__}: {exc}"


_said: bool = False


def startup_self_test() -> bool:
    """THE STARTUP SELF-TEST (the chat's worker, runtime/celery_worker._compose_thread_worker): decides gate() before the
    first turn and says it once in the log - on, off by the switch, or OFF ALTHOUGH THE SWITCH IS ON, with why."""
    global _said
    on, why = gate()
    if not _said:
        _said = True
        if on:
            logger.info("pictures: on (%s is on and the picture jail holds on this kernel)", FLAG)
        elif enabled():
            logger.warning("pictures: OFF although %s is on - the picture jail cannot be built or does not hold on this "
                           "kernel (%s); Opus is not offered draw_picture / post_picture here", FLAG, why)
        else:
            logger.info("pictures: off (%s is not set)", FLAG)
    return on


DRAW = _tool(
    "draw_picture",
    "Draw a picture from this part's own data by writing Python, ONLY when a picture would help the user more than "
    "words: a spread of element quality, a render of the part or mesh from an angle that shows the point, a section "
    "cut, faces or bad spots marked, a close-up against the CAD, two builds side by side, a trend across a study or "
    "family, a small labelled sketch of a meshing choice. Most replies need none. The code runs locked down (no network, "
    "no files but the copy of this part's record): numpy, matplotlib (Agg) and `hexera` (also `hx`): builds(), "
    "build(n), studies(), part(), cad_edges(), mesh(n) (points mm, triangles, per-element measures), measures(n), "
    "worst(n, key), spreads(n), closeup_png(n, at_mm, half_mm), THEME and style(fig) (Hexera's dark theme; red only "
    "for what is past a limit), save(fig). Name in `builds` the builds whose mesh you draw (up to 4). EVERY NUMBER, "
    "LABEL AND SHAPE MUST COME FROM THAT DATA: never type a value in. The pictures come back to you: look at them, fix "
    "the code if anything is wrong or unclear, and only then post_picture the one that helps.",
    {"code": {"type": "string", "description": "Python; save each picture with hexera.save(fig) (at most 3)"},
     "builds": {"type": "array", "items": {"type": "integer"}, "description": "the builds whose mesh the code reads"}},
    ["code"],
    {"code": "import matplotlib.pyplot as plt\ns = hexera.spreads(5)\nm = next(x for x in s['measures'] if "
             "x['measure'] == 'scaled_jacobian')\nfig, ax = plt.subplots(figsize=(8, 4.5))\nhexera.style(fig)\n"
             "ax.bar([b['from'] for b in m['bins']], [b['count'] for b in m['bins']], width=[b['to'] - b['from'] "
             "for b in m['bins']], align='edge', color=[hexera.THEME['past' if b['band'] == 'past' else 'ok'] for b "
             "in m['bins']])\nhexera.save(fig)", "builds": [5]})

POST = _tool(
    "post_picture",
    "Put one picture you drew with draw_picture (and looked at) in your reply, with a short caption in plain words "
    "that says what it shows; every number in the caption must be one the picture's data holds. At most one picture "
    "per reply, and only when it helps.",
    {"picture": {"type": "string", "description": "the picture's id draw_picture gave"},
     "caption": {"type": "string", "description": "one short line"}},
    ["picture", "caption"], {"picture": "p-0123456789abcdef", "caption": "Element shape of #5: 14 below the 0.1 limit"})


# ------------------------------------------------------------------------------------------------ the record (seams)
def _as_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump(mode="json", by_alias=True) if callable(dump) else dict(getattr(obj, "__dict__", {}) or {})


async def _builds(sid: str) -> list[dict]:
    from meshpipeline.application import build_ledger as BL
    return [_as_dict(b) for b in await BL.alist_builds(sid) or []]


def _studies(sid: str) -> list[dict]:
    try:
        from meshpipeline.application import study_lead
        return [_as_dict(s) for s in study_lead.engine().list_studies(sid) or []]
    except Exception:  # noqa: BLE001 - no studies read: the code sees none, and says so
        logger.info("draw_picture: studies not read - session=%s", sid, exc_info=True)
        return []


def _check_file(sid: str, name: str) -> bytes | None:
    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        return bytes(get_object_store().get_bytes(object_key=check_object_key(sid, name)))
    except Exception:  # noqa: BLE001 - not checked, or not kept: absent
        return None


async def _surface(build: dict) -> dict | None:
    from meshpipeline.application import build_mesh as BM
    m = BM.mesh_of(build)
    return None if m is None else await BM.asurface(m, wait_s=30.0)


async def _spreads(build: dict) -> dict | None:
    from meshpipeline.application.build_spreads import spreads_for
    got = await spreads_for(build)
    return got if got.get("measures") else None


def _jb(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")


async def record(sid: str, builds: list[dict], wanted: list[int]) -> tuple[dict[str, bytes], list[str]]:
    """The copy of the session's record a run reads ({file: bytes}) and what could not be copied, in words."""
    data: dict[str, bytes] = {"builds.json": _jb(builds)}
    notes: list[str] = []
    data["studies.json"] = _jb(await asyncio.to_thread(_studies, sid))
    for name, as_name in (("scout.json", "part.json"), ("skin.json", "skin.json")):
        body = await asyncio.to_thread(_check_file, sid, name)
        if body:
            data[as_name] = body
    by_n = {b.get("number"): b for b in builds}
    total = sum(len(v) for v in data.values())
    for n in wanted:
        b = by_n.get(n)
        if b is None:
            notes.append(f"no build #{n}")
            continue
        if b.get("status") not in WITH_MESH:
            notes.append(f"build #{n} has no mesh ({b.get('status_words') or b.get('status')})")
            continue
        try:
            surface = await _surface(b)
            spreads = await _spreads(b)
        except Exception:  # noqa: BLE001 - said; the rest of the record stands
            logger.info("draw_picture: build %s not read - session=%s", n, sid, exc_info=True)
            notes.append(f"build #{n}'s mesh could not be read just now")
            continue
        for fname, value in (("surface.json", surface), ("spreads.json", spreads)):
            if value:
                body = _jb(value)
                if total + len(body) > MAX_DATA_BYTES:
                    notes.append(f"build #{n}'s {fname} is too big to copy")
                    continue
                data[f"b{n}/{fname}"] = body
                total += len(body)
        if f"b{n}/surface.json" not in data:
            notes.append(f"build #{n} has no stored mesh surface")
    return data, notes


# ------------------------------------------------------------------------------------------------ drawn, not posted
_drawn: dict[str, OrderedDict[str, tuple[float, bytes, list[int]]]] = {}


def _keep(sid: str, png: bytes, builds: list[int]) -> str:
    name = "p-" + hashlib.sha256(png).hexdigest()[:16]
    held = _drawn.setdefault(sid, OrderedDict())
    now = time.time()
    for k in [k for k, (t, _p, _b) in held.items() if now - t > KEEP_S]:
        held.pop(k, None)
    held[name] = (now, png, builds)
    while len(held) > KEEP:
        held.popitem(last=False)
    return name


def _run(code: str, data: dict[str, bytes]):
    from meshpipeline.sandbox import picture_jail as J
    ok, why = J.available()
    if not ok:
        return None, why
    return J.run(code, data), ""


async def draw_picture(session: Any, args: dict[str, Any]):
    sid = str(getattr(session, "session_id", "") or "")
    code = str(args.get("code") or "")
    if not sid:
        return {"refused": "no part is open"}
    if not code.strip():
        return {"refused": "write the code: it draws from hexera's data and saves with hexera.save(fig)"}
    try:
        builds = await _builds(sid)
    except Exception:  # noqa: BLE001
        logger.warning("draw_picture: builds not read - session=%s", sid, exc_info=True)
        return {"refused": "the part's record is not reachable right now; answer in words"}
    wanted = [n for n in args.get("builds") or [] if isinstance(n, int) and not isinstance(n, bool)][:MAX_BUILDS]
    if not wanted:
        done = [int(b["number"]) for b in builds if b.get("status") in WITH_MESH]
        wanted = done[-1:]
    data, notes = await record(sid, builds, wanted)
    got, why = await asyncio.to_thread(_run, code, data)
    if got is None:
        logger.warning("draw_picture: the jail is not available here (%s) - session=%s", why, sid)
        return {"refused": "pictures cannot be drawn on this machine; answer in words"}
    out: dict[str, Any] = {"seconds": round(got.seconds, 1)}
    if got.printed.strip():
        out["printed"] = got.printed
    if got.error:
        out["error"] = got.error
    if notes:
        out["not_in_the_data"] = notes
    names = [_keep(sid, png, wanted) for png in got.pictures]
    out["pictures"] = names
    if names:
        out["next"] = "look at each picture; fix the code and draw again if it is wrong, else post_picture one"
    from meshpipeline.engineer.pictures import data_url
    return out, [data_url(p) for p in got.pictures]


async def post_picture(session: Any, args: dict[str, Any]) -> dict[str, Any]:
    sid = str(getattr(session, "session_id", "") or "")
    name = str(args.get("picture") or "")
    caption = " ".join(str(args.get("caption") or "").split())[:300]
    held = _drawn[sid].get(name) if sid in _drawn else None
    if held is None:
        return {"refused": "no picture by that id was drawn in this conversation lately: draw it with draw_picture"}
    if not caption:
        return {"refused": "write a short caption that says what the picture shows"}
    _t, png, builds = held
    from meshpipeline.application import chat_pictures
    try:
        url = await asyncio.to_thread(chat_pictures.put, sid, name, png)
    except Exception:  # noqa: BLE001
        logger.warning("post_picture: not kept - session=%s", sid, exc_info=True)
        return {"refused": "the picture could not be kept just now; answer in words"}
    card = {"kind": "picture", "ref": (builds[0] if len(builds) == 1 else builds) or None, "title": caption,
            "rows": [], "more": 0, "buttons": [], "pictures": [{"url": url, "caption": caption}]}
    R.emit_card(sid, card)
    return {"posted": name, "url": url}


if startup_self_test():
    R.tool(DRAW, lists=("look", "talk", "running"), roles=("lead",))(draw_picture)
    R.tool(POST, lists=("look", "talk", "running"), roles=("lead",))(post_picture)
    R.prompt(
        "PICTURES. You can draw a picture from this part's own data (draw_picture: your Python, locked down) and put "
        "it in your reply (post_picture). Do it only when a picture answers better than words - most replies have "
        "none, never more than one. Look at what you drew before you post it; every number on it and in its caption "
        "comes from the data.", roles=("lead",))


__all__ = ["DRAW", "FLAG", "POST", "draw_picture", "enabled", "gate", "post_picture", "record", "startup_self_test"]
