//! The Rust port of `src/meshpipeline/contracts/engineering_text.py`: the math markup a model writes as the plain
//! engineering text a person reads, code untouched. The module's patterns are ASCII-only (`re.ASCII`), so `\w` is
//! `[A-Za-z0-9_]` and its one IGNORECASE pattern folds ASCII letters only; positions count code points, so the
//! parser walks characters.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use fancy_regex::{Captures, Regex};

const WS: &str = " \t\n\r\u{c}\u{b}";
const NNBSP: &str = "\u{202f}";
const SUP: &str = "0⁰1¹2²3³4⁴5⁵6⁶7⁷8⁸9⁹+⁺-⁻−⁻=⁼(⁽)⁾aᵃbᵇcᶜdᵈeᵉfᶠgᵍhʰiⁱjʲkᵏlˡmᵐnⁿoᵒpᵖrʳsˢtᵗuᵘvᵛwʷxˣyʸzᶻ\
    AᴬBᴮDᴰEᴱGᴳHᴴIᴵJᴶKᴷLᴸMᴹNᴺOᴼPᴾRᴿTᵀUᵁVⱽWᵂ";
const SUB: &str = "0₀1₁2₂3₃4₄5₅6₆7₇8₈9₉+₊-₋−₋=₌(₍)₎aₐeₑhₕiᵢjⱼkₖlₗmₘnₙoₒpₚrᵣsₛtₜuᵤvᵥxₓβᵦγᵧρᵨφᵩχᵪ";
const SUP_AS_IS: &str = "*°′″‴†";
const SUB_AS_IS: &str = "∞*′";
const SYMBOLS: &str = "alpha=α|beta=β|gamma=γ|delta=δ|epsilon=ε|varepsilon=ε|zeta=ζ|eta=η|theta=θ|vartheta=ϑ|\
    iota=ι|kappa=κ|lambda=λ|mu=μ|nu=ν|xi=ξ|pi=π|rho=ρ|varrho=ρ|sigma=σ|tau=τ|upsilon=υ|phi=φ|varphi=φ|chi=χ|psi=ψ|\
    omega=ω|Gamma=Γ|Delta=Δ|Theta=Θ|Lambda=Λ|Xi=Ξ|Pi=Π|Sigma=Σ|Upsilon=Υ|Phi=Φ|Psi=Ψ|Omega=Ω|times=×|cdot=·|div=÷|\
    pm=±|mp=∓|ast=*|star=*|approx=≈|simeq=≃|sim=~|cong=≅|equiv=≡|propto=∝|ne=≠|neq=≠|le=≤|leq=≤|leqslant=≤|ge=≥|\
    geq=≥|geqslant=≥|ll=≪|gg=≫|lt=<|gt=>|to=→|rightarrow=→|leftarrow=←|Rightarrow=⇒|leftrightarrow=↔|infty=∞|\
    partial=∂|nabla=∇|sum=∑|int=∫|circ=°|degree=°|prime=′|dagger=†|ldots=…|dots=…|cdots=…|quad= |qquad= |\
    enspace= |thinspace=\u{202f}|celsius=°C|degreeCelsius=°C|metre=m|meter=m|second=s|kilogram=kg|gram=g|\
    kelvin=K|pascal=Pa|newton=N|joule=J|watt=W|hertz=Hz|litre=L|liter=L|radian=rad|percent=%|kilo=k|mega=M|\
    giga=G|milli=m|micro=μ|nano=n|centi=c|per=/|squared=²|cubed=³";
const DROPPED: &str = "left right big Big bigg Bigg bigl bigr Bigl Bigr displaystyle textstyle scriptstyle limits \
    nolimits rm bf it mathstrut strut";
const TEXT_WRAPPERS: &str = "text textrm textnormal textit textbf textsf texttt textup mbox emph";
const MATH_WRAPPERS: &str = "mathrm mathit mathbf mathsf mathtt mathcal mathbb mathnormal boldsymbol bm operatorname \
    si unit num";
const VULGAR: &str = "1/2=½|1/3=⅓|2/3=⅔|1/4=¼|3/4=¾|1/5=⅕|1/6=⅙|1/8=⅛";
const OPERATOR_NAMES: &str = "sin cos tan sec csc cot arcsin arccos arctan sinh cosh tanh exp log ln lg max min sup inf \
    lim det arg dim gcd";
const ACCENTS: &str = "bar=\u{304}|overline=\u{304}|hat=\u{302}|widehat=\u{302}|tilde=\u{303}|widetilde=\u{303}|\
    dot=\u{307}|ddot=\u{308}|vec=\u{20d7}";
const GREEK: &str = "\u{391}-\u{3a9}\u{3b1}-\u{3c9}";
const SUPERSCRIPT_DIGITS: &str = "\u{2070}\u{b9}\u{b2}\u{b3}\u{2074}-\u{2079}";
const EXTENSIONS: &str = "step|stp|stl|iges|igs|brep|x_t|sat|vtp|vtk|vtu|obj|ply|off|msh|unv|cgns|foam|h5|json|yaml|\
    yml|txt|csv|log|dat|py|sh|zip|gz|tar|png|jpe?g|3mf|gltf|glb|dae";

// ------------------------------------------------------------------------------------------------
// the tables and patterns

fn pairs(table: &'static str) -> impl Iterator<Item = (&'static str, &'static str)> {
    table.split('|').filter_map(|p| p.split_once('='))
}

fn table(t: &'static str, key: &str) -> Option<&'static str> {
    pairs(t).find(|(k, _)| *k == key).map(|(_, v)| v)
}

fn listed(words: &str, word: &str) -> bool {
    words.split_whitespace().any(|w| w == word)
}

/// A character's raised or lowered form from a `ab` pair table.
fn script_of(t: &str, c: char) -> Option<char> {
    let cs: Vec<char> = t.chars().filter(|c| !c.is_whitespace()).collect();
    cs.chunks(2).find(|p| p[0] == c).map(|p| p[1])
}

fn compile(p: &str) -> Regex {
    // no step limit: Python's `re` has none, and a long message must still be read whole
    fancy_regex::RegexBuilder::new(p)
        .backtrack_limit(usize::MAX)
        .build()
        .unwrap_or_else(|e| unreachable!("{e}"))
}

macro_rules! pattern {
    ($name:ident, $make:expr) => {
        fn $name() -> &'static Regex {
            static R: OnceLock<Regex> = OnceLock::new();
            R.get_or_init(|| compile($make))
        }
    };
}

/// A letter of an ASCII-only IGNORECASE pattern as both its cases (Rust's `(?i)` would add Unicode ones).
fn ascii_ci(s: &str) -> String {
    s.chars()
        .map(|c| {
            if c.is_ascii_alphabetic() {
                format!("[{}{}]", c.to_ascii_lowercase(), c.to_ascii_uppercase())
            } else {
                c.to_string()
            }
        })
        .collect()
}

pattern!(
    protected,
    &format!(
        concat!(
            r"(?s)```.*?```",
            r"|`[^`\n]+`",
            r"|{}://[^ \t\n\r\f\x0B<>()\[\]`]+",
            r"|(?<![A-Za-z])[A-Za-z]:\\[A-Za-z0-9_ .()\-]+\\[^ \t\n\r\f\x0B`]*",
            r"|(?<![A-Za-z0-9_/~.])(?:~|\.{{1,2}})?/(?:[A-Za-z0-9_.\-]+/)+[A-Za-z0-9_.\-]*",
            r"|(?<![A-Za-z0-9_.\-])[A-Za-z0-9_\-]+(?:\.[A-Za-z0-9_\-]+)*\.(?:{})(?![A-Za-z0-9_])"
        ),
        ascii_ci("https?"),
        ascii_ci(EXTENSIONS)
    )
);
pattern!(
    math_span,
    concat!(
        r"(?s)\\\((?P<inline>.+?)\\\)",
        r"|\\\[(?P<display>.+?)\\\]",
        r"|\$\$(?P<block>.+?)\$\$",
        r"|(?<![\\$A-Za-z0-9])\$(?=[^ \t\n$])(?P<dollar>[^$\n]{1,160}?)(?<=[^ \t\n\\])\$(?![A-Za-z0-9$])"
    )
);
pattern!(
    dollar_is_math,
    &format!(r"[\\^_=]|^[A-Za-z{GREEK}]{{1,2}}\z")
);
pattern!(relation, r"[ \t\n]*([=≈≃≅≡≤≥≠<>~≪≫∝→←⇒↔×])[ \t\n]*");
pattern!(math_en_dash, "([0-9]) ?– ?([0-9])");
pattern!(math_lopsided_hyphen, "([0-9])(?: -|- )([0-9])");
pattern!(degree_unit, r"°[ \t]+([CFK])(?![A-Za-z])");
pattern!(spaces, r"[ \t\n]{2,}");
pattern!(y_plus, r"(?<![A-Za-z0-9_+\-])y\+(?![A-Za-z0-9_+])");
pattern!(
    k_model,
    r"(?<![A-Za-z0-9_])([kK])([-–])(omega|Omega|OMEGA|epsilon|Epsilon|EPSILON)(?![A-Za-z0-9_])"
);
pattern!(
    times_ten,
    &format!("([0-9]) ?[x*] ?(10[⁻⁺]?[{SUPERSCRIPT_DIGITS}]+)")
);
pattern!(
    range,
    concat!(
        r"(?<![A-Za-z0-9_.,\-–/:#])(?<!NACA )([0-9]+(?:\.[0-9]+)?)-([0-9]+(?:\.[0-9]+)?)",
        r"(?![A-Za-z0-9_\-–/]|[.,][0-9])"
    )
);
pattern!(
    trigger,
    r"[\\^$_]|y\+|[kK][-–][OoEe]|[0-9]-[0-9]|[0-9] ?[x*] ?10"
);

fn found(r: &Regex, t: &str) -> bool {
    r.is_match(t).unwrap_or(false)
}

/// `rx.sub(f, text)`.
fn sub(r: &Regex, text: &str, f: impl Fn(&Captures<'_>) -> String) -> String {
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

fn group<'t>(c: &Captures<'t>, i: usize) -> &'t str {
    c.get(i).map_or("", |m| m.as_str())
}

// ------------------------------------------------------------------------------------------------
// character classes

fn ws(c: char) -> bool {
    WS.contains(c)
}

fn greek(c: char) -> bool {
    ('\u{391}'..='\u{3a9}').contains(&c) || ('\u{3b1}'..='\u{3c9}').contains(&c)
}

fn number_end(c: char) -> bool {
    c.is_ascii_digit()
        || "\u{2070}\u{b9}\u{b2}\u{b3}".contains(c)
        || ('\u{2074}'..='\u{2079}').contains(&c)
}

fn strip_ws(s: &str) -> &str {
    s.trim_matches(ws)
}

/// `_SIMPLE.fullmatch`: `[+\-−]?[A-Za-z0-9.Greek]+`.
fn simple(s: &str) -> bool {
    let body = s.strip_prefix(['+', '-', '−']).unwrap_or(s);
    !body.is_empty()
        && body
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '.' || greek(c))
}

/// `_ATOM.fullmatch`: `[+\-−]?[^ \t\n+\-−×·/=<>≈≤≥^_()]+`.
fn atom(s: &str) -> bool {
    let body = s.strip_prefix(['+', '-', '−']).unwrap_or(s);
    !body.is_empty() && body.chars().all(|c| !" \t\n+-−×·/=<>≈≤≥^_()".contains(c))
}

// ------------------------------------------------------------------------------------------------

/// Port of `plain`: `text` as a person should read it - math markup rendered as Unicode, code untouched.
pub fn plain(text: String) -> Result<String, String> {
    if text.is_empty() || !found(trigger(), &text) {
        return Ok(text);
    }
    let mut out = String::new();
    let mut pos = 0;
    for m in protected().find_iter(&text).filter_map(Result::ok) {
        out.push_str(&free(&text[pos..m.start()]));
        out.push_str(m.as_str());
        pos = m.end();
    }
    out.push_str(&free(&text[pos..]));
    Ok(out)
}

fn free(s: &str) -> String {
    if s.is_empty() {
        return String::new();
    }
    let mut parts = String::new();
    let mut pos = 0;
    for c in math_span().captures_iter(s).filter_map(Result::ok) {
        let Some(m) = c.get(0) else { continue };
        let body = match ["inline", "display", "block"]
            .iter()
            .find_map(|n| c.name(n))
        {
            Some(b) => b.as_str(),
            None => {
                let body = c.name("dollar").map_or("", |b| b.as_str());
                if !found(dollar_is_math(), body) {
                    continue;
                }
                body
            }
        };
        parts.push_str(&render(&s[pos..m.start()], false));
        parts.push_str(&math(body));
        pos = m.end();
    }
    parts.push_str(&render(&s[pos..], false));
    let t = sub(times_ten(), &parts, |c| {
        format!("{} × {}", group(c, 1), group(c, 2))
    });
    let t = sub(y_plus(), &t, |_| "y⁺".to_owned());
    let t = sub(k_model(), &t, |c| {
        let letter = if group(c, 3).eq_ignore_ascii_case("omega") {
            "ω"
        } else {
            "ε"
        };
        format!("{}{}{letter}", group(c, 1), group(c, 2))
    });
    sub(range(), &t, |c| format!("{}–{}", group(c, 1), group(c, 2)))
}

fn math(body: &str) -> String {
    let t = render(body, true);
    let t = sub(relation(), &t, |c| format!(" {} ", group(c, 1)));
    let t = sub(math_en_dash(), &t, |c| {
        format!("{}–{}", group(c, 1), group(c, 2))
    });
    let t = sub(math_lopsided_hyphen(), &t, |c| {
        format!("{}-{}", group(c, 1), group(c, 2))
    });
    let t = sub(degree_unit(), &t, |c| format!("°{}", group(c, 1)));
    strip_ws(&sub(spaces(), &t, |_| " ".to_owned())).to_owned()
}

fn render(src: &str, math: bool) -> String {
    let src: Vec<char> = src.chars().collect();
    let n = src.len();
    let mut out = String::new();
    let mut i = 0;
    while i < n {
        let ch = src[i];
        let done = match ch {
            '\\' => command(&src, i, math),
            '^' | '_' => script(&src, i, math),
            c if math && ws(c) => {
                let k = skip_ws(&src, i);
                let before = if i > 0 { Some(src[i - 1]) } else { None };
                let kept = math_space_kept(out.chars().last(), before, src.get(k).copied());
                Some((if kept { " " } else { "" }.to_owned(), k))
            }
            '{' | '}' if math => Some((String::new(), i + 1)),
            '~' | '&' if math => Some((" ".to_owned(), i + 1)),
            _ => None,
        };
        match done {
            Some((text, end)) => {
                out.push_str(&text);
                i = end;
            }
            None => {
                out.push(ch);
                i += 1;
            }
        }
    }
    out
}

/// `_math_space_kept`: whether a space the writer typed inside math is kept.
fn math_space_kept(last: Option<char>, before: Option<char>, after: Option<char>) -> bool {
    let (Some(last), Some(after)) = (last, after) else {
        return false;
    };
    if ",;".contains(last) {
        return true;
    }
    if number_end(last) && (after == '\\' || after.is_ascii_alphabetic()) {
        return true;
    }
    let spaced = |c: char| "+-−±".contains(c);
    before.is_some_and(spaced) || spaced(after)
}

fn skip_ws(src: &[char], mut j: usize) -> usize {
    while j < src.len() && ws(src[j]) {
        j += 1;
    }
    j
}

enum Arg {
    Group,
    Control,
    Char,
}

/// `_CONTROL.match(src, i)`: a backslash and a run of ASCII letters, or one other character.
fn control(src: &[char], i: usize) -> Option<(String, usize)> {
    if src.get(i) != Some(&'\\') || i + 1 >= src.len() {
        return None;
    }
    let letters = src[i + 1..]
        .iter()
        .take_while(|c| c.is_ascii_alphabetic())
        .count();
    let end = i + 1 + letters.max(1);
    Some((src[i..end].iter().collect(), end))
}

/// `_arg`: one TeX argument at `j` - a group's content, a command, or a character.
fn arg(src: &[char], j: usize) -> Option<(Arg, String, usize)> {
    let j = skip_ws(src, j);
    match src.get(j)? {
        '}' => None,
        '{' => {
            let (mut depth, mut k) = (0, j);
            while k < src.len() {
                match src[k] {
                    '\\' => {
                        k += 2;
                        continue;
                    }
                    '{' => depth += 1,
                    '}' => {
                        depth -= 1;
                        if depth == 0 {
                            return Some((Arg::Group, src[j + 1..k].iter().collect(), k + 1));
                        }
                    }
                    _ => {}
                }
                k += 1;
            }
            None
        }
        '\\' => control(src, j).map(|(c, end)| (Arg::Control, c, end)),
        c => Some((Arg::Char, c.to_string(), j + 1)),
    }
}

fn command(src: &[char], i: usize, math: bool) -> Option<(String, usize)> {
    let (m, j) = control(src, i)?;
    let word = &m[1..];
    if !word.starts_with(|c: char| c.is_ascii_alphabetic()) {
        if let Some(v) = control_symbol(word) {
            return Some((v.to_owned(), j));
        }
        if word == "\\" {
            return Some((if math { " ".to_owned() } else { m.clone() }, j));
        }
        return None;
    }
    match control_word(src, word, j, math) {
        None if math => Some((word.to_owned(), j)),
        done => done,
    }
}

fn control_symbol(word: &str) -> Option<&'static str> {
    Some(match word {
        "," => NNBSP,
        ";" | ":" | ">" | " " => " ",
        "!" => "",
        "%" => "%",
        "_" => "_",
        "#" => "#",
        "&" => "&",
        "$" => "$",
        "{" => "{",
        "}" => "}",
        _ => return None,
    })
}

fn control_word(src: &[char], word: &str, j: usize, math: bool) -> Option<(String, usize)> {
    if listed(TEXT_WRAPPERS, word) || listed(MATH_WRAPPERS, word) {
        return Some(match arg(src, j) {
            None => (String::new(), j),
            Some((_, body, end)) => (render(&body, listed(MATH_WRAPPERS, word)), end),
        });
    }
    if word == "textsuperscript" || word == "textsubscript" {
        let (_, body, end) = arg(src, j)?;
        let body = render(&body, false);
        return Some((
            if word == "textsuperscript" {
                raise(&body)
            } else {
                lower(&body)
            },
            end,
        ));
    }
    if ["frac", "dfrac", "tfrac"].contains(&word) {
        let (_, num, k) = arg(src, j)?;
        let (_, den, end) = arg(src, k)?;
        let (top, bottom) = (self::math(&num), self::math(&den));
        let shown = table(VULGAR, &format!("{top}/{bottom}")).map_or_else(
            || format!("{}/{}", operand(&top), operand(&bottom)),
            str::to_owned,
        );
        return Some((shown, end));
    }
    if word == "SI" || word == "qty" {
        let (_, value, k) = arg(src, j)?;
        let (_, unit, end) = arg(src, k)?;
        return Some((format!("{} {}", self::math(&value), self::math(&unit)), end));
    }
    if word == "sqrt" {
        let mut root = "√".to_owned();
        let mut j = j;
        let k = skip_ws(src, j);
        if src.get(k) == Some(&'[')
            && let Some(close) = src[k..].iter().position(|c| *c == ']').map(|p| p + k)
        {
            let index = self::math(&src[k + 1..close].iter().collect::<String>());
            root = match index.as_str() {
                "" | "2" => "√".to_owned(),
                "3" => "∛".to_owned(),
                "4" => "∜".to_owned(),
                _ => raise(&index) + "√",
            };
            j = close + 1;
        }
        let (_, body, end) = arg(src, j)?;
        return Some((root + &operand(&self::math(&body)), end));
    }
    if let Some(mark) = table(ACCENTS, word) {
        let (_, body, end) = arg(src, j)?;
        let marked = self::math(&body)
            .chars()
            .map(|c| {
                if ws(c) {
                    c.to_string()
                } else {
                    format!("{c}{mark}")
                }
            })
            .collect();
        return Some((marked, end));
    }
    let after = if math { skip_ws(src, j) } else { j };
    if let Some(symbol) = table(SYMBOLS, word) {
        return Some((symbol.to_owned(), after));
    }
    if listed(DROPPED, word) {
        return Some((String::new(), after));
    }
    if math {
        let k = skip_ws(src, j);
        if listed(OPERATOR_NAMES, word)
            && src
                .get(k)
                .is_some_and(|c| *c == '\\' || c.is_ascii_alphanumeric())
        {
            return Some((format!("{word} "), k));
        }
        return Some((word.to_owned(), j));
    }
    None
}

/// `_SIGNED_DIGITS.match(src, i)`: an optional minus, digits, and a decimal part taken whole.
fn signed_digits(src: &[char], i: usize) -> Option<usize> {
    let digits = |from: usize| {
        src.get(from..)
            .map_or(0, |s| s.iter().take_while(|c| c.is_ascii_digit()).count())
    };
    let start = if src.get(i).is_some_and(|c| *c == '-' || *c == '−') {
        i + 1
    } else {
        i
    };
    let n = digits(start);
    if n == 0 {
        return None;
    }
    let end = start + n;
    match (src.get(end), digits(end + 1)) {
        (Some('.'), d) if d > 0 => Some(end + 1 + d),
        _ => Some(end),
    }
}

/// `_LOWER_AFTER.search(window)`: one to three letters ending the window, after its start or a non-word character.
fn lower_after(w: &[char]) -> bool {
    let letter = |c: &char| c.is_ascii_alphabetic() || greek(*c);
    let run = w.iter().rev().take_while(|c| letter(c)).count();
    (1..=3).contains(&run)
        && (run == w.len()
            || !(letter(&w[w.len() - run - 1])
                || w[w.len() - run - 1].is_ascii_digit()
                || w[w.len() - run - 1] == '_'))
}

fn script(src: &[char], i: usize, math: bool) -> Option<(String, usize)> {
    let op = src[i];
    if !math {
        let before = i.checked_sub(1).map(|p| src[p]);
        let raise_after = |c: char| c.is_ascii_alphanumeric() || ")]}°".contains(c) || greek(c);
        if op == '^' && !before.is_some_and(raise_after) {
            return None;
        }
        if op == '_'
            && !(before == Some('}') || (i > 0 && lower_after(&src[i.saturating_sub(4)..i])))
        {
            return None;
        }
    }
    let scripted = |body: &str| if op == '^' { raise(body) } else { lower(body) };
    if let Some(end) = signed_digits(src, i + 1).filter(|_| math || op != '_') {
        return Some((scripted(&src[i + 1..end].iter().collect::<String>()), end));
    }
    let (kind, raw, end) = arg(src, i + 1)?;
    if !math {
        match kind {
            Arg::Group if raw.chars().count() > 24 || raw.contains('\n') => return None,
            Arg::Control if table(SYMBOLS, &raw[1..]).is_none() => return None,
            Arg::Char if op == '_' => return None,
            Arg::Char => {
                let letter = raw.starts_with(|c: char| c.is_ascii_alphabetic());
                let next_letter = src.get(end).is_some_and(char::is_ascii_alphabetic);
                if !"+-*".contains(raw.as_str()) && !(letter && !next_letter) {
                    return None;
                }
            }
            _ => {}
        }
    }
    let body = if matches!(kind, Arg::Char) {
        raw
    } else {
        self::math(&raw)
    };
    Some((scripted(&body), end))
}

fn shifted(body: &str, map: &str, as_is: &str, mark: char) -> String {
    let body = strip_ws(body);
    if body.is_empty() {
        return String::new();
    }
    if body.chars().all(|c| as_is.contains(c)) {
        return body.to_owned();
    }
    if let Some(s) = body
        .chars()
        .map(|c| script_of(map, c))
        .collect::<Option<String>>()
    {
        return s;
    }
    if simple(body) {
        format!("{mark}{body}")
    } else {
        format!("{mark}({body})")
    }
}

fn raise(body: &str) -> String {
    shifted(body, SUP, SUP_AS_IS, '^')
}

fn lower(body: &str) -> String {
    shifted(body, SUB, SUB_AS_IS, '_')
}

fn operand(r: &str) -> String {
    let r = strip_ws(r);
    if atom(r) {
        r.to_owned()
    } else {
        format!("({r})")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn markup_reads_as_engineering_text() {
        let p = |t: &str| plain(t.into()).unwrap();
        assert_eq!(p(r"\(y^+=30\text{–}300\)"), "y⁺ = 30–300");
        assert_eq!(p("costs $5 to $10"), "costs $5 to $10");
        assert_eq!(
            p(r"Re = 10^5, inlet_1 and `snappy_1.stl`"),
            "Re = 10⁵, inlet_1 and `snappy_1.stl`"
        );
        assert_eq!(p(r"\(\frac{1}{2}\rho U^2\)"), "½ρU²");
        assert_eq!(p("k-omega SST, y+ 30-300"), "k-ω SST, y⁺ 30–300");
    }
}
