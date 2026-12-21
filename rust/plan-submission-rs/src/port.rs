//! The Rust port of `src/meshpipeline/agents/intake/plan_submission.py`: the plan the application submits itself - the
//! arguments for an FEA part, a flow part or a repair-only part, in fixed words, from what the user confirmed and said.
//! The turn that submits it (`ScriptedPlanTurn`) stays Python.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use engine_text_rs::port::{compile, translate};
use fancy_regex::{Captures, Regex};
use flow_conditions_rs::port as fc;
use flow_rs::port as flow;
use ground_plane_rs::port::{dict, digit, iterate, type_name};
use measured_setup_rs::port::{float, g};
use said_kind_rs::port::{Words, fold, get};
use serde_json::{Map, Value, json};
use unit_clarification_rs::port::{dict_value, lower, py_dict};
use vocabulary_rs::port::{str_or_empty, to_display, truthy};

const FEA_LEAD: &str = "a solid part for structural analysis (FEA)";
const SIZE: &str = r"Part size: (\d+) x (\d+) x (\d+) mm";
const UNIT: &str = r"The file is in ([a-z]+)";
const BODIES: &str = r"(\d+) bodies\.";
const LEAD_NAME: &str = r"^\s*\(([^()]*)\)";
const FILE_NAME: &str = r"the file is [^,(]*\(([^()]*)\), input_kind";
const AXIS: &str = r"The fluid travels along ([+-][xyz])\.";
const REFERENCE: &str = r"Reference length: (\d+(?:\.\d+)?) mm";
const MARGINS: &str = concat!(
    r"Far-field margins in reference lengths: ([\d.]+) upstream, ([\d.]+) downstream, ",
    r"([\d.]+) to each side, ([\d.]+) above\."
);
const KIND: &str =
    r"input_kind (body-surface|fluid-domain|solid-body); the fluid flows (through|around) it\.";
// `$` in Python is the end, or the newline that ends the text
const OPENINGS: &str = r"Openings: ([^\n]*?)\.(?: |\n?\z)";
const OPENING_ROW: &str = r"^([^\s;(]+) \((inlet|outlet)\)";
const ACROSS: &str = r"(\d+(?:\.\d+)?) mm across";
const CENTRE_BODY: &str = r"round a (\d+(?:\.\d+)?) mm centre body";
const WIDE: &str = r", (\d+(?:\.\d+)?) x (\d+(?:\.\d+)?) mm";
const AT: &str = r"at \((-?\d+(?:\.\d+)?), (-?\d+(?:\.\d+)?), (-?\d+(?:\.\d+)?)\) mm";
const TRIANGLES: &str = r"\bElements: triangles\b";
/// The heads of a declaration that settled a shell, of a solid part and of a surface file (application/shell_check).
const SHELL_HEAD: &str = concat!(
    "Meshed as: a shell - the mid-surface with plate elements, each with its wall thickness, in Nastran, ",
    "CalculiX, Abaqus and Ansys files."
);
const SURFACE_HEAD: &str = concat!(
    "Meshed as: a shell - plate elements on the surface as given, in Nastran, CalculiX, Abaqus and Ansys ",
    "files."
);
const KEPT_SOLID_PLAN: &str = concat!(
    "Walls too thick for a shell, and parts with no plate in them, are kept as solid elements in the ",
    "same mesh where they can be joined to the shells; the result says which parts are shells and ",
    "which are solid."
);
/// `pm.ANALYSIS_LABELS`, and whether each is meshed as itself yet.
const ANALYSES: [(&str, &str, bool); 7] = [
    ("static", "Static stress", true),
    ("modal", "Vibration (modal)", true),
    ("buckling", "Buckling", true),
    ("thermal", "Thermal or thermal stress", false),
    ("nonlinear", "Nonlinear or contact", false),
    ("impact", "Impact or crash", false),
    ("fatigue", "Fatigue", false),
];
const OWN_WORDS: &str = "The user's own words are kept as notes, word for word.";

/// A pattern that tells capitals apart, compiled once, and its first match's groups.
macro_rules! first {
    ($pattern:ident, $text:expr) => {{
        static R: OnceLock<Regex> = OnceLock::new();
        let rx = R.get_or_init(|| compile(&translate($pattern, false)));
        rx.captures($text).ok().flatten()
    }};
}

// ------------------------------------------------------------------------------------------------
// Python's values

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

fn group<'t>(m: &Captures<'t>, i: usize) -> &'t str {
    m.get(i).map_or("", |g| g.as_str())
}

/// `str(v)`.
fn py_str(v: &Value) -> Result<String, String> {
    if let Value::String(s) = v {
        return Ok(s.clone());
    }
    let list = str_or_empty(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

/// `v.get(key)`, null for a key that is not there; Python's AttributeError for what is no mapping.
fn at(v: &Value, key: &str) -> Result<Value, String> {
    let held = get(v, key);
    let held = held.ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(v)
        )
    })?;
    Ok(held.cloned().unwrap_or_default())
}

/// `v[key]`, or Python's error.
fn index(v: &Value, key: &str) -> Result<Value, String> {
    if let Some(held) = get(v, key) {
        return held.cloned().ok_or_else(|| format!("KeyError: '{key}'"));
    }
    Err(match type_name(v) {
        "str" => "TypeError: string indices must be integers, not 'str'".into(),
        kind @ ("list" | "tuple") => {
            format!("TypeError: {kind} indices must be integers or slices, not str")
        }
        kind => format!("TypeError: '{kind}' object is not subscriptable"),
    })
}

/// `raw or ()`, iterated.
fn items(raw: &Value) -> Result<Vec<Value>, String> {
    if truthy(raw) {
        iterate(raw)
    } else {
        Ok(Vec::new())
    }
}

/// `float(v)`, or Python's error.
fn number(v: &Value) -> Result<f64, String> {
    if let Some(f) = float(v) {
        return Ok(f);
    }
    Err(match type_name(v) {
        "str" => {
            let shown = py_str(&json!([v]))?;
            format!(
                "ValueError: could not convert string to float: {}",
                &shown[1..shown.len() - 1]
            )
        }
        "int" => "OverflowError: int too large to convert to float".into(),
        kind => {
            format!("TypeError: float() argument must be a string or a real number, not '{kind}'")
        }
    })
}

/// `f"{v:g}"` of a number.
fn general(v: &Value) -> Result<String, String> {
    match type_name(v) {
        "int" | "float" | "bool" => Ok(g(number(v)?, 6)),
        "str" => Err("ValueError: Unknown format code 'g' for object of type 'str'".into()),
        kind => Err(format!(
            "TypeError: unsupported format string passed to {kind}.__format__"
        )),
    }
}

/// `dict(v)`: a mapping's items as they are, or a sequence of pairs; Python's error for a value that is neither.
fn copied(v: &Value) -> Result<Value, String> {
    if !truthy(v) {
        iterate(v)?;
    }
    py_dict(&Some(v.clone())).map(dict_value)
}

/// `{**v, ...}`, before the new keys.
fn spread(v: &Value) -> Result<Map<String, Value>, String> {
    dict(v).cloned().ok_or_else(|| match get(v, "") {
        Some(_) => "NotImplementedError: a dict with keys other than str".to_owned(),
        None => format!("TypeError: '{}' object is not a mapping", type_name(v)),
    })
}

/// `" ".join(text.split()[:8])[:80]`.
fn domain_of(text: &str) -> String {
    let words: Vec<&str> = text
        .split(space)
        .filter(|w| !w.is_empty())
        .take(8)
        .collect();
    words.join(" ").chars().take(80).collect()
}

fn display(vocabulary: &str, key: &Value) -> Result<String, String> {
    to_display(vocabulary.to_owned(), key.clone())
}

// ------------------------------------------------------------------------------------------------
// the part

/// What the declaration says of the part.
struct Part {
    name: String,
    size: String,
    unit: String,
    /// how many bodies, as an int's digits
    bodies: String,
}

fn part_of(messages: &Value) -> Result<Part, String> {
    let text = flow::latest_declaration(messages.clone())?;
    let named = match text.split_once(FEA_LEAD) {
        Some((_, rest)) => first!(LEAD_NAME, rest),
        None => first!(FILE_NAME, &text),
    };
    let size = first!(SIZE, &text);
    let bodies = first!(BODIES, &text).map(|m| {
        let ascii = |c| digit(c).map_or('0', |d| char::from(b'0' + d));
        let digits: String = group(&m, 1).chars().map(ascii).collect();
        let digits = digits.trim_start_matches('0');
        if digits.is_empty() { "0" } else { digits }.to_owned()
    });
    Ok(Part {
        name: named
            .map(|m| group(&m, 1).trim_matches(space).to_owned())
            .unwrap_or_default(),
        size: size
            .map(|m| [1, 2, 3].map(|i| group(&m, i)).join("x"))
            .unwrap_or_default(),
        unit: first!(UNIT, &text)
            .map(|m| group(&m, 1).to_owned())
            .unwrap_or_default(),
        bodies: bodies.unwrap_or_else(|| "1".to_owned()),
    })
}

/// Port of `fea_part_words`: the part's name, size and unit, as the declaration writes them.
pub fn fea_part_words(messages: Value) -> Result<Value, String> {
    let p = part_of(&messages)?;
    let bodies = p
        .bodies
        .parse::<i64>()
        .map_or_else(|_| json!({ "$int": p.bodies }), |n| json!(n));
    Ok(json!({ "name": p.name, "size": p.size, "unit": p.unit, "bodies": bodies }))
}

impl Part {
    fn is_assembly(&self) -> bool {
        self.bodies != "0" && self.bodies != "1"
    }

    fn named<'a>(&'a self, default: &'a str) -> &'a str {
        if self.name.is_empty() {
            default
        } else {
            &self.name
        }
    }

    /// `_part_phrase`: what the part is, and its size and unit.
    fn phrase(&self, default: &str) -> String {
        let mut out = self.named(default).to_owned();
        if !self.size.is_empty() {
            out += &format!(", {} mm", self.size.replace('x', " x "));
        }
        if !self.unit.is_empty() {
            out += &format!(" (the file is in {})", self.unit);
        }
        out
    }
}

/// `_quotes`: the user's own specific words, kept as notes word for word.
fn quotes(messages: &Value) -> Result<Vec<String>, String> {
    static R: OnceLock<[Words; 2]> = OnceLock::new();
    let [specific, ok] = R.get_or_init(|| [flow::SPECIFIC_WORDS, flow::OK_WORDS].map(Words::new));
    let mut skip = vec![flow::stage_continue()?];
    for buttons in [
        flow::purpose_buttons()?,
        flow::analysis_buttons()?,
        flow::step_buttons()?,
    ] {
        for b in iterate(&buttons)? {
            skip.push(py_str(&b)?);
        }
    }
    let mut out = flow::user_texts(messages.clone())?;
    out.retain(|t| {
        let folded = fold(t);
        !skip.contains(t) && specific.found(&folded) && !ok.found(&folded)
    });
    Ok(out)
}

/// The arguments every plan carries, in their order, `extra` before the engine's.
fn submission(
    [domain, request, review]: [String; 3],
    patches: Value,
    [purpose, input_kind]: [&Value; 2],
    extra: &[(&str, Value)],
    (engine, engine_params): (String, &Value),
) -> Result<Map<String, Value>, String> {
    let mut out = Map::new();
    let mut put = |key: &str, v: Value| out.insert(key.to_owned(), v);
    put("domain", json!(domain_of(&domain)));
    put("request_txt", json!(request));
    put("review_brief_txt", json!(review));
    put("patches", patches);
    put("dimensionality", json!("3D"));
    put("purpose", json!(display("purpose", purpose)?));
    put("input_kind", json!(display("input_kind", input_kind)?));
    for (key, v) in extra {
        put(key, v.clone());
    }
    put("mesh_engine", json!(engine));
    put("engine_source", json!("suggested_confirmed"));
    put("engine_params", copied(engine_params)?);
    Ok(out)
}

fn with_quotes(mut out: Map<String, Value>, messages: &Value) -> Result<Value, String> {
    let quotes = quotes(messages)?;
    if !quotes.is_empty() {
        out.insert("user_note_quotes".to_owned(), json!(quotes));
    }
    Ok(Value::Object(out))
}

/// Port of `fea_submission`: the FEA plan's arguments, from the declaration and the analysis.
pub fn fea_submission(
    messages: Value,
    engine: String,
    engine_params: Value,
) -> Result<Value, String> {
    let part = part_of(&messages)?;
    let analysis = flow::analysis_said(messages.clone())?;
    let known = ANALYSES.into_iter().find(|(key, ..)| *key == analysis);
    let (_, label, now) = known.unwrap_or(("static", "Static stress", true));
    let what = part.phrase(if part.is_assembly() {
        "the assembly"
    } else {
        "the part"
    });
    let declaration = flow::latest_declaration(messages.clone())?;
    let shell = declaration.contains(SHELL_HEAD);
    let mesh = if shell || declaration.contains(SURFACE_HEAD) {
        let elements = if first!(TRIANGLES, &declaration).is_some() {
            "linear 3-node triangles"
        } else {
            "linear 4-node quads, a few 3-node triangles"
        };
        let summary = format!(
            "a shell mesh - plate elements ({elements}) on the part's mid-surface, or on the "
        ) + "surface itself for a surface file, each carrying its wall thickness, every face kept as a named "
            + "group";
        let kept = if shell {
            format!(" {KEPT_SOLID_PLAN}")
        } else {
            String::new()
        };
        format!("The mesh is {summary}.{kept}")
    } else {
        concat!(
            "The mesh is a solid mesh of second-order 10-node elements (element_order 2) with every face kept as ",
            "a named group."
        )
        .to_owned()
    };
    let run = if now {
        format!("{} analysis", lower(label))
    } else {
        format!("{label} analysis (coming soon - meshed as for static stress)")
    };
    let request = [
        format!("Structural FEA of {what}, confirmed by the user on the FEA stage. "),
        format!("The user will run a {run}. {mesh} "),
        "No supports, loads or materials were stated in the chat: the user sets them in their own "
            .to_owned(),
        "solver on the named faces. ".to_owned(),
        OWN_WORDS.to_owned(),
    ]
    .concat();
    let review = concat!(
        "The part is meshed whole, with no region missing. Every face of the part is present as a ",
        "named group. Elements are well shaped, with no inverted or degenerate elements. Thin walls ",
        "and small features are kept."
    );
    let domain = format!(
        "{} {label} FEA",
        part.named(if part.is_assembly() {
            "assembly"
        } else {
            "part"
        })
    );
    let kinds = [&json!("structural"), &json!("solid-body")];
    let texts = [domain, request, review.to_owned()];
    let out = submission(texts, json!([]), kinds, &[], (engine, &engine_params))?;
    with_quotes(out, &messages)
}

/// Port of `repair_submission`: the repair-only plan's arguments - repair the CAD, hand back a STEP, mesh nothing.
pub fn repair_submission(
    messages: Value,
    engine: String,
    engine_params: Value,
) -> Result<Value, String> {
    let part = part_of(&messages)?;
    let what = part.phrase(if part.is_assembly() {
        "the assembly"
    } else {
        "the part"
    });
    let request = [
        format!("Repair the CAD of {what} only, as the user chose on the geometry stage: check it for problems "),
        "that stop it meshing, repair what can be repaired, and hand back the repaired STEP with a repair ".to_owned(),
        "report. No mesh is made. ".to_owned(),
        OWN_WORDS.to_owned(),
    ]
    .concat();
    let review = concat!(
        "The repaired part is one valid solid per body, with no problem left that the repair could fix, and no ",
        "change larger than the review threshold applied without the user's approval."
    );
    let texts = [
        format!("{} CAD repair", part.named("part")),
        request,
        review.to_owned(),
    ];
    let kinds = [&json!("structural"), &json!("solid-body")];
    let goal = [("repair_goal", json!("standalone"))];
    let out = submission(texts, json!([]), kinds, &goal, (engine, &engine_params))?;
    with_quotes(out, &messages)
}

// ------------------------------------------------------------------------------------------------
// the flow part

fn number_in(text: &str) -> Result<Value, String> {
    number(&json!(text)).map(|f| json!(f))
}

/// `_with_declared_openings`: each inlet or outlet with neither size nor place given them back from the declaration.
fn with_openings(patches: Vec<Value>, declaration: &str) -> Result<Vec<Value>, String> {
    let Some(rows) = first!(OPENINGS, declaration) else {
        return Ok(patches);
    };
    let mut said: Vec<(String, Map<String, Value>)> = Vec::new();
    for row in group(&rows, 1).split("; ") {
        let Some(head) = first!(OPENING_ROW, row.trim_matches(space)) else {
            continue;
        };
        let mut got = Map::new();
        if let Some(m) = first!(ACROSS, row) {
            got.insert("diameter_mm".to_owned(), number_in(group(&m, 1))?);
            if let Some(c) = first!(CENTRE_BODY, row) {
                got.insert("inner_diameter_mm".to_owned(), number_in(group(&c, 1))?);
            }
        } else if let Some(m) = first!(WIDE, row) {
            got.insert("width_mm".to_owned(), number_in(group(&m, 1))?);
            got.insert("height_mm".to_owned(), number_in(group(&m, 2))?);
        }
        if let Some(m) = first!(AT, row) {
            let place: Result<Vec<Value>, String> = (1..4)
                .map(|i| number_in(group(&m, i)).map(signed))
                .collect();
            got.insert("near_mm".to_owned(), json!(place?));
        }
        said.push((group(&head, 1).to_owned(), got));
    }
    let mut out = Vec::new();
    for p in patches {
        let mut known = false;
        for key in ["diameter_mm", "area_mm2", "width_mm", "near_mm"] {
            known = known || truthy(&at(&p, key)?);
        }
        let port = matches!(at(&p, "type")?.as_str(), Some("inlet" | "outlet"));
        let name = if port && !known {
            Some(py_str(&at(&p, "name")?)?)
        } else {
            None
        };
        let extra = name
            .and_then(|n| said.iter().rev().find(|(s, _)| *s == n))
            .map(|(_, got)| got);
        out.push(match extra.filter(|e| !e.is_empty()) {
            Some(extra) => {
                let mut p = spread(&p)?;
                p.extend(extra.clone());
                Value::Object(p)
            }
            None => p,
        });
    }
    Ok(out)
}

/// A float as the bindings carry it: "-0" in a place reads as -0.0.
fn signed(v: Value) -> Value {
    let zero = v.as_f64().is_some_and(|f| f == 0.0 && f.is_sign_negative());
    if zero { json!({ "$num": "-0" }) } else { v }
}

/// Port of `cfd_case`: what the CFD plan is built from, None when the declaration does not carry what a plan needs.
pub fn cfd_case(messages: Value, intake_patches: Value) -> Result<Option<Value>, String> {
    let text = flow::latest_declaration(messages)?;
    let Some(kind) = first!(KIND, &text) else {
        return Ok(None);
    };
    let case = |purpose: &str, patches: Vec<Value>, extra: Map<String, Value>| {
        Ok(Some(
            json!({ "purpose": purpose, "input_kind": group(&kind, 1), "patches": patches, "extra": extra }),
        ))
    };
    if group(&kind, 2) == "through" {
        let given = items(&intake_patches)?
            .into_iter()
            .filter(|p| get(p, "").is_some())
            .collect();
        let patches = with_openings(given, &text)?;
        let has = |role: &str| {
            patches
                .iter()
                .any(|p| get(p, "type").flatten().is_some_and(|t| t == role))
        };
        if !has("inlet") || !has("outlet") {
            return Ok(None);
        }
        return case("internal_cfd", patches, Map::new());
    }
    let Some(axis) = first!(AXIS, &text) else {
        return Ok(None);
    };
    let mut names = vec![("wall", "wall")];
    if text.contains("The part stands on the ground.") {
        names.push(("ground", "wall"));
    }
    names.push(("farfield", "farfield"));
    let patches = names
        .into_iter()
        .map(|(name, kind)| json!({ "name": name, "type": kind }));
    let mut extra = Map::new();
    extra.insert("flow_axis".to_owned(), json!(group(&axis, 1)));
    if let (Some(length), Some(margins)) = (first!(REFERENCE, &text), first!(MARGINS, &text)) {
        let length = number(&json!(group(&length, 1)))? / 1000.0;
        extra.insert("reference_length_m".to_owned(), json!(length));
        let mut extents = Map::new();
        for (i, side) in ["upstream", "downstream", "lateral", "vertical"]
            .into_iter()
            .enumerate()
        {
            extents.insert(side.to_owned(), number_in(group(&margins, i + 1))?);
        }
        extra.insert("requested_extents".to_owned(), Value::Object(extents));
    }
    case("external_cfd", patches.collect(), extra)
}

/// `_left_to_proposal`: the plan's words for what the user left to the proposal, "" for nothing.
fn left_to_proposal(got: &Value) -> String {
    let parts = [
        ("the fluid", "said_fluid"),
        ("its speed", "said_speed"),
        ("the wall treatment", "said_wall"),
    ];
    let left: Vec<&str> = parts
        .into_iter()
        .filter(|(_, key)| !truthy(&got[*key]))
        .map(|(w, _)| w)
        .collect();
    if left.is_empty() {
        String::new()
    } else {
        format!("{} {}.", fc::ACCEPTED_LEAD, left.join(", "))
    }
}

/// `_FC.sentence` of the conditions as the conversation gives them.
fn sentence(got: &Value, internal: bool, patches: &Value) -> Result<String, String> {
    let text = |key: &str| str_or_empty(&got[key]);
    let said = truthy(&got["said_wall"]);
    fc::sentence(
        text("fluid")?,
        text("speed")?,
        text("wall")?,
        internal,
        Some(patches.clone()),
        said,
    )
}

/// Port of `cfd_submission`: the CFD plan's arguments, from the declaration and the conditions given or accepted.
pub fn cfd_submission(
    messages: Value,
    case: Value,
    engine: String,
    engine_params: Value,
) -> Result<Value, String> {
    let part = part_of(&messages)?;
    let external = index(&case, "purpose")? == "external_cfd";
    let got = flow::flow_conditions(messages.clone(), true)?;
    let what = part.phrase("the part");
    let band = if got["wall"] == "resolved" {
        "y⁺ ≈ 1"
    } else {
        "y⁺ 30–300"
    };
    let patches = index(&case, "patches")?;
    let all = iterate(&patches)?;
    let mut names = Vec::new();
    for p in &all {
        names.push(py_str(&at(p, "name")?)?);
    }
    let mut request = if external {
        "External flow around "
    } else {
        "Internal flow through "
    }
    .to_owned();
    request += &format!("{what}, confirmed by the user on the geometry stage. ");
    let mut rest = String::new();
    if external {
        let x = index(&case, "extra")?;
        rest += &format!(
            " The flow travels along {}.",
            py_str(&index(&x, "flow_axis")?)?
        );
        let e = at(&x, "requested_extents")?;
        if truthy(&e) {
            let length = general(&index(&x, "reference_length_m")?)?;
            let side = |key: &str| general(&index(&e, key)?);
            rest += &format!(
                " Far-field margins in reference lengths of {length} m: {} upstream, ",
                side("upstream")?
            );
            rest += &format!(
                "{} downstream, {} to each side, ",
                side("downstream")?,
                side("lateral")?
            );
            rest += &format!("{} above.", side("vertical")?);
        }
    } else {
        let mut ports = Vec::new();
        for p in &all {
            if !matches!(at(p, "type")?.as_str(), Some("inlet" | "outlet")) {
                continue;
            }
            let wide = at(p, "diameter_mm")?;
            let wide = if truthy(&wide) {
                format!(", {:.0} mm across", number(&wide)?)
            } else {
                String::new()
            };
            ports.push(format!(
                "{} ({}{wide})",
                py_str(&index(p, "name")?)?,
                py_str(&index(p, "type")?)?
            ));
        }
        rest += &format!(" Openings: {}.", ports.join("; "));
    }
    let left = left_to_proposal(&got);
    let left = if left.is_empty() { left } else { left + " " };
    request += &format!(
        "{}{rest} {left}{OWN_WORDS}",
        sentence(&got, !external, &patches)?
    );
    let review = [
        format!(
            "The fluid region is meshed whole. Every boundary patch is present: {}. ",
            names.join(", ")
        ),
        format!("Near-wall prism layers cover the walls for {band}. "),
        "Cell sizes grade smoothly from the walls into the ".to_owned(),
        if external {
            "flow and out to the far field, which encloses the body without clipping it."
        } else {
            "core of the passage, with the openings resolved."
        }
        .to_owned(),
    ]
    .concat();
    let domain = format!(
        "{} {} flow",
        part.named("part"),
        if external { "external" } else { "internal" }
    );
    let kinds = [&index(&case, "purpose")?, &index(&case, "input_kind")?];
    let texts = [domain, request, review];
    let mut out = submission(texts, patches, kinds, &[], (engine, &engine_params))?;
    out.extend(spread(&index(&case, "extra")?)?);
    if !external && all.iter().any(|p| get(p, "near_mm").flatten().is_some()) {
        out.insert("port_details_note".to_owned(), json!("captured"));
    }
    with_quotes(out, &messages)
}

/// Port of `with_conditions_sentence`: a summary redone in the model's own words keeps the conditions the conversation
/// answered; `args` itself when there is nothing to add.
pub fn with_conditions_sentence(messages: Value, args: Value) -> Result<Value, String> {
    let declared = flow::cfd_declared(messages.clone())?;
    let request = str_or_empty(&at(&args, "request_txt")?)?;
    if !declared || !flow::conditions_answered(messages.clone())? {
        return Ok(args);
    }
    let patches = items(&at(&args, "patches")?)?
        .into_iter()
        .filter(|p| get(p, "").is_some());
    let patches = json!(patches.collect::<Vec<_>>());
    let got = flow::flow_conditions(messages.clone(), true)?;
    let mut request = request;
    if let Some(stored) = fc::read(request.clone(), Some(patches.clone()))? {
        let plain = |v: &Value| -> Result<String, String> {
            let text = py_str(v)?;
            let words: Vec<&str> = text.split(space).filter(|w| !w.is_empty()).collect();
            Ok(lower(&words.join(" ")))
        };
        let said = |key: &str| truthy(&got[key]);
        let stale = (said("said_fluid")
            && json!(fc::fluid_key(str_or_empty(&got["fluid"])?)?) != stored["fluid"])
            || (said("said_speed") && plain(&got["speed"])? != plain(&stored["speed_words"])?)
            || (said("said_wall") && got["wall"] != stored["wall"]);
        if !stale {
            return Ok(args);
        }
        request = fc::without(request)?;
    }
    let internal = flow::flow_kind_of(messages)? == "internal";
    let left = left_to_proposal(&got);
    let left = if left.is_empty() {
        left
    } else {
        format!(" {left}")
    };
    let text = format!(
        "{} {}{left}",
        request.trim_end_matches(space),
        sentence(&got, internal, &patches)?
    );
    let mut out = spread(&args)?;
    out.insert("request_txt".to_owned(), json!(text.trim_matches(space)));
    Ok(Value::Object(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn declared(rest: &str) -> Value {
        let mark = "GEOMETRY CHECK (confirmed by the user):";
        json!([{ "role": "assistant", "content": format!("{mark} {rest}") }])
    }

    #[test]
    fn an_fea_plan_says_only_what_was_confirmed() {
        let all = declared(
            "a solid part for structural analysis (FEA) (bracket), x. Part size: 1 x 2 x 3 mm.",
        );
        let got = fea_submission(all, "Gmsh".into(), json!({})).unwrap();
        assert_eq!(got["domain"], "bracket Static stress FEA");
        let request = got["request_txt"].as_str().unwrap();
        assert!(
            request.starts_with("Structural FEA of bracket, 1 x 2 x 3 mm, confirmed by the user")
        );
        assert_eq!(got.get("user_note_quotes"), None);
    }

    #[test]
    fn an_internal_flow_takes_its_openings_from_the_declaration() {
        let said = concat!(
            "the file is a tube, input_kind body-surface; the fluid flows through it. ",
            "Openings: in (inlet), 40 mm across at (0, 0, 0) mm; out (outlet), 5 x 6 mm."
        );
        let patches = json!([{"name": "in", "type": "inlet"}, {"name": "out", "type": "outlet"}]);
        let case = cfd_case(declared(said), patches).unwrap().unwrap();
        assert_eq!(case["patches"][0]["diameter_mm"], 40.0);
        assert_eq!(case["patches"][1]["height_mm"], 6.0);
    }
}
