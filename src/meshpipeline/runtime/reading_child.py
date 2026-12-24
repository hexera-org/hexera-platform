# Responsibility: Read an uploaded part in a program of its own, for the chat's worker.
# Owns: the program of each reading (started, watched, ended), its place behind the chats (priority, process group, first to go when
#   the machine runs short), and which one makes room when several do not fit into the machine's memory together.
# Boundaries: it knows nothing of what is read (application/engineer_part.preread reads, and marks where a reading stands). A program
#   that dies costs that one reading, which is asked for again; no conversation notices.
# Collaborates with: application/engineer_part (set_reader, lost, waits_for_room), runtime/celery_worker.py (which sets it on the
#   chat's worker), runtime/drawing_child.py (the server that starts the programs), sandbox/liveness.py (life and memory).
"""SEVERAL READINGS ON ONE MACHINE. No number limits them: they share the cores, so a small part is not kept waiting by a big one.
What can run out is the memory. When it is about to (the guard the builds have), the reading that began last ends and gives its memory
back; what it had read of its part stays, and it goes on when there is room again. The one that began first never gives way, so there
is always one that finishes, and no two can push each other out in turns."""
from __future__ import annotations

import contextlib
import logging
import os
import signal
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from meshpipeline.sandbox import liveness

logger = logging.getLogger(__name__)

#: how often a reading is looked at
LOOK_S = 0.5
#: a chat's threads come first: a reading takes the cores they leave (the system's own scale, its last step)
BEHIND_THE_CHATS = 19
#: the first to go should the machine itself run short (the kernel's own scale, its last step)
_FIRST_TO_GO = 1000
#: how a go at a reading ended without an answer
ROOM, LOST, ENDED = "made room", "lost", "ended"

_lock = threading.Lock()
#: the readings of this process, the one that began first in front
_at_work: list[_Reading] = []


class _Reading:
    def __init__(self, session_id: str, sha: str) -> None:
        self.session_id, self.sha = session_id, sha
        self.child: Any = None
        self.over = False           # (ended from outside: nobody waits for it any more)
        self.held = 0               # (what it held when it made room)
        self._used = 0

    def end(self) -> None:
        self.over = True
        self._stop()

    def _stop(self) -> None:
        pid = getattr(self.child, "pid", None)
        for p in (*liveness.descendants(pid), pid) if pid else ():      # (what it started is in groups of its own)
            with contextlib.suppress(OSError):
                os.kill(p, signal.SIGKILL)

    def _gives_way(self) -> bool:
        """Whether the memory in use passes the guard by the next look, growing as it just did, and this is the reading that began
        last of those running."""
        now = liveness.memory_in_use()
        if now is None:
            return False
        grew, self._used = max(0, now[0] - (self._used or now[0])), now[0]
        if now[0] + grew <= liveness.MEMORY_GUARD_SHARE * now[1]:
            return False
        with _lock:
            running = [r for r in _at_work if r.child is not None]
        return len(running) > 1 and running[-1] is self

    def go(self, asked: dict[str, Any]) -> dict | str:
        """One go at the reading: what it gave, or how it ended without (ROOM, LOST, ENDED)."""
        from meshpipeline.runtime.drawing_child import programs
        ctx = programs()
        mine, theirs = ctx.Pipe(duplex=False)
        child = ctx.Process(target=_child, args=(theirs, _compose, asked), name=f"reading-{self.session_id}")
        # (twice the stillness of one program: a step of it that hangs is ended where it is known what to do without it)
        still = liveness.Stillness(2 * liveness.STILL_S)
        try:
            child.start()
            theirs.close()
            self.child, self._used = child, 0
            while not mine.poll(LOOK_S):
                if self.over:
                    return ENDED
                if still.over(child.pid):
                    logger.warning("part reading: no sign of life for %.0f s - session=%s", still.limit_s, self.session_id)
                    return LOST
                if self._gives_way():
                    held = liveness.sample_tree(child.pid)
                    self.held = max(self.held, held.rss_bytes if held is not None else 0)
                    return ROOM
            return dict(mine.recv())
        except (EOFError, OSError):
            return ENDED if self.over else LOST
        finally:
            self._stop()
            if child.pid is not None:
                child.join(30)
            self.child = None           # (only now: its memory is given back before another is asked to make room)
            mine.close()

    def _has_room(self) -> bool:
        """Whether no other reading runs and this is the first of those waiting, or the machine has room for twice what it held: it
        will hold more than when it made room."""
        with _lock:
            if not any(r.child is not None for r in _at_work) and next(r for r in _at_work if r.child is None) is self:
                return True
        now = liveness.memory_in_use()
        return now is not None and now[0] + 2 * self.held <= liveness.MEMORY_GUARD_SHARE * now[1]

    def wait_for_room(self) -> None:
        from meshpipeline.application import engineer_part as EP
        from meshpipeline.engineer import kept_reading as KEPT
        logger.info("part reading: made room, it held %.1f GB - session=%s", self.held / 1e9, self.session_id)
        told: float | None = None
        while not self.over and not self._has_room():
            if told is None or time.monotonic() - told >= KEPT.BEAT_S:
                told = time.monotonic()
                EP.waits_for_room(self.session_id, self.sha)
            time.sleep(LOOK_S)


def _compose() -> None:
    from meshpipeline.runtime.composition import install_adapters
    from meshpipeline.runtime.logging import setup_logging
    setup_logging()
    install_adapters()


def _child(conn: Any, compose: Callable[[], None], asked: dict[str, Any]) -> None:
    os.setsid()
    os.nice(BEHIND_THE_CHATS)
    with contextlib.suppress(OSError):          # (no such scale here: the memory is watched all the same)
        Path("/proc/self/oom_score_adj").write_text(str(_FIRST_TO_GO))
    compose()
    from meshpipeline.application.engineer_part import preread
    conn.send(preread(**asked))
    conn.close()


def read(**asked: Any) -> dict:
    """The part read in a program of its own (engineer_part.preread): {"state": how it ended}. Asked for again while the same part is
    being read here, there is nothing to do; another part of the same conversation takes the place of the one before."""
    import meshpipeline.settings.runtime as rtcfg
    from meshpipeline.application import engineer_part as EP

    me = _Reading(str(asked.get("session_id") or ""), str(asked.get("sha") or ""))
    with _lock:
        same = [r for r in _at_work if r.session_id == me.session_id and not r.over]
        if any(r.sha == me.sha for r in same):
            return {"state": "reading"}
        _at_work.append(me)
    for r in same:
        r.end()
    got: dict | str = LOST
    try:
        root = Path(rtcfg.JOBS_DIR) / me.session_id
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="engineer-preread-", dir=root, ignore_cleanup_errors=True) as folder:
            while (got := me.go({**asked, "folder": folder})) == ROOM:
                me.wait_for_room()
                if me.over:
                    break
    finally:
        with _lock:
            _at_work.remove(me)
    if isinstance(got, dict):
        return got
    if got == LOST:
        logger.warning("part reading: its program ended without an answer - session=%s", me.session_id)
        EP.lost(me.session_id, asked.get("owner_id"), asked.get("source"), here=True)
    return {"state": got}


def end(session_id: str) -> int:
    """The readings of this conversation ended, with every program they started: how many there were."""
    with _lock:
        mine = [r for r in _at_work if r.session_id == str(session_id) and not r.over]
    for r in mine:
        r.end()
    return len(mine)


__all__ = ["end", "read"]
