# Responsibility: THE SURFACE FILE'S ONE LINE (SURF-6, SURF-20), as the stage and the result say it: a surface meshed
#   as a shell (line), and a file that is both sides of a sheet meshed at its mid-surface (skins_line), with the
#   thickness words they use. Text moved unchanged out of engines/surface_run.py, which imports it back.
# Boundaries: pure over plain data: no store, no file, no model. The thickness words are contracts/shell_thickness's.
# Collaborates with: engines/surface_run.py (the run's words), application/surface_check.py (the stage's fold),
#   rust/surface-lines-rs (the port).
from __future__ import annotations

SURFACE_LINE = "This file is a surface, not a solid. It is meshed as a shell"


def _mm(v: float) -> str:
    from meshpipeline.contracts.shell_thickness import words

    return words(v)


def line(thickness_mm: float | None) -> str:
    """SURF-6: THE ONE LINE the user reads, on the stage and on the result."""
    return f"{SURFACE_LINE}, {_mm(thickness_mm)} thick." if thickness_mm else f"{SURFACE_LINE}."


ROUTE_SOLID, ROUTE_MIDS = "sewn into a solid", "mid-faces of the pairs"

#: a user's thickness this close to the measured one is the same thickness (SURF-20a keeps the measured walls);
#: farther, the user's is used on the mid-faces (SURF-20b) and both are told
SAME_THICKNESS = 0.05

#: the measured thickness is said as one number when the pairs agree within this share, else as a range
THICKNESS_VARIES = 0.05


def _thick_words(two: dict) -> str:
    t, lo, hi = (float(two.get(k) or 0.0) for k in ("thickness_mm", "thickness_lo_mm", "thickness_hi_mm"))
    if hi > lo * (1.0 + THICKNESS_VARIES):
        return f"{_mm(lo)} to {_mm(hi)}"
    return _mm(t)


def skins_line(surface: dict) -> str:
    """SURF-20's ONE LINE: "This file is both sides of a 3 mm sheet, so its mid-surface is meshed as a shell,
    3 mm thick." """
    two = surface.get("two_skins") or {}
    apart = _thick_words(two)
    user = two.get("user_mm")
    if user and abs(float(user) - float(two.get("thickness_mm") or 0.0)) > SAME_THICKNESS * float(user):
        return (f"This file is both sides of a {apart} sheet, so its mid-surface is meshed as a shell, at the "
                f"{_mm(float(user))} you gave.")
    lo, hi = float(two.get("thickness_lo_mm") or 0.0), float(two.get("thickness_hi_mm") or 0.0)
    thick = ("each region at its own measured thickness" if two.get("route") == ROUTE_SOLID and
             hi > lo * (1.0 + THICKNESS_VARIES) else f"{_mm(float(surface.get('thickness_mm') or two['thickness_mm']))} thick")
    return f"This file is both sides of a {apart} sheet, so its mid-surface is meshed as a shell, {thick}."


__all__ = ["ROUTE_MIDS", "ROUTE_SOLID", "SAME_THICKNESS", "SURFACE_LINE", "THICKNESS_VARIES", "line", "skins_line"]
