# Responsibility: THE PLAIN-DATA INPUTS OF THE INTAKE'S MEASURED RECOMMENDATION: the first-pick facts the part check
#   already holds, the engines that can take the file for the case, the upload's own format and the engines that read
#   it themselves.
# Boundaries: pure over plain data and the engine catalogue; it reads no store and measures nothing.
# Collaborates with: agents/intake/measured_choice.py (which re-exports it), agents/intake/validation.py (the
#   admission preview), contracts/intake_formats.py (the format keys), engines/fitness.py (an engine's own formats).
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence


def facts_from_check(facts: Mapping | None) -> dict:
    """CHAT-N7 (dev, 12 Dec, the yacht as external CFD): THE FIRST-PICK FACTS THE PART CHECK ALREADY HOLDS, for a
    ranking whose kept traits lack them (none kept, or a measurement that read nothing). The check counts a CAD file's
    faces in no solid (LOOSE-2, geometry_check._note_loose_faces; edge_health's loose_faces) and a triangle file's open
    and branching edges (edge_health, VIEW-1): any of them means the file is not one closed solid -> {"closed": False}.
    Only that: a clean count claims nothing (it is not the census's welded "closed"), so a clean part ranks as before.
    {} with nothing to say. Pure."""
    f = facts if isinstance(facts, Mapping) else {}
    loose = f.get("loose_faces") if isinstance(f.get("loose_faces"), Mapping) else {}
    health = f.get("edge_health") if isinstance(f.get("edge_health"), Mapping) else {}

    def _n(v) -> int:
        try:
            return int(v or 0)
        except (TypeError, ValueError):
            return 0

    if _n(loose.get("loose")) > 0 or _n(health.get("loose_faces")) > 0:
        return {"closed": False}
    if f.get("read_as") == "mesh" and (_n(health.get("open")) > 0 or _n(health.get("branching")) > 0):
        return {"closed": False}
    return {}


def able_engines(engines: Iterable[str], purpose: str, input_kind: str, form: str,
                 dimensionality: str = "") -> list[str]:
    """The engines that can take this file for this confirmed case (the capability filter, read
    through the intake's own admission preview), at the case's dimensionality: a 2D case never ranks
    a 3D-only engine (clean-out, 20 Dec). Unset is 3D, as before."""
    from meshpipeline.agents.intake.validation import preview_admission
    dim = "2D" if str(dimensionality or "").strip().upper() == "2D" else "3D"
    return [e for e in engines
            if preview_admission(e, purpose, input_kind, dimensionality=dim,
                                 geometry_form=form or None).get("verdict") != "impossible"]


def source_format_of(*names) -> str:
    """The format key of the upload (contracts.intake_formats) from the first of `names` - a path,
    a file name or a suffix - that names one; '' when none does."""
    from pathlib import PurePath

    from meshpipeline.contracts.intake_formats import format_for_suffix

    for name in names:
        text = str(name or "").strip()
        if not text:
            continue
        suffix = text.lower() if text.startswith(".") and "/" not in text else PurePath(text).suffix.lower()
        fmt = format_for_suffix(suffix)
        if fmt is not None:
            return fmt.key
    return ""


def own_format_engines(engines: Iterable[str], source_format: str) -> list[str]:
    """Of `engines`, those that read the upload's own format themselves (fitness.reads_own_format),
    in the order given."""
    from meshpipeline.engines.fitness import reads_own_format
    return [e for e in engines if reads_own_format(e, source_format)]


def source_format_of_names(names: Sequence) -> str:
    """source_format_of over a list of names (a plain-data adapter: the list as its positional arguments)."""
    return source_format_of(*names)


__all__ = ["able_engines", "facts_from_check", "own_format_engines", "source_format_of", "source_format_of_names"]
