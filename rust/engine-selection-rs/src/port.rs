//! The Rust port of `src/meshpipeline/agents/intake/engine_selection.py`: which engine the user chose, read from
//! their own words, and the selection's states. What reads the clock or makes an id stays Python; its `*_at` form,
//! given `now` and `new_id`, is ported here.

#![forbid(unsafe_code)]

use std::cmp::Ordering;
use std::sync::OnceLock;

use engine_text_rs::port::{compile, found, sub, translate};
use fancy_regex::Regex;
use num_bigint::BigInt;
use patch_names_rs::port::casefold;
use serde_json::{Map, Value, json};
use unicode_general_category::{GeneralCategory as G, get_general_category};
use unit_clarification_rs::port::{self as uc, lower};
use vocabulary_rs::port::{engines_named_in, str_or_empty};

const PROPOSED_TTL_S: f64 = 900.0;
const CONFIRMED_TTL_S: f64 = 3600.0;
const NO_SELECTION: &str = "no_selection";
const PROPOSED: &str = "proposed_selection";
const CONFIRMED: &str = "confirmed_selection";
const REASON_MAX_CHARS: usize = 160;

const ASSENT: &str = "yes y yep yeah yup sure ok okay fine go ahead goahead agree agreed confirm confirmed correct right \
    proceed select use keep choose pick alright absolutely definitely certainly affirmative";
const FILLER: &str = "please thanks thank you then now just lets let us s t d ll ve re m and that this it one the with is \
    be good great perfect sounds works me for i we do so engine mesher as proposed suggested";
const NEGATION: &str = "not dont never cancel stop";
const DECLINE_FIRST: &str = "not dont never cancel stop no nope nah wait hold";
const DECLINE_IDIOMS: [&str; 8] = [
    "not think",
    "not really",
    "rather not",
    "prefer not",
    "no way",
    "not yet",
    "not now",
    "changed my mind",
];
const RETRACT: &str = "forget";
const YES_TO: &str = "to on for about";
const CHOICE_PLAIN: &str = "but instead after all anyway actually";
const NEGATED_ADVERBS: &str = "ever really even actually exactly necessarily particularly honestly";
const RETRACT_WHOLE: &str = "about all everything whole thing entirely completely totally altogether actually really \
    honestly anyway anyways";
const YES: &str =
    "yes yep yeah yup sure ok okay agree agreed confirm confirmed goahead affirmative";
const BREAK_WORD: &str = "xbreak";
const QUESTION_WORD: &str = "xquestion";
const INTENSIFIERS: &str = "definitely absolutely certainly surely";
const CHOICE: &str = "want like need prefer choose select use pick take keep go fancy wish";
const CHOOSING: &str = "want like need prefer choose select use pick take keep go fancy wish make switch change try goahead";
const ENGINE_WORD: &str = "xengine";
const PRONOUNS: &str = "it that this";
const IDIOMS: [&str; 3] = ["no problem", "no worries", "why not"];
const HEDGES: &str = "maybe perhaps possibly probably might wonder wondering whether unsure consider considering thinking";
const ASKING_FIRST: &str = "what how why which whether";
const ASKING_MODALS: &str = "should shall would could can may might do does did will";
const LEAD_INS: &str = "hmm hm hmmm um umm uh er erm oh ah well rather";

macro_rules! pattern {
    ($name:ident, $pattern:expr, $ignorecase:expr) => {
        fn $name() -> &'static Regex {
            static R: OnceLock<Regex> = OnceLock::new();
            R.get_or_init(|| compile(&translate($pattern, $ignorecase)))
        }
    };
}

pattern!(contraction, r"n['’]t\b", false);
pattern!(clause_break, r"[,;:!?()]|\.(?!\d)|\s[-–—]+\s|[–—]", false);
pattern!(
    not_knowing,
    r"\b(?:i\s+)?(?:do\s+not|don['’]?t)\s+know\b|\bno\s+(?:idea|clue)\b",
    true
);
pattern!(
    mesh_with,
    r"\b(?:with|using|via|by|prefer\w*|wants?|wanted|need\w*|please)\b",
    true
);
pattern!(
    tells_of,
    concat!(
        r"\b(?:fail\w*|crash\w*|broke\w*|tried|last\s+time|before|earlier|previous\w*|worse|",
        r"bad|problems?|issues?|errors?)\b"
    ),
    true
);
pattern!(reason_lead, r"^(?:because|since|as)\s+", true);

// ------------------------------------------------------------------------------------------------
// text and values as Python reads them

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

fn listed(words: &str, w: &str) -> bool {
    words.split(' ').any(|x| x == w)
}

/// `str.islower()` of one character: Lowercase as Unicode 15.0 has it (Rust's tables are newer).
fn islower(c: char) -> bool {
    match get_general_category(c) {
        G::LowercaseLetter => true,
        G::Unassigned => false,
        _ => c.is_lowercase(),
    }
}

/// `(engine or "").strip().lower()`.
fn key_of(engine: &str) -> String {
    lower(engine.trim_matches(space))
}

/// `re.sub(r"\s+", " ", text).strip()`.
fn one_spaced(text: &str) -> String {
    text.split(space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

fn norm(text: &str) -> String {
    casefold(&one_spaced(text))
}

/// `re.sub(r"[^0-9a-z]+", " ", text)`.
fn bare(text: &str) -> String {
    let mut out = String::new();
    for c in text.chars() {
        if c.is_ascii_digit() || c.is_ascii_lowercase() {
            out.push(c);
        } else if !out.ends_with(' ') {
            out.push(' ');
        }
    }
    out
}

/// `re.sub(rf"(?<![0-9a-z]){re.escape(name)}(?![0-9a-z])", with, text)` on ASCII text.
fn replace_name(text: &str, name: &str, with: &str) -> String {
    let word = |b: Option<&u8>| b.is_some_and(|b| b.is_ascii_digit() || b.is_ascii_lowercase());
    let bytes = text.as_bytes();
    let (mut out, mut last, mut from) = (String::new(), 0, 0);
    while let Some(at) = text[from..].find(name).map(|i| i + from) {
        let end = at + name.len();
        if word(at.checked_sub(1).and_then(|p| bytes.get(p))) || word(bytes.get(end)) {
            from = at + 1;
            continue;
        }
        out.push_str(&text[last..at]);
        out.push_str(with);
        (last, from) = (end, end);
    }
    out + &text[last..]
}

fn repr(v: &Value) -> Result<String, String> {
    let list = str_or_empty(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

fn label(engine: &str, article: &str) -> Result<String, String> {
    registry_rs::port::engine_label(engine.to_owned(), false, article.to_owned())
}

/// `(engine_label(engine), *engine_spellings(engine))`.
fn spellings(engine: &str) -> Result<Vec<String>, String> {
    let mut out = vec![label(engine, "")?];
    let all = vocabulary_rs::port::engine_spellings(engine.to_owned())?;
    out.extend(
        uc::iterate(&all)
            .unwrap_or_default()
            .iter()
            .filter_map(|s| s.as_str().map(str::to_owned)),
    );
    Ok(out)
}

/// `sorted({engine, *spellings}, key=len, reverse=True)`.
fn longest_first(engine: &str) -> Result<Vec<String>, String> {
    let mut out = vec![engine.to_owned()];
    for s in spellings(engine)? {
        if !out.contains(&s) {
            out.push(s);
        }
    }
    out.sort_by_key(|s| std::cmp::Reverse(s.chars().count()));
    Ok(out)
}

/// A number as the bindings carry it.
fn num(x: f64) -> Value {
    match x {
        x if x.is_nan() => json!({ "$num": "NaN" }),
        x if x.is_infinite() => json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } }),
        x => json!(x),
    }
}

fn pair(first: Value, why: &str) -> Value {
    json!({ "$tuple": [first, why] })
}

// ------------------------------------------------------------------------------------------------
// the user's words

fn hedged(clause: &[String]) -> bool {
    let first = clause.first().map_or("", String::as_str);
    clause.iter().any(|w| listed(HEDGES, w))
        || (!clause.is_empty() && listed(ASKING_FIRST, first))
        || (clause.len() > 1
            && listed(ASKING_MODALS, first)
            && (clause[1] == "i" || clause[1] == "we"))
}

/// `_tokens`: the message as bare words, the engine's own names one token or nothing.
fn tokens(
    engine: &str,
    message: &str,
    keep_engine: bool,
    keep_breaks: bool,
) -> Result<Vec<String>, String> {
    let mut text = sub(contraction(), &casefold(message), |_| " not".to_owned());
    if keep_breaks {
        text = text.replace('?', &format!(" {QUESTION_WORD} "));
        text = sub(clause_break(), &text, |_| format!(" {BREAK_WORD} "));
    }
    text = bare(&text);
    let mut names = longest_first(engine)?;
    for sibling in siblings(engine)? {
        names.extend(longest_first(&sibling)?);
    }
    let with = if keep_engine {
        format!(" {ENGINE_WORD} ")
    } else {
        " ".to_owned()
    };
    for name in names {
        let name = bare(&casefold(&name));
        if !name.trim().is_empty() {
            text = replace_name(&text, name.trim(), &with);
        }
    }
    text = format!(" {text} ");
    for idiom in IDIOMS {
        text = text.replace(&format!(" {idiom} "), " ");
    }
    text = text.replace(" go ahead ", " goahead ");
    Ok(text.split_whitespace().map(str::to_owned).collect())
}

/// Port of `plain_assent`: a plain yes to the question that named the engine.
pub fn plain_assent(engine: String, message: String) -> Result<bool, String> {
    assents(&engine, &message)
}

fn assents(engine: &str, message: &str) -> Result<bool, String> {
    if consent_rs::port::is_yes(message.to_owned())? {
        return Ok(true);
    }
    let words = tokens(engine, message, false, false)?;
    let mut words = words.iter().filter(|w| !listed(FILLER, w)).peekable();
    Ok(words.peek().is_some() && words.all(|w| listed(ASSENT, w)))
}

fn stands_for_the_engine(raw: &[String], j: usize) -> bool {
    raw[j] == ENGINE_WORD
        || (listed(PRONOUNS, &raw[j]) && raw.get(j + 1).is_none_or(|w| listed(FILLER, w)))
}

fn takes_back_a_yes(obj: &[String]) -> bool {
    obj.iter().enumerate().any(|(j, w)| {
        let aimed = obj.get(j + 1).is_some_and(|t| listed(YES_TO, t))
            && obj.iter().skip(j + 2).any(|t| !listed(FILLER, t));
        listed(YES, w) && !aimed
    })
}

fn retracts(obj: &[String]) -> bool {
    obj.iter().any(|w| w == ENGINE_WORD)
        || takes_back_a_yes(obj)
        || obj
            .iter()
            .all(|w| listed(FILLER, w) || listed(RETRACT_WHOLE, w))
}

/// The clause's words but the engine and the fillers.
fn rest_of(clause: &[String]) -> Vec<&String> {
    clause
        .iter()
        .filter(|w| *w != ENGINE_WORD && !listed(FILLER, w))
        .collect()
}

fn chooses_the_engine(clause: &[String]) -> bool {
    if !clause.iter().any(|w| w == ENGINE_WORD) || hedged(clause) {
        return false;
    }
    let rest = rest_of(clause);
    let picks = |w: &str| listed(ASSENT, w) || listed(CHOICE, w);
    rest.iter().any(|w| picks(w)) && rest.iter().all(|w| picks(w) || listed(CHOICE_PLAIN, w))
}

/// The message's clauses, each with whether it ended in a question mark.
fn clauses(engine: &str, message: &str) -> Result<Vec<(Vec<String>, bool)>, String> {
    let mut out = Vec::new();
    let mut clause = Vec::new();
    for w in tokens(engine, message, true, true)? {
        if w == BREAK_WORD || w == QUESTION_WORD {
            out.push((std::mem::take(&mut clause), w == QUESTION_WORD));
        } else {
            clause.push(w);
        }
    }
    out.push((clause, false));
    Ok(out)
}

fn retracts_the_answer(engine: &str, message: &str) -> Result<bool, String> {
    let mut retracted = false;
    for (clause, asked) in clauses(engine, message)? {
        if retracted && !asked && chooses_the_engine(&clause) {
            retracted = false;
        }
        if clause
            .iter()
            .enumerate()
            .any(|(i, w)| w == RETRACT && retracts(&clause[i + 1..]))
        {
            retracted = true;
        }
    }
    Ok(retracted)
}

/// Port of `declines`: whether the message refuses the engine.
pub fn declines(engine: String, message: String) -> Result<bool, String> {
    refuses(&engine, &message)
}

fn refuses(engine: &str, message: &str) -> Result<bool, String> {
    let raw = tokens(engine, message, true, false)?;
    let words: Vec<&str> = rest_of(&raw).into_iter().map(String::as_str).collect();
    let (Some(first), Some(last)) = (words.first(), words.last()) else {
        return Ok(false);
    };
    if listed(DECLINE_FIRST, first) || listed(NEGATION, last) {
        return Ok(true);
    }
    let phrase = format!(" {} ", words.join(" "));
    let idiom =
        |i: &&str| phrase.starts_with(&format!(" {i} ")) || phrase.ends_with(&format!(" {i} "));
    if DECLINE_IDIOMS.iter().any(idiom) || retracts_the_answer(engine, message)? {
        return Ok(true);
    }
    Ok(raw.iter().enumerate().any(|(i, w)| {
        if !listed(NEGATION, w) {
            return false;
        }
        let v = i
            + 1
            + raw[i + 1..]
                .iter()
                .take_while(|w| listed(NEGATED_ADVERBS, w))
                .count();
        (i > 0 && listed(INTENSIFIERS, &raw[i - 1]))
            || (raw.get(v).is_some_and(|w| listed(CHOICE, w))
                && (v + 1..(v + 4).min(raw.len())).any(|j| stands_for_the_engine(&raw, j)))
    }))
}

/// Port of `short_siblings`: engines whose name is the leading part of `engine`'s own.
pub fn short_siblings(engine: String) -> Result<Value, String> {
    let mut out = siblings(&engine)?;
    out.sort_unstable();
    Ok(json!({ "$set": out }))
}

fn siblings(engine: &str) -> Result<Vec<String>, String> {
    let own = key_of(engine);
    let names = |e: &str| -> Result<Vec<String>, String> {
        Ok(spellings(e)?
            .iter()
            .map(|s| norm(s))
            .filter(|s| !s.is_empty())
            .collect())
    };
    let mine = names(&own)?;
    let mut out = Vec::new();
    for n in registry_rs::port::engine_names()? {
        let theirs = names(&n)?;
        if n != own
            && mine
                .iter()
                .any(|m| theirs.iter().any(|s| m.starts_with(&format!("{s} "))))
        {
            out.push(n);
        }
    }
    Ok(out)
}

fn only_shortens(engine: &str, message: &str, named: &[String]) -> Result<bool, String> {
    let short = siblings(engine)?;
    Ok(!named.is_empty() && named.iter().all(|n| short.contains(n)) && assents(engine, message)?)
}

/// Port of `names_another_engine`.
pub fn names_another_engine(engine: String, message: String) -> Result<bool, String> {
    names_another(&engine, &message)
}

fn names_another(engine: &str, message: &str) -> Result<bool, String> {
    let named = engines_named_in(message.to_owned(), key_of(engine))?;
    Ok(!named.is_empty() && !only_shortens(engine, message, &named)?)
}

/// The user's latest text that names an engine, when it names `want` alone, asks nothing and declines nothing.
fn latest_word(want: &str, user_texts: &Value) -> Result<Option<String>, String> {
    let texts = if str_or_empty(user_texts)?.is_empty() {
        Vec::new()
    } else {
        uc::iterate(user_texts).ok_or_else(|| {
            format!(
                "TypeError: '{}' object is not iterable",
                uc::py_type(user_texts)
            )
        })?
    };
    for said in texts.iter().rev() {
        let said = str_or_empty(said)?;
        let named = engines_named_in(said.clone(), String::new())?;
        if named.is_empty() {
            if refuses(want, &said)? {
                return Ok(None);
            }
            continue;
        }
        let taken = named == [want] && !said.contains('?') && !refuses(want, &said)?;
        return Ok(taken.then_some(said));
    }
    Ok(None)
}

/// Port of `user_chose`: whether the user's own words already chose `engine`.
pub fn user_chose(engine: String, user_texts: Value) -> Result<bool, String> {
    let want = key_of(&engine);
    latest_word(&want, &user_texts)?.map_or(Ok(false), |said| chooses_in(&want, &said))
}

/// Port of `user_leans_to`: `user_chose`, or a short message of only the engine and words known to choose it.
pub fn user_leans_to(engine: String, user_texts: Value) -> Result<bool, String> {
    let want = key_of(&engine);
    let Some(said) = latest_word(&want, &user_texts)? else {
        return Ok(false);
    };
    if chooses_in(&want, &said)? {
        return Ok(true);
    }
    let words = tokens(&want, &said, true, false)?;
    let plain = |w: &String| {
        w == ENGINE_WORD
            || [FILLER, CHOICE_PLAIN, ASSENT, CHOICE, LEAD_INS]
                .iter()
                .any(|words| listed(words, w))
    };
    Ok(!hedged(&words) && words.iter().all(plain))
}

fn chooses_in(engine: &str, message: &str) -> Result<bool, String> {
    Ok(clauses(engine, message)?.iter().any(|(clause, _)| {
        let Some(at) = clause
            .iter()
            .position(|w| w == ENGINE_WORD)
            .filter(|_| !hedged(clause))
        else {
            return false;
        };
        let before = &clause[..at];
        rest_of(clause).is_empty()
            || chooses_the_engine(clause)
            || (before.iter().any(|w| listed(CHOOSING, w))
                && !before.iter().any(|w| listed(NEGATION, w)))
    }))
}

/// Port of `quote_is_from_user`.
pub fn quote_is_from_user(quote: String, latest_user_message: String) -> Result<bool, String> {
    Ok(quoted(&quote, &latest_user_message))
}

fn quoted(quote: &str, message: &str) -> bool {
    let q = norm(quote);
    !q.is_empty() && norm(message).contains(&q)
}

/// Port of `user_named_engine`: whether the user's own words chose `engine`.
pub fn user_named_engine(
    engine: String,
    quote: String,
    latest_user_message: String,
) -> Result<bool, String> {
    Ok(quoted(&quote, &latest_user_message)
        && !consent_rs::port::is_yes(quote)?
        && !engine.trim_matches(space).is_empty())
}

/// Port of `leaves_it_to_us`: whether the user handed the choice back.
pub fn leaves_it_to_us(engine: String, message: String) -> Result<bool, String> {
    handed_back(&engine, &message)
}

fn handed_back(engine: &str, message: &str) -> Result<bool, String> {
    if !engines_named_in(message.to_owned(), String::new())?.is_empty() {
        return Ok(false);
    }
    let rest = sub(not_knowing(), message, |_| " ".to_owned());
    Ok(turn_rs::port::defers_to_default(json!(rest))? && !refuses(engine, &rest)?)
}

/// Port of `engine_chosen_in`: the one engine `text` plainly chooses, or "".
pub fn engine_chosen_in(text: String, with_words: bool) -> Result<String, String> {
    let named = engines_named_in(text.clone(), String::new())?;
    let [engine] = named.as_slice() else {
        return Ok(String::new());
    };
    if text.contains('?') || refuses(engine, &text)? {
        return Ok(String::new());
    }
    let told = || with_words && found(mesh_with(), &text) && !found(tells_of(), &text);
    Ok(if chooses_in(engine, &text)? || told() {
        engine.clone()
    } else {
        String::new()
    })
}

/// Port of `note_chooses_engine`.
pub fn note_chooses_engine(note: String, current: String) -> Result<String, String> {
    let engine = engine_chosen_in(note, false)?;
    if engine.is_empty() || engine == key_of(&current) {
        return Ok(String::new());
    }
    Ok(format!("Use {}", label(&engine, "")?))
}

// ------------------------------------------------------------------------------------------------
// the selection

/// Port of `state_at`.
pub fn state_at(sel: Option<Value>, now: f64) -> Result<String, String> {
    state(&sel.unwrap_or(Value::Null), now)
}

/// A time against a number, by value however large the int; None when either is NaN.
pub fn compare(now: f64, at: &Value) -> Option<Ordering> {
    let int = |v: &Value| admission_rules_rs::port::py_int(v).ok();
    if uc::py_type(at) != "int" || !now.is_finite() {
        let at = measured_setup_rs::port::float(at).or(now.is_infinite().then_some(0.0));
        return now.partial_cmp(&at?);
    }
    let whole = int(&num(now.trunc()))?.cmp(&int(at)?);
    Some(whole.then(now.fract().partial_cmp(&0.0)?))
}

/// `now > d.get("expires_at", 0)`, for the modules built on this one.
pub fn expired(d: &Value, now: f64) -> Result<bool, String> {
    let expires = if holds(d, "expires_at") {
        uc::get_in(d, "expires_at")?
    } else {
        json!(0)
    };
    let kind = uc::py_type(&expires);
    if !matches!(kind, "float" | "int" | "bool") {
        return Err(format!(
            "TypeError: '>' not supported between instances of 'float' and '{kind}'"
        ));
    }
    Ok(compare(now, &expires) == Some(Ordering::Greater))
}

/// `state_of` at `now`, for the modules built on this one.
pub fn state(sel: &Value, now: f64) -> Result<String, String> {
    if str_or_empty(sel)?.is_empty() || uc::items_of(sel).is_none() {
        return Ok(NO_SELECTION.into());
    }
    if expired(sel, now)? {
        return Ok(NO_SELECTION.into());
    }
    let said = str_or_empty(&uc::get_in(sel, "state")?)?;
    Ok(if said.is_empty() {
        NO_SELECTION.into()
    } else {
        said
    })
}

fn holds(sel: &Value, key: &str) -> bool {
    uc::items_of(sel).is_some_and(|items| items.iter().any(|(k, _)| k.as_str() == Some(key)))
}

/// `{**sel, ...}`: the selection with `fields` set, each new key after the old ones.
fn with(sel: &Value, fields: &[(&str, Value)]) -> Result<Map<String, Value>, String> {
    let mut out = Map::new();
    for (k, v) in uc::items_of(sel).unwrap_or_default() {
        let k = k.as_str().map(str::to_owned);
        out.insert(
            k.ok_or("NotImplementedError: a selection with keys other than str")?,
            v,
        );
    }
    for (k, v) in fields {
        out.insert((*k).to_owned(), v.clone());
    }
    Ok(out)
}

fn confirmed(sel: &Value, revision: &str, now: f64) -> Result<Value, String> {
    let fields = [
        ("state", json!(CONFIRMED)),
        ("confirmed_revision", json!(revision)),
        ("expires_at", num(now + CONFIRMED_TTL_S)),
    ];
    with(sel, &fields).map(Value::Object)
}

/// Port of `propose_at`.
pub fn propose_at(
    engine: String,
    session_id: String,
    owner_id: String,
    revision: String,
    user_msg_count: i64,
    now: f64,
    new_id: String,
) -> Result<Value, String> {
    Ok(json!({
        "id": new_id, "engine": key_of(&engine), "state": PROPOSED, "via": "conversation",
        "session": session_id, "owner": owner_id, "proposed_revision": revision,
        "proposed_msg_count": user_msg_count, "confirmed_revision": null, "expires_at": num(now + PROPOSED_TTL_S),
    }))
}

/// Port of `select_from_structured_input_at`.
pub fn select_from_structured_input_at(
    engine: String,
    session_id: String,
    owner_id: String,
    revision: String,
    now: f64,
    new_id: String,
) -> Result<Value, String> {
    Ok(json!({
        "id": new_id, "engine": key_of(&engine), "state": CONFIRMED, "via": "structured_input",
        "session": session_id, "owner": owner_id, "proposed_revision": revision,
        "confirmed_revision": revision, "expires_at": num(now + CONFIRMED_TTL_S),
    }))
}

const ANOTHER_OWNER: &str = "that engine selection belongs to a different session or owner";

fn is_theirs(sel: &Value, session_id: &str, owner_id: &str) -> Result<bool, String> {
    Ok(uc::get_in(sel, "session")? == session_id && uc::get_in(sel, "owner")? == owner_id)
}

/// `_answerable`: None when the proposal awaits this answer, else why it does not.
fn unanswerable(
    sel: &Value,
    session_id: &str,
    owner_id: &str,
    user_msg_count: Option<i64>,
    now: f64,
) -> Result<Option<&'static str>, String> {
    let st = state(sel, now)?;
    if st == CONFIRMED {
        return Ok(Some("that engine selection is already confirmed"));
    }
    if st != PROPOSED {
        return Ok(Some(concat!(
            "no engine selection is awaiting confirmation - call ",
            "propose_engine_selection first and let the user answer"
        )));
    }
    if !is_theirs(sel, session_id, owner_id)? {
        return Ok(Some(ANOTHER_OWNER));
    }
    if let Some(count) = user_msg_count.filter(|_| holds(sel, "proposed_msg_count")) {
        let asked = admission_rules_rs::port::py_int(&uc::get_in(sel, "proposed_msg_count")?)?;
        if BigInt::from(count) != asked + 1 {
            return Ok(Some(concat!(
                "that engine question is stale - the user has said something else since; ",
                "propose the engine again and let them answer it"
            )));
        }
    }
    Ok(None)
}

fn engine_of(sel: &Value) -> Result<String, String> {
    str_or_empty(&uc::get_in(sel, "engine")?)
}

/// Port of `confirm_at`: (the confirmed selection, "") or (None, why not).
#[expect(clippy::too_many_arguments, reason = "the original's parameters")]
pub fn confirm_at(
    sel: Option<Value>,
    session_id: String,
    owner_id: String,
    revision: String,
    quote: String,
    latest_user_message: String,
    user_msg_count: Option<i64>,
    now: f64,
) -> Result<Value, String> {
    let sel = sel.unwrap_or(Value::Null);
    let said = latest_user_message.as_str();
    if let Some(why) = unanswerable(&sel, &session_id, &owner_id, user_msg_count, now)? {
        return Ok(pair(Value::Null, why));
    }
    let engine = engine_of(&sel)?;
    if names_another(&engine, said)? {
        let why = [
            "the user named a different engine in their latest message, which is not ",
            &format!(
                "a confirmation of {} - call propose_engine_selection ",
                label(&engine, "")?
            ),
            "for the engine they named",
        ];
        return Ok(pair(Value::Null, &why.concat()));
    }
    if refuses(&engine, said)? {
        let why = concat!(
            "the user declined - they have not confirmed the engine; ask what they want ",
            "instead"
        );
        return Ok(pair(Value::Null, why));
    }
    if !assents(&engine, said)? && !quoted(&quote, said) {
        let why = concat!(
            "the words you quoted are not in the user's latest message - they have not ",
            "confirmed the engine; ask them"
        );
        return Ok(pair(Value::Null, why));
    }
    Ok(pair(confirmed(&sel, &revision, now)?, ""))
}

/// Port of `confirm_by_assent_at`: the selection a plain yes (or a hand-back) confirms, or None.
pub fn confirm_by_assent_at(
    sel: Option<Value>,
    session_id: String,
    owner_id: String,
    revision: String,
    latest_user_message: String,
    user_msg_count: i64,
    now: f64,
) -> Result<Option<Value>, String> {
    let sel = sel.unwrap_or(Value::Null);
    let said = latest_user_message.as_str();
    if unanswerable(&sel, &session_id, &owner_id, Some(user_msg_count), now)?.is_some() {
        return Ok(None);
    }
    let engine = engine_of(&sel)?;
    let yes = !names_another(&engine, said)?
        && (handed_back(&engine, said)? || (!refuses(&engine, said)? && assents(&engine, said)?));
    if yes {
        confirmed(&sel, &revision, now).map(Some)
    } else {
        Ok(None)
    }
}

/// The one other engine a message plainly chooses, when it is not a short name of the selected one.
fn other_choice(
    sel: &Value,
    message: &str,
    listed: Option<&[String]>,
) -> Result<Option<String>, String> {
    let named = engines_named_in(message.to_owned(), String::new())?;
    let [engine] = named.as_slice() else {
        return Ok(None);
    };
    let own = uc::get_in(sel, "engine")?;
    if listed.is_some_and(|l| !l.contains(engine)) || own == engine.as_str() {
        return Ok(None);
    }
    let left = only_shortens(&str_or_empty(&own)?, message, &named)?
        || message.contains('?')
        || refuses(engine, message)?
        || !chooses_in(engine, message)?;
    Ok((!left).then(|| engine.clone()))
}

/// Port of `choose_listed_at`: the user picks another engine the question listed.
#[expect(clippy::too_many_arguments, reason = "the original's parameters")]
pub fn choose_listed_at(
    sel: Option<Value>,
    session_id: String,
    owner_id: String,
    revision: String,
    latest_user_message: String,
    user_msg_count: i64,
    now: f64,
    new_id: String,
) -> Result<Option<Value>, String> {
    let sel = sel.unwrap_or(Value::Null);
    if unanswerable(&sel, &session_id, &owner_id, Some(user_msg_count), now)?.is_some() {
        return Ok(None);
    }
    let fits = uc::get_in(&uc::get_in(&sel, "recommendation")?, "fits")?;
    let mut shown = Vec::new();
    if !str_or_empty(&fits)?.is_empty() {
        let all = uc::iterate(&fits)
            .ok_or_else(|| format!("TypeError: '{}' object is not iterable", uc::py_type(&fits)))?;
        for f in all.iter().filter(|f| uc::items_of(f).is_some()) {
            shown.push(str_or_empty(&uc::get_in(f, "engine")?)?);
        }
    }
    let Some(engine) = other_choice(&sel, &latest_user_message, Some(&shown))? else {
        return Ok(None);
    };
    let out = with(&sel, &[("id", json!(new_id)), ("engine", json!(engine))])?;
    confirmed(&Value::Object(out), &revision, now).map(Some)
}

/// Port of `switch_by_words_at`: the user's own words override the engine the application chose.
pub fn switch_by_words_at(
    sel: Option<Value>,
    session_id: String,
    owner_id: String,
    revision: String,
    latest_user_message: String,
    now: f64,
    new_id: String,
) -> Result<Option<Value>, String> {
    let sel = sel.unwrap_or(Value::Null);
    if state(&sel, now)? != CONFIRMED
        || uc::get_in(&sel, "via")? != "the_best_fit"
        || !is_theirs(&sel, &session_id, &owner_id)?
    {
        return Ok(None);
    }
    let Some(engine) = other_choice(&sel, &latest_user_message, None)? else {
        return Ok(None);
    };
    let fields = [
        ("id", json!(new_id)),
        ("engine", json!(engine)),
        ("state", json!(CONFIRMED)),
        ("via", json!("conversation")),
        ("confirmed_revision", json!(revision)),
        ("expires_at", num(now + CONFIRMED_TTL_S)),
    ];
    let mut out = with(&sel, &fields)?;
    out.shift_remove("gap_question");
    Ok(Some(Value::Object(out)))
}

/// Port of `verify_confirmed_at`: (whether `engine` is the confirmed one, why not).
pub fn verify_confirmed_at(
    sel: Option<Value>,
    engine: String,
    session_id: String,
    owner_id: String,
    now: f64,
) -> Result<Value, String> {
    let sel = sel.unwrap_or(Value::Null);
    let no = |why: &str| Ok(pair(json!(false), why));
    match state(&sel, now)?.as_str() {
        NO_SELECTION => {
            return no(concat!(
                "no engine has been selected and confirmed by the user - an engine that was ",
                "only recommended or only proposed is NOT selected"
            ));
        }
        PROPOSED => {
            return no(concat!(
                "that engine is only PROPOSED - the user has not confirmed it yet; ask them ",
                "to confirm before checking admission"
            ));
        }
        _ => {}
    }
    if !is_theirs(&sel, &session_id, &owner_id)? {
        return no(ANOTHER_OWNER);
    }
    let (want, held) = (key_of(&engine), uc::get_in(&sel, "engine")?);
    if held != want.as_str() {
        let first = format!(
            "the confirmed engine is {}, not {} - to change it, ",
            repr(&held)?,
            repr(&json!(want))?
        );
        return no(&[
            &first,
            "propose the new engine and have the user confirm it",
        ]
        .concat());
    }
    Ok(pair(json!(true), ""))
}

// ------------------------------------------------------------------------------------------------
// the question

/// Port of `proposal_reason`: the model's one-line reason as the question prints it, or "".
pub fn proposal_reason(engine: String, reason: Value) -> Result<String, String> {
    let plain = engineering_text_rs::port::plain(str_or_empty(&reason)?)?;
    let text = one_spaced(&plain);
    let text = sub(
        reason_lead(),
        text.trim_matches([' ', '.', ';', ':', ',', '-', '–', '—']),
        |_| String::new(),
    );
    if text.is_empty() || text.chars().count() > REASON_MAX_CHARS || text.contains('?') {
        return Ok(String::new());
    }
    if !engines_named_in(text.clone(), key_of(&engine))?.is_empty() {
        return Ok(String::new());
    }
    let mut cs = text.chars();
    match (cs.next(), cs.clone().next()) {
        (Some(a), Some(b)) if a.is_uppercase() && islower(b) => {
            Ok(lower(&a.to_string()) + cs.as_str())
        }
        _ => Ok(text),
    }
}

/// Port of `render_selection_statement`: the one engine question.
pub fn render_selection_statement(engine: String, reason: String) -> Result<String, String> {
    let shown = label(&engine, "a")?;
    let why = proposal_reason(engine, json!(reason))?;
    let opening = if why.is_empty() {
        format!("I'd mesh this with {shown}.")
    } else {
        format!("I'd mesh this with {shown}: {why}.")
    };
    Ok(format!("{opening} OK, or do you use a different mesher?"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_users_words_decide() {
        let no = |m: &str| declines("snappy".into(), m.into()).unwrap();
        assert!(
            no("yes, but I don't want snappyHexMesh")
                && no("definitely not")
                && no("yes, forget it")
        );
        assert!(!no(
            "yes, use snappyHexMesh, but don't worry about mesh density"
        ));
        let chose = |m: &str| user_chose("cfmesh".into(), json!([m])).unwrap();
        assert!(
            chose("I'll go with cfMesh for the mesh")
                && !chose("maybe cfMesh")
                && !chose("is cfMesh ok?")
        );
        assert_eq!(
            engine_chosen_in("mesh it with VMTK".into(), true).unwrap(),
            "vmtk"
        );
        let sel = propose_at(
            " Snappy ".into(),
            "s".into(),
            "o".into(),
            "r".into(),
            1,
            10.0,
            "id".into(),
        )
        .unwrap();
        let yes = confirm_by_assent_at(
            Some(sel),
            "s".into(),
            "o".into(),
            "r2".into(),
            "yes".into(),
            2,
            20.0,
        )
        .unwrap();
        assert_eq!(yes.unwrap()["expires_at"], json!(3620.0));
    }
}
