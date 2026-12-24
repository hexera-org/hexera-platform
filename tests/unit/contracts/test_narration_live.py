# Responsibility: Verify the live narration's numbers and decisions: counts read from the mesher's own log, a moving count said again with the plan's estimate, the CFD plan and the review said in plain words, and counted passes.
from __future__ import annotations

import asyncio

from meshpipeline.contracts import mesh_progress
from meshpipeline.contracts import narration as N


class _Rec:
    def __init__(self):
        self.said: list[dict] = []
        self.stages: list[tuple] = []

    async def anarrate(self, kind, text, *, n=None, of=None, unit="", op_id=""):
        self.said.append({"kind": kind, "text": text, "n": n, "of": of, "unit": unit, "op_id": op_id})

    async def amesh_stage(self, key, label, op_id=""):
        self.stages.append((key, label, op_id))

    async def arationale(self, conclusion, because=""):
        pass


def test_the_mesher_log_gives_a_live_count_and_only_a_real_one(tmp_path):
    from meshpipeline.engines.mesher_stage import read_stage
    (tmp_path / "snappyHexMesh_1.log").write_text(
        "Refinement phase\nMesh : cells:120000 faces:300000\nMesh : cells:845000 faces:2000000\n")
    got = read_stage(tmp_path)
    assert got["key"] == "castellating" and got["n"] == 845000
    (tmp_path / "snappyHexMesh_1.log").write_text("Refinement phase\nnothing counted yet\n")
    assert "n" not in read_stage(tmp_path)


def test_a_count_that_moves_on_the_same_stage_is_said_again_with_the_plans_estimate():
    rec = _Rec()

    async def go():
        sink = mesh_progress.publishing_sink(rec, asyncio.get_running_loop(), op_prefix="p", of=1900000,
                                             unit="elements")

        def remote():
            with mesh_progress.relaying(sink):
                mesh_progress.report({"key": "volume", "label": "filling the solid with elements"})
                mesh_progress.report({"key": "volume", "label": "x", "n": 400000})
                mesh_progress.report({"key": "volume", "label": "x", "n": 400000})        # unchanged: dropped
                mesh_progress.report({"key": "volume", "label": "x", "n": 1230000})
        await asyncio.to_thread(remote)
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert [k for k, _, _ in rec.stages] == ["volume"]                     # one stage, said once
    assert [(s["n"], s["of"], s["unit"]) for s in rec.said] == [
        (None, None, ""), (400000, 1900000, "elements"), (1230000, 1900000, "elements")]
    assert len({s["op_id"] for s in rec.said}) == 3


def test_the_mesher_s_stages_are_said_in_the_order_it_did_them():
    """A quick build names several stages between two looks at its log, and each line waits for the run's ownership to be
    checked: said side by side, "Curving the elements" and "Writing the solver files" stood before "Meshing the surfaces" (23 Dec)."""
    keys = ["edges", "surface", "volume", "curving", "writing"]
    order: list[tuple] = []

    class Slow(_Rec):
        """Its check takes longest for the first line and least for the last."""

        def __init__(self):
            super().__init__()
            self.wait = 0.05

        async def _checked(self):
            self.wait, now = self.wait * 0.6, self.wait
            await asyncio.sleep(now)

        async def anarrate(self, kind, text, **k):
            await self._checked()
            order.append(("line", text))

        async def amesh_stage(self, key, label, op_id=""):
            await self._checked()
            order.append(("stage", key))

    async def go():
        sink = mesh_progress.publishing_sink(Slow(), asyncio.get_running_loop(), op_prefix="p")

        def remote():
            with mesh_progress.relaying(sink):
                for k in keys:
                    mesh_progress.report({"key": k, "label": k})
                mesh_progress.settle()
        await asyncio.to_thread(remote)
    asyncio.run(go())
    assert order == [x for k in keys for x in (("stage", k), ("line", N.stage_words(k)[1]))]


def test_a_line_that_cannot_be_said_does_not_hold_the_next():
    class Lost(_Rec):
        async def amesh_stage(self, key, label, op_id=""):
            if key == "edges":
                raise RuntimeError("the stream is away")
            await super().amesh_stage(key, label, op_id)
    rec = Lost()

    async def go():
        sink = mesh_progress.publishing_sink(rec, asyncio.get_running_loop(), op_prefix="p")

        def remote():
            with mesh_progress.relaying(sink):
                mesh_progress.report({"key": "edges", "label": "edges"})
                mesh_progress.report({"key": "surface", "label": "surface"})
                mesh_progress.settle()
        await asyncio.to_thread(remote)
    asyncio.run(go())
    assert [k for k, _, _ in rec.stages] == ["surface"] and [s["text"] for s in rec.said] == [N.stage_words(k)[1] for k in ("edges", "surface")]


def test_the_review_line_counts_the_points_never_a_key_a_failure_title_or_a_promised_pass():
    # dev-areen tee, 3 Dec: "The review asked for one more pass, to fix: near wall layers generated." - a key as words,
    # and a pass that never ran; the criterion's concern is its failure title, which a milder finding contradicts
    assert N.review_line(passed=True) == "The review checked the mesh against your brief, and it passes."
    line = N.review_line(passed=False, failed_axes=("boundary_layers", "wall_resolution"),
                         rebuild_axes=("boundary_layers",))
    assert line == "The review found one point to fix."
    many = N.review_line(passed=False, failed_axes=("a_b", "c_d", "e_f", "g_h", "i_j"))
    assert many == "The review noted 5 points; the result lists them." and not N.leaks(many)


def test_the_review_verdict_is_said_on_the_live_line():
    from meshpipeline.contracts import rationale
    rec = _Rec()
    asyncio.run(rationale.areviewer_verdict(rec, passed=True))
    assert rec.said and rec.said[0]["kind"] == "say" and rec.said[0]["text"].endswith("it passes.")


def test_a_count_past_its_estimate_stops_claiming_a_fraction():
    """A mesh CAN come out bigger than its plan (a thin plate's layers). Past the estimate the row
    says the count it measured and nothing else - never "150% of about 1.9M"."""
    rec = _Rec()

    async def go():
        sink = mesh_progress.publishing_sink(rec, asyncio.get_running_loop(), op_prefix="p",
                                             of=1_900_000, unit="cells")

        def remote():
            with mesh_progress.relaying(sink):
                mesh_progress.report({"key": "layers", "label": "adding wall layers", "n": 1_220_000})
                mesh_progress.report({"key": "layers", "label": "x", "n": 1_900_000})   # exactly at it
                mesh_progress.report({"key": "layers", "label": "x", "n": 2_900_000})   # past it
        await asyncio.to_thread(remote)
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert [(s["n"], s["of"], s["unit"]) for s in rec.said] == [
        (1_220_000, 1_900_000, "cells"), (1_900_000, 1_900_000, "cells"), (2_900_000, None, "cells")]


def test_with_no_estimate_the_count_keeps_its_noun_and_claims_nothing():
    rec = _Rec()

    async def go():
        sink = mesh_progress.publishing_sink(rec, asyncio.get_running_loop(), op_prefix="p",
                                             unit="elements")

        def remote():
            with mesh_progress.relaying(sink):
                mesh_progress.report({"key": "volume", "label": "filling the solid", "n": 185_067})
        await asyncio.to_thread(remote)
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert [(s["n"], s["of"], s["unit"]) for s in rec.said] == [(185_067, None, "elements")]


def test_the_built_count_is_said_in_the_routes_own_word():
    # dev-areen job 735f7acb (4 Dec): a shell mesh was said "Mesh built: 1,344 cells." while its review said shell
    # elements - the count now travels with its word
    from meshpipeline.events import meshed
    assert N.count_noun({"cells": 1344, "min_sicn": 0.4, "fea": {"shell": True}}) == "shell elements"
    assert N.count_noun({"cells": 90000, "min_sicn": 0.3, "fea": {}}) == "elements"
    assert N.count_noun({"cells": 2_100_000, "max_non_ortho": 61.0}) == "cells"
    assert N.count_noun(None) == "cells"
    assert meshed("executor", 1344, "shell elements").data == {"cells": 1344, "unit": "shell elements"}
    assert meshed("builder", 3488033).data == {"cells": 3488033}
