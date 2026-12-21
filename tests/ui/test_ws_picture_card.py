# Responsibility: A picture Opus drew and posted (brief item 6, groundwork before the mockups are approved): a `picture`
#                 card pushed as the contract's example (push_card_picture.json) lands in the chat as the image alone -
#                 a plain <img> that opens full size, its caption, no rows and no buttons.
# Boundaries: the shipped page on ?mock=1; the picture's url is swapped for a small inline one (the mock serves none).
from __future__ import annotations

import json

import pytest
from conftest import REPO, assert_clean

pytestmark = pytest.mark.ui

FIXTURE = json.loads((REPO / "tests" / "fixtures" / "workspace" / "push_card_picture.json").read_text())
PIC = ("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='160' height='90'>"
       "<rect width='160' height='90' fill='%230c0c0c'/><rect x='60' y='20' width='20' height='70' fill='%23afaea2'/></svg>")


def test_a_posted_picture_is_an_image_in_the_reply(page, base_url):
    page.open(f"{base_url}/ui?mock=1", ready="document.getElementById('stage').children.length > 0")
    page.evaluate("document.documentElement.dataset.viewport = 'charcoal'; document.documentElement.dataset.theme = 'dark'")
    page.wait_for("document.documentElement.dataset.wsDemo === 'ready'", timeout=90, what="the demo part")
    push = json.loads(json.dumps(FIXTURE))
    push["card"]["pictures"][0]["url"] = PIC
    page.evaluate(f"""(async () => {{ const r = await import('/static/js/workspace/registry.js');
      await import('/static/js/workspace/plugins.js');
      r.emitPush({json.dumps(push)}); }})()""")
    page.wait_for("!!document.querySelector('.im-card[data-card-kind=\"picture\"] img')", what="the picture")
    got = page.evaluate("""(() => {
      const el = [...document.querySelectorAll('.im-card[data-card-kind="picture"]')].at(-1);
      const img = el.querySelector('img'), a = img.closest('a');
      return { n: document.querySelectorAll('.im-card[data-card-kind="picture"]').length, ref: el.dataset.cardRef,
               src: img.getAttribute('src'), alt: img.alt, href: a && a.getAttribute('href'), target: a && a.target,
               caption: (el.querySelector('[data-picture-caption]') || {}).textContent,
               buttons: el.querySelectorAll('button, [data-button]').length, rows: el.querySelectorAll('dl, dt').length,
               hook: el.hasAttribute('data-picture') };
    })()""")
    caption = push["card"]["pictures"][0]["caption"]
    assert got["n"] == 1 and got["hook"], got
    assert got["src"] == PIC and got["href"] == PIC and got["target"] == "_blank", got
    assert got["alt"] == caption and got["caption"] == caption, got
    assert got["buttons"] == 0 and got["rows"] == 0, got
    assert_clean(page, "the chat with a posted picture")
