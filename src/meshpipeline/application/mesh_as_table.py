# Responsibility: WHETHER THE USER'S WORDS ASK FOR A SHELL OR A SOLID MESH (SHSTAGE-1, NOTE-spec7): the fixed word
#   table - shell words alone set Shell, solid words alone set Solid, a shell asked with some of the part kept solid is
#   Shell, and both kinds otherwise (or a word taken back) are left to the paraphrase reading.
# Boundaries: pure. It reads words and returns a reading; it stores nothing and asks no model.
# Collaborates with: application/purpose_map.py (which re-exports it), application/mesh_as.py (the model for what
#   the table cannot read alone),
#   agents/intake/spec_rules.py (a body's shell or solid in the spec), contracts/element_words.py (the hex words).
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from meshpipeline.contracts.element_words import HEX_WORDS


def _rx(*parts: str) -> re.Pattern:
    return re.compile("|".join(parts), re.IGNORECASE)


def _hits(rx: re.Pattern, text: str) -> list[str]:
    return [m.group(0).strip().lower() for m in rx.finditer(text)]


#: SHSTAGE-1: HOW THE PART IS MESHED, when the user's words say it ("Mesh as" on the FEA stage). A shell
#: is the part's mid-surface meshed with plate elements; a solid is the part's volume meshed with
#: tetrahedra. Said words set the choice with no follow-up question; "" when the words do not say.
MESH_SHELL, MESH_SOLID = "shell", "solid"
#: MIXED-4: shell where thin, solid where thick - never read from words, offered or recommended (a shell is meshed only
#: when the user's words ask for one); kept for confirmations stored before it left the stage
MESH_MIXED = "mixed"
MESH_AS_SAID = (MESH_SHELL, MESH_SOLID)
#: Words for a shell model (an FEA engineer's: "2D elements", Femap's CQUAD4, a plate model).
#: Only words that ASK for elements or a mesh type count: "a thin plate part" or "a thin sheet metal bracket" describe
#: the part and say nothing about how to mesh it.
_SHELL_WORDS = _rx(
    r"\bshells?\b(?![- ]and[- ]tube)(?! side)", r"\bshelled\b", r"\b2-?d\b(?! (drawing|sketch|plane|axisym|section|profile))",
    r"\bmid[- ]?surfaces?\b", r"\bmid[- ]?planes?\b", r"\bplate[- ](model|elements?|mesh)\b", r"\bfemap shell",
    r"\bcquad4?\b", r"\bctria3?\b", r"\bpshell\b", r"\bshell ?(181|63|281|93|208|209)\b", r"\bs4r?\b",
    # Abaqus's 3-node shell, said as an element ("S3 elements", "S3/S4R"), never alone (an S3 bucket)
    r"\bs3r?\b(?=\s*(elements?\b|/\s*s4|,\s*s4|\s+(and|or)\s+s4))",
    # plates as the elements: "mesh it as plates", "model the deck with plates" - never "a bracket of two plates"
    r"\b(mesh\w*|model\w*|ideali[sz]\w*|represent\w*|treat\w*)\b(\s+[\w-]+){0,3}?\s+(as|with|using|by|into)\s+"
    r"(\w+\s+)?plates\b",
    r"\bsheet[- ]metal shell", r"\bthin[- ]shell")
#: Words for a solid model: tetrahedra or hexahedra through the volume. CHAT-N2: the hexahedral element's words are the
#: one shared set (contracts/element_words: "brick mesh" and "bricks" read as "hex mesh" does - an FEA solid model).
_SOLID_WORDS = _rx(
    r"\bsolid\b(?! (mechanics|part\b))(?!works)", r"\bsolid (mesh|model|elements?)\b",
    r"\b3-?d (mesh|elements?|tets?|tetra\w*|hex\w*|bricks?|solid)\b", r"\btets?\b", r"\btetra(s|hedral?|hedra|hedrons?)?\b",
    HEX_WORDS, r"\bc3d\d+\w*\b", r"\bctetra\b", r"\bsolid ?18[57]\b")
#: A word that takes the next one back ("no tets", "not a solid mesh"): the words are then left to
#: the paraphrase reading, never read as the word they deny.
_NEGATED = _rx(r"\b(no|not|without|never|don'?t|do not|instead of|rather than|avoid)\b(\s+\w+){0,3}?\s+"
               r"(shells?|2-?d|mid-?surfaces?|plates?|solids?|3-?d|tets?|tetra\w*|" + HEX_WORDS + r")\b")


@dataclass(frozen=True)
class MeshAsReading:
    """What the words say about meshing the part as a shell or a solid. `value` is "shell", "solid"
    or "" (nothing said); `by` is "table" (the fixed word table), "model" (a paraphrase the model
    read, checked against the allowed values) or ""; `unsure` marks words the table could not read
    alone (both kinds, or a word taken back) - the only words handed to the model."""

    value: str = ""
    by: str = ""
    why: str = ""
    unsure: bool = False


#: NOTE-spec7: A SHELL ASKED WITH SOME OF THE PART KEPT SOLID IS A SHELL. The house rule (22 Nov): a shell is
#: asked, what can be shelled is shell and the thick regions (or the bodies the words name) stay solid in the same
#: mesh. "Shell every panel, keep thick regions solid" named both kinds, so the table left it to the model, whose
#: prompt answered "none" for both - and the customer got a 4.5 M-element solid with no word (9 Dec, satellite).
#: A solid word is such a qualifier when its clause keeps something solid (keep, stay, remain, leave), says where
#: (thick, the rest, except, what cannot be a shell), or binds it to a named body ("a hexa bottom plate", "CHEXA for
#: the fittings") with no shell word in the same clause.
_CLAUSES = re.compile(r"[.;,:\n()]|\s-\s|\b(?:and|but|while|with|whereas|then)\b", re.I)
_KEEP_SOLID = _rx(
    r"\b(keep|keeps|kept|keeping|leave|leaves|left|leaving|stay|stays|stayed|staying|remain|remains|remaining|"
    r"retain|retains|retained|retaining)\b",
    r"\b(thick|thicker|thickest|chunky|bulky|massive|stocky)\b",
    r"\b(the rest|everything else|all (the )?others?|all other|otherwise|elsewhere|anything else)\b",
    r"\b(except|apart from|other than|excluding|save for)\b",
    r"\b(can'?t|cannot|can not|could ?n[o']t|unable|impossible|not possible|too)\b")
#: bodies or regions a solid word may be bound to (never the whole part: "solid mesh of the part" is the part)
_BODY_NOUNS = _rx(
    r"\b(plates?|base|baseplate|bottom|top|lid|blocks?|brackets?|bolts?|screws?|fasteners?|nuts?|washers?|inserts?|"
    r"bosses|boss|lugs?|hubs?|shafts?|pins?|frames?|fittings?|flanges?|ribs?|cores?|castings?|mounts?|housings?|"
    r"regions?|areas?|sections?|features?|corners?|joints?|welds?|beams?|struts?|posts?|columns?|rails?|spacers?|"
    r"standoffs?|brackets?|interfaces?|clamps?)\b")
#: "what cannot be a shell" says where a shell stops, it takes no shell back
_CANNOT_BE_SHELL = re.compile(r"\b(can'?t|cannot|can not|could ?n[o']t|won'?t|will not)\s+(be\s+)?(made\s+)?(into\s+)?"
                              r"(an?\s+)?(shell\w*|mid-?surface\w*|plates?)\b", re.I)


def _kept_solid_clause(clause: str) -> bool:
    """Whether a clause's solid words keep something solid inside a shell ask (NOTE-spec7), never the whole part."""
    if _KEEP_SOLID.search(clause):
        return True
    return bool(_BODY_NOUNS.search(clause)) and not _SHELL_WORDS.search(clause)


def solid_is_kept(text: str) -> bool:
    """NOTE-spec7: every solid word in the words sits in a clause that keeps part of the model solid inside a shell
    ask ("keep thick regions solid", "the bottom plate as hex", "solid where thick") - the words ask for a shell."""
    said = " ".join(str(text or "").split())
    clauses = [c for c in _CLAUSES.split(said) if c and c.strip()]
    hit = [c for c in clauses if _SOLID_WORDS.search(c)]
    return bool(hit) and all(_kept_solid_clause(c) for c in hit) \
        and any(_SHELL_WORDS.search(c) and not _SOLID_WORDS.search(c) for c in clauses)


def mesh_as_of(text: str) -> MeshAsReading:
    """SHSTAGE-1: THE FIXED WORD TABLE. Shell words alone set Shell, solid words alone set Solid; a shell asked with
    some of the part kept solid is Shell (NOTE-spec7); both kinds otherwise, or a word taken back ("no tets"), leave
    it to the paraphrase reading (`unsure`)."""
    said = " ".join(str(text or "").split())
    if not said:
        return MeshAsReading()
    shell, solid = _hits(_SHELL_WORDS, said), _hits(_SOLID_WORDS, said)
    if _NEGATED.search(_CANNOT_BE_SHELL.sub(" ", said)):
        return MeshAsReading(why="taken back: " + ", ".join(_hits(_NEGATED, said)), unsure=True)
    if shell and not solid:
        return MeshAsReading(value=MESH_SHELL, by="table", why="shell words: " + ", ".join(shell))
    if solid and not shell:
        return MeshAsReading(value=MESH_SOLID, by="table", why="solid words: " + ", ".join(solid))
    if shell and solid and solid_is_kept(said):
        return MeshAsReading(value=MESH_SHELL, by="table",
                             why="a shell, with some kept solid: " + ", ".join(shell + solid))
    if shell and solid:
        return MeshAsReading(why="both: " + ", ".join(shell + solid), unsure=True)
    return MeshAsReading(why="no mesh-as words")


def mesh_as_answer(value) -> str:
    """A model's or a form's answer, checked against the allowed values: "shell", "solid", or ""."""
    v = str(value or "").strip().lower().strip(".\"' ")
    return v if v in MESH_AS_SAID else ""


def mesh_as_of_data(text: str) -> dict:
    """`mesh_as_of` as its fields."""
    return asdict(mesh_as_of(text))


__all__ = ["MESH_AS_SAID", "MESH_MIXED", "MESH_SHELL", "MESH_SOLID", "MeshAsReading", "mesh_as_answer", "mesh_as_of",
           "mesh_as_of_data", "solid_is_kept"]
