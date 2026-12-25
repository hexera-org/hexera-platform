# Responsibility: Keep the folder a run works in in the object store while the run goes on, so that a worker lost with its disk
#   costs the run no finished step.
# Owns: what of the folder is kept and when, the list that says what is safe (LIST), bringing it back, and letting it go at the end.
# Boundaries: files only; which step a run goes on from is application/run_goes_on's, what a build folder says is the engineer's.
# Collaborates with: application/run_goes_on.py (asks how far this machine's folder goes), application/fenced_checkpointer.py (each
#   saved step names the files it needs), engines/bucket_files.py (a big file the exchange bucket has already is not sent again).
"""A WORKER'S DISK GOES WITH ITS MACHINE. Everything a run makes lies in one folder (WORKSPACE_BASE/<job>): the repaired part, the
engineer's conversation and its builds. While the run goes on, that folder is copied to the store beside it: every few seconds what
is new since, and at each saved step at once. The run never waits for it.

WHAT COUNTS IS THE LIST, written after the files it names are there. Each saved step carries a number (`asks`) and the list says up
to which number it is whole; a worker on another machine goes on from the newest step the list covers. Each claim writes a list of
its own, so a worker that was given up on never writes into the one that has the run now.

A STATEMENT IS COPIED BEFORE WHAT IT IS ABOUT IS LOOKED FOR: the conversation, then the json files that say something is finished,
then the rest, so that what they speak of is there and at least as new. A build that is still being made is left out: it is made
again from its start anyway."""
from __future__ import annotations

import io
import json
import logging
import os
import shutil
import stat
import tarfile
import tempfile
import threading
import time
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple

import meshpipeline.settings.runtime as rtcfg

logger = logging.getLogger(__name__)

#: in the folder: which claim's run it holds
HERE = ".run_here.json"
#: how often the folder is looked at for what is new, and the pauses after a copy that failed (then the last one, again and again)
BEAT_S = 5.0
AGAIN_S = (5.0, 15.0, 60.0)
#: how long a worker that is told to stop still copies: the machine itself goes half a minute after it is told
LAST_COPY_S = 10.0
#: files at once, to the store and from it
AT_ONCE = 4
#: a file whose last change is this close to its copying may change once more without its stamp showing it: it is looked at again
_RACY_NS = 3 * 1_000_000_000
#: a build of Opus's in this folder: <attempt>/engineer/builds/<id>
_BUILDS = ("engineer", "builds")


class Stands(NamedTuple):
    """How far the folder on this machine goes: whatever a claim before `claim` saved, and that claim's steps up to `files`."""
    claim: int
    files: float

    def holds(self, claim: int, files: int) -> bool:
        return claim < self.claim or claim == self.claim and files <= self.files


#: nothing is here
NOTHING = Stands(0, 0)


def _store(store: Any) -> Any:
    if store is None:
        from meshpipeline.contracts.object_storage import get_object_store
        store = get_object_store()
    return store


def root_of(job_id: object) -> Path:
    return Path(rtcfg.WORKSPACE_BASE) / str(job_id)


def _stamp(p: Path) -> tuple[int, int, int]:
    st = os.stat(p, follow_symlinks=False)
    return st.st_size, st.st_mtime_ns, st.st_ino


def _json_bytes(data: Any) -> bytes:
    return json.dumps(data, separators=(",", ":")).encode()


def _put(store: Any, key: str, data: bytes) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "object"
        p.write_bytes(data)
        store.upload_file(local_path=p, object_key=key)


def _list(store: Any, job_id: object, claim: int) -> dict[str, Any] | None:
    from meshpipeline.artifact_keys import run_folder_key
    from meshpipeline.contracts.object_storage import ObjectNotFound
    try:
        doc = json.loads(store.get_bytes(object_key=run_folder_key(str(job_id), claim)))
    except ObjectNotFound:
        return None
    return doc if isinstance(doc, dict) else None


# ------------------------------------------------------------------------------------------------- while the run goes on
class RunFolder:
    """This claim's copy of the run's folder. Nothing here ever ends a run or holds it up."""

    def __init__(self, job_id: object, claim: int, *, leave_out: Iterable[str | Path] = (), store: Any = None) -> None:
        self.job_id, self.claim, self.root = str(job_id), int(claim), root_of(job_id)
        self._store_given = store
        self._out = {os.path.abspath(p) for p in leave_out if p}
        self._rows: dict[str, dict[str, Any]] = {}
        self._stamps: dict[str, tuple[int, int, int]] = {}
        self._objects: list[str] = []
        self._pass = 0
        self._asked, self._done = 0, 0
        self._wake, self._lock, self._over = threading.Event(), threading.Lock(), False
        self._thread: threading.Thread | None = None
        self.stays = False              # (nothing of it is let go at the end: what the run had could not be handed over)

    # -- the run's side
    def asks(self) -> int:
        """The number of a step that is being saved now: the list covers it once a copy that began after this is whole."""
        with self._lock:
            self._asked += 1
            n = self._asked
        self._wake.set()
        return n

    def begins(self) -> None:
        """From here on the folder on this disk is this claim's, and it is copied as it changes."""
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / HERE).write_text(json.dumps({"claim": self.claim}), encoding="utf-8")
        self._thread = threading.Thread(target=self._loop, name=f"run-folder-{self.job_id[:8]}", daemon=True)
        self._thread.start()

    def ends(self, *, wait_s: float = 0.0) -> None:
        """No copy after this. `wait_s`: the one that is asked for may still be finished (this worker gives the run back)."""
        until = time.monotonic() + wait_s
        while self._thread is not None and self._thread.is_alive() and self._done < self._asked and time.monotonic() < until:
            time.sleep(0.1)
        self._over = True
        self._wake.set()

    def goes_on_from(self, doc: dict[str, Any]) -> None:
        """The files brought here from this list are in the store already: not sent again."""
        for rel, row in (doc.get("files") or {}).items():
            try:
                self._stamps[rel], self._rows[rel] = _stamp(self.root / rel), row
            except OSError:
                continue

    def _loop(self) -> None:
        failed = 0
        while not self._over:
            self._wake.wait(BEAT_S if not failed else AGAIN_S[min(failed, len(AGAIN_S)) - 1])
            self._wake.clear()
            if self._over:
                return
            try:
                self.copies()
                failed = 0
            except Exception:  # noqa: BLE001 - the run goes on; only a machine lost now would cost it the steps since
                failed += 1
                logger.warning("the run's folder was not copied to the store (job %s, try %d)", self.job_id, failed, exc_info=True)

    # -- one copy
    def _files(self) -> Iterator[tuple[str, Path]]:
        """Every file that is kept, each kind looked for when the one that speaks of it has been copied (the module's text): the
        conversation, what says a build is finished, and then everything else."""
        taken: set[str] = set()
        for kind in ("session.json", ".json", ""):
            for rel, p in self._there():
                if rel not in taken and rel.endswith(kind):
                    taken.add(rel)
                    yield rel, p

    def _there(self) -> list[tuple[str, Path]]:
        from meshpipeline.engineer.routes import stands as ST
        from meshpipeline.engines.build_machine import SENT_FROM
        from meshpipeline.pipeline.delivery_checks import CHECKED_IN, SOLVED_IN
        found: list[tuple[str, Path]] = []
        for at, dirs, files in os.walk(self.root):
            here = Path(at)
            if here.parts[-2:] == _BUILDS:
                dirs[:] = [d for d in dirs if ST.finished(here / d)]
            # (a folder of a moment, on its way to a machine or laid out for a check, holds what is kept elsewhere: a mesh of gigabytes)
            dirs[:] = sorted(d for d in dirs if not (here / d).is_symlink() and not d.startswith((SENT_FROM, CHECKED_IN, SOLVED_IN)))
            for name in sorted(files):
                p = here / name
                if name == HERE or name.startswith(".") or name.endswith((".tmp", ".part")) or os.path.abspath(p) in self._out:
                    continue
                found.append((p.relative_to(self.root).as_posix(), p))
        return found

    def copies(self) -> bool:
        """What is new in the folder sent, and then the list. Whether anything was sent."""
        from meshpipeline.artifact_keys import run_folder_part_key
        from meshpipeline.engines.bucket_files import PACK_FROM_BYTES
        with self._lock:
            covers = self._asked
        store = _store(self._store_given)
        rows: dict[str, dict[str, Any]] = {}
        stamps: dict[str, tuple[int, int, int]] = {}
        big: list[tuple[str, Path, tuple[int, int, int]]] = []
        n = self._pass + 1
        pack = run_folder_part_key(self.job_id, self.claim, f"{n}.tar.gz")
        with tempfile.TemporaryDirectory(prefix="run_folder_") as tmp:
            held, few = Path(tmp) / "new.tar.gz", 0
            with tarfile.open(held, "w:gz", compresslevel=1) as tar:
                for rel, p in self._files():
                    try:
                        s = _stamp(p)
                        mode = stat.S_IMODE(os.stat(p).st_mode)
                        if s == self._stamps.get(rel):
                            rows[rel], stamps[rel] = self._rows[rel], s
                            continue
                        if s[0] >= PACK_FROM_BYTES:
                            big.append((rel, p, s))
                            continue
                        data = p.read_bytes()
                    except FileNotFoundError:           # (a file of a moment)
                        continue
                    ti = tarfile.TarInfo(rel)
                    ti.size, ti.mode = len(data), mode
                    tar.addfile(ti, io.BytesIO(data))
                    few += 1
                    rows[rel] = {"in": pack, "bytes": len(data), "mtime": s[1]}
                    if len(data) == s[0] and time.time_ns() - s[1] > _RACY_NS:
                        stamps[rel] = s                  # (else it is copied again: it may have changed under its stamp)
            if not few and not big and rows.keys() == self._rows.keys() and covers <= self._done:
                return False
            new = {rel: run_folder_part_key(self.job_id, self.claim, f"{n}-{i}") for i, (rel, _p, _s) in enumerate(big)}
            self._pass = n
            self._objects += [*([pack] if few else []), *new.values()]
            if few or new:
                self._write(store)                       # (what is on its way is named first, so that nothing is left behind for good)
            if few:
                store.upload_file(local_path=held, object_key=pack, content_type="application/gzip")
            with ThreadPoolExecutor(AT_ONCE) as pool:
                for (rel, _p, s), row in zip(big, pool.map(lambda b: self._big(store, b, new[b[0]]), big), strict=True):
                    rows[rel], stamps[rel] = row, s
        self._rows, self._stamps = rows, stamps
        self._done = covers
        self._write(store)
        return True

    def _big(self, store: Any, file: tuple[str, Path, tuple[int, int, int]], key: str) -> dict[str, Any]:
        """A row for a big file: where the exchange bucket has it, or an object of its own."""
        from meshpipeline.engines import bucket_files as BF
        rel, p, s = file
        sha = BF.digest(p)
        row: dict[str, Any] = {"bytes": s[0], "mtime": s[1], "mode": stat.S_IMODE(os.stat(p).st_mode), "sha256": sha}
        if (k := BF.known(sha, rel=rel, mode=row["mode"])) is not None and k.bytes == s[0]:
            row["held"] = {"bucket": k.bucket, "key": k.key, "gz_bytes": k.gz_bytes, "gz_md5": k.gz_md5, "crc32": k.crc32}
        else:
            store.upload_file(local_path=p, object_key=key)
            row["object"] = key
        if _stamp(p) != s:
            raise RuntimeError(f"{rel} changed while it was copied")
        return row

    def _write(self, store: Any) -> None:
        from meshpipeline.artifact_keys import run_folder_key
        _put(store, run_folder_key(self.job_id, self.claim), _json_bytes(
            {"root": str(self.root), "claim": self.claim, "covers": self._done, "objects": self._objects, "files": self._rows}))


# --------------------------------------------------------------------------------------------- the worker that takes the run up
def stands(job_id: object, claim: int, *, leave_out: Iterable[str | Path] = (), store: Any = None) -> tuple[Stands, dict[str, Any] | None]:
    """How far the run's folder on this machine goes, brought from the store when another machine had the run last (then with the
    list it was brought by). Whatever cannot be read or brought is as if it were not there: the run then goes on from an earlier
    step, or begins again."""
    root = root_of(job_id)
    try:
        here = json.loads((root / HERE).read_text(encoding="utf-8"))
        mine = Stands(int(here["claim"]), float(here.get("covers", "inf")))
    except (OSError, ValueError, KeyError, TypeError):
        mine = NOTHING
    try:
        store = _store(store)
        doc = next((d for g in range(int(claim), mine.claim, -1) if (d := _list(store, job_id, g)) and d.get("covers")), None)
        if doc is None:
            return mine, None
        bring(root, doc, leave_out=leave_out, store=store)
        got = Stands(int(doc["claim"]), int(doc["covers"]))
        (root / HERE).write_text(json.dumps({"claim": got.claim, "covers": got.files}), encoding="utf-8")
        logger.warning("job %s: its folder was brought from the store (%d files, claim %d)", job_id, len(doc["files"]), got.claim)
        return got, doc
    except Exception:  # noqa: BLE001 - said in the log; what is here counts, if it is whole
        logger.warning("job %s: its folder was not brought from the store", job_id, exc_info=True)
        return mine if (root / HERE).exists() else NOTHING, None


def _safe(root: Path, rel: str) -> Path:
    pure = PurePosixPath(rel)
    if pure.is_absolute() or ".." in pure.parts or not pure.parts or "\\" in rel:
        raise ValueError(f"{rel!r} is no path in a run's folder")
    return root / pure


def bring(root: Path, doc: dict[str, Any], *, leave_out: Iterable[str | Path] = (), store: Any = None) -> None:
    """The folder as this list has it, in the place of what an earlier run of the job left here. Raises when a file is missing or is
    not the one that was kept."""
    if str(root) != str(doc.get("root")):
        raise ValueError(f"it was made in {doc.get('root')} and what is in it names that place")
    files: dict[str, dict[str, Any]] = doc["files"]
    need = sum(int(r["bytes"]) for r in files.values())
    root.mkdir(parents=True, exist_ok=True)
    if need > (free := shutil.disk_usage(root).free):
        raise OSError(f"it takes {need / 1e9:.1f} GB and this machine has {free / 1e9:.1f} GB free")
    (root / HERE).unlink(missing_ok=True)                # (until all of it is here, nothing here counts)
    out = {os.path.abspath(p) for p in leave_out if p}
    for child in root.iterdir():
        if child.is_dir() and not any(o.startswith(str(child) + os.sep) for o in out):
            shutil.rmtree(child)
    store = _store(store)
    packs: dict[str, dict[str, dict[str, Any]]] = {}
    apart: list[tuple[str, dict[str, Any]]] = []
    for rel, row in files.items():
        _safe(root, rel).parent.mkdir(parents=True, exist_ok=True)
        if "in" in row:
            packs.setdefault(row["in"], {})[rel] = row
        else:
            apart.append((rel, row))
    with ThreadPoolExecutor(AT_ONCE) as pool:
        list(pool.map(lambda kv: _unpacked(root, store, *kv), packs.items()))
        list(pool.map(lambda b: _fetched(root, store, *b), apart))


def _unpacked(root: Path, store: Any, key: str, rows: dict[str, dict[str, Any]]) -> None:
    with tempfile.TemporaryDirectory(prefix="run_folder_") as tmp:
        tgz = Path(tmp) / "pack.tar.gz"
        store.download_file(object_key=key, destination=tgz)
        left = set(rows)
        with tarfile.open(tgz, "r:gz") as tar:
            for ti in tar:
                if ti.name in left and ti.isreg():
                    dest, fh = _safe(root, ti.name), tar.extractfile(ti)
                    assert fh is not None
                    with dest.open("wb") as sink:
                        shutil.copyfileobj(fh, sink)
                    dest.chmod(ti.mode & 0o777)
                    os.utime(dest, ns=(rows[ti.name]["mtime"],) * 2)
                    left.discard(ti.name)
        if left:
            raise FileNotFoundError(f"{len(left)} file(s) are not in what was kept, {sorted(left)[0]} the first")


def _fetched(root: Path, store: Any, rel: str, row: dict[str, Any]) -> None:
    from meshpipeline.engines import bucket_files as BF
    dest = _safe(root, rel)
    if row.get("held"):
        from meshpipeline.contracts.kept_objects import kept_reader
        k = BF.Kept(rel=rel, bytes=int(row["bytes"]), mode=int(row["mode"]), sha256=str(row["sha256"]), fetch=True, **row["held"])
        with dest.open("wb") as sink:
            for piece in BF.raw_chunks(k, kept_reader()):
                sink.write(piece)
        BF.remember([k])
    else:
        store.download_file(object_key=str(row["object"]), destination=dest)
    if BF.digest(dest) != row["sha256"]:
        raise OSError(f"{rel} is not the file that was kept")
    dest.chmod(int(row["mode"]) & 0o777)
    os.utime(dest, ns=(int(row["mtime"]),) * 2)


# ------------------------------------------------------------------------------------------------------- the run is over
def let_go(job_id: object, claim: int, *, store: Any = None) -> int:
    """What was kept of a run that has ended, deleted. How many objects went; never raises."""
    from meshpipeline.artifact_keys import run_folder_key
    gone = 0
    for g in range(1, int(claim) + 1):
        try:
            at = _store(store)
            doc = _list(at, job_id, g)
            for key in [*((doc or {}).get("objects") or []), *([run_folder_key(str(job_id), g)] if doc else [])]:
                at.delete_object(object_key=key)
                gone += 1
        except Exception:  # noqa: BLE001 - tidying, after the run
            logger.warning("job %s: not all that was kept of its folder was deleted", job_id, exc_info=True)
    return gone


async def let_go_if_over(session_factory: Any, job_id: object, claim: int, *, built: Any = None) -> None:
    """At a worker's end: what was kept for whoever takes the run up is let go when the run is over - ended, handed over, or stopped by
    the user - and only then. `built`: the workspace that was handed over. Never raises."""
    import asyncio
    import uuid

    from meshpipeline.persistence.job_state import TERMINAL_STATES
    from meshpipeline.persistence.models import SimulationJob
    try:
        async with session_factory() as db:
            job = await db.get(SimulationJob, uuid.UUID(str(job_id)))
            over = job is None or job.status in TERMINAL_STATES
        if not over:
            return
        await asyncio.to_thread(let_go, job_id, claim)
        from meshpipeline.contracts.mesh_execution import release_job_results
        await asyncio.to_thread(release_job_results, job_id)
        if built:
            from meshpipeline.application.artifact_uploader import release_kept
            await asyncio.to_thread(release_kept, Path(str(built)))
    except Exception:  # noqa: BLE001 - tidying, after the run
        logger.warning("job %s: what was kept of its run was not let go", job_id, exc_info=True)


__all__ = ["BEAT_S", "HERE", "LAST_COPY_S", "NOTHING", "RunFolder", "Stands", "bring", "let_go", "let_go_if_over", "root_of", "stands"]
