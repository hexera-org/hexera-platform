//! The Rust port of `src/meshpipeline/contracts/engine_text.py`: a mesher's own words - its error, its stop, a tool's
//! name - as plain words a user may read. The module's regexes run as CPython 3.12's `re` runs them: `\d`, `\w`/`\b`
//! kept to Unicode 15.0, `\s` as `str.isspace`, and IGNORECASE with `_sre`'s extra cases (k and U+212A, s and U+17F,
//! i and U+130/U+131); its one backreference compares characters by their simple lowercase, as `_sre` does.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use display_names_rs::port::{MESH_ENGINES, NAMED_ENGINES, TOOL_NAMES, lookup, lower};
use fancy_regex::{Captures, Regex};
use serde_json::Value;
use unicode_general_category::{GeneralCategory as G, get_general_category};

const OWN_ERROR: &str = "the mesher stopped on an error of its own";
/// `_KNOWN`: a known error's pattern and its plain meaning, one `pattern => words` a line.
const KNOWN: &str = r"PLC Error => the wall mesh crossed itself at {spots}
Invalid boundary mesh \(overlapping facets\) => the wall mesh overlapped itself where two faces meet
Could not recover (?:the )?boundary mesh => the volume fill could not keep the wall mesh as its boundary
\b[UV] parameters out of range => a curved face of the CAD could not be read where it is trimmed
\bMemoryError\b|\bbad_alloc\b|Cannot allocate memory => it ran out of memory
Segmentation fault|SIGSEGV|core dumped => the mesher crashed
\bTimeout(?:Error|Expired)\b => it ran out of time
No elements in volume => it made no cells";
/// `_ENGINE_OF`: an engine's tool name and the engine it is, as `name=key` pairs.
const ENGINE_OF: &str = "snappyhexmesh multi-region=snappy_multiregion|snappyhexmesh=snappy|snappy hex mesh=snappy|\
    snappy=snappy|cfmesh=cfmesh|cartesianmesh=cfmesh|gmsh=gmsh|netgen=netgen|vmtk=vmtk|snap-grid=snapgrid";
/// `_INSIDE`: steps and libraries inside a mesher, as what they do.
const INSIDE: &str = "ftetwild=the last-resort fill|tetwild=the last-resort fill|tetgen=the tetrahedral fill|\
    mmg=the mesh improvement|splitmeshregions=the region split|hxt=the tetrahedral fill|delaunay=the tetrahedral fill|\
    meshadapt=the surface mesher|salome=the mesher|blockmesh=the background mesh|checkmesh=the mesh check|\
    decomposepar=the split across processors|reconstructparmesh=the join across processors|\
    surfacefeatureextract=the edge finder|castellatedmesh=the cell refinement";
const DETERMINERS: &str = "a an the this that these those its their your our my his her each every one any no another \
    which what whose same other";
const DIGIT: &str = r"[\p{Nd}&&\p{age:15.0}]";
const WORD: &str = r"[\p{L}\p{N}_&&\p{age:15.0}]";
const SPACE: &str = r"[\s\x{1C}-\x{1F}]";

// ------------------------------------------------------------------------------------------------
// Python's text rules (CPython 3.12, Unicode 15.0)

/// A Python pattern (the subset this module writes) as a fancy-regex one with Python's classes; with `ignorecase`,
/// each ASCII letter as the class `_sre` matches it under re.IGNORECASE. Inside a set (`[...]`) a letter, or a range
/// of letters, stands for its folded characters there, and `\b` is a backspace, as in Python.
/// `_sre`'s extra cases of a letter under re.IGNORECASE.
const FOLDS: [&str; 3] = ["k\\x{212A}", "s\\x{17F}", "i\\x{130}\\x{131}"];

pub fn translate(pattern: &str, ignorecase: bool) -> String {
    let folded = |c: char| {
        let (lo, up) = (c.to_ascii_lowercase(), c.to_ascii_uppercase());
        let more = FOLDS.iter().find_map(|x| x.strip_prefix(lo));
        format!("{lo}{up}{}", more.unwrap_or(""))
    };
    let (mut out, mut in_set, mut chars) = (String::new(), false, pattern.chars().peekable());
    while let Some(c) = chars.next() {
        match (c, chars.peek().copied()) {
            ('\\', Some(e)) => {
                chars.next();
                out.push_str(&match e {
                    'd' => DIGIT.to_owned(),
                    's' => SPACE.to_owned(),
                    'S' => SPACE.replacen('[', "[^", 1),
                    'w' => WORD.to_owned(),
                    'b' if in_set => "\\x{8}".to_owned(),
                    'b' => format!("(?:(?<={WORD})(?!{WORD})|(?<!{WORD})(?={WORD}))"),
                    e => format!("\\{e}"),
                });
            }
            ('[', _) if !in_set => {
                in_set = true;
                out.push('[');
                out.extend(chars.next_if_eq(&'^'));
                if chars.next_if_eq(&']').is_some() {
                    out.push_str("\\]");
                }
            }
            ('[' | '&' | '~', _) if in_set => out.extend(['\\', c]),
            (']', _) if in_set => (in_set, out) = (false, out + "]"),
            (c, _) if in_set && ignorecase && c.is_ascii_alphabetic() => {
                let mut ahead = chars.clone();
                let hi = (ahead.next() == Some('-')).then(|| ahead.next()).flatten();
                let same = |h: &char| h.is_ascii_lowercase() == c.is_ascii_lowercase();
                let hi = hi.filter(char::is_ascii_alphabetic).filter(same);
                if hi.is_some() {
                    chars = ahead;
                }
                (c..=hi.unwrap_or(c)).for_each(|l| out.push_str(&folded(l)));
            }
            (c, _) if ignorecase && c.is_ascii_alphabetic() => out += &format!("[{}]", folded(c)),
            (c, _) => out.push(c),
        }
    }
    out
}

pub fn compile(pattern: &str) -> Regex {
    // no step limit: Python's `re` has none, and a long message must still be read whole
    let mut regex = fancy_regex::RegexBuilder::new(pattern);
    regex.backtrack_limit(usize::MAX);
    regex.build().unwrap_or_else(|e| unreachable!("{e}"))
}

macro_rules! pattern {
    ($name:ident, $make:expr) => {
        fn $name() -> &'static Regex {
            static R: OnceLock<Regex> = OnceLock::new();
            R.get_or_init(|| compile(&$make))
        }
    };
}

/// `_NAMES`: every name a sentence may carry, longest first.
fn names() -> String {
    let mut all: Vec<String> = pairs(ENGINE_OF)
        .chain(pairs(INSIDE))
        .map(|(k, _)| k.to_owned())
        .collect();
    for t in TOOL_NAMES {
        let t = t.to_ascii_lowercase();
        if !all.contains(&t) {
            all.push(t);
        }
    }
    all.sort_by_key(|n| std::cmp::Reverse(n.chars().count()));
    all.join("|")
}

pattern!(point, translate(r"at point\s*\(", true));
pattern!(
    tool,
    translate(&format!(r"(?<![\w-])({})(?:'s)?(?![\w-])", names()), true)
);
pattern!(
    prefix,
    format!(
        r"^{SPACE}*(?:\[[A-Za-z_ \x{{212A}}\x{{17F}}\x{{130}}\x{{131}}]+\]{SPACE}*)*{}",
        translate(
            &format!(
                r"(?:(?:{})\s+(?:stopped|failed|crashed|error)\s*:?\s*)?",
                names()
            ),
            true
        )
    )
);
pattern!(
    code,
    translate(
        concat!(
            r#"\b[A-Z]\w*(?:Error|Exception)\b|Traceback|File "|\w::\w|\b0x[0-9a-f]{4,}\b|\b\w+\(\)|"#,
            r"\berrno\b|\[Errno|\b[\w-]+\.(?:inp|msh|json|py|log|dict|vtu|vtk|foam|so|cpp|h)\b"
        ),
        false
    )
);
pattern!(
    exc_prefix,
    translate(r"\b(?:[A-Z]\w*(?:Error|Exception)|Exception)\s*:\s*", false)
);
pattern!(repeat, translate(r"\b(mesh|fill)\s+", true));
pattern!(word_start, format!("^{WORD}"));
pattern!(articles, translate(r"\b(the|a|an)\s+(?:the|a|an)\s+", true));

fn known_rx() -> &'static [(Regex, &'static str)] {
    static R: OnceLock<Vec<(Regex, &str)>> = OnceLock::new();
    let row = |l: &'static str| {
        l.split_once(" => ")
            .map(|(p, w)| (compile(&translate(p, true)), w))
    };
    R.get_or_init(|| KNOWN.lines().filter_map(row).collect())
}

/// A `name=words|...` table's pairs.
fn pairs(table: &'static str) -> impl Iterator<Item = (&'static str, &'static str)> {
    table.split('|').filter_map(|p| p.split_once('='))
}

fn table(table: &'static str, key: &str) -> Option<&'static str> {
    pairs(table).find(|(k, _)| *k == key).map(|(_, v)| v)
}

pub fn found(r: &Regex, t: &str) -> bool {
    r.is_match(t).unwrap_or(false)
}

fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

fn unassigned(c: char) -> bool {
    get_general_category(c) == G::Unassigned
}

/// `_sre`'s `unicode_tolower`: the simple lowercase of one character.
fn simple_lower(c: char) -> char {
    let mut l = c.to_lowercase();
    match (c, l.next(), l.next()) {
        ('\u{130}', _, _) => 'i',
        (c, _, _) if unassigned(c) => c,
        (_, Some(one), None) => one,
        _ => c,
    }
}

/// `rx.sub(f, text)`: every match, left to right, replaced by what `f` makes of it.
pub fn sub(r: &Regex, text: &str, f: impl Fn(&Captures<'_>) -> String) -> String {
    let mut out = String::new();
    let mut last = 0;
    for c in r.captures_iter(text).filter_map(Result::ok) {
        let Some(m) = c.get(0) else { continue };
        out.push_str(&text[last..m.start()]);
        out.push_str(&f(&c));
        last = m.end();
    }
    out.push_str(&text[last..]);
    out
}

fn group(c: &Captures<'_>, i: usize) -> String {
    c.get(i).map_or_else(String::new, |m| m.as_str().to_owned())
}

// ------------------------------------------------------------------------------------------------

fn spots(text: &str) -> String {
    match point().find_iter(text).filter_map(Result::ok).count() {
        n if n <= 1 => "one spot".into(),
        n => format!("{n} spots"),
    }
}

fn meaning(text: &str) -> String {
    for (r, words) in known_rx() {
        if found(r, text) {
            return words.replace("{spots}", &spots(text));
        }
    }
    String::new()
}

/// Port of `known`: the plain meaning of a known mesher error in `text`, or ''.
pub fn known(text: String) -> Result<String, String> {
    Ok(meaning(&text))
}

/// `_engine_words`: the plain words for a tool's name, and whether they take an article.
fn words_for(name: &str) -> (String, bool) {
    let low = lower(name);
    if let Some(key) = table(ENGINE_OF, &low)
        && let Some(words) = lookup(MESH_ENGINES, key)
    {
        return (words.to_owned(), !NAMED_ENGINES.contains(&key));
    }
    let inside = table(INSIDE, &low).unwrap_or("the mesher");
    (inside.to_owned(), false)
}

fn with_article(words: &str, article: &str) -> String {
    if article.is_empty() {
        return words.to_owned();
    }
    let first: String = words.chars().take(1).collect();
    let art = match article {
        "a" if "aeiou".contains(lower(&first).as_str()) => "an",
        other => other,
    };
    format!("{art} {words}")
}

/// Port of `engine_words`: one engine named inside a sentence, as the user reads it.
pub fn engine_words(name: Value, article: Option<String>) -> Result<String, String> {
    let article = article.unwrap_or_default();
    let art = |key: &str| {
        if NAMED_ENGINES.contains(&key) {
            ""
        } else {
            article.as_str()
        }
    };
    let text = vocabulary_rs::port::str_or_empty(&name)?;
    let raw = text.trim_matches(space);
    if let Some(words) = lookup(MESH_ENGINES, raw) {
        return Ok(with_article(words, art(raw)));
    }
    let low = lower(raw);
    if let Some((key, words)) = MESH_ENGINES
        .iter()
        .find(|(_, v)| v.to_ascii_lowercase() == low)
    {
        return Ok(with_article(words, art(key)));
    }
    if table(ENGINE_OF, &low).is_some() || table(INSIDE, &low).is_some() {
        let (words, takes) = words_for(raw);
        return Ok(with_article(&words, if takes { &article } else { "" }));
    }
    Ok(without(raw))
}

/// `re.search(r"([A-Za-z]+)$", before)`: `$` also matches before a final newline.
fn last_word(before: &str) -> &str {
    let body = before.strip_suffix('\n').unwrap_or(before);
    &body[body
        .trim_end_matches(|c: char| c.is_ascii_alphabetic())
        .len()..]
}

/// One tool name as plain words, given what stood before it in the original text.
fn plain_name(text: &str, c: &Captures<'_>) -> String {
    let Some(m) = c.get(0) else {
        return String::new();
    };
    let (mut words, takes) = words_for(&group(c, 1));
    let possessive = lower(m.as_str()).ends_with("'s");
    let before = text[..m.start()].trim_end_matches([' ', '"', '\'', '(']);
    let prev = last_word(before).to_ascii_lowercase();
    if takes && (prev.is_empty() || !DETERMINERS.split_whitespace().any(|d| d == prev)) {
        words = with_article(&words, if possessive { "the" } else { "a" });
    }
    if possessive {
        words.push_str("'s");
    }
    if before.is_empty() || before.ends_with(['.', '!', '?', '\n']) {
        let mut chars = words.chars();
        words = chars
            .next()
            .map_or_else(String::new, |f| f.to_uppercase().chain(chars).collect());
    }
    words
}

/// `re.sub(r"\b(mesh|fill)\s+\1\b", r"\1", text, flags=re.I)`: the backreference compares simple lowercases.
fn said_once(s: &str) -> String {
    let (mut out, mut pos, mut last) = (String::new(), 0, 0);
    while let Ok(Some(c)) = repeat().captures_from_pos(s, pos) {
        let (Some(m), Some(g)) = (c.get(0), c.get(1)) else {
            break;
        };
        let want: Vec<char> = g.as_str().chars().collect();
        let next: Vec<char> = s[m.end()..].chars().take(want.len()).collect();
        let end = m.end() + next.iter().map(|c| c.len_utf8()).sum::<usize>();
        let same = next.len() == want.len()
            && want
                .iter()
                .zip(&next)
                .all(|(a, b)| simple_lower(*a) == simple_lower(*b));
        if same && !found(word_start(), &s[end..]) {
            out.push_str(&s[last..m.start()]);
            out.push_str(g.as_str());
            (pos, last) = (end, end);
        } else {
            pos = m.start() + s[m.start()..].chars().next().map_or(1, char::len_utf8);
        }
    }
    out.push_str(&s[last..]);
    out
}

fn without(text: &str) -> String {
    let out = said_once(&sub(tool(), text, |c| plain_name(text, c)));
    sub(articles(), &out, |c| format!("{} ", group(c, 1)))
}

/// Port of `without_tool_names`: every tool name replaced by the plain name of what it builds.
pub fn without_tool_names(text: String) -> Result<String, String> {
    Ok(without(&text))
}

/// Port of `plain_reason`: a mesher's reason as a user reads it.
pub fn plain_reason(text: Value) -> Result<String, String> {
    let raw = vocabulary_rs::port::str_or_empty(&text)?
        .split(space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    if raw.is_empty() {
        return Ok(String::new());
    }
    let said = meaning(&raw);
    if !said.is_empty() {
        return Ok(said);
    }
    let body = match prefix().find(&raw) {
        Ok(Some(m)) => format!("{}{}", &raw[..m.start()], &raw[m.end()..]),
        _ => raw.clone(),
    };
    let body = sub(exc_prefix(), &body, |_| String::new());
    let body = body.trim_matches([' ', ':']);
    if body.is_empty() || found(code(), body) {
        return Ok(OWN_ERROR.into());
    }
    Ok(without(body))
}

#[cfg(test)]
mod tests {

    #[test]
    fn a_set_keeps_its_ranges_under_ignorecase() {
        let cases = [
            (r"(?<![a-z])face", true, "Face 3", true),
            (r"(?<![a-z])face", true, "surface 3", false),
            (r"(?<![a-z])face", true, "SurFACE 3", false),
            (r"\bon\s+([a-z][a-z-]*)", true, "on the threads", true),
            (r"^[a-c]$", true, "B", true),
            (r"^[j-l]$", true, "\u{212A}", true),
            (r"^[^a-z]$", true, "Q", false),
            (r"^[\b]$", false, "\u{8}", true),
            (r"^[&~[]+$", false, "&~[", true),
            (r"^[]a]+$", false, "]a", true),
        ];
        for (p, i, t, hit) in cases {
            assert_eq!(found(&compile(&translate(p, i)), t), hit, "{p} on {t}");
        }
    }

    use super::*;

    #[test]
    fn a_long_text_is_read_to_its_end() {
        let engine = compile(&translate(r"\bengines?\b", true));
        assert!(found(&engine, &("x ".repeat(200_000) + "Engine")));
    }
    use serde_json::json;

    #[test]
    fn tool_names_become_what_they_build() {
        let w = |t: &str| without_tool_names(t.into()).unwrap();
        assert_eq!(
            w("I'd mesh this with snappyHexMesh. cfMesh would also work."),
            "I'd mesh this with a snapped cube mesh. An even-layer cube mesh would also work."
        );
        assert_eq!(w("the cfMesh layers"), "the even-layer cube mesh layers");
        assert_eq!(w("snappy's mesh mesh"), "The snapped cube mesh's mesh");
        let p = |t: &str| plain_reason(json!(t)).unwrap();
        assert_eq!(
            p(
                "gmsh stopped: Exception: PLC Error: Two facets intersect at point (1,2) at point (3)"
            ),
            "the wall mesh crossed itself at 2 spots"
        );
        assert_eq!(p("Traceback (most recent call last)"), OWN_ERROR);
        assert_eq!(
            engine_words(json!("bodyfit"), Some("the".into())).unwrap(),
            "hex core"
        );
        assert_eq!(
            engine_words(json!("snappyHexMesh"), Some("a".into())).unwrap(),
            "a snapped cube mesh"
        );
    }
}
