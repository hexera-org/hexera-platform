//! The Rust port of `src/meshpipeline/artifact_keys.py`.
//!
//! Object-storage keys for a job's inputs, outputs and results (ADR-003: the layout is a fixed
//! compatibility surface, so every key must be byte-identical to the Python original).

#![forbid(unsafe_code)]

const PREFIX: &str = "jobs";

/// Python `s[:n]`: the first `n` code points (not bytes).
fn head(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// Python `s.rsplit("/", 1)[0]`: everything before the last `/`, or all of `s` when it has none.
fn before_last_slash(s: &str) -> &str {
    s.rsplit_once('/').map_or(s, |(dir, _)| dir)
}

/// The `safe` suffix of `repaired_cad_key` / `returned_cad_key`: a leading dot added when missing.
fn dotted(suffix: &str) -> String {
    if suffix.starts_with('.') {
        suffix.to_owned()
    } else {
        format!(".{suffix}")
    }
}

/// Port of `input_key` (`src/meshpipeline/artifact_keys.py:7`).
pub fn input_key(job: String) -> Result<String, String> {
    Ok(format!("{PREFIX}/{job}/input.tar.gz"))
}

/// Port of `output_key` (`src/meshpipeline/artifact_keys.py:11`).
pub fn output_key(job: String) -> Result<String, String> {
    Ok(format!("{PREFIX}/{job}/output.tar.gz"))
}

/// Port of `result_key` (`src/meshpipeline/artifact_keys.py:15`).
pub fn result_key(job: String) -> Result<String, String> {
    Ok(format!("{PREFIX}/{job}/result.json"))
}

/// Port of `mesh_artifact_key` (`src/meshpipeline/artifact_keys.py:19`).
pub fn mesh_artifact_key(job: String) -> Result<String, String> {
    Ok(format!("{PREFIX}/{job}/mesh.msh"))
}

/// Port of `review_seed_key` (`src/meshpipeline/artifact_keys.py:23`).
pub fn review_seed_key(job: String) -> Result<String, String> {
    Ok(format!("{PREFIX}/{job}/review_seed.tar.gz"))
}

/// Port of `engineer_record_key` (`src/meshpipeline/artifact_keys.py:28`).
pub fn engineer_record_key(session: String) -> Result<String, String> {
    Ok(format!("sessions/{session}/engineer/record.tar.gz"))
}

/// Port of `engineer_timings_key` (`src/meshpipeline/artifact_keys.py:34`).
pub fn engineer_timings_key(session: String) -> Result<String, String> {
    Ok(format!("sessions/{session}/engineer/timings.jsonl"))
}

/// Port of `engineer_midrun_key` (`src/meshpipeline/artifact_keys.py:40`).
pub fn engineer_midrun_key(session: String, name: String) -> Result<String, String> {
    Ok(format!("sessions/{session}/engineer/midrun/{name}"))
}

/// Port of `build_trace_key`: what one Opus run really did, build by build.
pub fn build_trace_key(job: String) -> Result<String, String> {
    Ok(format!("{PREFIX}/{job}/build_trace.json"))
}

/// Port of `stage_view_key`: one step's light view of one build of a run, gzipped JSON.
pub fn stage_view_key(job: String, build: String, name: String) -> Result<String, String> {
    Ok(format!("{PREFIX}/{job}/stage_views/{build}/{name}.json.gz"))
}

/// Port of `stage_views_index_key`: which light views a run's builds kept.
pub fn stage_views_index_key(job: String) -> Result<String, String> {
    Ok(format!("{PREFIX}/{job}/stage_views/index.json"))
}

/// Port of `stage_looks_key`: how Opus chose to picture each step of a run (render/stage_looks).
pub fn stage_looks_key(job: String) -> Result<String, String> {
    Ok(format!("{PREFIX}/{job}/stage_views/looks.json"))
}

/// Port of `engineer_chat_key` (`src/meshpipeline/artifact_keys.py:47`).
pub fn engineer_chat_key(session: String, name: String) -> Result<String, String> {
    Ok(format!("sessions/{session}/engineer/{name}"))
}

/// Port of `export_key` (`src/meshpipeline/artifact_keys.py:52`).
pub fn export_key(job: String, file_name: String) -> Result<String, String> {
    Ok(format!("{PREFIX}/{job}/exports/{file_name}"))
}

/// Port of `repair_report_key` (`src/meshpipeline/artifact_keys.py:57`).
///
/// `digest` defaults to `""` in the source; an empty digest means the legacy unkeyed name.
pub fn repair_report_key(job: String, digest: String) -> Result<String, String> {
    if digest.is_empty() {
        Ok(format!("{PREFIX}/{job}/repair_report.json"))
    } else {
        Ok(format!(
            "{PREFIX}/{job}/repair_report-{}.json",
            head(&digest, 16)
        ))
    }
}

/// Port of `signoff_report_key` (`src/meshpipeline/artifact_keys.py:70`).
pub fn signoff_report_key(job: String, digest: String) -> Result<String, String> {
    Ok(format!(
        "{PREFIX}/{job}/signoff-report-{}.html",
        head(&digest, 16)
    ))
}

/// Port of `investigation_trace_key` (`src/meshpipeline/artifact_keys.py:75`).
pub fn investigation_trace_key(job: String, digest: String) -> Result<String, String> {
    Ok(format!(
        "{PREFIX}/{job}/investigation-trace-{}.jsonl",
        head(&digest, 16)
    ))
}

/// Port of `repaired_cad_key` (`src/meshpipeline/artifact_keys.py:80`).
///
/// `suffix` defaults to `".step"` in the source.
pub fn repaired_cad_key(job: String, digest: String, suffix: String) -> Result<String, String> {
    Ok(format!(
        "{PREFIX}/{job}/repaired-{}{}",
        head(&digest, 16),
        dotted(&suffix)
    ))
}

/// Port of `returned_cad_key` (`src/meshpipeline/artifact_keys.py:86`).
///
/// `suffix` defaults to `".step"` in the source.
pub fn returned_cad_key(job: String, digest: String, suffix: String) -> Result<String, String> {
    Ok(format!(
        "{PREFIX}/{job}/returned-{}{}",
        head(&digest, 16),
        dotted(&suffix)
    ))
}

/// Port of `held_cad_key` (`src/meshpipeline/artifact_keys.py:93`).
///
/// `generation` defaults to `0` in the source.
pub fn held_cad_key(job: String, generation: i64) -> Result<String, String> {
    Ok(format!("{PREFIX}/{job}/held-repair-g{generation}.cad"))
}

/// Port of `held_record_key` (`src/meshpipeline/artifact_keys.py:106`).
///
/// `generation` defaults to `0` in the source.
pub fn held_record_key(job: String, generation: i64) -> Result<String, String> {
    Ok(format!("{PREFIX}/{job}/held-repair-g{generation}.json"))
}

/// Port of `mesh_hints_key` (`src/meshpipeline/artifact_keys.py:118`).
pub fn mesh_hints_key(job: String, digest: String) -> Result<String, String> {
    Ok(format!(
        "{PREFIX}/{job}/mesh-hints-{}.json",
        head(&digest, 16)
    ))
}

/// Port of `repair_viewer_key` (`src/meshpipeline/artifact_keys.py:123`).
pub fn repair_viewer_key(job: String, digest: String) -> Result<String, String> {
    Ok(format!(
        "{PREFIX}/{job}/repair-viewer-{}.json",
        head(&digest, 16)
    ))
}

/// Port of `result_key_beside` (`src/meshpipeline/artifact_keys.py:128`).
pub fn result_key_beside(output_object_key: String) -> Result<String, String> {
    Ok(format!(
        "{}/result.json",
        before_last_slash(&output_object_key)
    ))
}

/// Port of `progress_key_beside` (`src/meshpipeline/artifact_keys.py:132`).
pub fn progress_key_beside(output_object_key: String) -> Result<String, String> {
    Ok(format!(
        "{}/progress.json",
        before_last_slash(&output_object_key)
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn digest_is_cut_by_code_points_not_bytes() {
        let digest = "ééééééééééééééééXYZ".to_owned();
        assert_eq!(
            mesh_hints_key("j".into(), digest).unwrap(),
            "jobs/j/mesh-hints-éééééééééééééééé.json"
        );
    }

    #[test]
    fn empty_digest_keeps_the_unkeyed_report_name() {
        assert_eq!(
            repair_report_key("j".into(), String::new()).unwrap(),
            "jobs/j/repair_report.json"
        );
        assert_eq!(
            repair_report_key("j".into(), "0123456789abcdefFF".into()).unwrap(),
            "jobs/j/repair_report-0123456789abcdef.json"
        );
    }

    #[test]
    fn suffix_gets_a_dot_only_when_missing() {
        assert_eq!(
            repaired_cad_key("j".into(), "d".into(), "stp".into()).unwrap(),
            "jobs/j/repaired-d.stp"
        );
        assert_eq!(
            returned_cad_key("j".into(), "d".into(), ".step".into()).unwrap(),
            "jobs/j/returned-d.step"
        );
        assert_eq!(
            returned_cad_key("j".into(), "d".into(), String::new()).unwrap(),
            "jobs/j/returned-d."
        );
    }

    #[test]
    fn beside_keys_without_a_slash_keep_the_whole_key() {
        assert_eq!(result_key_beside("abc".into()).unwrap(), "abc/result.json");
        assert_eq!(
            progress_key_beside("a/b/out.tar.gz".into()).unwrap(),
            "a/b/progress.json"
        );
        assert_eq!(result_key_beside("a/".into()).unwrap(), "a/result.json");
    }
}
