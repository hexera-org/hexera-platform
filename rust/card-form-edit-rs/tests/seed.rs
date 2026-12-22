//! The port's table of engineer/mesher_speed.json's quality rows (what `default_mesher` reads) is the file's.

use card_form_edit_rs::port::seed_quality;

#[test]
fn the_seed_table_is_the_files() {
    let file = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../src/meshpipeline/engineer/mesher_speed.json"
    );
    let text = std::fs::read_to_string(file).unwrap_or_default();
    let seed: serde_json::Value = serde_json::from_str(&text).unwrap_or_default();
    let rows = seed["quality"].as_object().cloned().unwrap_or_default();
    let measured = |m: &serde_json::Value| {
        ["elements", "elements_off_limits", "sicn_p1"].map(|k| m[k].as_f64().unwrap_or(f64::NAN))
    };
    let got: Vec<(String, [f64; 3], [f64; 3])> = rows
        .values()
        .map(|r| {
            (
                r["class"].as_str().unwrap_or_default().to_owned(),
                measured(&r["delaunay"]),
                measured(&r["hxt"]),
            )
        })
        .collect();
    let ours: Vec<(String, [f64; 3], [f64; 3])> = seed_quality()
        .iter()
        .map(|(c, d, h)| ((*c).to_owned(), *d, *h))
        .collect();
    assert_eq!(
        got, ours,
        "{file} changed: write its quality rows into SEED_QUALITY again"
    );
}
