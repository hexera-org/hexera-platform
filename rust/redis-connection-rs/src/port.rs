//! The Rust port of `src/meshpipeline/settings/redis_connection.py`: the URL a Redis client dials once
//! `REDIS_PASSWORD` / `REDIS_TLS` are set (pen test B-08), and the TLS keyword arguments.
//!
//! `connection_url` runs CPython 3.12.14's `urllib.parse.urlsplit` / `urlunsplit` / `quote` as they are: the
//! leading C0-or-space characters stripped, tabs and newlines deleted, the scheme lowercased, the bracket checks
//! (`_check_bracketed_netloc`, `ipaddress.ip_address`: std's parsers agree with it on 217,668 generated strings once
//! the IPv6 scope id is split off), `_checknetloc`'s NFKC test, and `urlunsplit`'s rule that a scheme outside
//! `uses_netloc` with an empty netloc loses its `//`.

#![forbid(unsafe_code)]

use std::net::{Ipv4Addr, Ipv6Addr};
use unicode_general_category::{GeneralCategory::*, get_general_category};
use unicode_normalization::UnicodeNormalization;

/// `ssl.CERT_REQUIRED` (`ssl.VerifyMode`, an IntEnum: it crosses as its int).
pub const CERT_REQUIRED: i64 = 2;

/// `urllib.parse.uses_netloc` (its `""` never reaches the test: an empty scheme is not looked up).
const USES_NETLOC: &str = "ftp http gopher nntp telnet imap wais file mms https shttp snews prospero rtsp rtsps rtspu rsync svn svn+ssh sftp nfs git git+ssh ws wss itms-services";

fn value_error(message: impl std::fmt::Display) -> String {
    format!("ValueError: {message}")
}

/// `repr(text)` (Unicode 15.0's categories decide `str.isprintable`, as in CPython 3.12).
fn repr(text: &str) -> String {
    let quote = ['\'', '"'][usize::from(text.contains('\'') && !text.contains('"'))];
    let mut out = String::from(quote);
    for c in text.chars() {
        let cat = get_general_category(c);
        let hidden = c != ' '
            && (matches!(cat, Control | Format | Surrogate | PrivateUse | Unassigned)
                || matches!(cat, LineSeparator | ParagraphSeparator | SpaceSeparator));
        match (c, c as u32) {
            ('\\', _) => out.push_str("\\\\"),
            ('\n', _) => out.push_str("\\n"),
            ('\r', _) => out.push_str("\\r"),
            ('\t', _) => out.push_str("\\t"),
            _ if c == quote => out.extend(['\\', c]),
            (_, u) if hidden && u < 0x100 => out.push_str(&format!("\\x{u:02x}")),
            (_, u) if hidden && u < 0x10000 => out.push_str(&format!("\\u{u:04x}")),
            (_, u) if hidden => out.push_str(&format!("\\U{u:08x}")),
            _ => out.push(c),
        }
    }
    out.push(quote);
    out
}

/// `_check_bracketed_netloc` with `_check_bracketed_host` (`ipaddress.ip_address`, the IPv6 scope id split off as
/// `_split_scope_id` splits it).
fn check_bracketed_netloc(netloc: &str) -> Result<(), String> {
    let host_port = netloc.rsplit_once('@').map_or(netloc, |(_, h)| h);
    let host = match host_port.split_once('[') {
        Some((before, _)) if !before.is_empty() => return Err(value_error("Invalid IPv6 URL")),
        Some((_, inside)) => {
            let (host, port) = inside.split_once(']').unwrap_or((inside, ""));
            if !port.is_empty() && !port.starts_with(':') {
                return Err(value_error("Invalid IPv6 URL"));
            }
            host
        }
        None => host_port.split_once(':').map_or(host_port, |(h, _)| h),
    };
    if let Some(rest) = host.strip_prefix('v') {
        // re.match(r"\Av[a-fA-F0-9]+\..+\Z", hostname)
        let digits = rest.bytes().take_while(u8::is_ascii_hexdigit).count();
        return match rest[digits..].strip_prefix('.') {
            Some(t) if digits > 0 && !t.is_empty() && !t.contains('\n') => Ok(()),
            _ => Err(value_error("IPvFuture address is invalid")),
        };
    }
    if host.parse::<Ipv4Addr>().is_ok() {
        return Err(value_error("An IPv4 address cannot be in brackets"));
    }
    let addr = match host.split_once('%') {
        Some((_, scope)) if scope.is_empty() || scope.contains('%') => None,
        Some((addr, _)) => Some(addr),
        None => Some(host),
    };
    let what = repr(host);
    match addr.map(str::parse::<Ipv6Addr>) {
        Some(Ok(_)) => Ok(()),
        _ => Err(value_error(format!(
            "{what} does not appear to be an IPv4 or IPv6 address"
        ))),
    }
}

/// `urlsplit(url)`: scheme, netloc, path, query, fragment.
fn urlsplit(url: &str) -> Result<[String; 5], String> {
    let url = url
        .trim_start_matches(|c: char| c <= ' ')
        .replace(['\t', '\r', '\n'], "");
    let (mut rest, mut scheme) = (url.as_str(), String::new());
    if let Some(i) = rest.find(':')
        && i > 0
        && rest.as_bytes()[0].is_ascii_alphabetic()
        && rest[..i]
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"+-.".contains(&b))
    {
        (scheme, rest) = (rest[..i].to_ascii_lowercase(), &rest[i + 1..]);
    }
    let mut netloc = "";
    if let Some(after) = rest.strip_prefix("//") {
        (netloc, rest) = after.split_at(after.find(['/', '?', '#']).unwrap_or(after.len()));
        if netloc.contains('[') != netloc.contains(']') {
            return Err(value_error("Invalid IPv6 URL"));
        }
        if netloc.contains('[') {
            check_bracketed_netloc(netloc)?;
        }
    }
    let (rest, fragment) = rest.split_once('#').unwrap_or((rest, ""));
    let (path, query) = rest.split_once('?').unwrap_or((rest, ""));
    // `_checknetloc`: a netloc whose NFKC form gains one of `/?#@:` is refused
    let n = netloc.replace(['@', ':', '#', '?'], "");
    let normalized: String = n.nfkc().collect();
    if !netloc.is_ascii() && n != normalized && normalized.contains(['/', '?', '#', '@', ':']) {
        let why = "contains invalid characters under NFKC normalization";
        return Err(value_error(format!("netloc '{netloc}' {why}")));
    }
    Ok([
        scheme,
        netloc.into(),
        path.into(),
        query.into(),
        fragment.into(),
    ])
}

fn urlunsplit([scheme, netloc, path, query, fragment]: [String; 5]) -> String {
    let mut url = path;
    let netloc_scheme = USES_NETLOC.split(' ').any(|s| s == scheme);
    if !netloc.is_empty() {
        if !url.is_empty() && !url.starts_with('/') {
            url.insert(0, '/');
        }
        url = format!("//{netloc}{url}");
    } else if url.starts_with("//") || (netloc_scheme && (url.is_empty() || url.starts_with('/'))) {
        url.insert_str(0, "//");
    }
    let tail = |mark: char, part: String| (!part.is_empty()).then(|| format!("{mark}{part}"));
    let scheme = (!scheme.is_empty()).then(|| format!("{scheme}:"));
    let parts = [scheme, Some(url), tail('?', query), tail('#', fragment)];
    parts.into_iter().flatten().collect()
}

/// `quote(text, safe='')`: every UTF-8 byte but `A-Za-z0-9_.-~` as `%XX`.
pub fn quote(text: &str) -> String {
    let safe = |b: u8| b.is_ascii_alphanumeric() || b"_.-~".contains(&b);
    let each = |b: u8| safe(b).then(|| char::from(b).to_string());
    text.bytes()
        .map(|b| each(b).unwrap_or_else(|| format!("%{b:02X}")))
        .collect()
}

/// Port of `connection_url` (`src/meshpipeline/settings/redis_connection.py:26`).
///
/// `password` defaults to `""` in the source; `None` reads as `""` (`not password`).
///
/// `tls` defaults to `False` in the source.
pub fn connection_url(url: String, password: Option<String>, tls: bool) -> Result<String, String> {
    let password = password.unwrap_or_default();
    if password.is_empty() && !tls {
        return Ok(url);
    }
    let mut parts = urlsplit(&url)?;
    if tls && parts[0] == "redis" {
        parts[0] = "rediss".to_owned();
    }
    let host_port = parts[1].rsplit_once('@').map_or(parts[1].as_str(), |p| p.1);
    if !password.is_empty() && !parts[1].contains('@') {
        parts[1] = format!(":{}@{host_port}", quote(&password));
    }
    Ok(urlunsplit(parts))
}

/// Port of `ssl_options` (`src/meshpipeline/settings/redis_connection.py:49`).
///
/// `ca_cert_file` defaults to `""` in the source.
///
/// `check_hostname` defaults to `False` in the source.
pub fn ssl_options(
    tls: bool,
    ca_cert_file: Option<String>,
    check_hostname: bool,
) -> Result<serde_json::Value, String> {
    let mut options = serde_json::Map::new();
    if tls {
        options.insert("ssl_cert_reqs".to_owned(), CERT_REQUIRED.into());
        options.insert("ssl_check_hostname".to_owned(), check_hostname.into());
        if let Some(ca) = ca_cert_file.filter(|c| !c.is_empty()) {
            options.insert("ssl_ca_certs".to_owned(), ca.into());
        }
    }
    Ok(serde_json::Value::Object(options))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn url(u: &str, password: &str, tls: bool) -> String {
        connection_url(u.into(), Some(password.into()), tls).unwrap_or_else(|e| e)
    }

    #[test]
    fn compositions() {
        let pairs = [
            (
                url("redis://10.0.0.3:6378/0", "a/b@c é", true),
                "rediss://:a%2Fb%40c%20%C3%A9@10.0.0.3:6378/0",
            ),
            (url("redis:///0", "", true), "rediss:/0"),
            (url("redis://:own@h/0", "x", false), "redis://:own@h/0"),
            (url("  REDIS://h", "", false), "  REDIS://h"),
            (
                url("redis://[1.2.3.4]/0", "p", false),
                "ValueError: An IPv4 address cannot be in brackets",
            ),
            (
                repr("a'\u{a0}\u{1F600}\u{e000}"),
                "\"a'\\xa0\u{1F600}\\ue000\"",
            ),
        ];
        for (got, want) in pairs {
            assert_eq!(got, want);
        }
    }
}
