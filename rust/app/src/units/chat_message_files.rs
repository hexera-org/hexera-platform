//! The files a chat message carries (`POST /api/v1/chat/message` with `attachments`: ids from
//! `POST /api/v1/chat/attachments`), as Python keeps them with the message and gives them to Opus's turn:
//!
//! - `message.accept` -> `_with_text(locked, _carried_here(locked, inbound.attachments, inbound.faces))`: the ids the
//!   session's attachment index holds, as their public rows in the order sent, each once (`chat_attachments.resolve`:
//!   rust/chat-attachment-index-rs `resolved`, over the `attachments` column as read), cleaned with the faces
//!   (`user_notes.carried`: user-notes-rs), then each text file's read text put on its row (`chat_attachments.with_text`:
//!   the object under its entry's `text_key` read from the store, decoded as `bytes.decode("utf-8", "replace")`, its
//!   first `MAX_CHARS` code points, kept when `str.strip` leaves anything; a missing text, or a key the store refuses,
//!   is left off);
//! - `chat._engineer_reply` -> the pictures among the ids the session holds after the message was kept
//!   (`[r for r in ca.resolve(session, attachments) if r.get("kind") == "image"]`), as the talk task carries them
//!   (`engineer_chat._image_rows`: engineer-state-rs `image_rows`).
//!
//! Reading a file's bytes is not needed here: the rows are the index's, the text was read when the file was attached.
//! Python's (`Ok(None)`): a store that fails a text's read other than by a missing object (minio-py tries the GET
//! again, this read does not), an index only Python's `json.loads` reads, an id whose entry `public` raises on (Python's 500),
//! a read text holding a NUL (the database refuses the message: Python's 500), and a row holding a code point the
//! ported readers of the conversation take for half of a surrogate pair (U+10F800 and up: turn-rs `unlone` refuses it,
//! e.g. engineer-ask-rs `users_words` when the turn reads every word said so far).

use serde_json::{Map, Value, json};
use turn_rs::port::dicts::items_of;

use crate::stored_json;

type R<T> = Result<T, String>;

/// `chat_attachments.MAX_CHARS`: the most of an attached file's text a message keeps.
const MAX_CHARS: usize = 40_000;

/// The session's `attachments` column as `index_of` reads it (null when the row or the column holds none); None for a
/// document only Python's `json.loads` reads.
async fn index_column(sid: uuid::Uuid) -> R<Option<Value>> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let raw: Option<Option<String>> =
        sqlx::query_scalar("SELECT attachments::text FROM chat_sessions WHERE id = $1")
            .bind(sid)
            .fetch_optional(pool)
            .await
            .map_err(|e| e.to_string())?;
    Ok(match raw.flatten() {
        None => Some(Value::Null),
        Some(raw) => stored_json::loads_for_ports(raw.as_bytes()),
    })
}

/// The first code point the ported units read as a stand-in for half of a surrogate pair (turn-rs `carry`).
const STAND_IN: char = '\u{10F800}';

/// Whether a value holds a str (or a key) with a stand-in code point anywhere.
fn stands_in(v: &Value) -> bool {
    match v {
        Value::String(s) => s.chars().any(|c| c >= STAND_IN),
        Value::Array(items) => items.iter().any(stands_in),
        Value::Object(m) => m
            .iter()
            .any(|(k, x)| k.chars().any(|c| c >= STAND_IN) || stands_in(x)),
        _ => false,
    }
}

/// `chat_attachments.resolve(session, ids)` over the column as read; None where it raises (Python's 500).
fn resolve(index: &Value, ids: Value) -> Option<Vec<Value>> {
    chat_attachment_index_rs::port::resolved(index.clone(), ids).ok()
}

/// `bytes.decode("utf-8", "replace")[:MAX_CHARS]`: each maximal ill-formed subsequence one U+FFFD, as CPython's
/// decoder and `String::from_utf8_lossy` both replace it.
fn read_text(data: &[u8]) -> String {
    String::from_utf8_lossy(data)
        .chars()
        .take(MAX_CHARS)
        .collect()
}

/// `chat_attachments.with_text(session, rows)`: each text file's read text on its row (its entry's `text_key` read
/// from the store; a text the store cannot give now is left off, the row kept). None for a text the database
/// refuses (a NUL: Python's 500 when the message is written).
async fn with_text(index: &Value, rows: Vec<Value>) -> R<Option<Vec<Value>>> {
    let entries = items_of(index).unwrap_or_default();
    let mut out = Vec::new();
    for row in rows {
        let Value::Object(mut row) = row else {
            return Ok(None);
        };
        // `index.get(str(row.get("id") or ""))`
        let id = turn_rs::port::str_or_empty(row.get("id").unwrap_or(&Value::Null))?;
        let entry = entries
            .iter()
            .find(|(k, _)| k.as_str() == Some(id.as_str()))
            .map(|(_, v)| v);
        if row.get("kind") == Some(&json!("text"))
            && let Some(entry) = entry.filter(|e| turn_rs::port::is_mapping(e))
        {
            let key = turn_rs::port::at(entry, "text_key")?;
            if vocabulary_rs::port::truthy(&key) {
                // (`str(entry["text_key"])`, then the store's read: a key `normalize_key` refuses and a missing
                // object leave the text off; any other failure is Python's, whose minio client tries a GET again
                // where this read does not: nothing is written yet)
                let key = turn_rs::port::py_str(&key)?;
                let text = match crate::storage::normalize_key(&key) {
                    Err(_) => String::new(),
                    Ok(_) => match crate::storage::read_object(&key).await {
                        Ok(data) => read_text(&data),
                        Err(crate::storage::ReadError::NotFound) => String::new(),
                        Err(crate::storage::ReadError::Storage) => return Ok(None),
                    },
                };
                if !py_compat::strip(&text).is_empty() {
                    if text.contains('\0') {
                        return Ok(None);
                    }
                    row.insert("text".into(), Value::String(text));
                }
            }
        }
        out.push(Value::Object(row));
    }
    Ok(Some(out))
}

/// What `accept` appends beside the message's words (`_with_text(locked, _carried_here(locked, attachments, faces))`):
/// the files the session holds among `ids` (sent as `{"id": a}`, as `InboundMessage` carries them) with their read
/// text, and the faces as kept. Ok(None) when only Python keeps it. No attachment: the faces alone, nothing read.
pub(in crate::units) async fn extra(
    sid: uuid::Uuid,
    ids: &[String],
    faces: &Value,
) -> R<Option<Map<String, Value>>> {
    let (index, rows) = if ids.is_empty() {
        (Value::Null, Vec::new())
    } else {
        let Some(index) = index_column(sid).await? else {
            return Ok(None);
        };
        let sent = ids.iter().map(|a| json!({"id": a})).collect();
        let Some(rows) = resolve(&index, Value::Array(sent)) else {
            return Ok(None);
        };
        (index, rows)
    };
    let Ok(Value::Object(mut extra)) =
        user_notes_rs::port::carried(json!({"attachments": rows, "faces": faces}))
    else {
        return Ok(None);
    };
    // `_with_text`: `{**extra, "attachments": with_text(...)}` when it carries any (the key keeps its place)
    if let Some(Value::Array(rows)) = extra.get("attachments").cloned()
        && !rows.is_empty()
    {
        let Some(rows) = with_text(&index, rows).await? else {
            return Ok(None);
        };
        extra.insert("attachments".into(), Value::Array(rows));
    }
    if stands_in(extra.get("attachments").unwrap_or(&Value::Null)) {
        return Ok(None);
    }
    Ok(Some(extra))
}

/// The pictures Opus's turn is asked with (`_engineer_reply`: the session's image rows among `ids`, as sent, read now;
/// `engineer_chat._image_rows`). Ok(None) when only Python reads them.
pub(in crate::units) async fn images(sid: uuid::Uuid, ids: &[String]) -> R<Option<Value>> {
    let rows = if ids.is_empty() {
        Vec::new()
    } else {
        let Some(index) = index_column(sid).await? else {
            return Ok(None);
        };
        let Some(rows) = resolve(&index, json!(ids)) else {
            return Ok(None);
        };
        rows
    };
    let pictures: Vec<Value> = rows
        .into_iter()
        .filter(|r| r.get("kind") == Some(&json!("image")))
        .collect();
    Ok(engineer_state_rs::port::image_rows(Value::Array(pictures)).ok())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_decoded_as_python_decodes_it() {
        // (each line's Python: bytes.decode("utf-8", "replace"))
        for (raw, want) in [
            (&b"plain"[..], "plain"),
            (b"\xf0\x80\x80\x80", "\u{fffd}\u{fffd}\u{fffd}\u{fffd}"),
            (b"\xed\xa0\x80x", "\u{fffd}\u{fffd}\u{fffd}x"),
            (b"a\xe2\x82", "a\u{fffd}"),
            (b"\xe2\x82a", "\u{fffd}a"),
            (b"\xc0\xaf", "\u{fffd}\u{fffd}"),
            (b"\xf4\x90\x80\x80", "\u{fffd}\u{fffd}\u{fffd}\u{fffd}"),
            (b"\xef\xbb\xbfbom", "\u{feff}bom"),
            (b"\xff\xfe", "\u{fffd}\u{fffd}"),
        ] {
            assert_eq!(read_text(raw), want, "{raw:?}");
        }
        assert_eq!(
            read_text("\u{e9}".repeat(MAX_CHARS + 3).as_bytes())
                .chars()
                .count(),
            MAX_CHARS
        );
    }
}
