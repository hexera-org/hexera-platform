//! For rust/tools/check_face_map_read.sh: each archive named on the command line (one file each), read as
//! `face_map_read::read` reads it, one JSON line per archive: the map (`to_json`) or null.

use std::io::Write;

fn main() {
    let mut out = std::io::stdout().lock();
    for path in std::env::args().skip(1) {
        let line = match std::fs::read(&path) {
            Ok(data) => face_map_read::read(&data)
                .map_or(serde_json::Value::Null, |m| face_map_read::to_json(&m)),
            Err(e) => serde_json::json!({"unreadable": e.to_string()}),
        };
        if writeln!(out, "{line}").is_err() {
            return;
        }
    }
}
