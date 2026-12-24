# Responsibility: WHEN AN ATTEMPT IS SAID TO HAVE BEGUN: a run whose engineer first has to have the part read says so once it is
#   read, so the page names the step it is really at: no mesh is being designed while the part is still being read.
# Owns: the opening of the attempt going on - what is said as it begins - held back until the engineer is ready, and said once;
#   and who says what goes on until then.
# Boundaries: it says nothing itself (agents/builder/agent.py gives the opening) and never holds back anything but that; whoever
#   holds it opens it at the end in any case, so no attempt goes by unsaid.
# Collaborates with: agents/builder/agent.py (holds), engines/fea_engineer.drive_with (opens it once the part is read).
from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

#: [(the opening, who speaks before it)] while it waits, [] once it is said
_HELD: ContextVar[list[tuple[Callable[[], Awaitable[None]], Any]] | None] = ContextVar("attempt_opening", default=None)


@contextmanager
def held(opening: Callable[[], Awaitable[None]], before: Any) -> Iterator[None]:
    """What is done inside comes before the attempt: `opening` waits for `open_now`, and until then `before` is the publisher
    of what goes on."""
    token = _HELD.set([(opening, before)])
    try:
        yield
    finally:
        _HELD.reset(token)


def speaker(publish: Any) -> Any:
    """Who says what goes on now: the one given for the time before the attempt, else the attempt's own `publish`."""
    waiting = _HELD.get()
    return waiting[0][1] if waiting else publish


def waits() -> bool:
    """Whether the attempt going on is not said to have begun yet."""
    return bool(_HELD.get())


async def open_now() -> None:
    """The attempt begins: its opening is said, once."""
    waiting = _HELD.get()
    if waiting:
        opening, _before = waiting.pop()
        await opening()


__all__ = ["held", "open_now", "speaker", "waits"]
