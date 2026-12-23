# Responsibility: Verify the family fix of shared dev a4bc4847 (20 Dec: a "coarse, medium and fine" turn took ~3 min with
#   Opus unsure "whether the op field wants an object rather than a plain string"): a lead tool's build commands are
#   read in one place (engineer/ws_tools/_commands) - the shapes that say one command only are read flat, anything else
#   is refused BEFORE the family's count probe runs, with the exact shape and an example - and propose_family,
#   fix_family and study_round hand the service flat commands.
from __future__ import annotations

from types import SimpleNamespace

import pytest

from meshpipeline.engineer import tools as TL
from meshpipeline.engineer import ws_registry as R
from meshpipeline.engineer.ws_tools import _commands as CMD

SIZE = {"op": "size", "where": ["all"], "size_mm": 2.5}


@pytest.mark.parametrize("given", [
    SIZE,
    {"op": {"size": {"where": ["all"], "size_mm": 2.5}}},
    {"op": {"name": "size", "where": ["all"], "size_mm": 2.5}},
    {"op": {"op": "set_size", "where": ["all"], "size_mm": 2.5}},
    {"op": "size", "args": {"where": ["all"], "size_mm": 2.5}},
    {"op": "set_size", "where": "all", "size_mm": "2.5"},
    {"tool": "set_size", "args": {"where": ["all"], "size_mm": 2.5}},
], ids=["flat", "op-keyed-object", "op-object-with-name", "op-object-with-op", "nested-args", "set_-and-text",
        "tool-call"])
def test_a_shape_that_says_one_command_is_read_flat(given):
    assert CMD.read([given]) == ([SIZE], "")


def test_a_flat_command_goes_through_as_it_is():
    cmds = [{"id": "C3", "op": "layers", "where": ["all"], "count": 5, "first_mm": 0.02, "note": "kept"},
            {"op": "set_automatic_refinement", "on": True}]
    got, bad = CMD.read(cmds)
    assert bad == "" and got == [cmds[0], {"op": "auto_refinement", "on": True}]


@pytest.mark.parametrize("given, says", [
    ({"op": {"where": ["all"], "size_mm": 2.5, "growth": 1.2}}, "op is an object; it is the command's name as a "
                                                               "plain string"),
    ({"op": "sizes", "size_mm": 2.5}, '"sizes" is not a command\'s op'),
    ({"where": ["all"], "size_mm": 2.5}, "it has no op"),
    ({"op": "layers", "where": ["all"], "count": "five"}, 'count must be an integer, not the text "five"'),
    ("size 2.5", 'it is "size 2.5", not an object'),
])
def test_anything_else_is_refused_with_the_shape_and_an_example(given, says):
    got, bad = CMD.read([SIZE, given], "commands")
    assert got == []
    assert bad.startswith("commands[1] was not read: " + says)
    assert '{"op": "size", "where": ["all"], "size_mm": 2.5}' in bad or '{"op": "layers"' in bad
    assert "op a plain string" in bad


def test_the_refusal_shows_the_example_of_the_op_it_was_about():
    _got, bad = CMD.read([{"op": "layers", "where": ["all"], "count": [5]}])
    assert '{"op": "layers", "where": ["all"], "count": 5, "first_mm": 0.02, "growth": 1.2}' in bad


def _session():
    return SimpleNamespace(session_id="sid-fam", role="lead", t={"mode": "talk"}, brief=None)


async def test_propose_family_hands_the_service_flat_commands(monkeypatch):
    R.load_all()
    from meshpipeline.application import version_service as VS
    from meshpipeline.engineer.ws_tools import versions as V
    seen = {}

    async def fake(session_id, **kw):
        seen.update(kw)
        raise VS.VersionError("stop here")
    monkeypatch.setattr(VS, "propose_family", fake)
    got = await V.propose_family(_session(), {"ratio": 1.3, "cells": 200000, "commands": [
        {"op": {"size": {"where": ["all"], "size_mm": 2.5}}}, {"op": "growth", "args": {"rate": 1.3}}]})
    assert got == {"error": "stop here"}
    assert seen["commands"] == [SIZE, {"op": "growth", "rate": 1.3}]


async def test_propose_family_refuses_an_unreadable_command_before_the_service_or_its_probe(monkeypatch):
    from meshpipeline.application import version_service as VS
    from meshpipeline.engineer.ws_tools import versions as V
    called = []

    async def fake(session_id, **kw):
        called.append(kw)
        return {}
    monkeypatch.setattr(VS, "propose_family", fake)
    got = await V.propose_family(_session(), {"ratio": 1.3, "cells": 200000,
                                              "commands": [{"op": {"where": ["all"], "size_mm": 2.5}}]})
    assert called == []
    assert got["error"].startswith("commands[0] was not read: op is an object")
    assert '{"op": "size", "where": ["all"], "size_mm": 2.5}' in got["error"]


async def test_fix_family_hands_the_service_flat_fix_commands(monkeypatch):
    from meshpipeline.application import study_lead as LEAD
    from meshpipeline.application import version_service as VS
    from meshpipeline.engineer.ws_tools import versions as V
    seen = {}
    monkeypatch.setattr(LEAD, "current_study", lambda sid, study=None, kind=None: {"id": "st1"})

    async def briefs(sid, study_id, roles, fix, notes=None, remove=None):
        seen["fix"] = fix
        raise VS.VersionError("stop here")
    monkeypatch.setattr(VS, "family_fix_briefs", briefs)
    got = await V.fix_family(_session(), {"roles": ["fine"], "why": "w",
                                          "fix": [{"op": "size", "args": {"where": ["E7"], "size_mm": 0.4}}]})
    assert got == {"error": "stop here"}
    assert seen["fix"] == [{"op": "size", "where": ["E7"], "size_mm": 0.4}]
    bad = await V.fix_family(_session(), {"roles": ["fine"], "why": "w", "fix": [{"op": {"growth": 1.2}}]})
    assert bad["error"].startswith("fix[0] was not read")


def test_study_round_and_propose_study_read_each_point_s_commands():
    from meshpipeline.engineer.ws_tools import study_lead as SL
    points, bad, kept = SL._points(_session(), [{"commands": [{"op": {"size": {"where": ["all"], "size_mm": 3}}}], "parent": 9}])
    assert bad == "" and points == [{"commands": [{"op": "size", "where": ["all"], "size_mm": 3}], "parent": 9}]
    assert not kept                     # (the user set nothing in this one)
    _p, bad, _kept = SL._points(_session(), [{"commands": [SIZE]}, {"commands": [{"op": "nope"}]}])
    assert bad.startswith('points[1].commands[0] was not read: "nope" is not a command\'s op')


def test_propose_family_points_at_where_commands_are_shown():
    """look_build shows no commands; look_record (a build's settings) and look_plan (the commands now) do."""
    from meshpipeline.engineer.ws_tools import versions as V
    text = V.PROPOSE_FAMILY["function"]["parameters"]["properties"]["commands"]["description"]
    assert "look_build" not in text and "look_record" in text and "look_plan" in text
    example = TL.example_of(V.PROPOSE_FAMILY)
    assert all(isinstance(c["op"], str) for c in example["commands"])
