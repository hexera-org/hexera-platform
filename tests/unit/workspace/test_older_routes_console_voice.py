# Responsibility: Pin wave 6 decision 3 on the console's own lines: no product line tells the user to say, type or tell
# something in the chat ("Say in the chat ...", "Tell Opus ...", "Type how many ..."); each is a plain notice of what is
# true plus the existing way on. Reads the shipped JS as text, before any plan step exists.
# Boundaries: the console's static JS and TS sources only; comments are skipped; the user's own voice (quoted example
# asks, form labels for a box the user fills in right there) is listed and allowed.
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "apps" / "console"
#: an instruction to the user, at the start of a product line
ORDER = re.compile(r"\b(Say|Tell|Type) (it|so|in the chat|the|Opus|how|why|what)\b")
#: the user's own voice or a label over a box the user fills in right there (decision 3: not a finding)
ALLOWED = {
    "public/static/js/workspace/frame/empty_state.js": "Say what you need. For example:",  # over quoted example asks
    "public/static/js/viewer/dispute.js": "Say why it is good enough for you.",  # kept route: the modal's own textarea
    "src/app/_components/account-form.tsx": "Type it again",                     # the password-confirm field label
    # wave 7 decision: on Opus's part a line pointing the user to Opus in the chat is allowed (Opus reads it); the
    # held-back panel's button on Opus's run only drafts words into the chat box (wave 10 decision 8)
    "public/static/js/viewer/viewer.js": "Tell Opus in the chat →",
}
#: CAD repair (Pranav's): reported, never edited here
CRS = ("public/static/js/review/", "public/static/js/core/repair_words.js", "public/static/js/render/repair.js",
       "src/app/_components/repair-settings.ts")


def _code_lines(text: str):
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if s.startswith(("//", "*", "/*")):
            continue
        yield n, line


def test_no_console_line_tells_the_user_to_say_type_or_tell():
    found = []
    for path in sorted([*ROOT.joinpath("public/static/js").rglob("*.js"), *ROOT.joinpath("src").rglob("*.ts*")]):
        rel = path.relative_to(ROOT).as_posix()
        if rel.endswith((".test.ts", ".test.tsx")) or rel.startswith(CRS):
            continue
        for n, line in _code_lines(path.read_text(encoding="utf-8")):
            if ORDER.search(line) and not (rel in ALLOWED and ALLOWED[rel] in line):
                found.append(f"{rel}:{n}: {line.strip()}")
    assert not found, "\n".join(found)


def test_the_confirm_says_nothing_on_opus_part_and_the_older_routes_way_on_is_plain():
    # chat flow, 20 Dec: on Opus's part the confirm is silent (no turn, so no "Opus did not answer" line); the older
    # routes' line says the way on with no word to type
    text = ROOT.joinpath("public/static/js/shell/composer.js").read_text(encoding="utf-8")
    assert "OPUS_SILENT" not in text
    # wave 11 decision 10: the plain fact, then the one way on (GO_AGAIN), never "send any message"
    line = re.search(r'const PICKUP_FAILED = "([^"]+)" \+ GO_AGAIN;', text).group(1)
    assert "Send any message" not in line and not re.search(r"\b(Say|Type|Tell)\b", line), line


def test_an_amend_that_was_not_saved_says_so_plainly():
    # wave 6 J: the fallback said "Not saved: try again"; a change on the panel is sent again by itself on the next edit
    text = ROOT.joinpath("public/static/js/viewer/geometry_stage.js").read_text(encoding="utf-8")
    assert '"Not saved: the change did not reach the server."' in text
    assert "try again" not in text.lower()
