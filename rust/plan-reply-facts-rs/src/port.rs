//! The Rust port of `src/meshpipeline/agents/intake/plan_reply_facts.py`: what the plan step's reply writer is told - the
//! facts the checklist produced for a message or holds for a question, the two prompts, and the plain answer that says
//! exactly those facts.

#![forbid(unsafe_code)]

use num_bigint::BigInt;
use plan_talk_rs::port as talk;
use plan_talk_rs::port::{
    at, at_or, either, general, index, int, is_mapping, items, joined, mappings, none_of, py_str,
    text_at, which_one, whole, whole_or_0,
};
use reply_rules_rs::port::{block_language, block_voice, dumps};
use said_kind_rs::port::get;
use serde_json::{Map, Value, json};
use turn_rs::port::equal;
use unit_clarification_rs::port::{dict_value, lower, py_dict};
use user_notes_rs::port::{is_digit, said};
use vocabulary_rs::port::truthy;

/// `MAX_LISTED`: the requirements so far listed in the facts at most.
const MAX_LISTED: usize = 8;
const PLAIN: &str = "plain_version_that_is_exactly_right";
const SETTLED: &str = "settled when the mesh is built";
const APPLIED: &str = "applied as a setting";
const FACTS_ONLY: &str = concat!(
    "Say ONLY what the FACTS say. Name the place naturally: 'Face 23', 'that face', 'the 3 faces you ",
    "picked', 'the 22 mm hole', 'the whole mesh'. Never mention mesh quality, time, an element or cell ",
    "count the facts do not hold, or anything that will happen beyond the facts. Never use a number that ",
    "is not in the facts. If nothing was applied, do not say or suggest that anything was set: say ",
    "plainly what you couldn't take and what they can do (sets_nothing is different: see below). Nothing ",
    "has been meshed yet at this point: speak of what you've SET or what you'll do ('I've set 1 mm on ",
    "Face 23', 'I'll go finer at that hole'), never of a mesh already made ('I've made the mesh finer' ",
    "is wrong). EVERY ASK IN THEIR MESSAGE IS ANSWERED IN THIS ONE REPLY: each entry of applied and of ",
    "asks_in_this_message is said - the ones 'applied as a setting' with their numbers exactly as given, ",
    "the 'NOT applied' ones plainly as not possible, with why_not in a few plain words; never leave one ",
    "out, never promise one that is NOT applied, never say you'll keep it in mind. If kept_for_the_run ",
    "is true, nothing reads it before the run: say you've kept it (with the size and face from their ",
    "message) and, in a few words of your own, that the result will show whether this mesher could apply ",
    "it; never say it is applied or set, and never say you couldn't read it. Never cite rule ids.\n",
);
const GUESS_AND_PICTURE: &str = concat!(
    "If a place is your guess, say so as yours ('I took that as the 22 mm hole') and that they can click ",
    "it on the model if they meant another spot. If some words could not be placed, say which and that ",
    "they can click the spot on the model and send it again. If which_one lists words, they named ONE ",
    "place and the part has that many: say how many there are, that you can't tell which one they mean ",
    "(from the picture either, if one came), that you haven't set it anywhere yet, and ask them to click ",
    "it on the model and send it again. If none_found lists words, they asked for a kind of place the ",
    "part has none of: say you couldn't find any of that kind on this part and, briefly, what it does ",
    "have, that you haven't set it anywhere, and ask them to click the face they mean and send it again. ",
    "If a picture came, add ONE short clause, in your own words, that you can't read the picture itself ",
    "so you went by their words (or by the face they clicked); nothing more about the picture.\n",
);
const COUNT: &str = concat!(
    "If applied holds a count, they gave the whole mesh an element (or cell) count: say you'll size the ",
    "mesh to it, with their number as they typed it and its bound in plain words ('under 1.5 million ",
    "elements', 'at least 2 million cells', 'about 800k elements'). A count needs no place. If ",
    "count_may_not_hold says something, the count may not fit with sizes they typed: say in a few ",
    "natural words which one wins and that the result will say if the count couldn't be held; never ",
    "promise the count. You may mention what is already_on_the_checklist when it helps, never as ",
    "something this message set. If the_count_sets_how_fine is there, they also said 'fine' or 'finer' ",
    "for the whole part: say in a few words that the count sets how fine the whole part is; never say ",
    "you set a finer mesh on the whole part.\n",
);
const COST: &str = concat!(
    "If what_it_costs is there, what they set changes how big the mesh will be: after saying what you ",
    "set, add ONE short plain sentence with the element count before and after, as the facts word it ",
    "('about 0.7 million to about 2.9 million elements'), and that it needs a bigger machine only if ",
    "needs_a_bigger_machine is true. Never a time or a number of minutes: the facts hold none. ",
    "say_it_like is one way to say it. No warning tone, no 'are you sure', no advice to change it: just ",
    "the cost.\n",
);
const KEPT: &str = concat!(
    "If sets_nothing is there, this message set nothing: say so as it is, in ONE short sentence, two at ",
    "most - what they told you in a few words of your own (never their whole sentence, never in ",
    "quotation marks) and, as what_happens says, that it sets nothing and nothing on the plan changes ",
    "for it. No opener ('Noted', 'Got it', 'Okay'), never 'I'll keep that in mind', never a promise ",
    "about the result, no list of what they can set, no 'checklist', no 'lock in', and never say it is ",
    "set, applied, done or guaranteed. If not_by_meshing is there, they asked for a change to the CAD ",
    "itself: say meshing can't do that, so the mesh follows the part as it is.\n",
);
const EXAMPLES: &str = concat!(
    "Examples of the voice (the facts differ each time; never copy their numbers):\n",
    "They: 'can you do a 0.5 mm mesh sizing in here?' (Face 23 picked; applied 0.5 mm on Face 23) -> ",
    "'Yes, I've set 0.5 mm elements on Face 23.'\n",
    "They: '1 mm on these too' (3 faces picked; applied 1 mm on them) -> 'Those 3 faces get 1 mm ",
    "elements as well.'\n",
    "They: 'in that big hole I want a refined mesh, see the picture' (picture; finer at the hole, 22 mm ",
    "across, your guess) -> 'I'll go finer in that hole. I took it as the 22 mm one, so click it on the ",
    "model if you meant another spot. I can't read the picture itself, so I went by your words.'\n",
    "They: '2 mm on the flange' (applied 2 mm on the flange, your guess) -> 'I've put 2 mm on the ",
    "flange. That's my read of where you meant; click it on the model if not.'\n",
    "They: 'keep skewness under 0.8' (applied to the whole model) -> 'I'll hold skewness under 0.8 ",
    "across the whole mesh.'\n",
    "They: 'use 3 mm everywhere' (applied 3 mm on the whole model) -> '3 mm elements across the whole ",
    "part.'\n",
    "They: '1 mm on the lip' (could not be placed) -> 'I couldn't tell where the lip is. Click it on the ",
    "model and send that again.'\n",
    "They: 'make it finer at this fillet' (picture; which_one: 7 fillets) -> 'There are 7 fillets on ",
    "this part and I can't tell which one you mean from the picture, so I haven't set it yet. Click it ",
    "on the model and send that again.'\n",
    "They: 'keep it under 1.5 million elements' (applied: a count, at most 1.5 million elements) -> ",
    "'I'll keep the mesh under 1.5 million elements.'\n",
    "They: 'about 800k elements' (applied: a count; count_may_not_hold: their 2 mm size wins) -> 'I'll ",
    "aim for about 800k elements. Your 2 mm size comes first, so if both can't fit, the result will say ",
    "so.'\n",
    "They: 'y+ of 1 on the walls please' (kept_for_the_run) -> 'I've kept a y+ estimate of about 1 on ",
    "the walls. The result will show whether this mesher could apply it.'\n",
    "They: 'around 500k cells, 5 boundary layers, first layer 0.05 mm' (applied: a count, about 500k ",
    "cells; asks_in_this_message: 5 boundary layers, first boundary layer 0.05 mm thick, both applied) ",
    "-> 'I'll aim for about 500k cells, with 5 boundary layers and a first layer 0.05 mm thick.'\n",
    "They: '5 mm quads, two rows of elements around every hole' (asks_in_this_message: global element ",
    "size 5 mm and quads applied; 'two rows of elements around every hole' NOT applied, no setting ",
    "matches it) -> 'I've set 5 mm quads. I can't set two rows of elements round every hole: no mesh ",
    "setting of ours does that, so the mesh is built without it.'\n",
    "They: 'the part is cast aluminium' (sets_nothing) -> 'Cast aluminium doesn't set anything on the ",
    "mesh, so the plan stays as it is.'\n",
    "They: 'make it a good quality mesh please' (sets_nothing, they_asked_something_of_the_mesh) -> 'No ",
    "setting of ours matches a good quality mesh as such, so nothing on the plan changes for it.'\n",
    "They: 'remove the small holes' (not_by_meshing) -> 'Removing holes is a change to the CAD itself, ",
    "which meshing can't do, so the mesh keeps them.'\n",
);
const ANSWER_VOICE: &str = concat!(
    "You are the meshing assistant, talking with an engineer in chat before their mesh is built. They ",
    "asked a question about the mesh. Answer it the way a friendly colleague would: plainly, first ",
    "person, contractions, everyday words, one to three short sentences. Answer what they asked first. ",
    "No exclamation marks, no emoji, no 'Certainly', no 'Great question', no 'As an AI'.\n",
);
const ANSWER_FACTS: &str = concat!(
    "Say ONLY what the FACTS say. Every number you write must be in the facts exactly: never work out a ",
    "new number yourself (no multiplying, no adding, no rounding to another figure). For a place asked ",
    "finer or coarser with no number, say it will be about half (or twice) the size around it and that ",
    "the exact size is settled when the mesh is built. Give an element count or a time only if the facts ",
    "have one, and say a planned count was planned before their requirements. If something is not known ",
    "yet, say what and when, in one short sentence. Nothing has been set by this message and nothing has ",
    "been meshed yet. Never cite rule ids.\n",
);
const ANSWER_EXAMPLES: &str = concat!(
    "Examples of the voice (the facts differ each time; never copy their numbers):\n",
    "They: 'so what would the element size be roughly' (plan: about 4 mm where nothing needs finer; ",
    "finer on the 6 faces you picked; count not known) -> 'Roughly 4 mm over most of the part. On the 6 ",
    "faces you picked it'll be about half that, and I'll have the element count once the run starts.'\n",
    "They: 'how many elements will it be' (plan: about 180,000 elements, planned before the ",
    "requirements) -> 'About 180,000 elements as planned before your requirements; your finer places ",
    "will add to that, and I'll have the real count once the run starts.'\n",
    "They: 'what size will it use' (no plan numbers: not known until the run) -> 'I don't have the size ",
    "yet: it's worked out from the measured part when the mesh is built, and I'll have it once the run ",
    "starts.'\n",
);
const ANSWER_LANGUAGE: &str = concat!(
    "Answer in the language the user wrote in. Plain text only: no markdown, no lists, no quotes around ",
    "the whole reply. At most 500 characters.\n",
);

// ------------------------------------------------------------------------------------------------
// the facts of a message

/// One applied row, as the model is told it.
fn applied(row: &Value) -> Result<Value, String> {
    let place = talk::row_place(row.clone())?;
    let (place, how) = (&place["$tuple"][0], &place["$tuple"][1]);
    let said = match how.as_str() {
        Some("picked") => "they clicked it on the model",
        Some("guessed") => concat!(
            "YOUR guess from their words: say it as yours ('I took that as ...') ",
            "and that they can click it on the model if they meant another spot"
        ),
        Some("named") => "their words named it: every sharp edge of the part, no guess",
        _ => "the whole model",
    };
    Ok(json!({ "what": talk::row_what(row.clone())?, "where": place, "place": said }))
}

/// A typed count, as the model is told it.
fn counted(row: &Value) -> Result<Value, String> {
    let c = at(row, "count")?;
    let bound = match py_str(&at(&c, "what")?)?.as_str() {
        "ceiling" => "at most",
        "floor" => "at least",
        _ => "about",
    };
    Ok(json!({
        "what": format!("an element count for the whole mesh: {}", py_str(&at(row, "size")?)?),
        "count": { "bound": bound, "number_as_typed": text_at(&c, "typed")?, "noun": text_at(&c, "noun")? },
        "where": "the whole mesh",
        "place": "a count is always for the whole mesh",
    }))
}

fn labels(faces: &[Value]) -> Result<Vec<String>, String> {
    faces.iter().map(|f| either(f, "label", "id")).collect()
}

/// Port of `facts`: what the system really produced for this message.
pub fn facts(note: Value, view: Option<Value>, note_id: String) -> Result<Value, String> {
    let view = view.filter(|v| !v.is_null());
    let text = text_at(&note, "text")?;
    let faces = mappings(&at(&note, "faces")?)?;
    let files = mappings(&at(&note, "attachments")?)?;
    let pictures = talk::pictures(&note)?;
    let (rows, unsure) = match &view {
        Some(view) => talk::rows_of(&note, view, &note_id)?,
        None => Default::default(),
    };
    let asks = match &view {
        Some(view) => talk::own_asks(&note, view, &note_id, &json!(rows))?,
        None => Vec::new(),
    };
    let (rows, by_count) = talk::split_by_count(rows)?;
    let (mut counts, mut others) = (Vec::new(), Vec::new());
    for r in &rows {
        let held = truthy(&at(r, "count")?);
        if held {
            counts.push(r.clone())
        } else {
            others.push(r)
        }
    }
    let mut set: Vec<Value> = counts.iter().map(counted).collect::<Result<_, _>>()?;
    for r in others {
        set.push(applied(r)?);
    }
    let mut message = json!({
        "words": text,
        "is_a_question": text.contains('?'),
        "pictures": pictures.len(),
        "files": files.len() as i64 - pictures.len() as i64,
        "faces_picked": labels(&faces)?,
    });
    let answers = at(&note, "answers")?;
    if truthy(&answers) {
        message["a_click_that_answers_their_earlier_words"] = json!(py_str(&answers)?);
    }
    let mut asked = Vec::new();
    for a in &asks {
        let what = joined(&text_at(a, "what")?);
        asked.push(if at(a, "how")? == "set" {
            json!({ "what": what, "will_be": APPLIED })
        } else {
            json!({ "what": what, "will_be": "NOT applied", "why_not": text_at(a, "why")? })
        });
    }
    let (mut unplaced, mut several, mut none) = (Vec::new(), Vec::new(), Vec::new());
    let flow_lines = talk::lines_mine(view.clone(), said(note.clone())?)?;
    for u in &unsure {
        unplaced.push(either(u, "words", "quote")?);
    }
    for (u, words) in unsure.iter().zip(&unplaced) {
        if !which_one(u)?.is_empty() {
            let there_are = int(&whole(&at(u, "which_one")?)?);
            several.push(json!({ "words": words, "how_many_there_are": there_are, "noun": text_at(u, "noun")? }));
        }
    }
    for (u, words) in unsure.iter().zip(&unplaced) {
        if !none_of(u)?.is_empty() {
            none.push(json!({
                "words": words,
                "kind_asked_for": talk::plural(text_at(u, "none_of")?)?,
                "the_part_has_none": true,
                "what_the_part_has": text_at(u, "found")?,
                "nothing_was_set": true,
                "what_applies_it": "a click on the face they meant, then sending it again",
            }));
        }
    }
    let picture = if pictures.is_empty() {
        ""
    } else {
        concat!(
            "the picture is kept with the note and shown, but you do not read pictures yourself: the place ",
            "comes from their words or a face they click. Say this once, briefly"
        )
    };
    let mut out = json!({
        "message": message,
        "applied": set,
        "asks_in_this_message": asked,
        "flow_lines": flow_lines,
        "could_not_place": unplaced,
        "which_one": several,
        "none_found": none,
        "picture": picture,
        "count_may_not_hold": talk::count_clash(view.clone(), json!(counts))?,
    });
    if !by_count.is_empty() && !counts.is_empty() {
        out["the_count_sets_how_fine"] = json!(talk::COUNT_SETS_HOW_FINE);
    }
    let mut already = Vec::new();
    for r in mappings(&at_or(view.as_ref().unwrap_or(&Value::Null), "rows")?)? {
        if !rows.iter().any(|x| *x == r || equal(x, &r)) {
            let place = talk::row_place(r.clone())?;
            already.push(json!({ "what": talk::row_what(r)?, "where": place["$tuple"][0] }));
        }
    }
    already.truncate(MAX_LISTED);
    out["already_on_the_checklist"] = json!(already);
    if talk::took_nothing(note.clone(), view.clone(), note_id.clone())? {
        let said = said(note.clone())?;
        if talk::geometry_edit(said.clone())? {
            out["not_by_meshing"] = json!(concat!(
                "they ask for a change to the CAD itself (removing or filling features), which ",
                "meshing cannot do: the mesh follows the part as it is"
            ));
        } else {
            let of_the_mesh = talk::asks_of_the_mesh(said)?;
            let what_happens = if of_the_mesh {
                "no mesh setting of ours matches what they asked, so nothing on the plan changes for it"
            } else {
                "it is context, not a mesh setting, so nothing on the plan changes"
            };
            out["sets_nothing"] = json!({ "what_happens": what_happens, "they_asked_something_of_the_mesh": of_the_mesh });
        }
    }
    let blank = text.chars().all(char::is_whitespace);
    let plain = talk::reply_for(note, view.clone(), note_id)?;
    out["no_checklist"] = json!(view.is_none() && !blank);
    out["kept_for_the_run"] = json!(plain.contains(talk::NO_CHECKLIST));
    out[PLAIN] = json!(plain);
    Ok(out)
}

// ------------------------------------------------------------------------------------------------
// the prompt of a reply

/// Port of `compose_system`.
pub fn compose_system() -> Result<String, String> {
    let blocks = [FACTS_ONLY, GUESS_AND_PICTURE, COUNT, COST, KEPT, EXAMPLES];
    Ok(block_voice()? + &blocks.concat() + &block_language()?)
}

/// The two turns the model gets.
fn turns(system: String, lead: &str, facts: Value, last_reply: &str) -> Result<Vec<Value>, String> {
    let body = dumps(&json!({ "facts": facts, "your_last_reply": last_reply }))?;
    Ok(vec![
        json!({ "role": "system", "content": system }),
        json!({ "role": "user", "content": format!("{lead}\n{body}") }),
    ])
}

/// Port of `messages_for`.
pub fn messages_for(
    note: Value,
    view: Option<Value>,
    note_id: String,
    last_reply: String,
) -> Result<Vec<Value>, String> {
    let facts = facts(note, view, note_id)?;
    turns(
        compose_system()?,
        "Write the reply to this message.",
        facts,
        &last_reply,
    )
}

// ------------------------------------------------------------------------------------------------
// a question about the mesh

/// `_size_there`: what one requirement does to the size there.
fn size_there(row: &Value, step: &Value) -> Result<String, String> {
    let size = text_at(row, "size")?;
    if size != "finer" && size != "coarser" {
        let typed = size.starts_with(is_digit);
        return Ok(if typed {
            format!("{size}, as you typed it")
        } else {
            String::new()
        });
    }
    let k = at(step, &size)?;
    if !truthy(&k) {
        return Ok(format!(
            "{size} than the rest; the exact size there is {SETTLED}"
        ));
    }
    let k = general(&json!(talk::number(&k)?)).or_else(|_| py_str(&k))?;
    let share = if size == "finer" { "half" } else { "twice" };
    Ok(format!(
        "about {share} the size the mesh would have had there (x{k}); the exact size there is {SETTLED}"
    ))
}

/// Port of `question_facts`: what the product holds for a question about the mesh.
pub fn question_facts(
    text: String,
    view: Option<Value>,
    plan: Option<Value>,
    faces: Option<Value>,
    pictures: i64,
) -> Result<Value, String> {
    let view = view.unwrap_or_default();
    let plan = dict_value(py_dict(&plan)?);
    let step = at(&plan, "step")?;
    let step = if truthy(&step) { step } else { json!({}) };
    let rows = mappings(&at_or(&view, "rows")?)?;
    let mut requirements = Vec::new();
    for r in rows.iter().take(MAX_LISTED) {
        let place = talk::row_place(r.clone())?;
        let mut item = json!({ "what": talk::row_what(r.clone())?, "where": place["$tuple"][0] });
        let there = size_there(r, &step)?;
        if !there.is_empty() {
            item["size_there"] = json!(there);
        }
        requirements.push(item);
    }
    let mut waiting = Vec::new();
    for u in mappings(&at_or(&view, "unsure")?)? {
        let mut item = json!({ "words": either(&u, "words", "quote")? });
        if !which_one(&u)?.is_empty() {
            item["places_it_could_be"] = int(&whole(&at(&u, "which_one")?)?);
            item["noun"] = json!(text_at(&u, "noun")?);
        }
        waiting.push(item);
    }
    waiting.truncate(MAX_LISTED);
    let mut numbers = Map::new();
    for k in [
        "coarsest_mm",
        "parts_mm",
        "finest_mm",
        "finest_where",
        "elements",
        "time",
    ] {
        let v = at(&plan, k)?;
        if truthy(&v) {
            numbers.insert(k.to_owned(), v);
        }
    }
    let mut unknown = Vec::new();
    if !truthy(&at(&plan, "known")?) {
        let why = at(&plan, "why")?;
        if truthy(&why) {
            unknown.push(py_str(&why)?);
        }
    } else if !numbers.contains_key("elements") {
        unknown.push("The element count is known once the run starts.".to_owned());
    }
    unknown.retain(|s| !s.is_empty());
    let picked = labels(&mappings(&faces.unwrap_or_default())?)?;
    if !numbers.is_empty() {
        numbers.insert(
            "planned".to_owned(),
            json!("by the geometry check, before your requirements"),
        );
    }
    let reading = !view.is_null() && at(&view, "status")? == "reading";
    let mut f = json!({
        "question": { "words": text, "pictures": pictures, "faces_picked": picked },
        "plan": numbers,
        "your_requirements": requirements,
        "more_requirements": rows.len().saturating_sub(MAX_LISTED),
        "waiting_for_a_click": waiting,
        "still_being_read": reading,
        "not_known_yet": unknown,
    });
    f[PLAIN] = json!(answer(&f)?);
    Ok(f)
}

/// `v[key]`.
fn field(v: &Value, key: &str) -> Result<Value, String> {
    if let Some(held) = get(v, key) {
        return held.cloned().ok_or_else(|| format!("KeyError: '{key}'"));
    }
    Err(match ground_plane_rs::port::type_name(v) {
        "str" => "TypeError: string indices must be integers, not 'str'".to_owned(),
        kind @ ("list" | "tuple") => {
            format!("TypeError: {kind} indices must be integers or slices, not str")
        }
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

/// `f"{what[:1].lower()}{what[1:]}"`.
fn uncapped(what: &Value) -> Result<String, String> {
    if let Value::String(s) = what {
        let rest = s.chars().next().map_or(0, char::len_utf8);
        return Ok(lower(&s[..rest]) + &s[rest..]);
    }
    Err(match ground_plane_rs::port::type_name(what) {
        kind @ ("list" | "tuple" | "bytes") => {
            format!("AttributeError: '{kind}' object has no attribute 'lower'")
        }
        "dict" => "KeyError: slice(None, 1, None)".to_owned(),
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

/// `_mm_range`.
fn mm_range(v: &Value) -> Result<String, String> {
    let kind = ground_plane_rs::port::type_name(v);
    if !matches!(kind, "list" | "tuple") || items(v)?.len() != 2 {
        return Ok(String::new());
    }
    Ok(format!(
        "{} to {} mm",
        general(&index(v, 0)?)?,
        general(&index(v, 1)?)?
    ))
}

/// `answer_plain`: the plain answer that says exactly the facts.
fn answer(f: &Value) -> Result<String, String> {
    let plan = at(f, "plan")?;
    let of = |key: &str| at_or(&plan, key);
    let mut out = Vec::new();
    let parts = of("parts_mm")?;
    if truthy(&of("coarsest_mm")?) || truthy(&parts) {
        let size = if truthy(&parts) {
            format!("about {} on the parts", mm_range(&parts)?)
        } else {
            format!(
                "about {} mm where nothing needs finer",
                general(&of("coarsest_mm")?)?
            )
        };
        let (finest, place) = (of("finest_mm")?, of("finest_where")?);
        let fine = if truthy(&finest) && truthy(&place) {
            format!(
                ", down to about {} mm at {}",
                general(&finest)?,
                py_str(&place)?
            )
        } else {
            String::new()
        };
        out.push(format!(
            "Before your requirements, the plan sizes the mesh at {size}{fine}."
        ));
    }
    let asked = items(&at(f, "your_requirements")?)?;
    let elements = of("elements")?;
    if truthy(&elements) {
        let end = if asked.is_empty() {
            "."
        } else {
            "; the count with your requirements comes once the run starts."
        };
        out.push(format!("The check planned {}{end}", py_str(&elements)?));
    }
    if !asked.is_empty() {
        let mut bits = Vec::new();
        for r in asked.iter().take(3) {
            bits.push(format!(
                "{} on {}",
                uncapped(&field(r, "what")?)?,
                py_str(&field(r, "where")?)?
            ));
        }
        let more = BigInt::from(asked.len()) - 3 + whole_or_0(&at(f, "more_requirements")?)?;
        let listed = format!("Your requirements: {}.", talk::and(&bits));
        let and_more = more > BigInt::ZERO;
        out.push(if and_more {
            format!("{listed} There are {more} more in the list.")
        } else {
            listed
        });
        let (mut half, mut twice) = (false, false);
        for r in &asked {
            let there = text_at(r, "size_there")?;
            if there.contains(SETTLED) {
                if there.contains("about half") {
                    half = true
                } else {
                    twice = true
                }
            }
        }
        let steps = match (half, twice) {
            (true, false) => Some(("finer", "half")),
            (false, true) => Some(("coarser", "twice")),
            (true, true) => Some(("finer or coarser", "half or twice")),
            _ => None,
        };
        if let Some((way, share)) = steps {
            out.push(format!(
                "Where you asked {way} it'll be about {share} the size around it; the exact size is set when the mesh is built."
            ));
        }
    }
    for w in items(&at(f, "waiting_for_a_click")?)?.iter().take(2) {
        let words = py_str(&field(w, "words")?)?;
        out.push(format!(
            "“{words}” is not set yet: click the place on the model and send it again."
        ));
    }
    if truthy(&at(f, "still_being_read")?) {
        out.push(
            "Your latest requirement is still being read; the list will show it in a moment."
                .to_owned(),
        );
    }
    for s in items(&at(f, "not_known_yet")?)? {
        out.push(py_str(&s)?);
    }
    let all = out.join(" ");
    Ok(if all.is_empty() {
        talk::ASK_LINE.to_owned()
    } else {
        all
    })
}

/// Port of `answer_plain`.
pub fn answer_plain(f: Value) -> Result<String, String> {
    answer(&f)
}

/// Port of `compose_answer_system`.
pub fn compose_answer_system() -> Result<String, String> {
    Ok([ANSWER_VOICE, ANSWER_FACTS, ANSWER_EXAMPLES, ANSWER_LANGUAGE].concat())
}

/// Port of `answer_messages`.
pub fn answer_messages(f: Value, last_reply: String) -> Result<Vec<Value>, String> {
    if !is_mapping(&f) && !truthy(&f) {
        ground_plane_rs::port::iterate(&f)?;
    }
    let facts = dict_value(py_dict(&Some(f))?);
    turns(
        compose_answer_system()?,
        "Answer this question.",
        facts,
        &last_reply,
    )
}

/// Port of `asked_not_set`: a message the checklist took nothing from, whose words ask a question.
pub fn asked_not_set(note: Value, view: Option<Value>, note_id: String) -> Result<bool, String> {
    let text = text_at(&note, "text")?;
    let view = view.filter(|v| !v.is_null());
    let blank = joined(&text).is_empty();
    Ok(!blank && view.is_some() && talk::asks(text)? && talk::took_nothing(note, view, note_id)?)
}

/// Port of `last_reply_of`: our last line in the conversation.
pub fn last_reply_of(messages: Value) -> Result<String, String> {
    let all = mappings(&messages)?;
    let ours = all
        .iter()
        .rev()
        .find(|m| get(m, "role").flatten().is_some_and(|r| r == "assistant"));
    ours.map_or(Ok(String::new()), |m| text_at(m, "content"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_picked_face_and_an_ask_that_cannot_be_applied_are_both_told() {
        let note = json!({ "text": "0.5 mm here, two rows round the holes", "faces": [{ "id": "F1", "label": "Face 23" }] });
        let view = json!({
            "rows": [{ "size": "0.5 mm", "quote": "0.5 mm here", "faces": [{ "id": "F1", "label": "Face 23" }] }],
            "asks": [{ "quote": "two rows round the holes", "what": "two  rows", "how": "x", "why": "no setting" }],
        });
        let f = facts(note, Some(view), String::new()).unwrap();
        assert_eq!(f["applied"][0]["where"], "Face 23");
        assert_eq!(f["applied"][0]["place"], "they clicked it on the model");
        let ask = json!({ "what": "two rows", "will_be": "NOT applied", "why_not": "no setting" });
        assert_eq!(f["asks_in_this_message"], json!([ask]));
        assert!(f.get("sets_nothing").is_none());
    }

    #[test]
    fn a_question_is_answered_from_the_plans_own_numbers() {
        let plan =
            json!({ "known": true, "coarsest_mm": 4.0, "elements": "about 180,000 elements" });
        let f = question_facts("how many".into(), None, Some(plan), None, 0).unwrap();
        let plain = "Before your requirements, the plan sizes the mesh at about 4 mm where nothing needs finer. \
                     The check planned about 180,000 elements.";
        assert_eq!(f[PLAIN], plain);
        assert_eq!(answer_plain(json!({})).as_deref(), Ok(talk::ASK_LINE));
    }
}
