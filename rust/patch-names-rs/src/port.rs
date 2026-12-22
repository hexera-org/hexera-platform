//! The Rust port of `src/meshpipeline/contracts/patch_names.py`: what a boundary patch may be called and what kind
//! of boundary it is. `normalize_declaration` and `declaration_note` are ported through their plain-data adapters.
//! Python's text rules are kept as CPython 3.12 (Unicode 15.0) applies them: `str.casefold`, `str.isalpha`,
//! `str.strip`/`split`, `\d` as a decimal digit, and `str()`/`repr()` of the values a declaration carries.

#![forbid(unsafe_code)]

use std::collections::{HashMap, HashSet};

use ground_plane_rs::port::{dict, type_name};
use measured_setup_rs::port::iterate;
use serde_json::{Map, Value, json};
use unicode_general_category::{GeneralCategory as G, get_general_category};
use vocabulary_rs::port::str_or_empty;

const MAX_NAME_LENGTH: usize = 64;
const RESERVED_SUFFIX: &str = "_patch";
/// `RESERVED_PATCH_NAMES`.
const RESERVED_PATCH_NAMES: [&str; 8] = [
    "FoamFile",
    "outer",
    "seedZone",
    "defaultFaces",
    "fixedWalls",
    "bottomEmptyFaces",
    "topEmptyFaces",
    "solid",
];
const ALL_ROLES: [&str; 11] = [
    "wall", "inlet", "outlet", "farfield", "symmetry", "empty", "fixed", "load", "contact", "free",
    "external",
];
/// `_ROLE_WORDS`, in the order the module adds them (a later word replaces an earlier one): roles, then words.
const ROLE_WORDS: [(&[&str], &str); 14] = [
    (
        &["wall"],
        "wall|walls|no slip|no slip wall|noslip|noslip wall|solid wall|wall boundary|viscous wall|\
        adiabatic wall|isothermal wall|heated wall|stationary wall|moving wall|body|body wall|body surface",
    ),
    (
        &["inlet"],
        "inlet|inlets|inflow|velocity inlet|velocity inflow|mass flow inlet|mass flow rate inlet|mass flow|\
        total pressure inlet|pressure inlet|stagnation inlet|intake|inlet boundary|supply",
    ),
    (
        &["outlet"],
        "outlet|outlets|outflow|pressure outlet|static pressure outlet|exit|exhaust|outlet boundary|return",
    ),
    (
        &["farfield"],
        "farfield|far field|far field boundary|freestream|free stream|free stream boundary|\
        outer boundary|outer domain|domain boundary|pressure far field|farfield boundary|far field wall|ambient",
    ),
    (
        &["symmetry"],
        "symmetry|symmetry plane|symmetryplane|symmetry boundary|plane of symmetry|mirror plane|mirror|\
        symmetric|symmetric plane",
    ),
    (
        &["empty"],
        "empty|front and back|frontandback|front back|empty 2d|2d empty",
    ),
    (
        &["fixed"],
        "fixed|fixed support|fixed supports|fixed constraint|fixed face|fixed boundary|encastre|encastré|\
        clamped|clamp|built in|support|constraint|anchor|anchored|fixture",
    ),
    (
        &["load"],
        "load|loads|load face|load surface|applied load|force|traction|pressure load|bolt load|bearing load|\
        moment|torque|remote load",
    ),
    (
        &["contact"],
        "contact|contact surface|contact face|bonded|bonded contact|frictional contact",
    ),
    (
        &["free"],
        "free|free surface|free face|traction free|unconstrained|unloaded",
    ),
    (&["external"], "external"),
    (
        &["farfield", "inlet", "outlet"],
        "opening|open boundary|opening boundary",
    ),
    (&["load", "inlet", "outlet"], "pressure|pressure boundary"),
    (&["wall"], GROUND_WORDS),
];
/// `GROUND_WORDS`.
const GROUND_WORDS: &str = "ground|ground plane|groundplane|floor|floor plane|road|road surface|ground surface|\
    rolling road|moving ground|moving floor|ground wall|the ground|ground floor";

// ------------------------------------------------------------------------------------------------
// Python's text rules (CPython 3.12, Unicode 15.0)

/// `str.isspace`, `str.strip()` and `str.split()`'s whitespace.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

fn strip(s: &str) -> &str {
    s.trim_matches(space)
}

/// `str.casefold()`: the lowercase of the uppercase, but for ı (its own fold), ẞ ("ss"), Cherokee (folds to its
/// capitals) and the characters Unicode 15.0 has not assigned (no case there).
pub fn casefold(s: &str) -> String {
    let mut out = String::new();
    for c in s.chars() {
        match c {
            _ if get_general_category(c) == G::Unassigned => out.push(c),
            '\u{131}' => out.push(c),
            '\u{1E9E}' => out.push_str("ss"),
            '\u{13A0}'..='\u{13FD}' | '\u{AB70}'..='\u{ABBF}' => out.extend(c.to_uppercase()),
            _ => out.extend(c.to_uppercase().flat_map(char::to_lowercase)),
        }
    }
    out
}

/// `str.isalpha` for one character: a letter in Unicode 15.0.
fn alpha(c: char) -> bool {
    matches!(
        get_general_category(c),
        G::UppercaseLetter
            | G::LowercaseLetter
            | G::TitlecaseLetter
            | G::ModifierLetter
            | G::OtherLetter
    )
}

/// `repr(value)`: the bracket-less `str()` of a one-item list.
fn repr(v: &Value) -> Result<String, String> {
    let list = str_or_empty(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

/// `str(value)`.
fn py_str(v: &Value) -> Result<String, String> {
    match v {
        Value::String(s) => Ok(s.clone()),
        v => repr(v),
    }
}

/// `str(value if value is not None else "")`.
fn text_of(v: &Value) -> Result<String, String> {
    if v.is_null() {
        Ok(String::new())
    } else {
        py_str(v)
    }
}

fn truthy(v: &Value) -> Result<bool, String> {
    Ok(vocabulary_rs::port::truthy(v))
}

/// The first `n` characters.
fn head(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// `set(value)`: its items, Python's TypeError for a value that is not iterable or an item that is not hashable.
fn py_set(v: &Value) -> Result<Vec<Value>, String> {
    fn hashable(v: &Value) -> Result<(), String> {
        match type_name(v) {
            "tuple" => iterate(v)?.iter().try_for_each(hashable),
            t @ ("set" | "list" | "dict") => Err(format!("TypeError: unhashable type: '{t}'")),
            _ => Ok(()),
        }
    }
    let items = match v.get("$set").and_then(Value::as_array) {
        Some(items) => items.clone(),
        None => iterate(v)
            .map_err(|_| format!("TypeError: '{}' object is not iterable", type_name(v)))?,
    };
    items.iter().try_for_each(hashable)?;
    Ok(items)
}

fn holds(set: &[Value], word: &str) -> bool {
    set.iter().any(|x| x.as_str() == Some(word))
}

// ------------------------------------------------------------------------------------------------
// names

/// `MESH_SAFE_NAME.fullmatch` within `MAX_NAME_LENGTH`.
fn safe_word(s: &str) -> bool {
    s.chars().count() <= MAX_NAME_LENGTH
        && s.chars().next().is_some_and(|c| c.is_ascii_alphabetic())
        && s.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')
}

/// Port of `is_mesh_safe`.
pub fn is_mesh_safe(name: Value) -> Result<bool, String> {
    Ok(name.as_str().is_some_and(safe_word))
}

/// `\d+` at the start of `s`: what follows it, when there is at least one digit.
fn after_digits(s: &str) -> Option<&str> {
    let rest = s.trim_start_matches(|c| get_general_category(c) == G::DecimalNumber);
    (rest.len() < s.len()).then_some(rest)
}

fn reserved(name: &str) -> bool {
    let folded = casefold(strip(name));
    let f = folded.as_str();
    // `^(thinzone\d+|procboundary\d+to\d+|processor\d+)$`
    let family = [f.strip_prefix("thinzone"), f.strip_prefix("processor")]
        .into_iter()
        .flatten()
        .any(|r| after_digits(r) == Some(""))
        || f.strip_prefix("procboundary")
            .and_then(after_digits)
            .and_then(|r| r.strip_prefix("to"))
            .and_then(after_digits)
            == Some("");
    RESERVED_PATCH_NAMES.iter().any(|n| casefold(n) == f) || family
}

/// Port of `is_reserved`: whether a mesher already uses this name for a boundary or entry of its own.
pub fn is_reserved(name: Value) -> Result<bool, String> {
    Ok(reserved(&text_of(&name)?))
}

fn safe_name(name: &Value, fallback: &str) -> Result<String, String> {
    let text = text_of(name)?;
    let text = strip(&text);
    if safe_word(text) {
        return Ok(text.to_owned());
    }
    // runs of anything but letters and digits (underscores among them) as one underscore, none at the ends
    let mut safe = text
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join("_");
    if safe.is_empty() {
        safe = fallback.to_owned();
    }
    match safe.chars().next() {
        None => return Err("IndexError: string index out of range".into()),
        Some(c) if !alpha(c) => safe = format!("p_{safe}"),
        Some(_) => {}
    }
    let cut = head(&safe, MAX_NAME_LENGTH);
    let cut = cut.trim_end_matches('_');
    Ok(if cut.is_empty() {
        fallback.to_owned()
    } else {
        cut.to_owned()
    })
}

/// Port of `mesh_safe`: the mesh-safe spelling of `name`.
pub fn mesh_safe(name: Value, fallback: String) -> Result<String, String> {
    safe_name(&name, &fallback)
}

/// Port of `unreserved`: a mesh-safe name that no mesher keeps for itself.
pub fn unreserved(name: String) -> Result<String, String> {
    if !reserved(&name) {
        return Ok(name);
    }
    Ok(format!(
        "{}{RESERVED_SUFFIX}",
        head(&name, MAX_NAME_LENGTH - RESERVED_SUFFIX.len())
    ))
}

/// Port of `case_name`: the name a boundary carries in the case, mesh-safe then unreserved.
pub fn case_name(name: Value, fallback: String) -> Result<String, String> {
    unreserved(safe_name(&name, &fallback)?)
}

/// Port of `same_patch_name`: whether two names would reach a mesher as one name.
pub fn same_patch_name(a: Value, b: Value) -> Result<bool, String> {
    let fold = |v: Value| case_name(v, "patch".into()).map(|n| casefold(&n));
    Ok(fold(a)? == fold(b)?)
}

// ------------------------------------------------------------------------------------------------
// roles

/// `_word`: lower case, separators as single spaces.
fn word_of(text: &str) -> String {
    let spaced: String = casefold(text)
        .chars()
        .map(|c| if "-_/.,;:()[]{}".contains(c) { ' ' } else { c })
        .collect();
    spaced
        .split(space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

fn candidates(text: &str) -> &'static [&'static str] {
    let w = word_of(text);
    ROLE_WORDS
        .iter()
        .rev()
        .find(|(_, words)| words.split('|').any(|x| x == w))
        .map_or(&[], |(roles, _)| *roles)
}

/// Port of `role_candidates`: every role a typed boundary word can mean.
pub fn role_candidates(word: Value) -> Result<Value, String> {
    Ok(json!({ "$tuple": candidates(&text_of(&word)?) }))
}

/// The candidates among `allowed` (every role when None); `set(allowed)` is read only when there is one.
fn among(word: &Value, allowed: Option<&Value>) -> Result<Vec<&'static str>, String> {
    let cands = candidates(&text_of(word)?);
    match allowed.filter(|a| !a.is_null()) {
        Some(a) if !cands.is_empty() => {
            let set = py_set(a)?;
            Ok(cands.iter().copied().filter(|c| holds(&set, c)).collect())
        }
        _ => Ok(cands.to_vec()),
    }
}

/// Port of `canonical_role`: the one role a typed word means among `allowed`, or None.
pub fn canonical_role(word: Value, allowed: Option<Value>) -> Result<Option<String>, String> {
    let cands = among(&word, allowed.as_ref())?;
    Ok((cands.len() == 1).then(|| cands[0].to_owned()))
}

/// Port of `role_hint`: what to ask when a typed word has no single meaning here.
pub fn role_hint(word: Value, allowed: Option<Value>) -> Result<String, String> {
    let cands = among(&word, allowed.as_ref())?;
    if cands.len() < 2 {
        return Ok(String::new());
    }
    let choices: Result<Vec<String>, String> = cands.iter().map(|c| repr(&json!(c))).collect();
    let typed = repr(&json!(strip(&py_str(&word)?)))?;
    let (choices, tail) = (choices?.join(" or "), "the user which");
    Ok(format!("{typed} could be {choices} here - ask {tail}"))
}

fn ground_word(text: &str) -> bool {
    let w = word_of(text);
    GROUND_WORDS.split('|').any(|g| g == w)
}

/// Port of `is_ground_word`.
pub fn is_ground_word(text: Value) -> Result<bool, String> {
    Ok(ground_word(&text_of(&text)?))
}

// ------------------------------------------------------------------------------------------------
// a declaration

/// (name, typed, role), (typed, name, reason).
type Retype = (String, String, String);
type Rename = (String, String, &'static str);

/// A patch that is a dict, as its pairs: the bindings send one that reads like their marker as `{"$object": {...}}`
/// and one with other keys than str as `{"$dict": pairs}`; Python reads either as the plain dict it is.
struct Patch(Vec<(Value, Value)>);

impl Patch {
    fn of(p: &Value) -> Option<Self> {
        if let Some(m) = dict(p) {
            return Some(Self(m.iter().map(|(k, v)| (json!(k), v.clone())).collect()));
        }
        let (kind, pairs) = p.as_object().and_then(vocabulary_rs::port::marker)?;
        let pair = |q: &Value| Some((q.get(0)?.clone(), q.get(1)?.clone()));
        let pairs = pairs.as_array().filter(|_| kind == "$dict")?;
        Some(Self(pairs.iter().filter_map(pair).collect()))
    }

    fn get(&self, key: &str) -> Option<&Value> {
        self.0.iter().find(|(k, _)| k == key).map(|(_, v)| v)
    }

    fn set(&mut self, key: &str, value: Value) {
        match self.0.iter_mut().find(|(k, _)| k == key) {
            Some(slot) => slot.1 = value,
            None => self.0.push((json!(key), value)),
        }
    }

    fn remove(&mut self, key: &str) {
        self.0.retain(|(k, _)| k != key);
    }

    /// The patch as the bindings carry it back.
    fn value(self) -> Value {
        if self.0.iter().any(|(k, _)| !k.is_string()) {
            return json!({ "$dict": self.0.into_iter().map(|(k, x)| json!([k, x])).collect::<Vec<_>>() });
        }
        let m: Map<String, Value> = self
            .0
            .into_iter()
            .map(|(k, x)| (k.as_str().unwrap_or_default().to_owned(), x))
            .collect();
        match vocabulary_rs::port::marker(&m) {
            Some(_) => json!({ "$object": m }),
            None => Value::Object(m),
        }
    }
}

/// `_settle_roles`: each patch's type as a role the purpose routes on.
fn settle_roles(
    patches: &[Value],
    allowed: Option<&[Value]>,
) -> Result<(Vec<Value>, Vec<Retype>), String> {
    let (mut out, mut retypes) = (Vec::new(), Vec::new());
    for p in patches {
        let Some(mut q) = Patch::of(p) else {
            out.push(p.clone());
            continue;
        };
        let text = |k: &str| q.get(k).and_then(Value::as_str).map(str::to_owned);
        let (typed_type, role_word) = (text("type"), text("role"));
        let mut typed = typed_type.clone();
        let filled = |s: &Option<String>| s.as_deref().is_some_and(|s| !strip(s).is_empty());
        if !filled(&typed_type) && filled(&role_word) {
            let role = q.get("role").cloned().unwrap_or_default();
            q.remove("role");
            q.set("type", role);
            typed = role_word;
        } else if let (Some(r), Some(t)) = (&role_word, &typed_type)
            && strip(r) == strip(t)
        {
            q.remove("role");
        }
        if let Some(t) = typed.filter(|t| !strip(t).is_empty()) {
            let word = strip(&t).to_owned();
            let known = allowed.map_or(ALL_ROLES.contains(&word.as_str()), |a| holds(a, &word));
            let cands: Vec<&str> = candidates(&word)
                .iter()
                .copied()
                .filter(|c| allowed.is_none_or(|a| holds(a, c)))
                .collect();
            match cands.as_slice() {
                [role] if !known => {
                    q.set("type", json!(role));
                    if word_of(&word) != *role {
                        let name =
                            strip(&str_or_empty(q.get("name").unwrap_or(&Value::Null))?).to_owned();
                        retypes.push((name, word, (*role).to_owned()));
                    }
                }
                _ if word != t => {
                    q.set("type", json!(word));
                }
                _ => {}
            }
        }
        out.push(q.value());
    }
    Ok((out, retypes))
}

/// `_settle_names`: each patch's name mesh-safe, unreserved, the ground's one name, and unique in any capitals.
fn settle_names(
    staged: &[Value],
    typed_types: &[String],
    ground: Option<&str>,
) -> Result<(Vec<Value>, Vec<Rename>), String> {
    let names: Vec<Option<String>> = staged
        .iter()
        .map(|q| {
            Patch::of(q)
                .and_then(|m| m.get("name").cloned())
                .as_ref()
                .and_then(Value::as_str)
                .map(strip)
                .filter(|n| !n.is_empty())
                .map(str::to_owned)
        })
        .collect();
    let walls: Vec<bool> = staged
        .iter()
        .map(|q| {
            let Some(m) = Patch::of(q) else {
                return Ok(false);
            };
            Ok(str_or_empty(m.get("type").unwrap_or(&Value::Null))? == "wall")
        })
        .collect::<Result<_, String>>()?;
    let mut first: HashMap<String, usize> = HashMap::new();
    for (i, n) in names.iter().enumerate() {
        if let Some(n) = n {
            first.entry(casefold(n)).or_insert(i);
        }
    }
    let repeat = |i: usize, n: &str| first[&casefold(n)] != i;
    let is_ground =
        |i: usize, n: &str| walls[i] && (ground_word(n) || ground_word(&typed_types[i]));
    let mut ground_taken =
        ground.is_some_and(|g| names.iter().flatten().any(|n| casefold(n) == casefold(g)));
    let mut taken: HashSet<String> = HashSet::new();
    let mut fin: Vec<Option<String>> = vec![None; staged.len()];
    let mut reasons: Vec<Option<&'static str>> = vec![None; staged.len()];
    for (i, n) in names.iter().enumerate() {
        let Some(typed) = n.as_deref().filter(|n| !repeat(i, n)) else {
            continue;
        };
        if safe_word(typed)
            && !reserved(typed)
            && !taken.contains(&casefold(typed))
            && !(ground.is_some() && !ground_taken && is_ground(i, typed))
        {
            fin[i] = Some(typed.to_owned());
            taken.insert(casefold(typed));
        }
    }
    for (i, n) in names.iter().enumerate() {
        let Some(typed) = n.as_deref().filter(|n| fin[i].is_none() && !repeat(i, n)) else {
            continue;
        };
        let mut safe = safe_name(&json!(typed), "patch")?;
        let mut reason = if safe != typed { "spelling" } else { "" };
        if let Some(g) = ground.filter(|_| !ground_taken && is_ground(i, typed)) {
            (safe, reason, ground_taken) = (g.to_owned(), "ground", true);
        }
        if reserved(&safe) {
            (safe, reason) = (unreserved(safe)?, "reserved");
        }
        let (base, mut k) = (safe.clone(), 2);
        while taken.contains(&casefold(&safe)) {
            let suffix = format!("_{k}");
            safe = format!("{}{suffix}", head(&base, MAX_NAME_LENGTH - suffix.len()));
            k += 1;
            if !["spelling", "reserved", "ground"].contains(&reason) {
                reason = "duplicate";
            }
        }
        taken.insert(casefold(&safe));
        if safe != typed {
            reasons[i] = Some(if reason.is_empty() {
                "duplicate"
            } else {
                reason
            });
        }
        fin[i] = Some(safe);
    }
    // the repeats: their first's spelling when typed identically, else their own cleaned spelling
    for (i, n) in names.iter().enumerate() {
        let Some(typed) = n.as_deref().filter(|n| repeat(i, n)) else {
            continue;
        };
        let j = first[&casefold(typed)];
        let theirs = fin[j].clone().unwrap_or_default();
        if names[j].as_deref() == Some(typed) {
            fin[i] = Some(theirs);
            reasons[i] = reasons[j].or(reasons[i]);
            continue;
        }
        let mut safe = safe_name(&json!(typed), "patch")?;
        let mut reason = if safe != typed { "spelling" } else { "" };
        if reserved(&safe) {
            (safe, reason) = (unreserved(safe)?, "reserved");
        }
        if casefold(&safe) != casefold(&theirs) {
            (safe, reason) = (theirs, reasons[j].unwrap_or("spelling"));
        }
        fin[i] = Some(safe);
        if !reason.is_empty() {
            reasons[i] = Some(reason);
        }
    }
    let (mut out, mut renames) = (Vec::new(), Vec::new());
    let mut by_typed: Vec<(String, String)> = Vec::new();
    for (i, q) in staged.iter().enumerate() {
        let (Some(new), Some(typed)) = (&fin[i], &names[i]) else {
            out.push(q.clone());
            continue;
        };
        let mut m = Patch::of(q).unwrap_or(Patch(Vec::new()));
        m.set("name", json!(new));
        out.push(m.value());
        if new != typed && !by_typed.iter().any(|(t, _)| t == typed) {
            renames.push((typed.clone(), new.clone(), reasons[i].unwrap_or("spelling")));
            by_typed.push((typed.clone(), new.clone()));
        }
    }
    if !renames.is_empty() {
        for q in &mut out {
            let Some(mut m) = Patch::of(q) else {
                continue;
            };
            let Some(Value::Array(others)) = m.get("interchangeable_with").cloned() else {
                continue;
            };
            let moved = others
                .iter()
                .map(|o| {
                    let safe = safe_name(o, "patch")?;
                    let key = py_str(o)?;
                    Ok(by_typed
                        .iter()
                        .find(|(t, _)| t == strip(&key))
                        .map_or(safe, |(_, n)| n.clone()))
                })
                .collect::<Result<Vec<String>, String>>()?;
            m.set("interchangeable_with", json!(moved));
            *q = m.value();
        }
    }
    Ok((out, renames))
}

/// Port of `normalize_declaration_data`: `normalize_declaration` with the GroundRule given by its name.
pub fn normalize_declaration_data(
    patches: Value,
    allowed_roles: Option<Value>,
    ground_name: Option<String>,
) -> Result<Value, String> {
    let Value::Array(list) = &patches else {
        return Ok(json!({ "patches": patches, "renames": [], "retypes": [], "notes": [] }));
    };
    let allowed = allowed_roles
        .filter(|a| !a.is_null())
        .map(|a| py_set(&a))
        .transpose()?;
    let (staged, retypes) = settle_roles(list, allowed.as_deref())?;
    let typed_types = list
        .iter()
        .map(|p| {
            let Some(m) = Patch::of(p) else {
                return Ok(String::new());
            };
            let field = |k: &str| str_or_empty(m.get(k).unwrap_or(&Value::Null));
            let t = field("type")?;
            if t.is_empty() { field("role") } else { Ok(t) }
        })
        .collect::<Result<Vec<String>, String>>()?;
    let (out, renames) = settle_names(&staged, &typed_types, ground_name.as_deref())?;
    let moved = |n: &str| {
        renames
            .iter()
            .find(|r| r.0 == n)
            .map_or(n.to_owned(), |r| r.1.clone())
    };
    Ok(json!({
        "patches": out,
        "renames": renames.iter().map(|(t, n, r)| json!({ "typed": t, "name": n, "reason": r })).collect::<Vec<_>>(),
        "retypes": retypes.iter().map(|(n, t, r)| json!({ "name": moved(n), "typed": t, "role": r })).collect::<Vec<_>>(),
        "notes": [],
    }))
}

// ------------------------------------------------------------------------------------------------
// the notes

/// One plain sentence for (typed, new) pairs, a repeated typed name keeping its first place and its last value.
fn spelled_note(pairs: &[(String, String)]) -> String {
    let mut merged: Vec<(&str, &str)> = Vec::new();
    for (t, n) in pairs {
        match merged.iter_mut().find(|(k, _)| k == t) {
            Some(slot) => slot.1 = n,
            None => merged.push((t, n)),
        }
    }
    let said = merged
        .iter()
        .map(|(t, n)| format!("'{t}' is now {n}"))
        .collect::<Vec<_>>()
        .join(", ");
    format!(
        concat!(
            "Patch names were made mesh-safe ({}): a mesh cannot have spaces or symbols ",
            "in a boundary name. Use these spellings from now on and tell the user once, in ",
            "passing - do not ask them to retype anything."
        ),
        said
    )
}

/// Port of `rename_note`: one plain sentence for the person, naming each change.
pub fn rename_note(renames: Value) -> Result<String, String> {
    if !truthy(&renames)? {
        return Ok(String::new());
    }
    let m = dict(&renames).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'items'",
            type_name(&renames)
        )
    })?;
    let pairs = m
        .iter()
        .map(|(k, v)| Ok((k.clone(), py_str(v)?)))
        .collect::<Result<Vec<_>, String>>()?;
    Ok(spelled_note(&pairs))
}

/// `Rename(**r)` / `Retype(**r)`: the fields in their declared order, Python's TypeErrors for anything else.
fn fields_of(class: &str, fields: [&str; 3], r: &Value) -> Result<[String; 3], String> {
    let m = dict(r).ok_or_else(|| {
        format!("TypeError: meshpipeline.contracts.patch_names.{class}() argument after ** must be a mapping, not {}", type_name(r))
    })?;
    if let Some(k) = m.keys().find(|k| !fields.contains(&k.as_str())) {
        return Err(format!(
            "TypeError: {class}.__init__() got an unexpected keyword argument '{k}'"
        ));
    }
    let missing: Vec<String> = fields
        .iter()
        .filter(|f| !m.contains_key(**f))
        .map(|f| format!("'{f}'"))
        .collect();
    if !missing.is_empty() {
        let list = match missing.as_slice() {
            [a] => a.clone(),
            [a, b] => format!("{a} and {b}"),
            all => format!("{}, and {}", all[..2].join(", "), all[2]),
        };
        let s = if missing.len() > 1 { "s" } else { "" };
        return Err(format!(
            "TypeError: {class}.__init__() missing {} required positional argument{s}: {list}",
            missing.len()
        ));
    }
    let get = |k: &str| py_str(&m[k]);
    Ok([get(fields[0])?, get(fields[1])?, get(fields[2])?])
}

/// Port of `declaration_note_data`: `declaration_note` of the changes holding these renames, retypes and notes.
pub fn declaration_note_data(
    renames: Value,
    retypes: Value,
    notes: Value,
) -> Result<String, String> {
    let items = |v: &Value| {
        iterate(v).map_err(|_| format!("TypeError: '{}' object is not iterable", type_name(v)))
    };
    let renames = items(&renames)?
        .iter()
        .map(|r| fields_of("Rename", ["typed", "name", "reason"], r))
        .collect::<Result<Vec<_>, String>>()?;
    let retypes = items(&retypes)?
        .iter()
        .map(|r| fields_of("Retype", ["name", "typed", "role"], r))
        .collect::<Result<Vec<_>, String>>()?;
    let notes = items(&notes)?;
    let mut by_reason: Vec<(&str, Vec<&[String; 3]>)> = Vec::new();
    for r in &renames {
        match by_reason.iter_mut().find(|(k, _)| *k == r[2]) {
            Some((_, items)) => items.push(r),
            None => by_reason.push((&r[2], vec![r])),
        }
    }
    let mut parts = Vec::new();
    if let Some(at) = by_reason.iter().position(|(k, _)| *k == "spelling") {
        let (_, spelled) = by_reason.remove(at);
        parts.push(spelled_note(
            &spelled
                .iter()
                .map(|r| (r[0].clone(), r[1].clone()))
                .collect::<Vec<_>>(),
        ));
    }
    for (reason, items) in &by_reason {
        let pairs = items
            .iter()
            .map(|r| format!("'{}' is now {}", r[0], r[1]))
            .collect::<Vec<_>>()
            .join(", ");
        let why = match *reason {
            "reserved" => "the mesher already uses that name for a boundary of its own",
            "duplicate" => "two boundaries cannot share a name, whatever the capitals",
            "ground" => concat!(
                "the ground under a body in an external flow is the floor of the domain, and that ",
                "floor is always called ground"
            ),
            other => other,
        };
        let tail = "these spellings from now on and tell the user once, in passing.";
        parts.push(format!("Patch names changed ({pairs}): {why}. Use {tail}"));
    }
    if !retypes.is_empty() {
        let pairs = retypes
            .iter()
            .map(|[n, t, r]| {
                format!(
                    "{} typed '{t}' is a {r}",
                    if n.is_empty() { "a patch" } else { n }
                )
            })
            .collect::<Vec<_>>()
            .join(", ");
        parts.push(format!(
            concat!(
                "Boundary types were read as the kinds the mesher knows ({}). Use ",
                "these types from now on; tell the user only if a reading could surprise ",
                "them."
            ),
            pairs
        ));
    }
    // `"\n".join(parts)`: every note must be a str
    for note in notes {
        match note {
            Value::String(n) => parts.push(n),
            other => {
                return Err(format!(
                    "TypeError: sequence item {}: expected str instance, {} found",
                    parts.len(),
                    type_name(&other)
                ));
            }
        }
    }
    Ok(parts.join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_and_roles() {
        assert_eq!(
            mesh_safe(json!("car wall"), "patch".into()).unwrap(),
            "car_wall"
        );
        assert_eq!(
            mesh_safe(json!("2nd outlet"), "patch".into()).unwrap(),
            "p_2nd_outlet"
        );
        assert_eq!(
            case_name(json!("outer"), "patch".into()).unwrap(),
            "outer_patch"
        );
        assert!(
            reserved("procBoundary0to12") && reserved("\u{FB01}xedWalls") && !reserved("processor")
        );
        assert_eq!(
            casefold("Au\u{DF}enhaut \u{13A0}\u{AB70} \u{3C2} \u{130}"),
            "aussenhaut \u{13A0}\u{13A0} \u{3C3} i\u{307}"
        );
        assert_eq!(
            canonical_role(json!("Velocity_Inlet"), None).unwrap(),
            Some("inlet".into())
        );
        assert!(
            role_hint(json!(" opening "), Some(json!(["inlet", "outlet", "wall"])))
                .unwrap()
                .starts_with("'opening' could be 'inlet' or")
        );
    }
}
