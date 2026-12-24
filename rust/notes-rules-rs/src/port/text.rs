//! Python's text rules as these rules use them (CPython 3.12, Unicode 15.0): `re` patterns run as `_sre` runs them -
//! `\d`, `\w`/`\b` kept to Unicode 15.0, `\s` as `str.isspace`, `$` before a final newline, IGNORECASE as `_sre`
//! folds (a character's simple lowercase, with `re._casefix`'s extra cases) - and found, split and substituted with
//! Python 3.7's rule for empty matches; `str.split`, `str.strip`, `str.isdigit` and `float()` of Unicode digits.

use std::collections::HashMap;
use std::sync::OnceLock;

use fancy_regex::Regex;
use unicode_general_category::{GeneralCategory as G, get_general_category};

const DIGIT: &str = r"[\p{Nd}&&\p{age:15.0}]";
const NOT_DIGIT: &str = r"[^\p{Nd}&&\p{age:15.0}]";
const WORD: &str = r"[\p{L}\p{N}_&&\p{age:15.0}]";
const NOT_WORD: &str = r"[^\p{L}\p{N}_&&\p{age:15.0}]";
const SPACE: &str = r"[\s\x{1C}-\x{1F}]";
const NOT_SPACE: &str = r"[^\s\x{1C}-\x{1F}]";

/// `re._casefix._EXTRA_CASES`: lowercase letters `_sre` also takes for one another under IGNORECASE.
const EXTRA: [&[char]; 24] = [
    &['i', '\u{131}'],
    &['s', '\u{17f}'],
    &['\u{b5}', '\u{3bc}'],
    &['\u{345}', '\u{3b9}', '\u{1fbe}'],
    &['\u{390}', '\u{1fd3}'],
    &['\u{3b0}', '\u{1fe3}'],
    &['\u{3b2}', '\u{3d0}'],
    &['\u{3b5}', '\u{3f5}'],
    &['\u{3b8}', '\u{3d1}'],
    &['\u{3ba}', '\u{3f0}'],
    &['\u{3c0}', '\u{3d6}'],
    &['\u{3c1}', '\u{3f1}'],
    &['\u{3c2}', '\u{3c3}'],
    &['\u{3c6}', '\u{3d5}'],
    &['\u{432}', '\u{1c80}'],
    &['\u{434}', '\u{1c81}'],
    &['\u{43e}', '\u{1c82}'],
    &['\u{441}', '\u{1c83}'],
    &['\u{442}', '\u{1c84}', '\u{1c85}'],
    &['\u{44a}', '\u{1c86}'],
    &['\u{463}', '\u{1c87}'],
    &['\u{1c88}', '\u{a64b}'],
    &['\u{1e61}', '\u{1e9b}'],
    &['\u{fb05}', '\u{fb06}'],
];

fn unassigned(c: char) -> bool {
    get_general_category(c) == G::Unassigned
}

/// `_sre.unicode_tolower`: a character's simple lowercase (none for what Unicode 15.0 has not assigned).
pub fn lower1(c: char) -> char {
    if c == '\u{130}' {
        return 'i';
    }
    if unassigned(c) {
        return c;
    }
    let mut l = c.to_lowercase();
    match (l.next(), l.next()) {
        (Some(x), None) if !unassigned(x) => x,
        _ => c,
    }
}

/// What IGNORECASE compares a character by: its simple lowercase, one of `EXTRA`'s groups as its first.
pub fn fold_key(c: char) -> char {
    let l = lower1(c);
    EXTRA.iter().find(|g| g.contains(&l)).map_or(l, |g| g[0])
}

/// Every character whose simple lowercase is another one, by that lowercase.
fn uppers() -> &'static HashMap<char, Vec<char>> {
    static U: OnceLock<HashMap<char, Vec<char>>> = OnceLock::new();
    U.get_or_init(|| {
        let mut m: HashMap<char, Vec<char>> = HashMap::new();
        for c in (0..=0x10_FFFF_u32).filter_map(char::from_u32) {
            let l = lower1(c);
            if l != c {
                m.entry(l).or_default().push(c);
            }
        }
        m
    })
}

/// The characters `_sre` matches `c` with under IGNORECASE (`c` itself first).
pub fn alike(c: char) -> Vec<char> {
    let k = fold_key(c);
    let group: &[char] = EXTRA.iter().find(|g| g[0] == k).map_or(&[], |g| g);
    let own = [k];
    let mut out = vec![c];
    for l in if group.is_empty() { &own[..] } else { group } {
        for x in std::iter::once(l).chain(uppers().get(l).into_iter().flatten()) {
            if !out.contains(x) && fold_key(*x) == k {
                out.push(*x);
            }
        }
    }
    out
}

fn lit(c: char) -> String {
    if c.is_ascii_alphanumeric() {
        c.to_string()
    } else {
        format!("\\x{{{:x}}}", u32::from(c))
    }
}

fn one(c: char, ic: bool) -> String {
    let all = if ic { alike(c) } else { vec![c] };
    if all.len() == 1 {
        return lit(c);
    }
    format!(
        "[{}]",
        all.iter()
            .map(|x| format!("\\x{{{:x}}}", u32::from(*x)))
            .collect::<String>()
    )
}

fn category(e: char) -> Option<&'static str> {
    Some(match e {
        'd' => DIGIT,
        'D' => NOT_DIGIT,
        'w' => WORD,
        'W' => NOT_WORD,
        's' => SPACE,
        'S' => NOT_SPACE,
        _ => return None,
    })
}

fn escaped(e: char) -> char {
    match e {
        'n' => '\n',
        't' => '\t',
        'r' => '\r',
        'f' => '\u{c}',
        'v' => '\u{b}',
        'a' => '\u{7}',
        'b' => '\u{8}',
        e => e,
    }
}

/// A Python pattern as a fancy-regex one with Python's classes and, under IGNORECASE (`ic`), `_sre`'s folding.
pub fn translate(pattern: &str, ic: bool) -> String {
    let cs: Vec<char> = pattern.chars().collect();
    let (mut out, mut i) = (String::new(), 0);
    while i < cs.len() {
        let c = cs[i];
        match c {
            '\\' => {
                let e = cs.get(i + 1).copied().unwrap_or('\\');
                i += 2;
                out += &match (e, category(e)) {
                    (_, Some(cls)) => cls.to_owned(),
                    ('b', _) => format!("(?:(?<={WORD})(?!{WORD})|(?<!{WORD})(?={WORD}))"),
                    ('B', _) => format!("(?:(?<={WORD})(?={WORD})|(?<!{WORD})(?!{WORD}))"),
                    ('A', _) => r"\A".to_owned(),
                    ('Z', _) => r"\z".to_owned(),
                    (e, _) => one(escaped(e), ic),
                };
            }
            '[' => {
                let (cls, next) = set(&cs, i + 1, ic);
                out += &cls;
                i = next;
            }
            '$' => {
                out += r"(?=\n?\z)";
                i += 1;
            }
            '(' if cs.get(i + 1) == Some(&'?') => {
                let head: String = cs[i..].iter().take(4).collect();
                let n = ["(?<=", "(?<!"]
                    .iter()
                    .find(|h| head.starts_with(*h))
                    .map_or(3, |_| 4);
                out.extend(&cs[i..i + n]);
                i += n;
            }
            '{' => {
                let end = cs[i..].iter().position(|x| *x == '}').map(|p| i + p);
                let quant = end.filter(|e| {
                    cs[i + 1..*e]
                        .iter()
                        .all(|x| x.is_ascii_digit() || *x == ',')
                });
                match quant {
                    Some(e) => {
                        out.extend(&cs[i..=e]);
                        i = e + 1;
                    }
                    None => {
                        out += &lit('{');
                        i += 1;
                    }
                }
            }
            '.' | '^' | '(' | ')' | '|' | '*' | '+' | '?' => {
                out.push(c);
                i += 1;
            }
            c => {
                out += &one(c, ic);
                i += 1;
            }
        }
    }
    out
}

/// A `[...]` set from just past its `[`: the class and where the pattern goes on.
fn set(cs: &[char], mut i: usize, ic: bool) -> (String, usize) {
    let mut out = String::from("[");
    if cs.get(i) == Some(&'^') {
        out.push('^');
        i += 1;
    }
    let item = |i: usize| -> (Result<char, &'static str>, usize) {
        match cs.get(i) {
            Some('\\') => {
                let e = cs.get(i + 1).copied().unwrap_or('\\');
                (category(e).ok_or(escaped(e)).map_or_else(Ok, Err), i + 2)
            }
            c => (Ok(c.copied().unwrap_or(']')), i + 1),
        }
    };
    let chars = |a: char, b: char| -> String {
        let mut s = String::new();
        for c in (u32::from(a)..=u32::from(b)).filter_map(char::from_u32) {
            for x in if ic { alike(c) } else { vec![c] } {
                s += &format!("\\x{{{:x}}}", u32::from(x));
            }
        }
        s
    };
    let mut first = true;
    while i < cs.len() && (cs[i] != ']' || first) {
        first = false;
        let (got, next) = item(i);
        i = next;
        match got {
            Err(cls) => out += cls,
            Ok(a) if cs.get(i) == Some(&'-') && cs.get(i + 1).is_some_and(|x| *x != ']') => {
                let (b, next) = item(i + 1);
                i = next;
                match b {
                    Ok(b) if ic => out += &chars(a, b),
                    Ok(b) => out += &format!("\\x{{{:x}}}-\\x{{{:x}}}", u32::from(a), u32::from(b)),
                    Err(cls) => out += &(chars(a, a) + "\\x{2d}" + cls),
                }
            }
            Ok(a) => out += &chars(a, a),
        }
    }
    (out + "]", i + 1)
}

/// A compiled Python pattern.
pub struct Rx(Regex);

/// Where a match and each of its groups lie, in bytes (None: a group that took no part).
pub type Spans = Vec<Option<(usize, usize)>>;

impl Rx {
    pub fn new(pattern: &str, ic: bool) -> Self {
        let mut b = fancy_regex::RegexBuilder::new(&translate(pattern, ic));
        // no step limit: Python's `re` has none
        b.backtrack_limit(usize::MAX);
        // INFALLIBLE: every pattern is a fixed one of these rules' own; the recorded cases compile each
        Self(b.build().unwrap_or_else(|e| unreachable!("{pattern}: {e}")))
    }

    /// The leftmost match at or after `pos`.
    fn at(&self, t: &str, pos: usize) -> Option<Spans> {
        let caps = self.0.captures_from_pos(t, pos).ok().flatten()?;
        Some(
            caps.iter()
                .map(|g| g.map(|m| (m.start(), m.end())))
                .collect(),
        )
    }

    /// `rx.search(t)`.
    pub fn search(&self, t: &str) -> Option<Spans> {
        self.at(t, 0)
    }

    /// `bool(rx.search(t))`.
    pub fn found(&self, t: &str) -> bool {
        self.0.is_match(t).unwrap_or(false)
    }

    /// `rx.match(t, pos)`.
    pub fn match_at(&self, t: &str, pos: usize) -> Option<Spans> {
        self.at(t, pos)
            .filter(|m| m[0].is_some_and(|(s, _)| s == pos))
    }

    /// `rx.finditer(t)`: an empty match is taken right after another match, never twice at one place (each pattern
    /// here prefers its longest match, so after an empty one only the next place can match).
    pub fn all(&self, t: &str) -> Vec<Spans> {
        let (mut out, mut pos, mut empty) = (Vec::new(), 0, false);
        loop {
            let got = match self.at(t, pos) {
                Some(m) if empty && m[0] == Some((pos, pos)) => match t[pos..].chars().next() {
                    Some(c) => self.at(t, pos + c.len_utf8()),
                    None => None,
                },
                other => other,
            };
            let Some(m) = got else { break };
            let Some((s, e)) = m[0] else { break };
            out.push(m);
            (pos, empty) = (e, s == e);
        }
        out
    }

    /// `rx.split(t)` (no groups).
    pub fn split<'a>(&self, t: &'a str) -> Vec<&'a str> {
        let mut last = 0;
        let mut out = Vec::new();
        for m in self.all(t) {
            if let Some((s, e)) = m[0] {
                out.push(&t[last..s]);
                last = e;
            }
        }
        out.push(&t[last..]);
        out
    }

    /// `rx.sub(f, t)`.
    pub fn sub(&self, t: &str, f: impl Fn(&Spans) -> String) -> String {
        let (mut out, mut last) = (String::new(), 0);
        for m in self.all(t) {
            if let Some((s, e)) = m[0] {
                out.push_str(&t[last..s]);
                out.push_str(&f(&m));
                last = e;
            }
        }
        out + &t[last..]
    }

    /// `rx.findall(t)` of a pattern with groups: each group's text ("" where it took no part).
    pub fn findall<'a>(&self, t: &'a str) -> Vec<Vec<&'a str>> {
        let text = |g: &Option<(usize, usize)>| g.map_or("", |(s, e)| &t[s..e]);
        self.all(t)
            .iter()
            .map(|m| m[1..].iter().map(text).collect())
            .collect()
    }

    /// The whole match of each `rx.finditer(t)`.
    pub fn texts<'a>(&self, t: &'a str) -> Vec<&'a str> {
        let all = self.all(t);
        all.iter()
            .filter_map(|m| m[0].map(|(s, e)| &t[s..e]))
            .collect()
    }
}

/// A group's text.
pub fn group<'a>(t: &'a str, m: &Spans, i: usize) -> Option<&'a str> {
    m.get(i).copied().flatten().map(|(s, e)| &t[s..e])
}

/// A pattern compiled once.
#[macro_export]
macro_rules! rx {
    (pub $name:ident, $pattern:expr, $ic:expr) => {
        pub fn $name() -> &'static $crate::port::text::Rx {
            static R: std::sync::OnceLock<$crate::port::text::Rx> = std::sync::OnceLock::new();
            R.get_or_init(|| $crate::port::text::Rx::new(&$pattern, $ic))
        }
    };
    ($name:ident, $pattern:expr, $ic:expr) => {
        fn $name() -> &'static $crate::port::text::Rx {
            static R: std::sync::OnceLock<$crate::port::text::Rx> = std::sync::OnceLock::new();
            R.get_or_init(|| $crate::port::text::Rx::new(&$pattern, $ic))
        }
    };
}

/// `str.isspace` for one character.
pub fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// `str.strip()`.
pub fn strip(s: &str) -> &str {
    s.trim_matches(space)
}

/// `str.split()`.
pub fn words(s: &str) -> Vec<&str> {
    s.split(space).filter(|w| !w.is_empty()).collect()
}

/// `\w` for one character.
pub fn is_word(c: char) -> bool {
    c == '_'
        || matches!(
            get_general_category(c),
            G::UppercaseLetter
                | G::LowercaseLetter
                | G::TitlecaseLetter
                | G::ModifierLetter
                | G::OtherLetter
                | G::DecimalNumber
                | G::LetterNumber
                | G::OtherNumber
        )
}

fn decimal(c: char) -> bool {
    get_general_category(c) == G::DecimalNumber
}

/// `str.isdigit` for one character: a decimal digit, or one of the digits Unicode 15.0 gives no decimal value.
pub fn is_digit(c: char) -> bool {
    const MORE: [(u32, u32); 20] = [
        (0xb2, 0xb3),
        (0xb9, 0xb9),
        (0x1369, 0x1371),
        (0x19da, 0x19da),
        (0x2070, 0x2070),
        (0x2074, 0x2079),
        (0x2080, 0x2089),
        (0x2460, 0x2468),
        (0x2474, 0x247c),
        (0x2488, 0x2490),
        (0x24ea, 0x24ea),
        (0x24f5, 0x24fd),
        (0x24ff, 0x24ff),
        (0x2776, 0x277e),
        (0x2780, 0x2788),
        (0x278a, 0x2792),
        (0x10a40, 0x10a43),
        (0x10e60, 0x10e68),
        (0x11052, 0x1105a),
        (0x1f100, 0x1f10a),
    ];
    let n = u32::from(c);
    decimal(c) || MORE.iter().any(|(a, b)| (*a..=*b).contains(&n))
}

/// A text with each Unicode decimal digit as its ASCII one (what `float()` and `int()` read them as): every
/// decimal digit of Unicode 15.0 is in a run of whole 0-9 sets.
pub fn ascii_digits(s: &str) -> String {
    s.chars()
        .map(|c| {
            if c.is_ascii() || !decimal(c) {
                return c;
            }
            let mut start = u32::from(c);
            while char::from_u32(start - 1).is_some_and(decimal) {
                start -= 1;
            }
            char::from_digit((u32::from(c) - start) % 10, 10).unwrap_or(c)
        })
        .collect()
}

/// `float(s)` of digits the patterns took (`\d+(?:\.\d+)?`), spaces round them allowed; None where it raises.
pub fn float_of(s: &str) -> Option<f64> {
    let t = ascii_digits(strip(s));
    let ok = !t.is_empty()
        && t.chars()
            .all(|c| c.is_ascii_digit() || matches!(c, '.' | '-' | '+'));
    if ok { t.parse().ok() } else { None }
}

/// `s[:n]`.
pub fn first(s: &str, n: usize) -> &str {
    s.char_indices().nth(n).map_or(s, |(i, _)| &s[..i])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ignorecase_takes_sre_cases() {
        let k = Rx::new("k", true);
        assert!(k.found("\u{212a}") && k.found("K"));
        let s = Rx::new("[a-z]+", true);
        assert_eq!(s.texts("\u{17f}\u{130}x"), vec!["\u{17f}\u{130}x"]);
        assert!(Rx::new("\u{b5}m", true).found("\u{39c}M"));
        assert!(!Rx::new("i", false).found("I"));
    }

    #[test]
    fn empty_matches_split_as_python() {
        let r = Rx::new(r"\s*", false);
        assert_eq!(r.split("a b"), vec!["", "a", "", "b", ""]);
        let blocks = Rx::new(r"(?=\[n\d+\] \()", false);
        assert_eq!(
            blocks.split("x[n1] (a)[n2] (b)"),
            vec!["x", "[n1] (a)", "[n2] (b)"]
        );
        assert_eq!(Rx::new(r"[.;]+$", false).split("a.\n"), vec!["a", "\n"]);
    }

    #[test]
    fn digits_read_as_python() {
        assert_eq!(float_of("\u{663}.\u{665}"), Some(3.5));
        assert!(is_digit('\u{b2}') && !is_word('-') && is_word('\u{b2}'));
    }
}
