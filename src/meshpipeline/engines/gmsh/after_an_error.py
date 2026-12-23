# Responsibility: GMSH GOES ON MESHING AFTER A CALL THAT FAILED. gmsh takes a lock for the length of model.mesh.generate, and an error
#   thrown out of the fill of a space leaves it on: every later call then returned at once with nothing meshed and nothing raised,
#   only "I'm busy! Ask me that later..." in gmsh's log (4.15.2; an error on a surface leaves none). gmsh.clear() does not let it
#   go. So gmsh ends the call itself at an error and lets go, and the error is raised here in its own words, the first one first.
# Owns: that one call (generate), and the same for every call a script makes (for_scripts).
# Boundaries: it meshes nothing again and changes nothing of the model; what is done after an error is the caller's.
# Collaborates with: sandbox/picture_child.py (copied into a script's lib folder: only gmsh and python here), engines/fea_mend.py.
from __future__ import annotations

from collections.abc import Callable
from typing import Any

#: of the errors of one call, how many are told
MOST_ERRORS = 5


def generate(gmsh: Any, dim: int = 3, *, real: Callable[[int], None] | None = None, log_on: bool = False) -> None:
    """gmsh.model.mesh.generate(dim) (`real`, where that name is this one), the lock let go of at an error. `log_on`: gmsh's log is
    being kept by whoever calls, and goes on."""
    option, raises = gmsh.option, gmsh.option.getNumber("General.AbortOnError") >= 2            # (a script may ask for no error)
    held = {k: option.getNumber(k) for k in ("General.AbortOnError", "General.Verbosity")}
    if not log_on:
        gmsh.logger.start()
    before = len(gmsh.logger.get())
    if raises:
        option.setNumber("General.AbortOnError", 1)
    option.setNumber("General.Verbosity", max(held["General.Verbosity"], 4))                 # (what is looked for is in the log)
    try:
        (real or gmsh.model.mesh.generate)(dim)
    finally:
        for k, v in held.items():
            option.setNumber(k, v)
        log, last = [str(line) for line in gmsh.logger.get()[before:]], str(gmsh.logger.getLastError())
        if not log_on:
            gmsh.logger.stop()
    busy = next((line for line in log if "I'm busy" in line), None)
    if busy:
        raise Exception(f"{busy.removeprefix('Info: ')} Nothing was meshed: gmsh still holds the lock of a call that failed")
    errors = list(dict.fromkeys(line.removeprefix("Error: ").strip() for line in log if line.startswith("Error"))) or [last] * bool(last)
    if raises and errors:
        raise Exception("\n".join(errors[:MOST_ERRORS] + ([f"and {len(errors) - MOST_ERRORS} more"] if len(errors) > MOST_ERRORS else [])))


def for_scripts(gmsh: Any) -> None:
    """Every gmsh.model.mesh.generate from here on is generate()'s; a log the script keeps itself is its own."""
    real, start, stop, own = gmsh.model.mesh.generate, gmsh.logger.start, gmsh.logger.stop, [False]

    def kept(on: bool, do: Callable[[], None]) -> Any:
        def call() -> None:
            do()
            own[0] = on
        return staticmethod(call)
    gmsh.model.mesh.generate = staticmethod(lambda dim=3: generate(gmsh, dim, real=real, log_on=own[0]))
    gmsh.logger.start, gmsh.logger.stop = kept(True, start), kept(False, stop)
