//! The Rust port of `src/meshpipeline/agents/intake/consent.py`: one reading of a plain "yes" for the whole
//! intake. Python's text rules it rests on are kept as CPython 3.12 (Unicode 15.0) applies them:
//! `str.casefold` (only what folds to ASCII letters or digits survives `[^0-9a-z]+`), `re.IGNORECASE`
//! (`_sre.unicode_tolower`, `_sre.unicode_iscased` and `re._casefix`'s extra equivalences) and `str.strip`.

#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use std::sync::OnceLock;

use serde_json::{Map, Value};

const APPROVE: &str = "approve";
const HEDGE: &str = "ambiguous";
const OTHER: &str = "other";

/// Words that carry nothing on their own inside a longer answer.
const FILLER: &[&str] = &[
    "please", "pls", "plz", "ok", "okay", "thanks", "thank", "thx", "ty", "you", "u", "alright",
    "right", "great", "perfect", "then", "now", "just", "lets", "let", "us", "s", "and", "cool",
    "awesome", "nice", "oh", "ah", "well", "hey", "hi", "so", "mate", "sir", "haha", "lol",
    "indeed", "much", "very", "really", "totally", "all", "good", "n",
];

/// Filler words that are a yes when the whole answer is made of them.
const STANDALONE: &[&str] = &[
    "ok", "okay", "alright", "perfect", "great", "right", "cool", "awesome", "nice", "good",
];

/// A consent phrase, each read as a whole; a message may chain any of them. `|` between phrases.
const PHRASES: &str = "yes|y|yep|yeah|sure|yes sure|yes proceed|proceed|yes proceed with mesh generation|\
    proceed with mesh generation|proceed exactly as shown|yes proceed exactly as shown|exactly as shown|\
    approve|approve this|approve this configuration|approved|i approve|i approve this|\
    use these requirements|use these|confirm|confirmed|i confirm|go|go ahead|yes go ahead|start|\
    start the mesh|start mesh generation|yes start the mesh|run it|yes run it|do it|yes do it|\
    correct proceed|yes correct|that is correct proceed|looks good proceed|yes looks good|yes that is right|\
    that is right proceed|yes approve|yes confirmed|yes confirm|confirm dispatch|yes dispatch|yea|ya|yah|\
    yup|yas|yess|k|kk|okey|okie|fine|correct|exactly|affirmative|absolutely|definitely|certainly|of course|\
    sure thing|why not|agree|agreed|i agree|accept|accepted|i accept|lgtm|ready|i am ready|looks good|\
    look good|looks fine|looks correct|looks right|looks ok|looks great|looks good to me|sounds good|\
    sounds fine|sounds right|sounds great|sounds good to me|that sounds|that looks|that works|works for me|\
    fine by me|fine with me|good to go|that is it|that is correct|that is right|that is fine|\
    that is what i said|as i said|that's it|that's correct|that's right|that's fine|that's what i said|\
    all set|it is fine|it's fine|it is correct|it's correct|go for it|go on|carry on|continue|go with that|\
    go with it|lets go|do that|go ahead with that|go ahead with it|proceed with that|proceed with it|\
    generate the mesh|generate it|mesh generation|make the mesh|build the mesh|create the mesh|run the mesh|\
    go ahead with the mesh|proceed with the mesh|go ahead with mesh generation|start meshing it|mesh it now|\
    make it so|start it|start meshing|start the run|run|mesh it|ship it|begin|send it|kick it off|\
    yes please|please do|please proceed|proceed please|as shown|as proposed|as you suggest|as you suggested|\
    no problem|no worries";

/// Hesitation: never a yes, never a change. `|` between phrases.
const HEDGES: &str = "maybe|perhaps|probably|possibly|i think so|i think|not sure|i am not sure|im not sure|unsure|hmm|hm|\
    i guess|i suppose|maybe yes|probably yes|i dont know|dont know|no idea|idk|dunno|not certain|\
    whatever you think|whatever you think is best|your call|up to you|you decide|you choose|you pick|\
    whatever|whatever works";

/// Emoji and marks that are a yes.
const YES_MARKS: &[char] = &['👍', '👌', '✅', '✔', '🆗', '🙆'];

/// Never read as a mistyped consent word.
const PROTECTED: &[&str] = &[
    "no", "not", "nope", "nah", "nay", "never", "dont", "don", "t", "cant", "can", "wont", "won",
    "isnt", "stop", "wait", "hold", "cancel", "abort", "halt", "pause", "later", "yet", "wrong",
    "change", "but", "except", "instead", "without", "again", "back", "redo", "undo", "before",
    "after", "first", "zero", "one", "two", "three", "four", "five", "six", "seven", "eight",
    "nine", "ten", "eleven", "twelve", "twenty", "fifty", "hundred", "thousand", "million", "half",
    "double", "twice", "less", "more", "fewer", "finer", "coarser", "bigger", "smaller", "left",
    "light", "night", "tight", "line", "lines", "mine", "fire", "wire", "sine", "goal", "gold",
    "cold", "bold", "wood", "food", "hood", "wall", "walls", "call", "fall", "role", "rule",
    "star", "stars", "stat", "part", "port", "runs", "rung", "sun", "gun", "ran", "rub", "rust",
    "ruin", "sore", "cure", "pure", "lure", "cell", "cells", "must", "than", "tall", "hall",
    "ball", "pool", "tool", "pipe", "tube", "duct", "flow", "slow", "fast", "size", "mesh", "face",
    "faces", "edge", "hole", "holes", "gap",
];

const MAX_REPAIRS: usize = 2;
const MAX_REPAIR_WORDS: usize = 8;

/// The non-ASCII characters whose `str.casefold()` (Unicode 15.0) holds an ASCII letter or digit; every other
/// non-ASCII character folds to text `[^0-9a-z]+` removes. Checked against CPython over every code point
/// (`every_casefold_and_ignorecase_rule_is_cpythons`).
const FOLDS_TO_ASCII: &[(char, &str)] = &[
    ('\u{DF}', "ss"),
    ('\u{130}', "i\u{307}"),
    ('\u{149}', "\u{2BC}n"),
    ('\u{17F}', "s"),
    ('\u{1F0}', "j\u{30C}"),
    ('\u{1E96}', "h\u{331}"),
    ('\u{1E97}', "t\u{308}"),
    ('\u{1E98}', "w\u{30A}"),
    ('\u{1E99}', "y\u{30A}"),
    ('\u{1E9A}', "a\u{2BE}"),
    ('\u{1E9E}', "ss"),
    ('\u{212A}', "k"),
    ('\u{FB00}', "ff"),
    ('\u{FB01}', "fi"),
    ('\u{FB02}', "fl"),
    ('\u{FB03}', "ffi"),
    ('\u{FB04}', "ffl"),
    ('\u{FB05}', "st"),
    ('\u{FB06}', "st"),
];

/// `re._casefix._EXTRA_CASES` (CPython 3.12): a lowered character's other lowered spellings under IGNORECASE,
/// one group per key (the key, then its others), groups apart by a space.
const EXTRA_CASES: &str = "i\u{131} s\u{17F} \u{B5}\u{3BC} \u{131}i \u{17F}s \u{345}\u{3B9}\u{1FBE} \u{390}\u{1FD3} \
    \u{3B0}\u{1FE3} \u{3B2}\u{3D0} \u{3B5}\u{3F5} \u{3B8}\u{3D1} \u{3B9}\u{345}\u{1FBE} \u{3BA}\u{3F0} \
    \u{3BC}\u{B5} \u{3C0}\u{3D6} \u{3C1}\u{3F1} \u{3C2}\u{3C3} \u{3C3}\u{3C2} \u{3C6}\u{3D5} \
    \u{3D0}\u{3B2} \u{3D1}\u{3B8} \u{3D5}\u{3C6} \u{3D6}\u{3C0} \u{3F0}\u{3BA} \u{3F1}\u{3C1} \
    \u{3F5}\u{3B5} \u{432}\u{1C80} \u{434}\u{1C81} \u{43E}\u{1C82} \u{441}\u{1C83} \
    \u{442}\u{1C84}\u{1C85} \u{44A}\u{1C86} \u{463}\u{1C87} \u{1C80}\u{432} \u{1C81}\u{434} \
    \u{1C82}\u{43E} \u{1C83}\u{441} \u{1C84}\u{442}\u{1C85} \u{1C85}\u{442}\u{1C84} \u{1C86}\u{44A} \
    \u{1C87}\u{463} \u{1C88}\u{A64B} \u{1E61}\u{1E9B} \u{1E9B}\u{1E61} \u{1FBE}\u{345}\u{3B9} \
    \u{1FD3}\u{390} \u{1FE3}\u{3B0} \u{A64B}\u{1C88} \u{FB05}\u{FB06} \u{FB06}\u{FB05}";

/// A character Unicode 15.0 (CPython 3.12's tables) has not assigned: no case of its own there.
fn unassigned_in_15(c: char) -> bool {
    unicode_general_category::get_general_category(c)
        == unicode_general_category::GeneralCategory::Unassigned
}

/// `_sre.unicode_tolower` (`_PyUnicode_ToLowercase`): the lowercase mapping's first character, as Unicode 15.0
/// has it (İ lowers to "i̇", so to i).
fn tolower(c: char) -> char {
    if c.is_ascii() {
        c.to_ascii_lowercase()
    } else if unassigned_in_15(c) {
        c
    } else {
        c.to_lowercase().next().unwrap_or(c)
    }
}

/// Letters Unicode 15.0 had with no uppercase, which later versions (Rust's tables) gave one: ɤ, ƛ, ꟓ, ꟕ.
const UPPERCASED_AFTER_15: &[char] = &['\u{264}', '\u{19B}', '\u{A7D3}', '\u{A7D5}'];

/// `_PyUnicode_ToUppercase`: the uppercase mapping's first character (ﬁ uppers to "FI", so to F).
fn toupper(c: char) -> char {
    if unassigned_in_15(c) || UPPERCASED_AFTER_15.contains(&c) {
        c
    } else {
        c.to_uppercase().next().unwrap_or(c)
    }
}

/// `_sre.unicode_iscased`: the character changes under `tolower` or `toupper`.
fn iscased(c: char) -> bool {
    if c.is_ascii() {
        return c.is_ascii_alphabetic();
    }
    tolower(c) != c || toupper(c) != c
}

/// One name character matched against one text character as `re.compile(re.escape(name), re.IGNORECASE)`
/// matches it: an uncased one by itself, a cased one by the lowered text character (or an extra spelling).
fn same_ignoring_case(name: char, text: char) -> bool {
    if !iscased(name) {
        return name == text;
    }
    let lo = tolower(name);
    let got = tolower(text);
    got == lo
        || EXTRA_CASES.split(' ').any(|g| {
            let mut cs = g.chars();
            cs.next() == Some(lo) && cs.any(|o| o == got)
        })
}

/// `[0-9a-z]` under IGNORECASE: ASCII letters and digits, and the four characters lowering into it (or one of
/// its extra spellings): İ, ı, ſ and the Kelvin sign.
fn word_ignoring_case(c: char) -> bool {
    c.is_ascii_alphanumeric() || matches!(c, '\u{130}' | '\u{131}' | '\u{17F}' | '\u{212A}')
}

/// `str.strip()`'s whitespace (`Py_UNICODE_ISSPACE`): Unicode's White_Space and the four ASCII separators.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// One character of `text.casefold()`, with every character outside `[0-9a-z]` a break.
fn fold_into(t: &mut String, c: char) {
    if c.is_ascii_alphanumeric() {
        t.push(c.to_ascii_lowercase());
    } else if let Some((_, f)) = FOLDS_TO_ASCII.iter().find(|(k, _)| *k == c) {
        t.extend(
            f.chars()
                .map(|x| if x.is_ascii_alphanumeric() { x } else { ' ' }),
        );
    } else {
        t.push(' ');
    }
}

/// `re.sub(r"[^0-9a-z]+", " ", text.casefold()).split()`, for the modules built on this one.
pub fn folded_words(text: &str) -> Vec<String> {
    let mut t = String::new();
    text.chars().for_each(|c| fold_into(&mut t, c));
    t.split(' ')
        .filter(|w| !w.is_empty())
        .map(str::to_owned)
        .collect()
}

/// `_raw_words`: casefolded, the yes marks read as "yes", every run outside `[0-9a-z]` a break, a key held
/// down read as two.
fn raw_words(text: &str) -> Vec<String> {
    let mut t = String::new();
    for c in text.chars() {
        if YES_MARKS.contains(&c) {
            t.push_str(" yes ");
        } else {
            fold_into(&mut t, c);
        }
    }
    t.split(' ')
        .filter(|w| !w.is_empty())
        .map(|w| {
            // `re.sub(r"(.)\1{2,}", r"\1\1", w)`
            let mut out = String::new();
            let mut run: Option<(char, usize)> = None;
            for c in w.chars() {
                run = match run {
                    Some((p, n)) if p == c => Some((p, n + 1)),
                    _ => Some((c, 1)),
                };
                if run.is_some_and(|(_, n)| n <= 2) {
                    out.push(c);
                }
            }
            out
        })
        .collect()
}

fn strip_filler(words: &[String]) -> Vec<String> {
    words
        .iter()
        .filter(|w| !FILLER.contains(&w.as_str()))
        .cloned()
        .collect()
}

struct Vocab {
    consent: Vec<Vec<String>>,
    all: Vec<Vec<String>>,
    words: BTreeSet<String>,
    targets: Vec<String>,
}

fn seqs<'a>(vocab: impl Iterator<Item = &'a str>) -> Vec<Vec<String>> {
    let set: BTreeSet<Vec<String>> = vocab
        .map(|p| strip_filler(&raw_words(p)))
        .filter(|s| !s.is_empty())
        .collect();
    set.into_iter().collect()
}

/// `_build()`, once.
fn vocab() -> &'static Vocab {
    static V: OnceLock<Vocab> = OnceLock::new();
    V.get_or_init(|| {
        let consent = seqs(PHRASES.split('|'));
        let all = seqs(PHRASES.split('|').chain(HEDGES.split('|')));
        let mut words: BTreeSet<String> = all.iter().flatten().cloned().collect();
        words.extend(FILLER.iter().map(|w| (*w).to_owned()));
        let mut targets: BTreeSet<String> = consent
            .iter()
            .flatten()
            .filter(|w| w.len() >= 3)
            .cloned()
            .collect();
        targets.extend(STANDALONE.iter().map(|w| (*w).to_owned()));
        targets.extend(
            FILLER
                .iter()
                .filter(|w| w.len() >= 3)
                .map(|w| (*w).to_owned()),
        );
        Vocab {
            consent,
            all,
            words,
            targets: targets.into_iter().collect(),
        }
    })
}

/// Port of `one_slip`: one keystroke apart (a letter dropped, added, changed or two neighbours swapped).
pub fn one_slip(word: String, target: String) -> Result<bool, String> {
    let (a, b): (Vec<char>, Vec<char>) = (word.chars().collect(), target.chars().collect());
    if a == b || a.len().min(b.len()) < 3 {
        return Ok(false);
    }
    if a.len() == b.len() {
        let diff: Vec<usize> = (0..a.len()).filter(|&i| a[i] != b[i]).collect();
        if diff.len() == 2
            && diff[1] == diff[0] + 1
            && a[diff[0]] == b[diff[1]]
            && a[diff[1]] == b[diff[0]]
        {
            return Ok(true);
        }
        return Ok(diff.len() == 1 && a.len().min(b.len()) >= 4);
    }
    if a.len().abs_diff(b.len()) != 1 {
        return Ok(false);
    }
    let (long, short) = if a.len() > b.len() {
        (&a, &b)
    } else {
        (&b, &a)
    };
    for i in 0..long.len() {
        if long[..i].iter().chain(&long[i + 1..]).ne(short.iter()) {
            continue;
        }
        if short.len() >= 3 && (long.len() >= 4 || (i > 0 && long[i] == long[i - 1])) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `_repairs`: every reading of the message with its slips repaired, or none.
fn repairs(words: &[String]) -> Result<Vec<Vec<String>>, String> {
    let v = vocab();
    let mut options: Vec<Vec<String>> = Vec::new();
    let mut fixed = 0;
    for w in words {
        if v.words.contains(w)
            || PROTECTED.contains(&w.as_str())
            || !w.chars().all(|c| c.is_ascii_alphabetic())
        {
            options.push(vec![w.clone()]);
            continue;
        }
        let mut cands = Vec::new();
        for t in &v.targets {
            if one_slip(w.clone(), t.clone())? {
                cands.push(t.clone());
            }
        }
        if cands.is_empty() {
            return Ok(Vec::new());
        }
        options.push(cands);
        fixed += 1;
    }
    if !(1..=MAX_REPAIRS).contains(&fixed) {
        return Ok(Vec::new());
    }
    let mut out: Vec<Vec<String>> = vec![Vec::new()];
    for opt in options {
        out = out
            .iter()
            .flat_map(|prev| {
                opt.iter()
                    .map(move |o| [prev.clone(), vec![o.clone()]].concat())
            })
            .collect();
    }
    Ok(out)
}

/// `_parses_as`: the whole sequence is a concatenation of vocabulary phrases.
fn parses_as(words: &[String], phrases: &[Vec<String>]) -> bool {
    let n = words.len();
    let mut ok = vec![false; n + 1];
    ok[0] = true;
    for i in 0..n {
        if !ok[i] {
            continue;
        }
        for ph in phrases {
            let j = i + ph.len();
            if j <= n && words[i..j] == ph[..] {
                ok[j] = true;
            }
        }
    }
    ok[n]
}

fn read(raw: &[String], asked_back: bool) -> &'static str {
    let v = vocab();
    let core = strip_filler(raw);
    if core.is_empty() {
        return if raw.iter().any(|w| STANDALONE.contains(&w.as_str())) && !asked_back {
            APPROVE
        } else {
            HEDGE
        };
    }
    if parses_as(&core, &v.consent) {
        return if asked_back { HEDGE } else { APPROVE };
    }
    if parses_as(&core, &v.all) {
        HEDGE
    } else {
        OTHER
    }
}

fn reading_of(text: &str) -> Result<&'static str, String> {
    let asked_back = text.contains('?');
    let words = raw_words(text);
    let first = read(&words, asked_back);
    if first != OTHER || words.len() > MAX_REPAIR_WORDS {
        return Ok(first);
    }
    let readings: Vec<&str> = repairs(&words)?
        .iter()
        .map(|fixed| read(fixed, asked_back))
        .collect();
    Ok([APPROVE, HEDGE]
        .into_iter()
        .find(|v| readings.contains(v))
        .unwrap_or(first))
}

/// `_without`: each name, case ignored and not inside a word, replaced by `instead` (names longest first).
fn without(text: &str, names: &[Vec<char>], instead: &str) -> String {
    let mut t: Vec<char> = text.chars().collect();
    for name in names {
        let mut out: Vec<char> = Vec::new();
        let mut i = 0;
        while i < t.len() {
            let fits = i + name.len() <= t.len()
                && (i == 0 || !word_ignoring_case(t[i - 1]))
                && name
                    .iter()
                    .zip(&t[i..])
                    .all(|(n, c)| same_ignoring_case(*n, *c))
                && t.get(i + name.len())
                    .is_none_or(|c| !word_ignoring_case(*c));
            if fits {
                out.extend(instead.chars());
                i += name.len();
            } else {
                out.push(t[i]);
                i += 1;
            }
        }
        t = out;
    }
    t.into_iter().collect()
}

/// `str(n or "")` of one of the names: a str, or the falsy values that read as "".
fn name_text(v: &Value) -> Result<String, String> {
    match v {
        Value::String(s) => Ok(s.clone()),
        Value::Null | Value::Bool(false) => Ok(String::new()),
        Value::Bool(true) => Ok("True".to_owned()),
        Value::Number(n) if n.is_i64() || n.is_u64() => Ok(if n.as_f64() == Some(0.0) {
            String::new()
        } else {
            n.to_string()
        }),
        other => Err(format!("TypeError: a name the port does not read: {other}")),
    }
}

/// The other one-key markers the bindings write; any other `{"$x": ...}` is the dict it is.
const MARKERS: &str = "$bytes $codepoints $complex $cycle $date $datetime $decimal $dict $float $fraction $int $num \
    $numpy $object $path $range $repr $set $time $timedelta $tuple $undefined $utf16 $uuid";

/// Port of `reading`: APPROVE, HEDGE or OTHER for a whole message; `named` are words the question itself
/// already stands for (the engine the summary names), dropped or read as "it".
pub fn reading(message: String, named: Option<Value>) -> Result<String, String> {
    // `for n in named`: a tuple or list by its items, a str by its characters, a dict by its keys
    let keys = |m: &Map<String, Value>| m.keys().map(|k| Value::String(k.clone())).collect();
    let not_iterable = |kind: &str| Err(format!("TypeError: '{kind}' object is not iterable"));
    let items: Vec<Value> = match &named {
        None => Vec::new(),
        Some(Value::Array(a)) => a.clone(),
        Some(Value::Object(m)) => match m.iter().next().filter(|_| m.len() == 1) {
            Some((k, Value::Array(a))) if k == "$tuple" || k == "$set" => a.clone(),
            Some((k, Value::Array(pairs))) if k == "$dict" => {
                pairs.iter().filter_map(|p| p.get(0).cloned()).collect()
            }
            Some((k, Value::Object(inner))) if k == "$object" => keys(inner),
            Some((k, _)) if MARKERS.split(' ').any(|n| n == k) => {
                return Err(format!("TypeError: a value the port does not read: {k}"));
            }
            _ => keys(m),
        },
        Some(Value::String(s)) => s.chars().map(|c| Value::String(c.to_string())).collect(),
        Some(Value::Null) => return not_iterable("NoneType"),
        Some(Value::Bool(_)) => return not_iterable("bool"),
        Some(Value::Number(n)) if n.is_f64() => return not_iterable("float"),
        Some(Value::Number(_)) => return not_iterable("int"),
    };
    let mut names: Vec<String> = Vec::new();
    for v in &items {
        let n = name_text(v)?.trim_matches(py_space).to_owned();
        if !n.is_empty() && !names.contains(&n) {
            names.push(n);
        }
    }
    if names.is_empty() {
        return Ok(reading_of(&message)?.to_owned());
    }
    // `sorted(set, key=len, reverse=True)`: longest first; Python leaves equal lengths in set order, read here
    // in code point order
    names.sort();
    names.sort_by_key(|n| std::cmp::Reverse(n.chars().count()));
    let names: Vec<Vec<char>> = names.iter().map(|n| n.chars().collect()).collect();
    let verdicts = [
        reading_of(&without(&message, &names, " "))?,
        reading_of(&without(&message, &names, " it "))?,
    ];
    Ok([APPROVE, HEDGE]
        .into_iter()
        .find(|v| verdicts.contains(v))
        .unwrap_or(OTHER)
        .to_owned())
}

/// Port of `is_yes`: the whole message says yes and nothing else.
pub fn is_yes(message: String) -> Result<bool, String> {
    Ok(reading(message, None)? == APPROVE)
}

/// The rules above, judged here, for rust/tools/check_consent_text.sh to compare with CPython: per code point
/// its fold kept for `[^0-9a-z]+`, `tolower`, `iscased` and `[0-9a-z]`/i.
#[cfg(test)]
fn text_rules(c: char) -> (String, char, bool, bool) {
    let fold: String = raw_words(&c.to_string()).join(" ");
    (fold, tolower(c), iscased(c), word_ignoring_case(c))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_a_yes_as_people_write_it() {
        let r = |m: &str| reading(m.to_owned(), None).unwrap();
        assert_eq!(r("Yes, go ahead!"), APPROVE);
        assert_eq!(r("yes go ahaed"), APPROVE);
        assert_eq!(r("looks good?"), HEDGE);
        assert_eq!(r("maybe"), HEDGE);
        assert_eq!(r("yes, but make the far field 50 chords"), OTHER);
        assert_eq!(r("👍"), APPROVE);
        assert_eq!(r("ſure"), APPROVE);
        assert!(!is_yes("thanks".to_owned()).unwrap());
    }

    #[test]
    fn a_named_engine_adds_nothing_to_a_yes() {
        let named = Some(serde_json::json!({ "$tuple": ["snappyHexMesh", " the snappyHexMesh "] }));
        assert_eq!(
            reading("yes, go ahead with snappyHexMesh".to_owned(), named.clone()).unwrap(),
            APPROVE
        );
        assert_eq!(
            reading("go ahead with SNAPPYHEXMESH".to_owned(), named.clone()).unwrap(),
            APPROVE
        );
        assert_eq!(
            reading("go ahead with cfMesh".to_owned(), named).unwrap(),
            OTHER
        );
        let kelvin = Some(serde_json::json!(["kk"]));
        assert_eq!(
            reading("\u{212A}k proceed".to_owned(), kelvin).unwrap(),
            APPROVE
        );
    }

    #[test]
    fn a_name_matches_the_spellings_ignorecase_takes_for_it() {
        // CPython 3.12 answers "approve" to each: ı/ſ for i/s and µ/μ, ﬅ/ﬆ by re._casefix, ẞ lowering to ß
        for (text, name) in [
            ("go ahead with \u{131}\u{17F}", "is"),
            ("go ahead with \u{B5}", "\u{3BC}"),
            ("go ahead with \u{FB06}", "\u{FB05}"),
            ("go ahead with \u{DF}", "\u{1E9E}"),
        ] {
            let named = Some(serde_json::json!({ "$tuple": [name] }));
            assert_eq!(reading(text.to_owned(), named).unwrap(), APPROVE, "{text}");
        }
    }

    #[test]
    fn one_keystroke_apart() {
        let s = |a: &str, b: &str| one_slip(a.to_owned(), b.to_owned()).unwrap();
        assert!(s("yse", "yes") && s("yess", "yes") && s("ahaed", "ahead") && s("tat", "that"));
        assert!(!s("five", "fine") || PROTECTED.contains(&"five"));
        assert!(!s("ye", "yes") && !s("yes", "yes") && !s("abc", "xyz"));
    }

    /// Every code point's rules here are CPython 3.12's: `CONSENT_TEXT_CASES` names the file
    /// rust/tools/check_consent_text.sh had CPython write (code point, fold, lower, cased, word).
    #[test]
    #[ignore = "needs the file rust/tools/check_consent_text.sh writes"]
    fn every_casefold_and_ignorecase_rule_is_cpythons() {
        let path = std::env::var("CONSENT_TEXT_CASES").expect("CONSENT_TEXT_CASES");
        let rows: Vec<(u32, String, u32, bool, bool)> =
            serde_json::from_str(&std::fs::read_to_string(path).expect("cases")).expect("json");
        let mut wrong = std::collections::HashMap::new();
        for (cp, fold, lower, cased, word) in &rows {
            let Some(c) = char::from_u32(*cp) else {
                continue;
            };
            let got = text_rules(c);
            if got
                != (
                    fold.clone(),
                    char::from_u32(*lower).unwrap_or(c),
                    *cased,
                    *word,
                )
            {
                wrong.insert(*cp, (got, (fold.clone(), *lower, *cased, *word)));
            }
        }
        eprintln!("{} code points compared", rows.len());
        let some: Vec<_> = wrong.iter().take(8).collect();
        assert!(wrong.is_empty(), "{} differ: {some:?}", wrong.len());
    }
}
