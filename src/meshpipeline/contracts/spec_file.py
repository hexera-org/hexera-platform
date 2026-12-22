# Responsibility: WHAT THE SOLVER FILE REALLY CARRIES (NOTE-spec11): the deck pieces a spec asks for (bolts, supports,
#   loads, the analysis, the materials), whether the delivered file carries each, and the plain reason when it does not.
# Boundaries: pure over plain data.
# Collaborates with: contracts/spec_card.py (which re-exports it: the card's rows say it), contracts/spec_fields.py (the
#   spec's paths and treatments), engines/model_route.py and model_deck.py (what the deck writer writes: DECK_WRITTEN).
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from meshpipeline.contracts.spec_fields import TREATMENTS, _path

# #
# WHAT THE SOLVER FILE REALLY CARRIES (NOTE-spec11): a piece of the model that lives only in the deck (the bolts, the
# supports, the loads, the analysis, the materials) is "applied" only when the deck writer writes it into the file the
# user downloads. Until then its row says plainly that it is not in the file, and no sentence says the file joins the
# bodies. One set below is the truth for the card, the reader and the result alike.
# #

#: the pieces the model route's deck writer (engines/model_route, model_deck) writes into the delivered file today -
#: for a model it builds (builds_model): forces and contact are not written yet
DECK_WRITTEN: frozenset[str] = frozenset({"bolts", "supports", "gravity", "analysis", "materials"})


#: why a written piece is not in this model's file: the model route builds only a model with bolts, supports, loads or
#: a hex body (builds_model); a plain shell or solid run delivers the mesh
NOT_BUILT_WHY = ("not in the solver file: the analysis model is written when your model has bolts, supports or a "
                 "load - the file holds the mesh only")
#: why a piece is not in the file yet, in plain words (the card's "Not possible yet" reason)
NOT_IN_FILE = {
    "bolts": "not in the solver file yet - it holds the mesh only, so these parts are not joined in it",
    "contact": "not in the solver file yet - it holds the mesh only, so these parts are not joined in it",
    "supports": "not in the solver file yet - it holds the mesh only; add the supports before you solve",
    "gravity": "not in the solver file yet - it holds the mesh only; add the load before you solve",
    "forces": "not in the solver file yet - it holds the mesh only; add the load before you solve",
    "loads": "not in the solver file yet - it holds the mesh only; add the load before you solve",
    "analysis": "not in the solver file yet - it holds the mesh only; add the solution cards before you solve",
    "materials": "not in the solver file yet - each part names a material number for you to fill in",
}


def builds_model(spec: Mapping | None) -> bool:
    """Whether the run builds the analysis model (engines/model_route.wanted): a connection, a support, a load or a hex
    body asked - only then are the deck's pieces written."""
    if not isinstance(spec, Mapping):
        return False
    return bool(spec.get("connections") or spec.get("constraints") or spec.get("loads")
                or "solid_hex" in treatments(spec).values())


def in_file(piece: str | None, spec: Mapping | None = None) -> bool:
    """Whether the delivered solver file carries this deck piece (NOTE-spec11): one the writer writes, in a model the
    run builds (`spec` given; without it, only whether the writer writes it). None (not a deck piece) is True."""
    if piece is None:
        return True
    return piece in DECK_WRITTEN and (spec is None or builds_model(spec))


def pieces_of(path: str, value: Any = None) -> list[str]:
    """The deck pieces one setting asks for ("connections" with a bolt -> bolts; "loads" with gravity -> gravity;
    "options.modes" -> analysis; "bodies.<id>.material" -> materials). A bonded join is a mesh tie, not a deck piece."""
    p = _path(path)
    if not p:
        return []
    rows = value if isinstance(value, list) else [value] if isinstance(value, Mapping) else []
    if p[0] == "connections":
        kinds = {str(r.get("kind")) for r in rows if isinstance(r, Mapping)} if len(p) == 1 else {"bolt"}
        return [x for k, x in (("bolt", "bolts"), ("contact", "contact")) if k in kinds]
    if p[0] == "constraints":
        return ["supports"] if (rows or len(p) > 1) else []
    if p[0] == "loads":
        kinds = {str(r.get("kind")) for r in rows if isinstance(r, Mapping)}
        return sorted({"gravity" if k == "grav" else "forces" if k == "force" else "loads" for k in kinds}) or (
            ["loads"] if len(p) > 1 else [])
    if p[0] == "analysis":
        return ["analysis"] if value else []
    if p[0] == "options" and len(p) == 2 and p[1] in ("modes", "freq_max_hz"):
        return ["analysis"]
    if p[0] == "bodies" and len(p) == 3 and p[2] == "material" and value not in (None, ""):
        return ["materials"]
    return []


def asked_of_file(path: str, value: Any, spec: Mapping | None) -> list[str]:
    """pieces_of, read against the model (NOTE-spec11b, 11 Dec): naming the analysis alone ("mesh this for stress") in
    a model the run does not build asks for a mesh made for that analysis, not for solver cards - so it asks nothing
    of the file and its row is applied. Only while the writer does write the analysis for a model it builds: when it
    writes none, NOTE-spec11's plain reason stands. Modes, loads, supports and bolts still ask for the file."""
    if _path(path) == ["analysis"] and "analysis" in DECK_WRITTEN and not builds_model(spec):
        return []
    return pieces_of(path, value)


def not_in_file(pieces: Iterable[str], spec: Mapping | None = None) -> str:
    """The plain reason a row is not in the file yet ("" when every piece is written)."""
    missing = [x for x in pieces if not in_file(x, spec)]
    if not missing:
        return ""
    return NOT_IN_FILE[missing[0]] if missing[0] not in DECK_WRITTEN else NOT_BUILT_WHY


def treatments(spec: Mapping | None) -> dict[str, str]:
    """Body id -> the treatment said for it (bodies with none said are left out: the route's own)."""
    return {str(k): str(v["treatment"]) for k, v in ((spec or {}).get("bodies") or {}).items()
            if isinstance(v, Mapping) and v.get("treatment") in TREATMENTS}


__all__ = ["DECK_WRITTEN", "NOT_BUILT_WHY", "NOT_IN_FILE", "asked_of_file", "builds_model", "in_file", "not_in_file",
           "pieces_of", "treatments"]
