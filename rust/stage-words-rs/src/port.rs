//! The Rust port of `src/meshpipeline/contracts/stage_words.py`: the mesher's stages in plain words - each stage key's
//! kind of work and the words the user reads, and the words for a stage the table does not know.

#![forbid(unsafe_code)]

use display_names_rs::port::lower;
use serde_json::{Value, json};

/// `STAGES`: `key=kind=words`, one a `|`, in the table's order.
const STAGES: &str = "uploading=machine=Sending your part to the mesh machine|starting=machine=Getting the mesher ready|background=fill=Laying out the starting cells|features=measure=Finding the sharp edges|castellating=fill=Refining the cells around your part|octree=fill=Sizing the cells around your part|sizing=refine=Setting the element sizes|edges=refine=Meshing the edges|snapping=fill=Fitting the cells to your surfaces|surface=refine=Meshing the surfaces|layers=layer=Building boundary layers|cells=fill=Filling the volume|volume=fill=Filling the volume|optimising=check=Improving the elements|improving=check=Improving cell quality|curving=check=Curving the elements onto the surface|balancing=check=Finishing up|splitting=machine=Splitting the work across processors|joining=check=Joining the pieces back together|machine_fallback=machine=The faster machine was not available, so it meshes on the standard one|machine_fallback_vm=machine=The fastest machine was not available, so it meshes on another fast one|patches=export=Naming the boundaries|checking=check=Checking the cells|returning=export=Sending the finished mesh back|ftetwild=fill=Filling the volume a second way|ftetwild_improving=check=Improving the elements, round by round|ftetwild_sizing=check=Refining the elements to the sizes asked for|ftetwild_faces=export=Naming the faces after your CAD|wall=refine=Meshing the wall|wall_mend=refine=Mending the wall|wrap=refine=Wrapping the part in a clean wall|cubes=fill=Filling the core with cubes|fill_again=fill=Filling again, with the layers eased where they stopped|settling=check=Checking the curved elements|writing=export=Writing the solver files|midsurface=measure=Making the mid-surface|shell_faces=refine=Meshing the faces|shell_first=refine=First mesh done|shell_trying=refine=Trying other ways to mesh the faces|shell_better=check=A better mesh is kept|shell_more=check=Using the time left for more quality passes|shell_quality=check=Improving the elements|shell_local=machine=Meshing on this machine|shell_thick=fill=Finishing the thick regions as solid elements|shell_tidy=check=Tidying the mesh";
/// `UNKNOWN_STAGE`: a stage key the table does not know still narrates, as plain meshing.
const UNKNOWN_STAGE: (&str, &str) = ("fill", "Meshing your part");

/// `STAGES.get(key)`: the stage's (kind, words), the key taken as it is.
pub fn stage(key: &str) -> Option<(&'static str, &'static str)> {
    STAGES
        .split('|')
        .filter_map(|row| row.split_once('='))
        .find(|(k, _)| *k == key)
        .and_then(|(_, rest)| rest.split_once('='))
}

/// Port of `stage_words`: (kind, words) for a mesher stage key, never the mesher's own label.
pub fn stage_words(key: String) -> Result<Value, String> {
    let said =
        lower(key.trim_matches(|c: char| c.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&c)));
    let (kind, words) = stage(&said).unwrap_or(UNKNOWN_STAGE);
    Ok(json!({"$tuple": [kind, words]}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_stage_is_said_in_its_own_words() {
        assert_eq!(
            stage("background"),
            Some(("fill", "Laying out the starting cells"))
        );
        assert_eq!(stage("Background"), None);
        assert_eq!(
            stage_words(" Background ".into()).unwrap(),
            json!({"$tuple": ["fill", "Laying out the starting cells"]})
        );
        assert_eq!(
            stage_words("castellate".into()).unwrap()["$tuple"][1],
            "Meshing your part"
        );
    }
}
