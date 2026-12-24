# Responsibility: The job record kept for a whole conversation: the engineer's folder (session.json with every message, build, checklist, decision and verdict; the part's scene; every mesh's measured numbers; the pictures) packed into the object store under the chat session, and brought back on any worker - before Proceed, in the run, and for every change after it.
# Owns: the record's object key (artifact_keys.engineer_record_key) and what goes into it (small files only: the meshes themselves stay with their jobs); the messages sent during a run, one slot each beside it (engineer_midrun_key), until the run, a save or a restore takes them in; the claim that gives one message its own build once.
# Boundaries: storage and paths only; it reads nothing for meaning. A record that cannot be saved never ends a turn (the caller carries on, and says so in its log). One that cannot be READ is never taken for "there is none" (RecordUnread): a build waits for it (restored).
# Collaborates with: engineer/session.py (the folder it writes), engines/fea_engineer.py (the run), application/engineer_chat.py (the talk before Proceed).
from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import shutil
import tarfile
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from meshpipeline.engineer import bodies as BODIES
from meshpipeline.engineer.gmsh_prep import KEPT_FILES

logger = logging.getLogger(__name__)

#: the files of a build that the record keeps (its measured numbers and arrays, what was asked and what came back)
BUILD_FILES = ("mesh_facts.json", "mesh_facts.npz", "result.json", "job.json")
#: the most a record may hold, so a run with very many builds never stores a huge object
MAX_BYTES = 400 * 1024 ** 2
#: what a record that grows past it leaves out: pictures and arrays, never a number or a word
DROPPED = (".png", ".npz")


def _members(folder: Path) -> list[Path]:
    """What the record keeps, what is needed most first: the conversation and every number, the part's own reading (no message is
    answered without it), the arrays of the mesh they have, those of the other builds from the newest, then the pictures."""
    keep: list[Path] = []
    for p in sorted(folder.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(folder)
        top = rel.parts[0]
        if rel.as_posix() in ("session.json", "card.json", "timings.jsonl"):
            keep.append(p)
        elif top == "scene" and p.suffix in (".json", ".npz"):
            if p.name not in KEPT_FILES or not p.with_suffix(".brep").exists():      # (the facts of a shape are nothing without it)
                keep.append(p)
        elif top == "builds" and p.name in BUILD_FILES:
            keep.append(p)
        elif top == "pictures" and p.suffix in (".png", ".jpg", ".webp"):
            keep.append(p)
        elif top == "said_pictures" and p.suffix == ".url":
            keep.append(p)        # the pictures of the kept conversation (session.SAID_PICTURES)
    try:
        s = json.loads((folder / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = {}
    built = list(s.get("builds") or {})

    def order(p: Path) -> tuple[int, float]:
        top, *under = p.relative_to(folder).parts
        if p.suffix not in DROPPED:
            return 0, 0
        if top == "scene":
            return 1, 0
        if top == "builds":
            bid = under[0]
            return (2, 0) if bid == s.get("delivered") else (3, -(built.index(bid) if bid in built else -1))
        return 4, -p.stat().st_mtime
    return sorted(keep, key=order)


def pack(folder: Path, dest: Path) -> Path:
    left = MAX_BYTES
    # (packed lightly: it is stored twice in a turn of the chat, before anything of it is shown, and the tightest packing takes
    # three to eight times as long for a tenth less)
    with tarfile.open(dest, "w:gz", compresslevel=1) as tar:
        for p in _members(folder):
            size = p.stat().st_size
            if size > left and p.suffix in DROPPED:
                continue              # (what does not fit is left out, the least needed first; the numbers stay)
            left -= size
            tar.add(p, arcname=p.relative_to(folder).as_posix())
    return dest


def repoint(folder: Path) -> None:
    """Every path in the record's builds pointed at this folder (the record was written on another worker). A part's reading
    that came without its arrays is no reading: it is taken away, so the part is read again."""
    scene = folder / "scene" / "scene.json"
    if scene.exists() and not scene.with_suffix(".npz").exists():
        shutil.rmtree(scene.parent)
    path = folder / "session.json"
    if not path.exists():
        return
    s = json.loads(path.read_text(encoding="utf-8"))
    for b in (s.get("builds") or {}).values():
        for k in ("mesh_path", "facts_path", "arrays_path"):
            v = str(b.get(k) or "").replace("\\", "/")
            at = v.rfind("/builds/")
            if at < 0:
                continue
            moved = folder / v[at + 1:]
            b[k] = str(moved) if moved.exists() else ""       # a file the record left out: not measured again
    path.write_text(json.dumps(s, indent=1, default=str), encoding="utf-8")


class RecordUnread(OSError):
    """The conversation's record could not be read just now: there may be one, so it is never taken for none."""


class RecordDamaged(RecordUnread):
    """What the store holds of it was fetched and does not open."""


def _store(store: Any) -> Any:
    if store is None:
        from meshpipeline.contracts.object_storage import get_object_store
        store = get_object_store()
    return store


def _fetch(store: Any, key: str, dest: Path) -> bool:
    """One stored tar.gz unpacked into dest (made). False when there is none."""
    if not store.exists(object_key=key):
        return False
    from dataclasses import replace

    from meshpipeline.sandbox.safe_extract import default_limits, safe_extract_tar
    with tempfile.TemporaryDirectory() as tmp:
        tgz = Path(tmp) / "in.tar.gz"
        store.download_file(object_key=key, destination=tgz)
        limits = replace(default_limits(), max_archive_bytes=max(tgz.stat().st_size + 1, 1),
                         max_total_uncompressed_bytes=2 * MAX_BYTES, max_file_bytes=MAX_BYTES)
        out = Path(tmp) / "out"
        try:
            safe_extract_tar(path=tgz, dest=out, limits=limits)
        except Exception as exc:
            raise RecordDamaged(f"{type(exc).__name__}: {exc}") from exc
        Path(dest).mkdir(parents=True, exist_ok=True)
        shutil.copytree(out, dest, dirs_exist_ok=True)
    return True


def _link_new(src: str, dst: str) -> str:
    """One file of an earlier attempt beside this one's, without a second copy of its bytes where the disk can."""
    if not os.path.exists(dst):
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
    return dst


def meshes_of_before(here: Path) -> list[str]:
    """THE MESHES OF THIS RUN'S LAST ATTEMPT, brought beside the record that names them (it keeps a build's numbers, never
    its mesh): the mesh a check refused, and every one before it, can be looked at, mended at one place and delivered
    again, not only built anew. The builds that got their mesh back; [] on a run's first attempt."""
    name, _, mine = here.parent.name.rpartition("_")
    path = here / "session.json"
    if name != "attempt" or not mine.isdigit() or not path.exists():
        return []
    before = [here.parent.parent / f"attempt_{k}" / here.name for k in range(int(mine) - 1, 0, -1)]
    last = next((p for p in before if (p / "session.json").exists()), None)
    if last is None:
        return []
    s, was = (json.loads((p / "session.json").read_text(encoding="utf-8")) for p in (here, last))
    back = []
    for bid, b in (s.get("builds") or {}).items():
        old, src = (was.get("builds") or {}).get(bid) or {}, last / "builds" / bid
        if b.get("mesh_path") or not old.get("mesh_path") or not src.is_dir():
            continue
        shutil.copytree(src, here / "builds" / bid, dirs_exist_ok=True, copy_function=_link_new)
        for k in ("mesh_path", "facts_path", "arrays_path"):
            v = str(old.get(k) or "").replace("\\", "/")
            moved = here / v[v.rfind("/builds/") + 1:] if "/builds/" in v else None
            if moved is not None and moved.exists():
                b[k] = str(moved)
        if b.get("mesh_path"):
            back.append(bid)
    if back:
        path.write_text(json.dumps(s, indent=1, default=str), encoding="utf-8")
    return back


# ------------------------------------------------------------------------------- messages sent during a run
# ONE SLOT PER MESSAGE (review 3): a message is never read, changed and written back with another, so two sent close
# together, or one sent while the record is saved, are both kept. Slot n is written only if nothing is there (the
# store's create-if-absent, read back to be sure); slots are never removed, so the first empty slot is always the
# end; a slot the stored record holds is overwritten by a short "taken" stub and its pictures removed. A message
# that gets its own build is claimed once (claim_midrun), so two workers never build it twice.

#: the most slots one conversation ever holds (a backstop for a store that answers wrongly, never reached)
MAX_SLOTS = 100_000
#: A MESSAGE NOBODY TYPED (lead decision, wave 13: words nobody typed are never the user's words): a turn sent while a
#: run goes that is the app's text - a send-back card's press (api/v1/simulation._to_opus), a turn the app asks itself
#: (engineer_chat.ask with a kind) - is kept like any message, so the run sees the request, but its note carries
#: TOLD: True and its chat row is a "told" one. Every reader gives it to Opus as a fact of the turn, never as the user's
#: words: never in s["said"] (the quote and numbers checks' list), never quoted back to them as theirs.
TOLD = "told"


def typed(note: Any) -> bool:
    """Whether a message sent during a run is the user's own typing (not one marked TOLD)."""
    return isinstance(note, dict) and not note.get(TOLD)


def typed_words(note: Any) -> str:
    """The user's own words of a message sent during a run: "" for one nobody typed (TOLD)."""
    return str(note.get("words") or "") if typed(note) else ""


def _slot_key(session_id: str, n: int) -> str:
    from meshpipeline.artifact_keys import engineer_midrun_key
    return engineer_midrun_key(str(session_id), f"slot/{n:06d}.json")


def _picture_key(session_id: str, note_id: str, name: str) -> str:
    from meshpipeline.artifact_keys import engineer_midrun_key
    return engineer_midrun_key(str(session_id), f"pictures/{note_id}/{Path(str(name)).name}")


def _create(store: Any, local: Path, key: str) -> bool:
    """Write `local` as `key` only if nothing is there: True if this call wrote it. Only by the store's own atomic
    create: never a check then a write, which lets two writers both win (a message lost, or built twice) - a store
    without one is refused, and said at the process's start (contracts/object_storage.say_if_no_atomic_create)."""
    from meshpipeline.contracts.object_storage import NO_ATOMIC_CREATE, StorageError, can_create_atomically
    if not can_create_atomically(store):
        raise StorageError(NO_ATOMIC_CREATE)
    return bool(store.create_object_if_absent(local_path=local, object_key=key, content_type="application/json"))


def _get_json(store: Any, key: str) -> Any:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "o.json"
        store.download_file(object_key=key, destination=p)
        return json.loads(p.read_text(encoding="utf-8"))


def _put_json(store: Any, key: str, data: Any) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "o.json"
        p.write_text(json.dumps(data, default=str), encoding="utf-8")
        store.upload_file(local_path=p, object_key=key, content_type="application/json")


def _hint(folder: Path | None) -> int:
    """The first slot the record in `folder` has not read (every slot below it exists)."""
    try:
        s = json.loads((Path(folder) / "session.json").read_text(encoding="utf-8")) if folder else {}
        return max(0, int(s.get("midrun_slot_next") or 0))
    except (OSError, ValueError, TypeError):
        return 0


def _answer_key(session_id: str, note_id: str) -> str:
    from meshpipeline.artifact_keys import engineer_midrun_key
    return engineer_midrun_key(str(session_id), f"answer/{note_id}.json")


def _with_answer(store: Any, session_id: str, note: Any) -> Any:
    """A note kept the moment it was sent, with the answer the engineer gave it once that is kept (add_answer)."""
    if not isinstance(note, dict) or note.get("taken") or note.get("answer") or not note.get("id"):
        return note
    key = _answer_key(session_id, str(note["id"]))
    try:
        if not store.exists(object_key=key):
            return note
        got = _get_json(store, key)
    except Exception:  # noqa: BLE001 - the words are what count; the answer is the chat's
        return note
    if not isinstance(got, dict):
        return note
    pictures = list(note.get("pictures") or [])
    pictures += [p for p in got.get("pictures") or [] if p not in pictures]
    return {**note, "answer": str(got.get("answer") or ""), "chat": got.get("chat") or note.get("chat") or [],
            "pictures": pictures, "about": str(got.get("about") or "")}


def _slots(store: Any, session_id: str, start: int):
    """(n, the slot's note) for every slot from `start` up to the first empty one."""
    for n in range(start, MAX_SLOTS):
        key = _slot_key(session_id, n)
        if not store.exists(object_key=key):
            return
        yield n, _with_answer(store, session_id, _get_json(store, key))


def add_answer(folder: Path, session_id: str, note_id: str, answer: str, chat: list[dict[str, Any]],
               pictures: list[str] | None = None, *, about: str = "", store: Any = None) -> bool:
    """The engineer's answer to a message kept the moment it was sent (live run 4, 16 Dec: a message kept only after
    the 13-20 s answer missed a first build that started 6 s after Proceed): beside its slot, read with it - with
    the pictures the answer's turn drew (the picked faces), copied from folder/pictures - and `about`, what the engineer
    read the message as: "fits_plan", "changes_plan" or "question" (engineer/tools.ABOUT_RUN)."""
    try:
        store = _store(store)
        kept = []
        for name in pictures or []:
            src = Path(folder) / "pictures" / Path(str(name)).name
            if src.is_file():
                store.upload_file(local_path=src, object_key=_picture_key(str(session_id), str(note_id), src.name))
                kept.append(src.name)
        _put_json(store, _answer_key(session_id, note_id),
                  {"id": note_id, "answer": answer, "chat": chat, "pictures": kept, "about": about})
        return True
    except Exception:  # noqa: BLE001 - the message itself is kept; only the answer's copy is not
        logger.warning("engineer record: the answer to a message sent during the run was not kept", exc_info=True)
        return False


def mark_building(session_id: str, job_id: str, *, store: Any = None) -> None:
    """This run is about to start its first build: a message kept from now on goes into the next run, unless this
    run's last look claims it first (decide_midrun)."""
    from meshpipeline.artifact_keys import engineer_midrun_key
    _put_json(_store(store), engineer_midrun_key(str(session_id), f"building/{job_id}.json"), {"job": job_id})


def building(session_id: str, job_id: str, *, store: Any = None) -> bool:
    from meshpipeline.artifact_keys import engineer_midrun_key
    return bool(job_id) and _store(store).exists(object_key=engineer_midrun_key(str(session_id),
                                                                                f"building/{job_id}.json"))


def decide_midrun(session_id: str, note_id: str, into: str, job_id: str, *, store: Any = None) -> str:
    """WHERE A MESSAGE SENT DURING A RUN GOES, decided once: "this" (the run takes it into its mesh, before its first
    build) or "next" (the mesh is handed over first, then a change run builds it). The first to write wins - the run
    as it takes the message in, or the talk that kept it after the run marked its first build - and both read back
    the decision in force, so what the user is told and what the run does never differ."""
    from meshpipeline.artifact_keys import engineer_midrun_key
    store = _store(store)
    key = engineer_midrun_key(str(session_id), f"into/{note_id}.json")
    with tempfile.TemporaryDirectory() as tmp:
        body = Path(tmp) / "into.json"
        body.write_text(json.dumps({"id": note_id, "into": into, "job": job_id}), encoding="utf-8")
        _create(store, body, key)
    return str((_get_json(store, key) or {}).get("into") or into)


def add_midrun(folder: Path, session_id: str, note: dict[str, Any], *, store: Any = None,
               why: list[str] | None = None) -> bool:
    """A message sent while a run was going (engineer.session.midrun_note: the user's words, picks and pictures and
    the engineer's answer) kept in its own slot beside the record: the run owns the record while it goes, so the run
    (read_midrun) or the record's next save or restore takes it in. False (logged) when it could not be kept; `why`,
    when given, gets the reason in plain words (kept beside the reply: engineer_chat.run_talk)."""
    why = why if why is not None else []
    if not session_id or not note.get("id"):
        why.append("no session or no message id")
        return False
    try:
        store, sid, nid = _store(store), str(session_id), str(note["id"])
        for name in note.get("pictures") or []:
            src = Path(folder) / "pictures" / str(name)
            if src.is_file():
                store.upload_file(local_path=src, object_key=_picture_key(sid, nid, src.name))
        with tempfile.TemporaryDirectory() as tmp:
            body = Path(tmp) / "note.json"
            body.write_text(json.dumps(note, default=str), encoding="utf-8")
            for n in range(_hint(folder), MAX_SLOTS):
                key = _slot_key(sid, n)
                # (read back: a store that let a second writer in would show the other note here - then the next slot)
                if _create(store, body, key) and str((_get_json(store, key) or {}).get("id")) == nid:
                    return True
        why.append(f"no free slot from {_hint(folder)}")
        return False
    except Exception as exc:  # noqa: BLE001 - the answer was given; only its keeping failed, said in the log
        logger.warning("engineer record: a message sent during the run was not kept for session %s", session_id,
                       exc_info=True)
        why.append(f"{type(exc).__name__}: {exc}"[:500])
        return False


def _pictures_in(store: Any, session_id: str, note: dict[str, Any], folder: Path) -> None:
    for name in note.get("pictures") or []:
        key = _picture_key(session_id, str(note.get("id")), str(name))
        if store.exists(object_key=key):
            (Path(folder) / "pictures").mkdir(parents=True, exist_ok=True)
            store.download_file(object_key=key, destination=Path(folder) / "pictures" / Path(str(name)).name)


def read_midrun(session_id: str, folder: Path, skip: Any = (), *, store: Any = None) -> list[dict[str, Any]]:
    """The messages sent during this run that `skip` does not hold yet, for the run itself to take up (engineer.session
    take_in); their pictures are copied into folder/pictures. [] when there are none or they cannot be read."""
    if not session_id:
        return []
    store, seen, out = _store(store), set(skip or ()), []
    for _n, note in _slots(store, str(session_id), _hint(folder)):
        if note.get("taken") or note.get("id") in seen:
            continue
        _pictures_in(store, str(session_id), note, folder)
        out.append(note)
    return out


def _take_midrun(folder: Path, session_id: str, store: Any) -> list[tuple[int, str]]:
    """The messages in the slots taken into the record, each once (by its id): its chat entries in time order, the
    user's words (never a message nobody typed: TOLD), the note itself (for the next turn to take up) and its
    pictures. Returns (slot, id) of every slot read - all of them now in the record."""
    path = Path(folder) / "session.json"
    if not path.exists():
        return []
    s = json.loads(path.read_text(encoding="utf-8"))
    done = set(s.get("midrun_merged") or [])
    read: list[tuple[int, str]] = []
    # from the first slot not yet emptied (a slot this record read may still hold its note: emptied at this save)
    nxt = int(s.get("midrun_slot_clean") or 0)
    clean = None
    for n, note in _slots(store, str(session_id), nxt):
        nxt = n + 1
        if note.get("taken"):
            continue
        clean = n if clean is None else clean
        read.append((n, str(note.get("id"))))
        if note.get("id") in done:
            continue
        s.setdefault("chat", []).extend(note.get("chat") or [])
        if typed(note):
            # (only the user's own typing: a message nobody typed is the app's text, never their words - TOLD)
            s.setdefault("said", []).append(str(note.get("words") or ""))
        s.setdefault("midrun", []).append({**{k: note.get(k) for k in ("id", "time", "words", "picks", "pictures",
                                                                        "answer", "about")},
                                           **({TOLD: True} if not typed(note) else {})})
        _pictures_in(store, str(session_id), note, Path(folder))
        done.add(note.get("id"))
    s["chat"] = sorted(s.get("chat") or [], key=lambda e: float(e.get("time") or 0))
    s["midrun_merged"] = sorted(str(i) for i in done if i)
    s["midrun_slot_next"] = max(nxt, int(s.get("midrun_slot_next") or 0))
    s["midrun_slot_clean"] = nxt if clean is None else clean
    path.write_text(json.dumps(s, indent=1, default=str), encoding="utf-8")
    return read


def _drop_midrun(session_id: str, taken: list[tuple[int, str]], store: Any) -> None:
    """The slots the stored record now holds, emptied to a "taken" stub (the slot stays: the end stays findable)
    and their pictures removed. Only those: a message sent since sits in a later slot, untouched."""
    for n, nid in taken:
        key = _slot_key(session_id, n)
        note = _get_json(store, key) if store.exists(object_key=key) else None
        if not note or str(note.get("id")) != nid or note.get("taken"):
            continue
        for name in note.get("pictures") or []:
            pkey = _picture_key(session_id, nid, str(name))
            if store.exists(object_key=pkey):
                store.delete_object(object_key=pkey)
        akey = _answer_key(session_id, nid)
        if store.exists(object_key=akey):
            store.delete_object(object_key=akey)
        _put_json(store, key, {"id": nid, "taken": True})


def claim_midrun(session_id: str, note_id: str, by: str, *, delivered: bool = False, store: Any = None) -> bool:
    """True for the one caller that may build this message (the run's end, or a talk that found the run over):
    the claim is written only if nothing is there, so the same message is never built twice. `delivered`: whether
    the run `by` delivered a mesh (the change run started for the message starts from it, or says it cannot)."""
    from meshpipeline.artifact_keys import engineer_midrun_key
    store = _store(store)
    with tempfile.TemporaryDirectory() as tmp:
        body = Path(tmp) / "claim.json"
        body.write_text(json.dumps({"id": note_id, "by": by, "delivered": bool(delivered)}), encoding="utf-8")
        key = engineer_midrun_key(str(session_id), f"claim/{note_id}.json")
        return _create(store, body, key) and str((_get_json(store, key) or {}).get("by")) == by


def claimer(session_id: str, note_id: str, *, store: Any = None) -> dict[str, Any] | None:
    """Who claimed this message ({"by": job, "delivered": bool}), None when nobody has."""
    from meshpipeline.artifact_keys import engineer_midrun_key
    store = _store(store)
    key = engineer_midrun_key(str(session_id), f"claim/{note_id}.json")
    try:
        if not store.exists(object_key=key):
            return None
        got = _get_json(store, key)
    except Exception:  # noqa: BLE001 - unread: treated as unclaimed (the message then goes into the next build)
        return None
    return got if isinstance(got, dict) else None


def mark_settled(session_id: str, job_id: str, *, store: Any = None) -> None:
    """The job's end has dealt with what was sent during it (a change run started, or the user told why not): the
    console stops waiting for its line."""
    from meshpipeline.artifact_keys import engineer_midrun_key
    _put_json(_store(store), engineer_midrun_key(str(session_id), f"settled/{job_id}.json"), {"job": job_id})


def settled(session_id: str, job_id: str, *, store: Any = None) -> bool:
    from meshpipeline.artifact_keys import engineer_midrun_key
    return bool(job_id) and _store(store).exists(object_key=engineer_midrun_key(str(session_id),
                                                                                f"settled/{job_id}.json"))


def mark_run_over(session_id: str, job_id: str, *, store: Any = None) -> None:
    """This run's engineer is done with it: a message sent from now on is not read by it (the talk that keeps one
    looks here, and starts its build itself)."""
    from meshpipeline.artifact_keys import engineer_midrun_key
    _put_json(_store(store), engineer_midrun_key(str(session_id), f"over/{job_id}.json"), {"job": job_id})


def run_over(session_id: str, job_id: str, *, store: Any = None) -> bool:
    from meshpipeline.artifact_keys import engineer_midrun_key
    return bool(job_id) and _store(store).exists(object_key=engineer_midrun_key(str(session_id),
                                                                                f"over/{job_id}.json"))


def leftovers(session_id: str, *, store: Any = None) -> list[dict[str, Any]]:
    """The messages of this conversation no run or turn has taken up yet: the stored record's untaken notes and
    every slot it has not read. Read-only (the record is not stored again)."""
    if not session_id:
        return []
    store = _store(store)
    with tempfile.TemporaryDirectory() as tmp:
        here = Path(tmp) / "rec"
        try:
            there = restore(str(session_id), here, store=store)
        except RecordUnread:            # (what the slots hold is still theirs)
            there = False
        if there:
            s = json.loads((here / "session.json").read_text(encoding="utf-8"))
            return [n for n in s.get("midrun") or [] if not n.get("taken")]
        return [n for _n, n in _slots(store, str(session_id), 0) if not n.get("taken")]


def save(folder: Path, session_id: str, *, store: Any = None) -> bool:
    """The record of this conversation, stored - with the messages sent during a run taken in first. False (logged)
    when it could not be."""
    if not session_id or not (Path(folder) / "session.json").exists():
        return False
    try:
        from meshpipeline.artifact_keys import engineer_record_key
        store = _store(store)
        taken: list[tuple[int, str]] = []
        try:
            taken = _take_midrun(Path(folder), str(session_id), store)
        except Exception:  # noqa: BLE001 - they stay beside the record for the next save or restore
            logger.warning("engineer record: the messages sent during the run were not taken in", exc_info=True)
        with tempfile.TemporaryDirectory() as tmp:
            tgz = pack(Path(folder), Path(tmp) / "record.tar.gz")
            store.upload_file(local_path=tgz, object_key=engineer_record_key(str(session_id)),
                              content_type="application/gzip")
        timings = Path(folder) / "timings.jsonl"
        if timings.exists():
            # (beside the record, as plain lines: where the time went, read with no shell on the worker)
            from meshpipeline.artifact_keys import engineer_timings_key
            try:
                store.upload_file(local_path=timings, object_key=engineer_timings_key(str(session_id)),
                                  content_type="application/x-ndjson")
            except Exception:  # noqa: BLE001 - the record holds them too
                logger.info("engineer record: the timing lines were not stored beside it", exc_info=True)
        if taken:
            try:
                _drop_midrun(str(session_id), taken, store)
            except Exception:  # noqa: BLE001 - taken in again next time is harmless (by id)
                logger.info("engineer record: the slots taken in were not emptied", exc_info=True)
        return True
    except Exception:  # noqa: BLE001 - the turn stands; the next one starts from what this worker has
        logger.warning("engineer record: not saved for session %s", session_id, exc_info=True)
        return False


def restore(session_id: str, dest: Path, *, store: Any = None) -> bool:
    """The conversation's record brought into dest (an empty or missing folder), the messages sent during a run that has
    not saved it since taken in (emptied at the next save). False ONLY when there is none. RecordUnread when that cannot
    be known or read just now, with nothing left in dest: whoever goes on as if there were none has Opus work without a
    word the user said, and stores an empty record over the real one."""
    if not session_id:
        return False
    try:
        from meshpipeline.artifact_keys import engineer_record_key
        store = _store(store)
        if not _fetch(store, engineer_record_key(str(session_id)), Path(dest)):
            return False
        repoint(Path(dest))
        _take_midrun(Path(dest), str(session_id), store)
        return (Path(dest) / "session.json").exists()
    except Exception as exc:
        (Path(dest) / "session.json").unlink(missing_ok=True)
        if isinstance(exc, RecordUnread):
            raise
        raise RecordUnread(f"{type(exc).__name__}: {exc}") from exc


#: the pauses (s) between two tries at a record that cannot be read; then the last one, again and again
AGAIN_S = (2.0, 5.0, 15.0, 30.0, 60.0)
#: what the user is told while a run waits for it, and once it is there
UNREAD = ("The conversation about this part can't be read right now. Nothing is lost: the run waits and starts by itself as "
          "soon as it can be read, so that Opus builds with everything you said.")
READ_AGAIN = "The conversation is read. The run goes on."
#: ... and when what is stored does not open, however often it is fetched
DAMAGED = ("The conversation about this part can't be opened any more: what we stored of it is damaged, a fault on our side. "
           "Nothing was built, because Opus would not know what you asked for. To mesh the part now, upload the file again and "
           "say what you need.")


async def restored(session_id: str, dest: Path, *, tell: Callable[[str], Awaitable[None]] | None = None, store: Any = None,
                   sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> bool:
    """`restore` for a run: A BUILD NEVER STARTS WITHOUT THE CONVERSATION. False when there is none; while it cannot be
    read, it is asked for again and again (`tell`: the user is told so once, and once when it is there), for as long as it
    takes - a stopped job ends the wait as it ends any other step. RecordDamaged when what is stored fails to open each
    time of the first tries: no waiting mends that."""
    from meshpipeline.contracts import progress_clock
    read = restore if store is None else functools.partial(restore, store=store)
    told, damaged, n = False, 0, 0
    while True:
        try:
            got = await asyncio.to_thread(read, session_id, dest)
            break
        except RecordUnread as exc:
            damaged = damaged + 1 if isinstance(exc, RecordDamaged) else 0
            logger.warning("engineer record: not read for session %s, asked for again (%s)", session_id, exc)
            if damaged > len(AGAIN_S):
                raise
        if tell is not None and n and not told:       # (a gap of a few seconds is not worth a word)
            told = True
            await tell(UNREAD)
        pause = AGAIN_S[min(n, len(AGAIN_S) - 1)]
        n += 1
        with progress_clock.waiting(2 * pause):
            await sleep(pause)
    if tell is not None and told:
        await tell(READ_AGAIN)
    return got


# --------------------------------------------------------------------------------------- the part read again
#: two readings of one face, edge or part give its size this alike (a share of the larger); a bore and the wall round it stand
#: on the same middle and differ in it
SAME_SIZE = 0.05


def _off(a: dict[str, Any], b: dict[str, Any]) -> float:
    """How far two rows' sizes (area, length or volume) are apart, as a share of the larger; 0 when one has none."""
    x, y = (next((float(r[k]) for k in ("area_mm2", "length_mm", "volume_mm3") if r.get(k) is not None), None) for r in (a, b))
    return abs(x - y) / max(abs(x), abs(y)) if x is not None and y is not None and max(abs(x), abs(y)) > 0 else 0.0


def match_ids(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Old part / face / edge id -> the same entity's id in a scene read again from another copy of the part
    (matched by kind, size and position; an id with no match is left out: `placed` says what becomes of its commands). A body of the
    file as it was drawn -> the parts it is in the joined part read now (engineer/bodies)."""
    import numpy as np
    from scipy.spatial import cKDTree
    out: dict[str, Any] = dict(BODIES.follow(old, new))
    tol = max(1e-3 * float(new.get("diag_mm") or old.get("diag_mm") or 1.0), 1e-6)
    for key, where in (("parts", "centre_mm"), ("faces", "centre_mm"), ("edges", "middle_mm")):
        pool, rows = list(new.get(key) or []), [r for r in old.get(key) or [] if not BODIES.is_body(r.get("id"))]
        if not pool or not rows:
            continue
        stand = np.array([r.get(where) or [0, 0, 0] for r in pool], dtype=float)
        at = np.array([r.get(where) or [0, 0, 0] for r in rows], dtype=float)
        # (only what stands within reach is compared: a part of a thousand bodies has tens of thousands of edges)
        for row, p, near in zip(rows, at, cKDTree(stand).query_ball_point(at, tol * (1 + 1e-9)), strict=True):
            fits = [((_off(row, pool[k]), float(np.linalg.norm(stand[k] - p))), k) for k in near
                    if key == "parts" or str(pool[k].get("kind")) == str(row.get("kind"))]
            if fits := [f for f in fits if f[0][0] <= SAME_SIZE]:
                out[str(row["id"])] = str(pool[min(fits)[1]]["id"])
    return out


def _named_in(obj: Any) -> set[str]:
    """Every string a command holds where a place can stand."""
    if isinstance(obj, str):
        return {obj}
    if isinstance(obj, list | tuple):
        return {w for v in obj for w in _named_in(v)}
    if isinstance(obj, dict):
        return {w for k, v in obj.items() if k not in BODIES.NOT_PLACES for w in _named_in(v)}
    return set()


def placed(controls: list[dict[str, Any]], old: dict[str, Any],
           ids: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """THE COMMANDS ON THE PART READ AGAIN (`ids`: match_ids of the old reading and the new one): (those in force, renamed;
    those taken out of force, as they were; the old reading's rows of the places that are not found). A number that
    has no match may be another face now, so nothing is built on it: a command that names one, or a group such a command
    made, waits until Opus sets it again."""
    rows = {str(r.get("id")): r for k in ("parts", "faces", "edges") for r in old.get(k) or []}
    gone = {i for i in rows if i not in ids}
    out: list[dict[str, Any]] = []
    waits: list[dict[str, Any]] = []
    lost_names: set[str] = set()
    left = [dict(c) for c in controls or []]
    while True:
        hit = [c for c in left if _named_in({k: v for k, v in c.items() if k != "name"}) & (gone | lost_names)]
        if not hit:
            break
        waits += hit
        left = [c for c in left if c not in hit]
        lost_names |= {str(c["name"]) for c in hit if c.get("op") == "group" and c.get("name")}
    out = [rename(c, ids) for c in left]
    used = set().union(*(_named_in(c) for c in waits)) if waits else set()
    return out, [c for c in controls or [] if c in waits], [rows[i] for i in rows if i in gone & used]


def rename(obj: Any, ids: dict[str, Any]) -> Any:
    """A command or checklist line with its part / face / edge ids renamed (an id with no match stays as it was)."""
    return BODIES.on_parts(obj, ids)


#: what of a record names places beside the commands in force: the plan as approved, and as the card shows it
_PLACED = ("controls", "approved", "card_plan_controls")


def bodies_joined(s: dict[str, Any], to: dict[str, list[str]]) -> dict[str, list[str]]:
    """THE RECORD MEETS THE JOINED PART: everything set on a body of the file while its join was still going stands on the parts that
    body became (`to`: engineer/bodies.became, or follow for a part read again), in the plan, on the card and on the checklist. What
    each body named is now; {} when none was."""
    turns = [t for t in s.get("turns") or [] if t.get("lines")]
    named = sorted(set(to) & _named_in([*(s.get(k) for k in _PLACED), *(t["lines"] for t in turns)]))
    if named:
        s.update({k: rename(s[k], to) for k in _PLACED if s.get(k)})
        for t in turns:
            t["lines"] = rename(t["lines"], to)
    return {b: to[b] for b in named}
