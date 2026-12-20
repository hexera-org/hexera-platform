# Responsibility: Tell whether an FEA note asks a place named by its shape ("the trailing edges", "the roots") to be finer, so the parts reading never makes that whole part finer.
# Boundaries: pure, no I/O. Read only by the stage's rules sizing of the kept routes (shell, shell + solid: engines/fea_part_sizes, application/part_matches through it); a part Opus owns is read by Opus alone. Goes when those routes move onto Opus.
"""NOTE-30: A PLACE NAMED BY SHAPE NEVER MAKES THE WHOLE PART FINER.

"Fine elements at the leading and trailing edges and the blade roots" names places no face list holds. The parts
reader ties such words to whole parts; a whole part made finer for them made a 3-blade part 14 M elements. So a
"finer" entry whose words name one of these places is not applied to its parts (engines/fea_part_sizes._placed_entry).
(The rules solid route that found these places by geometry was removed with its ladder on 20 Dec: solids are Opus's.)
"""
from __future__ import annotations

import re

RULE = "NOTE-30"

#: a place -> its words
PLACES: dict[str, re.Pattern] = {
    "thin_edges": re.compile(r"\b(?:leading|trailing|knife|cutting)[\s-]+edges?\b", re.I),
    "roots": re.compile(r"\b(?:roots?|necks?|transitions?|blends?\s+into)\b", re.I),
}
#: words that ask for smaller elements there (a place named for any other reason is not an ask)
_FINER = re.compile(r"\b(?:fine|finer|finest|refine[ds]?|refinement|dense|denser|small(?:er)?|more\s+elements|"
                    r"resolve[ds]?|tight(?:er)?)\b", re.I)
_SENTENCE = re.compile(r"[^.;!?\n]+")


def places_in(text: str) -> list[str]:
    """The places a note asks to be finer, by shape, in the order PLACES lists them ([] with none). Pure."""
    found: list[str] = []
    for part in _SENTENCE.findall(str(text or "")):
        if not _FINER.search(part):
            continue
        for key, words in PLACES.items():
            if words.search(part) and key not in found:
                found.append(key)
    return [k for k in PLACES if k in found]


__all__ = ["PLACES", "RULE", "places_in"]
