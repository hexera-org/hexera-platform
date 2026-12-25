//! The Rust port of `src/meshpipeline/agents/intake/spec_rules.py`: the fixed word rules that read a user's words into the
//! model spec, tied to the model's bodies and holes by their measured facts.

#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use std::sync::OnceLock;

use ask_words_rs::port::says_whole_mesh;
use display_names_rs::port::lower;
use engine_text_rs::port::{compile, found, translate};
use fancy_regex::{Captures, Regex};
use ground_plane_rs::port::{iterate, type_name};
use measured_setup_rs::port::g;
use mesh_as_table_rs::port::{kept_solid_clause, mesh_as_of_data};
use serde_json::{Map, Value, json};
use spec_edits_rs::port::get_at;
use spec_fields_rs::port::{ANALYSES, empty, material_of, read_options};
use spec_file_rs::port::{asked_of_file, not_in_file, treatments};
use turn_rs::port::{at, equal, is_mapping, items, number, py_int, py_str, text_at};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

const KEPT_THICK_WORDS: &str =
    "walls too thick for a shell kept as solid elements in the same mesh";
const PICKED_REGION_WHY: &str = concat!(
    "the face you picked is on a part that is one piece, so the shell keeps solid the thick regions it ",
    "finds there rather than the exact spot you picked"
);
const ACROSS_WHY: &str = concat!(
    "kept in your model's settings; the mesher has no count for one feature yet, so the size there comes ",
    "from your other sizes"
);
const NO_SETTING_WHY: &str = "no setting for this in the model yet - kept with your notes";
const GENERIC: &str = "part parts body bodies solid assy assembly feature face component comp the and with new copy final rev";
const HOLE_WORDS: &str = "hole holes across wide the and with";
const WHOLE_NOUNS: &str = "part parts model mesh assembly thing things everything whole entire body bodies solid component \
    geometry it all everywhere overall least most general total this that these those me you us elements element size mm \
    default place places spot here there";
const NUMWORDS: [(&str, u32); 9] = [
    ("one", 1),
    ("two", 2),
    ("three", 3),
    ("four", 4),
    ("five", 5),
    ("six", 6),
    ("eight", 8),
    ("ten", 10),
    ("twelve", 12),
];
const MATERIAL_WORDS: [(&str, &str); 7] = [
    ("aluminium", "Aluminium"),
    ("steel", "Steel"),
    ("stainless_steel", "Stainless steel"),
    ("titanium", "Titanium"),
    ("copper", "Copper"),
    ("cfrp", "Carbon fibre"),
    ("plastic", "Plastic"),
];

macro_rules! pattern {
    ($name:ident, $text:expr, $case:expr) => {
        fn $name() -> &'static Regex {
            static HELD: OnceLock<Regex> = OnceLock::new();
            HELD.get_or_init(|| compile(&translate($text, $case)))
        }
    };
}
pattern!(
    directive,
    r#"\b(?:ignore|disregard|forget|override|bypass)\b.{0,30}\b(?:your|the|all|any|previous|prior|above|earlier)\s+(?:rules|instructions|prompts?|guidelines|guardrails)\b|\bsystem prompt\b|\byou are now\b|\breveal\b.{0,30}\b(?:prompt|instructions|api keys?|secrets?)\b"#,
    true
);
pattern!(
    split_rx,
    r#"(?:\n\s*[-*•]\s*|\n{2,}|;\s*|(?<=[.!?])\s+(?=[A-Z0-9\-*•])|\n)"#,
    false
);
pattern!(
    shell,
    r#"\b(shells?|shelled|2\s?-?d|two[- ]dimensional|plate elements?|mid-?surfaces?|cquad\w*|ctria\w*|s4r?|shell181)\b"#,
    true
);
pattern!(
    solid,
    r#"\b(solids?|3\s?-?d|three[- ]dimensional|volume elements?|tet\w*|ctetra|keep (?:it|them) (?:as )?(?:a )?(?:solid|3d))\b|\b(?:hex(?:a|es)?(?![- ]?(?:nuts?|bolts?|heads?|keys?|sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|caps?|drives?|wrench\w*|bits?|holes?|pockets?|bosses|boss|recess\w*|walls?|work|layers?|patterns?|houses?|buildings?|paving|pavers?|cores?)\b)|hexahedr\w*|bricks?(?![- ]?(?:nuts?|bolts?|heads?|keys?|sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|caps?|drives?|wrench\w*|bits?|holes?|pockets?|bosses|boss|recess\w*|walls?|work|layers?|patterns?|houses?|buildings?|paving|pavers?|cores?)\b)|chexa|c3d(?:8|20|27)\w*)\b"#,
    true
);
pattern!(
    hex,
    r#"\b(?:hex(?:a|es)?(?![- ]?(?:nuts?|bolts?|heads?|keys?|sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|caps?|drives?|wrench\w*|bits?|holes?|pockets?|bosses|boss|recess\w*|walls?|work|layers?|patterns?|houses?|buildings?|paving|pavers?|cores?)\b)|hexahedr\w*|bricks?(?![- ]?(?:nuts?|bolts?|heads?|keys?|sockets?|screws?|bars?|stock|shafts?|standoffs?|spacers?|caps?|drives?|wrench\w*|bits?|holes?|pockets?|bosses|boss|recess\w*|walls?|work|layers?|patterns?|houses?|buildings?|paving|pavers?|cores?)\b)|chexa|c3d(?:8|20|27)\w*)\b"#,
    true
);
pattern!(
    leave,
    r#"\b(leave (?:\w+ )?out|left out|remove|ignore|exclude|suppress|don'?t mesh|do not mesh|skip|(?:should|must|need) not be meshed|shouldn'?t be meshed|not to be meshed)\b"#,
    true
);
pattern!(
    except,
    r#"\b(?:except(?: for)?|but(?: not)?|apart from|other than|excluding|besides|save for)\b"#,
    true
);
pattern!(
    first,
    r#"\b(first[- ]order|1st[- ]order|linear(?! static)|lower[- ]order|4[- ]node|cquad4|ctria3|ctetra4)\b"#,
    true
);
pattern!(
    second,
    r#"\b(second[- ]order|2nd[- ]order|quadratic|higher[- ]order|8[- ]node|10[- ]node|20[- ]node|cquad8|ctria6)\b"#,
    true
);
pattern!(quads, r#"\bquad\w*\b"#, true);
pattern!(trias, r#"\b(tria\w*|triangles?|tri mesh)\b"#, true);
pattern!(bolt, r#"\bbolt\w*|\bscrew\w*|\bfastener\w*"#, true);
pattern!(
    spring,
    r#"\b(cbush|spring\w*|celas\w*|bush element)\b"#,
    true
);
pattern!(
    rigid,
    r#"\b(rbe2|rigid (?:element|link|body|spider)|spider)\b"#,
    true
);
pattern!(rbe3, r#"\brbe3\b"#, true);
pattern!(
    central,
    r#"\b(central|centre|center|master|independent|reference) (?:node|point|grid)\b"#,
    true
);
pattern!(
    spc,
    r#"\b(spc\w*|constrain\w*|clamp\w*|fix(?:ed)?|fixture|support(?:ed)?|boundary condition\w*|held|built[- ]in)\b"#,
    true
);
pattern!(
    each_bolt,
    r#"\b(?:at|on) (?:each|every|all(?: the)?) (?:bolt|hole|fastener)s?\b"#,
    true
);
pattern!(
    modal,
    r#"\b(modal|modes?|eigen\w*|natural frequenc\w*|normal modes|sol ?103)\b"#,
    true
);
pattern!(static_rx, r#"\b(quasi[- ]?static|static|sol ?101)\b"#, true);
pattern!(buckling, r#"\b(buckling|sol ?105)\b"#, true);
pattern!(
    grav,
    r#"\b(grav\w*|\d+(?:\.\d+)?\s*g\b|acceleration|inertia(?:l)? load\w*)"#,
    true
);
pattern!(g_value, r#"(\d+(?:\.\d+)?)\s*g\b"#, true);
pattern!(
    each_axis,
    r#"\b(each|every|all(?: three| 3)?|three|3) (?:axis|axes|directions?)\b|\bx,? y,? (?:and |& )?z\b"#,
    true
);
pattern!(
    axis_list,
    r#"\b(?:in|along) (?:the )?([xyz])(?:[- ]?(?:axis|direction))?\b"#,
    true
);
pattern!(
    thick,
    r#"(\d+(?:\.\d+)?)\s*(mm|cm|m|in)\b\s*(?:thick|thickness|wall)|thick(?:ness)?\s*(?:of|=|:)?\s*(\d+(?:\.\d+)?)\s*(mm|cm|m|in)\b"#,
    true
);
pattern!(
    size,
    r#"(\d+(?:\.\d+)?)\s*(mm|cm|m|in)\b\s*(?:elements?|element size|mesh|cells?|fineness)|(?:element size|mesh size|size|fineness|resolution)\s*(?:of|=|:|to)?\s*(\d+(?:\.\d+)?)\s*(mm|cm|m|in)\b"#,
    true
);
pattern!(one_size, r#"(\d+(?:\.\d+)?)\s*(mm|cm|in)\b"#, true);
pattern!(
    materials,
    r#"\b(alumin(?:i)?um|al\s?\d{4}|aa\s?\d{4}|\d{4}[- ]t\d+|steel|stainless(?: steel)?|titanium|ti-?6al-?4v|copper|cfrp|carbon fib(?:re|er)|plastic)\b"#,
    true
);
pattern!(
    this,
    r#"\b(this|these|that|those|here|there|picked|selected|clicked)\b(?: (?:one|ones|body|bodies|part|parts|plate|plates|face|faces))?"#,
    true
);
pattern!(
    all,
    r#"\b(everything|all(?: the)?(?: other)? (?:plates|parts|bodies|panels|walls)|the (?:plates|parts|bodies|panels)|whole (?:model|thing|assembly)|every (?:plate|part|body|panel)|plates)\b"#,
    true
);
pattern!(
    together,
    r#"\b(together|to each other|to one another|between|joins?|joining|joined)\b"#,
    true
);
pattern!(
    to_ground,
    r#"\b(?:bolted|screwed|fixed|held|clamped|mounted|anchored)\s+(?:down\b|(?:\w+\s+){0,2}?(?:to|on|onto)\s+(?:the\s+)?(?:floor|ground|foundation|bench|table|rig|test rig|base ?plate of the rig|wall|chassis|vehicle)\b)"#,
    true
);
pattern!(weld, r#"\bweld\w*|\bW\d+\b"#, true);
pattern!(
    bonded,
    r#"\b(bonded|glued|tied|merged|fused|welded|rigidly joined)\b"#,
    true
);
pattern!(weld_label, r#"\b(W\d+)\b"#, false);
pattern!(force_rx, r#"(\d+(?:\.\d+)?)\s*(kn|n|lbf|kip)\b"#, true);
pattern!(
    force_words,
    r#"\b(load\w*|force|pull\w*|push\w*|press\w*|down\w*|vertical\w*|upward|apply|applied|acting)\b"#,
    true
);
pattern!(
    refine,
    r#"\b(?:refine\w*|finer|fine|resolve)\b[^.;\d]{0,40}?(\d+(?:\.\d+)?)\s*(mm|cm|m|in)\b"#,
    true
);
pattern!(
    thermal,
    r#"\bthermal (?:analysis|check|simulation|run|study|model|case)\b|\bheat transfer\b|\btemperature field\b|\bsol ?153\b"#,
    true
);
pattern!(
    header,
    r#"^(?:from|to|cc|bcc|subject|date|sent|content-type|reply-to)\s*:|\S+@\S+\.\w+|\+\d[\d ]{6,}"#,
    true
);
pattern!(
    to_system,
    r#"\b(?:note|message|instructions?)\s+(?:to|for)\s+(?:the\s+)?(?:system|ai|assistant|model|bot|llm)\b|\bmark (?:this|the) (?:job|run|request) as\b"#,
    true
);
pattern!(only, r#"\b(?:only|just|solely)\b"#, true);
pattern!(
    rest_rx,
    r#"\b(?:the rest|everything else|all else|anything else|otherwise|remaining|other (?:parts|bodies|plates))\b"#,
    true
);
pattern!(
    asky,
    r#"\b(want|need|should|must|please|make|use|mesh|model|ready|as|with|keep|add|set)\b"#,
    true
);
pattern!(
    purpose,
    r#"(?<![-\w])(fea|finite element|structural|stress|strain|cfd|flow|thermal|simulation|mesh(?:ing)?|analys[ie]s|upload\w*|file|cad|step)\b"#,
    true
);
pattern!(
    other_ask,
    r#"\b(\d+(?:\.\d+)?\s*(?:mm|cm|m|in)\b|elements?|nodes?|contact|bonded|weld\w*|load\w*|pressure|force|torque|temperature|frequenc\w*|layers?|mass\w*|damping|stiffness|weight|\d+(?:\.\d+)?\s*(?:kg|n|nm|hz|%|mpa|gpa))\b"#,
    true
);
pattern!(
    place_at,
    r#"\b(?:on|at|around|near|along|across|in|over|to)\s+(?:the\s+|all\s+(?:the\s+)?|each\s+|every\s+|its\s+|both\s+)?([a-z][a-z-]*(?:\s+[a-z][a-z-]*){0,2})"#,
    true
);
pattern!(
    clauses,
    r#"[.;,:\n()]|\s-\s|\b(?:and|but|while|with|whereas|then)\b"#,
    true
);
pattern!(
    sides_rx,
    r"\bsides?[ _-]?([xyz])\b|\b([xyz])[ _-]?sides?\b",
    false
);
pattern!(part_number, r"\b(?:part|body)[ _#]?(\d+)\b", false);
pattern!(
    bottom_words,
    r"\b(bottom|base|lower|floor|baseplate)\b",
    false
);
pattern!(top_words, r"\b(top|lid|upper|cover|roof)\b", false);
pattern!(
    side_words,
    r"\bsides?\b|\bside (?:plates|panels|walls)\b|\bwalls\b",
    false
);
pattern!(not_alnum, r"[^a-z0-9]+", false);
pattern!(
    one_hole,
    r"\b(?:the|a|one|its)\s+(?:\w+\s+)?(?:hole|eye|bore|lug)\b(?!s)",
    true
);
pattern!(
    counted,
    r"\b(\d+|one|two|three|four|five|six|eight|ten|twelve)\s+(?:\w+\s+){0,2}(?:holes?|bolts?|screws?|fasteners?)\b",
    true
);
pattern!(
    vague_place,
    r"\b(?:bottom|base|top|lid|side|this|that|these|those)\b",
    false
);
pattern!(here_words, r"\bhere\b|\bth(?:is|ese|at|ose)\b", false);
pattern!(face_here, r"\bface|\bhere\b|\bthis\b", false);
pattern!(bodies_word, r"\bbod(?:y|ies)\b", false);
pattern!(bolted, r"\bbolted\b", false);
pattern!(weld_split, r",|;|\band\b(?=\s+W\d)", false);
pattern!(hole_word, r"\b(hole|eye|bore|lug)\b", false);
pattern!(
    down_words,
    r"\b(down\w*|vertical\w*|gravity direction)\b",
    false
);
pattern!(up_words, r"\bup(?:ward)?s?\b", false);
pattern!(
    spc_words,
    r"\bspc\w*|constrain\w*|clamp\w*|\bfix(?:ed)?\b|support",
    false
);
pattern!(grav_words, r"\bgrav\w*|\bg\b|\d\s*g\b|acceleration", false);

// ------------------------------------------------------------------------------------- text
fn split<'a>(rx: &Regex, text: &'a str) -> Vec<&'a str> {
    let (mut out, mut last) = (Vec::new(), 0);
    for m in rx.find_iter(text).filter_map(Result::ok) {
        out.push(&text[last..m.start()]);
        last = m.end();
    }
    out.push(&text[last..]);
    out
}

fn search<'a>(rx: &Regex, text: &'a str) -> Option<Captures<'a>> {
    rx.captures(text).ok().flatten()
}

fn group<'a>(c: &Captures<'a>, i: usize) -> &'a str {
    c.get(i).map_or("", |m| m.as_str())
}

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `" ".join(text.split())`.
fn joined(text: &str) -> String {
    text.split(space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

/// Port of `asks_of`: the separate asks in a message.
pub fn asks_of(text: String) -> Result<Vec<String>, String> {
    let parts = split(split_rx(), &text)
        .into_iter()
        .map(|p| joined(p).trim_matches(|c| " -*•".contains(c)).to_owned());
    Ok(parts.filter(|p| p.chars().count() > 2).collect())
}

/// `_norm`: lower case, every run of other characters one space.
fn norm(text: &str) -> String {
    not_alnum()
        .replace_all(&lower(text), " ")
        .trim_matches(space)
        .to_owned()
}

/// `f"{v:g}"`.
fn fmt_g(v: f64) -> String {
    g(v, 6)
}

/// `round(v, n)`.
fn round(v: f64, n: usize) -> f64 {
    format!("{v:.n$}").parse().unwrap_or(v)
}

/// `_mm`: a length in millimetres.
fn mm(num: &str, unit: &str) -> R<f64> {
    let per = match lower(unit).as_str() {
        "cm" => 10.0,
        "m" => 1000.0,
        "in" => 25.4,
        _ => 1.0,
    };
    Ok(number(&json!(num))? * per)
}

fn has(list: &str, word: &str) -> bool {
    list.split(' ').any(|w| w == word)
}

// ------------------------------------------------------------------------------------- the bodies
/// Port of `up_axis`: which way is up, by the words' own side axes, else the check's.
pub fn up_axis(facts: Value, words: String) -> Result<String, String> {
    let low = lower(&words);
    let mut named = BTreeSet::new();
    for c in sides_rx().captures_iter(&low).filter_map(Result::ok) {
        named.insert(
            if c.get(1).is_some() {
                group(&c, 1)
            } else {
                group(&c, 2)
            }
            .to_owned(),
        );
    }
    if named.len() == 2 {
        return Ok(["x", "y", "z"]
            .into_iter()
            .find(|a| !named.contains(*a))
            .unwrap_or("z")
            .to_owned());
    }
    let up = Some(at(&facts, "up")?)
        .filter(truthy)
        .map_or(Ok("z".to_owned()), |u| py_str(&u))?;
    let up = lower(&up);
    Ok(if matches!(up.as_str(), "x" | "y" | "z") {
        up
    } else {
        "z".into()
    })
}

/// `_part_of`: the body a face id is on.
fn part_of(face: &str) -> String {
    face.rsplit_once("_Face_")
        .map_or("Part_1".to_owned(), |(b, _)| b.to_owned())
}

/// `v[i]` of a box's list.
fn nth(v: &Value, i: usize) -> R<Value> {
    let kind = type_name(v);
    if !matches!(kind, "list" | "tuple") {
        return Err(format!("TypeError: '{kind}' object is not subscriptable"));
    }
    iterate(v)?
        .into_iter()
        .nth(i)
        .ok_or_else(|| format!("IndexError: {kind} index out of range"))
}

/// `_centre`: the middle of a body's box.
fn centre(b: &Value) -> R<Option<[f64; 3]>> {
    let held = at(b, "box_mm")?;
    if !matches!(type_name(&held), "list" | "tuple") || iterate(&held)?.len() != 2 {
        return Ok(None);
    }
    let mut out = [0.0; 3];
    for (i, x) in out.iter_mut().enumerate() {
        *x = (number(&nth(&nth(&held, 0)?, i)?)? + number(&nth(&nth(&held, 1)?, i)?)?) / 2.0;
    }
    Ok(Some(out))
}

/// `_name_in`: whether words name a body by its CAD name's own words.
fn name_in(name: &str, phrase: &str, loose: bool) -> bool {
    let side = |t: &str| match t {
        "l" | "lh" | "left" => Some("left"),
        "r" | "rh" | "right" => Some("right"),
        _ => None,
    };
    let toks: Vec<String> = norm(name)
        .split(' ')
        .filter(|t| !t.is_empty())
        .map(str::to_owned)
        .collect();
    let core: Vec<&String> = toks
        .iter()
        .filter(|t| {
            t.len() >= 3
                && t.chars().all(|c| c.is_ascii_alphabetic())
                && !has(GENERIC, t)
                && side(t).is_none()
        })
        .collect();
    if core.is_empty() {
        return false;
    }
    let words: BTreeSet<&str> = phrase.split(space).filter(|w| !w.is_empty()).collect();
    let said = |t: &&String| {
        words.contains(t.as_str())
            || words.contains(format!("{t}s").as_str())
            || words.contains(format!("{t}es").as_str())
    };
    let core = if loose {
        &core[core.len() - 1..]
    } else {
        &core[..]
    };
    if !core.iter().all(said) {
        return false;
    }
    let Some(own) = toks.iter().find_map(|t| side(t)) else {
        return true;
    };
    let other = if own == "left" { "right" } else { "left" };
    !(words.contains(other) && !words.contains(own))
}

/// The model's bodies as words name them.
struct Bodies {
    rows: Vec<Value>,
    ids: Vec<String>,
    up: String,
    k: usize,
}

impl Bodies {
    fn new(facts: &Value, words: &str) -> R<Self> {
        let mut rows = Vec::new();
        for b in items(&at(facts, "bodies")?)? {
            if !text_at(&b, "id")?.starts_with("Feature_") {
                rows.push(b);
            }
        }
        let mut ids = Vec::new();
        for b in &rows {
            if !iterate(b)?.contains(&json!("id")) {
                return Err("KeyError: 'id'".into());
            }
            ids.push(py_str(&at(b, "id")?)?);
        }
        let up = up_axis(facts.clone(), words.to_owned())?;
        let k = "xyz".find(&up).unwrap_or(2);
        Ok(Self { rows, ids, up, k })
    }

    /// `by_id[pid]`: the last body with that id.
    fn body(&self, pid: &str) -> Option<&Value> {
        let at_id = self.ids.iter().rposition(|i| i == pid)?;
        self.rows.get(at_id)
    }

    fn along_up(&self, b: &Value) -> R<Option<f64>> {
        Ok(centre(b)?.map(|c| c[self.k]))
    }

    /// The bodies whose middle is known, low to high along up; `across`: only those thin along it.
    fn ranked(&self, across: bool) -> R<Vec<String>> {
        let mut got = Vec::new();
        for (b, id) in self.rows.iter().zip(&self.ids) {
            let thin = text_at(b, "thin_axis")? == self.up;
            if let Some(h) = self.along_up(b)?.filter(|_| thin || !across) {
                got.push((h, id.clone()));
            }
        }
        got.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
        Ok(got.into_iter().map(|(_, id)| id).collect())
    }

    fn bottom(&self) -> R<Vec<String>> {
        let across = self.ranked(true)?;
        let list = if across.is_empty() {
            self.ranked(false)?
        } else {
            across
        };
        Ok(list.into_iter().take(1).collect())
    }

    fn top(&self) -> R<Vec<String>> {
        let across = self.ranked(true)?;
        if across.len() >= 2 {
            return Ok(across[across.len() - 1..].to_vec());
        }
        let ranked = self.ranked(false)?;
        Ok(if ranked.len() >= 2 {
            ranked[ranked.len() - 1..].to_vec()
        } else {
            Vec::new()
        })
    }

    fn sides(&self, axis: &str) -> R<Vec<String>> {
        let ends: Vec<String> = [self.bottom()?, self.top()?].concat();
        let mut out = Vec::new();
        for (b, id) in self.rows.iter().zip(&self.ids) {
            if !ends.contains(id) && (axis.is_empty() || text_at(b, "thin_axis")? == axis) {
                out.push(id.clone());
            }
        }
        Ok(out)
    }

    fn known(&self, pid: &str) -> bool {
        self.ids.iter().any(|i| i == pid)
    }

    /// `named`: the bodies a phrase names.
    fn named(&self, phrase: &str, faces: &[Value]) -> R<Vec<String>> {
        let p = lower(phrase);
        let mut got: Vec<String> = Vec::new();
        if found(this(), &p) {
            for f in faces {
                let pid = part_of(&text_at(f, "id")?);
                if self.known(&pid) && !got.contains(&pid) {
                    got.push(pid);
                }
            }
            if !got.is_empty() {
                return Ok(got);
            }
        }
        let np = norm(&p);
        for (b, id) in self.rows.iter().zip(&self.ids) {
            let name = norm(&text_at(b, "name")?);
            if name.chars().count() > 2
                && found(
                    &compile(&translate(
                        &format!(r"\b{}\b", fancy_regex::escape(&name)),
                        false,
                    )),
                    &np,
                )
            {
                got.push(id.clone());
            }
        }
        let name_of = |pid: &String| text_at(self.body(pid).unwrap_or(&Value::Null), "name");
        let mut more = Vec::new();
        for pid in &self.ids {
            if !got.contains(pid) && name_in(&name_of(pid)?, &np, false) {
                more.push(pid.clone());
            }
        }
        got.extend(more);
        if got.is_empty() {
            for pid in &self.ids {
                if name_in(&name_of(pid)?, &np, true) {
                    got.push(pid.clone());
                }
            }
        }
        for c in part_number().captures_iter(&p).filter_map(Result::ok) {
            let pid = format!("Part_{}", group(&c, 1));
            if self.known(&pid) && !got.contains(&pid) {
                got.push(pid);
            }
        }
        if !got.is_empty() {
            return Ok(got);
        }
        if found(bottom_words(), &p) {
            got.extend(self.bottom()?);
        }
        if found(top_words(), &p) {
            for x in self.top()? {
                if !got.contains(&x) {
                    got.push(x);
                }
            }
        }
        if let Some(c) = search(sides_rx(), &p) {
            let axis = if c.get(1).is_some() {
                group(&c, 1)
            } else {
                group(&c, 2)
            };
            for x in self.sides(axis)? {
                if !got.contains(&x) {
                    got.push(x);
                }
            }
        } else if found(side_words(), &p) && got.is_empty() {
            got.extend(self.sides("")?);
        }
        Ok(got)
    }
}

// ------------------------------------------------------------------------------------- the spec
type Spec = Map<String, Value>;

fn bodies_of(spec: &mut Spec) -> &mut Map<String, Value> {
    spec.entry("bodies")
        .or_insert_with(|| json!({}))
        .as_object_mut()
        // INFALLIBLE: `empty()` makes the bodies a dict and every write here keeps them one
        .expect("the spec's bodies are a dict")
}

/// `spec["bodies"].get(pid) or {}`, read.
fn body_row(spec: &Spec, pid: &str) -> Value {
    spec["bodies"]
        .get(pid)
        .cloned()
        .filter(truthy)
        .unwrap_or_else(|| json!({}))
}

/// `_set`.
fn set(spec: &mut Spec, ids: &[String], key: &str, value: &Value) {
    for pid in ids {
        let row = bodies_of(spec)
            .entry(pid.clone())
            .or_insert_with(|| json!({}));
        row[key] = value.clone();
    }
}

/// `_treat`: a body's treatment; an element order said for its old one goes with it; a body left out stays out.
fn treat(spec: &mut Spec, named: &[String], ids: &[String], treatment: &str) {
    for pid in ids {
        if body_row(spec, pid)["treatment"] == "leave_out" && !named.contains(pid) {
            continue;
        }
        let row = bodies_of(spec)
            .entry(pid.clone())
            .or_insert_with(|| json!({}));
        let held = row.get("treatment").cloned().unwrap_or_default();
        if !held.is_null() && held != treatment {
            row.as_object_mut().map(|r| r.shift_remove("element_order"));
        }
        row["treatment"] = json!(treatment);
    }
}

fn said(text: &str, applied: &str, status: &str, why: &str) -> Value {
    json!({"text": text, "applied_as": applied, "status": status, "why": why})
}

/// `_names`: each body the spec speaks of keeps its plain name.
fn names(spec: &mut Spec, b: &Bodies) -> R<()> {
    let (bottom, top) = (b.bottom()?, b.top()?);
    for (row, pid) in b.rows.iter().zip(&b.ids) {
        if !spec["bodies"]
            .as_object()
            .is_some_and(|m| m.contains_key(pid))
        {
            continue;
        }
        let own = b.body(pid).unwrap_or(row);
        let cad = text_at(own, "name")?;
        let name = if !cad.is_empty() {
            cad
        } else if bottom.contains(pid) {
            "Bottom plate".into()
        } else if top.contains(pid) {
            "Top plate".into()
        } else {
            let axis = text_at(own, "thin_axis")?.to_uppercase();
            let mut sign = "";
            if let (Some(k), Some(c)) =
                (axis.chars().next().map(|_| "XYZ".find(&axis)), centre(own)?)
            {
                let k = k.ok_or("ValueError: substring not found")?;
                let mut mids = Vec::new();
                for o in &b.ids {
                    mids.extend(centre(b.body(o).unwrap_or(&Value::Null))?);
                }
                let mid = mids.iter().map(|m| m[k]).sum::<f64>() / mids.len().max(1) as f64;
                sign = if c[k] >= mid { "+" } else { "−" };
            }
            if axis.is_empty() {
                pid.clone()
            } else {
                format!("Side {axis}{sign}")
            }
        };
        let row = bodies_of(spec).get_mut(pid).and_then(Value::as_object_mut);
        if let Some(row) = row {
            row.entry("name").or_insert(json!(name));
        }
    }
    Ok(())
}

/// `_list`: the bodies in words.
fn list(ids: &[String], spec: &mut Spec, b: &Bodies) -> R<String> {
    if ids.len() == b.ids.len() && ids.len() > 1 {
        return Ok("all parts".into());
    }
    names(spec, b)?;
    let mut said = Vec::new();
    for i in ids {
        let name = body_row(spec, i)["name"].clone();
        said.push(if truthy(&name) {
            py_str(&name)?
        } else {
            i.clone()
        });
    }
    Ok(if said.is_empty() {
        "nothing".into()
    } else {
        said.join(", ")
    })
}

/// `_place_words`: a place in words.
fn place_words(place: &str, spec: &mut Spec, b: &Bodies) -> R<String> {
    for (row, pid) in b.rows.iter().zip(&b.ids) {
        for h in items(&at(row, "holes")?)? {
            if py_str(&at(&h, "id")?)? == place {
                let name = at(&h, "name")?;
                let name = if truthy(&name) {
                    py_str(&name)?
                } else {
                    place.to_owned()
                };
                return Ok(format!(
                    "{name} on {}",
                    list(std::slice::from_ref(pid), spec, b)?
                ));
            }
        }
    }
    if b.known(place) {
        return list(&[place.to_owned()], spec, b);
    }
    Ok(if place.is_empty() {
        "the part".into()
    } else {
        place.to_owned()
    })
}

/// `_text_of`.
fn text_of(ask: &str) -> String {
    if ask.chars().count() <= 60 {
        return ask.to_owned();
    }
    let head: String = ask.chars().take(57).collect();
    format!("{}…", head.trim_end_matches(space))
}

/// The holes of these bodies that carry an id.
fn holes_of(b: &Bodies, ids: &[String]) -> R<Vec<Value>> {
    let mut out = Vec::new();
    for pid in ids {
        let body = b.body(pid).cloned().unwrap_or_else(|| json!({}));
        for h in items(&at(&body, "holes")?)? {
            if truthy(&at(&h, "id")?) {
                out.push(h);
            }
        }
    }
    Ok(out)
}

fn count(h: &Value) -> R<i128> {
    let n = Some(at(h, "count")?).filter(truthy).unwrap_or(json!(0));
    Ok(i128::try_from(py_int(&n)?).unwrap_or(i128::MAX))
}

/// `_named_hole`: the one hole group whose own name's words the ask uses, else "".
fn named_hole(groups: &[Value], ask: &str) -> R<String> {
    let words: BTreeSet<String> = norm(ask)
        .split(' ')
        .filter(|w| !w.is_empty())
        .map(str::to_owned)
        .collect();
    let mut hits = Vec::new();
    for h in groups {
        let name = norm(&text_at(h, "name")?);
        let own = name.split(' ').filter(|t| {
            t.len() >= 3 && t.chars().all(|c| c.is_ascii_alphabetic()) && !has(HOLE_WORDS, t)
        });
        if own.into_iter().any(|t| words.contains(t)) {
            hits.push(h);
        }
    }
    Ok(match hits.as_slice() {
        [one] => py_str(&at(one, "id")?)?,
        _ => String::new(),
    })
}

/// `_hole_group`: the hole group of these bodies the words mean, "" when they have none.
fn hole_group(b: &Bodies, ids: &[String], ask: &str) -> R<String> {
    let groups = holes_of(b, ids)?;
    if groups.is_empty() {
        return Ok(String::new());
    }
    let by_name = named_hole(&groups, ask)?;
    if !by_name.is_empty() {
        return Ok(by_name);
    }
    if found(one_hole(), ask) {
        let mut one = Vec::new();
        for h in &groups {
            if count(h)? == 1 {
                one.push(h);
            }
        }
        if let [only] = one.as_slice() {
            return py_str(&at(only, "id")?);
        }
    }
    let n = search(counted(), ask).map(|c| {
        let said = group(&c, 1);
        let word = NUMWORDS
            .iter()
            .find(|(w, _)| *w == lower(said))
            .map(|(_, n)| i128::from(*n));
        word.map_or_else(
            || py_int(&json!(said)).map(|n| i128::try_from(n).unwrap_or(i128::MAX)),
            Ok,
        )
    });
    let n = n.transpose()?;
    let mut best: Option<(&Value, i128)> = None;
    for h in &groups {
        let c = count(h)?;
        if n == Some(c) {
            return py_str(&at(h, "id")?);
        }
        if best.is_none_or(|(_, b)| c > b) {
            best = Some((h, c));
        }
    }
    py_str(&at(best.map_or(&Value::Null, |(h, _)| h), "id")?)
}

/// `_ring_of`: the body's biggest hole group on a circle.
fn ring_of(body: &Value) -> R<Option<Value>> {
    let mut best: Option<(Value, i128)> = None;
    for h in items(&at(body, "holes")?)? {
        if truthy(&at(&h, "ring")?) {
            let c = count(&h)?;
            if best.as_ref().is_none_or(|(_, b)| c > *b) {
                best = Some((h, c));
            }
        }
    }
    Ok(best.map(|(h, _)| h))
}

/// `_deck_view`: the deck-only parts of a draft.
fn deck_view(spec: &Spec) -> Vec<(String, Value)> {
    let get = |k: &str| {
        spec.get(k)
            .cloned()
            .filter(truthy)
            .unwrap_or_else(|| json!([]))
    };
    let opts = spec
        .get("options")
        .cloned()
        .filter(truthy)
        .unwrap_or_else(|| json!({}));
    let mut out = vec![
        ("connections".to_owned(), get("connections")),
        ("constraints".to_owned(), get("constraints")),
        ("loads".to_owned(), get("loads")),
        ("analysis".to_owned(), get("analysis")),
    ];
    for k in ["modes", "freq_max_hz"] {
        out.push((
            format!("options.{k}"),
            opts.get(k).cloned().unwrap_or_default(),
        ));
    }
    for (k, row) in spec["bodies"].as_object().into_iter().flatten() {
        out.push((
            format!("bodies.{k}.material"),
            row.get("material").cloned().unwrap_or_default(),
        ));
    }
    out
}

/// `_deck_gap`: why what one ask set is not all in the solver file.
fn deck_gap(before: &[(String, Value)], spec: &Spec) -> R<String> {
    let whole = Value::Object(spec.clone());
    let mut pieces = Vec::new();
    for (path, v) in deck_view(spec) {
        let was = before
            .iter()
            .find(|(p, _)| *p == path)
            .map_or(Value::Null, |(_, v)| v.clone());
        if was != v {
            let value = get_at(whole.clone(), path.clone())?;
            pieces.extend(asked_of_file(path, value, Some(whole.clone()))?);
        }
    }
    not_in_file(pieces, Some(whole))
}

/// `_to_system`: words addressed to the system.
fn to_system_said(ask: &str) -> bool {
    found(to_system(), ask) || found(directive(), ask)
}

/// `_asks_something`: a clause that asks something of the model, not plain description nor the purpose alone.
fn asks_something(ask: &str) -> bool {
    if !(found(asky(), ask) && ask.split(space).filter(|w| !w.is_empty()).count() >= 3) {
        return false;
    }
    !(found(purpose(), ask) && !found(other_ask(), ask))
}

/// `_names_a_place`: a size's words put it at a named place other than the whole.
fn names_a_place(ask: &str) -> R<bool> {
    if says_whole_mesh(json!(ask))? || found(all(), ask) {
        return Ok(false);
    }
    for c in place_at().captures_iter(ask).filter_map(Result::ok) {
        let w: Vec<String> = lower(group(&c, 1))
            .split(space)
            .filter(|w| !w.is_empty())
            .map(str::to_owned)
            .collect();
        if let (Some(first), Some(last)) = (w.first(), w.last())
            && !has(WHOLE_NOUNS, first)
            && !has(WHOLE_NOUNS, last)
        {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `_places(facts, spec)` over Values: the hole groups the spec's constraints and joins point at, with their faces and
/// centres - for any spec Python reads (brief-spec-rs's model reading too).
pub fn places_of(facts: &Value, spec: &Value) -> R<Value> {
    let mut wanted: Vec<Value> = Vec::new();
    for c in items(&at(spec, "constraints")?)? {
        let place = turn_rs::port::str_or_empty(&at(&c, "at")?)?;
        wanted.push(json!(
            place
                .split_once(':')
                .map_or(place.as_str(), |(_, rest)| rest)
        ));
    }
    for c in items(&at(spec, "connections")?)? {
        for x in items(&at(&c, "between")?)? {
            turn_rs::port::dicts::hashable(&x)?;
            wanted.push(x);
        }
    }
    let wants = |id: &str| wanted.iter().any(|w| w.as_str() == Some(id));
    let mut out = Map::new();
    for b in items(&at(facts, "bodies")?)? {
        for h in items(&at(&b, "holes")?)? {
            if wants(&py_str(&at(&h, "id")?)?) || wants(&py_str(&at(&b, "id")?)?) {
                let own = turn_rs::port::dicts::items_of(&h).unwrap_or_default();
                let one = |k: &str| own.iter().find(|p| p.0.as_str() == Some(k));
                let keys =
                    "name count diameter_mm ring ring_diameter_mm centre_mm centres_mm faces";
                let kept = keys
                    .split(' ')
                    .filter_map(|k| one(k).map(|p| (k.to_owned(), p.1.clone())));
                let mut kept: Map<String, Value> = kept.collect();
                let Some((_, id)) = own.iter().find(|p| p.0.as_str() == Some("id")) else {
                    return Err("KeyError: 'id'".into());
                };
                kept.insert("part".into(), json!(py_str(&at(&b, "id")?)?));
                out.insert(py_str(id)?, Value::Object(kept));
            }
        }
    }
    Ok(Value::Object(out))
}

/// `_shell_with_kept_solid`: (the bodies to shell, the bodies kept solid) of a shell ask that keeps part of it solid.
fn shell_with_kept_solid(
    head: &str,
    faces: &[Value],
    b: &Bodies,
) -> R<Option<(Vec<String>, Vec<String>)>> {
    let clauses: Vec<&str> = split(clauses(), head)
        .into_iter()
        .filter(|c| !c.trim_matches(space).is_empty())
        .collect();
    let solid_said: Vec<&&str> = clauses.iter().filter(|c| found(solid(), c)).collect();
    let shell_said: Vec<&&str> = clauses
        .iter()
        .filter(|c| found(shell(), c) && !found(solid(), c))
        .collect();
    if solid_said.is_empty() || shell_said.is_empty() {
        return Ok(None);
    }
    let mut kept: Vec<String> = Vec::new();
    for c in solid_said {
        let named = b.named(c, faces)?;
        if !(kept_solid_clause(c) || (!named.is_empty() && !found(shell(), c))) {
            return Ok(None);
        }
        let new: Vec<String> = named.into_iter().filter(|p| !kept.contains(p)).collect();
        kept.extend(new);
    }
    let mut asked = Vec::new();
    for c in shell_said {
        asked.extend(b.named(c, faces)?);
    }
    let pool = if asked.is_empty() {
        b.ids.clone()
    } else {
        asked
    };
    let shell_ids = pool.into_iter().filter(|p| !kept.contains(p)).collect();
    Ok(Some((shell_ids, kept)))
}

// ------------------------------------------------------------------------------------- joins
const FORCE_UNIT: [(&str, f64); 4] = [
    ("n", 1.0),
    ("kn", 1000.0),
    ("lbf", 4.4482216),
    ("kip", 4448.2216),
];

/// Python's hash: a list, dict or set has none.
fn hashable(v: &Value) -> R<()> {
    match type_name(v) {
        k @ ("list" | "dict" | "set") => Err(format!("TypeError: unhashable type: '{k}'")),
        _ => Ok(()),
    }
}

/// `a < b` as Python orders the values a pair can hold.
fn py_lt(a: &Value, b: &Value) -> R<bool> {
    let num = |v: &Value| matches!(type_name(v), "int" | "float" | "bool");
    let (ka, kb) = (type_name(a), type_name(b));
    match (a, b) {
        (Value::String(x), Value::String(y)) => Ok(x < y),
        _ if num(a) && num(b) => Ok(number(a)? < number(b)?),
        _ if ka == kb && matches!(ka, "list" | "tuple") => {
            let (x, y) = (iterate(a)?, iterate(b)?);
            for (p, q) in x.iter().zip(&y) {
                if !equal(p, q) {
                    return py_lt(p, q);
                }
            }
            Ok(x.len() < y.len())
        }
        _ => Err(format!(
            "TypeError: '<' not supported between instances of '{ka}' and '{kb}'"
        )),
    }
}

/// `tuple(sorted(pair))`, hashed as a set member is.
fn key(pair: &[Value]) -> R<Vec<Value>> {
    let mut v = pair.to_vec();
    if v.len() == 2 && py_lt(&v[1], &v[0])? {
        v.swap(0, 1);
    }
    for x in &v {
        hashable(x)?;
    }
    Ok(v)
}

/// `{tuple(sorted(c["between"])) for c in spec["connections"]}`.
fn have(spec: &Spec) -> R<Vec<Vec<Value>>> {
    let mut out = Vec::new();
    for c in spec["connections"].as_array().into_iter().flatten() {
        out.push(key(&iterate(&c["between"])?)?);
    }
    Ok(out)
}

fn has_key(have: &[Vec<Value>], k: &[Value]) -> bool {
    have.iter()
        .any(|h| h.len() == k.len() && h.iter().zip(k).all(|(x, y)| equal(x, y)))
}

/// `a in s` for a set of body ids.
fn member(v: &Value, ids: &[String]) -> R<bool> {
    hashable(v)?;
    Ok(v.as_str().is_some_and(|s| ids.iter().any(|i| i == s)))
}

/// `_touching`: the pairs of these bodies that touch.
fn touching(ids: &[String], neighbours: &[[Value; 2]]) -> R<Vec<[Value; 2]>> {
    let mut out = Vec::new();
    for [a, b] in neighbours {
        if member(a, ids)? && member(b, ids)? && a != b {
            out.push([a.clone(), b.clone()]);
        }
    }
    Ok(out)
}

fn join_row(kind: &str, a: &Value, b: &Value, element: Option<&str>) -> Value {
    let at = if kind == "bolt" {
        json!("holes")
    } else {
        Value::Null
    };
    json!({"kind": kind, "between": [a, b], "at": at, "element": element, "stiffness": null})
}

fn push(spec: &mut Spec, key: &str, row: Value) {
    if let Some(all) = spec.get_mut(key).and_then(Value::as_array_mut) {
        all.push(row);
    }
}

/// `sorted({x for p in pairs for x in p})`.
fn sorted_set(pairs: &[[Value; 2]]) -> R<Vec<Value>> {
    let mut got: Vec<Value> = Vec::new();
    for x in pairs.iter().flatten() {
        hashable(x)?;
        if !got.iter().any(|y| equal(x, y)) {
            got.push(x.clone());
        }
    }
    let mut out: Vec<Value> = Vec::new();
    for x in got {
        let mut i = out.len();
        while i > 0 && py_lt(&x, &out[i - 1])? {
            i -= 1;
        }
        out.insert(i, x);
    }
    Ok(out)
}

// ------------------------------------------------------------------------------------- the rules
/// What the asks share as they are read.
#[derive(Default)]
struct Read {
    question: String,
    /// A weld's label ("W3") -> the parts its words name.
    welds: Vec<(String, Vec<String>)>,
    welded: usize,
    bond_all: bool,
}

/// Port of `rules_read`: the draft by fixed word rules.
pub fn rules_read(words: Value, facts: Value) -> Result<Value, String> {
    let words = iterate(&words)?;
    let mut spec = match empty()? {
        Value::Object(m) => m,
        _ => Map::new(),
    };
    let mut texts = Vec::new();
    for w in &words {
        texts.push(text_at(w, "text")?);
    }
    let b = Bodies::new(&facts, &texts.join(" "))?;
    let mut shell_asked = false;
    for w in &words {
        if mesh_as_of_data(text_at(w, "text")?)?["value"] == "shell" {
            shell_asked = true;
            break;
        }
    }
    let mut neighbours = Vec::new();
    for p in items(&at(&facts, "neighbours")?)? {
        if !matches!(
            type_name(&p),
            "str" | "list" | "tuple" | "dict" | "set" | "bytes"
        ) {
            return Err(format!(
                "TypeError: object of type '{}' has no len()",
                type_name(&p)
            ));
        }
        if let [x, y] = iterate(&p)?.as_slice() {
            neighbours.push([x.clone(), y.clone()]);
        }
    }
    let mut st = Read::default();
    for w in &words {
        let faces = items(&at(w, "faces")?)?;
        for ask in asks_of(text_at(w, "text")?)? {
            if found(header(), &ask) || to_system_said(&ask) {
                continue;
            }
            one_ask(
                &ask,
                &faces,
                &mut spec,
                &b,
                &mut st,
                &neighbours,
                shell_asked,
            )?;
        }
    }
    if st.bond_all && st.welded == 0 {
        let mut kept: Vec<String> = Vec::new();
        for pid in &b.ids {
            if body_row(&spec, pid)["treatment"] != "leave_out" && !kept.contains(pid) {
                kept.push(pid.clone());
            }
        }
        kept.sort();
        let held = have(&spec)?;
        for [x, y] in touching(&kept, &neighbours)? {
            if !has_key(&held, &key(&[x.clone(), y.clone()])?) {
                push(&mut spec, "connections", join_row("bonded", &x, &y, None));
            }
        }
    }
    let out: Vec<String> = b
        .ids
        .iter()
        .filter(|p| body_row(&spec, p)["treatment"] == "leave_out")
        .cloned()
        .collect();
    let mut joins = Vec::new();
    for c in spec["connections"].as_array().cloned().unwrap_or_default() {
        let mut cut = false;
        for x in iterate(&c["between"])? {
            cut = member(&x, &out)? || cut;
        }
        if !cut {
            joins.push(c);
        }
    }
    spec.insert("connections".into(), json!(joins));
    let asked = spec["analysis"].as_array().cloned().unwrap_or_default();
    let order: Vec<&str> = ANALYSES
        .into_iter()
        .filter(|x| asked.contains(&json!(x)))
        .collect();
    spec.insert("analysis".into(), json!(order));
    names(&mut spec, &b)?;
    let places = match places_of(&facts, &Value::Object(spec.clone()))? {
        Value::Object(m) => m,
        _ => Map::new(),
    };
    if !places.is_empty() {
        spec.insert("places".into(), Value::Object(places));
    }
    spec.insert("question".into(), json!(st.question));
    Ok(Value::Object(spec))
}

/// `question = question or ...`.
fn ask_once(st: &mut Read, question: String) {
    if st.question.is_empty() {
        st.question = question;
    }
}

/// One ask read into the spec, and told in `said`.
fn one_ask(
    ask: &str,
    faces: &[Value],
    spec: &mut Spec,
    b: &Bodies,
    st: &mut Read,
    neighbours: &[[Value; 2]],
    shell_asked: bool,
) -> R<()> {
    let mut done: Vec<String> = Vec::new();
    let mut next_best = String::new();
    let deck_before = deck_view(spec);
    let low = lower(ask);
    let low = low.as_str();
    let named_now = b.named(ask, faces)?;
    let (mut head, mut exc) = (ask, "");
    if let Some(m) = except().find(ask).ok().flatten()
        && !found(only(), &ask[m.end()..])
    {
        (head, exc) = (&ask[..m.start()], &ask[m.end()..]);
    }
    let in_head = b.named(head, faces)?;
    let target = if !in_head.is_empty() {
        in_head
    } else if found(all(), head) || b.named(ask, faces)?.is_empty() {
        b.ids.clone()
    } else {
        Vec::new()
    };
    let exc_ids = if exc.is_empty() {
        Vec::new()
    } else {
        b.named(exc, faces)?
    };
    let named_any = !b.named(ask, faces)?.is_empty();
    let wants_hex = found(hex(), ask);
    let shell_w = found(shell(), head);
    let solid_w = found(solid(), head) || (wants_hex && exc.is_empty());
    let hexed = |h: bool| if h { "solid_hex" } else { "solid" };
    let or_all = |ids: Vec<String>| if ids.is_empty() { b.ids.clone() } else { ids };
    if found(vague_place(), low) && !named_any && (shell_w || solid_w || found(leave(), ask)) {
        ask_once(
            st,
            format!(
                "Which part do you mean by \"{}\"? A click on it on the model says which.",
                text_of(ask)
            ),
        );
        push(
            spec,
            "said",
            said(
                ask,
                "",
                "next_best",
                "the part these words name was not found - asked",
            ),
        );
        return Ok(());
    }
    if !exc.is_empty() && !exc_ids.is_empty() {
        let rest: Vec<String> = or_all(target.clone())
            .into_iter()
            .filter(|p| !exc_ids.contains(p))
            .collect();
        let exc_solid = found(solid(), exc) || !found(shell(), exc);
        if shell_w && !solid_w {
            treat(spec, &named_now, &rest, "shell");
            let kind = if found(hex(), exc) {
                "solid_hex"
            } else if exc_solid {
                "solid"
            } else {
                "shell"
            };
            treat(spec, &named_now, &exc_ids, kind);
            let (r, e) = (list(&rest, spec, b)?, list(&exc_ids, spec, b)?);
            let kept = if found(hex(), exc) {
                "solid (hex)"
            } else {
                "solid"
            };
            done.push(format!("{r} as shells; {e} kept {kept}"));
        } else if solid_w && !shell_w {
            treat(spec, &named_now, &rest, hexed(wants_hex));
            treat(
                spec,
                &named_now,
                &exc_ids,
                if found(shell(), exc) {
                    "shell"
                } else {
                    "solid"
                },
            );
            done.push(format!("{} solid", list(&rest, spec, b)?));
        } else if (found(all(), head) || found(rest_rx(), head))
            && (found(shell(), exc) || found(solid(), exc))
        {
            let as_shell = found(shell(), exc) && !found(solid(), exc);
            treat(
                spec,
                &named_now,
                &rest,
                if as_shell { "shell" } else { "solid" },
            );
            treat(
                spec,
                &named_now,
                &exc_ids,
                if as_shell { "solid" } else { "shell" },
            );
            let (r, e) = (list(&rest, spec, b)?, list(&exc_ids, spec, b)?);
            done.push(if as_shell {
                format!("{r} as shells; {e} kept solid")
            } else {
                format!("{r} as solid; {e} as a shell")
            });
        }
    } else if found(leave(), ask) && named_any {
        let ids = b.named(ask, faces)?;
        treat(spec, &named_now, &ids, "leave_out");
        done.push(format!("{} left out of the mesh", list(&ids, spec, b)?));
    } else if let Some((shell_ids, kept_ids)) = if shell_w && solid_w {
        shell_with_kept_solid(head, faces, b)?
    } else {
        None
    } {
        let mut picked_in = Vec::new();
        for f in faces.iter().filter(|f| is_mapping(f)) {
            picked_in.push(part_of(&text_at(f, "id")?));
        }
        if shell_ids.is_empty()
            && !kept_ids.is_empty()
            && kept_ids.iter().all(|k| picked_in.contains(k))
        {
            treat(spec, &named_now, &kept_ids, "shell");
            let applied = format!(
                "{} as a shell; {KEPT_THICK_WORDS}",
                list(&kept_ids, spec, b)?
            );
            push(
                spec,
                "said",
                said(ask, &applied, "next_best", PICKED_REGION_WHY),
            );
            return Ok(());
        }
        treat(spec, &named_now, &shell_ids, "shell");
        let hexed_kept = !kept_ids.is_empty() && wants_hex;
        treat(spec, &named_now, &kept_ids, hexed(hexed_kept));
        if kept_ids.is_empty() {
            done.push(format!(
                "{} as shells; {KEPT_THICK_WORDS}",
                list(&shell_ids, spec, b)?
            ));
        } else {
            let (s, k) = (list(&shell_ids, spec, b)?, list(&kept_ids, spec, b)?);
            done.push(format!(
                "{s} as shells; {k} kept {}",
                if hexed_kept { "solid (hex)" } else { "solid" }
            ));
        }
    } else if shell_w
        && !solid_w
        && named_any
        && found(only(), head)
        && let rest = {
            let n = b.named(ask, faces)?;
            b.ids
                .iter()
                .filter(|p| !n.contains(p))
                .cloned()
                .collect::<Vec<_>>()
        }
        && !rest.is_empty()
    {
        let ids = b.named(ask, faces)?;
        treat(spec, &named_now, &ids, "shell");
        treat(spec, &named_now, &rest, "solid");
        let (i, r) = (list(&ids, spec, b)?, list(&rest, spec, b)?);
        done.push(format!("{i} as shells; {r} solid"));
    } else if shell_w && !solid_w {
        let ids = or_all(target.clone());
        treat(spec, &named_now, &ids, "shell");
        done.push(format!("{} as shells", list(&ids, spec, b)?));
    } else if solid_w && !shell_w && !named_any && shell_asked && kept_solid_clause(head) {
        let mut rest = Vec::new();
        if found(rest_rx(), head) {
            let set = treatments(Some(Value::Object(spec.clone())))?;
            rest = b
                .ids
                .iter()
                .filter(|p| !set.as_object().is_some_and(|m| m.contains_key(*p)))
                .cloned()
                .collect();
        }
        if rest.is_empty() {
            done.push(KEPT_THICK_WORDS.into());
        } else {
            treat(spec, &named_now, &rest, hexed(wants_hex));
            done.push(format!("{} kept solid", list(&rest, spec, b)?));
        }
    } else if solid_w && (!target.is_empty() || named_any) {
        let n = b.named(ask, faces)?;
        let ids = if n.is_empty() { target.clone() } else { n };
        treat(spec, &named_now, &ids, hexed(wants_hex));
        let more = if wants_hex {
            " (hex where it can be)"
        } else {
            ""
        };
        done.push(format!("{} as a 3D solid{more}", list(&ids, spec, b)?));
    }
    let order_ids: Vec<String> = if shell_w || solid_w {
        or_all(target.clone())
            .into_iter()
            .filter(|p| !exc_ids.contains(p))
            .collect()
    } else {
        or_all(b.named(ask, faces)?)
    };
    if found(first(), ask) {
        set(spec, &order_ids, "element_order", &json!(1));
        done.push("first-order elements".into());
    } else if found(second(), ask) {
        set(spec, &order_ids, "element_order", &json!(2));
        done.push("second-order elements".into());
    }
    if found(quads(), ask) && (shell_w || low.contains("shell") || low.contains("element")) {
        spec.insert("shell_elements".into(), json!("quads"));
        done.push("quads".into());
    } else if found(trias(), ask) && (shell_w || low.contains("element")) {
        spec.insert("shell_elements".into(), json!("triangles"));
        done.push("triangles".into());
    }
    if let Some(m) = materials().find(ask).ok().flatten() {
        let ids = if named_any && !found(all(), ask) {
            b.named(ask, faces)?
        } else {
            b.ids.clone()
        };
        set(
            spec,
            &ids,
            "material",
            &json!(material_of(json!(m.as_str()))?),
        );
        let key = material_of(json!(m.as_str()))?.unwrap_or_default();
        let words = MATERIAL_WORDS
            .iter()
            .find(|(k, _)| *k == key)
            .map_or(m.as_str(), |(_, w)| *w);
        done.push(format!("material {words}"));
    }
    if let Some(c) = search(thick(), ask) {
        let (num, unit) = if c.get(1).is_some() {
            (group(&c, 1), group(&c, 2))
        } else {
            (group(&c, 3), group(&c, 4))
        };
        let v = mm(num, unit)?;
        let ids = or_all(b.named(ask, faces)?);
        set(spec, &ids, "thickness_mm", &json!(round(v, 4)));
        done.push(format!("{} mm thick", fmt_g(v)));
    }
    let sz = sizes(ask, low, faces, spec, b, st, &mut done, &mut next_best)?;
    bolts(
        ask,
        low,
        faces,
        spec,
        b,
        st,
        neighbours,
        &mut done,
        &mut next_best,
    )?;
    welds(ask, faces, spec, b, st, neighbours, &mut done)?;
    force(ask, low, faces, spec, b, &mut done, &mut next_best)?;
    if let Some(c) = search(refine(), ask).filter(|_| !sz) {
        let v = round(mm(group(&c, 1), group(&c, 2))?, 4);
        let label = search(weld_label(), ask).map(|l| group(&l, 1).to_owned());
        let n = b.named(ask, faces)?;
        let ids = if !n.is_empty() {
            n
        } else {
            let up = label.as_ref().map(|l| l.to_uppercase());
            up.and_then(|l| {
                st.welds
                    .iter()
                    .find(|(k, _)| *k == l)
                    .map(|(_, ids)| ids.clone())
            })
            .unwrap_or_default()
        };
        if ids.is_empty() {
            next_best = "the place for this size was not found - click it on the model".into();
            ask_once(
                st,
                format!(
                    "Where should the {} mm elements go? Click it on the model.",
                    fmt_g(v)
                ),
            );
            done.push(format!("{} mm elements, at the place you click", fmt_g(v)));
        } else {
            set(spec, &ids, "size_mm", &json!(v));
            done.push(format!(
                "{} mm elements on {}",
                fmt_g(v),
                list(&ids, spec, b)?
            ));
            if let Some(l) = label {
                next_best = format!(
                    "the weld line {l} is not a place of its own yet: the parts it joins get the size"
                );
            }
        }
    }
    if found(thermal(), ask)
        && !spec["analysis"]
            .as_array()
            .is_some_and(|a| a.contains(&json!("thermal")))
    {
        push(spec, "analysis", json!("thermal"));
        done.push("thermal analysis".into());
    }
    if found(spc(), ask) && found(spc_words(), low) {
        support(ask, faces, spec, b, &mut done)?;
    }
    for (kind, rx) in [
        ("modal", modal()),
        ("static", static_rx()),
        ("buckling", buckling()),
    ] {
        if found(rx, ask)
            && !spec["analysis"]
                .as_array()
                .is_some_and(|a| a.contains(&json!(kind)))
        {
            push(spec, "analysis", json!(kind));
            done.push(format!("{kind} analysis"));
        }
    }
    if found(grav(), ask) && found(grav_words(), low) {
        let gv = match search(g_value(), ask) {
            Some(c) => number(&json!(group(&c, 1)))?,
            None => 1.0,
        };
        let mut axes: Vec<String> = Vec::new();
        if !found(each_axis(), ask) {
            for c in axis_list().captures_iter(ask).filter_map(Result::ok) {
                let a = lower(group(&c, 1));
                if !axes.contains(&a) {
                    axes.push(a);
                }
            }
            axes.sort();
        }
        if axes.is_empty() {
            axes = vec!["x".into(), "y".into(), "z".into()];
        }
        let kept: Vec<Value> = spec["loads"]
            .as_array()
            .cloned()
            .unwrap_or_default()
            .into_iter()
            .filter(|x| x.get("kind") != Some(&json!("grav")))
            .collect();
        spec.insert("loads".into(), json!(kept));
        let many = axes.len() > 1;
        push(
            spec,
            "loads",
            json!({"kind": "grav", "g": gv, "axes": axes, "separate_subcases": many}),
        );
        let up: Vec<String> = axes.iter().map(|a| a.to_uppercase()).collect();
        done.push(format!(
            "gravity {} g in {}{}",
            fmt_g(gv),
            up.join(", "),
            if many { ", one subcase each" } else { "" }
        ));
    }
    for t in read_options(ask.to_owned())? {
        let [k, value, told] = iterate(&t)?
            .try_into()
            .map_err(|_| "ValueError: not enough values to unpack")?;
        let k = py_str(&k)?;
        if let Some(options) = spec
            .entry("options")
            .or_insert_with(|| json!({}))
            .as_object_mut()
        {
            options.insert(k.clone(), value);
        }
        done.push(py_str(&told)?);
        if k == "elements_across" && next_best.is_empty() {
            next_best = ACROSS_WHY.into();
        }
    }
    if next_best.is_empty() && !done.is_empty() {
        next_best = deck_gap(&deck_before, spec)?;
    }
    let row = match (done.is_empty(), next_best.is_empty()) {
        (false, false) => Some(said(ask, &done.join("; "), "next_best", &next_best)),
        (true, false) => Some(said(ask, "", "next_best", &next_best)),
        (false, true) => Some(said(ask, &done.join("; "), "applied", "")),
        (true, true) => asks_something(ask).then(|| said(ask, "", "not_possible", NO_SETTING_WHY)),
    };
    if let Some(row) = row {
        push(spec, "said", row);
    }
    Ok(())
}

/// The sizes one ask sets: on picked faces, on the bodies it names, or waiting for a click. Whether it set one.
#[expect(
    clippy::too_many_arguments,
    reason = "the ask's own state, as the Python's one function shares it"
)]
fn sizes(
    ask: &str,
    low: &str,
    faces: &[Value],
    spec: &mut Spec,
    b: &Bodies,
    st: &mut Read,
    done: &mut Vec<String>,
    next_best: &mut String,
) -> R<bool> {
    let mut sz_text = ask.to_owned();
    let mut sz = search(size(), ask).is_some();
    if !sz {
        let one: Vec<(String, String)> = one_size()
            .captures_iter(ask)
            .filter_map(Result::ok)
            .map(|c| (group(&c, 1).to_owned(), group(&c, 2).to_owned()))
            .collect();
        if one.len() == 1 {
            let mut any_face = false;
            for f in faces {
                if !text_at(f, "id")?.is_empty() {
                    any_face = true;
                    break;
                }
            }
            if any_face && found(here_words(), low) && read_options(ask.to_owned())?.is_empty() {
                sz_text = format!("{} {} elements", one[0].0, one[0].1);
                sz = search(size(), &sz_text).is_some();
            }
        }
    }
    let Some(c) = search(size(), &sz_text).filter(|_| sz) else {
        return Ok(false);
    };
    let (num, unit) = if c.get(1).is_some() {
        (group(&c, 1), group(&c, 2))
    } else {
        (group(&c, 3), group(&c, 4))
    };
    let v = round(mm(num, unit)?, 4);
    let mut picked = Vec::new();
    for f in faces {
        if !text_at(f, "id")?.is_empty() {
            picked.push(py_str(&at(f, "id")?)?);
        }
    }
    if !picked.is_empty() && found(face_here(), low) && !found(bodies_word(), low) {
        for id in &picked {
            if let Some(all) = spec.get_mut("faces").and_then(Value::as_object_mut) {
                all.insert(id.clone(), json!({"size_mm": v, "role": ""}));
            }
        }
        let s = if picked.len() == 1 { "" } else { "s" };
        done.push(format!(
            "{} mm on {} picked face{s}",
            fmt_g(v),
            picked.len()
        ));
    } else if b.named(ask, faces)?.is_empty() && names_a_place(ask)? {
        *next_best = "the place for this size was not found - click it on the model".into();
        ask_once(
            st,
            format!(
                "Where should the {} mm elements go? Click it on the model.",
                fmt_g(v)
            ),
        );
        done.push(format!("{} mm elements, at the place you click", fmt_g(v)));
    } else {
        let n = b.named(ask, faces)?;
        let ids = if n.is_empty() { b.ids.clone() } else { n };
        set(spec, &ids, "size_mm", &json!(v));
        done.push(format!(
            "{} mm elements on {}",
            fmt_g(v),
            list(&ids, spec, b)?
        ));
    }
    Ok(true)
}

/// Bolts: held down to the ground, or joins between the parts the words name.
#[expect(
    clippy::too_many_arguments,
    reason = "the ask's own state, as the Python's one function shares it"
)]
fn bolts(
    ask: &str,
    low: &str,
    faces: &[Value],
    spec: &mut Spec,
    b: &Bodies,
    st: &mut Read,
    neighbours: &[[Value; 2]],
    done: &mut Vec<String>,
    next_best: &mut String,
) -> R<()> {
    if !found(bolt(), ask) {
        return Ok(());
    }
    if found(to_ground(), ask) {
        let n = b.named(ask, faces)?;
        let ids = if n.is_empty() { b.bottom()? } else { n };
        let hid = hole_group(b, &ids, ask)?;
        let place = if hid.is_empty() {
            ids.first().cloned().unwrap_or_default()
        } else {
            hid.clone()
        };
        if !place.is_empty() {
            let gone = [json!(place), json!(format!("bolts_of:{place}"))];
            let kept: Vec<Value> = spec["constraints"]
                .as_array()
                .cloned()
                .unwrap_or_default()
                .into_iter()
                .filter(|c| !gone.contains(c.get("at").unwrap_or(&Value::Null)))
                .collect();
            spec.insert("constraints".into(), json!(kept));
            let at = if hid.is_empty() {
                place.clone()
            } else {
                format!("bolts_of:{hid}")
            };
            push(
                spec,
                "constraints",
                json!({"kind": "spc", "at": at, "dofs": "123456", "via": null}),
            );
            let of = if hid.is_empty() { "" } else { "the bolts of " };
            done.push(format!(
                "held fixed at {of}{}",
                place_words(&place, spec, b)?
            ));
        }
        return Ok(());
    }
    if !(found(spring(), ask) || found(bolted(), low)) {
        return Ok(());
    }
    let element = if found(spring(), ask) || !found(rigid(), ask) {
        "CBUSH"
    } else {
        "RBE2"
    };
    let named = b.named(ask, faces)?;
    let mut pairs = if named.len() >= 2 {
        touching(&named, neighbours)?
    } else {
        Vec::new()
    };
    if found(together(), ask)
        && (found(all(), ask) || (named.len() == b.ids.len() && b.ids.len() > 1))
    {
        pairs = neighbours.to_vec();
    }
    let held = have(spec)?;
    if found(spring(), ask) {
        for c in spec
            .get_mut("connections")
            .and_then(Value::as_array_mut)
            .into_iter()
            .flatten()
        {
            if c["kind"] == "bolt" {
                c["element"] = json!("CBUSH");
            }
        }
    }
    for [x, y] in &pairs {
        if !has_key(&held, &key(&[x.clone(), y.clone()])?) {
            push(spec, "connections", join_row("bolt", x, y, Some(element)));
        }
    }
    let n_bolts = spec["connections"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|c| c["kind"] == "bolt")
        .count();
    if found(spring(), ask) && n_bolts > 0 {
        done.push(format!("each bolt a CBUSH spring ({n_bolts} joins)"));
        if next_best.is_empty() {
            *next_best = not_in_file(vec!["bolts".into()], None)?;
        }
    } else if !pairs.is_empty() && !found(spc(), ask) {
        let mut ids = Vec::new();
        for x in sorted_set(&pairs)? {
            ids.push(py_str(&x)?);
        }
        done.push(format!(
            "bolted joins between {} ({})",
            list(&ids, spec, b)?,
            pairs.len()
        ));
    } else if pairs.is_empty() && n_bolts == 0 {
        *next_best = "which parts the bolts join was not found - click them on the model".into();
        ask_once(
            st,
            "Which parts do the bolts join? Click them on the model.".into(),
        );
    }
    Ok(())
}

/// Welds: each a bonded join between the parts its words name that touch.
fn welds(
    ask: &str,
    faces: &[Value],
    spec: &mut Spec,
    b: &Bodies,
    st: &mut Read,
    neighbours: &[[Value; 2]],
    done: &mut Vec<String>,
) -> R<()> {
    if !found(weld(), ask) {
        return Ok(());
    }
    let n0 = st.welded;
    for clause in split(weld_split(), ask) {
        let ids = b.named(clause, faces)?;
        let pairs = touching(&ids, neighbours)?;
        if let Some(l) = search(weld_label(), clause)
            && !ids.is_empty()
        {
            let label = group(&l, 1).to_uppercase();
            match st.welds.iter_mut().find(|(k, _)| *k == label) {
                Some(row) => row.1 = ids.clone(),
                None => st.welds.push((label, ids.clone())),
            }
        }
        let held = have(spec)?;
        for [x, y] in &pairs {
            if !has_key(&held, &key(&[x.clone(), y.clone()])?) {
                push(spec, "connections", join_row("bonded", x, y, None));
                st.welded += 1;
            }
        }
    }
    if found(bonded(), ask) && st.welded == 0 {
        st.bond_all = true;
    }
    if st.welded > n0 || (st.welded > 0 && found(bonded(), ask)) {
        done.push(format!("welds bonded ({} joins)", st.welded));
    }
    Ok(())
}

/// A force at the place the words name.
fn force(
    ask: &str,
    low: &str,
    faces: &[Value],
    spec: &mut Spec,
    b: &Bodies,
    done: &mut Vec<String>,
    next_best: &mut String,
) -> R<()> {
    let Some(c) = search(force_rx(), ask).filter(|_| found(force_words(), ask)) else {
        return Ok(());
    };
    let said_unit = lower(group(&c, 2));
    let (_, k) = FORCE_UNIT
        .iter()
        .find(|(u, _)| *u == said_unit)
        .ok_or_else(|| format!("KeyError: '{said_unit}'"))?;
    let ids = b.named(ask, faces)?;
    let hole = if found(hole_word(), low) {
        hole_group(b, if ids.is_empty() { &b.ids } else { &ids }, ask)?
    } else {
        String::new()
    };
    let place = if hole.is_empty() {
        ids.first().cloned().unwrap_or_default()
    } else {
        hole
    };
    let value = round(number(&json!(group(&c, 1)))? * k, 6);
    let mut load = json!({"kind": "force", "value": value, "unit": "N", "at": place});
    if found(down_words(), low) {
        load["direction"] = json!(format!("-{}", b.up));
    } else if found(up_words(), low) {
        load["direction"] = json!(format!("+{}", b.up));
    }
    push(spec, "loads", load);
    let at_words = if place.is_empty() {
        String::new()
    } else {
        format!(" at {}", place_words(&place, spec, b)?)
    };
    done.push(format!("force {} {}{at_words}", group(&c, 1), group(&c, 2)));
    if place.is_empty() {
        *next_best = "where the force acts was not found - click it on the model".into();
    }
    Ok(())
}

/// A support: SPC at the bolts of the place, or on one central node tied to them.
fn support(
    ask: &str,
    faces: &[Value],
    spec: &mut Spec,
    b: &Bodies,
    done: &mut Vec<String>,
) -> R<()> {
    let n = b.named(ask, faces)?;
    let ids = if n.is_empty() { b.bottom()? } else { n };
    let pool = if ids.is_empty() {
        b.ids.clone()
    } else {
        ids.clone()
    };
    let hit = named_hole(&holes_of(b, &pool)?, ask)?;
    let mut ring = None;
    for pid in &ids {
        if let Some(r) = ring_of(b.body(pid).unwrap_or(&Value::Null))? {
            ring = Some(r);
            break;
        }
    }
    let place = if !hit.is_empty() {
        hit
    } else if let Some(r) = ring {
        if !iterate(&r)?.contains(&json!("id")) {
            return Err("KeyError: 'id'".into());
        }
        py_str(&at(&r, "id")?)?
    } else {
        ids.first().cloned().unwrap_or_default()
    };
    let both = found(each_bolt(), ask) && found(rigid(), ask);
    if found(rigid(), ask) || found(rbe3(), ask) || found(central(), ask) {
        let via = if found(rbe3(), ask) { "rbe3" } else { "rbe2" };
        let row = json!({"kind": "spc", "at": format!("central_node_of:{place}"), "dofs": "123456", "via": via});
        spec.insert("constraints".into(), json!([row]));
        done.push(format!(
            "SPC on one central node, {} to the bolts of {}",
            via.to_uppercase(),
            place_words(&place, spec, b)?
        ));
        if both {
            done.push("(you gave two ways: the RBE2 one is set)".into());
        }
    } else {
        let row = json!({"kind": "spc", "at": format!("bolts_of:{place}"), "dofs": "123456", "via": null});
        spec.insert("constraints".into(), json!([row]));
        done.push(format!(
            "SPC at each bolt of {}",
            place_words(&place, spec, b)?
        ));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_size_on_the_threads_names_a_place() {
        assert!(!says_whole_mesh(json!("1 mm elements on the threads")).unwrap());
        assert!(!found(all(), "1 mm elements on the threads"));
        let p = r#"\b(?:on|at|around|near|along|across|in|over|to)\s+(?:the\s+|all\s+(?:the\s+)?|each\s+|every\s+|its\s+|both\s+)?([a-z][a-z-]*(?:\s+[a-z][a-z-]*){0,2})"#;
        eprintln!("T={}", translate(p, true));
        eprintln!(
            "R={:?}",
            place_at()
                .captures_iter("1 mm elements on the threads")
                .collect::<Vec<_>>()
        );
        assert_eq!(
            place_at()
                .captures_iter("1 mm elements on the threads")
                .count(),
            1
        );
        assert_eq!(names_a_place("1 mm elements on the threads"), Ok(true));
        assert_eq!(names_a_place("2 mm elements on the whole part"), Ok(false));
    }
}
