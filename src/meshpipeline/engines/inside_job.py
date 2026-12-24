# Responsibility: THE INSIDE OF A FLOW MESH TOO LARGE FOR THE WORKER, MADE ON THE MESH MACHINE: that machine gets the mesh's
#   delivered case from the store itself, makes the file Section reads (engines/flow_section), and puts it with the build.
# Owns: the job file the worker writes (JOB_FILE) and the machine's side of it (run_job); the unpacking of a delivered case.
# Boundaries: the store is reached by two addresses that open one object each, to read and to write, for the time of the
#   run: the machine is given no other way in. When it runs, and who waits, is application/inside_on_machine's; the exchange
#   is the mesh executor's (contracts/mesh_execution.run_aside).
# Collaborates with: runtime/mesh_runner.py (calls run_job), application/build_inside.py (unpacks the same case).
from __future__ import annotations

import json
import logging
import shutil
import tempfile
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

from meshpipeline.engines.flow_section import INSIDE_FILE

logger = logging.getLogger(__name__)

#: its presence in a workspace makes a run this one, and what that run is called to the exchange
JOB_FILE, NAME = "flow_inside_job.json", "flow_inside"
#: how long the store may say nothing, seconds, and how often it is asked before the run gives up
_QUIET_S, _TRIES = 120, 3


def pack(ws: Path, *, case: str, to: str) -> None:
    """The job put in `ws`: the addresses of the delivered case and of the file to be made of it."""
    (ws / JOB_FILE).write_text(json.dumps({"case": case, "to": to}), encoding="utf-8")


def is_job(ws: Path | str) -> bool:
    return (Path(ws) / JOB_FILE).is_file()


def unpack(packed: IO[bytes], top: Path) -> Path:
    """A delivered case unpacked under `top` as it is read, without the solver files in it: the folder that has the mesh."""
    import tarfile

    from meshpipeline.engines.cfd_exports import case_root

    def wanted(member: tarfile.TarInfo, to: str) -> tarfile.TarInfo | None:
        return None if member.name.endswith(".zip") else tarfile.data_filter(member, to)
    with tarfile.open(fileobj=packed, mode="r|gz") as tar:
        tar.extractall(top, filter=wanted)      # noqa: S202 - our own archive, each member through the data filter
    return next(ws for ws in (top, *top.iterdir()) if case_root(ws) is not None)


def _asked(do: Callable[[], Any]) -> Any:
    """What the store says to `do`, asked again when it fails."""
    for left in reversed(range(_TRIES)):
        try:
            return do()
        except Exception as exc:  # noqa: BLE001 - (never the address in a log: it opens the object)
            if not left:
                raise
            logger.warning("flow inside: the store did not answer (%s): asked again", type(exc).__name__)
            time.sleep(1)


def _fetched(url: str, here: Path) -> Path:
    top = Path(tempfile.mkdtemp(dir=here))
    try:
        with urllib.request.urlopen(url, timeout=_QUIET_S) as packed:  # noqa: S310 - the store's own address, from the worker
            return unpack(packed, top)
    except BaseException:
        shutil.rmtree(top)
        raise


def _put(out: Path, url: str) -> None:
    with open(out, "rb") as fh:
        ask = urllib.request.Request(url, data=fh, method="PUT", headers={  # noqa: S310 - as above
            "Content-Length": str(out.stat().st_size), "Content-Type": "application/octet-stream"})
        with urllib.request.urlopen(ask, timeout=_QUIET_S) as said:  # noqa: S310 - as above
            said.read()


def run_job(ws: Path | str) -> dict[str, Any]:
    """ON THE MESH MACHINE: the file made and put with the build. A native result, with "inside": what was made and its
    seconds, or None for a mesh with nothing to make it of."""
    from meshpipeline.engines import flow_section
    path, began = Path(ws) / JOB_FILE, time.monotonic()
    job = json.loads(path.read_text(encoding="utf-8"))
    path.unlink()                               # (the addresses never travel home with the run's files)
    try:
        with tempfile.TemporaryDirectory(prefix=f"{NAME}_") as tmp:
            here = Path(tmp)
            case = _asked(lambda: _fetched(job["case"], here))
            fetched = time.monotonic()
            made = flow_section.write(case, out=here / INSIDE_FILE)
            if made is None:
                return {"rc": 0, "timed_out": False, "log_tail": "", "inside": None}
            done = time.monotonic()
            _asked(lambda: _put(here / INSIDE_FILE, job["to"]))
            said = {**made, "case_s": round(fetched - began, 1), "put_s": round(time.monotonic() - done, 1)}
    except Exception as exc:  # noqa: BLE001 - said to the worker, which leaves it to be asked for again
        logger.warning("flow inside: not made", exc_info=not isinstance(exc, OSError))
        return {"rc": 1, "timed_out": False, "log_tail": f"[FLOW_INSIDE] {type(exc).__name__}"}
    logger.info("flow inside: %s", said)
    return {"rc": 0, "timed_out": False, "log_tail": "", "inside": said}


__all__ = ["JOB_FILE", "NAME", "is_job", "pack", "run_job", "unpack"]
