# Responsibility: THE ONE PLACE WHERE THE READING OF AN UPLOAD IS KEPT AND FOUND AGAIN: a part is read once, for the card, and the run
#   that Proceed starts takes that reading - the same file by its content, read by the same code in the same unit - or waits for
#   it while it is still going on (Areen, 23 Dec: the longest wait after Proceed was the same file read over again).
# Owns: the marker that says where an upload's one reading stands (preread.json), the scene it made (preread.tar.gz: what a chat turn is
#   answered from), what a mesher takes beside it (preread-mesher.tar.gz: the part as opened, prepared and joined), and whether a
#   reading is the one wanted, is still going on, or was lost with its worker.
# Boundaries: it reads no part and starts no reading (application/engineer_part.py), and does not judge whether the run's staged
#   part is the part that was read (engines/fea_engineer.py). A reading that cannot be brought back is none: the run reads then.
# Collaborates with: application/engineer_part.py (marks and keeps), application/card_press.py (the page's line), engines/fea_engineer.py.
from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import logging
import shutil
import tarfile
import tempfile
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from meshpipeline.contracts.file_content import content_sha256

logger = logging.getLogger(__name__)

#: a reading says it is alive this often; one silent this long (its worker went away) is started again
BEAT_S = 20.0
BEAT_LOST_S = 90.0
#: one waiting in the queue this long was lost with its broker or worker, and is queued again
QUEUED_LOST_S = 900.0
#: how often a run that waits for a reading looks at where it stands
LOOK_S = 1.0
#: a chat turn is answered from a scene's facts and arrays; a mesher takes the shapes too, which are large (gmsh_prep.KEPT_FILES)
_FACTS = (".json", ".npz")
#: the folders of the two archives: the scene, and the file it was read from where that is not the upload itself
_FOLDERS = ("scene", "part")


# ------------------------------------------------------------------------------------------------------ the store
def keys(session_id: str) -> tuple[str, str, str]:
    """(the marker, the scene, what a mesher takes beside it)."""
    from meshpipeline.artifact_keys import engineer_chat_key
    of = functools.partial(engineer_chat_key, str(session_id))
    return of("preread.json"), of("preread.tar.gz"), of("preread-mesher.tar.gz")


def put_json(store: Any, key: str, data: dict) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "x.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        store.upload_file(local_path=p, object_key=key, content_type="application/json")


def get_json(store: Any, key: str) -> dict | None:
    if not store.exists(object_key=key):
        return None
    got = json.loads(store.get_bytes(object_key=key))
    return got if isinstance(got, dict) else None


def put_marker(store: Any, session_id: str, marker: dict) -> None:
    put_json(store, keys(session_id)[0], marker)


def marker(store: Any, session_id: str) -> dict | None:
    return get_json(store, keys(session_id)[0])


# ----------------------------------------------------------------------------------------- where a reading stands
def going(m: dict) -> bool:
    """Whether the marked reading is on its way: in the queue, waiting for the check, or being read by a live worker."""
    now, since = time.time(), float(m.get("since") or 0.0)
    if m.get("state") == "reading":
        return now - float(m.get("beat") or since) < BEAT_LOST_S
    return m.get("state") in ("queued", "waits_check") and now - since < QUEUED_LOST_S


def other_unit(then: Any, now: Any) -> bool:
    """Whether a reading made at `then` metres per file unit (none: millimetres, the readers' own assumption) is not the
    one in force `now` (none: nobody has said)."""
    return bool(now) and abs(float(now) / (float(then) if then else 1e-3) - 1.0) > 1e-9


def right(m: dict, scale: float | None) -> bool:
    """Whether the marked reading is finished, in the unit in force."""
    return m.get("state") == "done" and not other_unit(m.get("scale_to_m"), scale)


@functools.lru_cache(maxsize=1)
def reader() -> str:
    """WHICH CODE READS PARTS: a digest of the packages a part is read with (engineer/, cad/). A reading made by other
    code is not taken over: its faults may be fixed since, and its face numbers may not be the ones a build sees."""
    import meshpipeline
    root, h = Path(meshpipeline.__file__).parent, hashlib.sha256()
    for f in sorted(f for sub in ("engineer", "cad") for f in (root / sub).rglob("*.py")):
        h.update(f.relative_to(root).as_posix().encode() + b"\0" + f.read_bytes())
    return h.hexdigest()[:16]


# ------------------------------------------------------------------------------------------------ kept and fetched
def _put_archive(store: Any, key: str, files: Iterable[tuple[Path, str]]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tgz = Path(tmp) / "kept.tar.gz"
        # (packed quickly: the reading is waited for, and it is fetched once or twice)
        with tarfile.open(tgz, "w:gz", compresslevel=1) as tar:
            for p, name in files:
                tar.add(p, arcname=name)
        store.upload_file(local_path=tgz, object_key=key, content_type="application/gzip")


def _shapes(scene: Path) -> list[Path]:
    """What a scene keeps of the part itself for the builds after it: the prepared part and the joined one, with their facts."""
    from meshpipeline.engineer.gmsh_prep import KEPT_FILES
    return [scene / name for name in KEPT_FILES if (scene / name).is_file()]


def keep_scene(store: Any, session_id: str, scene: Path) -> None:
    """A read scene (its facts and arrays) put beside the record."""
    shapes = _shapes(scene)
    _put_archive(store, keys(session_id)[1], [(p, f"scene/{p.name}") for p in sorted(scene.iterdir())
                                              if p.is_file() and p.suffix in _FACTS and p not in shapes])


def keep_for_the_mesher(store: Any, session_id: str, scene: Path, cad: Path, upload_sha: str) -> dict[str, Any]:
    """What a build opens in place of the upload, put beside the scene: the part as it was prepared and joined, the shape the CAD
    kernel opened, and the file the scene was read from when that is not the upload byte for byte. The marker's `file`: its
    name, whether it was made from the upload, and what the upload read like in the form every program takes (`forms`)."""
    from meshpipeline.cad.opened_shape import NAMES, SHAPE
    made = file_sha256(cad) != upload_sha
    beside = [cad.with_name(cad.name + end) for end in (SHAPE, NAMES)]
    files = [(p, f"scene/{p.name}") for p in _shapes(scene)]
    files += [(p, f"part/{p.name}") for p in ([cad] if made else []) + beside if p.is_file()]
    _put_archive(store, keys(session_id)[2], files)
    work = scene.parent / "part_in"
    forms = [p for p in sorted(work.iterdir()) if p.is_file() and not p.name.endswith((SHAPE, NAMES))] if work.is_dir() else []
    return {"name": cad.name, "made": made, "forms": sorted({content_sha256(p) for p in forms}) if made else []}


def file_sha256(path: str | Path) -> str:
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _of_a_reading(member: str) -> bool:
    """Whether a name in an archive is one file of a kept reading: straight in one of its two folders, and nowhere else."""
    folder, _, name = member.partition("/")
    return folder in _FOLDERS and name[:1] not in ("", ".") and not set(name) & set("/\\:")


def _unpacked(store: Any, key: str, into: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tgz = Path(tmp) / "kept.tar.gz"
        store.download_file(object_key=key, destination=tgz)
        with tarfile.open(tgz, "r:gz") as tar:
            for mem in tar:
                data = tar.extractfile(mem) if mem.isfile() and _of_a_reading(mem.name) else None
                if data is not None:
                    at = into / mem.name
                    at.parent.mkdir(parents=True, exist_ok=True)
                    with at.open("wb") as out:
                        shutil.copyfileobj(data, out)


def fetch(store: Any, session_id: str, here: Path, *, for_the_mesher: bool = False) -> bool:
    """The kept scene put into `here`/scene (and, for a mesher, its shapes too, with the file it was read from in `here`/part)."""
    _marker, scene, mesher = keys(session_id)
    try:
        _unpacked(store, scene, here)
        if for_the_mesher and store.exists(object_key=mesher):
            _unpacked(store, mesher, here)
        return (here / "scene" / "scene.json").exists()
    except Exception:  # noqa: BLE001 - read again
        logger.warning("kept reading: not taken - session=%s", session_id, exc_info=True)
        shutil.rmtree(here / "scene", ignore_errors=True)
        return False


def shapes_of(store: Any, session_id: str, here: Path) -> bool:
    """The kept shapes put beside a scene that came with a record, which holds no shapes: a build of a study joined the assembly
    again without them. Only when the kept reading numbers the part as this scene does; whether one fits a build is asked where
    it is opened (gmsh_prep). Never raises."""
    from meshpipeline.engineer.gmsh_prep import JOINED_BREP, KEPT_FACTS
    scene = Path(here) / "scene"
    try:
        mine = json.loads((scene / "scene.json").read_text(encoding="utf-8"))
        loaded = mine.get("loaded") or {}
        needed = scene / (JOINED_BREP if loaded.get("join_kept") else KEPT_FACTS)
        if needed.is_file():
            return True
        if loaded.get("waiting") or not store.exists(object_key=keys(session_id)[2]):
            return False
        with tempfile.TemporaryDirectory(dir=here) as tmp:
            if not fetch(store, session_id, Path(tmp), for_the_mesher=True):
                return False
            brought = Path(tmp) / "scene"
            if same_numbers(mine, json.loads((brought / "scene.json").read_text(encoding="utf-8"))):
                for p in _shapes(brought):
                    shutil.move(str(p), str(scene / p.name))
        return needed.is_file()
    except Exception:  # noqa: BLE001 - the part is prepared and joined in the build then
        logger.warning("kept reading: its shapes were not brought - session=%s", session_id, exc_info=True)
        return False


def copy(store: Any, earlier: str, session_id: str) -> None:
    """An earlier session's kept reading put beside this one's record. Raises when it is gone."""
    with tempfile.TemporaryDirectory() as tmp:
        for old, new in list(zip(keys(earlier), keys(session_id), strict=True))[1:]:
            if new.endswith("-mesher.tar.gz") and not store.exists(object_key=old):
                continue                   # (a build opens the upload itself then)
            tgz = Path(tmp) / "kept.tar.gz"
            store.download_file(object_key=old, destination=tgz)
            store.upload_file(local_path=tgz, object_key=new, content_type="application/gzip")


# ------------------------------------------------------------------------------------- the reading behind the card
@dataclass(frozen=True)
class Behind:
    """The reading behind the card, brought to a run: its scene's folder, the file a build opens, and the scene's facts."""

    folder: Path
    cad: Path
    scene: dict[str, Any]

    @property
    def unit_to_mm(self) -> float:
        return float((self.scene.get("loaded") or {}).get("unit_to_mm") or 1.0)


async def behind_the_card(here: Path, *, session_id: str, sha: str, source: str | Path, scale: float | None,
                          doing: Callable[[str], Awaitable[None]],
                          sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> Behind | None:
    """THE READING A RUN GOES ON WITH: the one made of this upload (`sha`) for its card, laid out under `here`, waited for while it is
    still going on (`doing`: told the step it is at, "" before it says one). `source`: the run's own copy of the upload; `scale`:
    metres per file unit, as the run was approved. None when there is none to take - nothing was kept, other code or
    another unit read it, it failed or its worker went away, or the run's file is no longer the upload - and the run reads
    the part itself. Never raises but for a run that is stopped."""
    if not session_id or not sha or not source:
        return None
    from meshpipeline.contracts import progress_clock
    from meshpipeline.contracts.object_storage import get_object_store
    said: str | None = None
    m: dict[str, Any] = {}
    try:
        store = await asyncio.to_thread(get_object_store)
        while True:
            try:
                now = await asyncio.to_thread(marker, store, session_id)
                m = now or {}
            except Exception:  # noqa: BLE001 - the store is away for a moment: what it said last holds as long as a beat does
                if not _coming(m):
                    raise
            if m.get("sha") != sha or m.get("reader") not in (None, reader()) or m.get("scale_to_m") and other_unit(m["scale_to_m"], scale):
                return None
            if m.get("reader") and right(m, scale):
                return await asyncio.to_thread(_brought, store, session_id, m, Path(here), Path(source))
            if not _coming(m):
                return None
            if said != (step := str(m.get("step") or "")):
                said = step
                await doing(step)
            with progress_clock.waiting(BEAT_LOST_S):
                await sleep(LOOK_S)
    except Exception:  # noqa: BLE001 - the run reads the part itself
        logger.warning("kept reading: the one behind the card was not taken - session=%s", session_id, exc_info=True)
        return None


def _coming(m: dict) -> bool:
    """Whether a run waits for the marked reading: it is being read, or was put in the queue so lately that its worker may still take it
    (a reading stands behind nothing there: runtime/reading_child; one that lost its program is asked for again)."""
    return going(m) and (m.get("state") == "reading" or m.get("state") == "queued" and time.time() - float(m.get("since") or 0.0) < BEAT_LOST_S)


def _brought(store: Any, session_id: str, m: dict, here: Path, source: Path) -> Behind | None:
    from meshpipeline.cad.opened_shape import linked
    from meshpipeline.engineer.part_input import AS_DRAWN
    file = dict(m.get("file") or {})
    if not file.get("name") or m.get("read_as") not in AS_DRAWN:
        return None
    if file_sha256(source) != m["sha"] and content_sha256(source) not in file.get("forms", ()):
        logger.info("kept reading: this run's file is not the upload as it was read - session=%s", session_id)
        return None
    into = here / "behind_the_card"
    shutil.rmtree(into, ignore_errors=True)
    if not fetch(store, session_id, into, for_the_mesher=True):
        return None
    cad = into / "part" / str(file["name"])
    cad.parent.mkdir(exist_ok=True)
    if not file.get("made"):
        linked(source, cad)
    if not cad.is_file():
        return None
    return Behind(into / "scene", cad, json.loads((into / "scene" / "scene.json").read_text(encoding="utf-8")))


def same_numbers(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Whether two readings number every body, face and edge alike: the same ids at the same places."""
    def rows(scene: dict[str, Any]) -> list[tuple]:
        return [(k, r.get("id"), r.get("kind"), r.get("centre_mm") or r.get("middle_mm"), r.get("box_mm"))
                for k in ("parts", "faces", "edges") for r in scene.get(k) or []]
    return rows(a) == rows(b)


__all__ = ["BEAT_LOST_S", "BEAT_S", "QUEUED_LOST_S", "Behind", "behind_the_card", "copy", "fetch", "get_json", "going",
           "keep_for_the_mesher", "keep_scene", "keys", "marker", "other_unit", "put_json", "put_marker", "reader", "right", "same_numbers",
           "shapes_of"]
