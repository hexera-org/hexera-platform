//! The card form's pieces as Python reads them: json.dumps keys, row ids, ranges, places, said values and lengths,
//! the numbers a text says, and what each mesher carries out.

use card_form_edit_rs::port::{
    Fail, ceiling_cells, in_range, lead_label, length, place_words, places, said_numbers,
    said_value, settable, setting_id, where_key,
};
use serde_json::{Value, json};
use turn_rs::port::carry::unlone;
use turn_rs::port::dumps_sorted;

#[test]
fn where_keys_are_json_dumps_sorted() {
    let d = |v: Value, lenient: bool| {
        if lenient {
            where_key(&v)
        } else {
            dumps_sorted(&v, false)
        }
    };
    let want = r#"{"a": [1.5, true, null], "b": 1}"#;
    assert_eq!(
        d(json!({"b": 1, "a": [1.5, true, null]}), true).unwrap(),
        want
    );
    assert_eq!(d(json!("é"), false).unwrap(), "\"\\u00e9\"");
    assert!(
        d(json!({"$set": [1]}), false)
            .unwrap_err()
            .contains("not JSON serializable")
    );
    assert_eq!(d(json!({"$set": [1, 2]}), true).unwrap(), "\"{1, 2}\"");
}

#[test]
fn a_row_id_names_its_places() {
    let id = |w: Value| setting_id("size.local".into(), Some(w)).unwrap();
    assert_eq!(id(json!(["F1", 2])), json!("size.local@F1,2"));
    let points: Vec<u32> = "size.local@"
        .chars()
        .map(u32::from)
        .chain([0xD800])
        .collect();
    assert_eq!(
        id(json!([{"$utf16": [0xD800]}])),
        json!({"$codepoints": points})
    );
    let lone = unlone(json!({"$utf16": [0xD800]})).unwrap();
    assert_eq!(dumps_sorted(&lone, false).unwrap(), "\"\\ud800\"");
}

#[test]
fn a_value_out_of_range_is_said() {
    let said = |rng: Value, v: Value| match in_range(&rng, &v, "The size") {
        Err(Fail::Edit(why)) => why,
        _ => String::new(),
    };
    assert_eq!(
        said(json!({"gt": 0}), json!(-1)),
        "The size must be above 0."
    );
    let whole = in_range(&json!({"min": 1, "whole": true}), &json!("3"), "x");
    assert!(matches!(whole, Ok(v) if v == json!(3)));
}

#[test]
fn places_take_a_trailing_newline_as_python_does() {
    assert!(places(&json!(["F1\n", "P22"])).is_ok());
    assert!(places(&json!(["F1\n\n"])).is_err());
    assert!(places(&json!(["X1"])).is_err());
    // a carried lone surrogate is given back, and nothing carried outlives the call
    let words = place_words(json!([{"$utf16": [0xD800]}, "F1"]), None);
    assert!(words.is_ok() && !turn_rs::port::carry::carrying());
}

#[test]
fn said_values_read_as_the_card_says_them() {
    assert_eq!(said_value(&json!(25000), "").unwrap(), "25,000");
    assert_eq!(said_value(&json!(0.5), "mm").unwrap(), "0.5 mm");
    assert_eq!(said_value(&json!(true), "mm").unwrap(), "on");
    assert_eq!(lead_label("wall_s"), ("Wall".into(), "s".into()));
    assert_eq!(length(12345.6).unwrap(), "12,350 mm");
    assert_eq!(length(2.5e15).unwrap(), "2,500,000,000,000,000.0 mm");
}

#[test]
fn numbers_are_read_as_engineer_numbers_reads_them() {
    let said = |t: &str| said_numbers(t).unwrap();
    assert_eq!(said("16,960 cells and 2.5 mm"), vec![16960.0, 2.5]);
    assert_eq!(said("F12 at 0.1 million, 83.8 k"), vec![100000.0, 83800.0]);
    assert_eq!(said("b3 1.2.3 x"), Vec::<f64>::new());
    assert!(said_numbers(&format!("1{}", "0".repeat(309))).is_err());
}

#[test]
fn a_mesher_keeps_what_it_carries_out() {
    let bodyfit = settable("bodyfit", "external").unwrap();
    assert!(bodyfit.takes_place("auto_refinement", "faces"));
    assert!(
        !settable("snappy", "external")
            .unwrap()
            .takes_place("size", "faces")
    );
    assert_eq!(settable("vmtk", "internal").unwrap().stack, "layers.total");
    assert!(settable("shell", "").is_none());
    assert_eq!(ceiling_cells(), 345_960_000.0);
}
