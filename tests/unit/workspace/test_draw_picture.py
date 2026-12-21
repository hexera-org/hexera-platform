# Responsibility: Verify Opus's own pictures in the chat (engineer/ws_tools/pictures, brief item 6 after Areen's
#   feedback point 5): the two tools are offered only when OPUS_PICTURES is on, with words that keep them rare and
#   every number from the data; draw_picture copies this session's record (builds, studies, CAD facts and edges, the
#   chosen builds' surfaces and spreads) into a jailed run of Opus's code and gives the pictures back to Opus to look at;
#   its errors and missing data come back as words; post_picture keeps the one picked and sends it to the chat as a
#   `picture` card (an image and its caption, no rows, no buttons) the history keeps; the route serves it; nothing
#   runs where the jail is not available.
# Boundaries: no database and no model: the in-memory ledger, a dict for the store, the real jail (skipped where the
#   machine has none). SHOTS_DIR=<dir> keeps a copy of each picture drawn, to look at.
from __future__ import annotations

import asyncio
import base64
import copy
import importlib
import json
import os
import sys
from pathlib import Path

import pytest
from tests.unit.workspace import picture_data as D

from meshpipeline.contracts.workspace import Card
from meshpipeline.sandbox import picture_jail as J

MOD = "meshpipeline.engineer.ws_tools.pictures"
HAVE, WHY = J.available()
jailed = pytest.mark.skipif(not HAVE, reason=f"the picture jail is not available here: {WHY}")


def _load(monkeypatch, on: bool, jail: tuple[bool, str] = (True, "")):
    """The module loaded afresh with the switch on or off; `jail` is what this machine's self-test says (the tools are
    offered only when both agree: test_pictures_gate.py). The jailed tests below run only where it really holds."""
    monkeypatch.setattr(J, "available", lambda: jail)
    if on:
        monkeypatch.setenv("OPUS_PICTURES", "1")
    else:
        monkeypatch.delenv("OPUS_PICTURES", raising=False)
    monkeypatch.delitem(sys.modules, MOD, raising=False)
    return importlib.import_module(MOD)


class _Env:
    def __init__(self, mod, cards, kept, copied):
        self.mod, self.cards, self.kept, self.copied = mod, cards, kept, copied

    def call(self, tool, **args):
        from tests.unit.workspace.conftest import FakeSession
        return asyncio.run(getattr(self.mod, tool)(FakeSession(session_id="s_pic"), args))


@pytest.fixture
def env(fake_ledger, registry_snapshot, monkeypatch):
    fake_ledger.rows["s_pic"] = {b["number"]: copy.deepcopy(b) for b in D.BUILDS}
    fake_ledger.top["s_pic"] = max(fake_ledger.rows["s_pic"])
    mod = _load(monkeypatch, True)
    mod._drawn.clear()
    cards, kept, copied = [], {}, []

    def emit_card(sid, card):
        Card.model_validate(card)
        cards.append((sid, card))

    async def surface(build):
        return D.surface() if build["number"] == 1 else None

    async def spreads(build):
        got = D.spreads_of(build)
        return got if got["measures"] else None

    def check_file(sid, name):
        return json.dumps(D.skin()).encode() if name == "skin.json" else None

    real_record = mod.record

    async def record(sid, builds, wanted):
        data, notes = await real_record(sid, builds, wanted)
        copied.append((sorted(data), notes))
        return data, notes

    from meshpipeline.application import chat_pictures

    def put(sid, name, png):
        kept[(sid, name)] = png
        return chat_pictures.url(sid, name)

    monkeypatch.setattr(registry_snapshot, "emit_card", emit_card)
    monkeypatch.setattr(mod, "_surface", surface)
    monkeypatch.setattr(mod, "_spreads", spreads)
    monkeypatch.setattr(mod, "_check_file", check_file)
    monkeypatch.setattr(mod, "_studies", lambda sid: [copy.deepcopy(D.STUDY)])
    monkeypatch.setattr(mod, "record", record)
    monkeypatch.setattr(chat_pictures, "put", put)
    return _Env(mod, cards, kept, copied)


def _shot(png: bytes, name: str) -> None:
    shots = os.environ.get("SHOTS_DIR")
    if shots:
        Path(shots).mkdir(parents=True, exist_ok=True)
        (Path(shots) / name).write_bytes(png)


# ------------------------------------------------------------------------------------------------ the switch
def test_off_unless_the_switch_is_on(registry_snapshot, monkeypatch):
    registry_snapshot._tools.pop("draw_picture", None)
    registry_snapshot._tools.pop("post_picture", None)
    _load(monkeypatch, False)
    assert registry_snapshot.registered("draw_picture") is None and registry_snapshot.registered("post_picture") is None
    assert "draw_picture" not in registry_snapshot.prompt_text("lead")
    _load(monkeypatch, True)
    for name in ("draw_picture", "post_picture"):
        got = registry_snapshot.registered(name)
        assert got is not None and got.roles == frozenset({"lead"})
    assert "draw_picture" not in registry_snapshot.prompt_text("worker")


def test_the_words_keep_it_rare_and_every_number_from_the_data(env, registry_snapshot):
    draw = registry_snapshot.registered("draw_picture").spec["function"]["description"]
    post = registry_snapshot.registered("post_picture").spec["function"]["description"]
    assert "ONLY when a picture would help" in draw and "Most replies need none" in draw
    assert "MUST COME FROM THAT DATA" in draw and "look at them" in draw
    assert "every number in the caption must be one the picture's data holds" in post
    prompt = registry_snapshot.prompt_text("lead")
    assert "most replies have none, never more than one" in prompt and "comes from the data" in prompt


# ------------------------------------------------------------------------------------------------ draw, look, post
@jailed
def test_draw_gives_the_pictures_back_to_opus_then_post_puts_one_in_the_reply(env):
    code = """
import matplotlib.pyplot as plt
s = hexera.spreads(1)
m = next(x for x in s['measures'] if x['measure'] == 'scaled_jacobian')
fig, ax = plt.subplots(figsize=(8, 4.5)); hexera.style(fig)
ax.bar([b['from'] for b in m['bins']], [b['count'] for b in m['bins']], width=[b['to'] - b['from'] for b in m['bins']],
       align='edge', color=[hexera.THEME['past' if b['band'] == 'past' else 'ok'] for b in m['bins']])
ax.axvline(m['limit'], color=hexera.THEME['ink'], ls='--', lw=1)
ax.set_title(f"{m['label']} of build #1: {m['past']} below {m['limit']}", loc='left')
hexera.save(fig)
print(m['past'], len(hexera.builds()), hexera.studies()[0]['name'])
"""
    got, urls = env.call("draw_picture", code=code, builds=[1])
    assert "error" not in got, got
    assert got["printed"].strip() == f"14 {len(D.BUILDS)} {D.STUDY['name']}"
    (pid,) = got["pictures"]
    assert pid.startswith("p-") and len(urls) == 1 and urls[0].startswith("data:image/png;base64,")
    _shot(base64.b64decode(urls[0].split(",", 1)[1]), "draw_histogram.png")
    files, notes = env.copied[-1]
    assert files == ["b1/spreads.json", "b1/surface.json", "builds.json", "skin.json", "studies.json"] and not notes
    assert not env.cards                                       # drawing alone shows nothing to the user
    out = env.call("post_picture", picture=pid, caption="Element shape of #1: 14 below the 0.1 limit")
    assert out["url"] == f"/api/v1/parts/s_pic/pictures/{pid}.png"
    (sid, card), = env.cards
    assert sid == "s_pic" and card == {
        "kind": "picture", "ref": 1, "title": "Element shape of #1: 14 below the 0.1 limit", "rows": [], "more": 0,
        "buttons": [], "pictures": [{"url": out["url"], "caption": "Element shape of #1: 14 below the 0.1 limit"}]}
    assert env.kept[("s_pic", pid)].startswith(J.PNG)
    from meshpipeline.application.chat_extras import clean_card
    assert clean_card(card)["pictures"] == card["pictures"] and clean_card(card)["kind"] == "picture"


@jailed
def test_a_render_of_the_mesh_with_its_bad_spots_and_a_closeup_against_the_cad(env):
    code = """
import io, numpy as np, matplotlib.pyplot as plt
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
m = hexera.mesh(1); w = hexera.worst(1, 'scaled_jacobian')
fig = plt.figure(figsize=(9, 5)); hexera.style(fig)
ax = fig.add_subplot(1, 2, 1, projection='3d'); ax.set_facecolor(hexera.THEME['background']); ax.set_axis_off()
tri = m['points'][m['triangles']]
ax.add_collection3d(Poly3DCollection(tri, facecolor=hexera.THEME['stone'], edgecolor='#3a3a36', linewidths=0.2))
ax.scatter(w[:, 0], w[:, 1], w[:, 2], color=hexera.THEME['past'], s=14, depthshade=False)
lo, hi = m['points'].min(0), m['points'].max(0); ax.set_xlim(lo[0], hi[0]); ax.set_ylim(lo[1], hi[1]); ax.set_zlim(lo[2], hi[2])
ax.set_box_aspect(hi - lo); ax.view_init(18, 20)
ax2 = fig.add_subplot(1, 2, 2); ax2.set_axis_off()
ax2.imshow(plt.imread(io.BytesIO(hexera.closeup_png(1, w[0, :3], 5.0, ring_mm=1.0)), format='png'))
fig.suptitle(f"Build #1: the {len(w)} worst elements, the worst ({w[0, 3]:.3f}) close up", color=hexera.THEME['ink'])
hexera.save(fig)
"""
    got, urls = env.call("draw_picture", code=code, builds=[1])
    assert "error" not in got and len(urls) == 1, got
    _shot(base64.b64decode(urls[0].split(",", 1)[1]), "draw_render_closeup.png")


@jailed
def test_a_study_trend_from_the_ledger_alone(env):
    code = """
import matplotlib.pyplot as plt
st = [b for b in hexera.builds() if b.get('study_id') == 'st_7']
x = [b['facts']['cells'] for b in st]; y = [b['facts']['worst_shape'] for b in st]
fig, ax = plt.subplots(figsize=(8, 4.5)); hexera.style(fig)
ax.plot(x, y, color=hexera.THEME['stone'], marker='o'); ax.set_xscale('log')
for b, xx, yy in zip(st, x, y): ax.annotate(f"#{b['number']}", (xx, yy), color=hexera.THEME['muted'])
ax.set_xlabel('cells'); ax.set_ylabel('worst shape')
hexera.save(fig)
"""
    got, urls = env.call("draw_picture", code=code)
    assert "error" not in got and len(urls) == 1, got
    _shot(base64.b64decode(urls[0].split(",", 1)[1]), "draw_study.png")
    files, _notes = env.copied[-1]
    assert "b2/surface.json" not in files          # no build named: only the newest delivered one is copied (#9)


@jailed
def test_the_codes_own_error_and_the_missing_data_come_back_as_words(env):
    got, urls = env.call("draw_picture", code="m = hexera.mesh(2)\nprint(m)\nm['points']", builds=[2, 10, 99])
    assert urls == [] and got["pictures"] == []
    assert got["printed"].strip() == "None" and "TypeError" in got["error"]
    assert set(got["not_in_the_data"]) == {"build #2 has no stored mesh surface", "build #10 has no mesh (Building)",
                                           "no build #99"}


def test_refusals(env, monkeypatch):
    assert "write the code" in env.call("draw_picture", code="  ")["refused"]
    assert "no picture by that id" in env.call("post_picture", picture="p-0000000000000000", caption="x")["refused"]
    env.mod._drawn["s_pic"] = {"p-1111111111111111": (__import__("time").time(), J.PNG + b"x", [1])}
    assert "short caption" in env.call("post_picture", picture="p-1111111111111111", caption=" ")["refused"]
    assert not env.cards


def test_nothing_runs_where_the_jail_is_not_available(env, monkeypatch):
    monkeypatch.setattr(J, "available", lambda: (False, "no Landlock"))
    ran = []
    monkeypatch.setattr(J, "run", lambda *a, **k: ran.append(1))
    got = env.call("draw_picture", code="print(1)")
    assert got == {"refused": "pictures cannot be drawn on this machine; answer in words"} and not ran


# ------------------------------------------------------------------------------------------------ storage
def test_the_kept_name_is_never_a_path():
    from meshpipeline.application import chat_pictures as CP
    assert CP.key("s1", "p-0123456789abcdef") == "sessions/s1/chat_pictures/p-0123456789abcdef.png"
    for bad in ("../../x", "p-XYZ", "p-0123456789abcdef/../../a", ""):
        with pytest.raises(ValueError):
            CP.key("s1", bad)
