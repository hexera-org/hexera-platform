//! The Rust port of `src/meshpipeline/contracts/display_names.py` (the lookups).

#![forbid(unsafe_code)]

use unicode_general_category::{GeneralCategory as G, get_general_category};

/// Python `str.isspace` for one character: Rust's `char::is_whitespace` plus U+001C..U+001F.
pub fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `MESH_ENGINES`: each engine's short name, in the module's order.
pub const MESH_ENGINES: &[(&str, &str)] = &[
    ("bodyfit", "hex core"),
    ("cfmesh", "even-layer cube mesh"),
    ("gmsh", "tetrahedral or shell mesh"),
    ("netgen", "tetrahedral mesh with wall layers"),
    ("snappy", "snapped cube mesh"),
    ("snappy_multiregion", "cube mesh, one per region"),
    ("snapgrid", "cube mesh, one per part"),
    ("vmtk", "tube mesh"),
];

/// `MESH_ENGINE_BUILDS`: the engine as what it builds.
pub const MESH_ENGINE_BUILDS: &[(&str, &str)] = &[
    ("bodyfit", "Hex core (wall layers + cube core)"),
    ("cfmesh", "Cube mesh (even layer along the wall)"),
    ("gmsh", "Tetrahedral or shell mesh"),
    ("netgen", "Tetrahedral mesh with wall layers"),
    ("snappy", "Cube mesh (cut and snapped to the wall)"),
    ("snappy_multiregion", "Cube mesh, one per region"),
    ("snapgrid", "Cube mesh, one per part (thermal model)"),
    ("vmtk", "Tube mesh"),
];

/// `PURPOSES`.
pub const PURPOSES: &[(&str, &str)] = &[
    ("structural", "Structural / FEA"),
    ("external_cfd", "External CFD"),
    ("internal_cfd", "Internal CFD"),
    ("conjugate_heat_transfer", "Conjugate heat transfer"),
];

/// `INPUT_KINDS`.
pub const INPUT_KINDS: &[(&str, &str)] = &[
    ("solid-body", "Solid body"),
    ("fluid-domain", "Fluid domain"),
    ("body-surface", "Body surface"),
    ("solid-assembly", "Solid assembly"),
    ("planar-domain", "Planar domain"),
];

/// `VOCABULARIES`: each vocabulary's table, in the module's order.
pub const VOCABULARIES: &[(&str, &[(&str, &str)])] = &[
    ("mesh_engine", MESH_ENGINES),
    ("purpose", PURPOSES),
    ("input_kind", INPUT_KINDS),
];

/// `NAMED_ENGINES`: engines whose name is a name ("hex core"), said without an article.
pub const NAMED_ENGINES: &[&str] = &["bodyfit"];

/// `TOOL_NAMES`: the tool names no user-facing engine word may carry, in the module's order.
pub const TOOL_NAMES: &[&str] = &[
    "snappyHexMesh",
    "snappy",
    "cfMesh",
    "cartesianMesh",
    "Gmsh",
    "Netgen",
    "VMTK",
    "fTetWild",
    "TetGen",
    "MMG",
    "splitMeshRegions",
    "Snap-grid",
];

/// `MESH_ENGINE_ALIASES`: an engine's older and tool names, still read when typed.
pub const MESH_ENGINE_ALIASES: &[(&str, &[&str])] = &[
    (
        "bodyfit",
        &[
            "hexcore",
            "hex-core",
            "CAD-fitted",
            "cad fitted",
            "cadfitted",
            "body-fitted",
            "body fitted",
        ],
    ),
    (
        "cfmesh",
        &["cfMesh", "cartesianMesh", "even layer cube mesh"],
    ),
    ("gmsh", &["Gmsh"]),
    ("netgen", &["Netgen"]),
    ("snappy", &["snappyHexMesh", "snappy hex mesh", "cube mesh"]),
    ("snappy_multiregion", &["snappyHexMesh multi-region"]),
    (
        "snapgrid",
        &[
            "Snap-grid multi-region (ECXML)",
            "snap-grid",
            "snapgrid multi-region",
        ],
    ),
    ("vmtk", &["VMTK"]),
];

/// A table's value for `key`.
pub fn lookup<'a>(table: &[(&str, &'a str)], key: &str) -> Option<&'a str> {
    table.iter().find(|(k, _)| *k == key).map(|(_, v)| *v)
}

/// Port of `engine_builds` (`src/meshpipeline/contracts/display_names.py:58`).
pub fn engine_builds(key: String) -> Result<String, String> {
    let k = key.trim_matches(py_space);
    Ok(lookup(MESH_ENGINE_BUILDS, k)
        .or_else(|| lookup(MESH_ENGINES, k))
        .unwrap_or(k)
        .to_owned())
}

/// Port of `display_name` (`src/meshpipeline/contracts/display_names.py:103`).
pub fn display_name(vocabulary: String, key: String) -> Result<String, String> {
    let k = key.trim_matches(py_space);
    let table = VOCABULARIES
        .iter()
        .find(|(v, _)| *v == vocabulary)
        .map(|(_, t)| *t);
    Ok(table.and_then(|t| lookup(t, k)).unwrap_or(k).to_owned())
}

/// `str.lower()`: sigma's final form decided in context (Rust's rule, the same one), with a character Unicode 15.0
/// has not assigned kept as it is and, like NUL, neither cased nor case-ignorable there.
/// Shared by the ports as CPython 3.12's own `str.lower`.
pub fn lower(s: &str) -> String {
    let unassigned = |c: char| get_general_category(c) == G::Unassigned;
    let neutral: String = s
        .chars()
        .map(|c| if unassigned(c) { '\0' } else { c })
        .collect();
    let whole: Vec<char> = neutral.to_lowercase().chars().collect();
    let mut out = String::new();
    let mut at = 0;
    for (c, n) in s.chars().zip(neutral.chars()) {
        let len = n.to_lowercase().count();
        if unassigned(c) {
            out.push(c)
        } else {
            out.extend(&whole[at..at + len])
        }
        at += len;
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn builds_then_short_name_then_the_key() {
        assert_eq!(
            engine_builds(" snappy ".into()).unwrap(),
            "Cube mesh (cut and snapped to the wall)"
        );
        assert_eq!(engine_builds("mystery".into()).unwrap(), "mystery");
    }

    #[test]
    fn display_name_falls_back_to_the_trimmed_key() {
        assert_eq!(
            display_name("purpose".into(), "structural".into()).unwrap(),
            "Structural / FEA"
        );
        assert_eq!(display_name("nope".into(), " x ".into()).unwrap(), "x");
        assert_eq!(
            display_name("mesh_engine".into(), "vmtk".into()).unwrap(),
            "tube mesh"
        );
    }
}
