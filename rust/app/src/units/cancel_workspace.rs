//! `build_ledger_db.workspace_record(job_workspace(job_id))` for the cancel's ledger row (`record_job_end`): what the
//! job's workspace folder holds, the newest attempt's - the engineer's build file, the run's step times, the mesh's
//! declared quality - each the newest file of its name anywhere under the folder (`rglob`, by `st_mtime`), read as
//! `json.loads(path.read_text("utf-8"))` reads it, a file that cannot be read counting as none.
//!
//! Python's alone (`read` answers None): a folder holding a symbolic link or anything but folders and plain files, a
//! folder that cannot be listed, two newest files of one name with the same time (which one `max` keeps follows the
//! listing order), a file whose JSON the model here does not hold (another encoding, nesting past its depth), and a run
//! with no step times kept but a step log (`fea_times.read` and `summary` sum the log: not ported).

use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

use serde_json::Value;

use crate::stored_json;
use crate::validation::py_json;

/// `contracts/workspace.ENGINEER_FILE`, `engines/fea_times.TIMES_FILE` and `LOG_FILE`, and the mesh's quality file.
const ENGINEER_FILE: &str = "engineer_build.json";
const TIMES_FILE: &str = "fea_times.json";
const LOG_FILE: &str = "fea_stage_log.jsonl";
const QUALITY_FILE: &str = "mesh_quality.json";

/// What the workspace holds for the ledger (`workspace_record`'s dict): each absent when the folder has none.
#[derive(Default)]
pub(super) struct Record {
    pub(super) engineer: Option<Value>,
    pub(super) stages: Option<Value>,
    pub(super) quality: Option<Value>,
}

/// Every plain file under `root` with its `st_mtime`; None for anything listed here that is not modelled.
fn files(root: &Path) -> Option<Vec<(PathBuf, f64)>> {
    let mut out = Vec::new();
    let mut dirs = vec![root.to_path_buf()];
    while let Some(dir) = dirs.pop() {
        for entry in std::fs::read_dir(&dir).ok()? {
            let entry = entry.ok()?;
            let meta = std::fs::symlink_metadata(entry.path()).ok()?;
            let kind = meta.file_type();
            if kind.is_dir() {
                dirs.push(entry.path());
            } else if kind.is_file() {
                // `os.stat_result.st_mtime`: the seconds and the nanoseconds as CPython adds them
                #[expect(
                    clippy::cast_precision_loss,
                    reason = "CPython's own float of the time: (double)sec + nsec * 1e-9"
                )]
                let at = meta.mtime() as f64 + meta.mtime_nsec() as f64 * 1e-9;
                out.push((entry.path(), at));
            } else {
                return None;
            }
        }
    }
    Some(out)
}

/// `_newest(root, name)`: the newest file of that name; `Some(None)` for none, None where two share the newest time.
fn newest(all: &[(PathBuf, f64)], name: &str) -> Option<Option<PathBuf>> {
    let found: Vec<&(PathBuf, f64)> = all
        .iter()
        .filter(|(p, _)| p.file_name().is_some_and(|n| n == name))
        .collect();
    let Some(top) = found.iter().map(|(_, at)| *at).reduce(f64::max) else {
        return Some(None);
    };
    let mut at_top = found.iter().filter(|(_, at)| *at == top);
    let first = at_top.next().map(|(p, _)| p.clone());
    if at_top.next().is_some() {
        return None;
    }
    Some(first)
}

/// `_read_json(path)`: `json.loads(path.read_text(encoding="utf-8"))`, None where it cannot be read (OSError,
/// ValueError); the outer None for a document not modelled here.
fn read_json(path: Option<&Path>) -> Option<Option<Value>> {
    let Some(path) = path else {
        return Some(None);
    };
    let Ok(raw) = std::fs::read(path) else {
        return Some(None);
    };
    // `read_text`: strict UTF-8 (a BOM is kept, and `json.loads` of a str refuses it), newlines read as "\n" (the same
    // value: a raw line break is refused inside a string and is blank between tokens)
    let Ok(text) = std::str::from_utf8(&raw) else {
        return Some(None);
    };
    if text.starts_with('\u{feff}') || text.contains('\0') {
        return Some(None);
    }
    let text = text.replace("\r\n", "\n").replace('\r', "\n");
    if let Some(v) = stored_json::loads_for_ports(text.as_bytes()) {
        return Some(Some(v));
    }
    match py_json::loads(text.as_bytes()) {
        py_json::Loaded::Invalid { .. } => Some(None),
        _ => None,
    }
}

/// A dict as the ports hand one over.
fn is_dict(v: &Value) -> bool {
    match v.as_object() {
        Some(m) if m.len() == 1 && m.get("$object").is_some_and(Value::is_object) => true,
        _ => stored_json::dict(v).is_some(),
    }
}

/// `workspace_record(ws)`; None where it is Python's (the module's head).
pub(super) fn read(ws: &Path) -> Option<Record> {
    let mut out = Record::default();
    match std::fs::symlink_metadata(ws) {
        Err(_) => return Some(out),
        Ok(m) if m.file_type().is_symlink() => return None,
        Ok(m) if !m.is_dir() => return Some(out),
        Ok(_) => {}
    }
    let all = files(ws)?;
    if let Some(eng) = read_json(newest(&all, ENGINEER_FILE)?.as_deref())?
        && is_dict(&eng)
    {
        out.engineer = Some(eng);
    }
    let times = read_json(newest(&all, TIMES_FILE)?.as_deref())?;
    // (`times is None` also for a file holding `null`): the step log summed instead
    if times.as_ref().is_none_or(Value::is_null) && newest(&all, LOG_FILE)?.is_some() {
        return None;
    }
    // `[dict(s) for s in times["stages"] if isinstance(s, Mapping)]`
    let stages = times
        .as_ref()
        .filter(|t| is_dict(t))
        .and_then(|t| match t.as_object() {
            Some(m) if m.len() == 1 && m.contains_key("$object") => m["$object"].get("stages"),
            Some(m) => m.get("stages"),
            None => None,
        });
    if let Some(Value::Array(items)) = stages {
        out.stages = Some(Value::Array(
            items.iter().filter(|s| is_dict(s)).cloned().collect(),
        ));
    }
    if let Some(q) = read_json(newest(&all, QUALITY_FILE)?.as_deref())?
        && is_dict(&q)
    {
        out.quality = Some(q);
    }
    Some(out)
}
