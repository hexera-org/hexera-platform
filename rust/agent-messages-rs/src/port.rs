//! The Rust port of `src/meshpipeline/agents/intake/agent_messages.py`: the model's messages for an intake turn - the
//! conversation as the model is sent it, the faces a message picked named after its words, the user's pictures and
//! the part's or the mesh's renders placed, and the no-vision line.
//!
//! A lone surrogate (a chat text cut mid-emoji) travels inside the port as U+10F800+k for U+D800+k, since a Rust str
//! cannot hold one ([`unlone`]), and goes back to the bindings as Python's own (`$codepoints`, [`relone`]).

#![forbid(unsafe_code)]

use ground_plane_rs::port::{iterate, type_name};
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, items_of, py_dict, py_type};
use turn_rs::port::{at, at_or, is_mapping, items, lone, py_str, serialise_transcript};
use vocabulary_rs::port::truthy;

/// The newest turn's pictures the model is shown at most.
const MAX_TURN_PICTURES: usize = 4;
const NO_VISION_LINE: &str = "The picture could not be looked at here; it is kept with your notes.";
const PICKED_LINE: &str = "[Picked on the model with this message: {picks}.]";
const PICKED_NUMBERS: &str = concat!(
    " [Their measured numbers on the delivered mesh are in the system text under ",
    "at_the_place_they_picked: \"this face\", \"here\" and \"this hole\" mean these.]",
);
const LONE: u32 = 0x10F800;
const REFUSED: &str = "ValueError: a str holding U+10F800..U+10FFFF is not read by this port";
const UNSEEN: &str = "You cannot see pictures here; the application tells the user so. A number they want applied must be typed.]";
const SURROGATE: u32 = 0xD800;

/// A dict's items, in order, with keys of any kind.
type Pairs = Vec<(Value, Value)>;
type R<T> = Result<T, String>;

// ------------------------------------------------------------------------------------------------
// Python's values

/// Every str of a value, dict keys too, through `f` (a dict whose keys stop being strs crosses as `$dict`).
fn walk(v: Value, f: &dyn Fn(Value) -> R<Value>) -> R<Value> {
    if v.is_string() || lone(&v).is_some() {
        return f(v);
    }
    if let Some(pairs) = items_of(&v) {
        let pairs = pairs
            .into_iter()
            .map(|(k, x)| Ok((walk(k, f)?, walk(x, f)?)));
        return Ok(dict_value(pairs.collect::<R<_>>()?));
    }
    Ok(match v {
        Value::Array(a) => Value::Array(a.into_iter().map(|x| walk(x, f)).collect::<R<_>>()?),
        Value::Object(m) => Value::Object(
            m.into_iter()
                .map(|(k, x)| Ok((k, walk(x, f)?)))
                .collect::<R<_>>()?,
        ),
        other => other,
    })
}

/// A value from the bindings with each lone surrogate carried; a str holding the carried range itself is refused.
fn unlone(v: Value) -> R<Value> {
    let refused = |t: &str| t.chars().any(|c| u32::from(c) >= LONE);
    walk(v, &|s| match lone(&s) {
        Some(points) => Ok(json!(
            points.into_iter().filter_map(carry).collect::<String>()
        )),
        None if s.as_str().is_some_and(refused) => Err(REFUSED.into()),
        None => Ok(s),
    })
}

/// A value for the bindings: each carried lone surrogate back as Python's own (`$codepoints`).
fn relone(v: Value) -> Value {
    let back = |s: Value| {
        let text = s.as_str().unwrap_or_default();
        Ok(match text.chars().any(|c| u32::from(c) >= LONE) {
            true => json!({ "$codepoints": text.chars().map(point).collect::<Vec<_>>() }),
            false => s,
        })
    };
    walk(v.clone(), &back).unwrap_or(v)
}

/// A character's code point as Python's str holds it.
fn point(c: char) -> u32 {
    let n = u32::from(c);
    if n >= LONE { n - LONE + SURROGATE } else { n }
}

/// A code point as the port carries it.
fn carry(p: u32) -> Option<char> {
    char::from_u32(p + u32::from((SURROGATE..0xE000).contains(&p)) * (LONE - SURROGATE))
}

/// `str(v)`: in a repr, a carried lone surrogate written as Python writes it (`\ud83d`).
fn text(v: &Value) -> R<String> {
    let s = py_str(v)?;
    if v.is_string() {
        return Ok(s);
    }
    let fix = |piece: &str| {
        let mut parts = piece.split("\\U");
        let mut out = parts.next().unwrap_or_default().to_owned();
        for part in parts {
            let p = part.get(..8).and_then(|h| u32::from_str_radix(h, 16).ok());
            match p.filter(|p| *p >= LONE) {
                Some(p) => out += &format!("\\u{:04x}{}", p - LONE + SURROGATE, &part[8..]),
                None => out += &format!("\\U{part}"),
            }
        }
        out
    };
    Ok(s.split("\\\\").map(fix).collect::<Vec<_>>().join("\\\\"))
}

/// `str(v or alt)`.
fn text_or(v: &Value, alt: &str) -> R<String> {
    if truthy(v) {
        text(v)
    } else {
        Ok(alt.to_owned())
    }
}

/// Python's `str.isspace`.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

fn strip(s: &str) -> &str {
    s.trim_matches(space)
}

/// `s` and a line break after it, or nothing.
fn lead(s: &str) -> String {
    format!("{s}{}", if s.is_empty() { "" } else { "\n" })
}

/// `len(v)`, with Python's error for what has none.
fn len(v: &Value) -> R<usize> {
    let kind = type_name(v);
    let all = iterate(v).map_err(|_| format!("TypeError: object of type '{kind}' has no len()"));
    Ok(all?.len())
}

/// `[dict(m) for m in v]`, with Python's errors.
fn copies(v: &Value) -> R<Vec<Pairs>> {
    let mut out = Vec::new();
    for m in iterate(v)? {
        let kind = py_type(&m);
        if !truthy(&m) && !matches!(kind, "dict" | "list" | "tuple" | "str" | "set" | "bytes") {
            return Err(format!("TypeError: '{kind}' object is not iterable"));
        }
        out.push(py_dict(&Some(m))?);
    }
    Ok(out)
}

/// The dicts copied back to values.
fn rebuilt(out: Vec<Pairs>) -> Value {
    Value::Array(out.into_iter().map(dict_value).collect())
}

/// The mappings among `iter(v)`.
fn dicts(v: &Value) -> R<Vec<Value>> {
    Ok(iterate(v)?.into_iter().filter(is_mapping).collect())
}

/// `d.get(key)` on a dict's items.
fn get<'a>(d: &'a Pairs, key: &str) -> &'a Value {
    static NONE: Value = Value::Null;
    d.iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map_or(&NONE, |(_, x)| x)
}

/// `d[key] = x` on a dict's items: in place when the key is there, else last.
fn set(d: &mut Pairs, key: &str, x: Value) {
    match d.iter_mut().find(|(k, _)| k.as_str() == Some(key)) {
        Some(slot) => slot.1 = x,
        None => d.push((json!(key), x)),
    }
}

/// `text in SYNTHETIC_NUDGES`: the application's own nudge lines, as the turn's transcript marks them.
fn is_nudge(text: &Value) -> R<bool> {
    if !text.is_string() {
        return Ok(false);
    }
    let kept = serialise_transcript(json!([{ "role": "user", "content": text }]), String::new())?;
    Ok(kept.first().is_some_and(|m| m.get("_synthetic").is_some()))
}

fn image(url: &Value) -> Value {
    json!({ "type": "image_url", "image_url": { "url": url } })
}

// ------------------------------------------------------------------------------------------------
// the exports

/// Port of `mark_of_turn`: the mark on the delivered mesh the newest message was made at, or None.
pub fn mark_of_turn(state: Value, last_user: Value) -> Result<Option<Value>, String> {
    let (state, last_user) = (unlone(state)?, unlone(last_user)?);
    let said = text_or(&at_or(&last_user, "content")?, "")?;
    if strip(&said).is_empty() {
        return Ok(None);
    }
    let notes = items(&at(&state, "user_notes")?)?;
    for note in notes.iter().rev().filter(|n| is_mapping(n)) {
        let mark = at(note, "mark")?;
        if is_mapping(&mark) && strip(&text_or(&at(note, "text")?, "")?) == strip(&said) {
            return Ok(Some(relone(rebuilt(copies(&json!([mark]))?)[0].clone())));
        }
    }
    Ok(None)
}

/// Port of `picks_named`: the faces or bodies a message carries, named.
pub fn picks_named(m: Value) -> Result<Value, String> {
    Ok(relone(json!(names(&unlone(m)?)?)))
}

fn names(m: &Value) -> R<String> {
    let mut out = Vec::new();
    for f in items(&at(m, "faces")?)? {
        if is_mapping(&f) && truthy(&at(&f, "id")?) {
            let (label, fid) = (
                strip(&text_or(&at(&f, "label")?, "")?).to_owned(),
                text(&at(&f, "id")?)?,
            );
            out.push(match (label.is_empty(), label.contains(&fid)) {
                (false, false) => format!("{label} ({fid})"),
                (true, _) => fid,
                (false, true) => label,
            });
        } else if f.as_str().is_some_and(|s| !s.is_empty()) {
            out.push(text(&f)?);
        }
    }
    out.truncate(20);
    Ok(out.join("; "))
}

/// Port of `build_llm_messages`: the system text, then the conversation's user and assistant turns as said.
pub fn build_llm_messages(
    system: Value,
    state_messages: Value,
    place_held: bool,
) -> Result<Vec<Value>, String> {
    let (system, said) = (unlone(system)?, iterate(&unlone(state_messages)?)?);
    let mut messages = vec![relone(json!({ "role": "system", "content": system }))];
    let mut newest = None;
    for (i, m) in said.iter().enumerate() {
        if is_mapping(m) && at(m, "role")? == "user" {
            newest = Some(i);
        }
    }
    for (i, m) in said.iter().enumerate().filter(|(_, m)| is_mapping(m)) {
        let role = at(m, "role")?;
        if role != "user" && role != "assistant" {
            continue;
        }
        let content = items_of(m).and_then(|d| d.into_iter().find(|(k, _)| k == "content"));
        let mut words = text(&content.map_or(json!(""), |(_, x)| x))?;
        let picks = (role == "user").then(|| names(m)).transpose()?;
        let picks = picks.unwrap_or_default();
        if !picks.is_empty() {
            words = lead(words.trim_end_matches(space)) + &PICKED_LINE.replace("{picks}", &picks);
            if place_held && newest == Some(i) {
                words += PICKED_NUMBERS;
            }
        }
        messages.push(relone(json!({ "role": role, "content": words })));
    }
    Ok(messages)
}

/// Port of `pictures_of`: a message's attached pictures.
pub fn pictures_of(m: Value) -> Result<Vec<Value>, String> {
    Ok(pictures(&unlone(m)?)?.into_iter().map(relone).collect())
}

fn pictures(m: &Value) -> R<Vec<Value>> {
    let mut out = Vec::new();
    if is_mapping(m) {
        let all = items(&at(m, "attachments")?)?;
        for a in all.into_iter().filter(is_mapping) {
            if at(&a, "kind")? == "image" && truthy(&at(&a, "id")?) {
                out.push(a);
            }
        }
    }
    Ok(out)
}

/// Port of `with_part_views`: pictures after the newest user turn's words, under `caption` (`""` by default).
pub fn with_part_views(
    llm_messages: Value,
    views: Value,
    caption: Option<Value>,
) -> Result<Value, String> {
    let (llm, views) = (unlone(llm_messages)?, unlone(views)?);
    let caption = unlone(caption.unwrap_or_else(|| json!("")))?;
    if !truthy(&views) {
        return Ok(relone(llm));
    }
    let mut out = copies(&llm)?;
    let Some(i) = out.iter().rposition(|m| *get(m, "role") == "user") else {
        return Ok(relone(llm));
    };
    let mut parts = match get(&out[i], "content") {
        Value::Array(content) => content.clone(),
        content => vec![json!({ "type": "text", "text": text_or(content, "")? })],
    };
    let said = match truthy(&caption) {
        true => format!("({})", text(&caption)?),
        false => format!(
            "(Renders of their part, {} views, as the app drew it after the upload.)",
            len(&views)?
        ),
    };
    parts.push(json!({ "type": "text", "text": said }));
    parts.extend(iterate(&views)?.iter().map(image));
    set(&mut out[i], "content", Value::Array(parts));
    Ok(relone(rebuilt(out)))
}

/// Port of `shows_a_picture`: whether a picture itself is in what the model is sent.
pub fn shows_a_picture(llm_messages: Value) -> Result<bool, String> {
    for m in dicts(&unlone(llm_messages)?)? {
        for p in at(&m, "content")?.as_array().into_iter().flatten() {
            if is_mapping(p) && at(p, "type")? == "image_url" {
                return Ok(true);
            }
        }
    }
    Ok(false)
}

/// Port of `with_no_vision_line`: the reply ending with NO_VISION_LINE when this turn's picture went unseen.
pub fn with_no_vision_line(
    reply: Value,
    state_messages: Value,
    shown: bool,
) -> Result<Value, String> {
    let Value::String(reply) = unlone(reply)? else {
        return Err("TypeError: argument 'reply' must be a str".into());
    };
    let mut said = Vec::new();
    for m in items(&unlone(state_messages)?)? {
        if is_mapping(&m) && !truthy(&at(&m, "_synthetic")?) {
            said.push(m);
        }
    }
    let roles = said.iter().map(|m| at(m, "role")).collect::<R<Vec<_>>>()?;
    let Some(last) = roles.iter().rposition(|r| r == "user").filter(|_| !shown) else {
        return Ok(relone(json!(reply)));
    };
    let answered = pictures(&said[last])?.is_empty() || reply.contains(NO_VISION_LINE);
    let answered = answered || roles[last + 1..].iter().any(|r| r == "assistant");
    let kept = reply.trim_end_matches(space);
    let out = match (answered, kept.is_empty()) {
        (true, _) => reply.clone(),
        (false, true) => NO_VISION_LINE.to_owned(),
        (false, false) => format!("{kept}\n\n{NO_VISION_LINE}"),
    };
    Ok(relone(json!(out)))
}

/// Port of `with_pictures_data`: `with_pictures` with each picture's data URL given by its id.
pub fn with_pictures_data(
    llm_messages: Value,
    state_messages: Value,
    vision: bool,
    loaded: Value,
) -> Result<Value, String> {
    let (llm, loaded) = (unlone(llm_messages)?, unlone(loaded)?);
    let mut users = Vec::new();
    for m in dicts(&unlone(state_messages)?)? {
        if at(&m, "role")? == "user" && !truthy(&at(&m, "_synthetic")?) {
            users.push(m);
        }
    }
    let seen = users
        .iter()
        .map(pictures)
        .find(|p| !p.as_ref().is_ok_and(Vec::is_empty));
    if seen.transpose()?.is_none() {
        return Ok(relone(llm));
    }
    let mut out = copies(&llm)?;
    let mut real = Vec::new();
    for (i, m) in out.iter().enumerate() {
        let user = *get(m, "role") == "user" && !truthy(get(m, "_synthetic"));
        if user && !is_nudge(get(m, "content"))? {
            real.push(i);
        }
    }
    for (j, (&i, m)) in real.iter().zip(&users).enumerate() {
        let pics = pictures(m)?;
        if pics.is_empty() {
            continue;
        }
        let mut names = Vec::new();
        for p in &pics {
            names.push(text_or(&at(p, "name")?, "picture")?);
        }
        let (names, words) = (names.join(", "), text_or(get(&out[i], "content"), "")?);
        let said = |s: String| json!(lead(&words) + &s);
        let content = if j + 1 != users.len() {
            said(format!("[the user attached a picture earlier: {names}]"))
        } else if !vision {
            said(format!("[the user attached a picture: {names}. {UNSEEN}"))
        } else {
            let mut urls = Vec::new();
            for p in pics.iter().take(MAX_TURN_PICTURES) {
                urls.push(at(&loaded, &text(&at(p, "id")?)?)?);
            }
            urls.retain(truthy);
            let first = text_or(&json!(words), &format!("(a picture: {names})"))?;
            let mut parts = vec![json!({ "type": "text", "text": first })];
            parts.extend(urls.iter().map(image));
            let unread = format!(
                "{words}\n[the user attached a picture that could not be read now: {names}]"
            );
            (!urls.is_empty())
                .then(|| Value::Array(parts))
                .unwrap_or(json!(unread))
        };
        set(&mut out[i], "content", content);
    }
    Ok(relone(rebuilt(out)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_pick_is_named_after_the_words() {
        let said = json!([{"role": "user", "content": "this one ", "faces": [{"id": "Face_3", "label": "Hole"}]}]);
        let out = build_llm_messages(json!("sys"), said, true).unwrap();
        assert_eq!(out.len(), 2);
        let text = out[1]["content"].as_str().unwrap();
        assert!(
            text.starts_with("this one\n[Picked on the model with this message: Hole (Face_3).]")
        );
        assert!(text.ends_with("mean these.]"));
    }

    #[test]
    fn a_picture_unseen_is_said_once() {
        let said = json!([{"role": "user", "content": "x", "attachments": [{"kind": "image", "id": "a"}]}]);
        let out = with_no_vision_line(json!("Ok. "), said.clone(), false).unwrap();
        let line = out.as_str().unwrap();
        assert!(line.ends_with(NO_VISION_LINE) && line.starts_with("Ok.\n\n"));
        assert_eq!(with_no_vision_line(out.clone(), said, false).unwrap(), out);
    }

    #[test]
    fn a_lone_surrogate_goes_back_as_it_came() {
        let said =
            json!([{"role": "user", "content": {"$utf16": [104, 55357]}, "faces": ["Face_1"]}]);
        let out = build_llm_messages(json!("s"), said, false).unwrap();
        assert_eq!(out[1]["content"]["$codepoints"][1], json!(55357));
        let carried = String::from(char::from_u32(LONE).unwrap_or_default());
        assert_eq!(text(&json!([carried])).unwrap(), "['\\ud800']");
        assert_eq!(text(&json!(["\\U0010f800"])).unwrap(), "['\\\\U0010f800']");
    }

    #[test]
    fn a_nudge_is_known_by_its_text() {
        assert!(!is_nudge(&json!("hello")).unwrap());
        assert!(!is_nudge(&json!(["hello"])).unwrap());
    }
}
