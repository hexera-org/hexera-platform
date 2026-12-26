# Responsibility: WHAT A CHANGE ASKED ON A KEPT ROUTE IS, AND WHAT IS SAID OF IT (split out of api/v1/simulation.py and
#   application/change_request.py, text unchanged): the facts a change request or a second look on a delivered mesh is
#   said from (_change_facts, ChangeFacts), the plain sentence (plain_reply), the card's rows (card_rows), two changes on
#   one card as one request (joined_bodies) and the person's side as the conversation keeps it (said_in_chat); and the
#   data wrappers change_told, asks_change_words and joined_bodies_of over them.
# Owns: _change_facts, ChangeFacts and the sentences said of it, and the wrappers.
# Boundaries: _change_facts reads the session's face map only when marks come with a session (face_pick.current), then
#   _facts_of says the rest from the tied marks; the wrappers send no mark (change_told) or marks already tied
#   (marks_told), so they read nothing: pure. api/v1/simulation and application/change_request import these
#   names back, so every caller keeps its address.
"""The facts a change asked on a delivered mesh is said from, and what is said of it (see api/v1/simulation
._change_request / _second_look and application/change_request)."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import meshpipeline.settings.policy as polcfg

#: what a request is, as the route answers it
KIND_CHANGE = "change"      # a new run with the requirement added
KIND_REVIEW = "review"      # the reviewer looks again at the same mesh (the old dispute path)
KIND_ASK = "ask"            # nothing could be tied to the part: nothing starts, we ask for the spot again
KIND_CANNOT = "cannot"      # every ask is one this kind of mesh cannot make at a spot: nothing starts, said why

#: A CHANGE STARTS ONLY BY ITS CARD'S PROCEED (Areen, 18 Dec): how every reply to one ends before that
ON_THE_CARD = "It's on the card: press Proceed to start it"

SIZE_STEP_FINER = "about half the size the last mesh had there"
SIZE_STEP_COARSER = "about twice the size the last mesh had there"


#: VER-mark23: what a change promises about the rest of the mesh - the part is meshed again as a whole, so the rest
#: can move (c2, 10 Dec: 61 % of the elements went while the reply said "Everything else stays as it was"); the result
#: measures it (engines/mark_measure.elsewhere)
REST_OF_MESH = ("the rest of the mesh is meant to stay as it is, but the whole part is meshed again, so it can move a little; the result will measure it and say if it did")
#: ...and the code sentence that says it (no promise before the run: what moved is measured after it, rule 6)
REST_SAID = "The rest should stay as it is; the result measures it and says if it moved."
#: VER-any2: words read by the new run's own reader into the model (shell, solid, hex, left out, order, analysis...)
READ_BY_RUN = ("their words go to the new run as they are; the run reads them into how the part is meshed (shell, "
               "solid, hex, a body left out, element order, analysis, sizes, counts) and meshes the whole part again; "
               "the result says what came of each thing they asked - done, the next best and why, or not yet and the "
               "way on")
READ_SAID = "The whole part is meshed again, and the result will say what came of each thing you asked."


@dataclass
class ChangeFacts:
    """What the system really did with the request - the reply is written from this and checked against it."""

    kind: str
    words: str
    faces: list[dict] = field(default_factory=list)
    marks: int = 0
    untied: list[int] = field(default_factory=list)
    spots: int = 0
    one_place: bool = False
    flow_cannot_size_a_face: bool = False
    last_run_minutes: int | None = None
    #: "about half the size the last mesh had there" (size_step), "" when the words set no such step
    size_change: str = ""
    #: VER-17: the upload's face list is no longer kept, so the marks could not be tied to faces
    marks_lost: bool = False
    #: VER-mark1: what each mark asks, in mark order: [{"mark": n, "asked": plain words, "where": face labels}]
    each_mark: list[dict] = field(default_factory=list)
    #: VER-mark13: spots marked by a click that this route can only change as their whole face (the face's words)
    whole_face_only: list[str] = field(default_factory=list)
    #: VER-any2: words the quick rules do not read (or that ask the model for more than sizes) go to the new run's
    #: reader, which may change how the whole part is meshed
    read_by_run: bool = False

    def rest(self) -> str:
        """What is said of the rest of the mesh: never promised before the run - the result measures what moved;
        nothing at all when the words go to the run's reader (VER-any3: what they set re-meshes the whole part)."""
        return READ_BY_RUN if self.read_by_run else REST_OF_MESH
    #: VER-mark25: the asks at marks this kind of mesh cannot make at a spot ([{"mark", "asked"}], cannot_here)
    cannot: list[dict] = field(default_factory=list)

    def cannot_words(self) -> str:
        """What cannot be made at a spot, in plain words ("a thinner first layer")."""
        return " or ".join(dict.fromkeys(str(c.get("asked") or "") for c in self.cannot if c.get("asked"))) or \
            "that change"

    def where(self) -> str:
        from meshpipeline.cad.face_map import plain_label
        labels = [plain_label(str(f.get("label") or f.get("id"))) for f in self.faces]
        if not labels:
            return ""
        if len(labels) <= 3:
            return ", ".join(labels)
        return f"{', '.join(labels[:2])} and {len(labels) - 2} more faces"

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "message": {"words": self.words, "faces_picked": [_plain(f) for f in self.faces]},
            "what_happens": {KIND_CHANGE: "the change is on the card and has not started: only the card's Proceed button "
                                          "starts it. The press makes a new run of the same part with their words as a "
                                          "requirement on the faces they marked; " + self.rest(),
                             KIND_ASK: "nothing starts: no mark is on the part, so the reply asks them to mark the spot "
                                       "on the part again",
                             KIND_CANNOT: "nothing starts: this kind of mesh cannot make what they asked at one spot, "
                                          "so no new run is made and their mesh stays as it is",
                             KIND_REVIEW: "a second look at the delivered mesh is on the card and has not started: only "
                                          "the card's Proceed button starts it. It goes to the spots they marked; "
                                          "then it is rebuilt: what the second look finds there is fixed, and if it "
                                          "finds nothing past a limit the mesh is made finer at those spots (about "
                                          "half the size it had there); everything else they asked for is kept"
                             }[self.kind],
            "marks": self.marks,
        }
        if self.kind == KIND_REVIEW:
            out["second_look"] = {"where": self.where() or "where they marked it",
                                  "finer_there_if_nothing_found": bool(self.faces),
                                  "rest_of_mesh": REST_OF_MESH}
        elif self.kind == KIND_CHANGE and self.each_mark:
            # VER-mark1 / VER-mark3: each mark's own ask, on its own place - said mark by mark, never merged
            out["applied"] = [{"mark": m["mark"], "what": m["asked"], "where": m.get("where") or "the spot they marked",
                               "place": "they marked it on the model"} for m in self.each_mark]
            out["rest_of_mesh"] = self.rest()
            out["how"] = ("each mark's ask is aimed at that mark only; the result will say, mark by mark, what was "
                          "measured there before and after, and what moved elsewhere")
        elif self.kind == KIND_CHANGE and self.faces:
            out["applied"] = [{"what": "what their words ask", "where": self.where(),
                               "place": "they marked it on the model"}]
            out["rest_of_mesh"] = self.rest()
            if self.size_change:
                out["size_change_there"] = self.size_change
        elif self.kind == KIND_CHANGE:
            # no spot marked: the words are one more requirement of the new run, placed by the run's own reader
            # from the words (NOTE-2, NOTE-8) - kept, never said as set
            out["kept_for_the_run"] = True
            out["no_marks"] = ("no spot was marked: their words are kept as a requirement of the new run, the run "
                               "places them from the words, and the result will say what came of it")
        if self.marks_lost and self.kind == KIND_REVIEW:
            out["marks_not_used"] = ("the part's list of faces from the upload is no longer kept, so their marks could "
                                     "not be tied to faces: the second look still goes to the marks, but nothing is "
                                     "made finer there unless it finds something - say plainly the marks were not tied")
        elif self.marks_lost:
            out["marks_not_used"] = ("the part's list of faces from the upload is no longer kept, so their marks could "
                                     "not be tied to the part; the change goes ahead from their words alone - say "
                                     "plainly that their marks were not used, and that they can name the place in words "
                                     "if it matters")
        if self.untied:
            out["marks_not_on_the_part"] = {"which": self.untied,
                                            "said": "these marks are on no face of the part (off it, or on a cut "
                                                    "through it), so nothing was set there"}
        if self.one_place and self.spots > 1:
            out["one_place_words_several_spots"] = {
                "spots": self.spots, "done": "the change goes on every spot they marked; say so, and that they can "
                                             "remove a mark and send again if they meant one"}
        if self.whole_face_only:
            out["whole_face_not_only_the_spot"] = {
                "faces": self.whole_face_only,
                "said": "this kind of mesh changes a whole face, not part of one: the whole face their spot is on is "
                        "changed, not only the spot - say so plainly before the run"}
        if self.cannot:
            out["cannot_at_a_spot"] = {
                "what": self.cannot_words(), "marks": [c["mark"] for c in self.cannot],
                "nothing_starts": self.kind == KIND_CANNOT,
                "said": ("this kind of mesh cannot make this at one spot: say so in one plain line; nothing is "
                         "rebuilt for it" if self.kind == KIND_CANNOT else
                         "this kind of mesh cannot make this at one spot: say so in one plain line - the new run "
                         "will not make it, never promise it")}
        if self.flow_cannot_size_a_face:
            out["flow_limit"] = ("this flow mesher cannot size one face on its own; the run will refine what it can "
                                 "there and the result will say what it did")
        if self.last_run_minutes:
            out["last_run_took_minutes"] = self.last_run_minutes
        if self.read_by_run and self.kind == KIND_CHANGE:
            out["read_by_the_run"] = READ_BY_RUN
        out["plain_version_that_is_exactly_right"] = plain_reply(self)
        return out


def _plain(f: Mapping) -> str:
    from meshpipeline.cad.face_map import plain_label
    return plain_label(str(f.get("label") or f.get("id")))



def plain_reply(f: ChangeFacts) -> str:
    """The code sentence said when the model's reply is refused, fails or is slow (VER-12's fallback)."""
    if f.kind == KIND_ASK:
        return ("No part was found under your marks, so nothing has started. A mark placed on the part's own "
                "surface ties the change to it.")
    if f.kind == KIND_REVIEW:
        return _plain_review(f)
    rest = REST_SAID
    if f.kind == KIND_CANNOT:
        return (f"This kind of mesh can't make {f.cannot_words()} at one spot, so nothing has started and your mesh "
                "stays as it is.")
    if f.each_mark:
        parts = [f"mark {m['mark']}: {m['asked']}" + (f" on {m['where']}" if m.get("where") else "")
                 for m in f.each_mark[:6]]
        lead = "This is read into how your part is meshed - " if f.read_by_run else "This is done at your marks only - "
        out = [lead + "; ".join(parts) + ". " + (READ_SAID if f.read_by_run else rest)]
    elif f.faces and f.size_change:
        step = "coarser" if f.size_change == SIZE_STEP_COARSER else "finer"
        # CHAT-new2: what changes, never filler in front of it
        out = [f"{step.capitalize()} on {f.where()} only, {f.size_change}. {rest}"]
    elif f.faces and f.read_by_run:
        out = [f"That is read into how your part is meshed, starting from {f.where()}. {READ_SAID}"]
    elif f.faces:
        out = [f"That change is made on {f.where()} only. {rest}"]
    elif f.read_by_run:
        out = [f"That is read into how your part is meshed. {READ_SAID}"]
    else:
        out = ["That is kept as a requirement of the new run, and the result will say what came of it."]
    if f.marks_lost:
        out.append("Your marks were not used: the part's list of faces from the upload is no longer kept, so the "
                   "change goes from your words alone.")
    if f.untied:
        n = len(f.untied)
        out.append(f"{'One mark is' if n == 1 else f'{n} marks are'} not on the part, so "
                   f"{'it was' if n == 1 else 'they were'} left out.")
    if f.one_place and f.spots > 1:
        out.append(f"You marked {f.spots} separate spots, so it goes on all of them.")
    if f.whole_face_only:
        out.append(f"This kind of mesh can only change a whole face, so {', '.join(f.whole_face_only[:3])} will be "
                   "changed as a whole, not only your spot.")
    if f.cannot:
        out.append(f"This kind of mesh can't make {f.cannot_words()} at one spot, so the new run won't do that part.")
    if f.flow_cannot_size_a_face:
        out.append("This flow mesher can't size one face on its own, so the result will say what it did there.")
    out.append(ON_THE_CARD + (f"; the last run took {f.last_run_minutes} min." if f.last_run_minutes else "."))
    return " ".join(out)


def started_reply(f: ChangeFacts) -> str:
    """What is said once the change's Proceed was pressed and its run has started."""
    took = f" The last run took {f.last_run_minutes} min." if f.last_run_minutes else ""
    if f.kind == KIND_REVIEW:
        return f"Taking the second look now{f' at {f.where()}' if f.faces else ''}, then rebuilding.{took}"
    return f"Making the change now{f' on {f.where()}' if f.faces else ''}.{took}"


def joined_bodies(held: Mapping, new: Mapping) -> dict:
    """THE CHANGES WAITING ON ONE CARD, AS ONE REQUEST (DisputeIn's fields): what the card holds (a change sent, or the
    messages of a run that ended) with what was sent now after it. A mark that leaned on its request's shared words
    carries them itself, so no request's words reach another's marks; the same thing sent twice is there once."""
    flags: list[dict] = []
    words: list[str] = []
    first = held.get("body") or {"comment": "\n".join(_said_with_its_place(n) for n in held.get("notes") or ())}
    for b in (first, new):
        comment = str(b.get("comment") or "").strip()
        marks = [dict(f) for f in b.get("flags") or ()]
        shared = any(not f.get("note") and not f.get("ask") for f in marks)
        for f in marks:
            if comment and not f.get("note") and not f.get("ask"):
                f["note"] = comment[:500]
            if f not in flags:
                flags.append(f)
        if comment and (not shared or len(comment) > 500) and comment not in words:
            words.append(comment)
    return {"flags": flags, "comment": "\n".join(words)[:2000], "mode": "rebuild"}


def _said_with_its_place(note: Mapping) -> str:
    at = ", ".join(str(p.get("label") or p.get("id") or "") for p in note.get("picks") or () if isinstance(p, Mapping))
    words = " ".join(str(note.get("words") or "").split())
    return f"{words} (at {at})" if at else words


def card_rows(f: ChangeFacts) -> list[list[str]]:
    """The change card's rows: what they asked (mark by mark when the marks differ), where, what happens to the rest."""
    if f.each_mark:
        rows = [[f"Mark {m['mark']}", m["asked"] + (f" on {m['where']}" if m.get("where") else "")] for m in f.each_mark[:6]]
    else:
        rows = [["Change", f.words or ("a second look at the marked spots" if f.kind == KIND_REVIEW else "the marked spots")]]
        if f.where():
            rows.append(["Where", f.where()])
    if f.kind == KIND_REVIEW:
        rows.append(["Then", "the mesh is rebuilt, finer there if nothing is past a limit"])
    if f.last_run_minutes:
        rows.append(["Last run", f"{f.last_run_minutes} min"])
    return rows


def _plain_review(f: ChangeFacts) -> str:
    """VER-18: the second look's code sentence - where it looks, what the rebuild does, that the rest is kept."""
    many = f.spots > 1
    if f.faces:
        out = [f"A second look goes to the {'spots' if many else 'spot'} you marked on {f.where()}.",
               f"If nothing there is past a limit, the mesh is rebuilt finer at {'those spots' if many else 'that spot'}"
               ", with everything else you asked for kept."]
    else:
        out = ["A second look goes to the mesh where you marked it, then it is rebuilt, with everything else you "
               "asked for kept."]
    if f.marks_lost:
        out.append("Your marks were not tied to faces: the part's list of faces from the upload is no longer kept, so "
                   "nothing will be made finer there unless the second look finds something.")
    if f.untied:
        n = len(f.untied)
        out.append(f"{'One mark is' if n == 1 else f'{n} marks are'} not on the part, so nothing will be made finer "
                   f"{'there' if n == 1 else 'at them'}.")
    out.append(ON_THE_CARD + (f"; the last run took {f.last_run_minutes} min." if f.last_run_minutes else "."))
    return " ".join(out)


def said_in_chat(comment: Any, *, marks: int, where: str = "") -> str:
    """The person's side of a change request as the conversation keeps it: their words as typed, then one plain
    line for the marks ("2 spots marked: Face 12 · round Ø15 mm"), with the face labels the reply names."""
    words = str(comment or "").strip()
    if not marks:
        return words
    note = f"{marks} spot{'' if marks == 1 else 's'} marked" + (f": {where}" if where else "")
    return f"{words}\n\n{note}" if words else note


def _change_facts(flags: list[dict], comment: str, *, session_id: str, payload: dict, started, ended,
                  review: bool = False, engine: str = ""):
    """VER-10: the marks tied to the upload's own faces, and what will be said about it (application/change_request):
    (the facts, the marks). `review`: a second look (VER-11, VER-18), which starts whatever the marks tie. Reads the
    session's face map from the object store - call it off the event loop."""
    from meshpipeline.application import change_request as CR
    from meshpipeline.application import face_pick

    fm, scale = face_pick.current(session_id) if session_id and flags else (None, 1.0)
    marks = CR.resolve_marks(fm, flags, scale=scale, span_factor=polcfg.VIEWER_FLAG_SPAN_FACTOR)
    return _facts_of(flags, comment, marks, fm is None, payload=payload, started=started, ended=ended, review=review,
                     engine=engine)


def _facts_of(flags: list[dict], comment: str, marks: list, no_map: bool, *, payload: dict, started, ended,
              review: bool = False, engine: str = ""):
    """_change_facts once the marks are tied (`marks`: change_request.resolve_marks's) and whether the session kept no
    face map (`no_map`, fm is None): (the facts, the marks). Pure."""
    from meshpipeline.application import change_request as CR
    from meshpipeline.engines import mesh_requirements as MR
    from meshpipeline.engines.fea_review import FEA_PURPOSE

    faces = CR.faces_of(marks)
    # VER-17: the upload's face list no longer kept - the marks cannot be tied, which is no reason to stop a
    # change the words still ask: it goes ahead from the words, and the reply says the marks were not used
    marks_lost = bool(flags) and no_map
    if review:
        return CR.ChangeFacts(
            kind=CR.KIND_REVIEW, words=" ".join(str(comment or "").split())[:600], faces=faces, marks=len(flags),
            untied=[m.ordinal for m in marks if not m.tied] if not marks_lost else [],
            spots=CR.separate_spots(marks), last_run_minutes=CR.minutes_of(started, ended),
            marks_lost=marks_lost), marks
    from meshpipeline.application import mark_asks as MA

    # (a list of Mappings for for_flags, which only reads it)
    asks = MA.for_flags(list(flags), comment) if flags else []
    # marks on no face of the part start nothing: the reply asks for the spot (VER-10)
    kind = CR.KIND_ASK if flags and not faces and not marks_lost else CR.KIND_CHANGE
    flow = str(payload.get("purpose") or "") != FEA_PURPOSE
    # VER-mark25: a layer or cell-shape ask this kind of mesh cannot make at a spot is said BEFORE the run; when it is
    # all that was asked, nothing is rebuilt
    cannot = CR.cannot_here(asks, engine=engine or str(payload.get("mesh_engine") or ""), flow=flow)
    if kind == CR.KIND_CHANGE and CR.nothing_else_asked(flags, asks, cannot, comment):
        kind = CR.KIND_CANNOT
    cannot_marks = {c["mark"] for c in cannot}
    # VER-mark1: the reply goes mark by mark only when the marks ask different things or carry words or a button of
    # their own; one shared ask over every mark keeps the one sentence for all of them
    own = any(isinstance(f, dict) and (f.get("note") or f.get("ask") or f.get("size_mm")) for f in flags)
    differ = len({MA.plain(a) for a in asks if a is not None}) > 1
    each = [{"mark": m.ordinal, "asked": MA.plain(a),
             "where": ", ".join(CR._plain(f) for f in m.faces[:3])}
            for m, a in zip(marks, asks, strict=False) if a is not None
            and not (m.ordinal in cannot_marks and all(s.get("kind") in CR.BUILT_MESH_KINDS for s in MA.asks_of(a)))
            ] if (own or differ) else []
    whole = CR.spot_whole_face(flags, marks, asks, payload={**payload, **({"mesh_engine": engine} if engine else {})})
    from meshpipeline.application.change_spec import asks_more_than_sizes
    said = " ".join([str(comment or ""), *(str(f.get("note") or "") for f in flags if isinstance(f, dict))])
    # VER-any1 / VER-any2: words the quick rules do not read go to the run's reader, which may change how the part is
    # meshed - the reply says so, and promises nothing of the rest
    read_by_run = kind == CR.KIND_CHANGE and (any(s.get("kind") == "words" for a in asks for s in MA.asks_of(a))
                                              or asks_more_than_sizes(said))
    facts = CR.ChangeFacts(each_mark=each, whole_face_only=whole, cannot=cannot,
        kind=kind, words=" ".join(str(comment or "").split())[:600], faces=faces, marks=len(flags),
        untied=[m.ordinal for m in marks if not m.tied] if faces else [],
        spots=CR.separate_spots(marks), one_place=CR.one_place_words(comment),
        flow_cannot_size_a_face=(bool(faces) and flow and bool(payload.get("mesh_engine"))
                                 and not MR.flow_sizes_picked_faces(str(payload.get("mesh_engine")))),
        last_run_minutes=CR.minutes_of(started, ended), marks_lost=marks_lost, read_by_run=read_by_run,
        # PLAN-fea-36 on a change request: "finer" halves what the delivered mesh had at the marked faces (the FEA
        # solid and shell routes); a flow mesh refines by its own levels, said by the result
        size_change=CR.size_step(comment) if faces and not flow else "")
    return facts, marks

#: the epoch change_told counts a run's times from
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def change_told(comment: Any, payload: Any, created_us: int | None, started_us: int | None, ended_us: int | None,
                review: bool = False, engine: str = "") -> dict:
    """_change_facts of a request with no mark (the Changes box's words alone) on a run whose created_at, started_at and
    ended_at are given in microseconds since the epoch (None: the column is empty; the run began when it was sent, else
    when a worker took it, as api/v1/send_back._run_start reads it), as the route reads the facts: {"kind", "faces",
    "untied", "last_run_minutes", "where" (ChangeFacts.where), "told" (ChangeFacts.as_dict, the plain sentence in it),
    "rows" (card_rows: the card's rows), "said" (said_in_chat: the person's side as the conversation keeps it)}.
    `review`: the second look's facts."""
    def at(us):
        return None if us is None else _EPOCH + timedelta(microseconds=us)

    created, started, ended = at(created_us), at(started_us), at(ended_us)
    facts, _marks = _change_facts([], comment, session_id="", payload=payload, started=created or started,
                                  ended=ended, review=review, engine=engine)
    where = facts.where()
    return {"kind": facts.kind, "faces": facts.faces, "untied": facts.untied,
            "last_run_minutes": facts.last_run_minutes, "where": where, "told": facts.as_dict(),
            "rows": card_rows(facts), "said": said_in_chat(comment, marks=0, where=where)}


def marks_told(flags: Any, comment: Any, marks: Any, lost: Any, payload: Any, created_us: int | None,
               started_us: int | None, ended_us: int | None, review: bool = False, final_result: Any = None) -> dict:
    """_change_facts of a request with marks once they are tied: `flags` as the route dumps them, `marks` each mark's
    faces in mark order as change_request.resolve_marks tied them ([{id, label, sig}], [] for a mark on no face of the
    part: face_reads.tied_data's marks), `lost` whether the session kept no face map (fm is None), the run's times as
    change_told takes them and its final result (change_request.delivered_engine reads the engine that delivered it;
    a second look reads none). The same dict as change_told, the person's side said with its marks."""
    from types import SimpleNamespace

    from meshpipeline.application import change_request as CR

    def at(us):
        return None if us is None else _EPOCH + timedelta(microseconds=us)

    created, started, ended = at(created_us), at(started_us), at(ended_us)
    tied = [CR.MarkFaces(i, tuple(dict(f) for f in faces)) for i, faces in enumerate(marks, 1)]
    engine = "" if review else CR.delivered_engine(SimpleNamespace(final_result=final_result))
    facts, _marks = _facts_of(list(flags), comment, tied, bool(lost), payload=payload, started=created or started,
                              ended=ended, review=review, engine=engine)
    where = facts.where()
    return {"kind": facts.kind, "faces": facts.faces, "untied": facts.untied,
            "last_run_minutes": facts.last_run_minutes, "where": where, "told": facts.as_dict(),
            "rows": card_rows(facts), "said": said_in_chat(comment, marks=len(flags), where=where)}


def asks_change_of(flags: Any, comment: Any) -> bool:
    """change_request.asks_change(flags, comment): whether a request on a delivered mesh asks a change (its words, or
    a mark's ask other than a look) rather than a second look; `flags` as send_change builds them (user_dispute)."""
    from meshpipeline.application import change_request as CR

    return CR.asks_change(flags, comment)


def asks_change_words(comment: Any) -> bool:
    """change_request.asks_change of a request with no mark: whether its words ask a change (a new run) rather than a
    second look."""
    from meshpipeline.application import change_request as CR

    return CR.asks_change([], comment)


def joined_bodies_of(held: Any, new: Any) -> dict:
    """joined_bodies: the change a card holds (its `data`) and the one sent now, as one request."""
    return joined_bodies(held, new)


__all__ = ["asks_change_of", "asks_change_words", "change_told", "joined_bodies_of", "marks_told"]
