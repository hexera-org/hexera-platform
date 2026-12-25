# Responsibility: Collect a jailed child's stdout/stderr without letting it grow the parent's memory.
# Owns: draining both pipes to the end while keeping only the last `cap` bytes of each.
# Boundaries: it never kills anything itself - on timeout it calls the caller's `kill`, then reaps.
from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Callable
from typing import IO

#: what a caller keeps of each stream by default: far more than any caller shows, far less than RAM
DEFAULT_CAP = 64 * 1024
_CHUNK = 64 * 1024


class _Tail:
    """The last `cap` bytes read from one pipe; everything before is read and dropped."""

    def __init__(self, cap: int) -> None:
        self.cap = max(0, int(cap))
        self.buf = bytearray()
        self.dropped = 0

    def feed(self, chunk: bytes) -> None:
        self.buf += chunk
        if len(self.buf) > 2 * self.cap:            # trim in batches: amortised O(n)
            cut = len(self.buf) - self.cap
            del self.buf[:cut]
            self.dropped += cut

    def value(self) -> bytes:
        if len(self.buf) > self.cap:
            self.dropped += len(self.buf) - self.cap
            del self.buf[: len(self.buf) - self.cap]
        return bytes(self.buf)


def _drain(pipe: IO[bytes], tail: _Tail) -> None:
    try:
        while True:
            chunk = pipe.read1(_CHUNK) if hasattr(pipe, "read1") else pipe.read(_CHUNK)
            if not chunk:
                return
            tail.feed(chunk)
    except (OSError, ValueError):
        return


def _feed_stdin(pipe: IO[bytes], data: bytes) -> None:
    try:
        pipe.write(data)
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        try:
            pipe.close()
        except OSError:
            pass


def communicate_bounded(proc: subprocess.Popen, *, timeout: float, cap: int = DEFAULT_CAP,
                        input: bytes | None = None,
                        kill: Callable[[], None] | None = None) -> tuple[bytes, bytes]:
    """Like `proc.communicate(input, timeout)` for a binary-mode Popen, but each stream keeps only its
    last `cap` bytes. On timeout: `kill()` (default `proc.kill`), reap, then raise TimeoutExpired."""
    out, err = _Tail(cap), _Tail(cap)
    threads = []
    for pipe, tail in ((proc.stdout, out), (proc.stderr, err)):
        if pipe is not None:
            t = threading.Thread(target=_drain, args=(pipe, tail), daemon=True)
            t.start()
            threads.append(t)
    if proc.stdin is not None:
        t = threading.Thread(target=_feed_stdin, args=(proc.stdin, input or b""), daemon=True)
        t.start()
        threads.append(t)
    deadline = time.monotonic() + timeout
    timed_out = False
    try:
        proc.wait(timeout=max(0.0, deadline - time.monotonic()))
        for t in threads:                       # a forked grandchild may still hold the pipes open
            t.join(max(0.0, deadline - time.monotonic()))
            if t.is_alive():
                timed_out = True
                break
    except subprocess.TimeoutExpired:
        timed_out = True
    if timed_out:
        try:
            (kill or proc.kill)()
        except (OSError, ProcessLookupError):
            pass
        for t in threads:
            t.join(2.0)
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        raise subprocess.TimeoutExpired(proc.args, timeout, output=out.value(), stderr=err.value())
    for pipe in (proc.stdout, proc.stderr):
        if pipe is not None:
            try:
                pipe.close()
            except OSError:
                pass
    return out.value(), err.value()


__all__ = ["DEFAULT_CAP", "communicate_bounded"]
