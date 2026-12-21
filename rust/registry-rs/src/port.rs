//! The Rust port of `src/meshpipeline/engines/registry.py`: the engine catalogue's lookups and the
//! declared-parameter checks. The catalogue itself (`ENGINE_CATALOG`, discovered from the engine
//! packages) is generated into `port/tables.rs` by `rust/tools/gen_engine_specs.py`.
//!
//! `given` (engine params) is JSON as the callers hold it (a request body or a JSONB column): plain
//! JSON values plus the recording's `$int` (an int past 2**53) and `$num` (NaN, infinities, -0.0).

#![forbid(unsafe_code)]

mod tables;

use serde_json::{Map, Value};
use tables::{CATALOG, DEFAULT_ENGINE, FLOW_WORDS, FORM_SHORT, MESH_ENGINES, NAMED_ENGINES, Spec};
use unicode_general_category::{GeneralCategory as G, get_general_category as category};

/// `str.isspace` for one character.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `repr(s)` for a `str`; `str.isprintable` decides what is escaped.
fn repr_str(s: &str) -> String {
    use G::{Control, Format, LineSeparator, ParagraphSeparator, PrivateUse, SpaceSeparator};
    use G::{Surrogate, Unassigned};
    let q = ['\'', '"'][usize::from(s.contains('\'') && !s.contains('"'))];
    let mut out = String::from(q);
    for c in s.chars() {
        let (u, cat) = (c as u32, category(c));
        let hidden = matches!(cat, Control | Format | Surrogate | PrivateUse | Unassigned)
            || matches!(cat, LineSeparator | ParagraphSeparator | SpaceSeparator) && c != ' ';
        match c {
            '\\' | '\n' | '\r' | '\t' => out.extend(c.escape_default()),
            _ if c == q => out.extend(['\\', c]),
            _ if !hidden => out.push(c),
            _ if u < 0x100 => out.push_str(&format!("\\x{u:02x}")),
            _ if u < 0x10000 => out.push_str(&format!("\\u{u:04x}")),
            _ => out.push_str(&format!("\\U{u:08x}")),
        }
    }
    out.push(q);
    out
}

/// `repr(x)` for a finite, non-zero `float`: shortest round-trip digits, fixed notation for
/// decimal exponents -4..16.
fn repr_float(x: f64) -> String {
    // the shortest digits, a tie between two spellings rounded to even as Python does (Rust rounds it up)
    let shortest = format!("{:e}", x.abs());
    let n = shortest.find('e').map_or(0, |e| e.saturating_sub(2));
    let sci = format!("{x:.n$e}");
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    if !(-4..16).contains(&exp) {
        return format!("{mant}e{}{:02}", if exp < 0 { '-' } else { '+' }, exp.abs());
    }
    let (sign, digits) = (
        if x.is_sign_negative() { "-" } else { "" },
        mant.replace(['-', '.'], ""),
    );
    let point = usize::try_from(exp + 1).unwrap_or(0);
    let body = match usize::try_from(-exp - 1) {
        Ok(zeros) => format!("0.{}{digits}", "0".repeat(zeros)),
        Err(_) if digits.len() <= point => format!("{digits:0<point$}.0"),
        Err(_) => format!("{}.{}", &digits[..point], &digits[point..]),
    };
    format!("{sign}{body}")
}

/// The payload of a `$int` or `$num` marker.
fn number_marker(v: &Value) -> Option<(&str, &str)> {
    let (k, inner) = v.as_object().filter(|m| m.len() == 1)?.iter().next()?;
    Some((k.as_str(), inner.as_str()?)).filter(|(k, _)| *k == "$int" || *k == "$num")
}

/// A `dict`: a JSON object that is not a number marker (`$object` holds one whose key reads as one).
fn dict(v: &Value) -> Option<&Map<String, Value>> {
    let m = v.as_object().filter(|_| number_marker(v).is_none())?;
    match m.get("$object") {
        Some(Value::Object(inner)) if m.len() == 1 => Some(inner), // a dict whose key reads as a marker
        _ => Some(m),
    }
}

/// `type(v).__name__`.
fn type_name(v: &Value) -> &'static str {
    match (number_marker(v), v) {
        (Some(("$int", _)), _) => "int",
        (Some(_), _) => "float",
        (_, Value::Number(n)) if n.is_f64() => "float",
        (_, Value::Number(_)) => "int",
        (_, Value::Null) => "NoneType",
        (_, Value::Bool(_)) => "bool",
        (_, Value::String(_)) => "str",
        (_, Value::Array(_)) => "list",
        _ => "dict",
    }
}

/// `bool(v)`.
fn truthy(v: &Value) -> bool {
    match (number_marker(v), v) {
        (Some((_, n)), _) => n != "-0",
        (_, Value::Null) => false,
        (_, Value::Bool(b)) => *b,
        (_, Value::Number(n)) => n.as_f64().is_some_and(|f| f != 0.0),
        (_, Value::String(s)) => !s.is_empty(),
        (_, Value::Array(a)) => !a.is_empty(),
        (_, Value::Object(m)) => !m.is_empty(),
    }
}

/// `repr(v)`.
fn repr(v: &Value) -> String {
    let join = |parts: Vec<String>| parts.join(", ");
    match (number_marker(v), v) {
        (Some(("$int", digits)), _) => digits.into(),
        (Some((_, n)), _) => match n {
            "NaN" => "nan".into(),
            "-0" => "-0.0".into(),
            _ => n.replace("Infinity", "inf"),
        },
        (_, Value::Null) => "None".into(),
        (_, Value::Bool(b)) => if *b { "True" } else { "False" }.into(),
        (_, Value::Number(n)) if n.is_f64() => repr_float(n.as_f64().unwrap_or(f64::NAN)),
        (_, Value::Number(n)) => n.to_string(),
        (_, Value::String(s)) => repr_str(s),
        (_, Value::Array(a)) => format!("[{}]", join(a.iter().map(repr).collect())),
        (_, Value::Object(o)) => {
            let m = dict(v).unwrap_or(o);
            let pair = |(k, x): (&String, &Value)| format!("{}: {}", repr_str(k), repr(x));
            format!("{{{}}}", join(m.iter().map(pair).collect()))
        }
    }
}

/// `str((given or {}).get(key, "") or "").strip().lower()`.
fn given_value(given: &Value, key: &str) -> Result<String, String> {
    if !truthy(given) {
        return Ok(String::new());
    }
    let found = dict(given).ok_or_else(|| {
        let kind = type_name(given);
        format!("AttributeError: '{kind}' object has no attribute 'get'")
    })?;
    let text = match found.get(key) {
        Some(v) if truthy(v) => v.as_str().map_or_else(|| repr(v), str::to_owned),
        _ => String::new(),
    };
    Ok(text.trim_matches(space).to_lowercase())
}

/// `get_spec(name)`: the engine `name` names, stripped and lower-cased; the default for none.
fn spec(name: &str) -> Result<&'static Spec, String> {
    let key = name.trim_matches(space).to_lowercase();
    let key = if key.is_empty() { DEFAULT_ENGINE } else { &key };
    CATALOG.iter().find(|s| s.name == key).ok_or_else(|| {
        let mut known: Vec<&str> = CATALOG.iter().map(|s| s.name).collect();
        known.sort_unstable();
        let (name, known) = (repr_str(name), known.join(", "));
        format!("meshpipeline.engines.registry.UnknownEngineError: unknown engine {name} - known engines: {known}")
    })
}

/// The implemented engines' names, in catalogue order, that `keep` keeps.
fn names(keep: impl Fn(&Spec) -> bool) -> Vec<String> {
    let rows = CATALOG.iter().filter(|s| s.implemented && keep(s));
    rows.map(|s| s.name.to_owned()).collect()
}

/// Port of `engine_names` (`src/meshpipeline/engines/registry.py:40`).
pub fn engine_names() -> Result<Vec<String>, String> {
    Ok(names(|_| true))
}

/// Port of `all_engine_names` (`src/meshpipeline/engines/registry.py:44`).
pub fn all_engine_names() -> Result<Vec<String>, String> {
    Ok(CATALOG.iter().map(|s| s.name.to_owned()).collect())
}

/// Port of `default_engine` (`src/meshpipeline/engines/registry.py:48`).
pub fn default_engine() -> Result<String, String> {
    Ok(DEFAULT_ENGINE.to_owned())
}

/// Port of `engine_label` (`src/meshpipeline/engines/registry.py:76`).
pub fn engine_label(name: String, start: bool, article: String) -> Result<String, String> {
    let mut label = display_names_rs::port::display_name("mesh_engine".into(), name.clone())?;
    let named = |list: &[&str]| list.contains(&name.as_str());
    if !article.is_empty() && named(MESH_ENGINES) && !named(NAMED_ENGINES) {
        let head = label.chars().take(1).collect::<String>().to_lowercase();
        let an = article == "a" && "aeiou".contains(head.as_str());
        let art = if an { "an" } else { &article };
        label = format!("{art} {label}");
    }
    let first = label.split(' ').next().unwrap_or_default();
    match label.chars().next() {
        Some(c) if start && is_alpha(c) && first == first.to_lowercase() => {
            Ok(c.to_uppercase().chain(label.chars().skip(1)).collect())
        }
        _ => Ok(label),
    }
}

/// `str.isalpha` for one character: a letter of any case.
fn is_alpha(c: char) -> bool {
    use G::{LowercaseLetter, ModifierLetter, OtherLetter, TitlecaseLetter, UppercaseLetter};
    let cat = category(c);
    matches!(cat, UppercaseLetter | LowercaseLetter | TitlecaseLetter)
        || matches!(cat, ModifierLetter | OtherLetter)
}

/// A word from a `capability` table: `table.get(key, key or fallback)`.
fn word<'a>(table: &[(&str, &'a str)], key: &'a str, fallback: &'a str) -> &'a str {
    let own = if key.is_empty() { fallback } else { key };
    let hit = table.iter().find(|(k, _)| *k == key);
    hit.map_or(own, |(_, w)| w)
}

/// `capability.takes_line(spec)`, with `capability._join(..., "or")`.
fn takes_line(s: &Spec) -> String {
    let mut parts = Vec::new();
    for (flow, own, forms_for, designed) in s.accepts {
        let forms = if forms_for.is_empty() { own } else { forms_for };
        let form = |f: &&'static str| word(FORM_SHORT, f, "this kind of file");
        let words: Vec<&str> = forms.iter().map(form).collect();
        let forms = match words.split_last() {
            Some((last, rest)) if !rest.is_empty() => format!("{} or {last}", rest.join(", ")),
            _ => words.concat(),
        };
        let shaped = if designed.is_empty() {
            String::new()
        } else {
            format!(" (built for {designed})")
        };
        let flow = word(FLOW_WORDS, flow, "this case");
        parts.push(format!("{flow}{shaped} from {forms}"));
    }
    if parts.is_empty() {
        String::new()
    } else {
        format!("Takes: {}.", parts.join("; "))
    }
}

/// Port of `catalog_menu` (`src/meshpipeline/engines/registry.py:92`), with `capability.takes_line`
/// and `capability.delivers_line`.
pub fn catalog_menu() -> Result<String, String> {
    let mut blocks = Vec::new();
    for s in CATALOG.iter().filter(|s| s.implemented) {
        let delivers = s
            .delivers
            .map_or_else(String::new, |(cells, walls, layers)| {
                let no = if layers { "" } else { "no reliable " };
                format!("Delivers: {cells} cells, a {walls} wall, {no}near-wall prism layers.")
            });
        let label = engine_label(s.name.into(), false, String::new())?;
        let lines = [label, s.descriptor.into(), takes_line(s), delivers];
        let kept: Vec<String> = lines.into_iter().filter(|x| !x.is_empty()).collect();
        blocks.push(kept.join("\n"));
    }
    Ok(blocks.join("\n\n"))
}

/// Port of `validate_engine_params` (`src/meshpipeline/engines/registry.py:107`), with
/// `EngineSpec.param_problems`.
pub fn validate_engine_params(engine: String, given: Value) -> Result<Vec<String>, String> {
    let s = spec(&engine)?;
    // `for k in (given or {})`: a dict's keys, a list's items, a str's characters.
    let kind = type_name(&given);
    let keys: Vec<Value> = match (truthy(&given), &given) {
        (false, _) => Vec::new(),
        (_, Value::String(text)) => text.chars().map(|c| Value::String(c.into())).collect(),
        (_, Value::Array(items)) => items.clone(),
        _ => match dict(&given) {
            Some(m) => m.keys().map(|k| Value::String(k.clone())).collect(),
            None => return Err(format!("TypeError: '{kind}' object is not iterable")),
        },
    };
    let mut problems = Vec::new();
    for k in keys {
        if k.is_array() || dict(&k).is_some() {
            return Err(format!("TypeError: unhashable type: '{}'", type_name(&k)));
        }
        if !s.params.iter().any(|p| k.as_str() == Some(p.0)) {
            let (k, name) = (repr(&k), repr_str(s.name));
            problems.push(format!("unknown param {k} for engine {name}"));
        }
    }
    for (key, ask, values, _, required) in s.params {
        let (v, key) = (given_value(&given, key)?, repr_str(key));
        if v.is_empty() && *required {
            problems.push(format!(
                "missing required param {key} - ask the user: {ask}"
            ));
        } else if !v.is_empty() && !values.contains(&v.as_str()) {
            let listed: Vec<String> = values.iter().map(|x| repr_str(x)).collect();
            let (listed, v) = (listed.join(", "), repr_str(&v));
            problems.push(format!("param {key} must be one of [{listed}], got {v}"));
        }
    }
    Ok(problems)
}

/// Port of `resolve_engine_params` (`src/meshpipeline/engines/registry.py:111`). Python also logs a
/// warning for a non-empty value the engine does not declare; that line is the caller's to write.
pub fn resolve_engine_params(engine: String, given: Option<Value>) -> Result<Value, String> {
    let (s, given) = (spec(&engine)?, given.unwrap_or_default());
    let mut out = Map::new();
    for (key, _, values, default, required) in s.params {
        let v = given_value(&given, key)?;
        let declared = values.contains(&v.as_str());
        if *required || !default.is_empty() || declared {
            let v = if declared { v } else { (*default).into() };
            out.insert((*key).into(), Value::String(v));
        }
    }
    Ok(Value::Object(out))
}

/// Port of `engines_producing_topology` (`src/meshpipeline/engines/registry.py:132`), with
/// `purposes.engines_producing_topology` over the catalogue.
pub fn engines_producing_topology(topo: String) -> Result<Vec<String>, String> {
    let mut found = names(|s| s.topologies.contains(&topo.as_str()));
    found.sort_unstable();
    Ok(found)
}

/// Port of `engines_reworking_a_kept_base` (`src/meshpipeline/engines/registry.py:137`).
pub fn engines_reworking_a_kept_base(purpose: String) -> Result<Vec<String>, String> {
    let purpose = purpose.as_str();
    Ok(names(|s| s.reworks_kept_base_for.contains(&purpose)))
}

/// Port of `engines_allowing` (`src/meshpipeline/engines/registry.py:143`).
pub fn engines_allowing(param_key: String, value: String) -> Result<Vec<String>, String> {
    let allows = |p: &tables::Param| p.0 == param_key && p.2.contains(&value.as_str());
    Ok(names(|s| s.params.iter().any(allows)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_repr() {
        assert_eq!(
            [1e16, 1e-5, 0.0001, 100.0].map(repr_float),
            ["1e+16", "1e-05", "0.0001", "100.0"]
        );
        let v = serde_json::json!(["it's", "q\"'", "\u{7}é\u{a0}", {"$num": "-0"}, null, 1.5]);
        let want = r#"["it's", 'q"\'', '\x07é\xa0', -0.0, None, 1.5]"#;
        assert_eq!(repr(&v), want);
    }
}
