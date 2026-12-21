# Responsibility: THE WORDS OF A MESH ASK, read by code: whether a size typed with a pick is for the whole mesh all the same,
#   the one plain size a short message holds, and the words that name holes, bolt holes and flanges.
# Boundaries: pure over text; it binds nothing to the part and asks no model.
# Collaborates with: engines/mesh_requirements.py and cad/bolt_places.py (which re-export it), agents/intake/brief_rows.py
#   (a brief row placed on the pick, or on the part's own holes and flanges).
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

#: words that say a size typed with a pick is for the whole mesh all the same
_WHOLE = re.compile(r"\b(?:global(?:ly)?|whole|overall|everywhere|entire|all\s+over|everything|rest\s+of|"
                    r"elsewhere|every\s*where\s+else|everything\s+else|the\s+rest)\b", re.I)

#: VER-10: words that say ONLY THERE ("nowhere else", "just that", "only here") - they beat a whole-mesh word, so
#: "finer on this hole, NO where else, just that whole" (the owner's own words, "whole" for "hole") stays on the
#: picked faces and never spreads over the whole mesh
_ONLY_THERE = re.compile(r"\b(?:no\s*where\s+else|not?\s+(?:any\s*where|elsewhere)|nothing\s+else|only|just\s+"
                         r"(?:that|this|there|here|these|those|the\s+marked)|specifically)\b", re.I)

# NOTE-31: a whole-mesh word that only counts the user's own pick ("everything I've selected here", "all the faces I
# picked", "all of these", "the whole selection") is THE PICK, never the whole mesh. dev, 11 Dec: "on everything ive
# sslected here, mesh at 0.5mm" sent with 5 faces picked was read as the whole mesh for its "everything", the faces
# were never tied to it, and the part came out at 0.5 mm everywhere (606,418 elements for a 5 mm ask). No number may
# stand between the two words: "the whole part at 5 mm and these at 1 mm" is two asks, and stays so.
_PICK_WORD = (r"(?:s+e?l+e?ct\w*|pick(?:ed|s)?|click(?:ed)?|chosen?|highlight(?:ed)?|marked|tagged|these|those|"
              r"selection)")
_ALL_OF_THE_PICK = re.compile(
    r"\b(?:every\s*thing|all|each|every|whole|entire)\b[^.;,\n\d]{0,40}?\b" + _PICK_WORD + r"\b"
    r"|\b(?:every\s*thing|all)\s+(?:(?:in|around|on)\s+)?here\b", re.I)


def says_whole_mesh(quote) -> bool:
    """Words that keep a size typed with a pick for the whole mesh all the same ("2 mm overall") - never when they
    also say only there (VER-10), and never when the whole-mesh word only counts the pick itself
    ("everything I've selected here", NOTE-31)."""
    words = str(quote or "")
    return bool(_WHOLE.search(words)) and not _ONLY_THERE.search(words) and not _ALL_OF_THE_PICK.search(words)


_ONE_MM = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*mm\b", re.I)


def plain_size_mm(text: str) -> float | None:
    """The one size in millimetres a short message holds and nothing else numeric ("mesh at 0.5mm", "1 mm on these
    too"); None for a range, two sizes, a count or no size."""
    text = str(text or "")
    sizes = _ONE_MM.findall(text)
    if len(sizes) != 1 or len(re.findall(r"\d+(?:[.,]\d+)?", text)) != 1:
        return None
    try:
        v = float(sizes[0].replace(",", "."))
    except ValueError:
        return None
    return v if v > 0 else None


#: words that name holes, the holes a bolt uses, and flanges
HOLE_WORDS = re.compile(r"\b(?:holes?|bores?|bolt ?holes?|through ?holes?)\b", re.I)
BOLT_WORDS = re.compile(r"\b(?:bolt|bolting|mounting|fixing|fastener|fastening|screw|attachment|clearance)[\s-]*"
                        r"holes?\b|\bbolt[\s-]*(?:circle|pattern|ring)s?\b|\bholes?\s+(?:for|of)\s+the\s+bolts?\b",
                        re.I)
FLANGE_WORDS = re.compile(r"\bflanges?\b", re.I)


def holes_words(rows: Sequence[Mapping]) -> str:
    """The hole areas bound, as the reply names them: "the two 4.5 mm holes and the five 11 mm holes". Pure."""
    said = []
    for r in rows:
        n = int(r.get("count") or 1)
        name = str(r.get("name") or "")
        size = name.split(",", 1)[1].strip().replace(" across", "") if "," in name else ""
        word = {1: "", 2: "two ", 3: "three ", 4: "four ", 5: "five ", 6: "six ", 7: "seven ", 8: "eight "}.get(n, f"{n} ")
        noun = "hole" if n == 1 else "holes"
        said.append(f"the {word}{size + ' ' if size else ''}{noun}".replace("  ", " "))
    if len(said) < 2:
        return "".join(said)
    return ", ".join(said[:-1]) + f" and {said[-1]}"


__all__ = ["BOLT_WORDS", "FLANGE_WORDS", "HOLE_WORDS", "holes_words", "plain_size_mm", "says_whole_mesh"]
