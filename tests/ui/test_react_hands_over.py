# Responsibility: WHAT REACT HANDS OUR ELEMENTS (24 Dec): React sets a value as a PROPERTY where an element has one of that
#                 name. A method or a read-only property of the same name is overwritten, or refuses it, and the element
#                 stands still. Every value the console's pages hand to an element of ours is held against the element.
# Boundaries: reads the console's .tsx files for the elements they draw; the elements themselves are the page's own.
from __future__ import annotations

import json
import re
from pathlib import Path

REPO = Path(__file__).parents[2]
SRC, STATIC = REPO / "apps/console/src", REPO / "apps/console/public/static/js"
#: an element with a dash in its name (one of ours) as a page draws it, and the values it is given
VALUE = re.compile(r'\{[^{}]*\}|"[^"]*"')
DRAWN = re.compile(r'<([a-z][a-z0-9]*-[a-z0-9-]+)((?:\s+[\w-]+(?:=(?:\{[^{}]*\}|"[^"]*"))?)*)\s*/?>')
HANDED = re.compile(r'([\w-]+)=')

_CLASH = """(async () => {
  for (const m of %(modules)s) await import(m);
  const wrong = [];
  for (const [tag, names] of Object.entries(%(drawn)s)) {
    if (!customElements.get(tag)) { wrong.push(`${tag}: no module defines it`); continue; }
    const el = document.createElement(tag);
    for (const name of names) {
      let own = null;
      for (let p = el; p && !own; p = Object.getPrototypeOf(p)) own = Object.getOwnPropertyDescriptor(p, name);
      if (own && !own.set && !(own.writable && typeof own.value !== "function")) wrong.push(`${tag}.${name}`);
    }
  }
  return wrong;
})()"""


def drawn_by_react() -> dict[str, list[str]]:
    """Each element of ours the console's pages draw, with the names of the values they hand it."""
    out: dict[str, set[str]] = {}
    for f in SRC.rglob("*.tsx"):
        for tag, given in DRAWN.findall(f.read_text(encoding="utf-8")):
            out.setdefault(tag, set()).update(HANDED.findall(VALUE.sub("", given)))
    return {tag: sorted(names) for tag, names in out.items()}


def _modules() -> list[str]:
    return sorted(f"/static/js/{f.relative_to(STATIC).as_posix()}" for f in STATIC.rglob("*.js")
                  if "customElements.define(" in f.read_text(encoding="utf-8"))


def _clashes(page, drawn: dict[str, list[str]]) -> list[str]:
    return page.evaluate(_CLASH % {"modules": json.dumps(_modules()), "drawn": json.dumps(drawn)}, timeout=60)


def test_no_value_react_hands_over_takes_a_methods_place(page, base_url):
    page.open(f"{base_url}/ui?mock=1", ready="document.getElementById('stage').children.length > 0")
    drawn = drawn_by_react()
    assert drawn["hexera-recent"] == ["limit", "runs-href"], drawn        # (the finder reads the pages)
    assert _clashes(page, drawn) == []
    # the finder can fail: a method, and a property nobody may set
    assert _clashes(page, {"hexera-recent": ["say", "isConnected"]}) == ["hexera-recent.say", "hexera-recent.isConnected"]
