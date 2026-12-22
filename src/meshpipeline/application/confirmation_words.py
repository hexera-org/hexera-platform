# Responsibility: THE DECLARATION'S WORDS (split out of application/geometry_confirmation.py, text unchanged): the
#   sentence the intake reads of what the user confirmed - a part in a flow, a thermal model, an FEA part - with its
#   unit, its leaks, the set-up the user's own words stated, what the check told them and the form's repair choice.
# Owns: the declaration's sentences and their word tables; the `*_data` adapters (a confirmation given as a dict).
# Boundaries: pure - no store, no session, no clock. application/geometry_confirmation imports these names back;
#   application/geometry_declaration reads the declaration back.
"""THE DECLARATION'S WORDS (see application/geometry_confirmation.py for the confirmation as a whole)."""
from __future__ import annotations

from typing import Any

from meshpipeline.application.confirmation_openings import _centre_body_mm, _num_or_none, body_of, fields
from meshpipeline.application.geometry_declaration import (
    CHECK_MARK,
    CONFIRMED_MARK,
    FEA_CASE,
    FEA_CHECK,
    FEA_LEAD,
    ROLES_MARK,
    THERMAL_CASE,
    THERMAL_LEAD,
)


def reference_length_along_the_flow(body, stored_size_mm=None, proposed_mm=None) -> tuple[Any, str]:
    """The confirmation with its reference length along the confirmed flow axis, and the sentence
    that says so - or the body as it came and "" when nothing needed changing.

    The check fills the reference length with the part's length along the axis it guessed. A
    console (or a caller) that sent the user's corrected axis with the guessed axis's length
    untouched would size the far field on the wrong length: the NASA CRM read along +y and turned
    to +x kept its 30.4 m span instead of its 64.6 m length, a far field half the size.

    Only the check's own guess is ever changed. A length the user typed (`reference_length_typed`)
    is theirs; so is one that is none of the lengths the check proposed (`proposed_mm`, in the
    body's scale: the measuring step's, and the naming's that replaced it - a form drawn before
    the naming landed still holds the first) - a caller that chose the car's width on purpose
    sent a number the check never offered; and so is one that is no extent of the part at all.
    With no proposal to compare with, the length being another axis's extent decides.
    `stored_size_mm` is the part's size, in the body's scale, for a body that did not carry its
    own. Never refuses: it corrects and says so."""
    if getattr(body, "flow", None) != "external" or getattr(body, "reference_length_typed", False):
        return body, ""
    from meshpipeline.contracts.geometry_fields import length_of_another_axis, same_length

    ref = getattr(body, "reference_length_mm", None)
    offered = [float(p) for p in (proposed_mm or ())]
    if offered and ref is not None and not any(same_length(float(ref), p) for p in offered):
        return body, ""
    size = getattr(body, "size_mm", None)
    size = size if size and len(size) == 3 else stored_size_mm
    found = length_of_another_axis(ref, getattr(body, "flow_axis", None), size)
    if found is None:
        return body, ""
    along, other = found
    was = float(body.reference_length_mm)
    # the chat shows the whole confirmation to the user, so this says it to them, not to the model
    note = (f"The reference length on the form, {was:.0f} mm, was the part's length along {other} - "
            "left from the check's first guess of the flow axis - so it is now the part's length "
            f"along the flow, {along:.0f} mm, and the far-field margins are multiples of that. "
            "Another reference length can be given in the chat.")
    return body.model_copy(update={"reference_length_mm": along}), note


def setup_said(body, proposal: dict | None) -> str:
    """THE SET-UP THE USER'S OWN WORDS STATED (SETUP-1), as the declaration says it: the ground or
    free air, the flow direction, a yaw angle - each only when the check took it from their words
    (application/external_setup) and the form still holds it. '' when nothing came from their words,
    or the flow is not around the part."""
    if getattr(body, "flow", None) != "external" or not isinstance(proposal, dict):
        return ""
    parts = []
    grounded = bool(getattr(body, "grounded", False))
    if proposal.get("grounded_by") == "words" and grounded == bool(proposal.get("grounded")):
        quote = str(proposal.get("grounded_said") or "").strip()
        parts.append(("on the ground" if grounded else "in free air, with no ground")
                     + (f" (\"{quote}\")" if quote else ""))
    axis = getattr(body, "flow_axis", None)
    if proposal.get("flow_axis_by") == "words" and axis and axis == proposal.get("flow_axis"):
        quote = str(proposal.get("flow_axis_said") or "").strip()
        parts.append(f"the flow along {axis}" + (f" (\"{quote}\")" if quote else ""))
    out = ("The user's own words set this: " + "; ".join(parts) + ".") if parts else ""
    yaw = proposal.get("yaw_deg")
    if isinstance(yaw, (int, float)) and not isinstance(yaw, bool) and axis:
        out = (out + " " if out else "") + (
            f"The user asked for {float(yaw):g} degrees of yaw: the far field is laid along {axis} and wide enough "
            "for it; the inflow angle itself is set in the solver.")
    return out


def check_said(body, proposal: dict | None) -> str:
    """WHAT THE CHECK TOLD THE USER THAT THE PLAN MUST CARRY (CHECK-1, CHECK-3): a doubt about what they called
    the part (s10's "reducer" with two 96 mm ends) and what a fitting's flow region leaves out (s09's tee: its
    sockets, no straight pipe) - so a doubt raised at the check never vanishes before the plan and the result.
    '' when the check said neither, or the flow is not through the part. AIR-tmp4: a file read as the air round a part
    (and kept so) carries that line for a flow around it."""
    if not isinstance(proposal, dict):
        return ""
    got = proposal.get("air_region")
    air: dict = got if isinstance(got, dict) else {}
    if getattr(body, "flow", None) == "external" and air.get("line") and getattr(body, "air_region", None) is not False:
        return f"{CHECK_MARK} \"{str(air['line']).strip().replace(chr(34), chr(39))}\"."
    if getattr(body, "flow", None) != "internal":
        return ""
    lines = [str(proposal.get(k) or "").strip().replace('"', "'") for k in ("part_doubt", "fitting_note")]
    return f"{CHECK_MARK} " + " ".join(f'"{x}"' for x in lines if x) + "." if any(lines) else ""


def unit_sentence(body) -> str:
    """The file's unit as the user confirmed it, and the part's length in it - so the intake is
    told the scale in words instead of working it out from millimetres. Empty when the
    confirmation carries no unit."""
    from meshpipeline.contracts.geometry_units import LengthUnit
    from meshpipeline.contracts.unit_plausibility import UNIT_WORDS, length_words

    raw = getattr(body, "unit", None)
    try:
        unit = LengthUnit(raw) if raw else None
    except ValueError:
        unit = None
    if unit is None:
        return ""
    size = getattr(body, "size_mm", None)
    longest = max((float(v) for v in size), default=0.0) if size and len(size) == 3 else 0.0
    said = f"The file is in {UNIT_WORDS[unit]}"
    said += f": the part is {length_words(longest / 1000.0)} long." if longest > 0 else "."
    if getattr(body, "unit_fixed", False):
        # the converter wrote the geometry in this unit: asking would invite the SOURCE's unit
        # ("metres", for an ECXML model) as an answer about the converted geometry. The chat shows
        # these words to the user, so they state a fact; the intake prompt block says what follows.
        said += " That unit is fixed by the conversion of the uploaded file, so it is settled"
        # ...and WHY, in the format's own words: a user who knows an ECXML model is in metres
        # read "the file is in millimetres" as a mistake and corrected it at the approval
        # (dev-areen set_top_box, 2026-10-11) - both are true, and this says so
        reason = str(getattr(body, "unit_fixed_reason", "") or "").strip().rstrip(".")
        said += f": {reason}." if reason else "."
    if longest > 0:
        said += " The sizes above are already converted to millimetres; use them as they stand."
    return said


#: How each kind reads in the declaration.
_KIND_WORDS = {"body-surface": "the part's wall, hollow inside for the fluid",
               "fluid-domain": "the fluid volume itself",
               "solid-body": "a solid body",
               "solid-assembly": "an assembly of solid parts, each its own region"}
#: What the declaration says of a whole thermal model's air box (check_mode "thermal"): its sides
#: are the file's, so no boundary is declared and none is asked about. The chat shows it.
THERMAL_SIDES = ("The sides of the air box are the file's own: open to the room unless the file "
                 "puts a fan, a vent or a wall there, and kept under the file's names. Nothing about "
                 "them needs declaring.")
#: The detail levels a thermal model's panel offers, as the panel names them, by the mesher's
#: fidelity words (the intake's mesh_fidelity).
DETAIL_WORDS = {"draft": "Quick look", "standard": "Standard", "max": "Fine"}


def detail_sentence(body) -> str:
    """What the declaration says of the detail level the user picked on the panel: the user's own
    choice of mesh_fidelity, in the panel's word and the intake's. "" when none was picked."""
    level = str(getattr(body, "detail", "") or "")
    if level not in DETAIL_WORDS:
        return ""
    return (f"Detail level: {DETAIL_WORDS[level]}, chosen by the user on the panel "
            f"(mesh_fidelity {level}).")


#: Region names spelled out in an assembly's declaration; the rest are counted.
_REGIONS_NAMED = 24


def assembly_sentence(body) -> str:
    """What an assembly of solid parts is, for the intake: each part its own solid region, the
    fluid one more, meshed as they stand - the multi-region (conjugate heat transfer) input."""
    names = [str(n) for n in (getattr(body, "regions", None) or []) if str(n).strip()]
    said = ("Each solid part is its own solid region and the fluid around them is one more region; "
            "together they fill the domain, so the file is meshed as it stands, as a multi-region "
            "(conjugate heat transfer) case, with no fluid domain built around it.")
    if names:
        shown = ", ".join(names[:_REGIONS_NAMED])
        more = f", and {len(names) - _REGIONS_NAMED} more" if len(names) > _REGIONS_NAMED else ""
        said += f" Its {len(names)} regions, named as in the file: {shown}{more}."
    return said


def thermal_confirmation_message(body) -> str:
    """The declaration of a whole thermal model (check_mode "thermal"), in an electronics-cooling
    engineer's words: the model by the file's name, its parts and the air among them as regions,
    a conjugate heat-transfer solve, the air box's sides as the file has them, the detail level
    picked on the panel, and the unit the conversion fixed. Nothing in it speaks of openings, of
    which way a fluid goes, or of a picture: the panel showed the file's own model."""
    title = str(getattr(body, "part", "") or "").strip()
    parts = [f"{CONFIRMED_MARK} {THERMAL_LEAD}" + (f" “{title}”" if title else "")
             + ", read from the file: its parts and the air among them, each its own region, "
             + THERMAL_CASE]
    names = [str(n) for n in (getattr(body, "regions", None) or []) if str(n).strip()]
    said = ("Each part is its own solid region and the air among them is one more; together they "
            "fill the air box, so the model is meshed as it stands.")
    if names:
        shown = ", ".join(names[:_REGIONS_NAMED])
        more = f", and {len(names) - _REGIONS_NAMED} more" if len(names) > _REGIONS_NAMED else ""
        said += f" Its {len(names)} regions, named as in the file: {shown}{more}."
    parts.append(said)
    parts.append(THERMAL_SIDES)
    if detail_sentence(body):
        parts.append(detail_sentence(body))
    size = getattr(body, "size_mm", None)
    if size and len(size) == 3:
        parts.append(f"Air box: {size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f} mm.")
    if getattr(body, "unit", None):
        # the converter wrote the model in millimetres; the file's own lengths are metres. Both are
        # true, and the intake prompt reads "fixed by the conversion" as never to be asked again
        reason = str(getattr(body, "unit_fixed_reason", "") or "").strip().rstrip(".")
        parts.append("Lengths are in millimetres, fixed by the conversion of the uploaded file"
                     + (f": {reason}." if reason else "."))
    return " ".join(parts)


#: How the older route (a shell or shell + solid: engines/fea_driver) joins an assembly's parts by its rule, said in
#: its declaration. On Opus's solid the joins are Opus's call (its set_joints) and the declaration says none.
FEA_RULE_JOIN_WORDS = ("Parts connected: bonded (welded or glued) - one mesh, the parts share their nodes where they "
                       "touch.")

#: PLAN-fea-17: the stage measured the parts and none touches another
FEA_APART_WORDS = ("Parts connected: not joined - the parts do not touch each other, so each is a separate piece in "
                   "the mesh. To make them one structure, add the part that holds them together in your CAD, or hold "
                   "each piece with its own support in your solver.")
#: how an assembly's parts are meshed, by what the stage settled (fea_mesh_as)
ASSEMBLY_HOW = {"solid": "meshed together as solids",
                "shell": "meshed together as one shell model (each part's mid-surface; a part with no plate in it "
                         "kept solid)",
                "mixed": "meshed together as shells and solids in one model"}


def fea_confirmation_message(body) -> str:
    """The declaration of a part confirmed on the FEA stage: the part, meshed as a solid for
    structural analysis, how many bodies the file has, what the clean check found, its size and
    its unit. Nothing in it speaks of a fluid, openings, a flow axis or a far field."""
    part = str(getattr(body, "part", "") or "").strip()
    parts = [f"{CONFIRMED_MARK} {FEA_LEAD}" + (f" ({part})" if part else "") + f", {FEA_CASE}"]
    bodies = getattr(body, "bodies", None)
    if isinstance(bodies, int) and bodies > 0:
        parts.append("One body." if bodies == 1 else f"{bodies} bodies.")
    # AN ASSEMBLY: its parts, meshed together, and where they meet as measured
    said_parts = str(getattr(body, "parts_summary", "") or "").strip().rstrip(".")
    if said_parts:
        # SHSTAGE-5: said as settled at Proceed - a shell stage's assembly is never "meshed together as solids"
        how = ASSEMBLY_HOW.get(str(getattr(body, "fea_mesh_as", "") or "").strip().lower(), ASSEMBLY_HOW["solid"])
        mix = str(getattr(body, "fea_mix_summary", "") or "").strip().rstrip(".")
        if mix:
            # CHAT-llm11: the user's own mix of parts, said part by part (application/model_spec.mix_words)
            how = f"meshed together in one model, each part as the user set it ({mix})"
        parts.append(f"An assembly of {said_parts}, {how}.")
        if getattr(body, "parts_apart", False):
            # PLAN-fea-17: measured - no part touches another, so whatever was asked nothing is joined
            parts.append(FEA_APART_WORDS)
        elif getattr(body, "joined_by_rule", False):
            parts.append(FEA_RULE_JOIN_WORDS)
        # where they meet, counted as the stage counts them (application/fea_check.joints_words)
        joints_said = str(getattr(body, "joints_summary", "") or "").strip().rstrip(".")
        if joints_said:
            parts.append(f"Where the parts meet: {joints_said}.")
        gap_said = str(getattr(body, "gap_summary", "") or "").strip()
        if gap_said:
            parts.append(gap_said)
    # SHSTAGE-5: shell or solid, as settled at Proceed, and why
    mesh_as = str(getattr(body, "mesh_as_summary", "") or "").strip()
    if mesh_as:
        parts.append(mesh_as)
    clean = str(getattr(body, "clean_summary", "") or "").strip().rstrip(".")
    if clean:
        parts.append(f"Clean check: {clean}.")
    size = getattr(body, "size_mm", None)
    if size and len(size) == 3:
        parts.append(f"Part size: {size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f} mm.")
    said = unit_sentence(body)
    if said:
        parts.append(said)
    # the chat shows the declaration to the user, so it speaks to them
    parts.append("Every face of the part is kept as a named group in the delivered file, so you set "
                 "supports and loads in your own solver.")
    return " ".join(parts)


def confirmation_message(body) -> str:
    """The sentence the intake reads: everything the user confirmed, in plain words, with the
    numbers the builder needs. Its opening phrase is the one the intake prompt block names."""
    if getattr(body, "check_mode", "") == "thermal":
        return thermal_confirmation_message(body)
    if getattr(body, "check_mode", "") == FEA_CHECK:
        return fea_confirmation_message(body)
    kind = _KIND_WORDS[body.input_kind]
    through = "through it" if body.flow == "internal" else "around it"
    # The kind is stated verbatim, in the intake's own enum, and it is the same word the session
    # stores. A solid body the fluid flows around stays "solid-body": the engine gate reads that as
    # a body surface for any fluid purpose (engines/purposes.kinds_admitted_as), and a later
    # structural request on the same solid still finds the kind gmsh needs.
    parts = [f"{CONFIRMED_MARK} the file is {kind}"
             + (f" ({body.part})" if body.part else "")
             + f", input_kind {body.input_kind}; the fluid flows {through}."]
    if body.input_kind == "solid-assembly":
        parts.append(assembly_sentence(body))
    ports = [o for o in body.openings if o.role != "not_an_opening"]
    if body.flow == "external":
        from meshpipeline.contracts.geometry_fields import external_declaration
        parts.append("No openings: the fluid flows around the whole body.")
        parts.extend(external_declaration(body))
    elif ports:
        rows = []
        for o in ports:
            inner = _centre_body_mm(o)
            size = (f"an annulus {o.diameter_mm:.0f} mm across round a {inner:.0f} mm centre body"
                    if inner else f"{o.diameter_mm:.0f} mm across" if o.diameter_mm
                    else f"{o.width_mm:.0f} x {o.height_mm:.0f} mm" if o.width_mm and o.height_mm else "")
            flow_area = _num_or_none(getattr(o, "flow_area_mm2", None))
            if flow_area and (inner or not o.diameter_mm):
                size += f" ({flow_area:,.0f} mm2 of flow)"
            at = (f" at ({o.centroid_mm[0]:.0f}, {o.centroid_mm[1]:.0f}, {o.centroid_mm[2]:.0f}) mm"
                  if o.centroid_mm and len(o.centroid_mm) == 3 else "")
            rows.append(f"{o.name} ({o.role}){', ' + size if size else ''}{at}")
        parts.append("Openings: " + "; ".join(rows) + ".")
        why = str(getattr(body, "openings_reason", "") or "").strip().rstrip(".")
        if why:
            parts.append(f"{ROLES_MARK} {why}.")
        skipped = [str(o.id) for o in body.openings if o.role == "not_an_opening"]
        if skipped:
            parts.append(f"Sticker{'s' if len(skipped) > 1 else ''} {', '.join(skipped)}: not an opening (a hole or a face the fluid does not pass).")
    else:
        # the fluid flows through the part but no port was confirmed: the intake must ask
        parts.append("No openings were confirmed on the picture"
                     + (" (every sticker was marked not an opening)" if body.openings else "")
                     + "; ask the user where the fluid enters and leaves.")
    leaks_said = str(getattr(body, "leaks_summary", "") or "").strip()
    if leaks_said and body.flow == "internal":
        parts.append(leaks_said)
    told = str(getattr(body, "check_said", "") or "").strip()
    if told and body.flow == "internal":
        parts.append(told)
    if body.seed_point_mm and len(body.seed_point_mm) == 3:
        p = body.seed_point_mm
        parts.append(f"A point inside the flow: ({p[0]:.0f}, {p[1]:.0f}, {p[2]:.0f}) mm.")
    if body.size_mm and len(body.size_mm) == 3:
        s = body.size_mm
        parts.append(f"Part size: {s[0]:.0f} x {s[1]:.0f} x {s[2]:.0f} mm.")
    said = unit_sentence(body)
    if said:
        parts.append(said)
    return " ".join(parts)


def _mm(v: float) -> str:
    return f"{v:.3g}"


def leak_closing_answer(leaks: dict | None, asked_mm: float | None) -> tuple[float | None, str]:
    """INS-8: the leak size the confirmation carries, in the reading's millimetres, and what it says,
    from the check's leaks and what the stage sent: None (left out) takes the check's proposal, 0
    switches it off, any other size is the user's. (None, "") when the check found no leaks."""
    if not isinstance(leaks, dict) or not int(leaks.get("found") or 0):
        return None, ""
    proposed = float(leaks.get("close_up_to_mm") or 0.0)
    size = proposed if asked_mm is None else max(float(asked_mm), 0.0)
    found = int(leaks.get("found") or 0)
    rows = [f"{_mm(float(x.get('width_mm') or 0))} mm at ({', '.join(f'{v:.0f}' for v in x.get('at_mm') or [])}) mm"
            for x in (leaks.get("leaks") or [])[:5]]
    listed = "; ".join(rows) + (f"; and {found - len(rows)} more" if found > len(rows) else "")
    if size <= 0:
        return 0.0, (f"Leaks: {found} found in the surface ({listed}), left open as the user chose - the run "
                     "stops at a leak it cannot mesh across.")
    widest = max([float(x.get("width_mm") or 0) for x in leaks.get("leaks") or []] or [0.0])
    tail = "" if size >= widest else f" (the widest, {_mm(widest)} mm, is wider and stays open)"
    return size, (f"Leaks: {found} found in the surface ({listed}); every leak up to {_mm(size)} mm is closed "
                  f"for the mesh{tail}, never in the file.")


#: CRS v5 beta, Decision 1: the declaration's words for the form's repair choice, as the intake
#: reads them. The default ("Repair + mesh") is not said: it is the run every job has always been.
REPAIR_CHOICE_WORDS = {
    "standalone": "Repair: repair the CAD only (repair_goal standalone) - deliver the fixed STEP, "
                  "no mesh.",
    "off": "Repair: mesh only (repair_goal off) - no repair check and no repair.",
}
REPAIR_BYPASS_WORDS = "Repairs are accepted without review (auto_accept_repairs)."


def repair_choice_sentence(choice: str | None, auto_accept: bool = False) -> str:
    """The declaration's repair sentence, or "" for the default choice without a bypass."""
    said = REPAIR_CHOICE_WORDS.get(str(choice or ""), "")
    if auto_accept and choice != "off":
        said = f"{said} {REPAIR_BYPASS_WORDS}".strip()
    return said


def gap_summary(asm: dict) -> str:
    """What the older route's joins say of an assembly's small gaps (api/v1/geometry.confirm_check): the words of each
    join up to its " - ", the first eight, and how many more. "" when there are none."""
    gaps = list(asm.get("gap_joins") or [])
    return ("Joined across small gaps: " + "; ".join(g["words"].split(" - ")[0] for g in gaps[:8])
            + (f" and {len(gaps) - 8} more" if len(gaps) > 8 else "") + ".") if gaps else ""


def declared_message(declaration: str, renamed: str, reference_note: str, repair_goal: str | None,
                     auto_accept: bool) -> str:
    """The message a confirm declares (api/v1/geometry.confirm_check): the declaration, then the openings named
    apart, the reference length turned to the flow axis and the form's repair choice - each only when there is one."""
    message = declaration
    if renamed:
        message = f"{message} {renamed}"             # never silent: the chat shows it
    if reference_note:
        message = f"{message} {reference_note}"      # said in the declaration, never silent
    _repair_said = repair_choice_sentence(repair_goal, auto_accept)
    if _repair_said:
        message = f"{message} {_repair_said}"        # the intake reads the form's repair choice
    return message


def confirmation_message_data(body: dict) -> str:
    """`confirmation_message` for a confirmation given as its fields (the route's model_dump, or a stored record):
    body_of reads it."""
    return confirmation_message(body_of(body))


def unit_sentence_data(body: dict) -> str:
    """`unit_sentence` for a confirmation given as its fields."""
    return unit_sentence(body_of(body))


def assembly_sentence_data(body: dict) -> str:
    """`assembly_sentence` for a confirmation given as its fields."""
    return assembly_sentence(body_of(body))


def setup_said_data(body: dict, proposal: dict | None) -> str:
    """`setup_said` for a confirmation given as its fields."""
    return setup_said(body_of(body), proposal)


def check_said_data(body: dict, proposal: dict | None) -> str:
    """`check_said` for a confirmation given as its fields."""
    return check_said(body_of(body), proposal)


def reference_length_along_the_flow_data(body: dict, stored_size_mm: list | None = None,
                                         proposed_mm: list | None = None) -> tuple[dict, str]:
    """`reference_length_along_the_flow` for a confirmation given as its fields: the fields with the corrected
    length (a copy of them when nothing changed), and the sentence that says so."""
    got, note = reference_length_along_the_flow(fields(body), stored_size_mm, proposed_mm)
    return dict(vars(got)), note


__all__ = ["ASSEMBLY_HOW", "DETAIL_WORDS", "FEA_APART_WORDS", "FEA_RULE_JOIN_WORDS", "REPAIR_BYPASS_WORDS",
           "REPAIR_CHOICE_WORDS", "THERMAL_SIDES", "assembly_sentence_data", "check_said_data",
           "confirmation_message_data", "declared_message", "gap_summary", "leak_closing_answer",
           "reference_length_along_the_flow_data", "repair_choice_sentence", "setup_said_data", "unit_sentence_data"]
