# Responsibility: Verify the saved Appearance choice is worn before the first paint, the same way on the /ui shell and
# in the console: one inline line in both, accepting every colour set the menu module offers.
# Boundaries: reads files only. (The menu itself left the workspace, Areen 18 Dec: "keep our theme only" - the workspace
# hides the gear and wears Hexera's own theme, which test_ws_frame checks; the menu's browser tests went with it.)
from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.ui

REPO = Path(__file__).parents[2]

# the colour sets, in the menu's order: (value, name, viewport top, viewport foot, panel background)
# (16 Dec refit, css/refit.css: Charcoal first and the default, its warm light brighter at the foot)
SETS = [
    ("charcoal", "Charcoal", "#0a0a0a", "#3a3935", "#0c0c0c"),
    ("cae", "Classic CAE", "#1b3a5c", "#8aa5c0", "#14171b"),
    ("softblue", "Soft blue", "#121a24", "#46586c", "#0c0c0c"),
    ("neutral", "Neutral", "#0c182a", "#32455a", "#0c0c0c"),
    ("studio", "Studio grey", "#3a3d42", "#a3a8ae", "#0c0c0c"),
    ("teal", "Deep teal", "#0b1c20", "#355258", "#0d1213"),
    ("blueprint", "Blueprint", "#0d2747", "#3d6a96", "#0f1828"),
    ("slate", "Slate", "#222a35", "#5b6b7d", "#1d222a"),
]


def test_the_console_wears_the_same_choice_before_its_first_paint():
    # the /ui shell (apps/console/public/static/index.html) and the console's root layout carry one and the same line
    page = (REPO / "apps" / "console" / "public" / "static" / "index.html").read_text()
    console = (REPO / "apps" / "console" / "src" / "app" / "_components" / "appearance-script.ts").read_text()
    line = console.split("'")[1]
    assert line in page
    assert "hexera.theme" in line and "hexera.viewport" in line
    # it accepts every set the menu offers, and falls back to Charcoal (16 Dec refit)
    js = (REPO / "apps" / "console" / "public" / "static" / "js" / "shell" / "appearance.js").read_text()
    for value, name, *_ in SETS:
        assert f"|{value}|" in line.replace("(", "|").replace(")", "|"), value
        assert f'["{value}", "{name}"]' in js, value
    assert ':"charcoal"' in line
    # on the root layout, so the sign-in pages carry it and a sign-in's own navigation cannot skip it
    app = REPO / "apps" / "console" / "src" / "app"
    assert "__html: APPEARANCE_SCRIPT" in (app / "layout.tsx").read_text()
    assert "APPEARANCE_SCRIPT" not in (app / "(dashboard)" / "layout.tsx").read_text()


def test_a_page_that_has_set_nothing_is_black(page):
    css = REPO / "apps" / "console" / "public" / "static" / "css"
    sheets = "".join(f"<style>{(css / n).read_text()}</style>" for n in ("tokens.css", "refit.css"))

    def worn(viewport: str) -> list[str]:
        return page.evaluate("(() => { const d = document.documentElement; delete d.dataset.theme;"
                             f" delete d.dataset.viewport; if ({json.dumps(viewport)}) d.dataset.viewport = {json.dumps(viewport)};"
                             f" document.head.innerHTML = {json.dumps(sheets)}; const s = getComputedStyle(d);"
                             " return ['--background', '--viewer-canvas-top', '--viewer-canvas']"
                             ".map(k => s.getPropertyValue(k).trim()); })()")
    assert worn("") == ["#0c0c0c", "#0a0a0a", "#3a3935"]
    assert worn("cae") == ["#14171b", "#1b3a5c", "#8aa5c0"]
