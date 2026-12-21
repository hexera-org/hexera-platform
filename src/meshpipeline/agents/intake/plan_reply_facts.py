# Responsibility: What the plan step's reply writer is told (NOTE-19, NOTE-20): the FACTS the checklist produced for a
#       message or holds for a question, the prompts that carry them, and the plain answer that says exactly them.
# Owns: the facts handed to the model, the two prompts' block registries, the plain answer to a question.
# Boundaries: nothing here calls the model, reads the store or changes the plan or the notes.
"""THE FACTS AND THE PROMPTS OF THE PLAN STEP'S REPLIES. Pure: agents/intake/plan_reply writes the reply from them, and
agents/intake/plan_reply_check holds it to them."""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from meshpipeline.agents.intake import plan_talk as PT
from meshpipeline.agents.intake.reply_rules import block_language, block_voice
from meshpipeline.contracts import user_notes as UN

# #
# the facts
# #

#: the requirements so far listed in the facts at most
MAX_LISTED = 8

def facts(note: Mapping, view: Mapping | None, *, note_id: str = "") -> dict[str, Any]:
    """What the system really produced for this message, as the model is told it. Pure."""
    text = str(note.get("text") or "")
    faces = [f for f in note.get("faces") or () if isinstance(f, Mapping)]
    files = [a for a in note.get("attachments") or () if isinstance(a, Mapping)]
    pictures = PT.pictures_of(note)
    rows, unsure = PT.mine(note, view, note_id=note_id) if view is not None else ([], [])
    # CHAT-new1: every other ask the notes' reader holds for these words, with how it will be met
    asks = PT.asks_mine(note, view, note_id=note_id, rows=rows) if view is not None else []
    # NOTE-xx: beside a count, "finer" on the whole part is the count's to size - never said as a setting of its own
    rows, by_count = PT.over_count(rows)
    applied = []
    counts = [r for r in rows if r.get("count")]
    for r in counts:
        # NOTE-24: a count is the whole mesh's; the run sizes the mesh to it (said as typed, with its bound)
        c = r.get("count") or {}
        applied.append({"what": f"an element count for the whole mesh: {r.get('size')}",
                        "count": {"bound": PT._C_CARD.get(str(c.get("what")), "about"),
                                  "number_as_typed": str(c.get("typed") or ""), "noun": str(c.get("noun") or "")},
                        "where": "the whole mesh", "place": "a count is always for the whole mesh"})
    for r in rows:
        if r.get("count"):
            continue
        where, how = PT.row_place(r)
        applied.append({"what": PT.row_what(r), "where": where,
                        "place": {"picked": "they clicked it on the model",
                                  "guessed": "YOUR guess from their words: say it as yours ('I took that as ...') "
                                             "and that they can click it on the model if they meant another spot",
                                  "named": "their words named it: every sharp edge of the part, no guess",
                                  "whole": "the whole model"}[how]})
    picture = ""
    if pictures:
        picture = ("the picture is kept with the note and shown, but you do not read pictures yourself: the place "
                   "comes from their words or a face they click. Say this once, briefly")
    return {
        "message": {"words": text, "is_a_question": "?" in text, "pictures": len(pictures),
                    "files": len(files) - len(pictures),
                    "faces_picked": [str(f.get("label") or f.get("id") or "") for f in faces],
                    # NOTE-22: a click sent alone answers their earlier words, which were for the place they clicked
                    **({"a_click_that_answers_their_earlier_words": str(note["answers"])}
                       if note.get("answers") else {})},
        "applied": applied,
        # CHAT-new1: EVERY other ask in their words, as the run's own reader holds it - each must be said: "set" ones
        # with their numbers as given, the others as not possible, with why and what is built instead
        "asks_in_this_message": [{"what": " ".join(str(a.get("what") or "").split()),
                                  "will_be": ("applied as a setting" if a.get("how") == "set" else "NOT applied"),
                                  **({"why_not": str(a.get("why") or "")} if a.get("how") != "set" else {})}
                                 for a in asks],
        "flow_lines": PT.lines_mine(view, UN.said(note)),
        "could_not_place": [str(u.get("words") or u.get("quote") or "") for u in unsure],
        # NOTE-21: words that name ONE place where the part has several they do not tell apart: nothing set there,
        # one click asked for (how many there are, and what they are)
        "which_one": [{"words": str(u.get("words") or u.get("quote") or ""), "how_many_there_are": int(u["which_one"]),
                       "noun": str(u.get("noun") or "")} for u in unsure if PT.which_one_line(u)],
        # NOTE-23: words that name a kind of place the part has none of: nothing set anywhere, a click applies them
        "none_found": [{"words": str(u.get("words") or u.get("quote") or ""),
                        "kind_asked_for": PT.plural(str(u.get("none_of") or "")),
                        "the_part_has_none": True,
                        "what_the_part_has": str(u.get("found") or ""),
                        "nothing_was_set": True,
                        "what_applies_it": "a click on the face they meant, then sending it again"}
                       for u in unsure if PT.none_line(u)],
        "picture": picture,
        # NOTE-24: a count beside sizes the user typed - which one wins on this route; the result tells which held
        "count_may_not_hold": PT.count_clash(view, counts),
        # NOTE-xx: "finer" on the whole part beside a count: the count sets how fine (one ask, said once)
        **({"the_count_sets_how_fine": PT.COUNT_SETS_HOW_FINE} if by_count and counts else {}),
        # NOTE-26: what what they set does to the mesh, when it is worth saying (application/plan_cost)
        # (NOTE-26: what it costs is never in the reply - its own line follows it, count_owed)
        # what the checklist already holds from their earlier messages (so the reply can speak like one who knows it)
        "already_on_the_checklist": [{"what": PT.row_what(r), "where": PT.row_place(r)[0]}
                                     for r in (view or {}).get("rows") or ()
                                     if isinstance(r, Mapping) and r not in rows][:MAX_LISTED],
        # NOTE-25 / CHAT-new2: nothing on the checklist from it - what is true of the words: they set nothing
        **_kept_facts(note, view, note_id=note_id),
        "no_checklist": view is None and bool(text.strip()),
        # nothing reads it before the run on this route: kept, read when the mesh is built - never "couldn't read"
        "kept_for_the_run": PT.NO_CHECKLIST in PT.reply_for(note, view, note_id=note_id),
        # the plain sentence that says exactly this (plan_talk.reply_for): the guard's source of truth
        "plain_version_that_is_exactly_right": PT.reply_for(note, view, note_id=note_id),
    }


def _kept_facts(note: Mapping, view: Mapping | None, *, note_id: str = "") -> dict[str, Any]:
    """NOTE-25: for words the checklist took nothing from, what the run really does with them; {} otherwise."""
    if not PT.took_nothing(note, view, note_id=note_id):
        return {}
    if PT.geometry_edit(UN.said(note)):
        return {"not_by_meshing": "they ask for a change to the CAD itself (removing or filling features), which "
                                  "meshing cannot do: the mesh follows the part as it is"}
    asked = PT.asks_of_the_mesh(UN.said(note))
    # CHAT-new2: what is TRUE of these words - they set nothing, and nothing on the plan changes for them; never "kept
    # in mind" (an empty promise: the run box then said "no mesh setting of ours matches it")
    return {"sets_nothing": {
        "what_happens": ("no mesh setting of ours matches what they asked, so nothing on the plan changes for it"
                         if asked else "it is context, not a mesh setting, so nothing on the plan changes"),
        "they_asked_something_of_the_mesh": asked}}


# #
# the prompt: its own block registry, composed in order
# #

def _block_facts_only() -> str:
    return ("Say ONLY what the FACTS say. Name the place naturally: 'Face 23', 'that face', 'the 3 faces you "
            "picked', 'the 22 mm hole', 'the whole mesh'. Never mention mesh quality, time, an element or cell "
            "count the facts do not hold, or anything that will happen beyond the facts. Never use a number that is not in the facts. If nothing "
            "was applied, do not say or suggest that anything was set: say plainly what you couldn't take and what "
            "they can do (sets_nothing is different: see below). Nothing has been meshed yet at this point: speak of what you've SET or what you'll do "
            "('I've set 1 mm on Face 23', 'I'll go finer at that hole'), never of a mesh already made ('I've made the "
            "mesh finer' is wrong). EVERY ASK IN THEIR MESSAGE IS ANSWERED IN THIS ONE REPLY: each entry of applied "
            "and of asks_in_this_message is said - the ones 'applied as a setting' with their numbers exactly as "
            "given, the 'NOT applied' ones plainly as not possible, with why_not in a few plain words; never leave "
            "one out, never promise one that is NOT applied, never say you'll keep it in mind. If kept_for_the_run "
            "is true, nothing reads it before the run: say you've kept it (with "
            "the size and face from their message) and, in a few words of your own, that the result will show "
            "whether this mesher could apply it; never say it is applied or set, and never say you couldn't read "
            "it. Never cite rule ids.\n")


def _block_guess_and_picture() -> str:
    return ("If a place is your guess, say so as yours ('I took that as the 22 mm hole') and that they can click it "
            "on the model if they meant another spot. If some words could not be placed, say which and that they can "
            "click the spot on the model and send it again. If which_one lists words, they named ONE place and the "
            "part has that many: say how many there are, that you can't tell which one they mean (from the picture "
            "either, if one came), that you haven't set it anywhere yet, and ask them to click it on the model and send it "
            "again. If none_found lists words, they asked for a kind of place the part has none of: say you couldn't "
            "find any of that kind on this part and, briefly, what it does have, that you haven't set it anywhere, and "
            "ask them to click the face they mean and send it again. If a picture came, add ONE short clause, in your own "
            "words, that you can't read the picture itself so you went by their words (or by the face they "
            "clicked); nothing more about the picture.\n")


def _block_count() -> str:
    return ("If applied holds a count, they gave the whole mesh an element (or cell) count: say you'll size the mesh "
            "to it, with their number as they typed it and its bound in plain words ('under 1.5 million elements', "
            "'at least 2 million cells', 'about 800k elements'). A count needs no place. If count_may_not_hold says "
            "something, the count may not fit with sizes they typed: say in a few natural words which one wins and "
            "that the result will say if the count couldn't be held; never promise the count. You may mention what "
            "is already_on_the_checklist when it helps, never as something this message set. If "
            "the_count_sets_how_fine is there, they also said 'fine' or 'finer' for the whole part: say in a few "
            "words that the count sets how fine the whole part is; never say you set a finer mesh on the whole "
            "part.\n")


def _block_cost() -> str:
    return ("If what_it_costs is there, what they set changes how big the mesh will be: after saying what you set, add "
            "ONE short plain sentence with the element count before and after, as the facts word it ('about 0.7 "
            "million to about 2.9 million elements'), and that it needs a bigger machine only if "
            "needs_a_bigger_machine is true. Never a time or a number of minutes: the facts hold none. say_it_like "
            "is one way to say it. No warning tone, no 'are you sure', no advice to change it: just the cost.\n")


def _block_examples() -> str:
    return ("Examples of the voice (the facts differ each time; never copy their numbers):\n"
            "They: 'can you do a 0.5 mm mesh sizing in here?' (Face 23 picked; applied 0.5 mm on Face 23) -> "
            "'Yes, I've set 0.5 mm elements on Face 23.'\n"
            "They: '1 mm on these too' (3 faces picked; applied 1 mm on them) -> 'Those 3 faces get 1 mm "
            "elements as well.'\n"
            "They: 'in that big hole I want a refined mesh, see the picture' (picture; finer at the hole, 22 mm "
            "across, your guess) -> 'I'll go finer in that hole. I took it as the 22 mm one, so click it on "
            "the model if you meant another spot. I can't read the picture itself, so I went by your words.'\n"
            "They: '2 mm on the flange' (applied 2 mm on the flange, your guess) -> 'I've put 2 mm on the flange. "
            "That's my read of where you meant; click it on the model if not.'\n"
            "They: 'keep skewness under 0.8' (applied to the whole model) -> 'I'll hold skewness under 0.8 "
            "across the whole mesh.'\n"
            "They: 'use 3 mm everywhere' (applied 3 mm on the whole model) -> '3 mm elements across the "
            "whole part.'\n"
            "They: '1 mm on the lip' (could not be placed) -> 'I couldn't tell where the lip is. Click it on the "
            "model and send that again.'\n"
            "They: 'make it finer at this fillet' (picture; which_one: 7 fillets) -> 'There are 7 fillets on this "
            "part and I can't tell which one you mean from the picture, so I haven't set it yet. Click it on the "
            "model and send that again.'\n"
            "They: 'keep it under 1.5 million elements' (applied: a count, at most 1.5 million elements) -> "
            "'I'll keep the mesh under 1.5 million elements.'\n"
            "They: 'about 800k elements' (applied: a count; count_may_not_hold: their 2 mm size wins) -> "
            "'I'll aim for about 800k elements. Your 2 mm size comes first, so if both can't fit, the result will "
            "say so.'\n"
            "They: 'y+ of 1 on the walls please' (kept_for_the_run) -> 'I've kept a y+ estimate of about 1 on the walls. The result "
            "will show whether this mesher could apply it.'\n"
            "They: 'around 500k cells, 5 boundary layers, first layer 0.05 mm' (applied: a count, about 500k cells; "
            "asks_in_this_message: 5 boundary layers, first boundary layer 0.05 mm thick, both applied) -> 'I'll aim "
            "for about 500k cells, with 5 boundary layers and a first layer 0.05 mm thick.'\n"
            "They: '5 mm quads, two rows of elements around every hole' (asks_in_this_message: global element size "
            "5 mm and quads applied; 'two rows of elements around every hole' NOT applied, no setting matches it) -> "
            "'I've set 5 mm quads. I can't set two rows of elements round every hole: no mesh setting of ours does "
            "that, so the mesh is built without it.'\n"
            "They: 'the part is cast aluminium' (sets_nothing) -> 'Cast aluminium doesn't set anything on the mesh, "
            "so the plan stays as it is.'\n"
            "They: 'make it a good quality mesh please' (sets_nothing, they_asked_something_of_the_mesh) -> 'No "
            "setting of ours matches a good quality mesh as such, so nothing on the plan changes for it.'\n"
            "They: 'remove the small holes' (not_by_meshing) -> 'Removing holes is a change to the CAD itself, which "
            "meshing can't do, so the mesh keeps them.'\n")


def _block_kept() -> str:
    return ("If sets_nothing is there, this message set nothing: say so as it is, in ONE short sentence, two at "
            "most - what they told you in a few words of your own (never their whole sentence, never in quotation "
            "marks) and, as what_happens says, that it sets nothing and nothing on the plan changes for it. No "
            "opener ('Noted', 'Got it', 'Okay'), never 'I'll keep that in mind', never a promise about the result, "
            "no list of what they can set, no 'checklist', no 'lock in', and never say it is set, applied, done or "
            "guaranteed. If not_by_meshing is there, they asked for a change to the CAD itself: say meshing can't "
            "do that, so the mesh follows the part as it is.\n")


#: THE REPLY WRITER'S PROMPT BLOCKS (name, purpose, build), composed in this order - the only system text it gets
PLAN_REPLY_PROMPT_BLOCKS: tuple = (
    ("voice", "answer the person: first person, contractions, no filler opener ('Noted', 'Got it', 'Sounds good'), "
              "what is set and where, and what can't be, straight; the fewest sentences; no exclamation marks or "
              "emoji", block_voice),
    ("facts_only", "only what the facts say; the place in its natural short form; every ask in the message said in "
                   "this one reply, set ones with their numbers, the others as not possible with why; no quality, "
                   "counts, time or promises; no number or claim the facts do not hold; no rule ids",
     _block_facts_only),
    ("guess_and_picture", "a guess said as mine with how to correct it; words not placed said; a kind of place the "
                          "part has none of: none found, what it has, nothing set, a click asked; a picture: kept, "
                          "not read, once", _block_guess_and_picture),
    ("count", "a whole-mesh count said with its typed number and bound, no place needed; beside typed sizes, which "
              "wins and that the result tells it, never a promise", _block_count),
    ("cost", "what they set does to the mesh, when worth saying: elements before and after (no minutes), a bigger "
             "machine if needed, one plain sentence, no warning", _block_cost),
    ("kept", "words that set nothing: one or two short sentences - what they said, in my words, and that it sets "
             "nothing so nothing on the plan changes; never 'keep in mind', no opener, no menu, no jargon; a change "
             "to the CAD: meshing can't; never 'set'", _block_kept),
    ("examples", "example exchanges in that voice", _block_examples),
    ("language", "the user's own language; plain text; at most MAX_CHARS characters", block_language),
)


def compose_system() -> str:
    return "".join(build() for _name, _purpose, build in PLAN_REPLY_PROMPT_BLOCKS)


def messages_for(note: Mapping, view: Mapping | None, *, note_id: str = "", last_reply: str = "") -> list[dict]:
    """What the model is sent: the composed system text, then the message and the facts (with the plain sentence
    that says exactly what happened), and our last reply (so the opener differs)."""
    body = {"facts": facts(note, view, note_id=note_id), "your_last_reply": last_reply}
    return [{"role": "system", "content": compose_system()},
            {"role": "user", "content": "Write the reply to this message.\n" + json.dumps(body, ensure_ascii=False)}]


# #
# NOTE-20: a question about the mesh, answered from the numbers the product holds before the run
# #

def _size_there(row: Mapping, step: Mapping) -> str:
    """What one requirement does to the size, in words the answer may repeat: a typed size as typed; "finer" /
    "coarser" as the one step it takes (PLAN-fea-36) - the exact size there is the run's."""
    size = str(row.get("size") or "")
    if size in ("finer", "coarser"):
        k = step.get(size)
        if not k:
            return (f"{size} than the rest; the exact size there is settled when the mesh is built")
        return (f"about {'half' if size == 'finer' else 'twice'} the size the mesh would have had there "
                f"(x{float(k):g}); the exact size there is settled when the mesh is built")
    if size and size[0].isdigit():
        return f"{size}, as you typed it"
    return ""


def question_facts(text: str, view: Mapping | None, plan: Mapping | None, *, faces: Sequence[Any] = (),
                   pictures: int = 0) -> dict[str, Any]:
    """NOTE-20: what the product really holds for a question about the mesh, as the model is told it: the plan's own
    numbers (application/fea_check.planned_sizes - made before the user's requirements), each requirement so far from
    the checklist (what, where, and what it does to the size), the phrases still waiting for a click, and what is not
    known yet with when it will be. Pure."""
    plan = dict(plan or {})
    step = plan.get("step") or {}
    rows = [r for r in (view or {}).get("rows") or () if isinstance(r, Mapping)]
    reqs = []
    for r in rows[:MAX_LISTED]:
        where, _how = PT.row_place(r)
        item = {"what": PT.row_what(r), "where": where}
        there = _size_there(r, step)
        if there:
            item["size_there"] = there
        reqs.append(item)
    waiting = [{"words": str(u.get("words") or u.get("quote") or ""),
                **({"places_it_could_be": int(u["which_one"]), "noun": str(u.get("noun") or "")}
                   if PT.which_one_line(u) else {})}
               for u in (view or {}).get("unsure") or () if isinstance(u, Mapping)][:MAX_LISTED]
    numbers = {k: plan[k] for k in ("coarsest_mm", "parts_mm", "finest_mm", "finest_where", "elements", "time")
               if plan.get(k)}
    not_known: list[str] = []
    if not plan.get("known"):
        if plan.get("why"):
            not_known.append(str(plan["why"]))
    elif not plan.get("elements"):
        not_known.append("The element count is known once the run starts.")
    f: dict[str, Any] = {
        "question": {"words": str(text or ""), "pictures": int(pictures),
                     "faces_picked": [str(x.get("label") or x.get("id") or "") for x in faces or ()
                                      if isinstance(x, Mapping)]},
        "plan": ({**numbers, "planned": "by the geometry check, before your requirements"} if numbers else {}),
        "your_requirements": reqs,
        "more_requirements": max(0, len(rows) - MAX_LISTED),
        "waiting_for_a_click": waiting,
        "still_being_read": bool(view is not None and view.get("status") == "reading"),
        "not_known_yet": [s for s in not_known if s],
    }
    f["plain_version_that_is_exactly_right"] = answer_plain(f)
    return f


def _mm_range(v) -> str:
    return f"{v[0]:g} to {v[1]:g} mm" if isinstance(v, (list, tuple)) and len(v) == 2 else ""


def answer_plain(f: Mapping) -> str:
    """The plain answer that says exactly the facts (the model's fallback and the guard's source of truth)."""
    plan = f.get("plan") or {}
    out: list[str] = []
    if plan.get("coarsest_mm") or plan.get("parts_mm"):
        size = (f"about {_mm_range(plan['parts_mm'])} on the parts" if plan.get("parts_mm")
                else f"about {plan['coarsest_mm']:g} mm where nothing needs finer")
        fine = (f", down to about {plan['finest_mm']:g} mm at {plan['finest_where']}"
                if plan.get("finest_mm") and plan.get("finest_where") else "")
        out.append(f"Before your requirements, the plan sizes the mesh at {size}{fine}.")
    reqs = list(f.get("your_requirements") or ())
    if plan.get("elements"):
        out.append(f"The check planned {plan['elements']}"
                   + ("; the count with your requirements comes once the run starts." if reqs else "."))
    if reqs:
        bits = [f"{r['what'][:1].lower()}{r['what'][1:]} on {r['where']}" for r in reqs[:3]]
        more = len(reqs) - 3 + int(f.get("more_requirements") or 0)
        out.append("Your requirements: " + PT._and(bits) + "." + (f" There are {more} more in the list."
                                                                   if more > 0 else ""))
        steps = {"half" if "about half" in str(r.get("size_there")) else "twice" for r in reqs
                 if "settled when the mesh is built" in str(r.get("size_there") or "")}
        if steps:
            out.append(f"Where you asked {'finer' if steps == {'half'} else 'coarser' if steps == {'twice'} else 'finer or coarser'}"
                       f" it'll be about {' or '.join(sorted(steps))} the size around it; the exact size is set when "
                       "the mesh is built.")
    for w in list(f.get("waiting_for_a_click") or ())[:2]:
        out.append(f"“{w['words']}” is not set yet: click the place on the model and send it again.")
    if f.get("still_being_read"):
        out.append("Your latest requirement is still being read; the list will show it in a moment.")
    out += [str(s) for s in f.get("not_known_yet") or ()]
    return " ".join(out) or PT.ASK_LINE


def _block_answer_voice() -> str:
    return ("You are the meshing assistant, talking with an engineer in chat before their mesh is built. They asked "
            "a question about the mesh. Answer it the way a friendly colleague would: plainly, first person, "
            "contractions, everyday words, one to three short sentences. Answer what they asked first. No "
            "exclamation marks, no emoji, no 'Certainly', no 'Great question', no 'As an AI'.\n")


def _block_answer_facts() -> str:
    return ("Say ONLY what the FACTS say. Every number you write must be in the facts exactly: never work out a new "
            "number yourself (no multiplying, no adding, no rounding to another figure). For a place asked finer or "
            "coarser with no number, say it will be about half (or twice) the size around it and that the exact "
            "size is settled when the mesh is built. Give an element count or a time only if the facts have one, and "
            "say a planned count was planned before their requirements. If something is not known yet, say what and "
            "when, in one short sentence. Nothing has been set by this message and nothing has been meshed yet. "
            "Never cite rule ids.\n")


def _block_answer_examples() -> str:
    return ("Examples of the voice (the facts differ each time; never copy their numbers):\n"
            "They: 'so what would the element size be roughly' (plan: about 4 mm where nothing needs finer; finer on "
            "the 6 faces you picked; count not known) -> 'Roughly 4 mm over most of the part. On the 6 faces you "
            "picked it'll be about half that, and I'll have the element count once the run starts.'\n"
            "They: 'how many elements will it be' (plan: about 180,000 elements, planned before the requirements) "
            "-> 'About 180,000 elements as planned before your requirements; your finer places will add to that, "
            "and I'll have the real count once the run starts.'\n"
            "They: 'what size will it use' (no plan numbers: not known until the run) -> 'I don't have the size yet: "
            "it's worked out from the measured part when the mesh is built, and I'll have it once the run starts.'\n")


def _block_answer_language() -> str:
    return ("Answer in the language the user wrote in. Plain text only: no markdown, no lists, no quotes around the "
            "whole reply. At most 500 characters.\n")


#: THE QUESTION ANSWERER'S PROMPT BLOCKS (name, purpose, build), composed in this order - the only system text it gets
PLAN_ANSWER_PROMPT_BLOCKS: tuple = (
    ("voice", "answer the question like a colleague: first person, plain, one to three sentences, no filler",
     _block_answer_voice),
    ("facts_only", "only the facts' own numbers, none worked out; finer/coarser as about half/twice with the exact "
                   "size at the build; a count or time only when given; what is not known said with when",
     _block_answer_facts),
    ("examples", "three example exchanges in that voice", _block_answer_examples),
    ("language", "the user's own language; plain text; at most 500 characters", _block_answer_language),
)


def compose_answer_system() -> str:
    return "".join(build() for _name, _purpose, build in PLAN_ANSWER_PROMPT_BLOCKS)


def answer_messages(f: Mapping, *, last_reply: str = "") -> list[dict]:
    body = {"facts": dict(f), "your_last_reply": last_reply}
    return [{"role": "system", "content": compose_answer_system()},
            {"role": "user", "content": "Answer this question.\n" + json.dumps(body, ensure_ascii=False)}]


def asked_not_set(note: Mapping, view: Mapping | None, *, note_id: str = "") -> bool:
    """NOTE-20, THE SAFE SIDE OF "I couldn't find a mesh setting in that": a message kept as a requirement from which
    the checklist took nothing, whose words ask a question - it is answered as the question it is."""
    text = str(note.get("text") or "")
    return bool(text.strip()) and view is not None and PT.asks(text) and PT.took_nothing(note, view, note_id=note_id)


def last_reply_of(messages: Sequence[Any]) -> str:
    """Our last line in the conversation (its opener is not used again)."""
    for m in reversed(list(messages or ())):
        if isinstance(m, Mapping) and m.get("role") == "assistant":
            return str(m.get("content") or "")
    return ""


__all__ = ["MAX_LISTED", "PLAN_ANSWER_PROMPT_BLOCKS", "PLAN_REPLY_PROMPT_BLOCKS", "answer_messages", "answer_plain",
           "asked_not_set", "compose_answer_system", "compose_system", "facts", "last_reply_of", "messages_for",
           "question_facts"]
