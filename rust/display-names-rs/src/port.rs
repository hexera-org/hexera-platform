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
    let neutral: String = s.chars().map(as15).collect();
    let whole: Vec<char> = neutral.to_lowercase().chars().collect();
    let mut out = String::new();
    let mut at = 0;
    for (c, n) in s.chars().zip(neutral.chars()) {
        let len = n.to_lowercase().count();
        if n != c {
            out.push(c)
        } else {
            out.extend(&whole[at..at + len])
        }
        at += len;
    }
    out
}

/// A character Unicode 15 (CPython 3.12) leaves unassigned.
pub fn unknown_letter(c: char) -> bool {
    get_general_category(c) == G::Unassigned
}

/// A character as Rust's case tables must read it to give Unicode 15's (CPython 3.12's) casing: one Unicode 15 leaves
/// unassigned is neither cased nor case-ignorable (U+0378), U+0295 is a cased small letter there (Lo since Unicode 16:
/// U+0138 stands in, a small letter with no case mapping) and U+1171E a case-ignorable mark (Mc since Unicode 16: U+0300
/// stands in). None of them has a case mapping in Unicode 15.
pub fn as15(c: char) -> char {
    match c {
        '\u{295}' => '\u{138}',
        '\u{1171E}' => '\u{300}',
        _ if unknown_letter(c) => '\u{378}',
        _ => c,
    }
}

/// A case mapping as Unicode 15 (CPython 3.12) has it: a character Unicode 15 leaves unassigned,
/// or a newer mapping onto one, keeps the character as it is.
pub fn known_case(c: char, mapped: String) -> String {
    if as15(c) != c || mapped.chars().any(unknown_letter) {
        c.into()
    } else {
        mapped
    }
}

/// The title case of a first letter where it is not its upper case (Unicode 15, as CPython 3.12).
pub fn title(c: char) -> String {
    const SPECIAL: &str = "ßSs ﬀFf ﬁFi ﬂFl ﬃFfi ﬄFfl ﬅSt ﬆSt ﬓՄն ﬔՄե ﬕՄի ﬖՎն ﬗՄխ \u{587}Եւ ᾲᾺ\u{345} ᾴΆ\u{345} \
                           ᾷ\u{391}\u{342}\u{345} ῂῊ\u{345} ῄΉ\u{345} ῇ\u{397}\u{342}\u{345} ῲῺ\u{345} ῴΏ\u{345} ῷ\u{3a9}\u{342}\u{345} ᾳᾼ ῃῌ ῳῼ";
    let special = SPECIAL
        .split(' ')
        .find(|t| t.starts_with(c))
        .map(|t| t[c.len_utf8()..].to_string());
    let n = c as u32;
    match n {
        0x1C4..=0x1CC => {
            char::from_u32(n - (n - 0x1C4) % 3 + 1).map_or(String::new(), String::from)
        }
        0x1F1..=0x1F3 => "ǲ".into(),
        0x10D0..=0x10FA | 0x10FD..=0x10FF | 0x1FBC | 0x1FCC | 0x1FFC => c.into(),
        0x1F80..=0x1FAF => char::from_u32(n | 8).map_or(String::new(), String::from),
        _ => special.unwrap_or_else(|| known_case(c, c.to_uppercase().collect())),
    }
}

/// `s.capitalize()`: the first character in title case, the rest in lower case (final sigma
/// judged on the whole string).
pub fn capitalize(s: &str) -> String {
    let sub = as15;
    let (lower, mut chars) = (
        s.chars().map(sub).collect::<String>().to_lowercase(),
        s.chars(),
    );
    let Some(first) = chars.next() else {
        return String::new();
    };
    // `σ` and `ς` are both two bytes, so where each character's lower case starts does not
    // depend on the final-sigma context
    let len = |c: char| sub(c).to_lowercase().map(char::len_utf8).sum::<usize>();
    let (mut at, mut out) = (len(first), title(first));
    for c in chars {
        out += &known_case(c, lower[at..at + len(c)].to_string());
        at += len(c);
    }
    out
}

/// `s.title()`: each character after a cased one lowered (final sigma read in the whole string), the others in title
/// case (Unicode 15, as CPython 3.12).
pub fn title_case(s: &str) -> String {
    let sub = as15;
    let (lower, mut at, mut out, mut cased) = (
        s.chars().map(sub).collect::<String>().to_lowercase(),
        0,
        String::new(),
        false,
    );
    for c in s.chars() {
        let n = sub(c).to_lowercase().map(char::len_utf8).sum::<usize>();
        out += &if cased {
            known_case(c, lower[at..at + n].to_owned())
        } else {
            title(c)
        };
        at += n;
        // cased: lower, upper or title case (Lt)
        let k = as15(c);
        cased = k.is_lowercase()
            || k.is_uppercase()
            || "ǅǈǋǲᾼῌῼ".contains(k)
            || (0x1F88..0x1FB0).contains(&u32::from(k)) && u32::from(k) & 8 != 0;
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn title_case_reads_as_python_does() {
        assert_eq!(
            title_case("hELLO wORLD o'neil ΣΊΣΥΦΟΣ ǆx ﬁne"),
            "Hello World O'Neil Σίσυφος ǅx Fine"
        );
        assert_eq!(capitalize("ßtraße"), "Sstraße");
        // Unicode 15's casing where Rust's newer tables differ: U+0295 cased, U+1171E case-ignorable
        assert_eq!(title_case("aʕb xΣʕ"), "Aʕb Xσʕ");
        assert_eq!(
            lower("A\u{1171E}Σ xΣ\u{1171E}a"),
            "a\u{1171E}ς xσ\u{1171E}a"
        );
        assert_eq!(capitalize("ʕΣ"), "ʕς");
    }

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
