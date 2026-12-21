# Responsibility: A picture Opus drew and posted (brief item 6, mockups d_chat_plot / d_chat_render) in the shipped page:
#                 it is a plain image in the reply - no frame, no fill, no rows, no buttons, no caption line - with
#                 Opus's caption as its alt text; a click opens it full size (Esc, a click or x closes it, focus comes
#                 back); it is there again after a reload, from the history, between the step lines and Opus's words;
#                 one that cannot be loaded is one faint line, never a red box. Screenshots at 1440x900 and 1920x1080
#                 into SHOTS_DIR (charcoal, dark).
# Boundaries: the shipped page on ?mock=1. The working picture is a PNG drawn by the real jail from the demo's own
#             spreads (fixtures/static/mock_pictures); the failing one is the real picture route, which has no such
#             picture for the demo part.
from __future__ import annotations

import json
import os
import re

import pytest
from _shots import screenshot, set_viewport
from conftest import REPO, assert_clean

pytestmark = pytest.mark.ui

FIXTURE = json.loads((REPO / "tests" / "fixtures" / "workspace" / "push_card_picture.json").read_text())
PIC = "/static/mock_pictures/p-5a1e0c3d9b7f2468.png"
CAPTION = "Element shape of #14: 6,785 elements, none under the 0.10 limit"
MISSING = "/api/v1/parts/s_demo/pictures/p-0000000000000000.png"
SEL = '.im-card[data-card-kind="picture"]'
SHOTS = bool(os.environ.get("SHOTS_DIR"))


def _history(url: str) -> list[dict]:
    """A question and Opus's reply with its posted picture, as the server keeps them (chat_extras: the turn's cards)."""
    card = {"kind": "picture", "ref": 14, "title": CAPTION, "rows": [], "more": 0, "buttons": [],
            "pictures": [{"url": url, "caption": CAPTION}]}
    return [{"role": "user", "content": "How is the element shape spread on #14? Anything near the limit?"},
            {"role": "assistant", "steps": ["Read build #14's element shape", "Drew the spread"], "cards": [card],
             "content": "Nothing is near the limit. The worst of the 6,785 elements is 0.15, and most sit between "
                        "0.45 and 0.75, so the 0.10 floor has plenty of room."}]


def _open(page, base_url, *, more: list[dict] | None = None, size=(1440, 900)):
    set_viewport(page, *size)
    if more is not None:
        page._send("Page.addScriptToEvaluateOnNewDocument",
                   {"source": f"globalThis.__WS_HISTORY_MORE__ = {json.dumps(more)};"})
    page.open(f"{base_url}/ui?mock=1", ready="document.getElementById('stage').children.length > 0")
    page.evaluate("document.documentElement.dataset.viewport = 'charcoal'; document.documentElement.dataset.theme = 'dark'")
    page.wait_for("document.documentElement.dataset.wsDemo === 'ready'", timeout=90, what="the demo part")


def _look(page) -> dict:
    return page.evaluate(f"""(() => {{
      const els = [...document.querySelectorAll('{SEL}')], el = els.at(-1);
      if (!el) return null;
      const img = el.querySelector('img'), cs = getComputedStyle(el), r = img && img.getBoundingClientRect();
      const col = el.parentElement.getBoundingClientRect();
      return {{ n: els.length, state: el.dataset.pictureState, src: img && img.getAttribute('src'), alt: img && img.alt,
               loaded: !!(img && img.complete && img.naturalWidth > 0), w: r && r.width, colW: col.width,
               natural: img && img.naturalWidth, link: el.querySelectorAll('a').length,
               buttons: el.querySelectorAll('[data-button]').length, opener: el.querySelectorAll('button').length,
               rows: el.querySelectorAll('dl, dt, .wsc-rows').length, text: el.innerText.trim(),
               pad: cs.paddingTop + ' ' + cs.paddingLeft, bg: cs.backgroundColor, bgImage: cs.backgroundImage,
               shadow: cs.boxShadow, border: cs.borderTopWidth }};
    }})()""")


def _plain(got: dict) -> None:
    assert got["pad"] == "0px 0px" and got["shadow"] == "none" and got["border"] == "0px", got
    assert got["bg"] in ("rgba(0, 0, 0, 0)", "transparent") and got["bgImage"] == "none", got
    assert got["buttons"] == 0 and got["rows"] == 0 and got["link"] == 0 and got["opener"] == 1, got
    assert got["text"] == "", got                      # no caption line: the caption is the alt text


def test_a_posted_picture_is_a_plain_image_in_the_reply(page, base_url):
    _open(page, base_url)
    push = json.loads(json.dumps(FIXTURE))
    push["card"]["pictures"][0]["url"] = PIC
    page.evaluate(f"""(async () => {{ const r = await import('/static/js/workspace/registry.js');
      await import('/static/js/workspace/plugins.js');
      r.emitPush({json.dumps(push)}); }})()""")
    page.wait_for(f"document.querySelector('{SEL}')?.dataset.pictureState === 'shown'", what="the picture shown")
    got = _look(page)
    caption = push["card"]["pictures"][0]["caption"]
    assert got["n"] == 1 and got["src"] == PIC and got["alt"] == caption and got["loaded"], got
    _plain(got)
    # the reply's width at most, never scaled past its own size
    assert got["w"] <= got["colW"] + 0.5 and got["w"] <= got["natural"] + 0.5, got
    assert_clean(page, "the chat with a posted picture")


def test_a_click_opens_it_full_size_and_esc_or_a_click_closes_it(page, base_url):
    _open(page, base_url, more=_history(PIC))
    page.wait_for(f"document.querySelector('{SEL}')?.dataset.pictureState === 'shown'", what="the picture shown")
    page.evaluate(f"document.querySelector('{SEL}').scrollIntoView({{block: 'center'}})")
    page.settle()
    box = page.evaluate(f"""(() => {{ const r = document.querySelector('{SEL} button').getBoundingClientRect();
      return [r.left + r.width / 2, r.top + r.height / 2]; }})()""")
    page.click(*box)
    page.wait_for("!!document.querySelector('.wsx-pic-full img')?.complete", what="the full-size picture")
    full = page.evaluate("""(() => {
      const d = document.querySelector('.wsx-pic-full'), img = d.querySelector('img'), cs = getComputedStyle(img);
      const r = { width: img.getBoundingClientRect().width - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight) };
      return { role: d.getAttribute('role'), label: d.getAttribute('aria-label'), alt: img.alt,
               caption: (d.querySelector('figcaption') || {}).textContent, w: r.width, natural: img.naturalWidth,
               focus: document.activeElement === d, vw: innerWidth, ground: cs.backgroundColor };
    })()""")
    assert full["role"] == "dialog" and full["label"] == CAPTION and full["alt"] == CAPTION, full
    assert full["caption"] == CAPTION and full["focus"], full
    assert full["ground"] == "rgb(12, 12, 12)", full     # the ground it was drawn for, not the page behind the scrim
    # full size: its own width when the window has room (1080 px picture in a 1440 px window)
    assert abs(full["w"] - full["natural"]) < 1, full
    if SHOTS:
        page.settle(0.5)                               # (past its fade-in)
        screenshot(page, "picture_full_1440.png")
    page.press("Escape", code="Escape", vk=27)
    page.wait_for("!document.querySelector('.wsx-pic-full')", what="Esc closes it")
    assert page.evaluate(f"document.activeElement === document.querySelector('{SEL} button')"), "focus came back"
    page.click(*box)
    page.wait_for("!!document.querySelector('.wsx-pic-full')", what="opened again")
    page.click(20, 20)
    page.wait_for("!document.querySelector('.wsx-pic-full')", what="a click closes it")
    assert_clean(page, "the full-size picture")


@pytest.mark.parametrize("size", [(1440, 900), (1920, 1080)])
def test_the_picture_is_there_again_after_a_reload(page, base_url, size):
    _open(page, base_url, more=_history(PIC), size=size)
    page.wait_for(f"document.querySelector('{SEL}')?.dataset.pictureState === 'shown'", what="the picture, reloaded")
    got = _look(page)
    assert got["n"] == 1 and got["src"] == PIC and got["alt"] == CAPTION and got["loaded"], got
    _plain(got)
    # the reference chat's order on a reload: the question, the step lines, the picture, then Opus's words
    order = page.evaluate(f"""(() => {{
      const pic = document.querySelector('{SEL}'), cc = document.getElementById('cc'), kids = [...cc.children];
      const at = kids.indexOf(pic);
      const before = kids.slice(0, at).reverse().find((k) => k.offsetParent !== null);
      const after = kids.slice(at + 1).find((k) => k.offsetParent !== null);
      const asked = [...cc.querySelectorAll('.im.user')].at(-1);
      return {{ before: before && before.innerText.slice(0, 80), after: after && after.innerText.slice(0, 80),
               askedFirst: !!(asked && (asked.compareDocumentPosition(pic) & Node.DOCUMENT_POSITION_FOLLOWING)) }};
    }})()""")
    assert order["askedFirst"], order
    assert "Drew the spread" in (order["before"] or "") or "steps" in (order["before"] or "").lower(), order
    assert (order["after"] or "").startswith("Nothing is near the limit"), order
    if SHOTS:
        page.evaluate(f"document.querySelector('{SEL}').scrollIntoView({{block: 'center'}})")
        page.settle(0.6)
        screenshot(page, f"picture_reply_{size[0]}.png")
    assert_clean(page, "the reloaded conversation with a picture")


def test_a_picture_that_cannot_be_loaded_says_so_quietly(page, base_url):
    _open(page, base_url, more=_history(MISSING))
    page.wait_for(f"document.querySelector('{SEL}')?.dataset.pictureState === 'failed'", what="the failed state")
    got = page.evaluate(f"""(() => {{
      const el = document.querySelector('{SEL}'), p = el.querySelector('.wsx-pic-failed'), cs = getComputedStyle(p);
      const ecs = getComputedStyle(el);
      return {{ text: el.innerText.trim(), img: el.querySelectorAll('img').length, color: cs.color, size: cs.fontSize,
               bg: ecs.backgroundColor, shadow: ecs.boxShadow, h: el.getBoundingClientRect().height }};
    }})()""")
    assert got["text"] == "The picture could not be loaded." and got["img"] == 0, got
    # one faint line: no box, no red
    assert got["bg"] in ("rgba(0, 0, 0, 0)", "transparent") and got["shadow"] == "none" and got["h"] < 30, got
    r, g, b = [float(x) for x in re.findall(r"[\d.]+", got["color"])[:3]]
    assert not (r > 150 and g < 100 and b < 100), got
    if SHOTS:
        page.evaluate(f"document.querySelector('{SEL}').scrollIntoView({{block: 'center'}})")
        page.settle(0.4)
        screenshot(page, "picture_failed_1440.png")
    assert not page.page_errors and not page.console_errors, (page.page_errors, page.console_errors)
    # the one failed request is the picture itself
    assert all(MISSING in f for f in page.failed_requests), page.failed_requests
