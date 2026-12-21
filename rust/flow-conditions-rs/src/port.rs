//! The Rust port of `src/meshpipeline/contracts/flow_conditions.py` (CFDREQ-8): the flow conditions the plan carries
//! as one fixed sentence, written and read back. The module's regexes are run as CPython 3.12's `re` runs them: each
//! pattern is turned into a fancy-regex one whose `\d`, `\s`, `\S` and `\b` are Python's (Unicode 15.0) and whose
//! IGNORECASE letters carry `_sre`'s case classes (k with the Kelvin sign, s with ſ, i with İ and ı).

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use fancy_regex::Regex;
use ground_plane_rs::port::{dict, digit, type_name};
use measured_setup_rs::port::{float, g, iterate};
use serde_json::{Map, Value, json};
use unicode_general_category::{GeneralCategory as G, get_general_category};
use vocabulary_rs::port::str_or_empty;

const WALL_FUNCTIONS: &str = "wall functions (y⁺ 30–300)";
const WALL_RESOLVED: &str = "a resolved wall (y⁺ ≈ 1)";
const SOUND_AIR: f64 = 343.2;
const SPEED: &str = r"(?:\bmach\s*\d+(?:\.\d+)?)|(?:\d+(?:[.,]\d+)?\s*(?:m/s|km/h|kph|mph|knots?|kts?|l/min|lpm|l/s|m3/s|m³/s|m3/h|m³/h|kg/s|kg/h|g/s|cfm|gpm)\b)";
const FLUIDS: &str = r"\b(air|water|sea ?water|oil|nitrogen|helium|hydrogen|steam|blood|fuel|gasoline|petrol|diesel|kerosene|glycol|co2|exhaust gas|natural gas|methane|argon|refrigerant)\b";
const PROPOSED_WORDS: &str = concat!(
    "the first layer is sized for wall functions (its cell centre at y⁺ about 50) at that speed; where ",
    "the cells a passage needs at the wall are too fine for that, the wall is resolved instead (y⁺ about ",
    "1), and the result says which"
);
const ACCEPTED_LEAD: &str = "Not chosen by the user, so the application's default:";
const OLD_ACCEPTED_LEAD: &str = "Left to the application's proposal, which the user accepted:";

// ------------------------------------------------------------------------------------------------
// Python's regex classes and case rules (CPython 3.12, Unicode 15.0)

/// Python's `\d` (a decimal digit) and `\w` (a letter, a number or `_`) as Unicode 15.0 has them: the category
/// classes kept to what that version had assigned.
const DIGIT: &str = r"[\p{Nd}&&\p{age:15.0}]";
const WORD: &str = r"[\p{L}\p{N}_&&\p{age:15.0}]";

/// A Python pattern (the subset this module writes) as a fancy-regex one with Python's classes and case rules.
fn translate(pattern: &str, ignorecase: bool) -> String {
    let (digit, word) = (DIGIT, WORD);
    let space = r"[\s\x{1C}-\x{1F}]";
    let mut out = String::new();
    let mut chars = pattern.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '\\' => match chars.next() {
                Some('d') => out.push_str(digit),
                Some('s') => out.push_str(space),
                Some('S') => out.push_str(r"[^\s\x{1C}-\x{1F}]"),
                Some('b') => {
                    out.push_str(&format!("(?:(?<={word})(?!{word})|(?<!{word})(?={word}))"))
                }
                Some(e) => {
                    out.push('\\');
                    out.push(e);
                }
                None => out.push('\\'),
            },
            c if ignorecase && c.is_ascii_alphabetic() => {
                let (lo, up) = (c.to_ascii_lowercase(), c.to_ascii_uppercase());
                let extra = match lo {
                    'k' => "\\x{212A}",
                    's' => "\\x{17F}",
                    'i' => "\\x{130}\\x{131}",
                    _ => "",
                };
                out.push_str(&format!("[{lo}{up}{extra}]"));
            }
            c => out.push(c),
        }
    }
    out
}

fn compiled(cell: &'static OnceLock<Regex>, pattern: impl FnOnce() -> String) -> &'static Regex {
    cell.get_or_init(|| Regex::new(&pattern()).unwrap_or_else(|e| unreachable!("{e}")))
}

fn fluids_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    compiled(&R, || translate(FLUIDS, true))
}

/// `_SENTENCE`.
fn sentence_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    compiled(&R, || {
        let walls = format!(
            "{}|{}",
            regex_escape(WALL_FUNCTIONS),
            regex_escape(WALL_RESOLVED)
        );
        let p =
            format!(r"Fluid: (.+?) at ({SPEED})(?: at the inlet)?\. Near the walls: ({walls})[;.]");
        translate(&p, true)
    })
}

/// `_ACCEPTED`.
fn accepted_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    compiled(&R, || {
        let p = format!(
            r"(?:{}|{})([^.]*)\.",
            regex_escape(ACCEPTED_LEAD),
            regex_escape(OLD_ACCEPTED_LEAD)
        );
        translate(&p, false)
    })
}

/// `re.escape` for the literal texts: every character that is special in a pattern, escaped.
fn regex_escape(s: &str) -> String {
    s.chars()
        .flat_map(|c| {
            if r"\.+*?()|[]{}^$#&-~".contains(c) {
                vec!['\\', c]
            } else {
                vec![c]
            }
        })
        .collect()
}

/// `str.split()` joined by one space.
fn one_line(s: &str) -> String {
    s.split(space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `str.lower()` as CPython 3.12 applies it: sigma's final form decided in context (Rust's rule, the same one), with
/// a character Unicode 15.0 has not assigned kept as it is and, like NUL, neither cased nor case-ignorable there.
fn lower(s: &str) -> String {
    let unassigned = |c: char| get_general_category(c) == G::Unassigned;
    let neutral: String = s
        .chars()
        .map(|c| if unassigned(c) { '\0' } else { c })
        .collect();
    let whole: Vec<char> = neutral.to_lowercase().chars().collect();
    let mut out = String::new();
    let mut at = 0;
    for (c, n) in s.chars().zip(neutral.chars()) {
        let len = n.to_lowercase().count();
        if unassigned(c) {
            out.push(c);
        } else {
            out.extend(&whole[at..at + len]);
        }
        at += len;
    }
    out
}

/// `float(text)` of digits matched by `\d` (any script) with one `.`.
fn decimal(text: &str) -> f64 {
    let ascii: String = text
        .chars()
        .map(|c| digit(c).map_or(c, |d| char::from(b'0' + d)))
        .collect();
    ascii.parse().unwrap_or(f64::NAN)
}

/// A float as the bindings carry it (NaN and the infinities as markers).
fn num(x: f64) -> Value {
    if x.is_nan() {
        json!({ "$num": "NaN" })
    } else if x.is_infinite() {
        json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } })
    } else if x == 0.0 && x.is_sign_negative() {
        json!({ "$num": "-0" })
    } else {
        json!(x)
    }
}

fn mapping(v: &Value) -> Option<&Map<String, Value>> {
    dict(v)
}

fn truthy(v: Option<&Value>) -> Result<bool, String> {
    Ok(!str_or_empty(v.unwrap_or(&Value::Null))?.is_empty())
}

// ------------------------------------------------------------------------------------------------

/// Port of `fluid_key`: "air" or "water" (or another fluid's name) for the words.
pub fn fluid_key(fluid_words: String) -> Result<String, String> {
    if let Ok(Some(m)) = fluids_re().captures(&fluid_words)
        && let Some(g1) = m.get(1)
    {
        return Ok(lower(g1.as_str()));
    }
    Ok(lower(fluid_words.trim_matches(space)))
}

/// `_inlet_area_m2`: the one inlet's area in m^2, or why not.
fn inlet_area_m2(patches: &Value) -> Result<(Option<f64>, &'static str), String> {
    // `patches or ()`, iterated: a list or tuple by its items, a str by its characters, a dict by its keys
    let items = if str_or_empty(patches)?.is_empty() {
        Vec::new()
    } else {
        iterate(patches)?
    };
    let inlets: Vec<&Map<String, Value>> = items
        .iter()
        .filter_map(mapping)
        .filter(|p| p.get("type") == Some(&json!("inlet")))
        .collect();
    if inlets.len() != 1 {
        let why = if inlets.is_empty() {
            "no inlet size is known"
        } else {
            "there is more than one inlet to share it between"
        };
        return Ok((None, why));
    }
    let p = inlets[0];
    let is = |k: &str| truthy(p.get(k)).unwrap_or(false);
    let f = |k: &str| float(p.get(k).unwrap_or(&Value::Null));
    let got = if is("area_mm2") {
        f("area_mm2").map(|a| a * 1e-6)
    } else if is("diameter_mm") {
        let inner = if is("inner_diameter_mm") {
            f("inner_diameter_mm")
        } else {
            Some(0.0)
        };
        f("diameter_mm").zip(inner).map(|(d, i)| {
            let (d, i) = (d * 1e-3, i * 1e-3);
            std::f64::consts::PI * (d * d - i * i) / 4.0
        })
    } else if is("width_mm") && is("height_mm") {
        f("width_mm").zip(f("height_mm")).map(|(w, h)| w * h * 1e-6)
    } else {
        None
    };
    match got {
        Some(a) => Ok((Some(a), "")),
        None => Ok((None, "the inlet's size is not known")),
    }
}

fn speed(speed_words: &str, fluid: &str, patches: &Value) -> Result<(Option<f64>, String), String> {
    static MACH: OnceLock<Regex> = OnceLock::new();
    static VALUE: OnceLock<Regex> = OnceLock::new();
    let t = lower(&one_line(speed_words));
    if let Ok(Some(m)) =
        compiled(&MACH, || translate(r"^mach\s*(\d+(?:\.\d+)?)", false)).captures(&t)
    {
        if fluid != "air" {
            return Ok((
                None,
                "a Mach number needs the speed of sound, which we only have for air".into(),
            ));
        }
        return Ok((Some(decimal(&m[1]) * SOUND_AIR), String::new()));
    }
    let unread = || Ok((None, format!("{speed_words} is not a speed we can read")));
    let Ok(Some(m)) =
        compiled(&VALUE, || translate(r"^(\d+(?:[.,]\d+)?)\s*(\S+)", false)).captures(&t)
    else {
        return unread();
    };
    let value = decimal(&m[1].replace(',', "."));
    let unit = &m[2];
    // SPEEDS, FLOWS and MASS_FLOWS: unit=factor (km/h is 1/3.6, l/min 1/60000, m3/h 1/3600, kg/h 1/3600)
    const SPEEDS: &str = "m/s=1 km/h=0.2777777777777778 kph=0.2777777777777778 mph=0.44704 knot=0.514444 knots=0.514444 kt=0.514444 kts=0.514444";
    const FLOWS: &str = "l/min=1.6666666666666667e-5 lpm=1.6666666666666667e-5 l/s=0.001 m3/s=1 m³/s=1 m3/h=0.0002777777777777778 m³/h=0.0002777777777777778 cfm=0.000471947 gpm=6.30902e-5";
    const MASSES: &str = "kg/s=1 kg/h=0.0002777777777777778 g/s=0.001";
    let per = |table: &str| {
        table
            .split(' ')
            .filter_map(|p| p.split_once('='))
            .find(|(k, _)| *k == unit)
            .and_then(|(_, v)| v.parse::<f64>().ok())
    };
    let (speeds, flows, masses) = (SPEEDS, FLOWS, MASSES);
    if let Some(k) = per(speeds) {
        return Ok((Some(value * k), String::new()));
    }
    if per(flows).is_none() && per(masses).is_none() {
        return unread();
    }
    let (area, why) = inlet_area_m2(patches)?;
    let Some(area) = area.filter(|a| *a > 0.0) else {
        return Ok((
            None,
            format!("a flow rate needs the inlet's size to give a speed, and {why}"),
        ));
    };
    if let Some(k) = per(flows) {
        return Ok((Some(value * k / area), String::new()));
    }
    let rho = match fluid {
        "air" => 1.204,
        "water" => 998.2,
        _ => {
            return Ok((
                None,
                format!("a mass flow needs the fluid's density, which we do not have for {fluid}"),
            ));
        }
    };
    Ok((
        Some(value * per(masses).unwrap_or(1.0) / rho / area),
        String::new(),
    ))
}

/// Port of `speed_ms`: (the speed in m/s, why not) for the words the user gave.
pub fn speed_ms(
    speed_words: String,
    fluid: String,
    patches: Option<Value>,
) -> Result<Value, String> {
    let (v, why) = speed(&speed_words, &fluid, &patches.unwrap_or(Value::Null))?;
    Ok(json!({ "$tuple": [v.map_or(Value::Null, num), why] }))
}

fn conditions_of(
    fluid_words: &str,
    speed_words: &str,
    wall: &str,
    patches: &Value,
) -> Result<Map<String, Value>, String> {
    let fluid = fluid_key(fluid_words.to_owned())?;
    let (v, why_v) = speed(speed_words, &fluid, patches)?;
    let nu = match fluid.as_str() {
        "air" => Some(1.516e-5),
        "water" => Some(1.004e-6),
        _ => None,
    };
    let why = if !why_v.is_empty() {
        why_v
    } else if nu.is_some() {
        String::new()
    } else {
        format!("we have no viscosity for {fluid}")
    };
    let wall = if wall == "resolved" || wall == "functions" {
        wall
    } else {
        "functions"
    };
    let velocity = v.map_or(Value::Null, |v| num(g(v, 6).parse().unwrap_or(f64::NAN)));
    let mut out = Map::new();
    for (k, x) in [
        ("fluid", json!(fluid)),
        ("fluid_words", json!(fluid_words)),
        ("speed_words", json!(speed_words)),
        ("velocity_ms", velocity),
        ("nu_m2s", nu.map_or(Value::Null, num)),
        ("wall", json!(wall)),
        ("y_plus", json!(if wall == "resolved" { 1.0 } else { 50.0 })),
        ("why", json!(why)),
    ] {
        out.insert(k.to_owned(), x);
    }
    Ok(out)
}

/// Port of `conditions`: what the conditions ask of the first layer.
pub fn conditions(
    fluid_words: String,
    speed_words: String,
    wall: String,
    patches: Option<Value>,
) -> Result<Value, String> {
    Ok(Value::Object(conditions_of(
        &fluid_words,
        &speed_words,
        &wall,
        &patches.unwrap_or(Value::Null),
    )?))
}

/// Port of `sizing_words`: what the first layer does, in the plan's words.
pub fn sizing_words(c: Value) -> Result<String, String> {
    let kind = type_name(&c);
    let m = mapping(&c)
        .ok_or_else(|| format!("AttributeError: '{kind}' object has no attribute 'get'"))?;
    if truthy(m.get("why"))? {
        return Ok(format!(
            "the first layer keeps the mesher's own sizing, because {}",
            str_or_empty(&m["why"])?
        ));
    }
    if m.get("wall") == Some(&json!("resolved")) {
        return Ok("the first layer is sized for y⁺ ≈ 1 at that speed".into());
    }
    let y = match m.get("y_plus") {
        None => return Err("KeyError: 'y_plus'".into()),
        Some(Value::Bool(b)) => g(f64::from(u8::from(*b)), 6),
        Some(Value::Number(n)) => g(n.as_f64().unwrap_or(0.0), 6),
        Some(Value::String(_)) => {
            return Err("ValueError: Unknown format code 'g' for object of type 'str'".into());
        }
        Some(Value::Null) => {
            return Err(
                "TypeError: unsupported format string passed to NoneType.__format__".into(),
            );
        }
        Some(other) => match float(other) {
            Some(x) if other.get("$num").is_some() => g(x, 6),
            _ => {
                return Err(format!(
                    "TypeError: a y_plus the port does not read: {other}"
                ));
            }
        },
    };
    Ok(format!(
        "the first layer is sized for y⁺ ≈ {y}, inside 30–300, at that speed"
    ))
}

/// Port of `sentence`: the one sentence the plan carries.
pub fn sentence(
    fluid_words: String,
    speed_words: String,
    wall: String,
    internal: bool,
    patches: Option<Value>,
    wall_said: bool,
) -> Result<String, String> {
    let c = conditions_of(
        &fluid_words,
        &speed_words,
        &wall,
        &patches.unwrap_or(Value::Null),
    )?;
    let functions = c["wall"] == "functions";
    let how = if !wall_said && functions && c["why"] == "" {
        PROPOSED_WORDS.to_owned()
    } else {
        sizing_words(Value::Object(c))?
    };
    let inlet = if internal { " at the inlet" } else { "" };
    let wall_words = if functions {
        WALL_FUNCTIONS
    } else {
        WALL_RESOLVED
    };
    Ok(format!(
        "Fluid: {fluid_words} at {speed_words}{inlet}. Near the walls: {wall_words}; {how}."
    ))
}

fn accepted_set(request_txt: &str) -> Vec<String> {
    let Ok(Some(m)) = accepted_re().captures(request_txt) else {
        return Vec::new();
    };
    let mut out: Vec<String> = Vec::new();
    for w in m[1]
        .split(',')
        .map(|w| w.trim_matches(space))
        .filter(|w| !w.is_empty())
    {
        if !out.iter().any(|x| x == w) {
            out.push(w.to_owned());
        }
    }
    out
}

/// Port of `accepted`: what the plan says the user left to the proposal.
pub fn accepted(request_txt: String) -> Result<Value, String> {
    let mut items: Vec<Value> = accepted_set(&request_txt)
        .into_iter()
        .map(Value::String)
        .collect();
    items.sort_by_key(|v| v.to_string());
    Ok(json!({ "$set": items }))
}

/// Port of `without`: the summary with its conditions sentence and its left-to-the-proposal clause taken out.
pub fn without(request_txt: String) -> Result<String, String> {
    static REST: OnceLock<Regex> = OnceLock::new();
    let mut text = request_txt;
    if let Ok(Some(m)) = sentence_re().find(&text) {
        let mut end = m.end();
        // `_SENTENCE_REST.match(text, end)`: anchored where the sentence ended, its lookahead seeing what follows
        if text[..end].ends_with(';')
            && let Ok(Some(rest)) =
                compiled(&REST, || translate(r"^(?:[^.]|\.(?=\S))*\.?", false)).find(&text[end..])
        {
            end += rest.end();
        }
        text = format!("{}{}", &text[..m.start()], &text[end..]);
    }
    let cut = accepted_re().replace_all(&text, "").into_owned();
    Ok(one_line(&cut))
}

/// Port of `read`: the conditions the plan carries, with `wall_said`; None without the sentence.
pub fn read(request_txt: String, patches: Option<Value>) -> Result<Option<Value>, String> {
    let Ok(Some(m)) = sentence_re().captures(&request_txt) else {
        return Ok(None);
    };
    let wall = if &m[3] == WALL_RESOLVED {
        "resolved"
    } else {
        "functions"
    };
    let mut out = conditions_of(
        m[1].trim_matches(space),
        &one_line(&m[2]),
        wall,
        &patches.unwrap_or(Value::Null),
    )?;
    let said = !accepted_set(&request_txt)
        .iter()
        .any(|w| w == "the wall treatment");
    out.insert("wall_said".into(), json!(said));
    Ok(Some(Value::Object(out)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_sentence_written_and_read_back() {
        let s = sentence(
            "Air".into(),
            "40 m/s".into(),
            "resolved".into(),
            false,
            None,
            true,
        )
        .unwrap();
        assert_eq!(
            s,
            "Fluid: Air at 40 m/s. Near the walls: a resolved wall (y⁺ ≈ 1); the first layer is sized for y⁺ ≈ 1 at that speed."
        );
        let back = read(s.clone(), None).unwrap().unwrap();
        assert_eq!(
            (
                back["fluid"].clone(),
                back["velocity_ms"].clone(),
                back["wall_said"].clone()
            ),
            (json!("air"), json!(40.0), json!(true))
        );
        assert_eq!(without(format!("Plan. {s} Done.")).unwrap(), "Plan. Done.");
        assert_eq!(fluid_key("\u{212A}erosene".into()).unwrap(), "kerosene");
        assert_eq!(g(1.0 / 3.6 * 50.0, 6), "13.8889");
    }
}
