//! `adapters/firebase_token/identity_platform.py` `verify`: an Identity Platform ID token checked as
//! google-auth 2.35's `jwt.decode` checks it in the API's Python, then the claims the adapter requires.
//!
//! That Python has no `cryptography` installed, so google-auth verifies RS256 through python-rsa 4.9.1
//! (`_python_rsa.RSAVerifier`: the certificate read with pyasn1, `rsa.pkcs1.verify`) and does not know
//! ES256 at all. An image that does have `cryptography` verifies RS256 with OpenSSL instead and accepts
//! ES256. So this module answers only where both readings agree, and hands every other token to Python:
//! - an ES256 header;
//! - an RS256 signature python-rsa accepts under another digest than SHA-256, or whose value is not below
//!   the modulus (python-rsa reduces it; OpenSSL refuses it);
//! - a certificate this strict DER reading does not hold (pyasn1 may still read it);
//! - a document `json.loads` reads but `py_json` does not model (NaN, lone surrogates, ...);
//! - a claim the adapter passes through `str()` that is not a string.
//!
//! Every refusal is the same 401 upstream, so a `Refuse` here only has to be a token every Python
//! reading refuses, and an `Accept` one every reading accepts, with the same claims.

use std::sync::Mutex;
use std::time::{Duration, Instant};

use num_bigint::BigUint;
use sha2::{Digest, Sha256};

use crate::validation::py_json::{self, Loaded, Py};

/// `identity_platform.CERTS_URL`.
// recorded-literal: Google's published certificate set for securetoken ID tokens
pub const GOOGLE_CERTS_URL: &str =
    "https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com";
/// `CERT_TTL_SECONDS`.
const CERT_TTL: Duration = Duration::from_secs(3600);
/// `httpx.get(..., timeout=10.0)`.
const FETCH_TIMEOUT: Duration = Duration::from_secs(10);

/// What the adapter returns (`contracts/firebase_token.VerifiedToken`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Verified {
    pub uid: String,
    pub email: String,
    pub email_verified: bool,
    pub name: String,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Verdict {
    Accept(Verified),
    /// `InvalidToken` in every Python reading.
    Refuse,
    /// Not decided here: Python verifies it.
    Python,
}

/// One step's outcome: go on, or stop with a verdict.
type Step<T> = Result<T, Verdict>;

// ---------------------------------------------------------------------------------------------
// The certificate set: fetched from the configured URL, kept an hour on the monotonic clock
// ---------------------------------------------------------------------------------------------

struct Cached {
    at: Instant,
    certs: Py,
}

static CACHE: Mutex<Option<Cached>> = Mutex::new(None);

/// The URL the adapter fetches: `FIREBASE_CERTS_URL` (`settings/policy.py`), blank for Google's.
pub fn certs_url() -> String {
    let set = crate::python_api::optional_env("FIREBASE_CERTS_URL", "");
    let set = py_compat::strip(&set);
    if set.is_empty() {
        GOOGLE_CERTS_URL.to_owned()
    } else {
        set.to_owned()
    }
}

fn client() -> Option<&'static reqwest::Client> {
    static CLIENT: std::sync::OnceLock<Option<reqwest::Client>> = std::sync::OnceLock::new();
    CLIENT
        .get_or_init(|| {
            reqwest::Client::builder()
                .connect_timeout(FETCH_TIMEOUT)
                .read_timeout(FETCH_TIMEOUT)
                // httpx does not follow redirects, and `raise_for_status` refuses a 3xx
                .redirect(reqwest::redirect::Policy::none())
                .build()
                .ok()
        })
        .as_ref()
}

/// `google_certs`: the cached set while it is younger than an hour, else a fresh fetch. `Err` for
/// anything the adapter raises on (an outage, a non-2xx answer, a body `json.loads` refuses) and for a
/// body this port does not read as Python does: the caller hands the request to Python, which fetches
/// for itself and answers as it does (a 500 on an outage).
pub async fn google_certs() -> Result<Py, String> {
    if let Ok(cache) = CACHE.lock()
        && let Some(c) = cache.as_ref()
        && c.at.elapsed() < CERT_TTL
    {
        return Ok(c.certs.clone());
    }
    let client = client().ok_or("no HTTP client")?;
    let res = client
        .get(certs_url())
        .send()
        .await
        .map_err(|e| e.to_string())?;
    if !res.status().is_success() {
        return Err(format!("certificate endpoint answered {}", res.status()));
    }
    let body = res.bytes().await.map_err(|e| e.to_string())?;
    let Loaded::Value(certs) = py_json::loads(&body) else {
        return Err("certificate set not read".into());
    };
    if let Ok(mut cache) = CACHE.lock() {
        *cache = Some(Cached {
            at: Instant::now(),
            certs: certs.clone(),
        });
    }
    Ok(certs)
}

// ---------------------------------------------------------------------------------------------
// base64, as `base64.urlsafe_b64decode` / `standard_b64decode` run on CPython 3.12
// ---------------------------------------------------------------------------------------------

fn b64_value(c: u8) -> Option<u8> {
    match c {
        b'A'..=b'Z' => Some(c - b'A'),
        b'a'..=b'z' => Some(c - b'a' + 26),
        b'0'..=b'9' => Some(c - b'0' + 52),
        b'+' => Some(62),
        b'/' => Some(63),
        _ => None,
    }
}

/// `binascii.a2b_base64(data, strict_mode=False)`: characters outside the alphabet are skipped, a pad
/// sequence ends the input once a quad has two characters, the leftover bits are not checked. `Err` is
/// `binascii.Error` ("Incorrect padding" or one character past a multiple of four).
pub fn a2b_base64(data: &[u8]) -> Result<Vec<u8>, ()> {
    let mut out = Vec::with_capacity(data.len() / 4 * 3 + 3);
    let mut quad_pos = 0;
    let mut left: u8 = 0;
    let mut pads = 0;
    for &c in data {
        if c == b'=' {
            if quad_pos >= 2 {
                pads += 1;
                if quad_pos + pads >= 4 {
                    return Ok(out);
                }
            }
            continue;
        }
        let Some(v) = b64_value(c) else {
            continue;
        };
        pads = 0;
        match quad_pos {
            0 => {
                quad_pos = 1;
                left = v;
            }
            1 => {
                quad_pos = 2;
                out.push((left << 2) | (v >> 4));
                left = v & 0x0f;
            }
            2 => {
                quad_pos = 3;
                out.push((left << 4) | (v >> 2));
                left = v & 0x03;
            }
            _ => {
                quad_pos = 0;
                out.push((left << 6) | v);
                left = 0;
            }
        }
    }
    if quad_pos == 0 { Ok(out) } else { Err(()) }
}

/// `_helpers.padded_urlsafe_b64decode`: `=` padding to a multiple of four, then `urlsafe_b64decode`
/// (`-` read as `+`, `_` as `/`; `+` and `/` themselves still count).
pub fn padded_urlsafe_b64decode(seg: &[u8]) -> Result<Vec<u8>, ()> {
    let mut s: Vec<u8> = seg
        .iter()
        .map(|&c| match c {
            b'-' => b'+',
            b'_' => b'/',
            c => c,
        })
        .collect();
    let pad = (4 - seg.len() % 4) % 4;
    s.extend(std::iter::repeat_n(b'=', pad));
    a2b_base64(&s)
}

// ---------------------------------------------------------------------------------------------
// Python values
// ---------------------------------------------------------------------------------------------

/// `bool(v)`.
fn truthy(v: &Py) -> bool {
    match v {
        Py::None => false,
        Py::Bool(b) => *b,
        Py::Int(s) => s != "0",
        Py::Float(f) => *f != 0.0,
        Py::Str(s) => !s.is_empty(),
        Py::Wide(units) => !units.is_empty(),
        Py::List(l) => !l.is_empty(),
        Py::Dict(d) => !d.is_empty(),
    }
}

/// `d.get(key)` on a decoded object (each key once, holding its last value).
fn get<'a>(d: &'a [(String, Py)], key: &str) -> Option<&'a Py> {
    d.iter().find(|(k, _)| k == key).map(|(_, v)| v)
}

/// `_decode_jwt_segment`: `json.loads(bytes.decode("utf-8"))` after the base64.
fn segment(seg: &[u8]) -> Step<Py> {
    let bytes = padded_urlsafe_b64decode(seg).map_err(|()| Verdict::Refuse)?;
    // a strict UTF-8 decode (encoded surrogates included) raises a ValueError
    let text = std::str::from_utf8(&bytes).map_err(|_| Verdict::Refuse)?;
    // `json.loads(str)` refuses a leading BOM, and a NUL as the first or second character (after an
    // ASCII one) can start no document; `py_json::loads` reads bytes and would ask Python instead
    let mut chars = text.chars();
    let (first, second) = (chars.next(), chars.next());
    if first == Some('\u{feff}') || first == Some('\0') || second == Some('\0') {
        return Err(Verdict::Refuse);
    }
    match py_json::loads(text.as_bytes()) {
        Loaded::Value(v) => Ok(v),
        Loaded::Invalid { .. } => Err(Verdict::Refuse),
        Loaded::Python => Err(Verdict::Python),
    }
}

// ---------------------------------------------------------------------------------------------
// DER, strictly: a certificate this reading holds is one pyasn1 reads the same way
// ---------------------------------------------------------------------------------------------

/// One TLV with a one-byte tag and a minimal definite length: (tag, contents, rest).
fn tlv(input: &[u8]) -> Option<(u8, &[u8], &[u8])> {
    let (&tag, rest) = input.split_first()?;
    if tag & 0x1f == 0x1f {
        return None;
    }
    let (&first, rest) = rest.split_first()?;
    let (len, rest) = if first < 0x80 {
        (usize::from(first), rest)
    } else {
        let n = usize::from(first & 0x7f);
        if n == 0 || n > 4 || rest.len() < n || rest[0] == 0 {
            return None;
        }
        let len = rest[..n]
            .iter()
            .fold(0usize, |acc, &b| (acc << 8) | usize::from(b));
        if len < 0x80 {
            return None;
        }
        (len, &rest[n..])
    };
    if rest.len() < len {
        return None;
    }
    Some((tag, &rest[..len], &rest[len..]))
}

/// The elements of a constructed value's contents.
fn elements(mut contents: &[u8]) -> Option<Vec<(u8, &[u8])>> {
    let mut out = Vec::new();
    while !contents.is_empty() {
        let (tag, value, rest) = tlv(contents)?;
        out.push((tag, value));
        contents = rest;
    }
    Some(out)
}

fn minimal_integer(v: &[u8]) -> bool {
    match v {
        [] => false,
        [_] => true,
        [0x00, next, ..] => next & 0x80 != 0,
        [0xff, next, ..] => next & 0x80 == 0,
        _ => true,
    }
}

fn oid(v: &[u8]) -> bool {
    let mut start = true;
    for &b in v {
        if start && b == 0x80 {
            return false;
        }
        start = b & 0x80 == 0;
    }
    !v.is_empty() && start
}

fn element_is(e: (u8, &[u8]), tag: u8) -> bool {
    e.0 == tag
        && match tag {
            0x02 => minimal_integer(e.1),
            0x06 => oid(e.1),
            0x01 => e.1 == [0x00] || e.1 == [0xff],
            0x03 | 0x81 | 0x82 => match e.1 {
                [] => false,
                [unused] => *unused == 0,
                [unused, ..] => *unused < 8,
            },
            0x17 | 0x18 => e.1.iter().all(|c| (0x20..0x7f).contains(c)),
            0x30 | 0x31 | 0xa0 | 0xa3 => elements(e.1).is_some(),
            _ => true,
        }
}

/// `AlgorithmIdentifier`: an OID and at most one parameter of any type.
fn algorithm(e: (u8, &[u8])) -> bool {
    if e.0 != 0x30 {
        return false;
    }
    match elements(e.1).as_deref() {
        Some([o]) => element_is(*o, 0x06),
        Some([o, _parameters]) => element_is(*o, 0x06),
        _ => false,
    }
}

/// `Name`: a sequence of sets of (OID, value).
fn name(e: (u8, &[u8])) -> bool {
    if e.0 != 0x30 {
        return false;
    }
    let Some(rdns) = elements(e.1) else {
        return false;
    };
    rdns.into_iter().all(|rdn| {
        rdn.0 == 0x31
            && elements(rdn.1).is_some_and(|atvs| {
                !atvs.is_empty() && atvs.into_iter().all(|atv| {
                atv.0 == 0x30
                    && matches!(elements(atv.1).as_deref(), Some([t, _]) if element_is(*t, 0x06))
            })
            })
    })
}

fn validity(e: (u8, &[u8])) -> bool {
    e.0 == 0x30
        && matches!(elements(e.1).as_deref(), Some([a, b])
            if [a, b].iter().all(|t| element_is(**t, 0x17) || element_is(**t, 0x18)))
}

fn extensions(e: (u8, &[u8])) -> bool {
    let Some(inner) = elements(e.1) else {
        return false;
    };
    let [seq] = inner.as_slice() else {
        return false;
    };
    seq.0 == 0x30
        && elements(seq.1).is_some_and(|exts| {
            exts.into_iter().all(|ext| {
                ext.0 == 0x30
                    && match elements(ext.1).as_deref() {
                        Some([id, value]) => element_is(*id, 0x06) && value.0 == 0x04,
                        Some([id, critical, value]) => {
                            element_is(*id, 0x06) && element_is(*critical, 0x01) && value.0 == 0x04
                        }
                        _ => false,
                    }
            })
        })
}

/// What reading one certificate string gives: python-rsa's `(n, e)`, a refusal (the adapter raises
/// out of `verify_signature`), or a reading this module does not hold.
enum Key {
    Rsa { n: BigUint, e: BigUint },
    Refuse,
    Python,
}

fn trim_bytes(mut b: &[u8]) -> &[u8] {
    let space = |c: &u8| matches!(c, b' ' | b'\t' | b'\n' | b'\r' | 0x0b | 0x0c);
    while b.first().is_some_and(space) {
        b = &b[1..];
    }
    while b.last().is_some_and(space) {
        b = &b[..b.len() - 1];
    }
    b
}

/// `rsa.pem.load_pem(contents, "CERTIFICATE")`; `None` where it raises a ValueError.
fn load_pem(contents: &[u8]) -> Option<Vec<u8>> {
    const START: &[u8] = b"-----BEGIN CERTIFICATE-----";
    const END: &[u8] = b"-----END CERTIFICATE-----";
    let mut in_part = false;
    let mut seen = false;
    let mut joined = Vec::new();
    // `bytes.splitlines`: \n, \r\n and \r
    let mut lines = Vec::new();
    let mut at = 0;
    let mut i = 0;
    while i < contents.len() {
        match contents[i] {
            b'\n' => {
                lines.push(&contents[at..i]);
                at = i + 1;
            }
            b'\r' => {
                lines.push(&contents[at..i]);
                if contents.get(i + 1) == Some(&b'\n') {
                    i += 1;
                }
                at = i + 1;
            }
            _ => {}
        }
        i += 1;
    }
    if at < contents.len() {
        lines.push(&contents[at..]);
    }
    for line in lines {
        // `bytes.strip()`: ASCII whitespace, vertical tab included
        let line = trim_bytes(line);
        if line.is_empty() {
            continue;
        }
        if line == START {
            if in_part {
                return None;
            }
            in_part = true;
            seen = true;
            continue;
        }
        if !in_part {
            continue;
        }
        if line == END {
            in_part = false;
            break;
        }
        if line.contains(&b':') {
            continue;
        }
        joined.extend_from_slice(line);
    }
    if !seen || in_part {
        return None;
    }
    a2b_base64(&joined).ok()
}

/// `_python_rsa.RSAVerifier.from_string` on a certificate string.
fn read_cert(cert: &str) -> Key {
    let data = cert.as_bytes();
    if !data
        .windows(27)
        .any(|w| w == b"-----BEGIN CERTIFICATE-----")
    {
        // a bare PEM public key: `rsa.PublicKey.load_pkcs1(..., "PEM")`, not read here
        return Key::Python;
    }
    let Some(der) = load_pem(data) else {
        return Key::Refuse;
    };
    let Some((0x30, certificate, remaining)) = tlv(&der) else {
        return Key::Python;
    };
    let Some(parts) = elements(certificate) else {
        return Key::Python;
    };
    let [tbs, signature_algorithm, signature] = parts.as_slice() else {
        return Key::Python;
    };
    if tbs.0 != 0x30 || !algorithm(*signature_algorithm) || !element_is(*signature, 0x03) {
        return Key::Python;
    }
    let Some(fields) = elements(tbs.1) else {
        return Key::Python;
    };
    let mut fields = fields.into_iter().peekable();
    if let Some(version) = fields.next_if(|f| f.0 == 0xa0)
        && !matches!(elements(version.1).as_deref(), Some([v]) if element_is(*v, 0x02))
    {
        return Key::Python;
    }
    let (Some(serial), Some(sig), Some(issuer), Some(valid), Some(subject), Some(spki)) = (
        fields.next(),
        fields.next(),
        fields.next(),
        fields.next(),
        fields.next(),
        fields.next(),
    ) else {
        return Key::Python;
    };
    if !element_is(serial, 0x02)
        || !algorithm(sig)
        || !name(issuer)
        || !validity(valid)
        || !name(subject)
        || spki.0 != 0x30
    {
        return Key::Python;
    }
    let _ = fields.next_if(|f| element_is(*f, 0x81));
    let _ = fields.next_if(|f| element_is(*f, 0x82));
    if let Some(ext) = fields.next_if(|f| f.0 == 0xa3)
        && !extensions(ext)
    {
        return Key::Python;
    }
    if fields.next().is_some() {
        return Key::Python;
    }
    let Some(spki) = elements(spki.1) else {
        return Key::Python;
    };
    let [key_algorithm, key_bits] = spki.as_slice() else {
        return Key::Python;
    };
    if !algorithm(*key_algorithm) || !element_is(*key_bits, 0x03) || key_bits.1[0] != 0 {
        return Key::Python;
    }
    if !remaining.is_empty() {
        // `decoder.decode` left bytes over: InvalidValue("Unused bytes")
        return Key::Refuse;
    }
    let key = &key_bits.1[1..];
    // `PublicKey.load_pkcs1(key, "DER")`: pyasn1 refuses anything that is not a SEQUENCE (an EC
    // point starts 0x04), and ignores what follows the SEQUENCE
    if key.first() != Some(&0x30) {
        return Key::Refuse;
    }
    let Some((0x30, seq, _ignored)) = tlv(key) else {
        return Key::Python;
    };
    let Some(ints) = elements(seq) else {
        return Key::Python;
    };
    let [n, e] = ints.as_slice() else {
        return Key::Python;
    };
    if !element_is(*n, 0x02) || !element_is(*e, 0x02) || n.1[0] & 0x80 != 0 || e.1[0] & 0x80 != 0 {
        return Key::Python;
    }
    let (n, e) = (BigUint::from_bytes_be(n.1), BigUint::from_bytes_be(e.1));
    if n == BigUint::ZERO || e == BigUint::ZERO {
        return Key::Python;
    }
    Key::Rsa { n, e }
}

// ---------------------------------------------------------------------------------------------
// `rsa.pkcs1.verify`
// ---------------------------------------------------------------------------------------------

/// `pkcs1.HASH_ASN1`, in its order (the digest is found by searching the decrypted block for each).
// recorded-literal: the DigestInfo prefixes python-rsa 4.9.1 searches for, in its dict order
const HASH_ASN1: [(&str, &[u8]); 9] = [
    (
        "MD5",
        b"\x30\x20\x30\x0c\x06\x08\x2a\x86\x48\x86\xf7\x0d\x02\x05\x05\x00\x04\x10",
    ),
    (
        "SHA-1",
        b"\x30\x21\x30\x09\x06\x05\x2b\x0e\x03\x02\x1a\x05\x00\x04\x14",
    ),
    (
        "SHA-224",
        b"\x30\x2d\x30\x0d\x06\x09\x60\x86\x48\x01\x65\x03\x04\x02\x04\x05\x00\x04\x1c",
    ),
    (
        "SHA-256",
        b"\x30\x31\x30\x0d\x06\x09\x60\x86\x48\x01\x65\x03\x04\x02\x01\x05\x00\x04\x20",
    ),
    (
        "SHA-384",
        b"\x30\x41\x30\x0d\x06\x09\x60\x86\x48\x01\x65\x03\x04\x02\x02\x05\x00\x04\x30",
    ),
    (
        "SHA-512",
        b"\x30\x51\x30\x0d\x06\x09\x60\x86\x48\x01\x65\x03\x04\x02\x03\x05\x00\x04\x40",
    ),
    (
        "SHA3-256",
        b"\x30\x31\x30\x0d\x06\x09\x60\x86\x48\x01\x65\x03\x04\x02\x08\x05\x00\x04\x20",
    ),
    (
        "SHA3-384",
        b"\x30\x41\x30\x0d\x06\x09\x60\x86\x48\x01\x65\x03\x04\x02\x09\x05\x00\x04\x30",
    ),
    (
        "SHA3-512",
        b"\x30\x51\x30\x0d\x06\x09\x60\x86\x48\x01\x65\x03\x04\x02\x0a\x05\x00\x04\x40",
    ),
];

enum Checked {
    /// `True`: SHA-256, and a signature below the modulus (OpenSSL accepts it too).
    Valid,
    /// `False` (`VerificationError`, or a ValueError the verifier catches): the next certificate.
    Invalid,
    /// An exception out of `verify_signature` (the padding's OverflowError for a key too short).
    Abort,
    /// python-rsa's verdict differs from OpenSSL's, or this module does not compute it.
    Python,
}

/// `_python_rsa.RSAVerifier.verify` (`rsa.pkcs1.verify` with python-rsa's digest search).
fn rsa_verify(message: &[u8], signature: &[u8], n: &BigUint, e: &BigUint) -> Checked {
    let k = usize::try_from(n.bits().div_ceil(8)).unwrap_or(usize::MAX);
    let s = BigUint::from_bytes_be(signature);
    let m = s.modpow(e, n);
    let digits = m.to_bytes_be();
    if digits.len() > k {
        return Checked::Python;
    }
    let mut clearsig = vec![0u8; k - digits.len()];
    clearsig.extend_from_slice(&digits);
    let found = HASH_ASN1
        .iter()
        .find(|(_, prefix)| clearsig.windows(prefix.len()).any(|w| w == *prefix));
    let Some((method, prefix)) = found else {
        return Checked::Invalid;
    };
    if *method != "SHA-256" {
        return Checked::Python;
    }
    let mut cleartext = prefix.to_vec();
    cleartext.extend_from_slice(&Sha256::digest(message));
    if k < 11 || cleartext.len() > k - 11 {
        return Checked::Abort;
    }
    let mut expected = vec![0x00, 0x01];
    expected.extend(std::iter::repeat_n(0xff, k - cleartext.len() - 3));
    expected.push(0x00);
    expected.extend_from_slice(&cleartext);
    if signature.len() != k || expected != clearsig {
        return Checked::Invalid;
    }
    if &s >= n {
        return Checked::Python;
    }
    Checked::Valid
}

/// `crypt.verify_signature(signed, signature, certs, RSAVerifier)`.
fn verify_signature(signed: &[u8], signature: &[u8], certs: &[&Py]) -> Step<()> {
    for (i, cert) in certs.iter().enumerate() {
        let more = i + 1 < certs.len();
        // `_helpers.to_bytes` raises on anything but a str
        let Py::Str(cert) = cert else {
            return Err(Verdict::Refuse);
        };
        let (n, e) = match read_cert(cert) {
            Key::Rsa { n, e } => (n, e),
            Key::Refuse => return Err(Verdict::Refuse),
            Key::Python => return Err(Verdict::Python),
        };
        match rsa_verify(signed, signature, &n, &e) {
            Checked::Valid => return Ok(()),
            Checked::Invalid => {}
            // OpenSSL would try the next certificate where python-rsa stops
            Checked::Abort if more => return Err(Verdict::Python),
            Checked::Abort => return Err(Verdict::Refuse),
            Checked::Python => return Err(Verdict::Python),
        }
    }
    Err(Verdict::Refuse)
}

// ---------------------------------------------------------------------------------------------
// `jwt.decode` and the adapter's claims
// ---------------------------------------------------------------------------------------------

/// A claim compared with an `int` clock: `None` where Python raises a TypeError.
enum Number {
    Int(num_bigint::BigInt),
    Float(f64),
}

fn number(v: &Py) -> Option<Number> {
    match v {
        Py::Bool(b) => Some(Number::Int(i32::from(*b).into())),
        Py::Int(s) => s.parse().ok().map(Number::Int),
        Py::Float(f) => Some(Number::Float(*f)),
        _ => None,
    }
}

/// `now < value`, exactly as Python compares an int with an int or a float.
fn now_before(now: i64, v: &Number) -> bool {
    match v {
        Number::Int(i) => &num_bigint::BigInt::from(now) < i,
        // `now` is far below 2**53, so its float is exact
        Number::Float(f) => (now as f64) < *f,
    }
}

/// `value < now`.
fn before_now(now: i64, v: &Number) -> bool {
    match v {
        Number::Int(i) => i < &num_bigint::BigInt::from(now),
        Number::Float(f) => *f < (now as f64),
    }
}

/// `str(claims.get(a) or claims.get(b) or "")` when that is a str: `Err(Python)` for any other value
/// `str()` would render.
fn text_claim(claims: &[(String, Py)], keys: &[&str]) -> Step<String> {
    for key in keys {
        match get(claims, key) {
            Some(v) if truthy(v) => {
                return match v {
                    Py::Str(s) => Ok(s.clone()),
                    _ => Err(Verdict::Python),
                };
            }
            _ => {}
        }
    }
    Ok(String::new())
}

/// `identity_platform.verify(raw, project_id=..., certs_provider=lambda: certs)` at the UNIX time
/// `now` (whole seconds, as `_helpers.datetime_to_secs(utcnow())`).
pub fn verify(raw: &str, project_id: &str, certs: &Py, now: i64) -> Verdict {
    let token = py_compat::strip(raw);
    if token.is_empty() || project_id.is_empty() {
        return Verdict::Refuse;
    }
    match decode(token.as_bytes(), project_id, certs, now)
        .and_then(|claims| claimed(&claims, project_id))
    {
        Ok(v) | Err(v) => v,
    }
}

/// `jwt.decode(token, certs=certs, audience=project_id)`: the payload, or the verdict.
fn decode(token: &[u8], project_id: &str, certs: &Py, now: i64) -> Step<Vec<(String, Py)>> {
    // `_unverified_decode`
    if token.iter().filter(|&&c| c == b'.').count() != 2 {
        return Err(Verdict::Refuse);
    }
    let mut parts = token.split(|&c| c == b'.');
    let (Some(h), Some(p), Some(s)) = (parts.next(), parts.next(), parts.next()) else {
        return Err(Verdict::Refuse);
    };
    let signed = &token[..h.len() + 1 + p.len()];
    let signature = padded_urlsafe_b64decode(s).map_err(|()| Verdict::Refuse)?;
    let header = segment(h)?;
    // the payload's reading is only needed once the signature holds; a refusal still comes first
    let payload = segment(p);
    let header = match header {
        Py::Dict(d) => d,
        _ => return Err(Verdict::Refuse),
    };
    let payload = match payload {
        Ok(Py::Dict(d)) => Ok(d),
        Ok(_) | Err(Verdict::Refuse) => return Err(Verdict::Refuse),
        Err(v) => Err(v),
    };
    match get(&header, "alg") {
        Some(Py::Str(a)) if a == "RS256" => {}
        // known to google-auth only when `cryptography` is installed: Python decides
        Some(Py::Str(a)) if a == "ES256" => return Err(Verdict::Python),
        // unsupported, or unhashable (a TypeError): refused either way
        _ => return Err(Verdict::Refuse),
    }
    let kid = get(&header, "kid").filter(|k| truthy(k));
    let Py::Dict(set) = certs else {
        return Err(Verdict::Python);
    };
    let to_check: Vec<&Py> = match kid {
        Some(Py::Str(k)) => match get(set, k) {
            Some(cert) => vec![cert],
            None => return Err(Verdict::Refuse),
        },
        // a number is not a key of a str-keyed mapping; a list or dict is unhashable
        Some(_) => return Err(Verdict::Refuse),
        None => set.iter().map(|(_, c)| c).collect(),
    };
    verify_signature(signed, &signature, &to_check)?;
    let payload = payload?;
    // `_verify_iat_and_exp` with no clock skew
    let (Some(iat), Some(exp)) = (get(&payload, "iat"), get(&payload, "exp")) else {
        return Err(Verdict::Refuse);
    };
    let iat = number(iat).ok_or(Verdict::Refuse)?;
    if now_before(now, &iat) {
        return Err(Verdict::Refuse);
    }
    let exp = number(exp).ok_or(Verdict::Refuse)?;
    if before_now(now, &exp) {
        return Err(Verdict::Refuse);
    }
    // `claim_audience not in [audience]`: only the same str
    match get(&payload, "aud") {
        Some(Py::Str(a)) if a == project_id => Ok(payload),
        _ => Err(Verdict::Refuse),
    }
}

/// The adapter's own checks after the decode.
fn claimed(claims: &[(String, Py)], project_id: &str) -> Step<Verdict> {
    let issuer = format!("https://securetoken.google.com/{project_id}");
    if !matches!(get(claims, "iss"), Some(Py::Str(i)) if *i == issuer) {
        return Err(Verdict::Refuse);
    }
    // a value `str()` renders is never blank, so the refusals below still hold before Python is asked
    let uid = text_claim(claims, &["user_id", "sub"]);
    if let Ok(u) = &uid
        && py_compat::strip(u).is_empty()
    {
        return Err(Verdict::Refuse);
    }
    let email = text_claim(claims, &["email"]);
    if let Ok(e) = &email
        && py_compat::strip(e).is_empty()
    {
        return Err(Verdict::Refuse);
    }
    let (uid, email) = (uid?, email?);
    let email = py_compat::strip(&email);
    // `str.lower()` beyond ASCII (and the database's own `lower()`) is Python's
    if !email.is_ascii() {
        return Err(Verdict::Python);
    }
    let name = text_claim(claims, &["name"])?;
    Ok(Verdict::Accept(Verified {
        uid: py_compat::strip(&uid).to_owned(),
        email: email.to_ascii_lowercase(),
        email_verified: get(claims, "email_verified").is_some_and(truthy),
        name: py_compat::strip(&name).to_owned(),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_as_binascii() {
        assert_eq!(a2b_base64(b"aGVsbG8="), Ok(b"hello".to_vec()));
        assert_eq!(a2b_base64(b"aGVsbG8"), Err(()));
        assert_eq!(a2b_base64(b"aGVs bG8=junk"), Ok(b"hello".to_vec()));
        assert_eq!(a2b_base64(b"a"), Err(()));
        assert_eq!(a2b_base64(b""), Ok(vec![]));
        assert_eq!(padded_urlsafe_b64decode(b"aGVsbG8"), Ok(b"hello".to_vec()));
        assert_eq!(padded_urlsafe_b64decode(b"-_8"), Ok(vec![0xfb, 0xff]));
    }

    #[test]
    fn empty_or_unconfigured_is_refused() {
        let certs = Py::Dict(vec![]);
        assert_eq!(verify("  ", "p", &certs, 0), Verdict::Refuse);
        assert_eq!(verify("a.b.c", "", &certs, 0), Verdict::Refuse);
        assert_eq!(verify("a.b", "p", &certs, 0), Verdict::Refuse);
    }

    /// Python's verdicts on mutated tokens (rust/tools/check_auth.sh writes them): every Rust
    /// `Accept` and `Refuse` must be Python's.
    #[test]
    #[ignore = "reads the vectors rust/tools/check_auth.sh writes"]
    fn every_python_verdict_is_the_same_here() {
        let path = std::env::var("AUTH_VECTORS").expect("AUTH_VECTORS");
        let doc: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(path).expect("vectors")).expect("json");
        let certs = match py_json::loads(doc["certs"].as_str().expect("certs").as_bytes()) {
            Loaded::Value(v) => v,
            _ => panic!("certs"),
        };
        let project = doc["project"].as_str().expect("project");
        let now = doc["now"].as_i64().expect("now");
        let (mut same, mut python, mut differ) = (0, 0, 0);
        let mut left = Vec::new();
        for case in doc["cases"].as_array().expect("cases") {
            let token = case["token"].as_str().expect("token");
            let want = &case["verdict"];
            let got = verify(token, project, &certs, now);
            let agrees = match &got {
                Verdict::Python => {
                    python += 1;
                    left.push(case["label"].as_str().unwrap_or_default().to_owned());
                    continue;
                }
                Verdict::Refuse => want.is_null(),
                Verdict::Accept(v) => {
                    *want
                        == serde_json::json!({
                            "uid": v.uid, "email": v.email,
                            "email_verified": v.email_verified, "name": v.name,
                        })
                }
            };
            if agrees {
                same += 1;
            } else {
                differ += 1;
                eprintln!("differ: {} python={want} rust={got:?}", case["label"]);
            }
        }
        println!("tokens: {same} same, {python} left to Python, {differ} differ");
        println!("left to Python: {}", left.join(", "));
        // base64 as `padded_urlsafe_b64decode` reads it (latin-1 characters stand for bytes)
        let mut b64_differ = 0;
        let b64 = doc["b64"].as_array().expect("b64");
        for case in b64 {
            let input: Vec<u8> = case["in"]
                .as_str()
                .expect("in")
                .chars()
                .map(|c| u8::try_from(u32::from(c)).expect("latin-1"))
                .collect();
            let got = padded_urlsafe_b64decode(&input)
                .ok()
                .map(|b| b.iter().map(|x| format!("{x:02x}")).collect::<String>());
            if got.as_deref() != case["out"].as_str() {
                b64_differ += 1;
                eprintln!(
                    "differ: base64 {:?} python={} rust={got:?}",
                    case["in"], case["out"]
                );
            }
        }
        println!("base64: {} strings, {b64_differ} differ", b64.len());
        // certificate strings as the RS256 verifier reads them
        let (mut cert_same, mut cert_python, mut cert_differ) = (0, 0, 0);
        for case in doc["cert_variants"].as_array().expect("cert_variants") {
            let got = match read_cert(case["cert"].as_str().expect("cert")) {
                Key::Python => {
                    cert_python += 1;
                    continue;
                }
                Key::Refuse => serde_json::Value::Null,
                Key::Rsa { n, e } => serde_json::json!([n.to_str_radix(16), e.to_str_radix(16)]),
            };
            if got == case["key"] {
                cert_same += 1;
            } else {
                cert_differ += 1;
                eprintln!(
                    "differ: certificate {} python={} rust={got}",
                    case["label"], case["key"]
                );
            }
        }
        println!(
            "certificates: {cert_same} same, {cert_python} left to Python, {cert_differ} differ"
        );
        // `rsa.pkcs1.verify` on crafted blocks
        let (mut rsa_same, mut rsa_python, mut rsa_differ) = (0, 0, 0);
        let hex = |v: &serde_json::Value| -> Vec<u8> {
            let s = v.as_str().expect("hex");
            (0..s.len())
                .step_by(2)
                .map(|i| u8::from_str_radix(&s[i..i + 2], 16).expect("hex"))
                .collect()
        };
        for case in doc["rsa"].as_array().expect("rsa") {
            let n = BigUint::parse_bytes(case["n"].as_str().expect("n").as_bytes(), 16).expect("n");
            let e = BigUint::parse_bytes(case["e"].as_str().expect("e").as_bytes(), 16).expect("e");
            let got = match rsa_verify(&hex(&case["msg"]), &hex(&case["sig"]), &n, &e) {
                Checked::Python => {
                    rsa_python += 1;
                    continue;
                }
                Checked::Valid => "valid:SHA-256",
                Checked::Invalid => "invalid",
                Checked::Abort => "abort",
            };
            if case["outcome"] == got {
                rsa_same += 1;
            } else {
                rsa_differ += 1;
                eprintln!(
                    "differ: rsa {} python={} rust={got}",
                    case["label"], case["outcome"]
                );
            }
        }
        println!("rsa blocks: {rsa_same} same, {rsa_python} left to Python, {rsa_differ} differ");
        assert_eq!(differ + b64_differ + cert_differ + rsa_differ, 0);
    }
}
