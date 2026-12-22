# Responsibility: The parts checklist before approval (NOTE-4): the user's words about particular parts ("3-4 mm on the frame rail") tied to the parts of the uploaded model while the user can still see and fix it - the geometry check's parts (table and pictures, measured where the labelled surface exists), a worker step that asks the vision model once per notes, the rows the request card shows, and the reading handed to the run.
# Boundaries: reads and writes the check's own objects only (sessions/<id>/geometry_check/...); the model call runs on the geometry worker through contracts/geometry_check (never on a request), and cad/part_words checks every entry. Nothing here ever fails a check, a brief or a run: what cannot be read applies nothing.
# Collaborates with: application/geometry_check.py (measures the parts, fea_measurements), application/intake_brief.py (the rows on the card), api/v1/geometry.py (the poll), application/pipeline_run.py (the reading in the run's state), engines/fea_driver.py and engines/snappy/drivers.py (use it), adapters/pipeline_execution/celery.py (the worker task).
"""THE PARTS CHECKLIST, BEFORE APPROVAL (NOTE-5).

1. The geometry check measures an assembly (or a multi-body flow model) and keeps its parts: the facts table
   cad/part_words reads (`parts_seen`) and the pictures (each part its own colour and number), stored beside the
   check (`store_parts`).
2. The card is drawn (`view`, off the event loop): the notes and the table are hashed; a reading of that key is
   shown, else one is queued (`enqueue_reading`) and the card says "Reading your notes…" until it lands.
3. The worker reads it (`run_reading`): cad/part_words.ask on the stored table and pictures; stored with its key.
4. The run takes the reading (`for_run`) when its key is still the notes'.

ON THE FLOW (CFD) ROUTE the notes are read before approval whatever the model is (NOTES-CFD-1): a single part, or
parts the notes never name, still gets Finalize notes. The worker then reads the notes as the run's CFD reader
does (engines/cfd_requirements: engines/mesh_requirements, route "flow", through engines/meshing_standard) and the
card shows its lines ("From your notes: ...", "Not applied: ..."); a model of several parts gets them beside its
rows. The run reads the notes again for itself (the same words, the same reading).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from meshpipeline.application.part_matches_notes import (  # noqa: F401 - re-exported
    ASK_DROPPED,
    ASK_NO_SETTING,
    ASK_NOT_HERE,
    ASK_SET,
    NO_SETTING_WHY,
    NOTES_ONLY,
    PARTS_KEY,
    ROUTE_CFD,
    ROUTE_FEA,
    ask_lines,
    covered,
    kept_notes_due,
    key_of,
    listed_once,
    note_id,
    notes_of,
    parts_seen,
    reader_section,
    section_of,
    with_cost,
    with_counts,
    with_note_ids,
    with_notes,
    with_standard,
)
from meshpipeline.application.part_matches_rows import (  # noqa: F401 - re-exported
    MAX_LISTED,
    REST_OF_PART,
    WHOLE_PART,
    parts_words,
    readable,
    rows_of,
    size_words,
    whole_or_rest,
)

logger = logging.getLogger(__name__)

#: the stored reading beside the check; PICKS: a row's picks kept before the pick route went (wave 6) - never read or
#: written now, named only so the privacy erasure deletes what an older session kept
MATCHES = "part_matches.json"
PICKS = "part_picks.json"
#: the pictures, in the check's folder (fixed names, so the privacy sweep knows them)
PICTURE_DIR = "parts"
PICTURE_NAMES = ("parts_iso", "parts_top", "parts_front", "parts_alone_1", "parts_alone_2",
                 "card_a", "card_a_ids", "card_b", "card_b_ids")
#: the console's card views (render/part_pictures.CARD_VIEWS): a neutral shaded picture and its id picture each
CARD_VIEWS = ("card_a", "card_b")
CARD_PICTURES = frozenset(n for v in CARD_VIEWS for n in (v, f"{v}_ids"))
#: the parts model the console turns in 3D (render/part_model), beside the pictures
MODEL = "model.json"
#: a reading queued this long ago and not landed is queued again (the model may take 3 minutes, the queue more)
READING_STALE_S = 600.0


def _key(name: str, session_id: str) -> str:
    from meshpipeline.application.geometry_check import check_object_key
    return check_object_key(session_id, name)


def picture_keys(session_id: str) -> list[str]:
    """Every picture key this step may have stored for the session (the privacy sweep deletes them)."""
    return [*(_key(f"{PICTURE_DIR}/{n}.png", session_id) for n in PICTURE_NAMES), _key(f"{PICTURE_DIR}/{MODEL}", session_id)]


def _read(session_id: str, name: str) -> dict | None:
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        got = json.loads(get_object_store().get_bytes(object_key=_key(name, session_id)))
    except Exception:  # noqa: BLE001 - absent or unreadable is "none yet"
        return None
    return got if isinstance(got, dict) else None


def _write(session_id: str, name: str, payload: dict) -> None:
    from meshpipeline.application.geometry_check import _store_json
    _store_json(_key(name, session_id), payload)


# #
# 1. the parts, measured by the geometry check
# #

def store_parts(session_id: str, record: Mapping, surface, *, route: str = ROUTE_FEA) -> dict | None:
    """The parts of a measured model of two or more parts, kept for the checklist: the facts table and the
    pictures, uploaded beside the check. Returns what to keep in the record (PARTS_KEY), or None (one part, or it
    could not be drawn). Never raises."""
    try:
        from meshpipeline.cad import part_words as PW
        # the parts, and (FEA) the areas inside them (NOTE-6): a single part with no area to name keeps nothing
        table, _faces_of, shown = PW.table_of(PW.check_record(record) if route == ROUTE_FEA else record, surface)
        if len(table) < 2:
            return None
        from meshpipeline.contracts.object_storage import get_object_store
        from meshpipeline.render.part_pictures import render_parts
        store = get_object_store()
        pictures = []
        ids = [r["id"] for r in table]
        with tempfile.TemporaryDirectory(prefix="part_pictures_") as tmp:
            views = []
            # THE MODEL THE USER TURNS (the checklist's 3D view): the same surface, each triangle's part; the
            # pictures stay for the vision model (and as the console's fallback)
            model = _model_file(shown, ids, Path(tmp), inside={str(r["id"]): str(r.get("in_part") or "")
                                                                for r in table if r.get("feature")})
            for path in [*render_parts(shown, ids, Path(tmp), card=True), *([model] if model else [])]:
                if path.suffix == ".json" and path.name != MODEL:
                    # where each visible part's number goes on a card view, and what that view hides
                    views.append({"name": path.stem, **json.loads(path.read_text())})
                    continue
                key = _key(f"{PICTURE_DIR}/{path.name}", session_id)
                store.upload_file(local_path=path, object_key=key)
                if path.name == MODEL:
                    continue
                pictures.append({"name": path.stem, "object_key": key})
        out = {"route": route, "table": table, "pictures": pictures, "views": views}
        if model:
            out["model"] = _key(f"{PICTURE_DIR}/{MODEL}", session_id)
        return out
    except Exception as exc:  # noqa: BLE001 - no checklist, never a failed check
        logger.warning("part matches: the parts were not kept for the checklist (%s: %s)", type(exc).__name__,
                       str(exc)[:200])
        return None


def _model_file(surface, part_ids: list[str], tmp: Path, *, inside: dict[str, str] | None = None) -> Path | None:
    """The parts model (render/part_model) written to `tmp`, or None when it cannot be made (the pictures alone).
    `inside`: the part each area is in."""
    try:
        from meshpipeline.render.part_model import model_payload
        path = tmp / MODEL
        path.write_text(json.dumps(model_payload(surface, part_ids, inside=inside), separators=(",", ":")))
        return path
    except Exception as exc:  # noqa: BLE001 - the console shows the pictures instead
        logger.warning("part matches: the parts model was not made (%s: %s)", type(exc).__name__, str(exc)[:200])
        return None


def model_bytes(session_id: str) -> bytes | None:
    """The stored parts model (JSON bytes) the console turns, or None. Never raises."""
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        return get_object_store().get_bytes(object_key=_key(f"{PICTURE_DIR}/{MODEL}", session_id))
    except Exception:  # noqa: BLE001 - absent: the pictures instead
        return None


def copy_parts(seen: Mapping | None, session_id: str) -> dict | None:
    """A measurement reused from an earlier check of the same file: its pictures copied to this session's folder
    (the earlier session's may be erased); the table alone when they cannot be. Never raises."""
    if not seen or not seen.get("table"):
        return None
    from meshpipeline.contracts.object_storage import get_object_store
    store = get_object_store()
    pictures = []
    out = {k: v for k, v in dict(seen).items() if k != "model"}
    model = {"name": MODEL[:-5], "object_key": seen.get("model"), "file": MODEL} if seen.get("model") else None
    for p in [*(seen.get("pictures") or []), *([model] if model else [])]:
        file = str(p.get("file") or f"{p.get('name')}.png")
        key = _key(f"{PICTURE_DIR}/{file}", session_id)
        if p.get("object_key") == key:
            if p is model:
                out["model"] = key
            else:
                pictures.append(dict(p))
            continue
        try:
            data = store.get_bytes(object_key=str(p.get("object_key")))
            with tempfile.NamedTemporaryFile(suffix=Path(file).suffix, delete=False) as fh:
                fh.write(data)
                tmp = Path(fh.name)
            try:
                store.upload_file(local_path=tmp, object_key=key)
            finally:
                tmp.unlink(missing_ok=True)
            if p is model:
                out["model"] = key
            else:
                pictures.append({"name": p.get("name"), "object_key": key})
        except Exception as exc:  # noqa: BLE001 - fewer pictures
            logger.info("part matches: picture %s not copied (%s)", p.get("name"), type(exc).__name__)
    return {**out, "pictures": pictures}


def view(session: Any, *, owner_id: str = "") -> dict | None:
    """What the request card shows about the notes and the parts (blocking: call it off the event loop). Drawing
    the card never starts a reading - the user's Finalize notes does (`finalize`), or their yes (`before_run`):
    None (no words, or no parts to tie them to), {"status": "waiting"} (the check is still measuring),
    {"status": "ready"} (words not read yet: the card offers Finalize notes), {"status": "reading"} or
    {"status": "done", "rows": [...]} (no rows: the words name no part). While the notes changed since the last
    reading, its rows stay on the card ("stale"). Never raises."""
    try:
        return _view(session, owner_id=owner_id, start=False)
    except Exception as exc:  # noqa: BLE001 - the card is drawn without the rows
        logger.warning("part matches: the checklist was not drawn (%s: %s)", type(exc).__name__, str(exc)[:200])
        return None


def finalize(session: Any, *, owner_id: str = "", standard: Mapping | None = None) -> dict | None:
    """THE USER FINALIZED THEIR NOTES: the reading of the user's notes as they stand now
    is started - unless it already runs or is done - and the card's view is answered. `standard`: the team's saved
    meshing standard (application/meshing_standard_service.for_reading), handed to the reading for the cost of an
    FEA solid's requirements (NOTE-26). Never raises."""
    try:
        return _view(session, owner_id=owner_id, start=True, standard=standard)
    except Exception as exc:  # noqa: BLE001 - nothing read; the run reads the notes itself
        logger.warning("part matches: the notes were not read (%s: %s)", type(exc).__name__, str(exc)[:200])
        return None


def before_run(session: Any, *, owner_id: str = "") -> str:
    """Whether a yes can start the run now: "go" (nothing to read, or the words as they stand are read) or "read"
    (they are not read yet: the reading is started now and the yes waits for it). Never raises: "go" when unsure."""
    got = finalize(session, owner_id=owner_id)
    return "read" if got and got.get("status") == "reading" else "go"


def opus_reads(session: Any) -> bool:
    """A PART OPUS OWNS (application/engineer_chat.owns, the one check; clean-out 20 Dec): Opus reads every word the
    user says, so this checklist's reader never reads its notes, no count is read from them (fea_driver.typed_count)
    and no cost of them is asked of the worker - view / finalize / before_run answer None, count_now / count_owed
    None. A shell, a 2D part, an ECXML thermal model or a drawing keeps the checklist. Never raises."""
    try:
        from meshpipeline.application import engineer_chat as EC
        return bool(EC.owns(session))
    except Exception:  # noqa: BLE001 - unknown owner: Opus's part, no word reading (wave 5 decision 2)
        return True


def _tripwire(what: str, session_or_run: Any) -> None:
    """pipeline/opus_run.never_on_opus: this reader of the notes is a kept route's only."""
    from meshpipeline.pipeline import opus_run as OR
    OR.never_on_opus(what, session_or_run)


def _view(session: Any, *, owner_id: str, start: bool, standard: Mapping | None = None) -> dict | None:
    from meshpipeline.application.geometry_check import read_check
    if opus_reads(session):
        return None
    _tripwire("the part-words reader (part_matches._view)", session)
    sid = str(getattr(session, "id", "") or "")
    notes = notes_of(getattr(session, "user_notes", None), getattr(session, "request_txt", None))
    if not sid or not notes.strip():
        return None
    check = read_check(sid)
    seen = parts_seen(check)
    if seen is None:
        status = str((check or {}).get("status") or "")
        if status in ("pending", "scouted"):
            return {"status": "waiting"}
        if not flow_route(check, session):
            return None
        # NOTES-CFD-1: no parts to tie the words to, and a flow mesh: the notes themselves are still read
        seen = NOTES_ONLY
    key = key_of(notes, seen["table"])
    stored = _read(sid, MATCHES)
    was = stored or {}
    current = stored is not None and was.get("key") == key
    lapsed = current and was.get("status") == "reading" and (
        time.time() - float(was.get("at") or 0) > READING_STALE_S)
    waits = waits_for_sizing(stored, sid) if current and was.get("status") == "done" else ""
    if start and waits == "sized":
        lapsed = True                   # CHAT-N8: read before the part was sized - read again now that it is
    if start and (not current or lapsed):
        if enqueue_reading(sid, key, getattr(session, "user_notes", None), getattr(session, "request_txt", None),
                           owner_id=owner_id or str(getattr(session, "owner_id", "") or ""), previous=stored,
                           notes_only=seen is NOTES_ONLY, standard=standard):
            stored, current = _read(sid, MATCHES), True
    if current and stored is not None and stored.get("status") == "done":
        own = getattr(session, "user_notes", None)
        got = with_notes(with_faces(rows_of(section_of(stored), seen, sid), own), own) or {
            "status": "done", "rows": [], "unsure": []}
        got = with_counts(got, own, flow=seen.get("route") == ROUTE_CFD) or got
        got = with_cost(got, stored.get("cost"))
        if stored.get("cost_pending") or waits:
            # NOTE-26: the cost is still being worked out - the console keeps asking, and its line follows the reply
            # (CHAT-N8: or it waits for the part's sizing, and is read again when that lands)
            got = {**got, "cost_pending": True}
        if str((stored.get("section") or {}).get("status") or "") == "failed":
            # the model step did not answer: said so plainly (the run reads the notes again)
            got = {**got, "failed": True}
        lines = notes_lines(stored, notes=notes, facts=_acted_facts(session))
        # CHAT-new1: every ask the notes' reader holds (the run's own reader, kept with this reading), each tied to the
        # note it was read from - so the reply to a message says EVERY ask in it, at once, with how it will be met
        asks = with_note_ids(reader_asks(reader_section(stored, str(seen.get("route") or "")),
                                         route=str(seen.get("route") or ""), here=_mesh_kind(check)), own)
        if asks:
            got = {**got, "asks": asks}
            if seen.get("route") != ROUTE_CFD and not lines:
                # a solid or shell: the asks no parts row already shows are listed too (the tray counts them all)
                lines = ask_lines([a for a in asks if not covered(a, got.get("rows"))])
        if seen.get("route") == ROUTE_CFD:
            # NOTE-24: a count the checklist shows as its own row is not listed again as the reader's line
            lines = listed_once(lines, got.get("rows"))
            # a flow mesh: the run's own CFD reader reads every note again, so what is not in this checklist is
            # still kept for the run (the reply says it is kept, never that it was unreadable -
            # agents/intake/plan_talk.reply_for); `notes_only`: no parts to tie words to at all
            got = {**got, "flow": True, **({"notes_only": True} if seen is NOTES_ONLY else {})}
        return {**got, "lines": lines} if lines else got
    # NOT READ FOR THESE WORDS (yet): the last reading's rows stay on the card until the new one lands
    status = "reading" if current and stored is not None and stored.get("status") == "reading" else "ready"
    out: dict[str, Any] = {"status": status}
    last = stored if stored is not None and stored.get("status") == "done" else (stored or {}).get("previous")
    if isinstance(last, dict) and last.get("status") == "done":
        old = with_notes(with_faces(rows_of(section_of(last), seen, sid),
                                    getattr(session, "user_notes", None)), getattr(session, "user_notes", None))
        if old:
            old = with_counts(old, getattr(session, "user_notes", None), flow=seen.get("route") == ROUTE_CFD) or old
            out = {**old, "status": status, "stale": True}
    return out


def flow_route(check: Mapping | None, session: Any) -> bool:
    """Whether the session's mesh is a flow (CFD) mesh as the stage reads it: the user's words settled a flow purpose
    and the file is not a whole thermal model (which has its own panel)."""
    from meshpipeline.application import fea_check
    return fea_check.stage_route(dict(check or {}), getattr(session, "messages", None)) == fea_check.STAGE_FLOW


def notes_lines(stored: Mapping | None, *, notes: str = "", facts: Mapping | None = None) -> list[str]:
    """NOTES-CFD-1: the CFD reader's lines for a reading - "From your notes: ..." for each requirement it read, then
    what it could not apply - as the run says them (engines/mesh_requirements.words); none when it read nothing.
    `notes` and `facts` (engines/notes_acted, NOTE-15): what the product acts on outside the reading - the engine the
    notes name, the conditions confirmed - is said as acted on, never "not applied"."""
    from meshpipeline.engines import mesh_requirements as MR
    sec = (stored or {}).get("notes")
    if not isinstance(sec, Mapping):
        return []
    if notes:
        from meshpipeline.engines import notes_acted as NA
        sec = NA.apply(sec, notes, facts)
    return [str(w) for w in MR.words(sec)]


_QUOTED_SPAN = re.compile(r"[\"“]([^\"”]+)[\"”]")


def _mesh_kind(check: Mapping | None) -> str:
    """"shell" when the part check settled a shell mesh, else "" (the reading's own kind). Never raises."""
    try:
        from meshpipeline.application.shell_check import wants_shell
        return "shell" if wants_shell((check or {}).get("facts")) else ""
    except Exception:  # noqa: BLE001 - not known: the reading's own kind
        return ""


def reader_asks(sec: Mapping | None, *, route: str, here: str = "") -> list[dict]:
    """CHAT-new1: EVERY ASK THE NOTES' READER HOLDS, as the run will meet it - {"what": the ask in the run box's words
    ("5 boundary layers", "global element size 5 mm"), "quote": the user's words it was read from, "how": ASK_SET
    (applied as a setting), ASK_NOT_HERE (this kind of mesh never takes it), ASK_NO_SETTING (no setting of ours
    matches it) or ASK_DROPPED (read, and refused by the checks), "why" (for the last three), "field"}. Only the user's
    own asks: never a row of the team's settings, never one we proposed. `here`: the kind of mesh at this step
    ("shell"), else the reading's own. Pure."""
    from meshpipeline.engines import mesh_requirements as MR
    if not isinstance(sec, Mapping) or sec.get("status") != "used":
        return []
    req = sec.get("requirements") or {}
    flow = route == ROUTE_CFD
    kind = here or str(sec.get(MR.HERE_KEY) or "")
    out: list[dict] = []
    for r in req.get("rows") or ():
        if not isinstance(r, Mapping) or not str(r.get("asked") or "").strip():
            continue
        if r.get("from", "notes") != "notes" or r.get("proposed") is True:
            continue
        field = str(r.get("field") or "")
        why = MR.not_on_route(field, "flow" if flow else "fea", "" if flow else kind, r, req)
        # (NOTE-spec27: the whole-mesh size as a number too - the plan card's size row reads it before any costing)
        whole = (req.get("sizes") or {}).get("global_mm") if field == "global" else None
        out.append({"what": str(r["asked"]), "quote": str(r.get("quote") or ""), "field": field,
                    "how": ASK_NOT_HERE if why else ASK_SET, **({"why": why} if why else {}),
                    **({"mm": float(whole)} if isinstance(whole, (int, float)) and not isinstance(whole, bool)
                       and whole > 0 else {})})
    for d in sec.get("dropped") or ():
        text = str(d or "").strip()
        if text:
            m = _QUOTED_SPAN.search(text)
            out.append({"what": text, "quote": m.group(1) if m else "", "how": ASK_DROPPED,
                        "why": re.sub(r":\s*not applied\.?$", "", text)})
    for q in sec.get("not_applied") or ():
        if str(q or "").strip():
            out.append({"what": str(q), "quote": str(q), "how": ASK_NO_SETTING, "why": NO_SETTING_WHY})
    for e in req.get("not_mesh") or ():
        if isinstance(e, Mapping) and str(e.get("quote") or "").strip():
            out.append({"what": str(e["quote"]), "quote": str(e["quote"]), "how": ASK_NOT_HERE,
                        "why": str(e.get("instead") or MR.NOT_MESH_DEFAULT)})
    return out


def _acted_facts(session: Any) -> dict:
    """NOTE-15 on the request card: the engine the session meshes with (the confirmed or proposed selection, else
    the session's own), its purpose and the conditions its request carries. Never raises."""
    from meshpipeline.engines import notes_acted as NA
    try:
        gate = getattr(session, "intake_gate", None) or {}
        engine = str((gate.get("selection") or {}).get("engine") or getattr(session, "mesh_engine", "") or "")
        return NA.facts_of({"purpose": str(getattr(session, "purpose", "") or ""),
                            "request_txt": str(getattr(session, "request_txt", "") or "")}, engine)
    except Exception:  # noqa: BLE001 - no facts: only the engine the notes name, as asked
        return {}


def read_notes(state: Mapping, session_id: str) -> dict:
    """NOTES-CFD-1: the notes read as the run's CFD reader reads them (engines/cfd_requirements.read_for_attempt:
    engines/meshing_standard.decide on the flow route) - one model call, on the worker. Never raises."""
    from meshpipeline.engines import mesh_requirements as MR
    from meshpipeline.engines import meshing_standard as MS
    try:
        return asyncio.run(MS.decide(state, route=MR.FLOW, job_id=f"notes-{session_id}"))
    except Exception as exc:  # noqa: BLE001 - the run reads the notes itself
        logger.warning("part matches: the notes were not read (%s) - session=%s", type(exc).__name__, session_id)
        return MR.section("failed", note=MR.UNREAD_WORDS)


def with_faces(got: dict | None, user_notes) -> dict | None:
    """NOTE-17 on the checklist before approval: a row read from words sent with faces picked on the model shows
    those faces as its place ("2 mm · the face you picked (Face 12 · round Ø15 mm)"), as the run applies it
    (engines/mesh_requirements.bind_picks, cad/part_words.with_picks), not the parts or areas the reader tied the
    words to: the one rule both call is mesh_requirements.picked_for. A phrase the reader could not place is placed by
    the pick. Left as read: words that say the whole mesh. A face row is not re-tied to parts. Pure."""
    from meshpipeline.contracts.user_notes import own_notes
    from meshpipeline.engines import mesh_requirements as MR
    if not got:
        return got
    notes = [n for n in own_notes(user_notes) if n.get("faces")]
    if not notes:
        return got

    def faces_of(r: Mapping) -> list | None:
        return MR.picked_for(str(r.get("quote") or ""), notes)

    def face_row(r: Mapping, faces: list) -> dict:
        row = {k: v for k, v in r.items() if k not in ("lit", "text", "picked", "rest")}
        return {**row, "parts": [], "picked": True, "parts_text": MR.picked_where(faces),
                "faces": [{"id": str(f.get("id") or ""), "label": str(f.get("label") or f.get("id") or "")}
                          for f in faces]}

    rows, unsure = [], []
    for r in got.get("rows") or []:
        f = faces_of(r)
        rows.append(face_row(r, f) if f else r)
    for u in got.get("unsure") or []:
        f = faces_of(u) if u.get("size") else None
        if f:
            rows.append(face_row(u, f))
        else:
            unsure.append(u)
    return {**got, "rows": whole_or_rest(rows), "unsure": unsure}


def enqueue_reading(session_id: str, key: str, user_notes, request_txt, *, owner_id: str = "",
                    previous: Mapping | None = None, notes_only: bool = False,
                    standard: Mapping | None = None) -> bool:
    """Mark the reading of `key` as begun and hand it to the geometry worker. False when nothing runs it.
    `previous`: the last reading, whose rows the card keeps showing until this one lands. `notes_only`: a flow model
    with no parts to tie the words to (NOTES-CFD-1): the worker reads the notes alone."""
    from meshpipeline.contracts.geometry_check import enqueue_part_words
    try:
        last = previous if (previous or {}).get("status") == "done" else (previous or {}).get("previous")
        _write(session_id, MATCHES, {"key": key, "status": "reading", "at": time.time(),
                                     **({"notes_only": True} if notes_only else {}),
                                     **({"previous": dict(last)} if isinstance(last, Mapping) else {})})
        return enqueue_part_words(session_id=session_id, key=key, owner_id=owner_id,
                                  user_notes=json.loads(json.dumps(list(user_notes or []), default=str)),
                                  request_txt=str(request_txt or ""),
                                  # NOTE-26: the team's standard, for the cost of an FEA solid's requirements
                                  **({"meshing_standard": json.loads(json.dumps(dict(standard), default=str))}
                                     if isinstance(standard, Mapping) else {}))
    except Exception as exc:  # noqa: BLE001 - no reading before approval; the run reads the notes itself
        logger.warning("part matches: the reading was not queued (%s) - session=%s", type(exc).__name__, session_id)
        return False


# #
# 3. the worker's step
# #

def _route_ask(route: str) -> tuple[str, str]:
    """(the user-notes consumer, the mesh's purpose) for the route. (The AI step has no switch: FEA_AI went on 20 Dec.)"""
    if route == ROUTE_CFD:
        from meshpipeline.engines import flow_2d_parts as PL
        return PL.CONSUMER, PL.PURPOSE
    from meshpipeline.engines import fea_part_sizes as PS
    return PS.CONSUMER, PS.PURPOSE


def read_fea_notes(state: Mapping, session_id: str) -> tuple[dict, dict] | None:
    """NOTE-26: the notes read as the solid run reads them (engines/fea_driver.read_requirements: meshing_standard
    .decide on the FEA route, then fea_driver.requirements_section) - and the team's standard alone - for the cost of
    what was typed. One model call for the notes (the standard's reading kept at save time is reused), on the worker.
    None when they could not be read (the cost is then not said). Never raises."""
    from meshpipeline.engines import fea_driver as FD
    from meshpipeline.engines import meshing_standard as MS
    try:
        read, base = asyncio.run(MS.decide_and_base(state, route="fea", job_id=f"notes-{session_id}"))
        return FD.requirements_section(read, state), FD.requirements_section(base, state)
    except Exception as exc:  # noqa: BLE001 - no cost said; the run reads the notes itself
        logger.warning("part matches: the notes were not read for the cost (%s) - session=%s", type(exc).__name__,
                       session_id)
        return None


def run_reading(*, session_id: str, key: str, user_notes=None, request_txt: str = "", owner_id: str = "",
                meshing_standard: Mapping | None = None, stand: bool = False) -> dict:
    """THE WORKER'S STEP: the model asked once on the check's parts table and pictures; the checked reading stored
    with its key - unless the notes changed meanwhile (a newer reading is queued; this one is dropped). Never
    raises: a reading that fails is stored as such (the card then shows nothing; the run reads again).
    `meshing_standard`: the team's saved standard as a run is dispatched with it (engines/meshing_standard.snapshot),
    for the cost of an FEA solid's requirements (NOTE-26). `stand`: no reading - the stage card's count for nothing
    typed (application/plan_cost.stand), on the same worker queue. ON A PART OPUS OWNS NOW (the OPUS_STAGE marker, as
    cost_when_sized and read_owed read it: queued while the part was on an older route, then the part became Opus's)
    nothing is read, costed or stored: Opus reads the user's words itself."""
    from meshpipeline.application.geometry_check import read_check, read_opus_stage
    if read_opus_stage(session_id) is not None:
        logger.info("part matches: the queued reading is dropped - the part is Opus's now - session=%s", session_id)
        return {"status": "none"}
    # (the marker above is kept in step with engineer_chat.owns; the session row's owner is the wire's)
    _tripwire("the part-words reading on the worker (part_matches.run_reading)", session_id)
    if stand:
        from meshpipeline.application import plan_cost
        got = plan_cost.stand(session_id, standard=meshing_standard, owner_id=owner_id, request_txt=request_txt)
        return {"status": "stand", "elements": int(((got or {}).get("side") or {}).get("elements") or 0)}
    from meshpipeline.cad import part_words as PW
    from meshpipeline.contracts.object_storage import get_object_store

    seen = parts_seen(read_check(session_id))
    if seen is None:
        # NOTES-CFD-1: a flow model with no parts to tie the words to - the notes alone, as the card asked
        if not (_read(session_id, MATCHES) or {}).get("notes_only"):
            return {"status": "none"}
        seen = NOTES_ONLY
    # session_id: the user's own pictures with their notes are read from it (NOTE-16, contracts/user_pictures)
    state = {"user_notes": list(user_notes or []), "request_txt": request_txt or "", "user_id": owner_id,
             "session_id": str(session_id or "")}
    route = str(seen.get("route") or ROUTE_FEA)
    consumer, purpose = _route_ask(route)
    started = time.time()
    # NOTES-CFD-1: on the flow route the notes themselves are read too, as the run's CFD reader reads them - in a
    # thread of its own, beside the parts reading (the two model calls are independent; one after the other they
    # cost their sum, side by side the longer of the two)
    notes_job = fea_job = None
    if route == ROUTE_CFD:
        import concurrent.futures
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="notes-read")
        notes_job = pool.submit(read_notes, state, session_id)
        pool.shutdown(wait=False)
    elif seen is not NOTES_ONLY:
        # NOTE-26: the cost plans with what the run plans with - the notes read with the team's standard, as the run
        # reads them - so they are read too, beside the parts reading (side by side: the longer of the two). EVERY
        # reading of an FEA part keeps them, sized or not: the reading after it plans "before" from them (the C5
        # knuckle, 27 Nov: a reading made before the stage had sized the part kept none, and the first requirement's
        # count line had no "before", so it was never said)
        import concurrent.futures
        fea_state: dict[str, Any] = dict(state)
        if isinstance(meshing_standard, Mapping):
            fea_state["meshing_standard"] = dict(meshing_standard)
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="fea-notes-read")
        fea_job = pool.submit(read_fea_notes, fea_state, session_id)
        pool.shutdown(wait=False)
    if seen is NOTES_ONLY:
        section = PW.section("none", note="no parts to tie the words to")
    else:
        try:
            with tempfile.TemporaryDirectory(prefix="part_words_") as tmp:
                store = get_object_store()
                pictures: list[Path] = []
                for p in seen.get("pictures") or []:
                    if p.get("name") in CARD_PICTURES:
                        continue
                    dest = Path(tmp) / f"{p.get('name')}.png"
                    try:
                        store.download_file(object_key=str(p.get("object_key")), destination=dest)
                        pictures.append(dest)
                    except Exception as exc:  # noqa: BLE001 - one picture fewer
                        logger.info("part matches: picture %s not read (%s)", p.get("name"), type(exc).__name__)
                # the kept 2D flow route's parts are read here and only here, so the read names its consumer itself
                # (engines/flow_2d_parts.CONSUMER; the NOTE-2 hygiene test finds every consumer by its literal)
                job = f"parts-{session_id}"
                if route == ROUTE_CFD:
                    asked = PW.ask(Path(tmp), list(seen["table"]), pictures, state, consumer="flow_2d_parts",
                                   purpose=purpose, job_id=job)
                else:
                    asked = PW.ask(Path(tmp), list(seen["table"]), pictures, state, consumer=consumer,
                                   purpose=purpose, job_id=job)
                section = asyncio.run(asked)
                section["pictures"] = [p["object_key"] for p in seen.get("pictures") or []]
        except Exception as exc:  # noqa: BLE001 - nothing read; the run asks again
            logger.warning("part matches: the reading failed (%s) - session=%s", type(exc).__name__, session_id)
            section = PW.section("failed", note=PW.UNREAD_WORDS)
    notes_sec = notes_job.result() if notes_job is not None else None
    # NOTE-26: the notes read with the team's standard, kept with the reading so the reading after it can plan the
    # plan as it stood before it (plan_cost.before_of) - notes that could not be read are no cost at all (one without
    # the standard and the picked faces would be the wrong number)
    fea_notes = fea_job.result() if fea_job is not None else None
    fea_inputs = None
    if fea_notes is not None:
        from meshpipeline.application import plan_cost
        fea_inputs = plan_cost.inputs(section, fea_notes[0], user_notes)
    now = _read(session_id, MATCHES)
    if now is not None and now.get("key") not in (None, key):
        logger.info("part matches: the notes changed while they were read - this reading dropped - session=%s",
                    session_id)
        return {"status": "superseded"}
    previous = (now or {}).get("previous")
    # THE REPLY NEVER WAITS FOR THE COST (NOTE-26): the reading is kept now, the cost after it - its line follows the
    # reply as its own message when it lands (agents/intake/plan_reply.count_owed)
    _write(session_id, MATCHES, {"key": key, "status": "done", "at": time.time(), "section": section,
                                 **({"notes": notes_sec} if notes_sec is not None else {}),
                                 **({"fea_inputs": fea_inputs, "cost_pending": True} if fea_inputs is not None else {}),
                                 "seconds": round(time.time() - started, 1)})
    logger.info("part matches: read in %.1fs - %d row(s) - session=%s", time.time() - started,
                len(section.get("entries") or []), session_id)
    if fea_notes is not None:
        from meshpipeline.application import plan_cost
        ai_state = {k: v for k, v in fea_state.items() if k != "user_notes"}
        cost = plan_cost.for_reading(session_id, section, user_notes, asked=fea_notes[0], base_asked=fea_notes[1],
                                     previous=previous if isinstance(previous, Mapping) else None, ai_state=ai_state)
        later = None
        if cost is None and not plan_cost.stage_sized(session_id) and plan_cost.sizing_under_way(session_id):
            # CHAT-N8: read while the stage was still sizing the part - nothing to cost against yet. Kept as waiting
            # for the sizing (never as "could not be worked out"), and read again when the sizing lands
            later = {"user_notes": json.loads(json.dumps(list(user_notes or []), default=str)),
                     "request_txt": str(request_txt or ""), "owner_id": str(owner_id or ""),
                     **({"standard": json.loads(json.dumps(dict(meshing_standard), default=str))}
                        if isinstance(meshing_standard, Mapping) else {})}
        keep_cost(session_id, key, cost, after_sizing=later)
        if later is not None and plan_cost.stage_sized(session_id):
            cost_when_sized(session_id)             # the sizing landed while this reading was kept
    return {"status": "done", "entries": len(section.get("entries") or [])}


def enqueue_stand(session_id: str, facts: Mapping | None, *, owner_id: str = "", request_txt: str = "",
                  standard: Mapping | None = None) -> bool:
    """NOTE-26: plan the stage card's count for nothing typed on the geometry worker (plan_cost.stand) when the stage
    sized the part and none is kept for this sizing and standard - asked at most once a while. Never raises."""
    from meshpipeline.application import plan_cost
    try:
        if not plan_cost.stand_wanted(session_id, facts, standard):
            return False
        from meshpipeline.contracts.geometry_check import enqueue_part_words
        return enqueue_part_words(session_id=session_id, owner_id=owner_id, user_notes=[], request_txt=request_txt,
                                  key=f"stand-{plan_cost.sizing_key(facts)}-{plan_cost.standard_key(standard)}",
                                  stand=True, **({"meshing_standard": json.loads(json.dumps(dict(standard),
                                                                                             default=str))}
                                                 if isinstance(standard, Mapping) else {}))
    except Exception as exc:  # noqa: BLE001 - the card shows the sizing's own count
        logger.warning("part matches: the card's count was not asked for (%s) - session=%s", type(exc).__name__,
                       session_id)
        return False


def keep_cost(session_id: str, key: str, cost: Mapping | None, *, after_sizing: Mapping | None = None) -> bool:
    """NOTE-26: the cost of a reading kept with it - only while the notes are still the ones it read (a newer
    requirement's reading has its own: a stale count is never kept, so never said). False when it was not kept.
    `after_sizing` (CHAT-N8): no cost because the stage was still sizing the part - kept with what reads the notes
    again once it is sized (cost_when_sized)."""
    now = _read(session_id, MATCHES)
    if now is None or now.get("key") != key or now.get("status") != "done":
        logger.info("part matches: the notes changed while they were costed - this cost dropped - session=%s",
                    session_id)
        return False
    got = {k: v for k, v in now.items() if k not in ("cost_pending", COST_AFTER_SIZING)}
    if cost is not None:
        got["cost"] = dict(cost)
    elif isinstance(after_sizing, Mapping):
        got[COST_AFTER_SIZING] = dict(after_sizing)
    _write(session_id, MATCHES, got)
    return True


#: CHAT-N8 (dev, 12 Dec, exercise_jion, "FEA please, static stress, 2 mm on the whole part"): the notes were read the
#: moment the check was confirmed, while the stage was still sizing the part - nothing to cost against, so the reading
#: was kept as "could not be worked out" and stayed so: the card showed "11.5 mm: our default", the chat said the
#: check's 0.76 mm on the thinnest wall as the plan, and nothing costed the 2 mm until the user's next message 90 s
#: later. A reading costed before the sizing landed is kept as WAITING FOR THE SIZING (said as still being worked out)
#: and read again the moment the sizing lands (geometry_check.store_plan_fact -> cost_when_sized)
RULE_COST_AFTER_SIZING = "CHAT-N8"
COST_AFTER_SIZING = "cost_after_sizing"


def waits_for_sizing(stored: Mapping | None, session_id: str) -> str:
    """CHAT-N8: a reading kept with no cost because the stage was still sizing the part: "sizing" while it still is,
    "sized" once it landed (read again: cost_when_sized), "" for any other reading (or a sizing that ended unsized:
    the run sizes it, and the reading is said as not costed). Never raises."""
    try:
        if not isinstance(stored, Mapping) or stored.get("cost") or not isinstance(stored.get(COST_AFTER_SIZING), Mapping):
            return ""
        from meshpipeline.application import plan_cost
        if plan_cost.stage_sized(session_id):
            return "sized"
        return "sizing" if plan_cost.sizing_under_way(session_id) else ""
    except Exception:  # noqa: BLE001 - not known: as before
        return ""


def cost_when_sized(session_id: str) -> bool:
    """CHAT-N8: THE SIZING LANDED - a reading of the notes kept while the stage was still sizing the part is read
    again now (the same notes, the same owner and standard), so its cost follows within seconds, not at the user's
    next message. True when it was queued. On a part Opus owns now (the OPUS_STAGE marker, as read_owed reads it: a
    reading made while the part was on an older route, then the part became Opus's) nothing is read again: Opus reads
    the user's words itself (clean-out wave 4 intake R1). Never raises."""
    try:
        stored = _read(session_id, MATCHES) or {}
        later = stored.get(COST_AFTER_SIZING)
        if stored.get("status") != "done" or stored.get("cost") or not isinstance(later, Mapping):
            return False
        from meshpipeline.application.geometry_check import read_opus_stage
        if read_opus_stage(session_id) is not None:
            logger.info("part matches: the notes are not read again after the sizing - the part is Opus's now - "
                        "session=%s", session_id)
            return False
        _tripwire("the notes read again after the sizing (part_matches.cost_when_sized)", session_id)
        from meshpipeline.application import plan_cost
        if not plan_cost.stage_sized(session_id):
            return False
        last = stored.get("previous")
        queued = enqueue_reading(session_id, str(stored.get("key") or ""), later.get("user_notes"),
                                 later.get("request_txt"), owner_id=str(later.get("owner_id") or ""),
                                 previous=last if isinstance(last, Mapping) else None,
                                 notes_only=bool(stored.get("notes_only")),
                                 standard=later.get("standard") if isinstance(later.get("standard"), Mapping) else None)
        logger.info("part matches: the notes read again now the part is sized (%s, %s) - session=%s",
                    RULE_COST_AFTER_SIZING, "queued" if queued else "not queued", session_id)
        return queued
    except Exception as exc:  # noqa: BLE001 - the user's next message reads them again
        logger.warning("part matches: the notes were not read again after the sizing (%s) - session=%s",
                       type(exc).__name__, session_id)
        return False


#: CHAT-N13 (dev, 12 Dec, session b5719080, exercise_jion): "FEA please, static stress, 2 mm on the whole part" typed
#: before the check was confirmed. The confirm's turn kept it as a note while the check was still measuring the part -
#: no parts to tie the words to yet ("waiting") - so no reading started, and none started when the measurement landed
#: seconds later: the card's poll then saw the notes unread ("ready") and stopped, and the check's own poll had stopped
#: at the confirm. The card had no size rows for 165 s, until the user's next message read them (the same steps four
#: minutes later were fine: there the measurement landed before the confirm's turn ended). Notes the plan holds are
#: now read BY THEMSELVES: kept while the part is still measured, they are read the moment it is (the check landing,
#: read_owed), and kept notes the card's own poll finds unread are read there and then (read_kept) - never at the
#: user's next message
RULE_READ_WHEN_MEASURED = "CHAT-N13"
#: the notes owed a reading once the part is measured, beside the check (the privacy sweep deletes it)
OWED = "notes_owed.json"


def read_kept(session: Any, *, owner_id: str = "", standard: Mapping | None = None,
              shown: Mapping | None = None) -> dict | None:
    """NOTE-50, CHAT-N13: THE PLAN'S KEPT NOTES ARE READ BY THEMSELVES. Kept notes not read yet ("ready") are read
    now; kept while the check still measures the part ("waiting"), they are kept beside it with what reads them, and
    read the moment it is measured (read_owed - at once, when it landed meanwhile). `shown`: the card's view already
    read (else it is read here). Answers the card's view as it now stands. Never raises."""
    got = shown if shown is not None else view(session, owner_id=owner_id)
    try:
        if not isinstance(got, Mapping) or not kept_notes_due(session):
            return got
        status = got.get("status")
        if status == "ready":
            return finalize(session, owner_id=owner_id, standard=standard) or got
        if status != "waiting":
            return got
        sid = str(getattr(session, "id", "") or "")
        _write(sid, OWED, {"at": time.time(), "owner_id": str(owner_id or getattr(session, "owner_id", "") or ""),
                           "user_notes": json.loads(json.dumps(list(getattr(session, "user_notes", None) or []),
                                                               default=str)),
                           "request_txt": str(getattr(session, "request_txt", None) or ""),
                           **({"standard": json.loads(json.dumps(dict(standard), default=str))}
                              if isinstance(standard, Mapping) else {})})
        logger.info("part matches: the notes are read once the part is measured (%s) - session=%s",
                    RULE_READ_WHEN_MEASURED, sid)
        if read_owed(sid):                          # measured while this was kept: read now
            return view(session, owner_id=owner_id) or got
        return got
    except Exception as exc:  # noqa: BLE001 - the user's next message reads them
        logger.warning("part matches: the kept notes were not read (%s)", type(exc).__name__)
        return got


def read_owed(session_id: str) -> bool:
    """CHAT-N13: THE PART IS MEASURED - notes kept while it was still measured (read_kept) are read now, with the same
    owner and standard, once. Called where the check lands (geometry_check._land_named). True when a reading was
    queued. On a part Opus owns now (the OPUS_STAGE marker, kept in step with engineer_chat.owns: this runs on a
    worker with no session row, so opus_reads on a stand-in could not see it) the owed reading is dropped, never
    run: Opus reads the user's words itself (clean-out intake R2, 20 Dec). Never raises."""
    try:
        owed = _read(session_id, OWED)
        if not owed or not owed.get("user_notes"):
            return False
        from meshpipeline.application.geometry_check import read_check, read_opus_stage
        if read_opus_stage(session_id) is not None:
            _write(session_id, OWED, {})
            logger.info("part matches: the kept notes are not read - the part is Opus's now - session=%s", session_id)
            return False
        _tripwire("the kept notes read once measured (part_matches.read_owed)", session_id)
        if parts_seen(read_check(session_id)) is None:
            return False                            # not measured yet: kept for the landing that measures it
        _write(session_id, OWED, {})
        from types import SimpleNamespace
        owner = str(owed.get("owner_id") or "")
        held = SimpleNamespace(id=session_id, user_notes=list(owed["user_notes"]),
                               request_txt=str(owed.get("request_txt") or ""), owner_id=owner, job_id=None,
                               messages=[])
        standard = owed.get("standard")
        got = _view(held, owner_id=owner, start=True, standard=standard if isinstance(standard, Mapping) else None)
        queued = isinstance(got, Mapping) and got.get("status") == "reading"
        logger.info("part matches: the notes kept while the part was measured - %s (%s) - session=%s",
                    "read now" if queued else "nothing to read", RULE_READ_WHEN_MEASURED, session_id)
        return queued
    except Exception as exc:  # noqa: BLE001 - the card's poll or the user's next message reads them
        logger.warning("part matches: the notes kept while the part was measured were not read (%s) - session=%s",
                       type(exc).__name__, session_id)
        return False


# #
# 4. the run
# #

def opus_run(state: Mapping | None) -> bool:
    """A RUN OPUS OWNS (pipeline/opus_run.owns, the run's one check): read on the run's state as the stage settled it -
    without a model spec, whose own record may predate Opus owning the part. False for no state. Never raises."""
    if not isinstance(state, Mapping):
        return False
    try:
        from meshpipeline.pipeline import opus_run as OR
        return bool(OR.owns({k: v for k, v in state.items() if k != "model_spec"}))
    except Exception:  # noqa: BLE001 - unknown owner: Opus's run, no older reading steers it (wave 5 decision 2)
        return True


def for_run(session_id: str, user_notes, request_txt, *, state: Mapping | None = None) -> dict | None:
    """The reading the user saw before approving, with their picks, for the run's state (cad/part_words.from_stored
    takes it); None when there is none for the notes as they stand, and on a run Opus owns (`state`, opus_run): a
    reading kept while the part was on an older route (a shell later settled as a solid) never steers Opus's run -
    Opus read every word itself (application R17). Never raises."""
    if opus_run(state):
        logger.info("part matches: Opus's run - no reading of the notes handed to it - session=%s", session_id)
        return None
    _tripwire("the part-words reading for the run (part_matches.for_run)", state)
    try:
        from meshpipeline.application.geometry_check import read_check
        seen = parts_seen(read_check(session_id))
        stored = _read(session_id, MATCHES)
        if seen is None or stored is None or stored.get("status") != "done":
            return None
        notes = notes_of(user_notes, request_txt)
        if stored.get("key") != key_of(notes, seen["table"]):
            return None
        reading = section_of(stored)
        if reading.get("status") != "used":
            return None
        args = str((stored.get("cost") or {}).get("ai_args") or "")
        # NOTE-26: the AI step's decision made when these words were costed goes with them, so the run plans the count
        # the user was told (engines/fea_driver.plan_step_ai; checked again on the run's own part)
        return {**reading, "ai_args": args} if args else reading
    except Exception as exc:  # noqa: BLE001 - the run reads the notes itself
        logger.warning("part matches: the reading was not handed to the run (%s)", type(exc).__name__)
        return None


#: NOTE-26: the reading whose count line was said (one line per reading, never one for notes since changed)
COUNT_SAID = "part_cost_said.json"


def count_now(session: Any) -> dict | None:
    """NOTE-61: the count the run would plan with the notes as they stand - the cost of their current reading ("after",
    the run's own "Estimated before meshing", NOTE-26) - else, while it is not costed, the count the notes state in
    code (fea_driver.typed_count: the count the run aims at). {"elements", "at_least", ..., "source": "cost" | "asked",
    "mode"} or None when the notes set no count and no cost has landed, and on a part Opus owns (opus_reads). Never
    raises."""
    try:
        if opus_reads(session):
            return None
        _tripwire("the part-words count (part_matches.count_now)", session)
        from meshpipeline.application.geometry_check import read_check
        sid = str(getattr(session, "id", "") or "")
        own = getattr(session, "user_notes", None)
        seen = parts_seen(read_check(sid))
        stored = _read(sid, MATCHES)
        if seen is not None and stored is not None and stored.get("status") == "done" and stored.get("cost"):
            notes = notes_of(own, getattr(session, "request_txt", None))
            after = (stored["cost"] or {}).get("after") or {}
            if stored.get("key") == key_of(notes, seen["table"]) and int(after.get("elements") or 0) > 0:
                return {**dict(after), "source": "cost",
                        "at_least": bool(after.get("at_least") or (stored["cost"] or {}).get("floor"))}
        from meshpipeline.engines.fea_driver import typed_count
        typed = typed_count({"user_notes": own or []})
        if typed and int(typed.get("elements") or 0) > 0:
            return {"elements": int(typed["elements"]), "mode": typed.get("mode") or "about", "source": "asked"}
        return None
    except Exception as exc:  # noqa: BLE001 - the card shows its own count
        logger.warning("part matches: the count now was not read (%s)", type(exc).__name__)
        return None


def count_owed(session: Any) -> dict | None:
    """NOTE-26: the cost of the reading of the notes as they stand, when it has landed and its line is not said yet:
    {"key", "cost"}; None otherwise (still costing, nothing to say, said, the notes changed, or a part Opus owns:
    opus_reads). Never raises."""
    try:
        if opus_reads(session):
            return None
        _tripwire("the part-words cost line (part_matches.count_owed)", session)
        from meshpipeline.application.geometry_check import read_check
        sid = str(getattr(session, "id", "") or "")
        seen = parts_seen(read_check(sid))
        stored = _read(sid, MATCHES)
        if seen is None or stored is None or stored.get("status") != "done" or not stored.get("cost"):
            return None
        notes = notes_of(getattr(session, "user_notes", None), getattr(session, "request_txt", None))
        if stored.get("key") != key_of(notes, seen["table"]):
            return None
        if (_read(sid, COUNT_SAID) or {}).get("key") == stored["key"]:
            return None
        return {"key": stored["key"], "cost": dict(stored["cost"])}
    except Exception as exc:  # noqa: BLE001 - no line said
        logger.warning("part matches: the count line was not looked up (%s)", type(exc).__name__)
        return None


def count_said(session_id: str, key: str) -> None:
    """NOTE-26: the count line of the reading `key` was said (or had nothing to say): it is never said again."""
    _write(session_id, COUNT_SAID, {"key": key, "at": time.time()})


__all__ = ["CARD_PICTURES", "CARD_VIEWS", "MODEL", "NOTES_ONLY", "before_run", "finalize", "flow_route", "notes_lines",
           "read_notes", "model_bytes", "readable", "MATCHES", "PARTS_KEY", "PICKS", "PICTURE_NAMES", "ROUTE_CFD", "ROUTE_FEA", "copy_parts",
           "enqueue_reading", "for_run", "key_of", "cost_when_sized", "waits_for_sizing", "COST_AFTER_SIZING", "OWED", "kept_notes_due", "read_kept", "read_owed", "notes_of", "parts_seen", "parts_words", "picture_keys",
           "rows_of", "run_reading", "size_words", "store_parts", "section_of", "view", "with_faces"]
