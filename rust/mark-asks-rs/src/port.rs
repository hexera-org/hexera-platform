//! Port of `src/meshpipeline/application/mark_asks.py`: what a person asks at one mark on a delivered mesh, one typed
//! ask per mark from its button, its own words or the request's shared words (`read`, `for_flags`, as plain data
//! `for_flags_data`), the ask in a few plain words (`plain`), every ask of a mark (`asks_of`), whether the shared words
//! were read as some mark's ask (`uses_shared`), whether words only doubt the mesh (`plainly_doubt`) and the words with
//! what they say of the cells taken out (`without_cell_words`). The patterns run on said-kind-rs's folded text, as
//! Python 3.12's `re` reads them under `re.I`; a count read from the words is a Python int of any size (`Count`).

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use display_names_rs::port::{lower, py_space};
use said_kind_rs::port::{Words, fold};
use serde_json::{Map, Value, json};
use vocabulary_rs::port::{str_or_empty, truthy};

type R<T> = Result<T, String>;

const BUTTONS: [&str; 6] = ["finer", "coarser", "size", "quality", "layers", "look"];
const STEP: f64 = 0.5;
const STEP_MUCH: f64 = 1.0 / 3.0;
const STEP_BIT: f64 = 0.75;
const MORE_LAYERS: i64 = 2;
const THINNER_FIRST: f64 = 0.5;
/// `METRICS`, in order.
const METRICS: [(&str, &str); 5] = [
    ("skewness", r"skew(?:ness|ed)?"),
    (
        "non_orthogonality",
        r"non[\s-]*ortho(?:gonal(?:ity)?)?|orthogonality",
    ),
    (
        "aspect_ratio",
        r"aspect(?:[\s-]*ratio)?|stretched|elongated|slivers?",
    ),
    (
        "jacobian",
        r"jacobians?|inverted|negative[\s-]*volume|det(?:erminant)?",
    ),
    ("warpage", r"warp(?:age|ed|ing)?"),
];
/// `_UNITS_MM`, in order, and `_WHOLE_WORD_ONLY`.
const UNITS_MM: [(&str, f64); 12] = [
    ("mm", 1.0),
    ("millimet", 1.0),
    ("cm", 10.0),
    ("centimet", 10.0),
    ("m", 1000.0),
    ("met", 1000.0),
    ("um", 1e-3),
    ("µm", 1e-3),
    ("micron", 1e-3),
    ("in", 25.4),
    ("inch", 25.4),
    ("\"", 25.4),
];
const WHOLE_WORD_ONLY: [&str; 2] = ["m", "in"];
/// `_WORDNUM`.
const WORDNUM: [&str; 10] = [
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
];
/// Python 3.12's `sys.get_int_max_str_digits()`.
const INT_MAX_STR_DIGITS: usize = 4300;

const SIZE: &str = r"(\d+(?:[.,]\d+)?)\s*(mm|millimet\w*|cm|centimet\w*|µm|um|micron\w*|inch(?:es)?|in\b|m\b|met(?:er|re)s?\b)";
const LAYER_WORDS: &str = r"\b(?:layers?|inflation|prism(?:s|atic)?|boundary[\s-]*layers?|first[\s-]*(?:cell|layer)|y\s*\+|y[\s-]*plus|wall[\s-]*cells?)\b";
const FIRST: &str = r"\bfirst[\s-]*(?:cell|layer)\b|\by\s*\+|\by[\s-]*plus\b";
const THINNER: &str = r"\b(?:thinner|smaller|lower|finer|reduce|halve)\b";
const THICKER: &str = r"\b(?:thicker|bigger|larger|higher)\b";
const LAYER_COUNT: &str = r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:more\s+)?(?:\w+\s+)?(?:layers?|prisms?)\b";
const MORE: &str = r"\b(?:more|add|extra|additional|increase)\b";
const FEWER: &str = r"\b(?:fewer|less|remove|drop|reduce)\b";
const QUALITY: &str = r"\b(?:quality|distort\w*|squash\w*|squish\w*|squeez\w*|pinch\w*|bad[\s-]*(?:cells?|elements?|shapes?)|ugly|messy|tangled|irregular|relax\w*|untangl\w*|fix\s+(?:the\s+)?(?:cells?|elements?|mesh|metrics?|shapes?)|improve|clean\w*\s+(?:\w+\s+)?up|tidy\w*)\b";
const EVEN: &str = r"\b(?:even\w*\s+(?:\w+\s+){0,3}(?:with|to|like)\s+(?:\w+\s+){0,3}(?:around|round|surround\w*|neighbou?r\w*|rest|nearby)|even\w*\s+(?:\w+\s+)?out|uneven|clump\w*|bunch\w*|crowd\w*|cramp\w*|too\s+(?:dense|crowded|tight|packed|many\s+(?:\w+\s+)?(?:cells?|elements?))|match\w*\s+(?:\w+\s+){0,3}(?:rest|around|surround\w*|neighbou?r\w*|nearby|elsewhere)|same\s+(?:\w+\s+)?as\s+(?:\w+\s+){0,3}(?:rest|around|surround\w*|neighbou?r\w*|nearby|elsewhere)|spread\w*(?:\s+\w+)?\s+out|disperse\w*|blend\w*\s+(?:\w+\s+)?in)\b";
const SMOOTH: &str = r"\b(?:smooth\w*|(?:size|sizes|cells?|elements?)\s+(?:\w+\s+)?jumps?|jumps?\s+in\s+(?:the\s+)?size|gradual\w*|abrupt\w*|sudden\w*|transition\w*|grad(?:e|ing|ation)\s+(?:\w+\s+)?(?:gentl\w*|better|smooth\w*|more|softer))\b";
const FINER: &str = r"\b(?:finer|fine[r]?\s+mesh|refine\w*|denser|dense|smaller\s+(?:cells?|elements?|mesh)|more\s+(?:cells?|elements?|resolution|detail|density)|higher\s+resolution|resolve\w*|increase\s+(?:the\s+)?(?:resolution|density|cells?|elements?))\b";
const COARSER: &str = r"\b(?:coarser|coarsen\w*|coarse|less\s+fine|not\s+(?:as|so)\s+fine|too\s+fine|less\s+dense|bigger\s+(?:cells?|elements?)|larger\s+(?:cells?|elements?)|fewer\s+(?:cells?|elements?)|lower\s+resolution|reduce\s+(?:the\s+)?(?:resolution|density|cells?|elements?|count)|less\s+(?:cells?|elements?|resolution|refinement)|over[\s-]*refined)\b";
const MUCH: &str =
    r"\b(?:a\s+lot|lots|much|way|very|far|significantly|really|heavily|considerably)\b";
const BIT: &str =
    r"\b(?:a\s+(?:little\s+)?bit|slightly|a\s+little|somewhat|a\s+touch|marginally|little)\b";
const WHOLE: &str = r"\b(?:everywhere|whole\s+(?:mesh|part|model|thing)|entire\s+(?:mesh|part|model)|overall|globally|all\s+over)\b";
const HERE: &str = r"\b(?:here|there|this|that|these|those|marked)\b";
const MORE_WORD: &str = r"\bmore\b";
const TOTAL: &str = r"\b(?:total|in all)\b";
const ADD: &str = r"\badd\b";
const DOUBT: &str = r"\b(?:look(?:ing)? (?:at (?:it|this|that) )?again|take (?:another|a second|a closer) look|have a(?:nother)? look|re-?check|check (?:it|this|that|again)|re-?review|review (?:it|this|that|again)|inspect|verify|double[- ]check|is (?:this|it|that) (?:ok|okay|right|fine|good|correct)|(?:looks?|seems?|is|feels?) (?:\w+ )?(?:bad|wrong|off|odd|weird|strange|broken|suspicious|funny|not right)|i (?:think|doubt|suspect|wonder|guess)|not sure)\b";
const REQUEST_Q: &str = r"^\s*(?:(?:can|could|would|will) (?:you|we|i|u)\b|please\b|pls\b|kindly\b|(?:i|we)(?:'d| would) like\b|is it possible\b|(?:what|how) about\b)";
const QUESTION_WORD: &str = r"^\s*(?:why|what|how|where|which|when|who|is|are|was|were|does|do|did|has|have|isn'?t|aren'?t|doesn'?t)\b";
const FIX_QUALITY: &str = r"\bfix(?:ed|es|ing)?\s+(?:the\s+)?(?:quality|metrics?|shapes?)\b";
/// `_DOUBT_FILLER` and `_LEFT_FILLER`.
const DOUBT_FILLER: &str = "a an the this that these those it its it's here there me my i you we us our your please \
    pls again too also just is are was were be been being am looks look looking seems seem seemed feels feel bit kind \
    sort of so very really quite pretty somewhat little mesh meshes element elements cell cells area spot region place \
    part face bit hmm hm um uh er ok okay oh well yeah yes no thanks thank cheers anyway at in on to for with what why \
    how bad wrong off odd weird strange broken suspicious funny right good fine correct ugly poor not sure gap gaps hole \
    holes missing spike spikes sliver slivers flipped inverted distorted twisted jagged overlap overlapping crack cracks \
    leak leaks problem problems issue issues error errors artifact artifacts artefact glitch defect defects there's \
    here's check checked checking recheck review inspect";
const LEFT_FILLER: &str = "a an the this that these those it its it's here there me my please pls make get them they \
    cells cell elements element mesh area spot bit little more less up out with and so too very really has have is are \
    look looks";

/// A pattern compiled once on said-kind-rs's folded text (`re.I`).
struct Rx(&'static str, OnceLock<Words>);

impl Rx {
    const fn new(pattern: &'static str) -> Self {
        Self(pattern, OnceLock::new())
    }

    fn get(&'static self) -> &'static Words {
        self.1.get_or_init(|| Words::new(self.0))
    }

    /// `pattern.search(text) is not None`.
    fn on(&'static self, text: &str) -> bool {
        self.get().found(&fold(text))
    }
}

static SIZE_RX: Rx = Rx::new(SIZE);
static LAYER_WORDS_RX: Rx = Rx::new(LAYER_WORDS);
static FIRST_RX: Rx = Rx::new(FIRST);
static THINNER_RX: Rx = Rx::new(THINNER);
static THICKER_RX: Rx = Rx::new(THICKER);
static LAYER_COUNT_RX: Rx = Rx::new(LAYER_COUNT);
static MORE_RX: Rx = Rx::new(MORE);
static FEWER_RX: Rx = Rx::new(FEWER);
static QUALITY_RX: Rx = Rx::new(QUALITY);
static EVEN_RX: Rx = Rx::new(EVEN);
static SMOOTH_RX: Rx = Rx::new(SMOOTH);
static FINER_RX: Rx = Rx::new(FINER);
static COARSER_RX: Rx = Rx::new(COARSER);
static MUCH_RX: Rx = Rx::new(MUCH);
static BIT_RX: Rx = Rx::new(BIT);
static WHOLE_RX: Rx = Rx::new(WHOLE);
static HERE_RX: Rx = Rx::new(HERE);
static MORE_WORD_RX: Rx = Rx::new(MORE_WORD);
static TOTAL_RX: Rx = Rx::new(TOTAL);
static ADD_RX: Rx = Rx::new(ADD);
static DOUBT_RX: Rx = Rx::new(DOUBT);
static REQUEST_RX: Rx = Rx::new(REQUEST_Q);
static QUESTION_RX: Rx = Rx::new(QUESTION_WORD);
static FIX_RX: Rx = Rx::new(FIX_QUALITY);

/// `re.search(r"\b(?:" + pat + r")\b", words, re.I)` for each of `METRICS`.
fn metric_rx(i: usize) -> &'static Words {
    static ALL: OnceLock<Vec<Words>> = OnceLock::new();
    let all = ALL.get_or_init(|| {
        METRICS
            .iter()
            .map(|(_, p)| Words::new(&format!(r"\b(?:{p})\b")))
            .collect()
    });
    &all[i]
}

/// `s[a:b]` in characters.
fn span(s: &str, (a, b): (usize, usize)) -> String {
    s.chars().skip(a).take(b - a).collect()
}

/// `s.strip()`.
fn strip(s: &str) -> &str {
    s.trim_matches(py_space)
}

/// `" ".join(s.split())`.
fn collapse(s: &str) -> String {
    s.split(py_space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

/// `_words(text)`: `" ".join(str(text or "").split())`.
fn words_of(v: &Value) -> R<String> {
    Ok(collapse(&str_or_empty(v)?))
}

/// `pattern.sub(" ", text)` under `re.I`.
fn sub_space(pattern: &'static Rx, text: &str) -> String {
    let all: Vec<char> = text.chars().collect();
    let (mut out, mut last) = (String::new(), 0);
    for (a, b) in pattern.get().spans(&fold(text)) {
        out.extend(&all[last..a]);
        out.push(' ');
        last = b;
    }
    out.extend(&all[last..]);
    out
}

/// `re.findall(r"[a-z]+(?:'[a-z]+)?", text)`.
fn tokens(text: &str) -> Vec<String> {
    static RX: OnceLock<fancy_regex::Regex> = OnceLock::new();
    let rx = RX.get_or_init(|| engine_text_rs::port::compile("[a-z]+(?:'[a-z]+)?"));
    rx.find_iter(text)
        .filter_map(Result::ok)
        .map(|m| m.as_str().to_owned())
        .collect()
}

fn among(set: &str, t: &str) -> bool {
    set.split(' ').any(|w| w == t)
}

/// `plainly_doubt(words)` of words already joined (`_words`).
pub fn doubt_of(w: &str) -> bool {
    static SPLIT: OnceLock<fancy_regex::Regex> = OnceLock::new();
    let split = SPLIT.get_or_init(|| {
        engine_text_rs::port::compile(&engine_text_rs::port::translate(
            r"[.?!;,\n]+|\s+(?:and|but|also)\s+",
            false,
        ))
    });
    if w.is_empty() {
        return false;
    }
    let mut last = 0;
    let mut pieces = Vec::new();
    for m in split.find_iter(w).filter_map(Result::ok) {
        pieces.push(&w[last..m.start()]);
        last = m.end();
    }
    pieces.push(&w[last..]);
    for clause in pieces {
        let mut c = strip(clause).to_owned();
        if c.is_empty() {
            continue;
        }
        if fold(&c).chars().any(|x| x.is_ascii_digit() || x == 'D') {
            return false;
        }
        if let Some(&(_, end)) = REQUEST_RX.get().spans(&fold(&c)).first() {
            c = c.chars().skip(end).collect();
        } else if QUESTION_RX.on(&c) {
            continue;
        }
        let mut low = lower(&c);
        if let Some(&(start, _)) = DOUBT_RX.get().spans(&fold(&low)).first() {
            let rest: String = low.chars().skip(start).collect();
            if !rest.starts_with("i ") && !rest.starts_with("not sure") {
                low = rest;
            }
        }
        let left = sub_space(&DOUBT_RX, &low);
        if tokens(&left).iter().any(|t| !among(DOUBT_FILLER, t)) {
            return false;
        }
    }
    true
}

/// Port of `plainly_doubt`.
pub fn plainly_doubt(words: Value) -> Result<bool, String> {
    Ok(doubt_of(&words_of(&words)?))
}

/// `without_cell_words(words)` of a text.
pub fn cell_words_out(text: &str) -> String {
    let mut w = collapse(text);
    for pattern in [&QUALITY_RX, &EVEN_RX, &SMOOTH_RX, &DOUBT_RX, &FIX_RX] {
        w = sub_space(pattern, &w);
    }
    let left = tokens(&lower(&w))
        .into_iter()
        .any(|t| !among(LEFT_FILLER, &t) && !among(DOUBT_FILLER, &t));
    if left { collapse(&w) } else { String::new() }
}

/// Port of `without_cell_words`.
pub fn without_cell_words(words: Value) -> Result<String, String> {
    Ok(cell_words_out(&str_or_empty(&words)?))
}

// ------------------------------------------------------------------------------------------------ a count

/// A Python int read from the words, of any size: its sign and its decimal digits (no leading zero).
#[derive(Clone, Debug, PartialEq)]
pub struct Count {
    neg: bool,
    digits: String,
}

impl Count {
    fn small(n: i64) -> Self {
        Self {
            neg: n < 0,
            digits: n.unsigned_abs().to_string(),
        }
    }

    /// `int(n)` of decimal digits in any script (`n.isdigit()` held).
    fn of_digits(n: &str) -> R<Self> {
        let count = n.chars().count();
        if count > INT_MAX_STR_DIGITS {
            return Err(format!(
                "ValueError: Exceeds the limit ({INT_MAX_STR_DIGITS} digits) for integer string conversion: value has \
                 {count} digits; use sys.set_int_max_str_digits() to increase the limit"
            ));
        }
        let ascii: String = n
            .chars()
            .map(|c| char::from(b'0' + ground_plane_rs::port::digit(c).unwrap_or(0)))
            .collect();
        let digits = ascii.trim_start_matches('0');
        Ok(Self {
            neg: false,
            digits: if digits.is_empty() { "0" } else { digits }.to_owned(),
        })
    }

    /// `bool(n)`.
    fn truthy(&self) -> bool {
        self.digits != "0"
    }

    /// `str(n)`.
    pub fn text(&self) -> String {
        format!("{}{}", if self.neg { "-" } else { "" }, self.digits)
    }

    /// The int as the bindings carry it: a number when it fits an i64, else `{"$int": digits}`.
    fn value(&self) -> Value {
        match self.text().parse::<i64>() {
            Ok(n) => json!(n),
            Err(_) => json!({"$int": self.text()}),
        }
    }
}

// ------------------------------------------------------------------------------------------------ one ask

/// `MarkAsk`: what one mark asks, typed.
#[derive(Clone, Debug, PartialEq)]
pub struct MarkAsk {
    pub kind: &'static str,
    pub words: String,
    pub factor: Option<f64>,
    pub size_mm: Option<f64>,
    pub metric: &'static str,
    pub layers: Option<Count>,
    pub layers_more: Option<Count>,
    pub first_mm: Option<f64>,
    pub first_factor: Option<f64>,
    pub source: &'static str,
    pub also: Vec<MarkAsk>,
}

/// A float as the bindings carry it.
fn float_value(x: f64) -> Value {
    if x.is_nan() {
        json!({"$num": "NaN"})
    } else if x.is_infinite() {
        json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }})
    } else if x == 0.0 && x.is_sign_negative() {
        json!({"$num": "-0"})
    } else {
        json!(x)
    }
}

/// `format(x, "g")`.
fn g(x: f64) -> String {
    measured_setup_rs::port::g(x, 6)
}

impl MarkAsk {
    fn new(kind: &'static str, words: &str, source: &'static str) -> Self {
        Self {
            kind,
            words: words.to_owned(),
            factor: None,
            size_mm: None,
            metric: "",
            layers: None,
            layers_more: None,
            first_mm: None,
            first_factor: None,
            source,
            also: Vec::new(),
        }
    }

    /// `as_dict()`: the fields not None, "" or ().
    pub fn as_dict(&self) -> Value {
        let mut d = Map::new();
        d.insert("kind".into(), json!(self.kind));
        if !self.words.is_empty() {
            d.insert("words".into(), json!(self.words));
        }
        let mut float = |k: &str, v: Option<f64>| {
            if let Some(v) = v {
                d.insert(k.into(), float_value(v));
            }
        };
        float("factor", self.factor);
        float("size_mm", self.size_mm);
        if !self.metric.is_empty() {
            d.insert("metric".into(), json!(self.metric));
        }
        for (k, v) in [("layers", &self.layers), ("layers_more", &self.layers_more)] {
            if let Some(v) = v {
                d.insert(k.into(), v.value());
            }
        }
        let mut float = |k: &str, v: Option<f64>| {
            if let Some(v) = v {
                d.insert(k.into(), float_value(v));
            }
        };
        float("first_mm", self.first_mm);
        float("first_factor", self.first_factor);
        d.insert("source".into(), json!(self.source));
        if !self.also.is_empty() {
            d.insert(
                "also".into(),
                Value::Array(self.also.iter().map(Self::as_dict).collect()),
            );
        }
        Value::Object(d)
    }

    /// `asks_of(ask)`: the first ask (its `also` taken off) and each of its `also`.
    pub fn asks(&self) -> Vec<Self> {
        let first = Self {
            also: Vec::new(),
            ..self.clone()
        };
        std::iter::once(first).chain(self.also.clone()).collect()
    }

    /// `plain(ask)`: the ask in a few plain words.
    pub fn plain(&self) -> String {
        match self.kind {
            "size" => format!("cells of {} mm", g(self.size_mm.unwrap_or(0.0))),
            "finer" | "coarser" => {
                let f = match self.factor {
                    Some(f) if f != 0.0 => f,
                    _ if self.kind == "finer" => STEP,
                    _ => 1.0 / STEP,
                };
                if (f - 0.5).abs() > 1e-6 && (f - 2.0).abs() > 1e-6 {
                    format!(
                        "{}, about {} times the size it had",
                        self.kind,
                        measured_setup_rs::port::g(f, 2)
                    )
                } else {
                    let step = if self.kind == "finer" {
                        "half"
                    } else {
                        "twice"
                    };
                    format!("{}, about {step} the size it had", self.kind)
                }
            }
            "quality" if self.metric.is_empty() => "better cell shapes".into(),
            "quality" => {
                let named = format!(" ({})", self.metric.replace('_', " "));
                "better cell shapes".to_owned() + &named
            }
            "layers" => {
                let mut parts = Vec::new();
                if let Some(n) = self.layers.as_ref().filter(|n| n.truthy()) {
                    parts.push(format!("{} layers", n.text()));
                }
                if let Some(n) = self.layers_more.as_ref().filter(|n| n.truthy()) {
                    let more = if n.neg { "fewer" } else { "more" };
                    parts.push(format!("{} {more} layers", n.digits));
                }
                if let Some(mm) = self.first_mm.filter(|m| *m != 0.0) {
                    parts.push(format!("a first layer of {} mm", g(mm)));
                } else if let Some(f) = self.first_factor.filter(|f| *f != 0.0) {
                    parts.push(
                        if f < 1.0 {
                            "a thinner first layer"
                        } else {
                            "a thicker first layer"
                        }
                        .into(),
                    );
                }
                if parts.is_empty() {
                    "layers".into()
                } else {
                    parts.join(" and ")
                }
            }
            "even" => "the cells evened out with those round them".into(),
            "smooth" => "a smoother change of size there".into(),
            "words" if self.words.is_empty() => "what you wrote".into(),
            "words" => {
                let w = collapse(&self.words);
                let head: String = w.chars().take(80).collect();
                let more = if w.chars().count() > 80 { "..." } else { "" };
                format!("\"{head}{more}\"")
            }
            _ => "a closer look".into(),
        }
    }
}

/// `_mm(value, unit)`.
fn mm(value: &str, unit: &str) -> Option<f64> {
    let v = measured_setup_rs::port::float(&json!(value.replace(',', ".")))?;
    let low = lower(unit);
    let u = low.trim_end_matches('s');
    UNITS_MM
        .iter()
        .find(|(key, _)| u == *key || u.starts_with(key) && !WHOLE_WORD_ONLY.contains(key))
        .map(|(_, k)| v * k)
}

/// `_size(words)`.
fn size(words: &str) -> Option<f64> {
    let found = SIZE_RX.get().groups(&fold(words));
    let first = found.first()?;
    let (Some(Some(value)), Some(Some(unit))) = (first.get(1), first.get(2)) else {
        return None;
    };
    mm(&span(words, *value), &span(words, *unit))
}

/// `_step(words, finer)`.
fn step(words: &str, finer: bool) -> f64 {
    let f = if MUCH_RX.on(words) {
        STEP_MUCH
    } else if BIT_RX.on(words) {
        STEP_BIT
    } else {
        STEP
    };
    if finer { f } else { 1.0 / f }
}

/// `_metric(words)`.
fn metric(words: &str) -> &'static str {
    let folded = fold(words);
    METRICS
        .iter()
        .enumerate()
        .find(|(i, _)| metric_rx(*i).found(&folded))
        .map_or("", |(_, (key, _))| key)
}

/// `_layer_ask(words)`: the layer fields asked (`MarkAsk`'s), None when no layer is named.
fn layer_ask(words: &str) -> R<Option<MarkAsk>> {
    if !LAYER_WORDS_RX.on(words) {
        return Ok(None);
    }
    let mut out = MarkAsk::new("layers", "", "words");
    let first = FIRST_RX.on(words);
    if first {
        if let Some(mm) = size(words) {
            out.first_mm = Some(mm);
        } else if THICKER_RX.on(words) {
            out.first_factor = Some(1.0 / THINNER_FIRST);
        } else if THINNER_RX.on(words) || !MORE_RX.on(words) {
            out.first_factor = Some(THINNER_FIRST);
        }
    }
    let found = LAYER_COUNT_RX.get().groups(&fold(words));
    if let Some(m) = found.first() {
        let whole = m.first().copied().flatten().map(|s| span(words, s));
        let n = m
            .get(1)
            .copied()
            .flatten()
            .map(|s| lower(&span(words, s)))
            .unwrap_or_default();
        let n = if !n.is_empty() && n.chars().all(|c| ground_plane_rs::port::digit(c).is_some()) {
            Some(Count::of_digits(&n)?)
        } else {
            WORDNUM
                .iter()
                .position(|w| *w == n)
                .map(|i| Count::small(i64::try_from(i).unwrap_or(0) + 1))
        };
        if let Some(n) = n {
            let more = whole.is_some_and(|w| MORE_WORD_RX.on(&w))
                || (MORE_RX.on(words) && !TOTAL_RX.on(words) && ADD_RX.on(words));
            if more {
                out.layers_more = Some(n);
            } else {
                out.layers = Some(n);
            }
        }
    } else if MORE_RX.on(words) && !first {
        out.layers_more = Some(Count::small(MORE_LAYERS));
    } else if FEWER_RX.on(words) && !first {
        out.layers_more = Some(Count::small(-MORE_LAYERS));
    }
    let empty = out.first_mm.is_none()
        && out.first_factor.is_none()
        && out.layers.is_none()
        && out.layers_more.is_none();
    if empty {
        out.layers_more = Some(Count::small(MORE_LAYERS));
    }
    Ok(Some(out))
}

/// `float(size_mm) if size_mm not in (None, "") else None`, TypeError and ValueError caught, then kept only when > 0.
fn typed_size(size_mm: &Value) -> R<Option<f64>> {
    if size_mm.is_null() || size_mm.as_str() == Some("") {
        return Ok(None);
    }
    let typed = measured_setup_rs::port::float_caught(size_mm)?;
    Ok(typed.filter(|t| *t > 0.0))
}

/// `read(words, button, size_mm)` of words already joined (`_words`).
fn read(w: &str, button: &Value, size_mm: &Value) -> R<Option<MarkAsk>> {
    let b = match button {
        Value::String(s) => {
            let b = lower(strip(s));
            BUTTONS.iter().find(|k| **k == b).copied().unwrap_or("")
        }
        _ => "",
    };
    let typed = typed_size(size_mm)?;
    if w.is_empty() && b.is_empty() {
        return Ok(None);
    }
    if !w.is_empty() && WHOLE_RX.on(w) && b.is_empty() && !HERE_RX.on(w) {
        return Ok(None);
    }
    let open = matches!(b, "" | "quality" | "look");
    let even = !w.is_empty() && EVEN_RX.on(w) && open;
    let smooth = !w.is_empty() && SMOOTH_RX.on(w) && !even && open;
    if !w.is_empty()
        && b.is_empty()
        && typed.is_none()
        && doubt_of(w)
        && !(even || smooth || QUALITY_RX.on(w))
    {
        return Ok(Some(MarkAsk::new("look", w, "words")));
    }
    let src = match (w.is_empty(), b.is_empty()) {
        (false, false) => "both",
        (_, false) => "button",
        _ => "words",
    };
    let mut asks = Vec::new();
    let lay = if w.is_empty() { None } else { layer_ask(w)? };
    if lay.is_some() || b == "layers" {
        let mut ask = lay.clone().unwrap_or_else(|| MarkAsk {
            layers_more: Some(Count::small(MORE_LAYERS)),
            ..MarkAsk::new("layers", "", src)
        });
        ask.words = w.to_owned();
        ask.source = src;
        asks.push(ask);
    }
    let met = if w.is_empty() { "" } else { metric(w) };
    let sized = !w.is_empty() && size(w).is_some();
    if lay.is_none() && typed.is_none() && (even || smooth) && !sized {
        asks.push(MarkAsk::new(if even { "even" } else { "smooth" }, w, src));
        if !met.is_empty() {
            asks.push(MarkAsk {
                metric: met,
                ..MarkAsk::new("quality", w, src)
            });
        }
        return Ok(Some(first_of(asks)));
    }
    if (!w.is_empty() && (!met.is_empty() || QUALITY_RX.on(w)) && lay.is_none()) || b == "quality" {
        asks.push(MarkAsk {
            metric: met,
            ..MarkAsk::new("quality", w, src)
        });
    }
    let size_asked = match typed {
        Some(t) => Some(t),
        None if !w.is_empty() && lay.is_none() => size(w),
        None => None,
    };
    let finer_words = !w.is_empty() && FINER_RX.on(w);
    let coarser_words = !w.is_empty() && COARSER_RX.on(w);
    let finer = finer_words || (b == "finer" && !coarser_words);
    let coarser = coarser_words || (b == "coarser" && !finer_words);
    if lay.is_none() && (size_asked.is_some() || b == "size") {
        asks.push(match size_asked {
            Some(s) => MarkAsk {
                size_mm: Some(s),
                ..MarkAsk::new("size", w, src)
            },
            None => MarkAsk {
                factor: Some(STEP),
                ..MarkAsk::new("finer", w, src)
            },
        });
    } else if lay.is_none() && coarser && !finer {
        asks.push(MarkAsk {
            factor: Some(step(w, false)),
            ..MarkAsk::new("coarser", w, src)
        });
    } else if lay.is_none() && finer && !(coarser && b == "coarser") {
        asks.push(MarkAsk {
            factor: Some(step(w, true)),
            ..MarkAsk::new("finer", w, src)
        });
    }
    if asks.is_empty() && !w.is_empty() && !doubt_of(w) {
        asks.push(MarkAsk::new("words", w, src));
    }
    if asks.is_empty() {
        asks.push(MarkAsk::new("look", w, src));
    }
    Ok(Some(first_of(asks)))
}

/// `first, rest = asks[0], asks[1:]`: the first, carrying the rest as its `also`.
fn first_of(mut asks: Vec<MarkAsk>) -> MarkAsk {
    let rest = asks.split_off(1);
    let mut first = asks.remove(0);
    first.also = rest;
    first
}

/// `x or ()` iterated as Python iterates it.
fn each(v: &Value) -> R<Vec<Value>> {
    if truthy(v) {
        ground_plane_rs::port::iterate(v)
    } else {
        Ok(Vec::new())
    }
}

/// `for_flags(flags, comment)`: each flag's ask, None where nothing is asked.
pub fn asks_for(flags: &Value, comment: &Value) -> R<Vec<Option<MarkAsk>>> {
    let shared = words_of(comment)?;
    let mut out = Vec::new();
    for f in each(flags)? {
        let own = words_of(&turn_rs::port::at(&f, "note")?)?;
        let button = turn_rs::port::at(&f, "ask")?;
        let words = if !own.is_empty() {
            own
        } else if truthy(&button) {
            String::new()
        } else {
            shared.clone()
        };
        if words.is_empty() && !truthy(&button) {
            out.push(Some(MarkAsk::new("look", "", "button")));
            continue;
        }
        let size_mm = turn_rs::port::at(&f, "size_mm")?;
        out.push(read(&collapse(&words), &button, &size_mm)?);
    }
    Ok(out)
}

/// Port of `for_flags_data`.
pub fn for_flags_data(flags: Value, comment: Value) -> Result<Vec<Value>, String> {
    Ok(asks_for(&flags, &comment)?
        .iter()
        .map(|a| a.as_ref().map_or(Value::Null, MarkAsk::as_dict))
        .collect())
}

/// Port of `uses_shared`.
pub fn uses_shared(flags: Value) -> Result<bool, String> {
    for f in each(&flags)? {
        if words_of(&turn_rs::port::at(&f, "note")?)?.is_empty()
            && !truthy(&turn_rs::port::at(&f, "ask")?)
        {
            return Ok(true);
        }
    }
    Ok(false)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn plain(words: &str, button: &str) -> Option<String> {
        read(&collapse(words), &json!(button), &Value::Null)
            .ok()
            .flatten()
            .map(|a| a.plain())
    }

    #[test]
    fn asks_read() {
        assert_eq!(plain("2 mm here", ""), Some("cells of 2 mm".into()));
        assert_eq!(
            plain("a bit finer", ""),
            Some("finer, about 0.75 times the size it had".into())
        );
        assert_eq!(
            plain("", "coarser"),
            Some("coarser, about twice the size it had".into())
        );
        assert_eq!(plain("three more layers", ""), Some("3 more layers".into()));
        assert_eq!(
            plain("thinner first layer", ""),
            Some("a thinner first layer".into())
        );
        assert_eq!(plain("this looks wrong", ""), Some("a closer look".into()));
        assert_eq!(
            plain("make this part a shell", ""),
            Some("\"make this part a shell\"".into())
        );
        assert_eq!(
            plain("fix the skewness", ""),
            Some("better cell shapes (skewness)".into())
        );
        assert_eq!(plain("5 µm", ""), Some("cells of 0.005 mm".into()));
        assert_eq!(plain("finer everywhere", ""), None);
    }

    #[test]
    fn doubt_and_cells() {
        assert!(doubt_of("this looks wrong"));
        assert!(!doubt_of("looks off, make it hex"));
        assert_eq!(cell_words_out("fix the cells here"), "");
        assert_eq!(
            cell_words_out("fix the cells here and make it a shell"),
            "here and make it a shell"
        );
    }
}
