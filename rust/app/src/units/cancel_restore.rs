//! `engineer/record.restore` as `leftovers` (cancel_followup.rs) and `engineer_chat.plan_record` (card_commands.rs) use
//! it, read without writing anything: the stored record unpacked (`_fetch`: `safe_extract_tar` with the record's
//! limits), its `session.json` read (`repoint` rewrites only its builds' paths, which neither reads), the slots it has
//! not emptied taken in (`_take_midrun`: record-merge-rs's `taken_in`, the pictures looked up, the chat put in time
//! order), then (for `leftovers`) the notes it still holds untaken. The helpers `_slots` and `_with_answer` read with
//! (`json_of`, `with_answer`, the midrun keys) live here, shared with cancel_followup.rs.
//!
//! Python's alone (decided here, before anything is counted): an archive that is not a plain one (a gzip that does
//! not end cleanly or has more after it, a tar header with a bad checksum, a type other than a file, a directory or a
//! pax header of the keys `pack` writes, a number in another spelling, setuid bits, a name that is not UTF-8), any
//! archive `safe_extract_tar` refuses or that would extract one path twice, a build path `repoint` checks that could
//! make the file system raise, a picture whose place in the folder is a directory or under a file, and every value
//! this side's JSON model does not read as Python reads it.

use std::collections::{HashMap, HashSet};
use std::io::Read;

use serde_json::Value;

use crate::stored_json;
use crate::validation::py_json;

/// The most a record may hold, unpacked, before this side leaves it to Python.
const UNPACKED_BYTES: u64 = 64 * 1024 * 1024;
/// `engineer/record.MAX_BYTES`: `_fetch`'s per-file limit, and twice it in all.
const MAX_BYTES: u64 = 400 * 1024 * 1024;

/// Past this many slots the follow-up is left to Python (`engineer/record.MAX_SLOTS` is a backstop never reached).
pub(in crate::units) const SLOTS_READ: usize = 10_000;
/// `engineer/record.MAX_SLOTS`: `_slots` reads no slot from this one on.
const MAX_SLOTS: i64 = 100_000;

/// What a stored JSON document is to `_get_json` (`json.loads(read_text("utf-8"))`).
pub(in crate::units) enum Got {
    Value(Value),
    Raises,
    Python,
}

pub(in crate::units) fn json_of(raw: &[u8]) -> Got {
    let Ok(text) = std::str::from_utf8(raw) else {
        return Got::Raises;
    };
    // (a BOM or a NUL: `json.loads` of the text refuses both; of the bytes it would read other encodings)
    if text.starts_with('\u{feff}') || text.contains('\0') {
        return Got::Raises;
    }
    match stored_json::loads(text.as_bytes()) {
        Some(v) if plain(&v) => Got::Value(v),
        Some(_) => Got::Python,
        None => match py_json::loads(text.as_bytes()) {
            py_json::Loaded::Invalid { .. } => Got::Raises,
            _ => Got::Python,
        },
    }
}

/// A value of plain JSON, read the same by both sides: no marker for a number past 64 bits, a non-finite float or half
/// of a surrogate pair, no float of 2**63 or more, no dict whose keys read like a marker.
pub(in crate::units) fn plain(v: &Value) -> bool {
    match v {
        Value::Array(items) => items.iter().all(plain),
        Value::Object(m) => {
            m.keys().all(|k| !k.starts_with('$') || m.len() > 1) && m.values().all(plain)
        }
        Value::Number(n) => !n.is_f64() || n.as_f64().is_some_and(|x| x.abs() < 2f64.powi(63)),
        _ => true,
    }
}

pub(in crate::units) fn truthy(v: &Value) -> bool {
    py_compat::truthy(v)
}

/// `str(v)`.
pub(in crate::units) fn py_str(v: &Value) -> Result<String, String> {
    turn_rs::port::py_str(v)
}

/// `n.get(key)` of a plain dict (None for a key it does not hold).
pub(in crate::units) fn get<'a>(n: &'a Value, key: &str) -> Option<&'a Value> {
    n.as_object().and_then(|m| m.get(key))
}

pub(in crate::units) fn midrun(sid: &str, name: String) -> Result<String, String> {
    artifact_keys_rs::port::engineer_midrun_key(sid.to_owned(), name)
}

/// `str(note.get("id"))` of a note that is a dict (Err where `str` is not this side's).
pub(in crate::units) fn note_id(note: &Value) -> Result<String, String> {
    py_str(get(note, "id").unwrap_or(&Value::Null))
}

/// The midrun key of a message's file (`claim/<id>.json`, `answer/<id>.json`), None where the store refuses the key
/// (`normalize_key`: the call raises there).
pub(in crate::units) fn note_key(
    sid: &str,
    kind: &str,
    id: &str,
) -> Result<Option<String>, String> {
    let key = midrun(sid, format!("{kind}/{id}.json"))?;
    Ok(crate::storage::normalize_key(&key).ok())
}

/// What `_with_answer` makes of a note.
pub(in crate::units) enum Answered {
    Note(Value),
    /// It raises (`list(note.get("pictures") or [])` of a number, say): out of `_slots`.
    Raises,
    Python,
}

/// `_with_answer(store, session_id, note)`: the note with the answer the engineer gave it once that is kept
/// (record-merge-rs's `answered`).
pub(in crate::units) async fn with_answer(sid: &str, note: Value) -> Result<Answered, String> {
    let Some(m) = note.as_object() else {
        return Ok(Answered::Note(note));
    };
    let bare = |k: &str| m.get(k).is_none_or(|v| !truthy(v));
    if !bare("taken") || !bare("answer") || bare("id") {
        return Ok(Answered::Note(note));
    }
    // (inside its `try`: a key the store refuses, or an answer that cannot be read, leaves the note as it is)
    let Some(key) = note_key(sid, "answer", &note_id(&note)?)? else {
        return Ok(Answered::Note(note));
    };
    if !matches!(crate::storage::exists(&key).await, Ok(true)) {
        return Ok(Answered::Note(note));
    }
    let Ok(raw) = crate::storage::get_bytes(&key).await else {
        return Ok(Answered::Note(note));
    };
    let got = match json_of(&raw) {
        Got::Value(got) => got,
        Got::Raises => return Ok(Answered::Note(note)),
        Got::Python => return Ok(Answered::Python),
    };
    Ok(match record_merge_rs::port::answered(note, got) {
        Ok(v) if plain(&v) => Answered::Note(v),
        Ok(_) => Answered::Python,
        Err(_) => Answered::Raises,
    })
}

/// What `restore` comes to, for `leftovers`.
pub(in crate::units) enum Restored {
    /// It returns False (no `session.json`, or `repoint` raises): `leftovers` reads the slots from the first.
    No,
    /// The record's `session.json` as `leftovers` reads it once the slots are taken in, and the bytes of its
    /// `scene/scene.json` when the record holds that file (`engineer_chat._scene_facts` reads it; none when it is
    /// missing or a directory: its `read_text` raises an OSError there).
    Session(Value, Option<Vec<u8>>),
    /// Something read here is not as Python reads it.
    Python,
}

/// A record unpacked: its files by their path as `_safe_member_path` joins it, and its directories.
struct Archive {
    files: HashMap<String, Vec<u8>>,
    dirs: HashSet<String>,
}

/// A tar number (`nti`): plain octal digits between NULs and spaces; None for anything else (base 256 included).
fn octal(field: &[u8]) -> Option<u64> {
    if matches!(field.first(), Some(0o200 | 0o377)) {
        return None;
    }
    let end = field.iter().position(|b| *b == 0).unwrap_or(field.len());
    let text = std::str::from_utf8(&field[..end]).ok()?;
    let text =
        text.trim_matches(|c: char| c.is_ascii_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c));
    if text.is_empty() {
        return Some(0);
    }
    if !text.bytes().all(|b| (b'0'..=b'7').contains(&b)) {
        return None;
    }
    u64::from_str_radix(text, 8).ok()
}

/// A text field cut at its first NUL (`nts`), as UTF-8; None for any other encoding.
fn text_field(field: &[u8]) -> Option<String> {
    let end = field.iter().position(|b| *b == 0).unwrap_or(field.len());
    String::from_utf8(field[..end].to_vec()).ok()
}

/// A pax header's records (`_proc_pax`): Some(path) when it names one, Some(None) when it does not; None for any
/// record this side does not read exactly as Python does.
fn pax_path(buf: &[u8]) -> Option<Option<String>> {
    let mut path = None;
    let mut at = 0;
    while at < buf.len() && buf[at] != 0 {
        let digits = buf[at..].iter().take_while(|b| b.is_ascii_digit()).count();
        if digits == 0 || digits > 9 {
            return None;
        }
        let len: usize = std::str::from_utf8(&buf[at..at + digits])
            .ok()?
            .parse()
            .ok()?;
        let record = buf.get(at..at + len)?;
        let body = record.get(digits + 1..)?.strip_suffix(b"\n")?;
        if record.get(digits) != Some(&b' ') {
            return None;
        }
        let eq = body.iter().position(|b| *b == b'=')?;
        let (key, value) = (&body[..eq], &body[eq + 1..]);
        match key {
            b"path" => path = Some(String::from_utf8(value.to_vec()).ok()?),
            b"mtime" | b"atime" | b"ctime" => {}
            _ => return None,
        }
        at += len;
    }
    buf[at..].iter().all(|b| *b == 0).then_some(path)
}

/// `_safe_member_path`'s parts of a name (None where it refuses it).
fn parts_of(name: &str, max_len: usize, max_depth: usize) -> Option<Vec<String>> {
    // (a NUL, a part too long for the file system or a very long path raises outside `safe_extract_tar`'s refusals:
    // left to Python too)
    if name.is_empty()
        || name == "."
        || name == "./"
        || name.chars().count() > max_len
        || name.contains('\0')
    {
        return None;
    }
    if name.starts_with('/') || name.chars().nth(1) == Some(':') {
        return None;
    }
    let replaced = name.replace('\\', "/");
    let parts: Vec<String> = replaced
        .split('/')
        .filter(|p| !p.is_empty() && *p != ".")
        .map(str::to_owned)
        .collect();
    if parts.iter().any(|p| p == ".." || p.len() > 255)
        || parts.len() > max_depth
        || parts.is_empty()
        || name.len() > 3000
    {
        return None;
    }
    Some(parts)
}

/// A limit as `default_limits` reads it from the environment (`int(...)`, or `float(...)` when `float`), only in its
/// plain spelling and when `validate_limits` takes it (above 0); None for anything else.
fn limit(name: &str, default: &str, float: bool) -> Option<f64> {
    let text = crate::python_api::optional_env(name, default);
    let plain = !text.is_empty()
        && text.bytes().any(|b| b.is_ascii_digit())
        && text
            .bytes()
            .all(|b| b.is_ascii_digit() || (float && b == b'.'))
        && text.bytes().filter(|b| *b == b'.').count() <= 1;
    let got: f64 = text.parse().ok().filter(|_| plain)?;
    (got > 0.0 && got < 1e15).then_some(got)
}

/// `_fetch(store, key, dest)` of the stored bytes, read only: Some(the archive) when `safe_extract_tar` extracts it as
/// read here, None for anything Python is left to judge (a refusal included).
fn unpack(raw: &[u8]) -> Option<Archive> {
    let mut rest = raw;
    let mut data = Vec::new();
    {
        let mut gz = flate2::bufread::GzDecoder::new(&mut rest);
        (&mut gz)
            .take(UNPACKED_BYTES + 1)
            .read_to_end(&mut data)
            .ok()?;
    }
    if !rest.is_empty() || data.len() as u64 > UNPACKED_BYTES || data.is_empty() {
        return None;
    }
    // (`default_limits()` reads every limit, the three `_fetch` replaces included: one int() that raises is Python's)
    let gib = (512 * 1024 * 1024).to_string();
    let _ = limit("WORKSPACE_ARCHIVE_MAX_BYTES", &gib, false)?;
    let _ = limit(
        "WORKSPACE_ARCHIVE_MAX_TOTAL_BYTES",
        &(4 * 1024 * 1024 * 1024u64).to_string(),
        false,
    )?;
    let _ = limit(
        "WORKSPACE_ARCHIVE_MAX_FILE_BYTES",
        &(1024 * 1024 * 1024).to_string(),
        false,
    )?;
    let entries = limit("WORKSPACE_ARCHIVE_MAX_ENTRIES", "20000", false)?;
    let depth = limit("WORKSPACE_ARCHIVE_MAX_DEPTH", "40", false)?;
    let path_len = limit("WORKSPACE_ARCHIVE_MAX_PATH_LEN", "1024", false)?;
    let ratio = limit("WORKSPACE_ARCHIVE_MAX_RATIO", "200.0", true)?;
    let (depth, path_len) = (depth as usize, path_len as usize);
    // (name, is a directory, data)
    let mut members: Vec<(String, bool, &[u8])> = Vec::new();
    let mut pax: Option<Option<String>> = None;
    let mut at = 0;
    loop {
        if at == data.len() {
            if pax.is_some() {
                return None;
            }
            break;
        }
        let head = data.get(at..at + 512)?;
        if head.iter().all(|b| *b == 0) {
            if pax.is_some() {
                return None;
            }
            break;
        }
        let sum: u64 = head
            .iter()
            .enumerate()
            .map(|(i, b)| {
                if (148..156).contains(&i) {
                    32
                } else {
                    u64::from(*b)
                }
            })
            .sum();
        if octal(&head[148..156])? != sum || &head[257..265] != b"ustar\x0000" {
            return None;
        }
        // (`frombuf` reads every number: one that is not plain octal raises there, which ends the archive quietly)
        for (from, to) in [(108, 116), (116, 124), (136, 148), (329, 337), (337, 345)] {
            octal(&head[from..to])?;
        }
        let size = octal(&head[124..136])?;
        let mode = octal(&head[100..108])?;
        if mode & 0o6000 != 0 {
            return None;
        }
        let padded = usize::try_from(size.div_ceil(512) * 512).ok()?;
        let body = data.get(at + 512..at + 512 + usize::try_from(size).ok()?)?;
        data.get(at + 512..at + 512 + padded)?;
        let kind = head[156];
        if kind == b'x' {
            if pax.is_some() {
                return None;
            }
            pax = Some(pax_path(data.get(at + 512..at + 512 + padded)?)?);
            at += 512 + padded;
            continue;
        }
        let mut name = text_field(&head[0..100])?;
        let prefix = text_field(&head[345..500])?;
        let dir = match kind {
            b'5' => true,
            0 if name.ends_with('/') => true,
            b'0' | 0 => false,
            _ => return None,
        };
        if dir {
            if size != 0 {
                return None;
            }
            name = name.trim_end_matches('/').to_owned();
        }
        if !prefix.is_empty() {
            name = format!("{prefix}/{name}");
        }
        if let Some(Some(path)) = pax.take() {
            name = path.trim_end_matches('/').to_owned();
        }
        members.push((name, dir, body));
        at += 512 + if dir { 0 } else { padded };
    }
    // `_validate_members`, every refusal left to Python
    if members.len() as f64 > entries {
        return None;
    }
    let mut seen = HashSet::new();
    let mut total: u64 = 0;
    let mut out = Archive {
        files: HashMap::new(),
        dirs: HashSet::new(),
    };
    for (name, dir, body) in &members {
        let parts = parts_of(name, path_len, depth)?;
        let norm = name.replace('\\', "/").trim_end_matches('/').to_owned();
        if !seen.insert(norm) {
            return None;
        }
        let joined = parts.join("/");
        if out.files.contains_key(&joined) || out.dirs.contains(&joined) {
            return None;
        }
        if *dir {
            out.dirs.insert(joined);
        } else {
            if body.len() as u64 > MAX_BYTES {
                return None;
            }
            total += body.len() as u64;
            out.files.insert(joined, body.to_vec());
        }
    }
    if total > 2 * MAX_BYTES || (total as f64) / (raw.len() as f64) > ratio {
        return None;
    }
    // a file that another member's path runs through (extracting it raises)
    let under = |p: &str| {
        let mut prefix = String::new();
        for part in p
            .split('/')
            .collect::<Vec<_>>()
            .split_last()
            .map_or(&[][..], |(_, a)| a)
        {
            if !prefix.is_empty() {
                prefix.push('/');
            }
            prefix.push_str(part);
            if out.files.contains_key(&prefix) {
                return true;
            }
        }
        false
    };
    if out.files.keys().chain(out.dirs.iter()).any(|p| under(p)) {
        return None;
    }
    Some(out)
}

/// `pathlib.PurePosixPath(text).name`.
fn path_name(text: &str) -> &str {
    text.split('/')
        .rfind(|p| !p.is_empty() && *p != ".")
        .unwrap_or_default()
}

/// Whether `repoint` raises on this `session.json`: Some(true) it raises, Some(false) it does not, None where the file
/// system's answer (a name too long) is not foreseen here.
fn repoint_raises(s: &Value) -> Option<bool> {
    let Some(m) = s.as_object() else {
        return Some(true);
    };
    let builds = match m.get("builds") {
        Some(b) if truthy(b) => b,
        _ => return Some(false),
    };
    let Some(builds) = builds.as_object() else {
        return Some(true);
    };
    for b in builds.values() {
        let Some(b) = b.as_object() else {
            return Some(true);
        };
        for k in ["mesh_path", "facts_path", "arrays_path"] {
            let v = match b.get(k) {
                Some(v) if truthy(v) => py_str(v).ok()?,
                _ => String::new(),
            };
            let v = v.replace('\\', "/");
            let Some(at) = v.rfind("/builds/") else {
                continue;
            };
            let tail = &v[at + 1..];
            // (`Path.exists` answers False for ENOENT, ENOTDIR and a path it cannot encode; ENAMETOOLONG raises)
            // (a path that climbs out with `..` may meet a folder this process cannot read: EACCES raises)
            if tail.len() > 3000 || tail.split('/').any(|p| p.len() > 255 || p == "..") {
                return None;
            }
        }
    }
    Some(false)
}

/// What `_pictures_in` does for these notes: Ok(true) it raises (a key the store refuses), Ok(false) it does not, Err
/// where it is Python's. `sid` and the archive's own folders decide where each picture would land.
async fn pictures_raise(
    sid: &str,
    notes: &[Value],
    archive: &Archive,
) -> Result<Option<bool>, String> {
    for note in notes {
        let pictures = match note.get("pictures") {
            Some(p) if truthy(p) => p,
            _ => continue,
        };
        let names: Vec<Value> = match pictures {
            Value::Array(a) => a.clone(),
            Value::String(s) => s.chars().map(|c| Value::String(c.to_string())).collect(),
            Value::Object(m) => m.keys().map(|k| Value::String(k.clone())).collect(),
            // (`for name in 5`: TypeError)
            _ => return Ok(Some(true)),
        };
        let id = py_str(note.get("id").unwrap_or(&Value::Null))?;
        for name in names {
            let name = py_str(&name)?;
            let file = path_name(&name);
            let key = artifact_keys_rs::port::engineer_midrun_key(
                sid.to_owned(),
                format!("pictures/{id}/{file}"),
            )?;
            if crate::storage::normalize_key(&key).is_err() {
                return Ok(Some(true));
            }
            if !crate::storage::exists(&key).await? {
                continue;
            }
            // `(folder / "pictures").mkdir(...)` under a file, or the picture written over a directory
            let place = format!("pictures/{file}");
            if archive.files.contains_key("pictures")
                || archive.dirs.contains(&place)
                || archive
                    .files
                    .keys()
                    .chain(archive.dirs.iter())
                    .any(|p| p.starts_with(&format!("{place}/")))
            {
                return Ok(None);
            }
        }
    }
    Ok(Some(false))
}

/// Whether `sorted(s.get("chat") or [], key=lambda e: float(e.get("time") or 0))` raises.
fn chat_sort_raises(s: &Value) -> Result<bool, String> {
    let chat = s.get("chat").filter(|c| truthy(c));
    let items: Vec<Value> = match chat {
        None => return Ok(false),
        Some(Value::Array(a)) => a.clone(),
        // (a text's characters and a dict's keys are no dicts: `e.get` raises; a number is not iterable)
        Some(_) => return Ok(true),
    };
    for e in &items {
        let Some(e) = e.as_object() else {
            return Ok(true);
        };
        if let Some(t) = e.get("time").filter(|t| truthy(t))
            && turn_rs::port::number(t).is_err()
        {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `restore(sid, here)` for `leftovers` and `engineer_chat.plan_record` (card_commands.rs), the record known to be there.
pub(in crate::units) async fn restore(sid: &str, record: &str) -> Result<Restored, String> {
    let raw = crate::storage::get_bytes(record).await?;
    let Some(archive) = tokio::task::spawn_blocking(move || unpack(&raw))
        .await
        .map_err(|e| e.to_string())?
    else {
        return Ok(Restored::Python);
    };
    if archive.dirs.contains("session.json") {
        return Ok(Restored::Python);
    }
    let Some(text) = archive.files.get("session.json") else {
        return Ok(Restored::No);
    };
    // `repoint`: json.loads of the file, its builds' paths pointed here (raising: restore is False)
    let s = match json_of(text) {
        Got::Value(s) => s,
        Got::Raises => return Ok(Restored::No),
        Got::Python => return Ok(Restored::Python),
    };
    match repoint_raises(&s) {
        Some(true) => return Ok(Restored::No),
        Some(false) => {}
        None => return Ok(Restored::Python),
    }
    // `_take_midrun`, inside its own `try`: anything that raises leaves session.json as repoint wrote it
    let scene = archive.files.get("scene/scene.json").cloned();
    Ok(match take_midrun(sid, &s, &archive).await? {
        Taken::Merged(s) => Restored::Session(s, scene),
        Taken::Raises => Restored::Session(s, scene),
        Taken::Python => Restored::Python,
    })
}

enum Taken {
    Merged(Value),
    Raises,
    Python,
}

/// `_take_midrun(here, sid, store)` of a record's `session.json` `s`.
async fn take_midrun(sid: &str, s: &Value, archive: &Archive) -> Result<Taken, String> {
    let start = match record_merge_rs::port::slot_start(s.clone()) {
        Ok(Value::Number(n)) => match n.as_i64() {
            Some(n) => n,
            None => return Ok(Taken::Python),
        },
        Ok(_) => return Ok(Taken::Python),
        Err(_) => return Ok(Taken::Raises),
    };
    // `list(_slots(store, sid, start))`: each slot with its answer, up to the first empty one
    let mut slots = Vec::new();
    let mut n = start;
    loop {
        if n >= MAX_SLOTS {
            break;
        }
        if n - start >= SLOTS_READ as i64 {
            return Ok(Taken::Python);
        }
        let key = midrun(sid, format!("slot/{n:06}.json"))?;
        if crate::storage::normalize_key(&key).is_err() {
            return Ok(Taken::Python);
        }
        if !crate::storage::exists(&key).await? {
            break;
        }
        let note = match json_of(&crate::storage::get_bytes(&key).await?) {
            Got::Value(v) => v,
            Got::Raises => return Ok(Taken::Raises),
            Got::Python => return Ok(Taken::Python),
        };
        match with_answer(sid, note).await? {
            Answered::Note(note) => slots.push(serde_json::json!({ "$tuple": [n, note] })),
            Answered::Raises => return Ok(Taken::Raises),
            Answered::Python => return Ok(Taken::Python),
        }
        n += 1;
    }
    let mut merged = s.clone();
    let got = match record_merge_rs::port::taken_in(&mut merged, Value::Array(slots)) {
        Ok(got) => got,
        Err(_) => return Ok(Taken::Raises),
    };
    let (Some(session), Some(Value::Array(pictured))) = (got.get("session"), got.get("pictured"))
    else {
        return Ok(Taken::Python);
    };
    if !plain(session) {
        return Ok(Taken::Python);
    }
    match pictures_raise(sid, pictured, archive).await? {
        Some(true) => return Ok(Taken::Raises),
        Some(false) => {}
        None => return Ok(Taken::Python),
    }
    if chat_sort_raises(session)? {
        return Ok(Taken::Raises);
    }
    // (json.dumps(indent=1) then json.loads of the plain values read here: the same values)
    Ok(Taken::Merged(session.clone()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_path_name_is_pathlib_s() {
        for (text, want) in [
            ("a.png", "a.png"),
            ("a/b.png", "b.png"),
            ("a/", "a"),
            ("", ""),
            (".", ""),
            ("..", ".."),
            ("a/.", "a"),
            ("/", ""),
            ("a//b", "b"),
        ] {
            assert_eq!(path_name(text), want, "{text}");
        }
    }

    #[test]
    fn a_tar_number_is_plain_octal() {
        assert_eq!(octal(b"0000644\0"), Some(0o644));
        assert_eq!(octal(b"  17 \0\0\0"), Some(0o17));
        assert_eq!(octal(b"\0\0\0"), Some(0));
        assert_eq!(octal(b"0_7\0"), None);
        assert_eq!(octal(b"\x80\0\0\0"), None);
    }

    #[test]
    fn pax_records_are_read_as_tarfile_reads_them() {
        let mut buf = b"28 mtime=1798067173.8315804\n".to_vec();
        buf.resize(512, 0);
        assert_eq!(pax_path(&buf), Some(None));
        let mut buf = b"19 path=a/b/c.json\n".to_vec();
        buf.resize(512, 0);
        assert_eq!(pax_path(&buf), Some(Some("a/b/c.json".into())));
        let mut buf = b"21 hdrcharset=BINARY\n".to_vec();
        buf.resize(512, 0);
        assert_eq!(pax_path(&buf), None);
    }
}
