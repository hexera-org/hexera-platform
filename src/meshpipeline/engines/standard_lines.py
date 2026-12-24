# Responsibility: THE TEAM'S MESHING STANDARD AS ITS LINES (docs/RULES.md STD-1, STD-5, STD-6): the standard's section
#   from one answer of the model, checked by the reader's rules (`checked`), the lines said before meshing (`lines`), and
#   the settings page's confirmation of what was understood (`understood`).
# Owns: nothing new. Moved here unchanged from engines/meshing_standard.py, which imports it back.
# Boundaries: pure over plain data - no model, no store; the reader's rules are engines/mesh_requirements' (MR).
# Collaborates with: engines/mesh_requirements and engines/notes_rules (the reader's checks and words),
#   engines/notes_question (the standard shown as one note); rust/standard-lines-rs ports it.
from __future__ import annotations

import copy
import inspect
import json
import re
from collections.abc import Mapping

from meshpipeline.engines import mesh_requirements as MR
from meshpipeline.engines.notes_question import _state

#: what is said when the standard could not be read for a run
UNREAD_WORDS = ("Your team's meshing settings were not applied this run: Opus, which reads them, gave no "
                "answer.")

#: a standard's words for one part, or shell or solid: the run's notes are where those are read (an element or cell
#: count is the standard's own default for every run, STD-1)
ELSEWHERE_WORDS = "put sizes for one part, or shell or solid, in a run's notes"


def words_read(text: str) -> str:
    """The words the reader's checks hold the answer to (the standard as the model is shown it)."""
    return MR.notes_text(_state(text))


#: whether the reader's check takes the route (the flow branch's NOTE-10 adds it): asked once, so this module calls
#: the reader the way the reader is written today and the way it is about to be
_ROUTED = "route" in inspect.signature(MR.check).parameters


def _check(arguments: str, text: str, route: str) -> tuple[dict, list[str], list[str]]:
    extra: dict[str, str] = {"route": route} if _ROUTED else {}
    return MR.check(arguments, words_read(text), **extra)


#: the words that name a length unit once for all, for the stated unit the model reads (it gives no quote)
_UNIT_SAID = {"mm": r"\bmm\b|millimet", "cm": r"\bcm\b|centimet", "m": r"\bmetres?\b|\bmeters?\b|\bunits?\s*[:=]?\s*m\b",
              "in": r"\binch|\binches\b|\bunits?\s*[:=]?\s*in\b", "um": r"\bum\b|µm|μm|micron"}
_UNIT_NAME = {"mm": "millimetres", "cm": "centimetres", "m": "metres", "in": "inches", "um": "microns"}


def _stated_unit(arguments: str, text: str) -> str | None:
    """The length unit the standard gives once for all its numbers, when the model read one AND the standard says
    it in words (the model gives no quote for it, so the rules look for the word)."""
    try:
        raw = json.loads(arguments or "")
    except ValueError:
        return None
    unit = str((raw or {}).get("stated_unit") or "none").strip().lower() if isinstance(raw, dict) else "none"
    if unit not in MR.UNITS_MM or not re.search(_UNIT_SAID[unit], str(text or ""), re.I):
        return None
    return unit


def _elsewhere(arguments: str, text: str) -> list[str]:
    """The standard's words for one part, an element count, or shell or solid (the reader's "elsewhere"): a run's
    notes are where those are read, so the standard tells them back as not applied rather than drop them."""
    try:
        raw = json.loads(arguments or "")
    except ValueError:
        return []
    said = words_read(text)
    norm, squashed = MR._norm(said), MR._squash(said)
    out: list[str] = []
    other = raw.get("other") if isinstance(raw, dict) else None
    for e in other if isinstance(other, list) else []:
        if not isinstance(e, dict) or str(e.get("kind")) != "elsewhere":
            continue
        quote = " ".join(str(e.get("quote") or "").split())[:400]
        if quote and MR._quoted(quote, norm, squashed) and quote not in out:
            out.append(quote)
    return out[:20]


#: the solver files every FEA run delivers (engines/fea_writers.SOLVERS and the shell's): a standard that names one
#: is told it is delivered, never "not applied" (the user picks the file at download)
_SOLVERS = (("Nastran", r"\bnastran\b|\bbdf\b", ".bdf"), ("Abaqus", r"\babaqus\b", ".inp"),
            ("CalculiX", r"\bcalculix\b|\bccx\b", ".inp"), ("Ansys", r"\bansys\b|\bmapdl\b|\bcdb\b", ".cdb"))
#: words that make a line about a solver a CHECK of that solver's, not the file it reads ("Nastran's own limits")
_NOT_A_FILE = re.compile(r"check|limit|quality|criteri|warp|aspect|jacobian|angle|skew|taper", re.I)
FLOW = "flow"


def _solver_files(quote: str) -> list[tuple[str, str]]:
    """[(solver, file extension)] a short line names as the files it wants ("Nastran BDF output"), else []."""
    q = str(quote or "")
    if len(q.split()) > 6 or _NOT_A_FILE.search(q):
        return []
    return [(name, ext) for name, rx, ext in _SOLVERS if re.search(rx, q, re.I)]


#: the answer's lists whose entries quote one line each (the reader's tool): STD-5 sorts them by kind of mesh
_KEEP_LISTS = ("other", "strictness")


def _for_route(arguments: str, route: str, here: str = "") -> tuple[str, list[str]]:
    """STD-5 BEFORE THE READER'S RULES: the entries of the answer whose own line is tagged for other kinds of mesh than
    this run's ("CFD: base cell 10 mm" on a solid run) are set aside first, so the reader's "the later one wins" never
    lets a flow line replace a structural one of the same field (H02: "FEA: global size 4 mm ... / CFD: base cell 10
    mm" lost the 4 mm on a solid run). Returns (the answer for this route, the quotes set aside). Only a LINE's tag
    sorts (the list's whole tag is merge()'s); no route, no tag, or nothing set aside: the answer itself."""
    if route not in (FLOW, "fea"):
        return arguments, []
    try:
        raw = json.loads(arguments or "")
    except ValueError:
        return arguments, []
    tag = raw.get("applies_to") if isinstance(raw, dict) else None
    lines_ = tag.get("lines") if isinstance(tag, Mapping) else None
    if not lines_:
        return arguments, []

    def line_kinds(quote: str) -> list[str] | None:
        rq = MR._squash(quote)
        for ln in lines_:
            lq = MR._squash(str((ln or {}).get("quote") or "")) if isinstance(ln, Mapping) else ""
            if lq and rq and (lq in rq or rq in lq):
                return list(ln.get("kinds") or ["any"])
        return None

    gone: list[str] = []
    for k, v in list(raw.items()):
        if k in _KEEP_LISTS or k == "applies_to" or not isinstance(v, list):
            continue
        kept = []
        for e in v:
            q = str(e.get("quote") or "") if isinstance(e, Mapping) else ""
            kinds = line_kinds(q) if q else None
            if kinds is not None and not _fits(kinds, route, here):
                if q not in gone:
                    gone.append(q)
                continue
            kept.append(e)
        raw[k] = kept
    return (json.dumps(raw), gone) if gone else (arguments, [])


def checked(arguments: str, text: str, *, route: str = "", key: str = "", source: str = "", here: str = "") -> dict:
    """The standard's section from one answer of the model, checked by the reader's rules: the notes' section shape
    ("used", its requirements, what was dropped and not applied) and the unit it names, its words for elsewhere, and
    the solver files it names that every FEA run delivers."""
    arguments, other_kinds = _for_route(arguments, route, here)
    req, dropped, not_applied = _check(arguments, text, route)
    unit = _stated_unit(arguments, text)
    if unit:
        # "Units: inches" is said as the standard's unit, not again as a thing no setting matches
        not_applied = [q for q in not_applied if not (len(q.split()) <= 5 and re.search(_UNIT_SAID[unit], q, re.I))]
    files: list[list[str]] = []
    if route != FLOW:
        for q in list(not_applied):
            got = _solver_files(q)
            if got:
                files.append([q, *[f"{name} ({ext})" for name, ext in got]])
                not_applied.remove(q)
        # the model files "Nastran BDF output" as no mesh setting (its prompt: the solver the mesh is for): delivered too
        nm = (req or {}).get("not_mesh") or []
        for e in list(nm):
            got = _solver_files(str(e.get("quote") or ""))
            if got:
                files.append([str(e.get("quote")), *[f"{name} ({ext})" for name, ext in got]])
                nm.remove(e)
        if not nm:
            (req or {}).pop("not_mesh", None)
    elsewhere = _elsewhere(arguments, text)
    if route == "fea":
        # STD-1: on the FEA routes only the run's notes are read for a size in one place (cad/part_words): the
        # standard's is told to go there, never said as set and left unapplied. Its element COUNT stays: it is the
        # default count of every run (engines/fea_driver.element_target, PLAN-fea-27 / SHMESH-23)
        for row in [r for r in req.get("rows") or [] if r.get("field") == "local"]:
            _drop_row(req, row)
            if row.get("quote") and row["quote"] not in elsewhere:
                elsewhere.append(str(row["quote"]))
    sec = MR.section("used", requirements=req, dropped=dropped, not_applied=not_applied, key=key, source=source)
    sec["stated_unit"] = unit
    sec["elsewhere"] = elsewhere
    sec["solver_files"] = files
    if other_kinds:
        # STD-5: told with merge()'s line, as the lines written for other kinds of mesh
        sec["other_kinds"] = other_kinds
    return sec


# #
# the standard's design intent, handed to the run's AI steps as guidance (STD-6)
# #

#: how a line of the standard that is no setting is told, in the three places lines are told
GUIDANCE_WORDS = MR.GUIDANCE_WORDS


GUIDANCE_LEAD = MR.GUIDANCE_LEAD


def guidance_split(sec: Mapping | None, route: str, here: str = "") -> tuple[list[dict], list[str]]:
    """STD-6: the standard's lines that are no setting - what the reader filed as no mesh setting of ours ("we care
    about fatigue at the fillets") and as not a mesh setting at all ("this goes into a crash model") - split by STD-5
    into those for this run's kind of mesh ([{"quote", "instead"}], `instead` '' or the reader's hint) and the quotes
    written for other kinds. ([], []) when the standard was not read."""
    s = sec if isinstance(sec, Mapping) else {}
    if s.get("status") != "used":
        return [], []
    req = s.get("requirements") if isinstance(s.get("requirements"), Mapping) else {}
    got: list[dict] = [{"quote": str(q), "instead": ""} for q in s.get("not_applied") or [] if str(q or "").strip()]
    for e in (req or {}).get("not_mesh") or []:
        if isinstance(e, Mapping) and str(e.get("quote") or "").strip():
            hint = str(e.get("instead") or "")
            got.append({"quote": str(e["quote"]), "instead": "" if hint == MR.NOT_MESH_DEFAULT else hint})
    kept: list[dict] = []
    off: list[str] = []
    for g in got:
        if any(k["quote"] == g["quote"] for k in kept) or g["quote"] in off:
            continue
        (kept.append(g) if _fits(_kinds_of({"quote": g["quote"]}, req or {}), route, here) else off.append(g["quote"]))
    return kept, off


def guidance_line(g: Mapping, *, page: bool = False) -> str:
    """STD-6 in plain words: 'From your settings, kept as guidance for the mesh planning: "..."' (on the settings
    page without its lead); a hint of the reader's ("a time limit is not a setting yet ...") rides along."""
    hint = f" ({g['instead']})" if g.get("instead") else ""
    lead = GUIDANCE_WORDS[:1].upper() + GUIDANCE_WORDS[1:] if page else GUIDANCE_LEAD
    return f'{lead}: "{MR._short(str(g.get("quote") or ""))}"{hint}.'


# #
# the merge (STD-2)
# #

_KIND_SLOT = {"quads_only": "shell", "triangles_only": "shell", "max_triangle_percent": "tria_percent_max",
              "linear": "order", "quadratic": "order", "free_mesh": "structure", "no_washers": "structure",
              "structured": "structure"}


_SIZE_KEY = {"global": "global_mm", "min_edge": "min_edge_mm", "max_edge": "max_edge_mm", "thickness": "thickness_mm",
             "near_wall": "near_wall_mm"}
#: the flow route's boundary-layer rows (NOTE-10) and the key each sets in the set's "layers"
_LAYER_KEY = {"layers:count": "count", "layers:first_height": "first_mm", "layers:total_thickness": "total_mm",
              "layers:growth": "growth", "layers:y_plus": "y_plus"}


def _drop_row(req: dict, row: Mapping) -> None:
    """Take a row and the value it set out of a set."""
    field, rid = str(row.get("field") or ""), row.get("id")
    req["rows"] = [r for r in req.get("rows") or [] if r.get("id") != rid]
    for k, v in req.items():
        if k != "rows" and isinstance(v, list):
            req[k] = [e for e in v if not (isinstance(e, Mapping) and e.get("id") == rid)]
    if field in _SIZE_KEY:
        req["sizes"][_SIZE_KEY[field]] = None
    elif field in _LAYER_KEY and isinstance(req.get("layers"), dict):
        req["layers"][_LAYER_KEY[field]] = None
    elif field.startswith("cells:") and isinstance(req.get("cells"), dict):
        req["cells"][field.split(":", 1)[1]] = None
    elif field == "growth":
        req["sizes"]["growth"] = None
    elif field in _KIND_SLOT:
        req["kind"][_KIND_SLOT[field]] = None


def _kinds_of(row: Mapping, req: Mapping) -> list[str]:
    """STD-5: the kinds of mesh a standard's row speaks to: its own line's tag when the reading gave the line one, else
    the list's; ["any"] with no tag (a standard read before the tag existed applies as it always did)."""
    raw_tag = req.get("applies_to")
    tag: Mapping = raw_tag if isinstance(raw_tag, Mapping) else {}
    rq = MR._squash(str(row.get("quote") or ""))
    for ln in tag.get("lines") or []:
        lq = MR._squash(str(ln.get("quote") or ""))
        if lq and rq and (lq in rq or rq in lq):
            return list(ln.get("kinds") or ["any"])
    return list(tag.get("whole") or ["any"])


def _fits(kinds: list[str], route: str, here: str = "") -> bool:
    """STD-5: whether words for `kinds` of mesh apply to this run's (the flow route: cfd; the FEA route: the kind it
    builds - `here`, "solid" or "shell"; a mixed run or one not said takes both; a route not named: every line, as
    before). A shell team standard never sizes a solid run, nor a solid one a shell run."""
    if "any" in kinds or route not in (FLOW, "fea"):
        return True
    if route == FLOW:
        return "cfd" in kinds
    built = {here} if here in ("shell", "solid") else {"shell", "solid"}
    return bool(built & set(kinds))


# STD-5b: the rule a line naming only the run's own kind of mesh is kept quiet under
#: STD-5b: the words that only name the kind of FEA mesh ("Shell mesh.", "solid tets"), and the words round them
_KIND_ONLY = {"shell": frozenset("shell shells midsurface mid surface surfaces 2d plate plates".split()),
              "solid": frozenset("solid solids tet tets tetra tetrahedra tetrahedral tetrahedron 3d volume".split())}
_KIND_FILLER = frozenset("mesh meshes meshed meshing element elements use used using a an the please as it make made "
                         "only we want always with of in for be is are should must type kind model".split())


def kind_said_here(quote: str, here: str) -> bool:
    """STD-5b: whether `quote` only names the kind of mesh this run builds (`here`: "shell", "solid", "mixed") - an
    ask the run met by being that kind, never told as not applied (8 Dec: a shell run's result said "Not applied (your
    settings): "Shell mesh."" under the shell it delivered)."""
    toks = re.findall(r"[a-z0-9]+", str(quote or "").lower())
    if not toks or any(t.isdigit() for t in toks):
        return False
    kinds = {k for k, ws in _KIND_ONLY.items() if any(t in ws for t in toks)}
    if not kinds or not all(t in _KIND_FILLER or any(t in ws for ws in _KIND_ONLY.values()) for t in toks):
        return False
    built = {"shell": {"shell"}, "solid": {"solid"}, "mixed": {"shell", "solid"}}.get(str(here or ""), set())
    return bool(built) and kinds <= built


def lines(settings: Mapping, notes: Mapping, merged: Mapping, *, told_s=(), told_n=(),
          guidance: list[dict] | None = None, route: str = "", here: str = "") -> list[str]:
    """Before meshing, in plain words: one line per value in force, said by where it came from, then what was not
    applied - the notes' lines exactly as the reader says them, the standard's marked as the standard's. `guidance`:
    the standard's lines kept as guidance for this run (STD-6; None: every such line, as the settings page says)."""
    s_used, n_used = settings.get("status") == "used", notes.get("status") == "used"
    out: list[str] = []
    if not s_used and settings.get("status") not in (None, "none"):
        out.append(str(settings.get("note") or UNREAD_WORDS))
    if not n_used and notes.get("status") not in (None, "none"):
        out.append(str(notes.get("note") or MR.UNREAD_WORDS))
    rows = list(merged.get("rows") or [])
    unit = settings.get("stated_unit") if s_used else None
    def said(r: Mapping, whose: str) -> str:
        # a row this route cannot take at all is never said as applied: the result's own reason, said now (STD-4)
        why = MR.not_on_route(str(r.get("field") or ""), route, here, r, merged)
        if why:
            return f"{MR.NOT_HERE_LEAD} ({'your ' + whose}): {r['asked']} - {why}."
        return f"From your {whose}: {r['asked']}."

    out += [said(r, "settings") for r in rows if r.get("from") == "settings"]
    if unit:
        out.append(f"From your settings: lengths with no unit are in {_UNIT_NAME[str(unit)]}.")
    if s_used:
        for _quote, *files in settings.get("solver_files") or []:
            out.append(f"From your settings: {' and '.join(files)} files - every FEA run delivers them.")
    out += [said(r, "notes") for r in rows if r.get("from") == "notes"]
    out += MR.strictness_words(merged)
    for sec in (settings, notes):
        if sec.get("status") == "used" and sec.get("source") == "saved" and sec.get("note"):
            out.append(str(sec["note"]))
    if n_used:
        out += [f"Not applied: {d}." for d in notes.get("dropped") or []]
        out += [MR.not_applied_line(q) for q in notes.get("not_applied") or []]
        out += MR.not_mesh_words((notes.get("requirements") or {}).get("not_mesh"))
    out += [f"Not applied: {d}." for d in told_n]
    if s_used:
        out += [f"Not applied (your settings): {d}." for d in settings.get("dropped") or []]
        out += [f"Not applied (your settings): {d}." for d in told_s]
        # (STD-5b: the kind of mesh the run IS - "Shell mesh." on a shell run - is met, never told as not applied)
        out += [f'Not applied (your settings): "{MR._short(q)}" - {ELSEWHERE_WORDS}.'
                for q in settings.get("elsewhere") or [] if not kind_said_here(str(q), here)]
        # STD-6 (and NOTE-12 for the standard): a line that is no setting ("we care about fatigue at the fillets",
        # "this goes into a crash model") is handed to the run's AI steps as guidance and told so, never lost
        got = guidance_split(settings, "")[0] if guidance is None else guidance
        out += [guidance_line(g) for g in got]
    return out


# #
# what the settings page shows, what the result's line leads with, the why record
# #

def understood(text: str, reading: Mapping | None) -> list[str]:
    """THE SETTINGS PAGE'S CONFIRMATION: what the reader understood, one plain line per item, exactly as a run says
    it ("Global element size 10 mm.", "Aspect ratio under 4 (up to 1% of elements between 4 and 6)."), then the
    "Not applied" lines with the user's own words quoted. [] when there is nothing kept to show."""
    t = str(text or "").strip()
    args = reading.get("arguments") if isinstance(reading, Mapping) else None
    if not t or not isinstance(args, str):
        return []
    sec = checked(args, t, key=str((reading or {}).get("key") or ""), source="kept")
    merged = copy.deepcopy(dict(sec.get("requirements") or MR.empty()))
    for r in merged.get("rows") or []:
        r["from"] = "settings"
    out = []
    for line in lines(sec, MR.section("none"), merged):
        if line.startswith(GUIDANCE_LEAD):
            out.append(GUIDANCE_WORDS[:1].upper() + GUIDANCE_WORDS[1:] + line[len(GUIDANCE_LEAD):])
            continue
        for lead in ("From your settings: ", "Not applied (your settings): ", f"{MR.NOT_MESH_LEAD} (your settings): "):
            if line.startswith(lead):
                line = line[len(lead):]
                line = ((line[:1].upper() + line[1:]) if lead.startswith("From") else f"Not applied: {line}"
                        if lead.startswith("Not applied") else f"{MR.NOT_MESH_LEAD}: {line}")
        out.append(line)
    return out


__all__ = ["checked", "guidance_line", "guidance_split", "kind_said_here", "understood", "words_read"]
