//! The port's own cases, beside the recorded ones.

use measured_choice_rs::port::{facts_from_check, source_format_of_names};
use serde_json::json;

#[test]
fn the_checks_count_says_not_closed() {
    let open = json!({ "read_as": "mesh", "edge_health": { "open": "3" } });
    assert_eq!(
        facts_from_check(Some(open)).unwrap(),
        json!({ "closed": false })
    );
    let clean = json!({ "read_as": "cad", "edge_health": { "open": 3 }, "loose_faces": [1] });
    assert_eq!(facts_from_check(Some(clean)).unwrap(), json!({}));
    let huge = json!({ "loose_faces": { "loose": { "$num": "Infinity" } } });
    assert!(facts_from_check(Some(huge)).is_err());
}

#[test]
fn a_name_gives_its_format() {
    assert_eq!(
        source_format_of_names(json!(["", "parts/Bracket.STEP", "x.stl"])).unwrap(),
        "step"
    );
    assert_eq!(
        source_format_of_names(json!([".bashrc", "a/.stl"])).unwrap(),
        ""
    );
    assert_eq!(
        source_format_of_names(json!([{ "$path": "./.stl" }])).unwrap(),
        "stl"
    );
    assert!(source_format_of_names(json!(null)).is_err());
}
