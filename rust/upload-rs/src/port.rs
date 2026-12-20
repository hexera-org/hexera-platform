//! The Rust port of `src/meshpipeline/api/v1/upload.py` (the name helpers). `checked_upload` reads
//! the uploaded bytes with the geometry core and stays with the Python workers.

#![forbid(unsafe_code)]

use serde_json::json;

/// `ACCEPTED_SUFFIXES` (`contracts/intake_formats.py`).
const ACCEPTED_SUFFIXES: [&str; 27] = [
    ".stl", ".step", ".stp", ".iges", ".igs", ".vtp", ".brep", ".brp", ".ecxml", ".xml", ".dxf",
    ".obj", ".ply", ".off", ".3mf", ".glb", ".gltf", ".vtk", ".vtu", ".msh", ".bdf", ".nas",
    ".inp", ".mesh", ".su2", ".dae", ".3dm",
];

/// `PurePosixPath(p).name`: the last component, empty and `.` components dropped.
fn name(p: &str) -> &str {
    p.split('/')
        .rfind(|c| !c.is_empty() && *c != ".")
        .unwrap_or("")
}

/// `PurePosixPath(p).suffix` and `.stem` (Python 3.12): the final `.xxx` when the dot is neither
/// the first nor the last character of the name.
fn split_suffix(p: &str) -> (&str, &str) {
    let n = name(p);
    match n.rfind('.') {
        Some(i) if i > 0 && i < n.len() - 1 => (&n[..i], &n[i..]),
        _ => (n, ""),
    }
}

/// Port of `sanitised_upload_name` (`src/meshpipeline/api/v1/upload.py`).
pub fn sanitised_upload_name(filename: String) -> Result<serde_json::Value, String> {
    let (stem, suffix) = split_suffix(&filename);
    // re.sub(r"[^A-Za-z0-9_\-.]", "_", stem)[:64]
    let safe: String = stem
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || matches!(c, '_' | '-' | '.') {
                c
            } else {
                '_'
            }
        })
        .take(64)
        .collect();
    let cleaned = format!("{safe}{}", suffix.to_lowercase());
    let final_suffix = split_suffix(&cleaned).1.to_lowercase();
    Ok(json!({ "$tuple": [cleaned, final_suffix] }))
}

/// Port of `named_as_read` (`src/meshpipeline/api/v1/upload.py`).
pub fn named_as_read(filename: String, asked: String, found: String) -> Result<String, String> {
    if ACCEPTED_SUFFIXES.contains(&asked.as_str()) || found.is_empty() {
        return Ok(filename);
    }
    Ok(format!("{}{found}", split_suffix(&filename).0))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn s(x: &str) -> (String, String) {
        let v = sanitised_upload_name(x.into()).unwrap();
        (
            v["$tuple"][0].as_str().unwrap().into(),
            v["$tuple"][1].as_str().unwrap().into(),
        )
    }

    #[test]
    fn names_match_python() {
        assert_eq!(
            s("Bracket v2.STEP"),
            ("Bracket_v2.step".into(), ".step".into())
        );
        assert_eq!(s("a/b/../c d.Stp"), ("c_d.stp".into(), ".stp".into()));
        assert_eq!(s("../../etc/passwd"), ("passwd".into(), String::new()));
        assert_eq!(s(".bashrc"), (".bashrc".into(), String::new()));
        assert_eq!(s("x.STÉP"), ("x.stép".into(), ".stép".into()));
        assert_eq!(
            s("ünïcode name.igs"),
            ("_n_code_name.igs".into(), ".igs".into())
        );
        assert_eq!(s("dir/"), ("dir".into(), String::new()));
        assert_eq!(s(".."), ("..".into(), String::new()));
        assert_eq!(
            named_as_read("x.dat".into(), ".dat".into(), ".stl".into()).unwrap(),
            "x.stl"
        );
        assert_eq!(
            named_as_read("x.stl".into(), ".stl".into(), ".step".into()).unwrap(),
            "x.stl"
        );
        assert_eq!(
            named_as_read("".into(), "x".into(), ".stl".into()).unwrap(),
            ".stl"
        );
    }
}
