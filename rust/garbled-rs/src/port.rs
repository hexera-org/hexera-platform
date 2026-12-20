//! The Rust port of `src/meshpipeline/agents/intake/garbled.py` (`flaw_parts`): an intake reply that is not
//! fit to send. The module's regexes are matched as Python's `re` matches them on a str: leftmost match, `\s`
//! as `str.isspace`, `\b` against Python's word characters (Unicode 15.0 letters and numbers, and `_`),
//! `finditer` resuming where its last match ended.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use regex::Regex;
use serde_json::{Value, json};
use unicode_general_category::get_general_category;

/// Python's `\s` (`str.isspace`): Unicode White_Space and the four ASCII separators.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)
}

/// Python's `\w` on a str: a letter or a number in Unicode 15.0 (`str.isalnum`), or `_` (every L* and N*
/// category, and only those, is named "...Letter" or "...Number").
fn word(c: char) -> bool {
    let name = format!("{:?}", get_general_category(c));
    c == '_' || name.ends_with("Letter") || name.ends_with("Number")
}

/// How many `c` follow from `at` on.
fn run(line: &[char], at: usize, c: char) -> usize {
    line.get(at..)
        .map_or(0, |s| s.iter().take_while(|x| **x == c).count())
}

fn starts(s: &[char], at: usize, lit: &str) -> bool {
    let n = lit.chars().count();
    at + n <= s.len() && s[at..at + n].iter().copied().eq(lit.chars())
}

/// A pattern with no `\s`, `\w` or `\b`: the `regex` crate matches it as `re` does (leftmost, non-overlapping).
fn ascii(pattern: &'static str, cell: &'static OnceLock<Regex>) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pattern).unwrap_or_else(|e| unreachable!("{e}")))
}

/// `_FENCE.sub("\n", ...)`, then `_INLINE.sub("`code`", ...)`.
fn without_code(text: &str) -> String {
    static FENCE: OnceLock<Regex> = OnceLock::new();
    static INLINE: OnceLock<Regex> = OnceLock::new();
    let fenced = ascii(r"(?s)```.*?```", &FENCE).replace_all(text, "\n");
    ascii(r"`[^`\n]*`", &INLINE)
        .replace_all(&fenced, "`code`")
        .into_owned()
}

/// `_readable`: the prose lines, stripped, table rows and empty lines left out.
fn readable(text: &str) -> Vec<Vec<char>> {
    without_code(text)
        .split('\n')
        .map(|l| l.trim_matches(space))
        .filter(|l| !l.is_empty() && !l.contains('|'))
        .map(|l| l.chars().collect())
        .collect()
}

fn around(line: &[char], start: usize, end: usize) -> String {
    line[start.saturating_sub(40)..(end + 40).min(line.len())]
        .iter()
        .collect()
}

/// `(?:^|<punct>\s+)` (or `\*\*\s*` when `stars`) right before `p`.
fn opens(line: &[char], p: usize, punct: &str, stars: bool) -> bool {
    if p == 0 {
        return true;
    }
    let mut k = p;
    while k > 0 && space(line[k - 1]) {
        k -= 1;
    }
    (k < p && k > 0 && punct.contains(line[k - 1]))
        || (stars && k >= 2 && line[k - 2] == '*' && line[k - 1] == '*')
}

/// `_NEED`'s group: "Need", spaces, not "to" as a word, a lower-case letter, at most 80 more characters up to a
/// full stop that ends the sentence.
fn need(line: &[char]) -> Option<(usize, usize)> {
    (0..line.len())
        .filter(|&p| starts(line, p, "Need") && opens(line, p, ".!?", true))
        .find_map(|p| {
            let mut q = p + 4;
            let spaces = run(line, q, ' ');
            q += spaces;
            let to_word = starts(line, q, "to") && line.get(q + 2).is_none_or(|c| !word(*c));
            if spaces == 0 || to_word || !line.get(q).is_some_and(char::is_ascii_lowercase) {
                return None;
            }
            let k = (q + 1..line.len()).find(|&k| ".?!\n".contains(line[k]))?;
            let ends = line[k] == '.' && line.get(k + 1).is_none_or(|c| space(*c));
            (k - (q + 1) <= 80 && ends).then_some((p, k + 1))
        })
}

/// `_WAIT`'s group: "Wait." as a sentence of its own.
fn wait(line: &[char]) -> Option<(usize, usize)> {
    (0..line.len())
        .find(|&p| {
            starts(line, p, "Wait.")
                && opens(line, p, ".!?*", false)
                && line.get(p + 5).is_none_or(|c| space(*c))
        })
        .map(|p| (p, p + 5))
}

/// `_SAY` from `pos`: (group 1, group 2's span, the match's end) of the leftmost match.
fn say(line: &[char], pos: usize) -> Option<(String, usize, usize)> {
    (pos..line.len()).find_map(|i| {
        let j = (i..line.len())
            .find(|&j| space(line[j]))
            .unwrap_or(line.len());
        if j == i || !".!?".contains(line[j - 1]) {
            return None;
        }
        let gap = run(line, j, ' ');
        let s = j + gap;
        if gap == 0 || !starts(line, s, "say") {
            return None;
        }
        let after = run(line, s + 3, ' ');
        let d = s + 3 + after;
        if after == 0 || !line.get(d).is_some_and(char::is_ascii_digit) {
            return None;
        }
        let tail = line[d + 1..]
            .iter()
            .take(40)
            .take_while(|c| !".?!\n".contains(**c))
            .count();
        Some((line[i..j - 1].iter().collect(), s, d + 1 + tail))
    })
}

/// `_GAP`: a lower-case letter or comma, two spaces or more, a lower-case letter.
fn gap(line: &[char]) -> Option<(usize, usize)> {
    static GAP: OnceLock<Regex> = OnceLock::new();
    let text: String = line.iter().collect();
    let m = ascii(r"[a-z,] {2,}[a-z]", &GAP).find(&text)?;
    // byte offsets to character offsets
    Some((
        text[..m.start()].chars().count(),
        text[..m.end()].chars().count(),
    ))
}

/// `_HEDGE_IT`: "approximately" or "roughly" starting a word, spaces, "it", spaces, a digit.
fn hedge_it(line: &[char]) -> Option<(usize, usize)> {
    (0..line.len()).find_map(|i| {
        if i > 0 && word(line[i - 1]) {
            return None;
        }
        ["approximately", "roughly"].iter().find_map(|h| {
            if !starts(line, i, h) {
                return None;
            }
            let mut k = i + h.len();
            let a = run(line, k, ' ');
            k += a;
            if a == 0 || !starts(line, k, "it") {
                return None;
            }
            k += 2;
            let b = run(line, k, ' ');
            k += b;
            (b > 0 && line.get(k).is_some_and(char::is_ascii_digit)).then_some((i, k + 1))
        })
    })
}

/// `_ABBREVIATIONS`, against `group(1).lower().rstrip(".")`: only an ASCII spelling can lower into one.
fn abbreviation(text: &str) -> bool {
    const ABBREVIATIONS: [&str; 11] = [
        "e.g", "i.e", "etc", "approx", "vs", "cf", "ca", "incl", "resp", "no", "fig",
    ];
    text.is_ascii() && ABBREVIATIONS.contains(&text.to_ascii_lowercase().trim_end_matches('.'))
}

/// Port of `flaw_parts`: (kind, rule, fragment) of the first thing that makes `text` unfit to send, or None.
pub fn flaw_parts(text: String) -> Result<Option<Value>, String> {
    let found = |kind: &str, rule: &str, fragment: String| {
        Ok(Some(json!({ "$tuple": [kind, rule, fragment] })))
    };
    for line in readable(&text) {
        for (rule, got) in [("need", need(&line)), ("wait", wait(&line))] {
            if let Some((s, e)) = got {
                return found("note", rule, around(&line, s, e));
            }
        }
        let mut pos = 0;
        while let Some((first, s, e)) = say(&line, pos) {
            if !abbreviation(&first) {
                return found("note", "say", around(&line, s, e));
            }
            pos = e;
        }
        for (rule, got) in [("gap", gap(&line)), ("hedge_it", hedge_it(&line))] {
            if let Some((s, e)) = got {
                return found("hole", rule, around(&line, s, e));
            }
        }
    }
    Ok(None)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rule(text: &str) -> Option<String> {
        flaw_parts(text.to_owned())
            .unwrap()
            .map(|v| v["$tuple"][1].as_str().unwrap_or("").to_owned())
    }

    #[test]
    fn finds_the_transcripts_flaws_and_leaves_prose() {
        assert_eq!(
            rule("about Layer? Need avoid unclear. say 8 prism layers").as_deref(),
            Some("need")
        );
        assert_eq!(
            rule("_layers unspecified?** Wait. Need sensible count.").as_deref(),
            Some("need")
        );
        assert_eq!(rule("Done. Wait. Then more").as_deref(), Some("wait"));
        assert_eq!(
            rule("It is unclear. say 8 prism layers").as_deref(),
            Some("say")
        );
        assert_eq!(rule("Use e.g. say 5 layers").as_deref(), None);
        assert_eq!(rule("about  layer inflation").as_deref(), Some("gap"));
        assert_eq!(
            rule("and approximately it 5 prism layers").as_deref(),
            Some("hedge_it")
        );
        assert_eq!(rule("Need a finer mesh near the wall?").as_deref(), None);
        assert_eq!(rule("Need to refine.").as_deref(), None);
        assert_eq!(
            rule("```\nabout  x\n```\n| a  b |\n`x  y`").as_deref(),
            None
        );
        assert_eq!(rule("refine around it 5 mm").as_deref(), None);
    }

    #[test]
    fn say_resumes_where_its_last_match_ended() {
        // the first match (after "e.g") runs to the next stop, so the second starts inside "e.g." and reads ".g"
        assert_eq!(rule("Use e.g. say 5 e.g. say 6").as_deref(), Some("say"));
    }
}
