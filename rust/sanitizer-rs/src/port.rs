//! The Rust port of `src/meshpipeline/trace/sanitizer.py`: every public payload scrubbed of secrets, private
//! locations and model/provider identity, in both trace modes. The patterns run as CPython 3.12's `re` runs them
//! (engine-text-rs's `translate`: `\b`, `\s` and IGNORECASE as `_sre` reads them). A lone surrogate (a text cut
//! mid-emoji) is carried as turn-rs's `carry` carries it.
//!
//! `_identity_terms` also takes the str values of `settings.policy` attributes whose upper-case name holds MODEL,
//! PROVIDER or DEPLOYMENT; that module has no such attribute, so the terms are the four fixed patterns below.

#![forbid(unsafe_code)]

/// The sanitizer on values already carried (lone surrogates as turn-rs's `carry` holds them), for the ports that
/// scrub as they build a payload.
pub mod clean {
    use std::sync::OnceLock;

    use engine_text_rs::port::{compile, sub, translate};
    use fancy_regex::{Captures, Regex};
    use serde_json::{Map, Value, json};
    use turn_rs::port::carry::{answer, reprs_back, unlone};
    use turn_rs::port::dicts::{dict_value, items_of, marker};
    use turn_rs::port::{dumps_sorted, py_str};

    pub const REDACTED: &str = "[redacted]";
    pub const MODEL_MARK: &str = "[model]";
    pub const TRUNCATED: &str = "…[truncated]";

    pub const MAX_STRING: i64 = 4_000;
    const MAX_ITEMS: usize = 100;
    const MAX_KEYS: usize = 60;
    const MAX_DEPTH: usize = 6;
    const MAX_TOTAL: usize = 60_000;

    const SECRET_KEY: &str = concat!(
        r"(api[_-]?key|secret|password|passwd|token|bearer|authorization|auth[_-]?header|",
        r"cookie|session[_-]?id|credential|private[_-]?key|access[_-]?key|signature|",
        r"connection[_-]?string|dsn|database[_-]?url|redis[_-]?url|conn[_-]?str)"
    );
    const IDENTITY_KEY: &str = concat!(
        r"^(model|model[_-]?name|model[_-]?id|model[_-]?version|model[_-]?alias|",
        r"provider|provider[_-]?name|provider[_-]?id|deployment|deployment[_-]?name|",
        r"route|router|routing|system[_-]?fingerprint|fingerprint|fallback[_-]?model|",
        r"inference[_-]?backend|engine[_-]?backend|llm|llm[_-]?model)$"
    );
    const PATH_KEY: &str = r"(path|dir|directory|root|workspace|location|file)$";
    const CONTROL: &str = r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]";
    const MARKS: &str = r"(?:\[model\][\s,·/|-]*){2,}";

    /// A Python pattern as the regex crates run it; `$` (no MULTILINE) also matches before a final newline.
    fn python(pattern: &str, ignorecase: bool) -> Regex {
        compile(&translate(pattern, ignorecase).replace('$', r"(?=\n?\z)"))
    }

    macro_rules! pattern {
        ($name:ident, $text:expr, $ignorecase:expr) => {
            fn $name() -> &'static Regex {
                static R: OnceLock<Regex> = OnceLock::new();
                R.get_or_init(|| python(&$text, $ignorecase))
            }
        };
    }

    pattern!(secret_key, SECRET_KEY, true);
    pattern!(identity_key, IDENTITY_KEY, true);
    pattern!(path_key, PATH_KEY, true);
    pattern!(control, CONTROL, false);
    pattern!(marks, MARKS, false);

    /// `_VALUE_PATTERNS`: each pattern, whether it ignores case, and its replacement as `re.sub` reads it.
    fn value_patterns() -> &'static [(Regex, String)] {
        static R: OnceLock<Vec<(Regex, String)>> = OnceLock::new();
        R.get_or_init(|| {
            let rows: [(&str, bool, String); 10] = [
                (
                    r"\b[Bb]earer\s+[A-Za-z0-9._\-]{8,}",
                    false,
                    format!("Bearer {REDACTED}"),
                ),
                (
                    concat!(
                        r#"https?://[^\s\"']*[?&](?:X-Amz-Signature|X-Goog-Signature|"#,
                        r#"Signature|sig|token|access_key|AWSAccessKeyId|Expires)=[^\s\"'&]+[^\s\"']*"#
                    ),
                    true,
                    REDACTED.into(),
                ),
                (
                    r"\bhx_live_[A-Za-z0-9]{12}_[A-Za-z0-9_\-]{16,}",
                    false,
                    REDACTED.into(),
                ),
                (
                    r"\b(?:sk|pk|rk|api|tok|ghp|gho|xox[abps])[-_][A-Za-z0-9_\-]{16,}",
                    false,
                    REDACTED.into(),
                ),
                (
                    r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}",
                    false,
                    REDACTED.into(),
                ),
                (
                    r"\b([a-z][a-z0-9+.\-]*://)[^\s/:@]+:[^\s/@]+@",
                    false,
                    r"\1".to_owned() + REDACTED + "@",
                ),
                (
                    r#"\b(?:redis|postgres(?:ql)?|amqp|mongodb)://[^\s\"']+"#,
                    true,
                    REDACTED.into(),
                ),
                (
                    r#"/srv/workspaces/[^\s\"',)]*"#,
                    false,
                    "<workspace>".into(),
                ),
                (
                    r#"(?:/home/[^/\s\"',)]+|/Users/[^/\s\"',)]+|/root)(?=[/\s\"',)]|$)"#,
                    false,
                    "<home>".into(),
                ),
                (r#"\b[A-Za-z]:\\\\[^\s\"',)]+"#, false, "<path>".into()),
            ];
            rows.into_iter()
                .map(|(p, i, r)| (python(p, i), r))
                .collect()
        })
    }

    /// `_IDENTITY_TERMS`: names of model families and providers, and system fingerprints.
    fn identity_terms() -> &'static [Regex] {
        static R: OnceLock<Vec<Regex>> = OnceLock::new();
        R.get_or_init(|| {
            let tail = concat!(
                r"(?:[-_/ ](?:[a-z]*[0-9][a-z0-9.]*",
                r"|mini|turbo|pro|max|lite|instruct|chat|base|preview|opus|sonnet|haiku",
                r"|flash|ultra|nano|small|medium|large|thinking))*"
            );
            let qual = concat!(
                r"(?:[-_/ ](?:mini|turbo|pro|max|lite|instruct|chat|base|preview|opus",
                r"|sonnet|haiku|flash|ultra|nano|small|medium|large|thinking))"
            );
            let families = concat!(
                r"\b(?:gpt|glm|claude|gemini|llama|mistral|mixtral|qwen|kimi|deepseek|",
                r"command[- ]?r|jamba)\b"
            )
            .to_owned()
                + tail;
            let ambiguous = r"\b(?:phi|yi|nova|titan|grok)\b".to_owned()
                + qual
                + r"*"
                + r"(?:[-_/ ][a-z]*[0-9][a-z0-9.]*)"
                + tail;
            let providers = concat!(
                r"\b(?:openai|anthropic|google|deepmind|mistralai|moonshotai|zai-org|",
                r"together(?:ai)?|groq|fireworks|bedrock|vertex|azure openai|openrouter|",
                r"deepinfra|novita|hyperbolic)\b"
            );
            vec![
                python(&families, true),
                python(&ambiguous, true),
                python(providers, true),
                python(r"\bfp_[0-9a-f]{8,}\b", false),
            ]
        })
    }

    /// A `re.sub` template: `\1` .. `\9` are the groups, any other character is itself.
    fn expand(template: &str, c: &Captures<'_>) -> String {
        let mut out = String::new();
        let mut chars = template.chars().peekable();
        while let Some(ch) = chars.next() {
            let group = chars
                .peek()
                .and_then(|d| d.to_digit(10))
                .filter(|_| ch == '\\');
            match group {
                Some(n) => {
                    chars.next();
                    out.push_str(c.get(n as usize).map_or("", |m| m.as_str()));
                }
                None => out.push(ch),
            }
        }
        out
    }

    /// `text[:limit]`: the first `limit` characters, a negative limit counting from the end.
    fn head(text: &str, limit: i64) -> String {
        let n = i64::try_from(text.chars().count()).unwrap_or(i64::MAX);
        let keep = if limit < 0 { (n + limit).max(0) } else { limit };
        text.chars()
            .take(usize::try_from(keep).unwrap_or(usize::MAX))
            .collect()
    }

    /// `scrub_text(text, limit=limit)` of a str (lone surrogates carried).
    pub fn scrub(text: &str, limit: i64) -> String {
        let mut text = text.to_owned();
        for (pat, repl) in value_patterns() {
            text = sub(pat, &text, |c| expand(repl, c));
        }
        for pat in identity_terms() {
            text = sub(pat, &text, |_| MODEL_MARK.to_owned());
        }
        text = sub(control(), &text, |_| String::new());
        text = sub(marks(), &text, |_| MODEL_MARK.to_owned() + " ");
        if i64::try_from(text.chars().count()).unwrap_or(i64::MAX) > limit {
            text = head(&text, limit) + TRUNCATED;
        }
        text
    }

    /// `str(text)` of a value already carried: a str as it is, anything else as Python prints it.
    pub fn text_of(v: &Value) -> Result<String, String> {
        match (marker(v), v) {
            (None, Value::String(s)) => Ok(s.clone()),
            (Some(("$set", Value::Array(a))), _) if a.is_empty() => Ok("set()".into()),
            (Some(("$set", Value::Array(a))), _) => {
                let listed = py_str(&Value::Array(a.clone()))?;
                let inner = listed.get(1..listed.len() - 1).unwrap_or_default();
                Ok(reprs_back(&format!("{{{inner}}}")))
            }
            (Some(("$bytes", Value::Array(b))), _) => Ok(bytes_repr(b)),
            _ => Ok(reprs_back(&py_str(v)?)),
        }
    }

    /// `repr(b)` of a bytes value.
    fn bytes_repr(b: &[Value]) -> String {
        let bytes: Vec<u8> = b
            .iter()
            .filter_map(|x| u8::try_from(x.as_u64()?).ok())
            .collect();
        let quote = if bytes.contains(&b'\'') && !bytes.contains(&b'"') {
            '"'
        } else {
            '\''
        };
        let one = |c: u8| match c {
            b'\t' => "\\t".to_owned(),
            b'\n' => "\\n".to_owned(),
            b'\r' => "\\r".to_owned(),
            b'\\' => "\\\\".to_owned(),
            c if char::from(c) == quote => format!("\\{quote}"),
            b' '..=b'~' => char::from(c).to_string(),
            c => format!("\\x{c:02x}"),
        };
        format!(
            "b{quote}{}{quote}",
            bytes.into_iter().map(one).collect::<String>()
        )
    }

    fn found(r: &Regex, text: &str) -> bool {
        r.is_match(text).unwrap_or(false)
    }

    /// `str.strip()`: Python's whitespace (`str.isspace`) off both ends.
    fn strip(s: &str) -> &str {
        s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
    }

    /// An object the bindings could only describe (an instance, a repr): no data with a public shape.
    fn described(m: &Map<String, Value>) -> bool {
        m.len() == 2
            && ((m.contains_key("$object") && m.contains_key("attrs"))
                || (m.contains_key("$repr") && m.contains_key("text")))
    }

    /// A dict's items when the value is a dict (`isinstance(v, dict)`), None for anything else.
    pub fn dict_items(v: &Value) -> Option<Vec<(Value, Value)>> {
        match v {
            Value::Object(m) if described(m) => None,
            _ => items_of(v),
        }
    }

    fn listed(items: &[Value], depth: usize) -> Value {
        let mut out: Vec<Value> = items
            .iter()
            .take(MAX_ITEMS)
            .map(|v| sanitize(v, depth + 1))
            .collect();
        if items.len() > MAX_ITEMS {
            out.push(json!(TRUNCATED));
        }
        Value::Array(out)
    }

    fn keyed(items: Vec<(Value, Value)>, depth: usize) -> Value {
        let mut out: Vec<(Value, Value)> = Vec::new();
        for (k, v) in items.into_iter().take(MAX_KEYS) {
            let Value::String(k) = k else { continue };
            let key = head(&sub(control(), &k, |_| String::new()), 120);
            if found(identity_key(), strip(&key)) {
                continue;
            }
            let value = if found(secret_key(), &key) {
                json!(REDACTED)
            } else if let (true, Value::String(s)) = (found(path_key(), &key), &v) {
                json!(scrub(s, 512))
            } else {
                sanitize(&v, depth + 1)
            };
            match out.iter_mut().find(|(k, _)| k.as_str() == Some(&key)) {
                Some(slot) => slot.1 = value,
                None => out.push((json!(key), value)),
            }
        }
        dict_value(out)
    }

    /// `sanitize(value, _depth=depth)` of a value already carried.
    pub fn sanitize(v: &Value, depth: usize) -> Value {
        let finite = |n: &serde_json::Number| n.as_f64().is_some_and(f64::is_finite);
        match (marker(v), v) {
            (None, Value::Null | Value::Bool(_)) | (Some(("$int", _)), _) => v.clone(),
            (None, Value::Number(n)) if n.is_i64() || n.is_u64() || finite(n) => v.clone(),
            (None, Value::Number(_)) => Value::Null,
            (Some(("$num", n)), _) if *n == "-0" => v.clone(),
            (Some(("$num", _)), _) => Value::Null,
            (None, Value::String(s)) => json!(scrub(s, MAX_STRING)),
            (Some(("$bytes", Value::Array(b))), _) => json!(format!("<{} bytes>", b.len())),
            _ if depth >= MAX_DEPTH => json!(TRUNCATED),
            (Some(("$tuple" | "$set", Value::Array(a))), _) | (None, Value::Array(a)) => {
                listed(a, depth)
            }
            (Some(("$cycle", _)), _) => json!(TRUNCATED),
            _ => dict_items(v).map_or(Value::Null, |items| keyed(items, depth)),
        }
    }

    /// `sanitize_payload(value)` of a value already carried.
    pub fn payload(v: &Value) -> Value {
        let out = sanitize(v, 0);
        match dumps_sorted(&out, true) {
            Ok(text) if text.chars().count() > MAX_TOTAL => json!({"note": TRUNCATED}),
            Ok(_) => out,
            Err(_) => Value::Null,
        }
    }
}

use clean::{MAX_STRING, payload, scrub, text_of};
use serde_json::json;
use turn_rs::port::carry::{answer, unlone};

/// Port of `scrub_text` (`src/meshpipeline/trace/sanitizer.py:134`).
///
/// `limit` defaults to `MAX_STRING` in the source.
pub fn scrub_text(
    text: serde_json::Value,
    limit: Option<i64>,
) -> Result<serde_json::Value, String> {
    answer((|| {
        Ok(json!(scrub(
            &text_of(&unlone(text)?)?,
            limit.unwrap_or(MAX_STRING)
        )))
    })())
}

/// Port of `sanitize_payload` (`src/meshpipeline/trace/sanitizer.py:213`).
pub fn sanitize_payload(value: serde_json::Value) -> Result<serde_json::Value, String> {
    answer(unlone(value).map(|v| payload(&v)))
}

#[cfg(test)]
mod tests {
    use super::clean::*;
    use serde_json::json;

    #[test]
    fn a_bearer_token_and_a_model_name_go() {
        let out = scrub(
            "Authorization: Bearer abcdefgh12345 from GPT-4o-mini",
            MAX_STRING,
        );
        assert!(out.contains(&format!("Bearer {REDACTED}")));
        assert!(out.contains(MODEL_MARK));
        assert!(!out.contains("GPT"));
    }

    #[test]
    fn a_long_text_is_cut_at_its_limit() {
        let out = scrub(&"a".repeat(30), 10);
        assert_eq!(out.chars().count(), 10 + TRUNCATED.chars().count());
        assert_eq!(scrub("abcdef", -2), "abcd".to_owned() + TRUNCATED);
    }

    #[test]
    fn a_secret_key_is_redacted_and_an_identity_key_dropped() {
        let out = payload(&json!({"api_key": "x", "model": "m", "n": 1}));
        assert_eq!(out, json!({"api_key": REDACTED, "n": 1}));
    }
}
