//! The Rust port of `src/meshpipeline/agents/intake/plan_reply_facts.py`: what the plan step's reply writer is told - the
//! facts the checklist produced for a message or holds for a question, and the plain answer that says exactly those facts.

#![forbid(unsafe_code)]

use display_names_rs::port::lower;
use num_bigint::BigInt;
use plan_talk_rs::port as talk;
use plan_talk_rs::port::{
    at, at_or, either, general, index, int, items, joined, mappings, none_of, py_str, text_at,
    which_one, whole, whole_or_0,
};
use said_kind_rs::port::get;
use serde_json::{Map, Value, json};
use turn_rs::port::dicts::{dict_value, py_dict};
use turn_rs::port::equal;
use user_notes_rs::port::{is_digit, said_plain as said};
use vocabulary_rs::port::truthy;

/// `MAX_LISTED`: the requirements so far listed in the facts at most.
const MAX_LISTED: usize = 8;
const PLAIN: &str = "plain_version_that_is_exactly_right";
const SETTLED: &str = "settled when the mesh is built";
const APPLIED: &str = "applied as a setting";

// ------------------------------------------------------------------------------------------------
// the facts of a message

/// One applied row, as the model is told it.
fn applied(row: &Value) -> Result<Value, String> {
    let place = talk::row_place(row.clone())?;
    let (place, how) = (&place["$tuple"][0], &place["$tuple"][1]);
    let said = match how.as_str() {
        Some("picked") => "they clicked it on the model",
        Some("guessed") => concat!(
            "a guess from their words: say it as a guess ('taken as ...') ",
            "and that a click on the model moves it if they meant another spot"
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
                "what_applies_it": "a click on the face they meant on the model",
            }));
        }
    }
    let picture = if pictures.is_empty() {
        ""
    } else {
        concat!(
            "the picture is kept with the note and shown, but pictures are not read here: the place ",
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
                "no mesh setting matches what they asked, so nothing on the plan changes for it"
            } else {
                "it is context, not a mesh setting, so nothing on the plan changes"
            };
            out["sets_nothing"] = json!({ "what_happens": what_happens, "they_asked_something_of_the_mesh": of_the_mesh });
        }
    }
    // `str.strip()` also takes the four separators below the space that Rust's whitespace leaves out
    let blank = text
        .chars()
        .all(|c| c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}'));
    let plain = talk::reply_for(note, view.clone(), note_id)?;
    out["no_checklist"] = json!(view.is_none() && !blank);
    out["kept_for_the_run"] = json!(plain.contains(talk::NO_CHECKLIST));
    out[PLAIN] = json!(plain);
    Ok(out)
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
            "“{words}” is not set yet: a click on the place on the model sets it."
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

/// Port of `asked_not_set`: a message the checklist took nothing from, whose words ask a question.
pub fn asked_not_set(note: Value, view: Option<Value>, note_id: String) -> Result<bool, String> {
    let text = text_at(&note, "text")?;
    let view = view.filter(|v| !v.is_null());
    let blank = joined(&text).is_empty();
    Ok(!blank && view.is_some() && talk::asks(text)? && talk::took_nothing(note, view, note_id)?)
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
