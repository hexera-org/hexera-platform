//! The Rust port of `with_check` from `src/meshpipeline/render/signoff_report.py`: the stored
//! sign-off page as downloaded with a solver chosen, its table shown and the header saying so.
//! The rest of the module stays in Python.

#![forbid(unsafe_code)]

/// The header's "Checked against" value on every stored page.
const AGAINST_OWN: &str = "The limits the run was judged with";

/// `html.escape(s, quote=True)`.
fn escape(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#x27;")
}

/// Port of `with_check` (`src/meshpipeline/render/signoff_report.py:346`).
pub fn with_check(html: String, key: String, name: String) -> Result<String, String> {
    let key = escape(&key);
    let marker = format!("<section class=\"pre\" id=\"check-{key}\">");
    if !html.contains(&marker) {
        return Ok(html);
    }
    let own = escape(AGAINST_OWN);
    let shown = format!("<section class=\"pre on\" id=\"check-{key}\">");
    let said = format!("<dd>{own}, and {}'s own limits (below)</dd>", escape(&name));
    Ok(html
        .replacen(&marker, &shown, 1)
        .replacen(&format!("<dd>{own}</dd>"), &said, 1))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shows_the_chosen_table_once() {
        let page = "<dd>The limits the run was judged with</dd>\
                    <section class=\"pre\" id=\"check-a&amp;b\"><section class=\"pre\" id=\"check-a&amp;b\">";
        let out = with_check(page.into(), "a&b".into(), "<N>".into()).unwrap();
        assert_eq!(out.matches("class=\"pre on\"").count(), 1);
        assert!(out.starts_with("<dd>The limits the run was judged with, and &lt;N&gt;'s own"));
        assert_eq!(with_check("x".into(), "k".into(), "n".into()).unwrap(), "x");
    }
}
