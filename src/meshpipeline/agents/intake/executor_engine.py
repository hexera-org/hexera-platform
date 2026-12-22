# Responsibility: THE TOOL ARGUMENTS AS THE ENGINES READ THEM, at the intake executor's boundary: the engine's own word for a
#   parameter value, the declared patches normalized for the purpose, and whether an engine cannot mesh a case at all.
# Boundaries: pure over the arguments and the engines' declarations; nothing here reads the store or calls a model.
# Collaborates with: agents/intake/executor.py (which re-exports it), agents/intake/validation.py (the admission),
#   contracts/patch_names.py, engines/registry.py, engines/purposes.py.
from __future__ import annotations

from meshpipeline.agents.intake.validation import preview_admission


def cannot_mesh(engine: str, case: tuple[str, str] | None, form: str) -> bool:
    """Whether `engine` cannot mesh the case at all (the admission's impossible verdict); False when the case is
    not known well enough to say."""
    if not engine or not case or not case[0]:
        return False
    return preview_admission(engine, case[0], case[1], dimensionality="3D",
                             geometry_form=form).get("verdict") == "impossible"


def unable_note(eng: str, engines: list[str], case: tuple[str, str], form: str,
                declared_case: tuple[str, str] | None) -> str:
    """AN ENGINE THE USER DID NOT NAME MUST BE ABLE TO MESH WHAT THEY CONFIRMED: what the model is told when `eng`
    cannot mesh the case (the engines that can, or the way on when none can); "" when it can."""
    from meshpipeline.agents.intake import vocabulary as _vocab

    purpose, kind = case
    verdict = preview_admission(eng, purpose, kind, dimensionality="3D",
                                geometry_form=form)
    if verdict.get("verdict") == "impossible":
        able = [e for e in engines
                if preview_admission(e, purpose, kind, dimensionality="3D",
                                     geometry_form=form).get("verdict") != "impossible"]
        shown = _vocab.to_display(_vocab.ENGINE, eng)
        if not able:
            # NO ENGINE can take this file for this flow: proposing any of them would only
            # be refused again (the aorta STL was offered VMTK, which cannot take an STL
            # either). The way on is the file - say so, and propose nothing.
            return (
                f"Not proposed: {verdict.get('capability_reason') or shown + ' cannot mesh this.'} "
                "No engine here can mesh what the user confirmed from the file they "
                "uploaded, so do not propose any engine. Tell the user plainly, in one or "
                "two sentences, and give them the way on: "
                + " ".join(verdict.get("what_would_pass") or []))
        names = ", ".join(_vocab.to_display(_vocab.ENGINE, e) for e in able)
        return (
            f"Not proposed: {shown} cannot mesh what the user "
            f"{'confirmed on the geometry stage' if tuple(declared_case or ()) == case else 'asked for'} "
            f"({_vocab.to_display(_vocab.INPUT_KIND, kind)}, "
            f"{_vocab.to_display(_vocab.PURPOSE, purpose)}) from the file they uploaded, "
            f"and the user did not ask for it. "
            f"Engines that can: {names}. Propose one of those instead; never ask the user to "
            "change the geometry they confirmed to suit an engine they did not choose.")
    return ""


#: The tool arguments that name the engine a payload is for (the preview and the submission).
_PAYLOAD_ENGINE_ARGS = ("selected_engine", "mesh_engine")


def _payload_engine(args: dict) -> str:
    for name in _PAYLOAD_ENGINE_ARGS:
        eng = str(args.get(name) or "").strip().lower()
        if eng:
            return eng
    return ""


#: Words a model writes for an engine parameter's declared values (EngineSpec.intake_params), folded
#: (lower case, letters and digits only). The parameter's own spelling is always accepted too.
_PARAM_WORDS: dict[str, tuple[str, ...]] = {
    "1": ("first", "firstorder", "1st", "linear", "tet4", "c3d4"),
    "2": ("second", "secondorder", "2nd", "quadratic", "tet10", "c3d10"),
    "on": ("yes", "true", "enabled", "enable"),
    "off": ("no", "false", "none", "disabled", "disable"),
    "internal": ("internalflow", "internalcfd", "through"),
    "external": ("externalflow", "externalcfd", "around"),
}


def _fold(value) -> str:
    return "".join(c for c in str(value).lower() if c.isalnum())


def _param_value(value, allowed: tuple):
    if isinstance(value, bool):
        words = ("on", "yes", "true") if value else ("off", "no", "false")
        return next((a for a in allowed if a in words), value)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    folded = _fold(value)
    for a in allowed:
        if folded == _fold(a) or folded in _PARAM_WORDS.get(a, ()):
            return a
    return value


def engine_param_words(args):
    """THE ENGINE'S OWN WORD for a parameter value the model wrote another way: `true` for "on",
    `2.0` or "quadratic" for element order "2", "internal flow" for "internal". Each is a value the
    engine declares, so a different spelling only ever held the run back ("param must be one of
    ['on', 'off'], got 'true'"). A value that means none of them is left as written, for the gate
    to refuse; an unknown parameter is not touched."""
    if not isinstance(args, dict) or not isinstance(args.get("engine_params"), dict):
        return args
    from meshpipeline.engines.registry import engine_names, get_spec

    eng = _payload_engine(args)
    if eng not in engine_names():
        return args
    specs = {p.key: p for p in get_spec(eng).intake_params}
    params = args["engine_params"]
    fixed = {k: (_param_value(v, tuple(specs[k].values)) if k in specs else v)
             for k, v in params.items()}
    return args if fixed == params else {**args, "engine_params": fixed}


def normalize_declared_patches(args: dict):
    """The declared patches as every later layer will read them. The PURPOSE decides which roles a
    word may mean and whether a ground plane exists (only an external flow has a far-field box
    with a floor); an unknown purpose applies the name rules alone and leaves types to the
    validator."""
    from meshpipeline.contracts.patch_names import normalize_declaration
    from meshpipeline.engines.ground_plane import ground_rule
    from meshpipeline.engines.purposes import PURPOSES, topology_of

    purpose = str(args.get("purpose") or "").strip()
    known = purpose in PURPOSES
    return normalize_declaration(
        args.get("patches"),
        allowed_roles=PURPOSES[purpose].boundary_roles if known else None,
        ground=ground_rule() if known and topology_of(purpose) == "external" else None)


def normalize_declared_patches_data(args: dict) -> dict:
    """`normalize_declared_patches` with its DeclarationChanges as plain data (contracts/patch_names
    normalize_declaration_data's shape)."""
    changes = normalize_declared_patches(args)
    return {"patches": changes.patches,
            "renames": [{"typed": r.typed, "name": r.name, "reason": r.reason} for r in changes.renames],
            "retypes": [{"name": r.name, "typed": r.typed, "role": r.role} for r in changes.retypes],
            "notes": list(changes.notes)}


__all__ = ["cannot_mesh", "engine_param_words", "normalize_declared_patches_data", "unable_note"]
