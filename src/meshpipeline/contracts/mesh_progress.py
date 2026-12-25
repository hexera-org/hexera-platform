# Responsibility: Carry what a running mesher reports about itself ("adding wall layers") from the
# thread that waits on it to the run's event stream, without the executor knowing the stream.
# Boundaries: a context-local relay. The executor adapter calls `report` while it waits; the code
# that starts the mesh installs where reports go (`relaying`). Nothing is published when nothing
# is installed, and a report that cannot be published is dropped - it is a courtesy, never a
# reason to fail or slow a mesh.
from __future__ import annotations

import logging
from collections.abc import Callable, Coroutine, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial

from meshpipeline.contracts.event_stream import ExecutionEventPublisher

logger = logging.getLogger(__name__)

StageSink = Callable[[dict], None]
_SINK: ContextVar[StageSink | None] = ContextVar("mesh_progress_sink", default=None)


@contextmanager
def relaying(sink: StageSink | None) -> Iterator[None]:
    """Send the mesher's stage reports made in this context (and the threads started from it with
    its context, as asyncio.to_thread does) to `sink`."""
    token = _SINK.set(sink)
    try:
        yield
    finally:
        _SINK.reset(token)


def listened_to() -> bool:
    """Whether what is reported here is said to anyone."""
    return _SINK.get() is not None


def sink() -> StageSink:
    """Where what is reported here goes; nowhere when nobody listens."""
    return _SINK.get() or (lambda _stage: None)


def report(stage: dict | None) -> None:
    """The mesher says it is at `stage` ({"key", "label"}). Never raises."""
    sink = _SINK.get()
    if sink is None or not isinstance(stage, dict):
        return
    if not stage.get("label"):
        return
    try:
        sink(stage)
    except Exception as exc:  # noqa: BLE001 - the live line is a courtesy
        logger.debug("mesh progress: a stage report was dropped (%s)", type(exc).__name__)


def beat() -> None:
    """The mesh is still running and its stage has not moved: say so (a heartbeat). The sink words
    it from the stage it last said and how long that stage has run. Never raises."""
    sink = _SINK.get()
    if sink is None:
        return
    try:
        sink({"beat": True})
    except Exception as exc:  # noqa: BLE001 - the live line is a courtesy
        logger.debug("mesh progress: a heartbeat was dropped (%s)", type(exc).__name__)


def narrating(publisher: Callable[[], ExecutionEventPublisher], loop, *, op_prefix: str) -> StageSink:
    """What is reported while no mesher is listened to (`relayed`, inside which this one is silent): a step of making the part
    ready or of a plan, said as its line alone, by whoever speaks then (`publisher`). Never a step of a build."""
    import asyncio

    from meshpipeline.contracts import narration as N
    said: list[tuple] = []

    def sink(stage: dict) -> None:
        if not stage.get("key"):
            return                                  # (a sign of life)
        kind, words = N.stage_words(str(stage["key"]))
        words = N.plain(str(stage.get("words") or "")) or words
        # (a step that goes on is said again only when its count has moved)
        now = (str(stage["key"]), words, stage.get("n"))
        if stage.get("n") is not None and said and said[-1] == now:
            return
        said.append(now)
        asyncio.run_coroutine_threadsafe(N.astep(publisher(), kind, words, n=stage.get("n"), of=stage.get("of"),
                                                 unit=str(stage.get("unit") or ""), op_id=f"{op_prefix}:{len(said)}"), loop
                                         ).add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
    return sink


def publishing_sink(publish: ExecutionEventPublisher, loop, *, op_prefix: str,
                    of: int | None = None, unit: str = "") -> StageSink:
    """A sink that publishes each NEW stage on the run's stream, from whatever thread reports it, on
    the event loop `loop` the publisher belongs to: as a `mesh_stage` event (the mesher's own
    label) AND as a narration step in the user's words (contracts/narration - never the label,
    which can name a tool). Repeats of the stage already said are dropped; a heartbeat (`beat`)
    re-says the current stage as "Still ... · N min". Each line gets its own identity, so a replay
    dedupes. A count (`n`) that moves while the stage stays is said again, so the number on the
    row moves; `of` and `unit` are the plan's own estimate ("of about 1.9M elements") when the
    mesher does not say one.

    AN ESTIMATE THE MESH HAS ALREADY PASSED IS DROPPED, not stretched: a mesh can and does come out
    bigger than its plan (a thin plate's layer stage can add several times the castellated cells),
    and "2.9M of about 1.9M cells" with a bar pinned at the end is a line an engineer would laugh
    at. Past the estimate the row says only the count it has measured - "2.9M cells so far" - and
    the bar goes with it. The count itself is never clamped: it is a measurement."""
    import asyncio
    import time

    from meshpipeline.contracts import narration as N

    # "key" is what was said last - the stage key and, for a step that carries its own line (`words`), that line -
    # and "stage" the stage key alone, which a heartbeat words
    said: dict = {"key": None, "stage": None, "since": 0.0, "n": None, "again": False, "own": "", "unit": ""}
    count = [0]
    # every step said in this mesher run: one that comes round again (the hex core's cubes, checks, cubes) is said
    # as work moving on ("Filling the core with cubes again"), never as the same line twice
    before: set[str] = set()

    async def _publish_stage(key: str, label: str, op_id: str) -> None:
        # awaited on the run's own loop, through the ownership-checked publisher like every
        # other execution event: a lost claim drops the line, never the mesh
        await publish.amesh_stage(key, label, op_id=op_id)

    async def _narrate(kind: str, words: str, op_id: str, n=None, of=None, unit: str = "") -> None:
        await N.astep(publish, kind, words, n=n, of=of, unit=unit, op_id=op_id)

    pending: list = []
    # ONE LINE AFTER ANOTHER, as the mesher said them: each waits for its publisher's own check of the run, and a quick mesh
    # names several stages between two looks at its log - said side by side, a later one was on the page first (23 Dec)
    turn = asyncio.Lock()

    async def _in_turn(say: Callable[[], Coroutine]) -> None:
        async with turn:
            await say()

    def _quiet(say: Callable[[], Coroutine]) -> None:
        fut = asyncio.run_coroutine_threadsafe(_in_turn(say), loop)
        fut.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
        pending[:] = [f for f in pending if not f.done()] + [fut]

    def _settle(timeout_s: float) -> None:
        # (from the thread that reports, never the loop's own: it waits on work that loop does)
        deadline = time.monotonic() + float(timeout_s)
        for fut in list(pending):
            try:
                fut.result(timeout=max(0.0, deadline - time.monotonic()))
            except Exception:  # noqa: BLE001 - a line not said in time is a line not said
                pass

    def _int(v):
        try:
            return int(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    def _sink(stage: dict) -> None:
        if stage.get("mesher_s") is not None:
            return          # (the mesher's own time for a stage it closed: kept by the timeline, never said)
        if stage.get("beat"):
            if said["key"] is None:
                return
            count[0] += 1
            kind, words = N.stage_words(said["stage"])
            still = N.still_words(said["own"] or words, time.monotonic() - said["since"],
                                  left=f"{said['n']:,} {said['unit']}" if said["n"] and said["unit"] else "")
            _quiet(partial(_narrate, kind, still, f"{op_prefix}:beat:{count[0]}"))
            return
        if not (stage.get("key") or stage.get("label")):
            return
        key = str(stage.get("key") or "")
        # A STEP WITH ITS OWN LINE (engines/mesher_stage.note's `words`: "First mesh done: 9,412 elements, 96% quads"):
        # said in place of the table's words when it passes the leak guard, and a new line is a new step even when
        # the stage key is the same ("Quality pass 2: ..." after "Quality pass 1: ...")
        own = N.plain(str(stage.get("words") or "")) or ""
        ident = f"{key}|{own}" if own else key
        n = _int(stage.get("n"))
        moved = ident == said["key"] and n is not None and n != said["n"]
        if ident == said["key"] and not moved:
            return
        count[0] += 1
        op = f"{op_prefix}:{count[0]}"
        if not moved:
            said["key"], said["stage"], said["since"] = ident, key, time.monotonic()
            said["again"] = not own and ident in before
            before.add(ident)
            _quiet(partial(_publish_stage, key, str(stage.get("label") or ""), op))
        said.update(n=n, own=own, unit=str(stage.get("unit") or ""))
        kind, words = N.stage_words(key)
        words = own or (N.again_words(words) if said["again"] else words)
        _of = _int(stage.get("of")) or (of if n is not None else None)
        if _of is not None and n is not None and n > _of:
            _of = None      # past its estimate: the count stands alone (see the docstring)
        _quiet(partial(_narrate, kind, words, f"{op}:say", n=n, of=_of,
                       unit=str(stage.get("unit") or (unit if n is not None else ""))))

    _sink.settle = _settle      # type: ignore[attr-defined]
    return _sink


def settle(timeout_s: float = 5.0) -> None:
    """Wait (at most `timeout_s`) until every line the installed sink has handed to its loop is said - so the
    mesher's last steps are on the stream BEFORE the mesh is said built, never after it. Called from the thread
    that reports; on an event loop's own thread, or with no sink, it returns at once. Never raises."""
    import asyncio

    sink = _SINK.get()
    wait = getattr(sink, "settle", None)
    if wait is None:
        return
    try:
        asyncio.get_running_loop()
        return              # the loop's own thread: waiting here would wait on itself
    except RuntimeError:
        pass
    try:
        wait(timeout_s)
    except Exception as exc:  # noqa: BLE001 - the live line is a courtesy
        logger.debug("mesh progress: not settled (%s)", type(exc).__name__)


class Timeline:
    """THE MESHER'S OWN STEPS WITH THEIR TIMES (UI brief item 4, the pipeline canvas): every new stage a mesher reports
    in one run (`report`: gmsh's log read by engines/mesher_log, a CFD case's remote beacon), with the wall-clock second
    it began and ended and the last count it said. Only what the mesher said: a stage it never reported is not here.
    A heartbeat or a stall line is not a step. Never raises."""

    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        import time
        self._clock = clock or time.time
        self.rows: list[dict] = []

    def record(self, stage: dict | None) -> None:
        try:
            if not isinstance(stage, dict) or stage.get("beat") or not stage.get("key"):
                return
            key = str(stage["key"])[:40]
            if isinstance(stage.get("mesher_s"), int | float) and not isinstance(stage.get("mesher_s"), bool):
                # THE MESHER'S OWN TIME for a stage it closed (gmsh's "Done meshing 2D (Wall 1.2s ...)"): kept on that
                # stage's newest row; never a new step
                closed = next((r for r in reversed(self.rows) if r["key"] == key), None)
                if closed is not None:
                    closed["mesher_s"] = float(stage["mesher_s"])
                return
            now, n = round(float(self._clock()), 3), stage.get("n")
            last = self.rows[-1] if self.rows else None
            if last is not None and last["key"] == key and "end" not in last:
                if isinstance(n, int) and not isinstance(n, bool):
                    last["n"] = n
                    if stage.get("unit"):
                        last["unit"] = str(stage["unit"])[:24]
                return
            if last is not None and "end" not in last:
                last["end"] = now
            row: dict = {"key": key, "start": now}
            if isinstance(n, int) and not isinstance(n, bool):
                row["n"] = n
                if stage.get("unit"):
                    row["unit"] = str(stage["unit"])[:24]
            self.rows.append(row)
        except Exception as exc:  # noqa: BLE001 - the record is a courtesy
            logger.debug("mesh progress: a step was not recorded (%s)", type(exc).__name__)

    def close(self) -> list[dict]:
        """The steps, the last one ended now (the mesher's run is over). Returns copies."""
        try:
            if self.rows and "end" not in self.rows[-1]:
                self.rows[-1]["end"] = round(float(self._clock()), 3)
        except Exception:  # noqa: BLE001
            pass
        return [dict(r) for r in self.rows]


@contextmanager
def relayed(publish, workspace, n: int, *, of: int | None = None, unit: str = "",
            timeline: Timeline | None = None) -> Iterator[None]:
    """ONE MESHER RUN WITH ITS STEPS LIVE: inside this block, what the mesher reports (`report`: the remote
    beacon the mesh client reads) is said on the run's stream (publishing_sink) as run `n` of `workspace`.
    Opened on the run's event loop, around the asyncio.to_thread that runs the mesher (the thread carries this
    context). A driver that starts a mesher without it says nothing while it meshes: the hex core sat on
    "Meshing on the cloud mesher..." for its whole build (dev-areen, 4 Dec) while its beacon held every step.
    No publisher, or one that cannot say a stage: the block is only the block. `timeline`: every stage reported is
    also recorded there with its time (Timeline), whether or not anything is said."""
    import asyncio

    sink = None
    if publish is not None and getattr(publish, "amesh_stage", None) is not None:
        sink = publishing_sink(publish, asyncio.get_running_loop(), op_prefix=stage_op_prefix(workspace, n),
                               of=of, unit=unit)
    if timeline is not None:
        said = sink

        def _both(stage: dict) -> None:
            timeline.record(stage)
            if said is not None:
                said(stage)
        if said is not None:
            _both.settle = said.settle      # type: ignore[attr-defined]
        sink = _both
    with relaying(sink):
        yield


def after_mesh(workspace, step: str) -> str:
    """The name relayed() is given for what is done with a finished mesh (writing its files, its downloads): its own
    for each attempt's workspace (generation_N/attempt_N), so a later attempt's lines are never taken for repeats."""
    from pathlib import Path

    return f"{step}/" + "_".join(Path(str(workspace)).parts[-2:])


def stage_op_prefix(workspace, n: int) -> str:
    """The identity a mesh run's stage reports share: the attempt's workspace (generation_N/
    attempt_N) and which mesh run of it this is - so a later attempt's stages are never taken
    for repeats of an earlier one's."""
    from pathlib import Path

    parts = Path(str(workspace)).parts[-2:]
    return "mesh_stage:" + "/".join(parts) + f":{int(n)}"


__all__ = ["StageSink", "Timeline", "after_mesh", "beat", "publishing_sink", "relayed", "relaying", "report", "settle", "sink", "stage_op_prefix"]
