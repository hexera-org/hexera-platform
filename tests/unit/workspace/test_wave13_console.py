# Responsibility: Pin wave 13 decision 9 on the console's shipped JS, read as text: the build header's "Tag as version"
# drafts through the composer's one draft (never over typed words); engine words come from the server, never a console
# table; a delivered mesh's patch hints read the recorded role, never the name; a clicked cell gets no "likely" cause
# guessed from its face count; a kept route shows no Opus Stop and no "Opus" words; no fixed "Past N min" for a step
# with no measured typical; the checks window promises nothing from typed words.
# Boundaries: the console's static JS only (no browser); comments are skipped where a word in them would not matter.
from __future__ import annotations

import re
from pathlib import Path

JS = Path(__file__).resolve().parents[3] / "apps" / "console" / "public" / "static" / "js"


def _read(rel: str) -> str:
    return JS.joinpath(rel).read_text(encoding="utf-8")


def _code(text: str) -> str:
    """The text with whole-line comments and trailing // comments dropped (a word in a comment is never shown)."""
    out = []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith(("//", "*", "/*")):
            continue
        out.append(re.sub(r"\s//\s.*$", "", line))
    return "\n".join(out)


def test_tag_as_version_drafts_through_the_composer_and_never_overwrites_typed_words():
    text = _read("workspace/frame/workspace.js")
    assert "askInChat" not in text
    assert "inp.value = text" not in text
    assert re.search(r"renderBuildHeader\(bh, b, \{ onAsk: \(text\) => draft\(text\) \}\)", text)


def test_a_clicked_cell_gets_no_likely_cause_guessed_from_its_face_count():
    text = _read("viewer/viewer.js")
    code = _code(text)
    assert "likely" not in code
    assert "function why(" not in code and "cf>6" not in code and "cf===5" not in code
    # the stale promise of a dispute path the card no longer draws is gone with it
    assert "offers to mark" not in text and "mesh is rebuilt" not in text


def test_patch_hints_read_the_recorded_role_never_the_patch_name():
    code = _code(_read("viewer/viewer.js"))
    role = re.search(r"const roleOf=en=>\{([^\n]+)\};", code)
    assert role, "the viewer's roleOf is gone: say where the area hints read a boundary's role now"
    assert "en.patch" not in role.group(1) and "r.role||r.type" in role.group(1)
    # no word list over a role-and-name string decides an opening, the far field or a symmetry plane
    for rx in ("/inlet|inflow/", "/outlet|outflow|exit/", "/farfield|freestream|symmetry/", "/inlet|outlet|port/"):
        assert rx not in code, rx
    assert "encloses_domain===true" in code


def test_a_kept_route_gets_no_opus_stop_and_no_opus_words():
    composer = _code(_read("shell/composer.js"))
    # Send turns into Stop only on Opus's part; Stop itself does nothing off it
    assert "const stop = turnGoing() && getState.opus();" in composer
    assert re.search(r"if \(!sessionId \|\| _stopping \|\| !turnGoing\(\) \|\| !getState\.opus\(\)\) return;", composer)
    # the thinking mark's label and the clip's tip follow the owner, as the box's prompt does
    thinking = _code(_read("render/thinking.js"))
    assert 'aria-label="Opus is working"' not in thinking
    assert '${getState.opus() ? "Opus" : "Hexera"} is working' in thinking
    attach = _code(_read("shell/attach.js"))
    assert "clip.title = TIP;" not in attach and "clip.title = tip();" in attach
    assert re.search(r'export const TIP_HEXERA = "[^"]+";', attach)
    assert "Opus" not in re.search(r'export const TIP_HEXERA = "([^"]+)";', attach).group(1)
    assert "return getState.opus() ? TIP_OPUS : TIP_HEXERA;" in attach
    assert "followAttachTip();" in composer


def test_no_fixed_past_n_min_for_a_step_with_no_measured_typical_and_the_quiet_note_stays():
    code = _code(_read("render/run_progress.js"))
    assert "SOFT_MS" not in code and "still running.`" not in code
    # the build's own lines come from its measured typical and its budget; the quiet "No news" note is a fact and stays
    assert "Taking longer than similar runs" in code
    assert "No news for ${durationWords(QUIET_NOTE_MS / 1000)}" in code


def test_the_checks_window_promises_nothing_from_typed_words():
    code = _code(_read("workspace/checks/window.js"))
    line = re.search(r"`(No checks were set for \$\{buildName\(n\)\}\.[^`]*)`", code)
    assert line, "the empty checks window's line is gone: say where it went"
    assert "checked on the next build" not in line.group(1)
    assert not re.search(r"\b(will|are checked|next build)\b", line.group(1)), line.group(1)


def test_engine_words_come_from_the_server_never_a_console_table():
    for rel, name in (("workspace/frame/format.js", "ENGINE_SHORT"), ("core/run_format.js", "ENGINE_LABELS"),
                      ("workspace/pipeline/pipeline_view.js", "const ENGINE =")):
        assert name not in _read(rel), f"{rel} maps engine keys to its own words again ({name})"
    assert "engineShort" not in _read("workspace/builds/header.js")
    assert "b.engine_words" in _code(_read("workspace/builds/header.js"))


def test_the_build_record_carries_the_engine_in_the_users_words():
    from types import SimpleNamespace

    from meshpipeline.application import build_ledger_record as R
    from meshpipeline.application.build_ledger_db import to_build
    from meshpipeline.contracts.display_names import MESH_ENGINE_BUILDS
    from meshpipeline.contracts.workspace import Build

    # every engine the server names has its words; an alias a record kept reads as its engine; nothing else is shown
    assert all(R.engine_words(k) == v for k, v in MESH_ENGINE_BUILDS.items())
    assert R.engine_words("hexcore") == MESH_ENGINE_BUILDS["bodyfit"]
    assert R.engine_words("snappyHexMesh") == MESH_ENGINE_BUILDS["snappy"]
    assert R.engine_words("vmtk") == "Tube mesh"
    assert R.engine_words("shell") == R.engine_words("") == R.engine_words("gmsh_fea") == ""
    row = SimpleNamespace(number=3, id="0" * 32, job_id=None, parent_build_id=None, study_id=None, round=None,
                          version=None, status="passed", engine="cfmesh", started_by="user", worker_mode=None,
                          started_at=None, ended_at=None, facts={}, checks=[], summary="", steps=[], tries=[],
                          pictures=[])
    b = to_build(row, numbers={})
    assert b["engine"] == "cfmesh" and b["engine_words"] == MESH_ENGINE_BUILDS["cfmesh"]
    assert Build.model_validate(b).engine_words == MESH_ENGINE_BUILDS["cfmesh"]
