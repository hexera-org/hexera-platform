//! The Rust port of `src/meshpipeline/agents/intake/plan_talk.py`: what one message at the plan step means - start the
//! mesh, ask once, wait, a mesh requirement, a question or a turn for the intake - and what is said back, in plain words,
//! from the rows the checklist took. The small rules it asks other modules for are here too: part_matches' `covered`,
//! plan_cost's `worth_saying` and the one count rule (fea_plan.count_reached, mesh_requirements.count_met).

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use engine_text_rs::port::{compile, translate};
use fancy_regex::Regex;
use ground_plane_rs::port::{dict, iterate, type_name};
use measured_setup_rs::port::{float, g};
use num_bigint::BigInt;
use patch_names_rs::port::casefold;
use said_kind_rs::port::{Words, fold, get};
use serde_json::{Map, Value, json};
use user_notes_rs::port::{capital, is_digit, said as note_said};
use vocabulary_rs::port::{engines_named_in, str_or_empty, truthy};

pub const ASK_LINE: &str = "To start the mesh, press Proceed on the card.";
const ASKED_BEFORE: &str = "Start the mesh now?";
const STILL_READING: &str =
    "Still reading that one. The list on the card will show it in a moment.";
const READ_BEFORE_RUN: &str = "Kept. I'll read it before the mesh starts.";
const READ_FAILED: &str =
    "I couldn't read that one just now. It's kept, and it will be read again when the mesh starts.";
const NOT_READ: &str = "That doesn't set anything on the mesh, so nothing on the plan changes.";
const NOT_READ_MESH: &str =
    "No mesh setting of ours matches that, so nothing on the plan changes for it.";
const NOT_BY_MESHING: &str = concat!(
    "Removing or filling features changes the CAD itself, which meshing can't do, so the mesh follows ",
    "the part as it is."
);
const PICTURE_ONLY: &str = concat!(
    "I've kept the picture. I don't read pictures myself, so tell me what you want there, for example ",
    "\"1 mm here\", or click the spot on the model."
);
const PICTURE_NOTE: &str = concat!(
    "I've kept the picture with your note, but I don't read pictures myself, so the place comes from ",
    "your words or a face you click."
);
pub const NO_CHECKLIST: &str =
    "It's read when the run starts, and the result says whether this mesher could apply it.";
const CONFIRM_ON_RESULT: &str = "I'll confirm on the result whether this mesher could apply it.";
const CLICK_IF_ELSEWHERE: &str =
    "That's my guess from your words; click it on the model if you meant another spot.";
pub const COUNT_SETS_HOW_FINE: &str = "The count sets how fine the whole part is.";
const EDGES_WHERE: &str = "the edges";
const MAX_SAID: usize = 3;

/// `_FILLER`: words that carry nothing in a go.
const FILLER: &str = "ah all alright and awesome brilliant cool excellent fab fantastic fine good great hey just k kk lovely much \
    nice now oh ok okay perfect please pls really right so super sure thank thanks then thx ty very well yeah \
    yep yes you yup";
/// `_ANALYSIS_WORDS`: the plan words a statement about the plan's own analysis may hold.
const ANALYSIS_WORDS: &str = "analysis buckling fatigue fea frequencies frequency harmonic modal static stress structural vibration";
/// `_POINTING`: words that only point at what was clicked.
const POINTING: &str = "a an area at bend bends bit bore bores boss chamfer corner cutout edge edges exactly face faces fillet \
    fillets flange groove here hole holes i in is it its just lip me mean meant my notch notches ok okay on one \
    ones opening place please pls plz pocket rib right round shaft shafts slot slots spot surface tab that thats \
    the there these thin this those wall walls yeah yep yes";
const GO_CLAUSES: &str = concat!(
    r"^(?:go|go ahead|go for it|go on|proceed|start|begin|run|run it|mesh|mesh it|do it|send it|ship it|",
    r"carry on|continue)$|^(?:it |that |this |all )?(?:looks|sounds|seems) (?:good|fine|great|ok|okay|right|",
    r"perfect)(?: to me)?$|^no (?:more|other|further) (?:changes|requirements|edits|notes)(?: from me)?$|",
    r"^(?:go ahead and |please )?(?:proceed|go ahead|go on|move on|carry on|continue)(?: (?:to|",
    r"with) (?:mesh(?:ing)?|mesh generation|meshing generation|the mesh(?:ing)?|the mesh generation|",
    r"generation|it|this|the run))?$|^(?:start|begin|run|generate|build|make|create|",
    r"kick off) (?:mesh(?:ing)?|mesh generation|meshing generation|the mesh(?:ing)?|the mesh generation|",
    r"generation|it|this|the run)$|^(?:start|begin) (?:meshing|generating|the meshing)(?: it)?$|^(?:lets|",
    r"let us) (?:go|mesh(?: it)?|proceed|start|begin|run(?: it)?|do it|do this|go ahead|move on|get meshing|",
    r"get going)(?: (?:to|with|on) (?:mesh(?:ing)?|mesh generation|meshing generation|the mesh(?:ing)?|",
    r"the mesh generation|generation|it|this|the run))?$|^(?:lets|let us) (?:start|begin|run|generate|build|",
    r"make) (?:mesh(?:ing)?|mesh generation|meshing generation|the mesh(?:ing)?|the mesh generation|",
    r"generation|it|this|the run)$|^(?:i m|im|i am|we re|were|we are)? ?(?:good|ready|done|happy|set|",
    r"finished)(?: to (?:go|mesh|proceed|start|run(?: it)?|go ahead)| for (?:the )?mesh(?:ing)?| with (?:it|",
    r"this|that|the plan)| here)?$|^(?:good|ready) to (?:go|mesh|proceed|start|run(?: it)?)$|^(?:thats|",
    r"that is|that s) (?:all|it|everything|enough)(?: from me)?(?: for now)?$|^(?:nothing (?:else|",
    r"more))(?: to add)?$|^(?:thats|that is|that s) (?:all|it) (?:i need|i want)$|^(?:i have|",
    r"ive) (?:nothing (?:else|more))(?: to add)?$|^(?:mesh|meshing) (?:time|away)$"
);
const ACTION_GO: &str = concat!(
    r"^(?:go|go ahead|go for it|go on|proceed|start|begin|run|run it|mesh|mesh it|do it|send it|ship it|",
    r"carry on|continue)$|^(?:go ahead and |please )?(?:proceed|go ahead|go on|move on|carry on|",
    r"continue)(?: (?:to|with) (?:mesh(?:ing)?|mesh generation|meshing generation|the mesh(?:ing)?|",
    r"the mesh generation|generation|it|this|the run))?$|^(?:start|begin|run|generate|build|make|create|",
    r"kick off) (?:mesh(?:ing)?|mesh generation|meshing generation|the mesh(?:ing)?|the mesh generation|",
    r"generation|it|this|the run)$|^(?:lets|let us) (?:go|mesh(?: it)?|proceed|start|begin|run(?: it)?|do it|",
    r"go ahead|get going)$"
);
const BENIGN_NO: &str = r"\bno (?:more|other|further) (?:changes|requirements|edits|notes)\b";
const ASKED_LEAD: &str =
    r"^(?:can|could|shall|should|may|do|are|is) (?:we|i|you) (?:now )?|^(?:are we|am i) ";
const NEVER_GO: &str = concat!(
    r"\b(?:not|no|nope|don|dont|wait|hold|stop|cancel|later|yet|before|but|except|instead|without|unless|",
    r"first|again|change|redo)\b"
);
const HOLD: &str = concat!(
    r"\b(?:wait|hold|hang on|stop|not yet|later|not ready|one (?:sec|second|moment|minute)|(?:dont|do not|",
    r"don t) (?:proceed|start|go|mesh|run|begin|continue))\b|^(?:no|nope|not now)$"
);
const REQUIREMENT: &str = concat!(
    r"(?!\b[23]d\b)\d|\b(?:mm|cm|um|µm|micron|microns|finer|coarser|coarse|refine|refined|refinement|",
    r"refining|dense|denser|density|resolution|resolve|size|sizes|sizing|sized|element|elements|cell|cells|",
    r"layer|layers|inflation|quality|skew|skewness|aspect|jacobian|warp|warpage|growth|spacing|curvature|tet|",
    r"tets|tetra|hex|hexes|hexa|quad|quads|triangles|tris|quadratic|linear|yplus|smooth|smoother|gradual|",
    r"transition)\b"
);
const Q_WORD: &str = r"\b(?:what|whats|how|hows|which|why)\s+(?!about\b|if\b|not\b)[a-z]";
const Q_LEAD_IN: &str = r"\b(?:tell me|do you know|any idea|i wonder|wondering|curious)\b";
const Q_AUX: &str = r"^(?:is|are|does|do|did|will|would|was|were|should)\s+(?!you\b|u\b)[a-z]";
const MESH_ASK: &str = concat!(
    r"\b(?:count|how many|how long|how fine|how coarse|how big|how small|how dense|time|take|takes|set|",
    r"requirement|requirements)\b"
);
const NOT_OUR_NUMBERS: &str = r"\b(?:type|types|kind|kinds|order|shape|family|engine|mesher|why)\b";
const PLAN_WORDS: &str = concat!(
    r"\b(?:engine|mesher|purpose|internal|external|2d|3d|far ?field|domain|reference length|flow direction|",
    r"detail level|fidelity|cfd|fea|structural|thermal|modal|velocity|reynolds|mach|inlet|outlet|unit|units|",
    r"inches|metres|meters|millimetres|millimeters|analysis|static|stress|buckling|vibration|fatigue|",
    r"harmonic|frequency|frequencies|shell|solid|mid ?surface)\b"
);
const NOTHING_MORE: &str = concat!(
    r"^(?:(?:no|nope|nah)(?: thanks| thank you)? )?(?:nothing (?:else|more)(?: to add)?(?: from me)?|",
    r"no (?:more|other|further) (?:changes|requirements|edits|notes)(?: from me)?|(?:thats|that is|",
    r"that s) (?:all|it|everything)(?: from me)?|(?:i have|ive) nothing (?:else|more)(?: to add)?)$"
);
const NO_WORD: &str = r"^(?:no|nope|nah)(?: thanks| thank you)?$";
const GO_WORD: &str = concat!(
    r"\b(?:go|proceed|start|begin|run|mesh|meshing|generate|ready|done|finished|send|ship|continue|carry|",
    r"kick|lets|everything|good|fine|happy|sorted|set|complete|wrapped)\b"
);
const CONTEXT: &str = concat!(
    r"\b(?:material|materials|alumin(?:i)?um|alu|alloy|alloys|steel|stainless|titanium|copper|brass|bronze|",
    r"iron|cast|casting|forged|forging|machined|printed|plastic|abs|nylon|polymer|composite|carbon fibre|",
    r"carbon fiber|rubber|magnesium|inconel|load|loads|loaded|loading|force|forces|pressure|torque|moment|",
    r"moments|kn|newton|newtons|mpa|gpa|bolted|clamped|fixed|support|supports|supported|constraint|",
    r"constraints|boundary conditions|solver|abaqus|ansys|nastran|calculix|ccx|femap|optistruct|hypermesh|",
    r"ls dyna|lsdyna|comsol|code aster|marc|adina|solidworks simulation)\b"
);
const OF_THE_MESH: &str = r"\bmesh\w*\b";
const GEOMETRY_EDIT: &str = concat!(
    r"\b(?:remove|removing|delete|deleting|fill|filling|suppress|suppressing|defeature|defeaturing|",
    r"get rid of|take out|plug|erase)\b[^.?!]*\b(?:holes?|bores?|fillets?|chamfers?|features?|details?|",
    r"bosses|ribs?|notch(?:es)?|slots?|threads?|logos?|text|engravings?|rounds?|pockets?|grooves?)\b"
);
const PLAIN_BITS: &str = concat!(
    r"\by\s*\+\s*(?:of|=|:|at|around|about|below|under)?\s*(?:about\s*|around\s*|~\s*)?\d+(?:[.,]\d+)?|",
    r"\b\d+(?:[.,]\d+)?\s*(?:mm|cm|µm|um|microns?|m|in|inch(?:es)?)\b|\b\d+\s+(?:prism\s+|inflation\s+|",
    r"boundary\s+)?layers?\b"
);
const COUNT_AFTER: &str = concat!(
    r"(?:\b(?:(under|below|less than|fewer than|no more than|not more than|at most|max(?:imum)?|",
    r"up to|within|cap(?:ped)? at|limit(?:ed)? to|not exceed(?:ing)?|no greater than|lower than)|",
    r"(over|above|more than|at least|min(?:imum)?|no fewer than|no less than|not less than|",
    r"not fewer than)|(about|around|roughly|approximately|approx|circa|near|aim for|aiming for|",
    r"target(?:ing)?|of|~))\s+)?(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(k|thousand|m|",
    r"mil|mill?ion|millions|mio|b|bn|billion)?\s+(elements?|cells?|tets?|tetrahedra|hexes|hexahedra)\b"
);
const COUNT_BEFORE: &str = concat!(
    r"\b(?:element|cell|mesh)\s+count\b(?:\s+(?:of|to|at|is|should|must|be|stays?|stay|kept|keep|",
    r"it))*\s+(?:(?:(under|below|less than|fewer than|no more than|not more than|at most|",
    r"max(?:imum)?|up to|within|cap(?:ped)? at|limit(?:ed)? to|not exceed(?:ing)?|no greater than|",
    r"lower than)|(over|above|more than|at least|min(?:imum)?|no fewer than|no less than|",
    r"not less than|not fewer than)|(about|around|roughly|approximately|approx|circa|near|aim for|",
    r"aiming for|target(?:ing)?|of|~))\s+)?(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(k|",
    r"thousand|m|mil|mill?ion|millions|mio|b|bn|billion)?(?![\w.]|\s*(?:mm|cm|um|µm|inch|in\b|%))"
);
const C_RANGE_BEFORE: &str = r"\d\s*(?:k|m|million|thousand)?\s*(?:-|–|to|and)\s*$";
const C_REPLACED: &str = r"\b(?:instead of|rather than|from|not)\s+$";
const C_RANGE_AFTER: &str = r"^\s*(?:-|–|to)\s*\d";
const SPELLED: &str = concat!(
    r"\b(three quarters of a|a quarter of a|quarter of a|half of a|a quarter|half a|a half|",
    r"three|seven|eight|four|five|nine|one|two|six|ten|a)\s+(million|thousand)\b"
);
const PLAIN_MM: &str = r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*mm\b";
const MORE_THAN_A_SIZE: &str = concat!(
    r"\b(?:finer|coarser|coarse|refine\w*|dense\w*|layer\w*|inflation|quality|skew\w*|aspect|jacobian|",
    r"warp\w*|growth|ratio|curvature|tets?|tetra|hex\w*|quads?|triangles|tris|quadratic|linear|yplus|",
    r"smooth\w*|gradual|transition|cells? across|percent|cm|um|µm|micron\w*|inch\w*|max\w*|min\w*|under|",
    r"below|above|over|between|from|to|except|but|not|no|instead|whole|everywhere|rest|all over|and|or)\b|%|",
    r"\bx\b|[<>=]"
);
/// `_CLAUSES`' break between two clauses: capitals and small letters are told apart here.
const CLAUSE_BREAK: &str = r"[,.;:!?\n]+|\s[-–—]+\s|\s(?:and|then|so)\s";
/// A bound written after the noun: "2M cells max", "500k elements or fewer".
const CEILING_AFTER: &str = r"^\s*(?:max(?:imum)?|at most|tops|or (?:less|fewer)|at the most)\b";
const FLOOR_AFTER: &str = r"^\s*(?:min(?:imum)?|at least|or more)\b";
const COUNT_OWN: &str =
    r"(?:±|\+/-|\+-|\bwithin\b|\bplus or minus\b)\s*(\d+(?:\.\d+)?)\s*(?:%|percent\b)";
const COUNT_EXACTLY: &str = r"\b(?:exact(?:ly)?|precisely)\b";

/// A pattern of this module, compiled once.
macro_rules! rx {
    ($pattern:ident) => {{
        static R: OnceLock<Words> = OnceLock::new();
        R.get_or_init(|| Words::new($pattern))
    }};
}

// ------------------------------------------------------------------------------------------------
// Python's values

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

fn no_attribute(v: &Value) -> String {
    format!(
        "AttributeError: '{}' object has no attribute 'get'",
        type_name(v)
    )
}

/// `v.get(key)`: null for a key that is not there; Python's AttributeError for what is no mapping.
pub fn at(v: &Value, key: &str) -> Result<Value, String> {
    Ok(get(v, key)
        .ok_or_else(|| no_attribute(v))?
        .cloned()
        .unwrap_or_default())
}

/// `(v or {}).get(key)`.
pub fn at_or(v: &Value, key: &str) -> Result<Value, String> {
    if truthy(v) {
        at(v, key)
    } else {
        Ok(Value::Null)
    }
}

/// `str(v.get(key) or "")`.
pub fn text_at(v: &Value, key: &str) -> Result<String, String> {
    str_or_empty(&at(v, key)?)
}

/// `str(v.get(first) or v.get(second) or "")`.
pub fn either(v: &Value, first: &str, second: &str) -> Result<String, String> {
    let said = text_at(v, first)?;
    if said.is_empty() {
        text_at(v, second)
    } else {
        Ok(said)
    }
}

pub fn is_mapping(v: &Value) -> bool {
    get(v, "").is_some()
}

/// `raw or ()`, iterated.
pub fn items(raw: &Value) -> Result<Vec<Value>, String> {
    if truthy(raw) {
        iterate(raw)
    } else {
        Ok(Vec::new())
    }
}

/// The mappings among `raw or ()`.
pub fn mappings(raw: &Value) -> Result<Vec<Value>, String> {
    Ok(items(raw)?.into_iter().filter(is_mapping).collect())
}

/// `str(v)`.
pub fn py_str(v: &Value) -> Result<String, String> {
    if let Value::String(s) = v {
        return Ok(s.clone());
    }
    let list = str_or_empty(&json!([v]))?;
    Ok(list[1..list.len() - 1].to_owned())
}

/// `repr(s)` of a str.
fn repr(s: &str) -> Result<String, String> {
    py_str(&json!([s])).map(|list| list[1..list.len() - 1].to_owned())
}

/// `float(v)`, or Python's error.
pub fn number(v: &Value) -> Result<f64, String> {
    match (float(v), v) {
        (Some(f), _) => Ok(f),
        (None, Value::String(s)) => Err(format!(
            "ValueError: could not convert string to float: {}",
            repr(s)?
        )),
        (None, _) if type_name(v) == "int" => {
            Err("OverflowError: int too large to convert to float".into())
        }
        (None, _) => Err(format!(
            "TypeError: float() argument must be a string or a real number, not '{}'",
            type_name(v)
        )),
    }
}

/// `int(x)` of a float, or Python's error.
fn truncated(x: f64) -> Result<BigInt, String> {
    if x.is_nan() {
        return Err("ValueError: cannot convert float NaN to integer".into());
    }
    let digits = format!("{:.0}", x.trunc());
    let past = |_| "OverflowError: cannot convert float infinity to integer".into();
    digits.parse().map_err(past)
}

/// `int(v)`, or Python's error.
pub fn whole(v: &Value) -> Result<BigInt, String> {
    match (type_name(v), v) {
        ("float", _) => truncated(float(v).unwrap_or(f64::NAN)),
        ("int", _) => py_str(v)?
            .parse()
            .map_err(|_| "ValueError: not an int".into()),
        ("bool", _) => Ok(BigInt::from(u8::from(v == &Value::Bool(true)))),
        (_, Value::String(s)) => {
            // `int(" 1_000 ")`: digits of any script, single underscores between them
            let t = s.trim();
            let digits = t.strip_prefix(['+', '-']).unwrap_or(t);
            let digit = |c| ground_plane_rs::port::digit(c).map(|d| char::from(b'0' + d));
            let part = |p: &str| {
                p.chars()
                    .map(digit)
                    .collect::<Option<String>>()
                    .filter(|p| !p.is_empty())
            };
            let sign = if t.starts_with('-') { "-" } else { "" };
            let parts: Option<Vec<String>> = digits.split('_').map(part).collect();
            let n = parts.and_then(|p| format!("{sign}{}", p.concat()).parse().ok());
            n.ok_or(format!(
                "ValueError: invalid literal for int() with base 10: {}",
                repr(s)?
            ))
        }
        (kind, _) => Err(format!(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{kind}'"
        )),
    }
}

/// `float(n)`, or Python's error.
pub fn as_float(n: &BigInt) -> Result<f64, String> {
    let x: Option<f64> = n.to_string().parse().ok();
    let x = x.filter(|x| x.is_finite());
    x.ok_or_else(|| "OverflowError: int too large to convert to float".into())
}

/// `int(v or 0)`.
pub fn whole_or_0(v: &Value) -> Result<BigInt, String> {
    if truthy(v) {
        whole(v)
    } else {
        Ok(BigInt::ZERO)
    }
}

/// `float(v or 0)`.
fn number_or_0(v: &Value) -> Result<f64, String> {
    if truthy(v) { number(v) } else { Ok(0.0) }
}

/// An int as the bindings carry it.
pub fn int(n: &BigInt) -> Value {
    i64::try_from(n).map_or_else(|_| json!({ "$int": n.to_string() }), |n| json!(n))
}

/// `f"{n:,}"`.
pub fn commas(n: &BigInt) -> String {
    let all = n.to_string();
    let (sign, digits) = all
        .strip_prefix('-')
        .map_or(("", all.as_str()), |d| ("-", d));
    let first = (digits.len() + 2) % 3 + 1;
    let mut out = format!("{sign}{}", &digits[..first]);
    for at in (first..digits.len()).step_by(3) {
        out.push(',');
        out.push_str(&digits[at..at + 3]);
    }
    out
}

/// `f"{v:g}"` of a number.
pub fn general(v: &Value) -> Result<String, String> {
    match type_name(v) {
        "int" | "float" | "bool" => Ok(g(number(v)?, 6)),
        "str" => Err("ValueError: Unknown format code 'g' for object of type 'str'".into()),
        kind => Err(format!(
            "TypeError: unsupported format string passed to {kind}.__format__"
        )),
    }
}

/// `v[i]`, or Python's error.
pub fn index(v: &Value, i: usize) -> Result<Value, String> {
    let kind = type_name(v);
    match (kind, v) {
        ("list" | "tuple", _) => {
            let all = iterate(v)?;
            let out = || format!("IndexError: {kind} index out of range");
            all.get(i).cloned().ok_or_else(out)
        }
        (_, Value::String(s)) => {
            let c = s.chars().nth(i).map(|c| json!(c.to_string()));
            c.ok_or_else(|| "IndexError: string index out of range".into())
        }
        ("dict", _) => {
            // the int keys of a dict cross as pairs
            let pairs = v
                .get("$dict")
                .and_then(Value::as_array)
                .into_iter()
                .flatten();
            let held = pairs
                .filter_map(Value::as_array)
                .find(|p| p.first() == Some(&json!(i)));
            held.and_then(|p| p.get(1).cloned())
                .ok_or_else(|| format!("KeyError: {i}"))
        }
        _ => Err(format!("TypeError: '{kind}' object is not subscriptable")),
    }
}

/// `text[from:to]`, in characters.
fn part(text: &str, (from, to): (usize, usize)) -> String {
    text.chars().skip(from).take(to - from).collect()
}

/// `" ".join(text.split())`.
pub fn joined(text: &str) -> String {
    let words: Vec<&str> = text.split(space).filter(|w| !w.is_empty()).collect();
    words.join(" ")
}

/// `_norm`: single-spaced and casefolded.
fn norm(text: &str) -> String {
    casefold(&joined(text))
}

pub fn found(rx: &Words, text: &str) -> bool {
    rx.found(&fold(text))
}

fn is_int(v: &Value) -> bool {
    matches!(type_name(v), "int" | "bool")
}

// ------------------------------------------------------------------------------------------------
// what a message means

/// `_words`: the message's words, lower case, apostrophes out.
fn words(text: &str) -> String {
    let kept = casefold(text).replace(['’', '\''], "");
    let word = |c: char| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '+';
    let all: Vec<&str> = kept.split(|c| !word(c)).filter(|w| !w.is_empty()).collect();
    all.join(" ")
}

/// Port of `words_of`.
pub fn words_of(text: String) -> Result<String, String> {
    Ok(words(&text))
}

fn clauses(text: &str) -> Vec<String> {
    static R: OnceLock<Regex> = OnceLock::new();
    let breaks = R.get_or_init(|| compile(&translate(CLAUSE_BREAK, false)));
    let (mut out, mut from) = (Vec::new(), 0);
    for m in breaks.find_iter(text).filter_map(Result::ok) {
        out.push(words(&text[from..m.start()]));
        from = m.end();
    }
    out.push(words(&text[from..]));
    out.retain(|c| !c.is_empty());
    out
}

fn among(list: &str, word: &str) -> bool {
    list.split(' ').any(|w| w == word)
}

fn filler(word: &str) -> bool {
    among(FILLER, word)
}

/// `_trimmed`: the clause with fillers taken off its start, and its end when `ends`.
fn trimmed(clause: &str, ends: bool) -> String {
    let mut ws: Vec<&str> = clause
        .split(' ')
        .skip_while(|w| filler(w) || w.is_empty())
        .collect();
    while ends && ws.last().is_some_and(|w| filler(w)) {
        ws.pop();
    }
    ws.join(" ")
}

fn filler_only(clause: &str) -> bool {
    clause.split(' ').filter(|w| !w.is_empty()).all(filler)
}

fn go_clause(clause: &str) -> bool {
    let core: Vec<&str> = clause.split(' ').filter(|w| !filler(w)).collect();
    let forms = [
        clause.to_owned(),
        trimmed(clause, true),
        trimmed(clause, false),
        core.join(" "),
    ];
    !core.is_empty() && forms.iter().any(|f| rx!(GO_CLAUSES).found(f))
}

/// `_done_then_go`: says nothing more is wanted, then ends on a clear go.
fn done_then_go(text: &str) -> bool {
    if text.contains('?') {
        return false;
    }
    let all = clauses(text).into_iter().filter(|c| !filler_only(c));
    let all: Vec<[String; 2]> = all.map(|c| [trimmed(&c, true), c]).collect();
    let any = |rx: &Words, forms: &[String; 2]| forms.iter().any(|f| rx.found(f));
    let Some((last, head)) = all.split_last().filter(|(_, head)| !head.is_empty()) else {
        return false;
    };
    let nothing_more = |c: &[String; 2]| any(rx!(NOTHING_MORE), c);
    any(rx!(ACTION_GO), last)
        && head.iter().any(nothing_more)
        && head.iter().all(|c| nothing_more(c) || any(rx!(NO_WORD), c))
}

/// `never_go` of a text: a negation or a condition in the words, but for a no that only says nothing more is wanted.
fn holds_back(text: &str) -> bool {
    if done_then_go(text) {
        return false;
    }
    let mut left = words(text);
    for (from, to) in rx!(BENIGN_NO).spans(&left.clone()).into_iter().rev() {
        left.replace_range(from..to, " ");
    }
    rx!(NEVER_GO).found(&left)
}

/// `_plain_go`: every clause is a go clause or filler, and at least one is a go.
fn plain_go(text: &str) -> bool {
    if done_then_go(text) {
        return true;
    }
    let all = clauses(text);
    !all.is_empty()
        && !holds_back(text)
        && all.iter().any(|c| go_clause(c))
        && all.iter().all(|c| go_clause(c) || filler_only(c))
}

/// `_asked_go`: a go asked back ("ready to mesh?").
fn asked_go(text: &str) -> bool {
    let mut bare = words(text);
    for (from, to) in rx!(ASKED_LEAD).spans(&bare.clone()).into_iter().rev() {
        bare.replace_range(from..to, "");
    }
    text.contains('?') && !bare.trim_matches(' ').is_empty() && plain_go(bare.trim_matches(' '))
}

/// `_names_another_engine`: an engine other than `engine` is named; an unread text names none.
fn names_engine(text: &str, engine: &str) -> bool {
    engines_named_in(text.to_owned(), engine.to_owned()).is_ok_and(|all| !all.is_empty())
}

fn has_digit(words: &str) -> bool {
    words.contains(|c: char| c.is_ascii_digit())
}

/// Port of `reading`: what one message at the plan step means.
pub fn reading(
    text: String,
    carries: bool,
    asked: bool,
    consent: String,
    engine: String,
) -> Result<String, String> {
    let raw = text.as_str();
    let ws = words(raw);
    let required = rx!(REQUIREMENT).found(&ws);
    let question = raw.contains('?');
    let either_way = if asked { "note" } else { "ask" };
    let said = if carries && is_mesh_question(raw) {
        "question"
    } else if carries {
        if required && names_engine(raw, &engine) {
            "both"
        } else {
            "note"
        }
    } else if ws.is_empty() {
        if consent == "approve" && !question {
            "go"
        } else {
            either_way
        }
    } else if is_mesh_question(raw) {
        "question"
    } else if required {
        if is_asked(raw) && !has_digit(&ws) {
            "intake"
        } else if names_engine(raw, &engine) {
            "both"
        } else {
            "note"
        }
    } else if !question && (consent == "approve" || plain_go(raw)) {
        "go"
    } else if !question
        && rx!(HOLD).found(&ws)
        && !rx!(PLAN_WORDS).found(&ws)
        && !names_engine(raw, "")
    {
        "hold"
    } else if asked_go(raw) || consent == "approve" || consent == "ambiguous" {
        either_way
    } else if rx!(PLAN_WORDS).found(&ws) || question || names_engine(raw, "") {
        "intake"
    } else {
        "note"
    };
    Ok(said.to_owned())
}

/// `asks` of a text: the words are a question.
fn is_asked(raw: &str) -> bool {
    let ws = words(raw);
    if ws.is_empty() {
        return false;
    }
    let opens = |c: &str| {
        ["who ", "why ", "when ", "where "]
            .iter()
            .any(|w| c.starts_with(w))
    };
    rx!(Q_WORD).found(&ws)
        || rx!(Q_LEAD_IN).found(&ws)
        || clauses(raw).iter().any(|c| {
            let c = trimmed(c, false);
            rx!(Q_AUX).found(&c) || (opens(&c) && raw.contains('?'))
        })
}

/// Port of `asks`.
pub fn asks(text: String) -> Result<bool, String> {
    Ok(is_asked(&text))
}

fn about_mesh(ws: &str) -> bool {
    rx!(REQUIREMENT).found(ws) || rx!(MESH_ASK).found(ws)
}

fn is_mesh_question(text: &str) -> bool {
    let ws = words(text);
    !ws.is_empty()
        && !has_digit(&ws)
        && !rx!(NOT_OUR_NUMBERS).found(&ws)
        && about_mesh(&ws)
        && is_asked(text)
}

/// Port of `mesh_question`: a question about the mesh itself, with no number in it.
pub fn mesh_question(text: String) -> Result<bool, String> {
    Ok(is_mesh_question(&text))
}

/// Port of `about_the_mesh`: a mesh word, or a word about the mesh's count, time or settings.
pub fn about_the_mesh(text: String) -> Result<bool, String> {
    Ok(about_mesh(&words(&text)))
}

fn requires(text: &str) -> bool {
    rx!(REQUIREMENT).found(&words(text))
}

/// Port of `requirement_content`: words, a face, a picture or a file that ask something of the mesh.
pub fn requirement_content(text: String, carries: bool) -> Result<bool, String> {
    Ok(carries || requires(&text))
}

/// Port of `exact_go`: the Proceed button's text, as it is.
pub fn exact_go(text: String) -> Result<bool, String> {
    Ok(!text.contains('?') && words(&text) == "proceed")
}

/// Port of `plan_change`: a word about the plan itself.
pub fn plan_change(text: String) -> Result<bool, String> {
    Ok(rx!(PLAN_WORDS).found(&words(&text)) || names_engine(&text, ""))
}

/// Port of `never_go`.
pub fn never_go(text: String) -> Result<bool, String> {
    Ok(holds_back(&text))
}

/// Port of `answers_another_question`: "ok" right after a question of ours that is not whether to start.
pub fn answers_another_question(text: String, last_line: String) -> Result<bool, String> {
    let (ws, last) = (words(&text), last_line.trim_matches(space));
    Ok(!ws.is_empty()
        && filler_only(&ws)
        && last.ends_with('?')
        && last != ASK_LINE
        && last != ASKED_BEFORE)
}

/// Port of `goish`: whether the words plausibly ask to start.
pub fn goish(text: String, consent: String) -> Result<bool, String> {
    let ws = words(&text);
    let opens = ws.split(' ').next().is_some_and(filler);
    Ok(consent == "approve"
        || consent == "ambiguous"
        || !ws.is_empty()
            && (filler_only(&ws) || opens || asked_go(&text) || rx!(GO_WORD).found(&ws)))
}

/// Port of `context_statement`: a statement about the part - its material, loads, solver or the plan's own analysis.
pub fn context_statement(text: String, analysis: String) -> Result<bool, String> {
    let ws = words(&text);
    if ws.is_empty() || text.contains('?') || is_asked(&text) || names_engine(&text, "") {
        return Ok(false);
    }
    let plan = rx!(PLAN_WORDS).spans(&ws);
    if plan
        .iter()
        .any(|(from, to)| !among(ANALYSIS_WORDS, &ws[*from..*to]))
    {
        return Ok(false);
    }
    if plan.is_empty() {
        return Ok(rx!(CONTEXT).found(&ws));
    }
    let said = purpose_map_rs::port::analysis_of(text)?;
    Ok(!analysis.is_empty() && (said.is_empty() || said == analysis))
}

/// Port of `asked_last`: whether our last line in the conversation was the one go question.
pub fn asked_last(messages: Value) -> Result<bool, String> {
    for m in items(&messages)?.iter().rev().filter(|m| is_mapping(m)) {
        if at(m, "role")? == "assistant" {
            let said = text_at(m, "content")?;
            let said = said.trim_matches(space);
            return Ok(said == ASK_LINE || said == ASKED_BEFORE);
        }
    }
    Ok(false)
}

// ------------------------------------------------------------------------------------------------
// what was kept

fn asks_mesh(text: &str) -> bool {
    requires(text) || found(rx!(OF_THE_MESH), text)
}

/// Port of `asks_of_the_mesh`: whether words that set nothing still ask something of the mesh.
pub fn asks_of_the_mesh(text: String) -> Result<bool, String> {
    Ok(asks_mesh(&text))
}

/// Port of `geometry_edit`: the words ask for a change to the part itself.
pub fn geometry_edit(text: String) -> Result<bool, String> {
    Ok(found(rx!(GEOMETRY_EDIT), &text))
}

/// Port of `kept_reply`: the line for words the checklist took nothing from.
pub fn kept_reply(text: String) -> Result<String, String> {
    Ok(if found(rx!(GEOMETRY_EDIT), &text) {
        NOT_BY_MESHING
    } else if asks_mesh(&text) {
        NOT_READ_MESH
    } else {
        NOT_READ
    }
    .to_owned())
}

/// Port of `kept_line`: a requirement kept for the run, said with the size and the face plainly in the message.
pub fn kept_line(text: String, faces: Option<Value>) -> Result<String, String> {
    let mut bits: Vec<String> = Vec::new();
    for span in rx!(PLAIN_BITS).spans(&fold(&text)) {
        let bit = joined(&part(&text, span));
        if !bits.iter().any(|b| casefold(b) == casefold(&bit)) {
            bits.push(bit);
        }
    }
    let picked = mappings(&faces.unwrap_or_default())?;
    let what = if bits.is_empty() {
        "that".to_owned()
    } else {
        and(&bits)
    };
    let place = if picked.is_empty() {
        String::new()
    } else {
        format!(" on {}", faces_said(&picked)?)
    };
    Ok(format!(
        "I've kept {what}{place} for the mesh. {NO_CHECKLIST}"
    ))
}

/// `_and`: "a, b and c".
pub fn and(parts: &[String]) -> String {
    match parts {
        [] => String::new(),
        [one] => one.clone(),
        [head @ .., last] => format!("{} and {last}", head.join(", ")),
    }
}

// ------------------------------------------------------------------------------------------------
// an element or cell count typed at the plan step

/// `_spelled`: "half a million cells" -> "0.5 million cells".
fn spelled(text: &str) -> Result<String, String> {
    const NUMBERS: [(&str, &str); 17] = [
        ("a", "1"),
        ("one", "1"),
        ("two", "2"),
        ("three", "3"),
        ("four", "4"),
        ("five", "5"),
        ("six", "6"),
        ("seven", "7"),
        ("eight", "8"),
        ("nine", "9"),
        ("ten", "10"),
        ("half a", "0.5"),
        ("half of a", "0.5"),
        ("a half", "0.5"),
        ("a quarter of a", "0.25"),
        ("quarter of a", "0.25"),
        ("a quarter", "0.25"),
    ];
    let (mut out, mut from) = (String::new(), 0);
    for m in rx!(SPELLED).groups(&fold(text)) {
        let [Some(all), Some(n), Some(unit)] = m[..] else {
            continue;
        };
        let said = joined(&casefold(&part(text, n)));
        let known = NUMBERS.iter().find(|(k, _)| *k == said).map(|(_, n)| *n);
        let known = known.or((said == "three quarters of a").then_some("0.75"));
        let known =
            known.ok_or_else(|| repr(&said).map_or_else(|e| e, |s| format!("KeyError: {s}")))?;
        out += &format!("{}{known} {}", part(text, (from, all.0)), part(text, unit));
        from = all.1;
    }
    Ok(out + &text.chars().skip(from).collect::<String>())
}

/// One whole-mesh count the words state.
struct Count {
    what: &'static str,
    value: BigInt,
    typed: String,
    noun: &'static str,
}

impl Count {
    fn data(&self) -> Value {
        json!({ "what": self.what, "value": int(&self.value), "typed": self.typed, "noun": self.noun })
    }
}

/// `count_asks`: the whole-mesh element or cell counts the words state.
fn counts(text: &str, before: &Value) -> Result<Vec<Count>, String> {
    let mut named = Vec::new();
    for v in items(before)? {
        if matches!(type_name(&v), "int" | "float") && !py_str(&v)?.starts_with('-') {
            named.push(number(&v)?);
        }
    }
    named.retain(|n| *n >= 1000.0);
    let raw = spelled(&joined(&text.replace('’', "'")))?;
    let folded = fold(&raw);
    const BETWEEN: &str = r"\bbetween\b";
    if rx!(BETWEEN).found(&folded) {
        return Ok(Vec::new());
    }
    let mut out: Vec<Count> = Vec::new();
    for m in rx!(COUNT_AFTER)
        .groups(&folded)
        .into_iter()
        .chain(rx!(COUNT_BEFORE).groups(&folded))
    {
        let (Some(whole_match), Some(num), mult) = (m[0], m[4], m[5]) else {
            continue;
        };
        let ahead = &folded[..num.0];
        let end = mult.unwrap_or(num).1;
        if rx!(C_RANGE_BEFORE).found(ahead) || rx!(C_RANGE_AFTER).found(&folded[end..]) {
            return Ok(Vec::new());
        }
        if rx!(C_REPLACED).found(ahead) {
            continue;
        }
        let (num, mult) = (
            part(&raw, num),
            mult.map(|s| part(&raw, s)).unwrap_or_default(),
        );
        let times = match casefold(&mult).as_str() {
            "k" | "thousand" => 1e3,
            "m" | "mil" | "milion" | "million" | "millions" | "mio" => 1e6,
            "b" | "bn" | "billion" => 1e9,
            _ => 1.0,
        };
        let Some(short) = float(&json!(num.replace(',', ""))).map(|v| v * times) else {
            continue;
        };
        let meant = short < 1000.0;
        let value = if meant {
            let near = |n: f64| [1e3, 1e6].iter().any(|k| (short * k - n).abs() <= 1e-6 * n);
            named.iter().copied().find(|n| near(*n)).unwrap_or(0.0)
        } else {
            short
        };
        if value == 0.0 {
            continue;
        }
        let after = &folded[whole_match.1..];
        let what = match (m[1], m[2], m[3]) {
            (Some(_), ..) => "ceiling",
            (_, Some(_), _) => "floor",
            (.., Some(_)) => "target",
            _ if rx!(CEILING_AFTER).found(after) => "ceiling",
            _ if rx!(FLOOR_AFTER).found(after) => "floor",
            _ => "target",
        };
        let noun = m
            .get(6)
            .copied()
            .flatten()
            .map(|s| casefold(&part(&raw, s)))
            .unwrap_or_default();
        let value = truncated(value)?;
        if out.iter().any(|c| c.what == what && c.value == value) {
            continue;
        }
        let gap = if mult.chars().count() > 1 { " " } else { "" };
        let typed = if meant {
            commas(&value)
        } else {
            format!("{num}{gap}{mult}")
        };
        let noun = if noun.starts_with("cell") {
            "cells"
        } else {
            "elements"
        };
        out.push(Count {
            what,
            value,
            typed,
            noun,
        });
    }
    Ok(out)
}

/// Port of `count_asks`.
pub fn count_asks(text: String, before: Option<Value>) -> Result<Vec<Value>, String> {
    Ok(counts(&text, &before.unwrap_or_default())?
        .iter()
        .map(Count::data)
        .collect())
}

/// Port of `count_rows`: the checklist's rows for the counts one note states.
pub fn count_rows(note: Value, flow: bool, note_id: String) -> Result<Vec<Value>, String> {
    let text = text_at(&note, "text")?;
    let noun = if flow { "cells" } else { "elements" };
    let mut rows = Vec::new();
    for mut c in counts(&text, &at(&note, "counts_before")?)? {
        c.noun = noun;
        let bound = match c.what {
            "ceiling" => "at most",
            "floor" => "at least",
            _ => "about",
        };
        let mut row = json!({
            "count": c.data(), "quote": text, "words": joined(&text), "size": format!("{bound} {} {noun}", c.typed),
            "parts": [], "parts_text": "the whole mesh",
        });
        if !note_id.is_empty() {
            row["note"] = json!(note_id);
        }
        rows.push(row);
    }
    Ok(rows)
}

/// Port of `count_line`: the plain sentence for a count row.
pub fn count_line(row: Value, total: bool) -> Result<String, String> {
    let c = at(&row, "count")?;
    let noun = at_or(&c, "noun")?;
    let noun = if truthy(&noun) {
        py_str(&noun)?
    } else {
        "elements".to_owned()
    };
    let said = format!(
        "{} {noun}{}",
        py_str(&at_or(&c, "typed")?)?,
        if total { " in total" } else { "" }
    );
    Ok(match py_str(&at_or(&c, "what")?)?.as_str() {
        "ceiling" => format!("I'll keep it under {said}."),
        "floor" => format!("I'll make it at least {said}."),
        _ => format!("I'll aim for about {said}."),
    })
}

/// Port of `count_clash`: which one wins when this message's count meets a size the user typed, "" for no clash.
pub fn count_clash(view: Option<Value>, rows: Value) -> Result<String, String> {
    let view = view.unwrap_or_default();
    let mut counted = false;
    for r in iterate(&rows)? {
        counted |= truthy(&at(&r, "count")?);
    }
    let mut sized = false;
    for r in mappings(&at_or(&view, "rows")?)? {
        let by_number = text_at(&r, "size")?.starts_with(is_digit);
        sized |= !truthy(&at(&r, "count")?) && by_number;
    }
    Ok(if !counted || !sized {
        String::new()
    } else if truthy(&at_or(&view, "flow")?) {
        concat!(
            "If that can't hold with the sizes you typed, the count comes first and the result will say where the ",
            "sizes gave way."
        )
        .to_owned()
    } else {
        "If that can't hold with the sizes you typed, your sizes win and the result will say so."
            .to_owned()
    })
}

/// `count_words`: "about 0.7 million", "about 78,000".
fn count_said(n: &BigInt) -> Result<String, String> {
    if *n >= BigInt::from(100_000) {
        let m = as_float(n)? / 1_000_000.0;
        let digits = usize::from(m < 10.0);
        return Ok(format!("about {m:.digits$} million"));
    }
    let rough = g(as_float(n)?.max(1.0), 2).parse().unwrap_or(0.0);
    Ok(format!("about {}", commas(&truncated(rough)?)))
}

/// `count_words(v)`.
fn count_said_of(v: &Value) -> Result<String, String> {
    count_said(&whole_or_0(v)?)
}

/// Port of `count_words`.
pub fn count_words(n: Option<Value>) -> Result<String, String> {
    count_said_of(&n.unwrap_or_default())
}

/// Port of `minutes_words`: "8 minutes", "2.5 hours".
pub fn minutes_words(m: Option<Value>) -> Result<String, String> {
    let m = whole_or_0(&m.unwrap_or_default())?;
    let m = as_float(&m)?.max(1.0);
    Ok(if m < 90.0 {
        format!("{m} minute{}", if m == 1.0 { "" } else { "s" })
    } else {
        format!("{:.1} hours", m / 60.0)
    })
}

/// Port of `usual_minutes`.
pub fn usual_minutes(side: Value) -> Result<Value, String> {
    let usual = at(&side, "usual_minutes")?;
    let minutes = if truthy(&usual) {
        usual
    } else {
        at(&side, "minutes")?
    };
    whole_or_0(&minutes).map(|n| int(&n))
}

/// Port of `cost_mine`: the cost on the view when this message set something and it is worth saying.
pub fn cost_mine(view: Option<Value>, rows: Value) -> Result<Option<Value>, String> {
    let cost = at_or(&view.unwrap_or_default(), "cost")?;
    if !is_mapping(&cost) {
        return Ok(None);
    }
    let after = at(&cost, "after")?;
    let plan = at_or(&after, "plan")?;
    if is_mapping(&plan) && truthy(&at(&plan, "element_asked")?) {
        return Ok(Some(cost));
    }
    if !truthy(&rows) {
        return Ok(None);
    }
    let mut counted = false;
    for r in iterate(&rows)? {
        if truthy(&at(&r, "count")?) {
            counted = true;
            break;
        }
    }
    if counted && whole_or_0(&at_or(&after, "elements")?)? > BigInt::ZERO {
        return Ok(Some(cost));
    }
    // plan_cost.worth_saying: the count moves by more than a quarter, or a bigger machine
    let was = whole_or_0(&at_or(&at(&cost, "before")?, "elements")?)?;
    let now = whole_or_0(&at_or(&after, "elements")?)?;
    if was <= BigInt::ZERO || now <= BigInt::ZERO {
        return Ok(None);
    }
    let quarter = 0.25 * as_float(&was)?;
    // a move past a float's range is past any quarter
    let moved = as_float(&(&now - &was)).map_or(true, |m| m.abs() > quarter);
    let worth = moved || truthy(&at(&cost, "bigger_machine")?);
    Ok(worth.then_some(cost))
}

/// `count_reached`: whether a plan of `planned` elements meets the count asked, by the one rule of every route.
fn reached(t: &Value, planned: f64) -> Result<bool, String> {
    let asked = number_or_0(&at(t, "asked")?)?;
    if asked <= 0.0 {
        return Ok(true);
    }
    let mode = at(t, "mode")?;
    if mode == "range" {
        return Ok(
            number_or_0(&at(t, "low")?)? <= planned && planned <= number_or_0(&at(t, "high")?)?
        );
    }
    let quote = text_at(t, "quote")?;
    let folded = fold(&quote);
    Ok(match str_or_empty(&mode)?.as_str() {
        "at_most" => planned <= asked,
        "at_least" => planned >= asked,
        _ => {
            let own = rx!(COUNT_OWN)
                .groups(&folded)
                .into_iter()
                .next()
                .and_then(|m| m[1]);
            let band = match own.and_then(|s| float(&json!(part(&quote, s)))) {
                Some(percent) => percent / 100.0,
                None if rx!(COUNT_EXACTLY).found(&folded) => 0.02,
                None => 0.15,
            };
            (planned - asked).abs() <= band * asked * (1.0 + 1e-9)
        }
    })
}

/// Port of `count_reached`.
pub fn count_reached(t: Value, planned: i64) -> Result<bool, String> {
    reached(&t, planned as f64)
}

/// `_why_not`: why the plan cannot reach the count, in one plain clause.
fn why_not(t: &Value) -> Result<String, String> {
    if truthy(&at(t, "lowest")?) {
        return Ok("that is the fewest this part can have with every element still valid".into());
    }
    if truthy(&at(t, "machine")?) {
        return Ok("that is the most the largest machine holds".into());
    }
    if !truthy(&at(t, "sizes_first")?) {
        return Ok("that is as close as the plan gets".into());
    }
    let (band, said) = (at(t, "sizes_mm")?, text_at(t, "sizes_words")?);
    let held = if !said.is_empty() {
        said
    } else if !truthy(&band) {
        "the sizes".to_owned()
    } else {
        let kind = type_name(&band);
        if matches!(kind, "int" | "float" | "bool") {
            return Err(format!("TypeError: object of type '{kind}' has no len()"));
        }
        let two = iterate(&band)?.len() == 2;
        let low = index(&band, 0)?;
        if two && !same_size(&low, &index(&band, 1)?) {
            format!(
                "every element between {} and {} mm",
                general(&low)?,
                general(&index(&band, 1)?)?
            )
        } else {
            format!("elements at {} mm", general(&low)?)
        }
    };
    Ok(if truthy(&at(t, "from_settings")?) {
        format!(
            "your saved meshing settings keep {held}, and a size comes before a count. Clear that size in "
        ) + "your settings, or type a size here, to change it"
    } else {
        format!("you asked for {held}, and your sizes come before the count")
    })
}

/// `a == b` of two sizes: numbers by value, an int exactly.
fn same_size(a: &Value, b: &Value) -> bool {
    match (type_name(a), type_name(b)) {
        ("int" | "float" | "bool", "int" | "float" | "bool") => {
            float(a) == float(b) && whole(a).ok() == whole(b).ok()
        }
        _ => a == b,
    }
}

/// `target_cost_line`: the plan's own estimate against the count asked.
fn target_line(after: &Value, asked_typed: &str, bigger: bool) -> Result<String, String> {
    let t = at(after, "target")?;
    let t = if truthy(&t) { t } else { json!({}) };
    let n = whole_or_0(&at(after, "elements")?)?;
    let now = count_said(&n)?;
    if reached(&t, as_float(&n)?)? {
        return Ok(format!("The plan comes to {now} elements."));
    }
    let asked = if asked_typed.is_empty() {
        count_said_of(&at(&t, "asked")?)?.replacen("about ", "", 1)
    } else {
        asked_typed.to_owned()
    };
    let bound = match py_str(&at(&t, "mode")?)?.as_str() {
        "at_most" => "under ",
        "at_least" => "at least ",
        _ => "",
    };
    let line = format!(
        "The plan comes to {now} elements, not the {bound}{asked} you asked for: {}",
        why_not(&t)?
    );
    Ok(line
        + if bigger {
            ", and it needs a bigger machine."
        } else {
            "."
        })
}

/// Port of `target_cost_line`.
pub fn target_cost_line(after: Value, asked_typed: String, bigger: bool) -> Result<String, String> {
    target_line(&after, &asked_typed, bigger)
}

/// `_count_cost_line`.
fn count_cost(cost: &Value, asked_typed: &str) -> Result<String, String> {
    let or_empty = |v: Value| if truthy(&v) { v } else { json!({}) };
    let (b, a) = (or_empty(at(cost, "before")?), or_empty(at(cost, "after")?));
    let (had, has) = (at(&b, "elements")?, at(&a, "elements")?);
    let (was, now) = (count_said_of(&had)?, count_said_of(&has)?);
    let target = at(&a, "target")?;
    if is_mapping(&target) && truthy(&at(&target, "asked")?) {
        return target_line(&a, asked_typed, truthy(&at(cost, "bigger_machine")?));
    }
    if !truthy(&has) {
        return Ok(String::new());
    }
    if !truthy(&had) {
        return Ok(format!("The plan comes to {now} elements."));
    }
    let mut line = if truthy(&at(cost, "floor")?) {
        format!("That takes it from {was} to at least {now} elements")
    } else if was != now {
        format!("That takes it from {was} to {now} elements")
    } else {
        format!("That keeps it at {now} elements")
    };
    if truthy(&at(cost, "bigger_machine")?) {
        line += if was != now {
            ", and it needs a bigger machine"
        } else {
            ", but it needs a bigger machine"
        };
    }
    Ok(line + ".")
}

/// Port of `cost_line`: what a typed requirement costs, in plain words.
pub fn cost_line(cost: Value, asked_typed: String) -> Result<String, String> {
    let plan = at_or(&at(&cost, "after")?, "plan")?;
    let facts = if is_mapping(&plan) {
        plan_facts(&plan)?
    } else {
        String::new()
    };
    let mut out = vec![count_cost(&cost, &asked_typed)?, facts];
    out.retain(|x| !x.is_empty());
    Ok(out.join(" "))
}

/// `f"{float(v):.3g} mm"`.
fn mm(v: &Value) -> Result<String, String> {
    Ok(format!("{} mm", g(number(v)?, 3)))
}

/// `plan_facts_line`: the plan as it would be handed to the mesher, and what was asked that it does not hold.
fn plan_facts(f: &Value) -> Result<String, String> {
    let (mut out, mut bits) = (Vec::new(), Vec::new());
    let element = text_at(f, "element")?;
    if !element.is_empty() {
        bits.push(element.clone());
    }
    let (base, finest, edges) = (at(f, "base_mm")?, at(f, "finest_mm")?, at(f, "edges_mm")?);
    if truthy(&base) {
        bits.push(format!("about {} in the body of the part", mm(&base)?));
    }
    if truthy(&finest) {
        let place = text_at(f, "finest_where")?;
        let place = if place.is_empty() {
            "finest places".to_owned()
        } else {
            place
        };
        bits.push(format!("down to {} at the {place}", mm(&finest)?));
    }
    if truthy(&edges) {
        let one = |i: usize| index(&edges, i);
        let (high, low) = (number(&one(1)?)?, number(&one(0)?)?);
        let low_said = mm(&one(0)?)?;
        bits.push(if (high - low).abs() < 0.05 * low {
            format!("{low_said} at the edges")
        } else {
            format!("{low_said} to {} at the edges", mm(&one(1)?)?)
        });
    }
    if !bits.is_empty() {
        out.push(format!("That is {}.", and(&bits)));
    }
    let thin = text_at(f, "thin_walls")?;
    if !thin.is_empty() {
        out.push(capital(&thin));
    }
    let asked = text_at(f, "element_asked")?;
    if !asked.is_empty() {
        let has = if element.is_empty() {
            "another kind".to_owned()
        } else {
            element
        };
        let first = format!("You asked for {asked} elements; the plan has {has}, ");
        out.push(first + "so that is not applied.");
    }
    Ok(out.join(" "))
}

/// Port of `plan_facts_line`.
pub fn plan_facts_line(f: Value) -> Result<String, String> {
    plan_facts(&f)
}

// ------------------------------------------------------------------------------------------------
// the rows in words

/// `face_words` of the faces that are mappings.
fn faces_said(faces: &[Value]) -> Result<String, String> {
    let [one] = faces else {
        let n = faces.len();
        return Ok(if n > 0 {
            format!("the {n} faces you picked")
        } else {
            "the face you picked".into()
        });
    };
    let label = either(one, "label", "id")?;
    let label = if label.is_empty() {
        "the face you picked"
    } else {
        &label
    };
    let (name, what) = label.split_once(" · ").unwrap_or((label, ""));
    Ok(if what.is_empty() {
        name.to_owned()
    } else {
        format!("{name} ({what})")
    })
}

/// Port of `face_words`: "Face 32 (round Ø6 mm)" for one face, "the 4 faces you picked" for several.
pub fn face_words(faces: Value) -> Result<String, String> {
    faces_said(&mappings(&faces)?)
}

/// A row's own words, or "".
fn row_words(row: &Value) -> Result<String, String> {
    Ok(either(row, "words", "quote")?
        .trim_matches(space)
        .to_owned())
}

/// `_what`: what a row sets.
pub fn what_of(row: &Value) -> Result<String, String> {
    let size = text_at(row, "size")?;
    if truthy(&at(row, "count")?) {
        return Ok(capital(&size));
    }
    Ok(match size.as_str() {
        "finer" => "Finer mesh".into(),
        "coarser" => "Coarser mesh".into(),
        s if s.starts_with(is_digit) => format!("{s} elements"),
        _ => match row_words(row)? {
            ws if ws.is_empty() => "Your request".into(),
            ws => format!("“{ws}”"),
        },
    })
}

/// Port of `row_what`: what a row sets, in words.
pub fn row_what(row: Value) -> Result<String, String> {
    Ok(what_of(&row)?.trim_matches(['“', '”']).to_owned())
}

/// `_done_what`: what a row sets, said in the first person.
fn done_what(row: &Value) -> Result<String, String> {
    Ok(match text_at(row, "size")?.as_str() {
        "finer" => "set a finer mesh".into(),
        "coarser" => "set a coarser mesh".into(),
        s if s.starts_with(is_digit) => format!("set {s} elements"),
        _ => match row_words(row)? {
            ws if ws.is_empty() => "noted your request".into(),
            ws => format!("noted “{ws}”"),
        },
    })
}

fn is_whole(place: &str) -> bool {
    place.starts_with("the whole") || place.starts_with("the rest")
}

/// `_row_line`: one row in words, and whether its place was the reader's guess.
fn row_line(row: &Value) -> Result<(String, bool), String> {
    let (done, faces) = (done_what(row)?, at(row, "faces")?);
    if truthy(&faces) {
        return Ok((
            format!("{done} on {}", faces_said(&mappings(&faces)?)?),
            false,
        ));
    }
    if truthy(&at(row, "edges")?) {
        return Ok((format!("{done} at {EDGES_WHERE}"), false));
    }
    let place = text_at(row, "parts_text")?;
    let place = place.trim_matches(space);
    Ok(if place.is_empty() {
        (done, false)
    } else if is_whole(place) {
        (format!("{done} on {place}"), false)
    } else {
        (format!("{done} at {place}"), !truthy(&at(row, "picked")?))
    })
}

/// Port of `row_place`: where a row applies, in words, and how the place was found.
pub fn row_place(row: Value) -> Result<Value, String> {
    let faces = at(&row, "faces")?;
    let place = text_at(&row, "parts_text")?;
    let place = place.trim_matches(space);
    let (place, how) = if truthy(&faces) {
        (faces_said(&mappings(&faces)?)?, "picked")
    } else if truthy(&at(&row, "edges")?) {
        (EDGES_WHERE.to_owned(), "named")
    } else if place.is_empty() {
        ("the whole model".to_owned(), "whole")
    } else if is_whole(place) {
        (place.to_owned(), "whole")
    } else {
        (
            place.to_owned(),
            if truthy(&at(&row, "picked")?) {
                "picked"
            } else {
                "guessed"
            },
        )
    };
    Ok(json!({ "$tuple": [place, how] }))
}

/// `over_count`: beside a typed count, a whole part asked finer or coarser is the count's to size.
pub fn split_by_count(rows: Vec<Value>) -> Result<(Vec<Value>, Vec<Value>), String> {
    let mut counted = false;
    for r in &rows {
        counted = counted || truthy(&at(r, "count")?);
    }
    let (mut said, mut by_count) = (Vec::new(), Vec::new());
    for r in rows {
        let held = |key: &str| at(&r, key).map(|v| truthy(&v));
        let place = text_at(&r, "parts_text")?;
        let relative = counted
            && !held("count")?
            && !held("edges")?
            && !held("faces")?
            && matches!(text_at(&r, "size")?.as_str(), "finer" | "coarser")
            && (place.is_empty() || place.starts_with("the whole"));
        if relative {
            by_count.push(r)
        } else {
            said.push(r)
        }
    }
    Ok((said, by_count))
}

/// Port of `over_count`.
pub fn over_count(rows: Value) -> Result<Value, String> {
    let (said, by_count) = split_by_count(iterate(&rows)?)?;
    Ok(json!({ "$tuple": [said, by_count] }))
}

/// `_lines_mine`: the reading's own lines that quote these words, but not one about words an ask already says.
fn quoting(lines: &Value, said: &str, asks: &Value) -> Result<Vec<String>, String> {
    static R: OnceLock<Regex> = OnceLock::new();
    let quoted = R.get_or_init(|| compile("[\"“]([^\"”]+)[\"”]"));
    let mut told = Vec::new();
    for a in mappings(asks)? {
        told.push(norm(&text_at(&a, "quote")?));
    }
    told.retain(|t| !t.is_empty());
    let mut out = Vec::new();
    for line in items(lines)? {
        let line = py_str(&line)?;
        let quotes: Vec<String> = quoted
            .captures_iter(&line)
            .filter_map(Result::ok)
            .filter_map(|c| c.get(1).map(|q| norm(q.as_str().trim_end_matches('…'))))
            .filter(|q| !q.is_empty())
            .collect();
        let again = quotes.iter().any(|q| {
            told.iter()
                .any(|t| t.contains(q.as_str()) || q.contains(t.as_str()))
        });
        if !again && quotes.iter().any(|q| said.contains(q.as_str())) {
            let own = line.strip_prefix("From your notes: ").unwrap_or(&line);
            out.push(own.trim_matches(space).to_owned());
        }
    }
    Ok(out)
}

/// Port of `lines_mine`: the flow reader's own lines for these words that no ask of the reading says already.
pub fn lines_mine(view: Option<Value>, text: String) -> Result<Vec<String>, String> {
    let view = view.unwrap_or_default();
    let mut out = quoting(
        &at_or(&view, "lines")?,
        &norm(&text),
        &at_or(&view, "asks")?,
    )?;
    out.truncate(MAX_SAID);
    Ok(out.iter().map(|x| capital(x)).collect())
}

fn many(noun: &str) -> String {
    let noun = if noun.is_empty() { "place" } else { noun };
    let hissing = ["ch", "sh", "s", "x"].iter().any(|end| noun.ends_with(end));
    format!("{noun}{}", if hissing { "es" } else { "s" })
}

/// Port of `plural`: "hole" -> "holes", "notch" -> "notches".
pub fn plural(noun: String) -> Result<String, String> {
    Ok(many(&noun))
}

/// `which_one_line`: a phrase that names one place where the part has several, "" for any other.
pub fn which_one(u: &Value) -> Result<String, String> {
    let n = at(u, "which_one")?;
    if type_name(&n) != "int" || whole(&n)? < BigInt::from(2) {
        return Ok(String::new());
    }
    let first = format!(
        "There are {} {} on this part ",
        py_str(&n)?,
        many(&text_at(u, "noun")?)
    );
    Ok(first
        + "and I can't tell which one you mean, so I haven't set it "
        + "anywhere yet. Click it on the model and send that again.")
}

/// Port of `which_one_line`.
pub fn which_one_line(u: Value) -> Result<String, String> {
    which_one(&u)
}

/// `none_line`: a phrase that names a kind of place this part has none of, "" for any other.
pub fn none_of(u: &Value) -> Result<String, String> {
    let (noun, has) = (text_at(u, "none_of")?, text_at(u, "found")?);
    let (noun, has) = (noun.trim_matches(space), has.trim_matches(space));
    if noun.is_empty() {
        return Ok(String::new());
    }
    let has = if has.is_empty() {
        String::new()
    } else {
        format!(" (it has {has})")
    };
    Ok(
        format!("I couldn't find any {} on this part{has}", many(noun))
            + ", so I haven't set that anywhere. Click the face you mean and send that again.",
    )
}

/// Port of `none_line`.
pub fn none_line(u: Value) -> Result<String, String> {
    none_of(&u)
}

/// `_row_is_mine`: by the note the reading stamped on the row, else by its quote.
fn is_mine(row: &Value, note_id: &str, said: &str) -> Result<bool, String> {
    let note = at(row, "note")?;
    if !note_id.is_empty() && truthy(&note) {
        return Ok(py_str(&note)? == note_id);
    }
    let quote = norm(text_at(row, "quote")?.trim_end_matches('…'));
    Ok(!quote.is_empty() && said.contains(&quote))
}

/// `mine`: this message's rows, and its phrases no place was found for.
pub fn rows_of(
    note: &Value,
    view: &Value,
    note_id: &str,
) -> Result<(Vec<Value>, Vec<Value>), String> {
    let said = norm(&note_said(note.clone())?);
    let of = |key: &str| -> Result<Vec<Value>, String> {
        let mut out = Vec::new();
        for r in mappings(&at_or(view, key)?)? {
            if is_mine(&r, note_id, &said)? {
                out.push(r);
            }
        }
        Ok(out)
    };
    Ok((of("rows")?, of("unsure")?))
}

/// Port of `mine`.
pub fn mine(note: Value, view: Option<Value>, note_id: String) -> Result<Value, String> {
    let (rows, unsure) = rows_of(&note, &view.unwrap_or_default(), &note_id)?;
    Ok(json!({ "$tuple": [rows, unsure] }))
}

/// Port of `none_found`: this message names a kind of place the part has none of.
pub fn none_found(note: Value, view: Option<Value>, note_id: String) -> Result<bool, String> {
    let Some(view) = view.filter(|v| !v.is_null()) else {
        return Ok(false);
    };
    for u in rows_of(&note, &view, &note_id)?.1 {
        if !none_of(&u)?.is_empty() {
            return Ok(true);
        }
    }
    Ok(false)
}

// ------------------------------------------------------------------------------------------------
// a click sent alone

fn only_points(text: &str) -> bool {
    let ws = words(text);
    let all: Vec<&str> = ws.split(' ').filter(|w| !w.is_empty()).collect();
    all.len() <= 8 && !rx!(REQUIREMENT).found(&ws) && all.iter().all(|w| among(POINTING, w))
}

/// Port of `points_only`: the words, if any, only point at what was clicked.
pub fn points_only(text: String) -> Result<bool, String> {
    Ok(only_points(&text))
}

/// Port of `waiting_ask`: the one-place ask this message leaves waiting for a click.
pub fn waiting_ask(
    note: Value,
    view: Option<Value>,
    note_id: String,
) -> Result<Option<Value>, String> {
    let Some(view) = view.filter(|v| !v.is_null()) else {
        return Ok(None);
    };
    let mut asks = Vec::new();
    for u in rows_of(&note, &view, &note_id)?.1 {
        if !which_one(&u)?.is_empty() || !none_of(&u)?.is_empty() {
            asks.push(u);
        }
    }
    let [u] = asks.as_slice() else {
        return Ok(None);
    };
    let ws = joined(&either(u, "quote", "words")?);
    let n = at(u, "which_one")?;
    let n = if is_int(&n) {
        int(&whole(&n)?)
    } else {
        json!(0)
    };
    let ask =
        json!({ "words": ws, "noun": either(u, "noun", "none_of")?, "n": n, "turns_left": 1 });
    Ok((!ws.is_empty()).then_some(ask))
}

/// Port of `after_turn`: the earlier words this message's click answers, and the ask still waiting after it.
pub fn after_turn(waiting: Option<Value>, text: String, faces: bool) -> Result<Value, String> {
    let done = |words: &str, left: Value| Ok(json!({ "$tuple": [words, left] }));
    let waiting = waiting.unwrap_or_default();
    if !is_mapping(&waiting) || text_at(&waiting, "words")?.chars().all(space) {
        return done("", Value::Null);
    }
    if faces {
        let answered = if only_points(&text) {
            py_str(&at(&waiting, "words")?)?
        } else {
            String::new()
        };
        return done(&answered, Value::Null);
    }
    if requires(&text) && !is_mesh_question(&text) {
        return done("", Value::Null);
    }
    let left = at(&waiting, "turns_left")?;
    let left = if type_name(&left) == "int" {
        whole(&left)?
    } else {
        BigInt::ZERO
    };
    if left <= BigInt::ZERO {
        return done("", Value::Null);
    }
    let mut kept = dict(&waiting)
        .cloned()
        .ok_or("NotImplementedError: an ask with keys other than str")?;
    kept.insert("turns_left".to_owned(), int(&(left - 1)));
    done("", Value::Object(kept))
}

// ------------------------------------------------------------------------------------------------
// the reply

pub fn pictures(note: &Value) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    for a in mappings(&at(note, "attachments")?)? {
        if text_at(&a, "kind")? == "image" || text_at(&a, "mime")?.starts_with("image/") {
            out.push(a);
        }
    }
    Ok(out)
}

/// Port of `pictures_of`.
pub fn pictures_of(note: Value) -> Result<Vec<Value>, String> {
    pictures(&note)
}

/// part_matches' `covered`: an ask the card's own rows already say.
fn covered(ask: &Value, rows: &Value) -> Result<bool, String> {
    // part_words.quoted_in, every dash one dash
    let plain = |v: &Value| -> Result<String, String> {
        let dashes = |c: char| matches!(c, '\u{2010}'..='\u{2015}' | '\u{2212}');
        Ok(norm(&text_at(v, "quote")?.replace(dashes, "-")))
    };
    let field = text_at(ask, "field")?;
    for r in &mappings(rows)? {
        if truthy(&at(r, "count")?) {
            if field.starts_with("cells:") {
                return Ok(true);
            }
        } else if field.is_empty() || field.starts_with("global") || field.starts_with("local") {
            let (a, b) = (plain(ask)?, plain(r)?);
            if !a.is_empty() && !b.is_empty() && (a.contains(&b) || b.contains(&a)) {
                return Ok(true);
            }
        }
    }
    Ok(false)
}

/// `asks_mine`: this message's asks as the notes' reader holds them, without what its own rows already say.
pub fn own_asks(
    note: &Value,
    view: &Value,
    note_id: &str,
    rows: &Value,
) -> Result<Vec<Value>, String> {
    let said = norm(&note_said(note.clone())?);
    let mut out = Vec::new();
    for a in mappings(&at_or(view, "asks")?)? {
        let stamped = at(&a, "note")?;
        let mine = if !note_id.is_empty() && truthy(&stamped) {
            py_str(&stamped)? == note_id
        } else {
            let quote = norm(&text_at(&a, "quote")?);
            !quote.is_empty() && said.contains(&quote)
        };
        if mine && !covered(&a, rows)? {
            out.push(a);
        }
    }
    Ok(out)
}

/// Port of `asks_mine`.
pub fn asks_mine(
    note: Value,
    view: Option<Value>,
    note_id: String,
    rows: Option<Value>,
) -> Result<Vec<Value>, String> {
    own_asks(
        &note,
        &view.unwrap_or_default(),
        &note_id,
        &rows.unwrap_or_default(),
    )
}

/// `ask_said`: one ask that cannot be applied, with why and what is built instead.
fn not_set(a: &Value) -> Result<String, String> {
    let (how, why) = (text_at(a, "how")?, text_at(a, "why")?);
    let what = joined(&text_at(a, "what")?);
    Ok(match how.as_str() {
        "dropped" => format!(
            "I can't use part of that: {}.",
            if why.is_empty() { what } else { why }
        ),
        "not_here" => format!("“{what}” isn't used on this mesh: {why}."),
        _ => format!("I can't set “{what}”: {why}."),
    })
}

/// Port of `ask_said`.
pub fn ask_said(a: Value) -> Result<String, String> {
    not_set(&a)
}

/// `fixed_reply`: the reply no model writes, "" when there are facts to answer from.
fn fixed(note: &Value, view: Option<&Value>) -> Result<&'static str, String> {
    let Some(view) = view else {
        return Ok("");
    };
    if norm(&note_said(note.clone())?).is_empty() {
        return Ok("");
    }
    if truthy(&at(view, "failed")?) {
        return Ok(READ_FAILED);
    }
    Ok(match at(view, "status")?.as_str() {
        Some("reading") => STILL_READING,
        Some("waiting" | "ready") => READ_BEFORE_RUN,
        _ => "",
    })
}

/// Port of `fixed_reply`.
pub fn fixed_reply(note: Value, view: Option<Value>) -> Result<String, String> {
    fixed(&note, view.filter(|v| !v.is_null()).as_ref()).map(str::to_owned)
}

/// Whether a flow mesh's run reads this requirement itself, no checklist showing it before.
fn read_by_the_run(view: &Value, faces: &[Value], text: &str) -> Result<bool, String> {
    let run_reads = truthy(&at(view, "flow")?) || truthy(&at(view, "notes_only")?);
    Ok(run_reads && (!faces.is_empty() || requires(text)))
}

/// Port of `reply_for`: what was understood, said back from the checklist's rows for this message.
pub fn reply_for(note: Value, view: Option<Value>, note_id: String) -> Result<String, String> {
    let text = note_said(note.clone())?;
    let said = norm(&text);
    let faces = mappings(&at(&note, "faces")?)?;
    let pictured = !pictures(&note)?.is_empty();
    if said.is_empty() {
        return Ok(if faces.is_empty() {
            PICTURE_ONLY.to_owned()
        } else {
            format!(
                "Got {}. What do you want there? For example \"1 mm here\".",
                faces_said(&faces)?
            )
        });
    }
    let Some(view) = view.filter(|v| !v.is_null()) else {
        let kept = kept_line(text, Some(json!(faces)))?;
        return Ok(if pictured {
            format!("{kept} {PICTURE_NOTE}")
        } else {
            kept
        });
    };
    let known = fixed(&note, Some(&view))?;
    if !known.is_empty() {
        return Ok(known.to_owned());
    }
    let (rows, unsure) = rows_of(&note, &view, &note_id)?;
    let asks = own_asks(&note, &view, &note_id, &json!(rows))?;
    let (rows, by_count) = split_by_count(rows)?;
    let (mut counted, mut sized) = (Vec::new(), Vec::new());
    for r in rows {
        if truthy(&at(&r, "count")?) {
            counted.push(r)
        } else {
            sized.push(r)
        }
    }
    let (mut out, mut done, mut guessed) = (Vec::new(), Vec::new(), false);
    for r in sized.iter().take(MAX_SAID) {
        let (line, guess) = row_line(r)?;
        done.push(line);
        guessed |= guess;
    }
    let (mut set, mut unset) = (Vec::new(), Vec::new());
    for a in &asks {
        if at(a, "how")? == "set" {
            set.push(a)
        } else {
            unset.push(a)
        }
    }
    for a in set {
        let what = get(a, "what").flatten().ok_or("KeyError: 'what'")?;
        done.push(format!("set {}", joined(&py_str(what)?)));
    }
    if !done.is_empty() {
        out.push(format!("I've {}.", and(&done)));
    }
    if sized.len() > MAX_SAID {
        out.push(format!(
            "There are {} more in the list.",
            sized.len() - MAX_SAID
        ));
    }
    if guessed {
        out.push(CLICK_IF_ELSEWHERE.to_owned());
    }
    for r in counted.iter().take(MAX_SAID) {
        out.push(count_line(r.clone(), !done.is_empty())?);
    }
    for a in unset {
        out.push(not_set(a)?);
    }
    if !by_count.is_empty() && !counted.is_empty() {
        out.push(COUNT_SETS_HOW_FINE.to_owned());
    }
    let clash = count_clash(Some(view.clone()), json!(counted))?;
    if !clash.is_empty() {
        out.push(clash);
    }
    for u in unsure.iter().take(MAX_SAID) {
        let (which, none) = (which_one(u)?, none_of(u)?);
        out.push(if !which.is_empty() {
            which
        } else if !none.is_empty() {
            none
        } else {
            let what = row_words(u)?;
            format!("I couldn't tell where “{what}” is. Click it on the model and send it again.")
        });
    }
    let mut flow = quoting(&at(&view, "lines")?, &said, &at(&view, "asks")?)?;
    flow.truncate(MAX_SAID);
    if !flow.is_empty() {
        out.extend(flow.iter().map(|x| capital(x)));
        if asks.is_empty() {
            out.push(CONFIRM_ON_RESULT.to_owned());
        }
    }
    if out.is_empty() {
        out.push(if read_by_the_run(&view, &faces, &text)? {
            kept_line(text, Some(json!(faces)))?
        } else {
            kept_reply(text)?
        });
    }
    if pictured {
        out.push(PICTURE_NOTE.to_owned());
    }
    Ok(out.join(" "))
}

/// Port of `took_nothing`: the checklist, read and done, took nothing from these words.
pub fn took_nothing(note: Value, view: Option<Value>, note_id: String) -> Result<bool, String> {
    let text = note_said(note.clone())?;
    let Some(view) = view.filter(|v| !v.is_null() && !norm(&text).is_empty()) else {
        return Ok(false);
    };
    if !fixed(&note, Some(&view))?.is_empty() {
        return Ok(false);
    }
    let (rows, unsure) = rows_of(&note, &view, &note_id)?;
    if !rows.is_empty()
        || !unsure.is_empty()
        || !quoting(&at(&view, "lines")?, &norm(&text), &Value::Null)?.is_empty()
        || !own_asks(&note, &view, &note_id, &Value::Null)?.is_empty()
    {
        return Ok(false);
    }
    let faces = mappings(&at(&note, "faces")?)?;
    Ok(!read_by_the_run(&view, &faces, &text)?)
}

/// Port of `plain_face_rows_promised`: the row of a message whose words hold one plain size for the faces picked.
pub fn plain_face_rows_promised(note: Value) -> Result<Option<Vec<Value>>, String> {
    const NUMBER: &str = r"\d+(?:[.,]\d+)?";
    let faces = mappings(&at(&note, "faces")?)?;
    let text = text_at(&note, "text")?;
    let folded = fold(&text);
    let sizes = rx!(PLAIN_MM).groups(&folded);
    let ([size], 1) = (sizes.as_slice(), rx!(NUMBER).spans(&folded).len()) else {
        return Ok(None);
    };
    let (Some((from, to)), Some(number)) = (size[0], size[1]) else {
        return Ok(None);
    };
    if rx!(MORE_THAN_A_SIZE).found(&format!("{} {}", &folded[..from], &folded[to..])) {
        return Ok(None);
    }
    let mut picked = Vec::new();
    for f in &faces {
        picked.push(json!({ "id": text_at(f, "id")?, "label": either(f, "label", "id")? }));
    }
    let size = format!("{} mm", part(&text, number).replace(',', "."));
    let row: Map<String, Value> = [
        ("quote", json!(text)),
        ("words", json!(text)),
        ("size", json!(size)),
        ("picked", json!(true)),
        ("parts", json!([])),
        ("faces", json!(picked)),
    ]
    .map(|(k, v)| (k.to_owned(), v))
    .into_iter()
    .collect();
    Ok(Some(vec![Value::Object(row)]))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn means(text: &str) -> String {
        reading(text.into(), false, false, String::new(), "gmsh".into()).unwrap()
    }

    #[test]
    fn a_go_a_question_and_a_requirement_are_told_apart() {
        for (text, kind) in [
            ("ok great, let's go", "go"),
            ("nope, nothing else. go", "go"),
            ("ready to mesh?", "ask"),
            ("don't proceed yet", "hold"),
            ("go finer on the bore", "note"),
            ("so what would the elemnt size be roughly", "question"),
            ("make it 2D instead", "intake"),
        ] {
            assert_eq!(means(text), kind, "{text}");
        }
    }

    #[test]
    fn a_count_is_read_however_it_is_written() {
        let read = |t: &str| {
            let all = counts(t, &json!([800_000.0])).unwrap();
            all.iter()
                .map(|c| (c.what, int(&c.value)))
                .collect::<Vec<_>>()
        };
        assert_eq!(
            read("keep it under half a million elements"),
            [("ceiling", json!(500_000))]
        );
        assert_eq!(
            read("okay, so target 800 cells"),
            [("target", json!(800_000))]
        );
        assert_eq!(read("700k-1.5M elements"), []);
        assert_eq!(count_said_of(&json!(78_345)).unwrap(), "about 78,000");
        assert_eq!(
            count_said_of(&json!(12_300_000)).unwrap(),
            "about 12 million"
        );
    }
}
