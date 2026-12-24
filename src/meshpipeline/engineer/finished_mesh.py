# Responsibility: The finished mesh stays workable after its run: the delivered build's whole folder (its mesh, its case, its plan and its measures) kept in the object store once the mesh is handed over, and laid back into the next run's folder, so a change of one place, a script or a look inside works on it as in the run that built it.
# Owns: the kept folder's archive (FILE, RECORD), the word beside it that says how far the keeping is, and the one way a build's folder goes from one engineer folder into another (take).
# Boundaries: whole builds only; the conversation's small files are engineer/record.py's. Nothing here ends a run: files that cannot be kept or brought back are a reason in plain words, told to Opus.
# Collaborates with: engines/fea_engineer.drive_with (marks the delivered build, brings it back), application/pipeline_run (keeps it once the job has ended), engineer/session.py (a look or a rework that needs an earlier mesh), application/study_workers (a study's builds, kept and taken the same way).
from __future__ import annotations

import io
import json
import logging
import os
import shutil
import tarfile
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: the archive of one build's folder, and the build's record entry inside it
FILE, RECORD = "base.tar.gz", "base.json"
#: a build's paths in its record entry
PATHS = ("mesh_path", "facts_path", "arrays_path")
#: the build's entry names the job whose run delivered it: its files are kept under that job
KEPT_BY = "kept_by"
#: folders of a build that nothing reads again: a rework's trials, a mesher's pieces of the mesh it has joined
LEFT_OUT = ("_rework_try", "_rework_tried", "processor")
#: how often the word beside an archive on its way is written, and how long that word may stay the same before the
#: keeping counts as cut off (its worker went away)
BEAT_S, QUIET_S = 10.0, 90.0
#: the files a flow mesh is made of
POLYMESH = ("points", "faces", "owner", "neighbour", "boundary")
#: a build's text files that name other files are small; an array written as json is not one of them
_NAMES_PATHS_BYTES = 8 * 1024 ** 2
#: read from the store in steps of
_READ = 1024 ** 2


class Missing(Exception):
    """A build's files cannot be had here; the message says why in plain words."""


def _store(store: Any) -> Any:
    if store is None:
        from meshpipeline.contracts.object_storage import get_object_store
        store = get_object_store()
    return store


def _read(path: Path) -> dict[str, Any]:
    got = json.loads(path.read_text(encoding="utf-8"))
    return got if isinstance(got, dict) else {}


def _record(folder: Path) -> Path:
    path = Path(folder) / "session.json"
    return path if path.exists() else Path(folder) / RECORD


# ---------------------------------------------------------------------------------------------- one build's folder
def moved(value: Any, here: Path, there: str = "") -> Any:
    """What a build's record says with every path written elsewhere pointed at this folder, when that file is here: from
    builds/ or scene/ on, or beside the engineer's folder as it was there (`there`: that folder on the other machine)."""
    if isinstance(value, Mapping):
        return {k: moved(v, here, there) for k, v in value.items()}
    if isinstance(value, list):
        return [moved(v, here, there) for v in value]
    if not isinstance(value, str) or "/" not in value.replace("\\", "/"):
        return value
    v = value.replace("\\", "/")
    for part in ("/builds/", "/scene/"):
        at = v.rfind(part)
        if at >= 0:
            got = here / v[at + 1:]
            return str(got) if got.exists() else value
    # (the staged part, beside the engineer's folder in every run's workspace)
    root = there.rpartition("/")[0]
    if root and there.rpartition("/")[2] == here.name and (v == root or v.startswith(root + "/")):
        got = here.parent / v[len(root) + 1:]
        return str(got) if got.exists() else value
    return value


def _root(path: Any) -> str:
    """The engineer's folder a build's file lies in, by its path, wherever that was written."""
    v = str(path or "").replace("\\", "/")
    return v[:v.rfind("/builds/")] if "/builds/" in v else ""


def whole(entry: Mapping[str, Any]) -> bool:
    """Whether the mesh of a build is here, all of it."""
    path = Path(str(entry.get("mesh_path") or "-"))
    return all((path / f).is_file() for f in POLYMESH) if path.name == "polyMesh" else path.is_file()


def _members(folder: Path) -> Iterator[tuple[str, Path]]:
    """(its name in the folder, the file) for every file of a build that is kept."""
    for at, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith(LEFT_OUT) and not (Path(at) / d).is_symlink())
        for name in sorted(files):
            p = (Path(at) / name).resolve()          # (a link's own file: what it points at may not come along)
            if p.is_file():
                yield (Path(at) / name).relative_to(folder).as_posix(), p


def _lay(src: Path, dst: Path, *, own: bool) -> None:
    """One file of a build put in this folder. `own`: `src` was fetched for this, so it is moved; else a big file is the
    same one on the disk (a build's mesh is never written into) and a small one, which may be, its own copy."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if own:
        shutil.move(str(src), str(dst))
        return
    dst.unlink(missing_ok=True)
    try:
        if src.stat().st_size <= _NAMES_PATHS_BYTES:
            raise OSError
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def entry_of(folder: Path, bid: str) -> dict[str, Any]:
    """Build `bid`'s record entry in an engineer folder, its paths in that folder."""
    entry = dict((_read(_record(folder)).get("builds") or {}).get(bid) or {}) if _record(folder).exists() else {}
    entry.update({k: moved(entry[k], Path(folder)) for k in PATHS if entry.get(k)})
    return entry


def take(folder: Path, bid: str, here: Path, *, own: bool = False, over: bool = True) -> dict[str, Any]:
    """Build `bid` of the engineer folder `folder` laid into the engineer folder `here`: its record entry, every path in
    it and in its files pointed here. `over`: over what is there under that id (another build's); else what is there is
    this build's, from the record, and newer. Raises Missing."""
    entry = dict((_read(_record(folder)).get("builds") or {}).get(bid) or {})
    if not entry:
        raise Missing(f"its record has no build {bid}")
    src, dest = Path(folder) / "builds" / bid, Path(here) / "builds" / bid
    for rel, p in list(_members(src)):
        if over or not (dest / rel).exists():
            _lay(p, dest / rel, own=own)
    if not dest.is_dir():
        raise Missing(f"its build {bid} left no files")
    there = next((r for k in PATHS if (r := _root(entry.get(k)))), "")
    entry.update({k: moved(entry[k], Path(here), there) for k in PATHS if entry.get(k)})
    for f in dest.rglob("*.json"):
        if f.name != "job.json" and (not there or f.stat().st_size > _NAMES_PATHS_BYTES
                                     or there.rpartition("/")[0] not in f.read_text(encoding="utf-8", errors="replace")):
            continue
        try:
            was = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        got = moved(was, Path(here), (_root(was.get("out")) if f == dest / "job.json" else "") or there)
        scene = Path(here) / "scene" / "scene.json"
        if f == dest / "job.json" and got.get("scene") and not Path(str(got["scene"])).exists() and scene.exists():
            got["scene"] = str(scene)
        if got != was:
            f.write_text(json.dumps(got, indent=1, default=str), encoding="utf-8")
    return entry


# --------------------------------------------------------------------------------------------------- the archive
def send(here: Path, bid: str, key: str, *, store: Any = None, content: Mapping[str, Any] | None = None,
         on_piece: Callable[[int], None] | None = None) -> dict[str, int]:
    """Build `bid`'s folder and its record entry stored as one archive, packed on every core and sent as it is packed:
    neither on this disk nor in memory. {files, bytes, stored}; {} when that build has no folder here."""
    from meshpipeline.engines.bucket_files import Entry, bundle_chunks
    entry = content if content is not None else (_read(Path(here) / "session.json").get("builds") or {}).get(bid)
    folder = Path(here) / "builds" / bid
    if not entry or not folder.is_dir():
        return {}
    files = list(_members(folder))
    rows: list[Entry] = [(RECORD, json.dumps({"delivered": bid, "builds": {bid: entry}}, default=str).encode(), None)]
    rows += [(f"builds/{bid}/{rel}", p, None) for rel, p in files]
    sent = [0]

    def pieces() -> Iterator[bytes]:
        for piece in bundle_chunks(rows, as_new=False):
            sent[0] += len(piece)
            if on_piece is not None:
                on_piece(sent[0])
            yield piece
    store = _store(store)
    if callable(getattr(store, "upload_stream", None)):
        store.upload_stream(chunks=pieces(), object_key=key, content_type="application/gzip")
    else:
        with tempfile.TemporaryDirectory(dir=str(here)) as tmp:
            tgz = Path(tmp) / FILE
            with open(tgz, "wb") as fh:
                fh.writelines(pieces())
            store.upload_file(local_path=tgz, object_key=key, content_type="application/gzip")
    return {"files": len(files), "bytes": sum(p.stat().st_size for _r, p in files), "stored": sent[0]}


class _Pieces(io.RawIOBase):
    """A stored object read as a file, a piece at a time."""

    def __init__(self, pieces: Iterator[bytes]):
        self._it, self._left = pieces, memoryview(b"")

    def readable(self) -> bool:
        return True

    def readinto(self, into: Any) -> int:
        while not len(self._left):
            piece = next(self._it, None)
            if piece is None:
                return 0
            self._left = memoryview(piece)
        n = min(len(into), len(self._left))
        into[:n], self._left = self._left[:n], self._left[n:]
        return n


def fetch(key: str, dest: Path, *, store: Any = None) -> str:
    """An archive send() made, unpacked into `dest` as it arrives: an engineer folder that holds that one build. Its id."""
    store, dest = _store(store), Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    if callable(getattr(store, "open_pieces", None)):
        source = io.BufferedReader(_Pieces(iter(store.open_pieces(object_key=key))), _READ)
        with tarfile.open(fileobj=source, mode="r|gz", bufsize=_READ) as tar:
            tar.extractall(dest, filter="data")
    else:
        tgz = dest / FILE
        store.download_file(object_key=key, destination=tgz)
        with tarfile.open(tgz, "r:gz") as tar:
            tar.extractall(dest, filter="data")
        tgz.unlink(missing_ok=True)
    return str(_read(dest / RECORD).get("delivered") or "")


# ----------------------------------------------------------------------------------------- a job's delivered build
def mark(session: Any, bid: str, job_id: str) -> None:
    """The delivered build's entry names the job that delivers it, so its files are found again by any later run."""
    b = session.s["builds"].get(str(bid))
    if b and job_id and whole(b):
        b[KEPT_BY] = str(job_id)
        session.save()


def _say(store: Any, job_id: str, word: Mapping[str, Any]) -> None:
    from meshpipeline.artifact_keys import finished_mesh_word_key
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "word.json"
        p.write_text(json.dumps({**word, "at": time.time()}), encoding="utf-8")
        store.upload_file(local_path=p, object_key=finished_mesh_word_key(job_id), content_type="application/json")


def word(job_id: str, *, store: Any = None) -> dict[str, Any] | None:
    """How far the keeping of this job's mesh is ("keeping", "kept", "not kept"); None when it was never begun."""
    from meshpipeline.artifact_keys import finished_mesh_word_key
    store, key = _store(store), finished_mesh_word_key(job_id)
    if not store.exists(object_key=key):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        store.download_file(object_key=key, destination=Path(tmp) / "word.json")
        return _read(Path(tmp) / "word.json")


def keep(job_id: str, here: Path, *, store: Any = None) -> dict[str, Any]:
    """AFTER THE MESH IS HANDED OVER, never before it: the build this job delivered, kept for the next change of it. What
    came of it (word); {} when this job's run delivered no build of its own. Never raises."""
    began = time.monotonic()
    try:
        s = _read(Path(here) / "session.json") if (Path(here) / "session.json").exists() else {}
        bid = str(s.get("delivered") or "")
        entry = (s.get("builds") or {}).get(bid) or {}
        if entry.get(KEPT_BY) != str(job_id):
            return {}
        store = _store(store)
        now = {"state": "keeping", "build": bid}
        _say(store, str(job_id), now)
        said = [time.monotonic()]

        def on_piece(sent: int) -> None:
            if time.monotonic() - said[0] >= BEAT_S:
                said[0] = time.monotonic()
                _say(store, str(job_id), {**now, "stored": sent})
        from meshpipeline.artifact_keys import finished_mesh_key
        try:
            got = send(here, bid, finished_mesh_key(str(job_id)), store=store, content=entry, on_piece=on_piece)
            done = {**now, "state": "kept", **got, "seconds": round(time.monotonic() - began, 1)} if got else \
                {**now, "state": "not kept", "why": "its folder was gone when the run ended"}
        except Exception as exc:  # noqa: BLE001 - the mesh is handed over; only a change of it would miss its files
            logger.warning("finished mesh: job %s's was not kept", job_id, exc_info=True)
            done = {**now, "state": "not kept", "why": f"storing them failed ({type(exc).__name__})"}
        _say(store, str(job_id), done)
        logger.info("finished mesh: job %s: %s", job_id, json.dumps(done))
        return done
    except Exception:  # noqa: BLE001
        logger.warning("finished mesh: job %s's was not kept", job_id, exc_info=True)
        return {}


def on_this_machine(job_id: str) -> Path | None:
    """The engineer's folder of a job in its workspace on this machine (its last attempt), or None."""
    import meshpipeline.settings.runtime as rtcfg
    from meshpipeline.engines.fea_engineer import _ATTEMPT_GLOB, ENGINEER_DIR
    found = sorted((Path(rtcfg.WORKSPACE_BASE) / str(job_id)).glob(f"{_ATTEMPT_GLOB}/{ENGINEER_DIR}/session.json"))
    return found[-1].parent if found else None


def _held(folder: Path | None, bid: str = "") -> str:
    """The build (`bid`, else the delivered one) whose whole mesh this engineer folder holds, or ""."""
    if folder is None:
        return ""
    bid = bid or str(_read(_record(folder)).get("delivered") or "")
    return bid if whole(entry_of(folder, bid)) else ""


def of_job(job_id: str, dest: Path, bid: str = "", *, store: Any = None, sleep: Callable[[float], None] = time.sleep) -> tuple[Path, str]:
    """(an engineer folder with the build this job delivered, that build's id): the job's own folder on this machine, else
    what was kept of it, brought into `dest` (waited for while it is still on its way), else its review seed (a mesh
    finished before its files were kept). Raises Missing."""
    here = on_this_machine(job_id)
    if got := _held(here, bid):
        assert here is not None
        return here, got
    from meshpipeline.artifact_keys import finished_mesh_key
    try:
        store = _store(store)
        now, seen, since = word(job_id, store=store), None, time.monotonic()
        while now is not None and now.get("state") == "keeping":
            if now != seen:
                seen, since = now, time.monotonic()
            elif time.monotonic() - since > QUIET_S:
                raise Missing("the machine that was storing them went away before it was done")
            sleep(2.0)
            now = word(job_id, store=store)
        if now is None:
            from meshpipeline.engines.fea_engineer import _parent_folder
            seed = _parent_folder(job_id)
            if got := _held(seed, bid):
                assert seed is not None
                return seed, got
            raise Missing("they were not kept when that run ended")
        if now.get("state") != "kept":
            raise Missing(str(now.get("why") or "they were not kept when that run ended"))
        room = shutil.disk_usage(Path(dest).parent if not Path(dest).exists() else dest).free
        if room < 1.1 * float(now.get("bytes") or 0):
            raise Missing(f"this machine has {room / 1e9:.0f} GB free and they take {float(now['bytes']) / 1e9:.0f} GB")
        got = fetch(finished_mesh_key(job_id), dest, store=store)
        if not _held(Path(dest), got) or (bid and bid != got):
            raise Missing(f"what was kept is not the whole mesh of {bid or 'that build'}")
        return Path(dest), got
    except Missing:
        raise
    except Exception as exc:  # noqa: BLE001 - said as the reason
        logger.warning("finished mesh: job %s's was not brought back", job_id, exc_info=True)
        raise Missing(f"reading them from the store failed ({type(exc).__name__})") from exc


def bring(session: Any, bid: str = "", *, job: str = "", store: Any = None) -> str:
    """Build `bid` of a conversation (the delivered one by default) with its files in this run's folder again, whatever
    run and machine built it: "" when they are here (or there is no such mesh), else why not, in plain words. `job`: the
    job that delivered it, for a record older than KEPT_BY. Never raises."""
    bid = str(bid or session.s.get("delivered") or "")
    b = session.s["builds"].get(bid) or {}
    job = str(b.get(KEPT_BY) or job or "")
    if not b.get("ok") or whole(b):
        return ""
    if not job:
        return "they were not kept when the run that built it ended"
    here, began = Path(session.dir), time.monotonic()
    tmp = here / f".finished_{bid}"
    try:
        shutil.rmtree(tmp, ignore_errors=True)
        folder, got = of_job(job, tmp, bid, store=store)
        entry = take(folder, got, here, own=folder == tmp, over=False)
        b.update({k: entry[k] for k in PATHS if entry.get(k)})
        if not whole(b):
            raise Missing("they came back incomplete")
        session.save()
        logger.info("finished mesh: %s of job %s is here again (%.1f s)", bid, job, time.monotonic() - began)
        return ""
    except Missing as why:
        said = str(why)
    except Exception as exc:  # noqa: BLE001 - a mesh that cannot be brought back is a fact for Opus, never the run's end
        logger.warning("finished mesh: %s of job %s was not brought back", bid, job, exc_info=True)
        said = f"bringing them back failed ({type(exc).__name__})"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    b.update({k: "" for k in PATHS if b.get(k) and not Path(str(b[k])).exists()})
    logger.info("finished mesh: %s of job %s is not here: %s", bid, job, said)
    return said


def other_faces(session: Any) -> str:
    """The part was read again and its faces have other numbers than on every mesh built before: those stay away, since a
    place named by a face would be another place on them. Why, for Opus ("" with no finished mesh)."""
    for b in session.s["builds"].values():
        b.pop(KEPT_BY, None)
    b = session.s["builds"].get(str(session.s.get("delivered") or "")) or {}
    return "the part was read again and its faces have other numbers now than on that mesh" if b.get("ok") and not whole(b) else ""


def missing_said(bid: str, why: str) -> str:
    """What Opus is told when the finished mesh's files are not here: the facts, not what to do about them."""
    return (f"\n[The files of the finished mesh ({bid}) are not here: {why}. Its measured numbers and pictures are in the "
            f"record. A rework of {bid}, a script on it and a cut through it cannot run; a build from the CAD can.]")


__all__ = ["FILE", "KEPT_BY", "Missing", "PATHS", "RECORD", "bring", "entry_of", "fetch", "keep", "mark", "missing_said", "moved",
           "of_job", "on_this_machine", "other_faces", "send", "take", "whole", "word"]
