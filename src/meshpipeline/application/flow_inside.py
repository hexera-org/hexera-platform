# Responsibility: THE INSIDE OF A DELIVERED FLOW MESH, FOR SECTION: its file (engines/flow_section) made while the mesh is
#   delivered and kept with the build's own files. The mesh never waits for it, nor does the worker's next task, and a file
#   that cannot be made costs nothing but itself.
# Owns: when it is made and what gives way to what (every run on the machine goes before it: for the processor, and for
#   memory), the mark beside the build that says how far it is, the folders it is made in on this machine, and what is to
#   follow once the mesh's own folder is free.
# Boundaries: what is in the file is engines/flow_section's; where a build's files are is application/build_mesh's; who is
#   told what is api/v1/inside_reply's; one lost with its worker is made from the stored case by application/build_inside.
#   It runs where the delivery runs: `begin` is the one call to move.
# Collaborates with: application/artifact_uploader.py and application/study_workers.py (begin), adapters/pipeline_execution/
#   celery.py (task_over), runtime/celery_worker.py (being_made: the machine stays for it), sandbox/safe_exec.py (the
#   guarded child).
from __future__ import annotations

import logging
import os
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from meshpipeline.application import build_mesh as BM
from meshpipeline.application.build_mesh import BuildMesh
from meshpipeline.contracts.mesh_execution import has_machines

logger = logging.getLogger(__name__)

#: the mark beside the build: {"at": when its maker was last at work}, with "lost": true when nothing came of it (it is
#: then made from the stored case once it is asked for, application/build_inside), "large": the size (size_of) of a mesh this
#: worker has not the memory for (a mesh machine makes it, application/inside_on_machine), or "none": why there never will be
#: one
MARK = "viewer_inside.mark.json"
NOT_MADE = "The inside of this mesh could not be made."
TOO_LARGE = "This mesh is too large to be cut open here yet."

#: how far the child gives way to the 3D view and the downloads made beside it: all the way (nice's last step)
_GIVES_WAY = 19
#: ...and the first to go should the machine run out of memory (the kernel's own scale, its last step)
_FIRST_TO_GO = 1000

#: a folder a file is made in, and in it the lock its maker holds for as long as it lives, the memory that one may take
#: once it is at it, and what a delivery puts there that is short of the memory the maker holds
_FOLDER, _LOCKED, _NEEDS, _WANTED = "flow_inside_", "going", "needs", "wanted"
#: how often a maker looks whether another needs its memory, seconds: a run that grows takes about a gigabyte in one
_LOOK_S = 0.5


@dataclass
class _Going:
    #: set when nothing else is made from this mesh any more
    alone: threading.Event = field(default_factory=threading.Event)
    #: set when the task that began it is over, its result out
    over: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    #: the file is stored, or there will be none
    through: bool = False
    #: the task that began it is over
    left: bool = False
    #: what is to be done once the file is through
    then: list[Callable[[], Any]] = field(default_factory=list)


#: the mesh folders whose inside was begun, until it is through and the task that began it is over
_GOING: dict[Path, _Going] = {}
_LOCK = threading.Lock()


def mark(m: BuildMesh, body: Mapping[str, Any]) -> None:
    from meshpipeline.render.grid_payload import put_json_at
    try:
        put_json_at(m.key(MARK), {"at": time.time(), **body})
    except Exception:  # noqa: BLE001 - a mark is words for the page
        logger.warning("flow inside: %s was not marked", m.label, exc_info=True)


def at_work(said: Mapping[str, Any]) -> bool:
    """Whether the file's maker still lives, by its mark: held to the beat a study's worker is held to."""
    from meshpipeline.application.study_service import BEAT_S, LOST_AFTER_BEATS
    return not said.get("lost") and time.time() - float(said.get("at") or 0) < LOST_AFTER_BEATS * BEAT_S


@contextmanager
def beating(m: BuildMesh, body: Mapping[str, Any]) -> Iterator[None]:
    """The mark `body` kept fresh while this process works on the file, or waits for it: its worker gone, the mark says so
    by its age."""
    from meshpipeline.application.study_service import BEAT_S
    over = threading.Event()

    def beat() -> None:
        while not over.wait(BEAT_S):
            mark(m, body)
    mark(m, body)
    t = threading.Thread(target=beat, daemon=True, name=f"flow-inside-beat-{m.label}")
    t.start()
    try:
        yield
    finally:
        over.set()
        t.join()


def begin(workspace: Path | str, m: BuildMesh) -> None:
    """The inside of the finished flow mesh in `workspace` begun, for the build `m`, as its view and downloads are about to
    be made. Returns at once. Nothing for a folder with no flow mesh to read, or a thermal model's (its view has slices of
    its own, and the page never asks for its inside), and once for each folder and task: a delivery tried again finds it
    going. Never raises."""
    from meshpipeline.engines import cfd_exports, flow_section
    from meshpipeline.engines.snapgrid.results import is_thermal
    ws = Path(workspace).resolve()
    before = _GOING.get(ws)
    if before is not None and not before.left:
        return
    try:
        _make_way(ws)
        if cfd_exports.case_root(ws) is None or is_thermal(ws) or not flow_section.need_bytes(ws):
            return
    except Exception:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL
        logger.warning("flow inside: the mesh of %s was not read", m.label, exc_info=True)
        return
    going = _Going()
    with _LOCK:
        _GOING[ws] = going
        going.thread = threading.Thread(target=_make_and_keep, args=(ws, m, going, before), daemon=True,
                                        name=f"flow-inside-{m.label}")
        going.thread.start()


def say(workspace: Path | str, payload: Mapping[str, Any]) -> None:
    """The view's payload told whether Section has the cells of the mesh in `workspace` to show, now or in a moment."""
    surface = payload.get("surface")
    if isinstance(surface, dict):
        surface["section"] = {"volume": Path(workspace).resolve() in _GOING}


@contextmanager
def again(workspace: Path | str, m: BuildMesh) -> Iterator[None]:
    """The mesh of `m`, delivered before, is laid out in `workspace` for a new view while this runs: that view says of its
    inside what the first one said."""
    ws, begun = Path(workspace).resolve(), bool(BM.mark_of(m, MARK))
    if begun:
        _GOING[ws] = _Going(through=True)
    try:
        yield
    finally:
        if begun:
            _GOING.pop(ws, None)


def alone(workspace: Path | str) -> None:
    """The view and the downloads of `workspace` are made: a file that waited for their memory can be made now."""
    going = _GOING.get(Path(workspace).resolve())
    if going is not None:
        going.alone.set()


def after(folder: Path | str, do: Callable[[], Any]) -> None:
    """`do` (the folder's removal) once no file is made from a mesh in it any more: now, or when that one is through."""
    top = Path(folder).resolve()
    with _LOCK:
        going = next((g for ws, g in _GOING.items() if not g.through and (ws == top or top in ws.parents)), None)
        if going is not None:
            going.then.append(do)
            return
    do()


def task_over() -> None:
    """The worker's task is over, its result out. A file it began and that is still being made goes on by itself in this
    process: the worker takes its next task at once."""
    with _LOCK:
        for ws, g in list(_GOING.items()):
            g.alone.set()
            g.over.set()
            g.left = True
            if g.through:
                del _GOING[ws]


def _make_and_keep(ws: Path, m: BuildMesh, going: _Going, before: _Going | None) -> None:
    began, elsewhere = time.monotonic(), False
    try:
        size = size_of(ws)
        if before is not None and before.thread is not None:
            before.thread.join()                # (another mesh was in this folder, and its file would land on this one's)
        key, store = m.key(_name()), BM._store()
        if store.exists(object_key=key):        # (an attempt at this build that delivered nothing left its own)
            store.delete_object(object_key=key)
        if too_large(ws):
            elsewhere = has_machines()
            if not elsewhere:
                mark(m, {"none": TOO_LARGE})
            return
        with beating(m, {}), folder() as here:
            if not _room_beside(ws):
                logger.info("flow inside: %s is made after its view and downloads, for want of memory", m.label)
                going.alone.wait()
            out = here / _name()
            if not _made_in_turn(ws, out):      # (nothing to make it of, or a disk that was full: tried once more)
                mark(m, {"lost": True})
                return
            kept, done = out.stat().st_size, time.monotonic()
            keep(m, out)
        logger.info("flow inside: %s kept, %d bytes, made in %.1f s and stored in %.1f s", m.label, kept, done - began,
                    time.monotonic() - done)
    except MemoryError:                         # (not to be had for as long as a build may stand still)
        elsewhere = has_machines()
        if not elsewhere:
            mark(m, {"lost": True})
    except Exception:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: the mesh is delivered, and this made once it is asked for
        logger.warning("flow inside: %s was not made", m.label, exc_info=True)
        mark(m, {"lost": True})
    finally:
        with _LOCK:
            going.through = True
            if going.left and _GOING.get(ws) is going:
                del _GOING[ws]
        for do in going.then:
            try:
                do()
            except Exception:  # noqa: BLE001 - a folder left behind
                logger.warning("flow inside: what was to follow %s failed", m.label, exc_info=True)
        if elsewhere:
            from meshpipeline.application import inside_on_machine
            inside_on_machine.after_hand_over(m, size, going.over)


def _name() -> str:
    from meshpipeline.engines.flow_section import INSIDE_FILE
    return INSIDE_FILE


def _kept_free() -> float:
    """What a maker leaves of the machine's memory: twice what the guard on every watched run keeps free
    (sandbox/liveness), so that it has given way before a run is stopped for want of memory."""
    from meshpipeline.sandbox.liveness import MEMORY_GUARD_SHARE, memory_in_use
    use = memory_in_use()
    return 2 * (1 - MEMORY_GUARD_SHARE) * use[1] if use is not None else 0


def _to_spare() -> float:
    """The memory a file may be made in."""
    from meshpipeline.engines.cfd_exports import free_bytes
    return free_bytes() - _kept_free()


def size_of(ws: Path) -> dict[str, int]:
    """What the file of the mesh in `ws` takes to make: {"bytes": of memory, "cells": it has}."""
    from meshpipeline.engines.cfd_cell_measures import counts_of
    from meshpipeline.engines.cfd_exports import case_root
    from meshpipeline.engines.flow_section import need_bytes
    counts = counts_of((case_root(ws) or ws) / "constant" / "polyMesh")
    return {"bytes": need_bytes(ws), "cells": int((counts or {}).get("cells", 0))}


def too_large(ws: Path) -> bool:
    """Whether the mesh in `ws` needs more than this machine could spare with nothing else on it: no waiting helps."""
    from meshpipeline.engines.flow_section import need_bytes
    from meshpipeline.sandbox.liveness import memory_in_use
    use = memory_in_use()
    return use is not None and need_bytes(ws) > use[1] - _kept_free()


def _room_beside(ws: Path) -> bool:
    """Whether the memory is there for the view, the downloads and this at once."""
    from meshpipeline.engines import cfd_exports, flow_section
    return 2 * cfd_exports.need_bytes(ws) + flow_section.need_bytes(ws) <= _to_spare()


def _make_way(ws: Path) -> None:
    """Where the machine has not the memory to make the view and the downloads of `ws` side by side, a file being made on
    it gives its memory up; it is made again once they are through. (One that takes its memory later gives way by its own
    watch: `made`.)"""
    from meshpipeline.engines import cfd_exports
    if 2 * cfd_exports.need_bytes(ws) <= cfd_exports.free_bytes():
        return
    asked = [f / _WANTED for f in _on_disk().glob(f"{_FOLDER}*") if (f / _LOCKED).exists() and _held(f)]
    for w in asked:
        w.touch()
    until = time.monotonic() + 4 * _LOOK_S      # (a maker looks, stops and says so well within that)
    while any(w.exists() for w in asked) and time.monotonic() < until:
        time.sleep(_LOOK_S / 10)


def room_for(ws: Path, here: Path) -> bool:
    """Whether the memory to make the file of the mesh in `ws` is to spare, whatever the others being made on this machine
    still take of theirs; it is then set aside for the maker in the folder `here`. (Two begun at once in memory for one
    would both give way, and both begin again.)"""
    import fcntl

    from meshpipeline.engines.flow_section import need_bytes
    turn = os.open(_on_disk(), os.O_RDONLY)
    try:
        fcntl.flock(turn, fcntl.LOCK_EX)
        others = sum(int(f.read_text()) for f in _on_disk().glob(f"{_FOLDER}*/{_NEEDS}")
                     if f.parent != here and _held(f.parent))
        if need_bytes(ws) + others > _to_spare():
            return False
        (new := here / f"{_NEEDS}.new").write_text(str(need_bytes(ws)))
        new.replace(here / _NEEDS)
        return True
    finally:
        os.close(turn)


def _made_in_turn(ws: Path, out: Path) -> bool:
    """`made`, begun when the memory for it is to spare, and again after another needed that. Raises MemoryError when it
    was not to be had for as long as a build may stand still."""
    from meshpipeline.engineer.routes.base import STALL_S
    since = time.monotonic()
    while True:
        if room_for(ws, out.parent):
            try:
                return made(ws, out)
            except MemoryError as why:
                logger.info("flow inside: %s gives way: %s", ws, why)
                (out.parent / _NEEDS).unlink()
                (out.parent / _WANTED).unlink(missing_ok=True)
                since = time.monotonic()
        elif time.monotonic() - since > STALL_S:
            raise MemoryError("not to be had")
        time.sleep(_LOOK_S)


def keep(m: BuildMesh, out: Path) -> None:
    """The finished file put with the build's own."""
    BM._store().upload_file(local_path=out, object_key=m.key(_name()), content_type="application/octet-stream")


def made(ws: Path, out: Path) -> bool:
    """The file made in a process of its own. False when that found nothing in the mesh to make it of. Raises MemoryError
    when it was stopped for the memory it held, and says so when it stalled or failed."""
    from meshpipeline.engineer.routes.base import STALL_S
    from meshpipeline.sandbox.safe_exec import MemoryExpired, StoppedByWatch, run_guarded

    def give_way() -> str | None:
        if (out.parent / _WANTED).exists():
            return "a mesh is being delivered beside it"
        return "the machine is short of memory" if _to_spare() < 0 else None
    try:
        done = run_guarded([sys.executable, "-m", __name__, str(ws), str(out)], stall_s=STALL_S, poll_s=_LOOK_S,
                           watch=give_way, capture_output=True, text=True, errors="replace")
    except (StoppedByWatch, MemoryExpired) as exc:
        raise MemoryError(getattr(exc, "reason", "the machine is out of memory")) from exc
    if out.is_file():
        return True
    said = f"{done.stdout or ''}{done.stderr or ''}"[-2000:]
    if done.returncode:
        raise RuntimeError(f"its process ended with {done.returncode}: {said}")
    logger.warning("flow inside: nothing to make it of in %s: %s", ws, said)
    return False


# ================================================================================== the folders it is made in on this machine
def _on_disk() -> Path:
    """The disk every worker of this machine shares."""
    import meshpipeline.settings.runtime as rtcfg
    root = Path(rtcfg.JOBS_DIR)
    return root if root.is_dir() else Path(tempfile.gettempdir())


def _held(folder: Path) -> bool:
    """Whether a file's maker lives in the folder: its lock goes with its process, however that ended. A folder just
    begun has no lock yet and counts as held."""
    import fcntl
    try:
        with open(folder / _LOCKED, "rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return False
    except OSError:
        return True


def being_made() -> int:
    """How many files are being made on this machine, by any of its workers."""
    return sum(_held(f) for f in _on_disk().glob(f"{_FOLDER}*"))


@contextmanager
def folder() -> Iterator[Path]:
    """A folder to make a file in, held while this runs; those whose maker is gone are removed first."""
    import fcntl
    for f in _on_disk().glob(f"{_FOLDER}*"):
        if not _held(f):
            shutil.rmtree(f, ignore_errors=True)
    with tempfile.TemporaryDirectory(prefix=_FOLDER, dir=_on_disk()) as tmp, open(Path(tmp) / f"{_LOCKED}.new", "wb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        Path(lock.name).rename(Path(tmp) / _LOCKED)     # (under its name it is locked already)
        yield Path(tmp)


def _child(argv: list[str]) -> int:
    """The child's side: give way to everything else on the machine, then write the file."""
    from meshpipeline.engines import flow_section
    logging.basicConfig(level=logging.INFO)
    try:
        os.nice(_GIVES_WAY)
        Path("/proc/self/oom_score_adj").write_text(str(_FIRST_TO_GO))
    except (AttributeError, OSError):
        logger.info("flow inside: made at the same rank as the rest")
    out = Path(argv[1])
    part = out.with_name(out.name + ".part")
    if flow_section.write(argv[0], out=part) and part.is_file():
        part.replace(out)                       # (a file under its own name is a whole one)
    return 0


__all__ = ["MARK", "NOT_MADE", "TOO_LARGE", "after", "again", "alone", "at_work", "beating", "begin", "being_made", "folder",
           "keep", "made", "mark", "room_for", "say", "size_of", "task_over", "too_large"]

if __name__ == "__main__":  # pragma: no cover - the child process
    raise SystemExit(_child(sys.argv[1:]))
