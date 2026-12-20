//! The Rust port of `src/meshpipeline/contracts/display_names.py` (the lookups).

#![forbid(unsafe_code)]

/// Python `str.isspace` for one character: Rust's `char::is_whitespace` plus U+001C..U+001F.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `MESH_ENGINES`: the engine's short name.
fn mesh_engines(key: &str) -> Option<&'static str> {
    Some(match key {
        "bodyfit" => "hex core",
        "cfmesh" => "even-layer cube mesh",
        "gmsh" => "tetrahedral or shell mesh",
        "netgen" => "tetrahedral mesh with wall layers",
        "snappy" => "snapped cube mesh",
        "snappy_multiregion" => "cube mesh, one per region",
        "snapgrid" => "cube mesh, one per part",
        "vmtk" => "tube mesh",
        _ => return None,
    })
}

/// `MESH_ENGINE_BUILDS`: the engine as what it builds.
fn mesh_engine_builds(key: &str) -> Option<&'static str> {
    Some(match key {
        "bodyfit" => "Hex core (wall layers + cube core)",
        "cfmesh" => "Cube mesh (even layer along the wall)",
        "gmsh" => "Tetrahedral or shell mesh",
        "netgen" => "Tetrahedral mesh with wall layers",
        "snappy" => "Cube mesh (cut and snapped to the wall)",
        "snappy_multiregion" => "Cube mesh, one per region",
        "snapgrid" => "Cube mesh, one per part (thermal model)",
        "vmtk" => "Tube mesh",
        _ => return None,
    })
}

/// `PURPOSES`.
fn purposes(key: &str) -> Option<&'static str> {
    Some(match key {
        "structural" => "Structural / FEA",
        "external_cfd" => "External CFD",
        "internal_cfd" => "Internal CFD",
        "conjugate_heat_transfer" => "Conjugate heat transfer",
        _ => return None,
    })
}

/// `INPUT_KINDS`.
fn input_kinds(key: &str) -> Option<&'static str> {
    Some(match key {
        "solid-body" => "Solid body",
        "fluid-domain" => "Fluid domain",
        "body-surface" => "Body surface",
        "solid-assembly" => "Solid assembly",
        "planar-domain" => "Planar domain",
        _ => return None,
    })
}

/// Port of `engine_builds` (`src/meshpipeline/contracts/display_names.py:58`).
pub fn engine_builds(key: String) -> Result<String, String> {
    let k = key.trim_matches(py_space);
    Ok(mesh_engine_builds(k)
        .or_else(|| mesh_engines(k))
        .unwrap_or(k)
        .to_owned())
}

/// Port of `display_name` (`src/meshpipeline/contracts/display_names.py:103`).
pub fn display_name(vocabulary: String, key: String) -> Result<String, String> {
    let k = key.trim_matches(py_space);
    let table: Option<fn(&str) -> Option<&'static str>> = match vocabulary.as_str() {
        "mesh_engine" => Some(mesh_engines),
        "purpose" => Some(purposes),
        "input_kind" => Some(input_kinds),
        _ => None,
    };
    Ok(table.and_then(|t| t(k)).unwrap_or(k).to_owned())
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
