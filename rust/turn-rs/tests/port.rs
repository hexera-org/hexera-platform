//! The shared helpers' own cases, beside the recorded ones (kept out of `src/` so they do not count as port lines).

use serde_json::{Value, json};
use turn_rs::port::*;

#[test]
fn shared_helpers_read_as_python_does() {
    let carried = carry::unlone(json!({"$utf16": [0x63, 0xd83d]})).unwrap();
    assert_eq!(
        carry::relone(carried),
        json!({"$codepoints": [0x63, 0xd83d]})
    );
    assert_eq!(
        carry::reprs_back("'c\\U0010f83d' \\\\U0010f83d"),
        "'c\\ud83d' \\\\U0010f83d"
    );
    assert!(carry::unlone(json!("\u{10f800}")).is_err());
    let mixed = "TypeError: '<' not supported between instances of 'str' and 'int'";
    let cases = [
        (
            json!({"$dict": [[2, "b"], [1.5, {"z": [1, 2.0], "a": "é\n\u{8}"}]]}),
            false,
            r#"{"1.5": {"a": "\u00e9\n\b", "z": [1, 2.0]}, "2": "b"}"#,
        ),
        (json!({"$dict": [[1, "a"], ["b", 2]]}), true, mixed),
        (
            json!({"$set": []}),
            false,
            "TypeError: Object of type set is not JSON serializable",
        ),
        (
            json!([{"$bytes": [104, 39]}, {"$set": []}, null]),
            true,
            r#"["b\"h'\"", "set()", null]"#,
        ),
    ];
    for (v, default, said) in cases {
        assert_eq!(dumps_sorted(&v, default).unwrap_or_else(|e| e), said);
    }
}

#[test]
fn a_carried_surrogate_reads_as_python_writes_it() {
    let half = carry::unlone(json!({"$utf16": [0xd83d]})).unwrap();
    let back = json!({"$codepoints": [0xd83d]});
    assert_eq!(carry::relone(json!(py_str(&half).unwrap())), back);
    let it = json!([half, "\\U0010f83d", {"$dict": [[format!("k{}", half.as_str().unwrap()), {"$tuple": [half]}]]},
        format!("it's{}", half.as_str().unwrap())]);
    assert_eq!(
        py_str(&it).unwrap(),
        r#"['\ud83d', '\\U0010f83d', {'k\ud83d': ('\ud83d',)}, "it's\ud83d"]"#
    );
    assert_eq!(text_at(&json!({"a": [half]}), "a").unwrap(), r"['\ud83d']");
    assert_eq!(
        py_int(&json!(format!("7{}", half.as_str().unwrap()))).unwrap_err(),
        r"ValueError: invalid literal for int() with base 10: '7\ud83d'"
    );
    for held in [
        json!({"$codepoints": [0x10f83d, 0xd83d]}),
        json!({"$utf16": [0xdbfe, 0xdc3d, 0xd83d]}),
    ] {
        assert!(
            carry::unlone(held)
                .unwrap_err()
                .contains("U+10F800..U+10FFFF")
        );
    }
}

#[test]
fn a_turn_reads_its_messages() {
    let nudged = apply_budget_nudge(json!([]), json!([])).unwrap();
    let nudge = nudged["$tuple"][1][0]["content"].clone();
    let msgs = json!([
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": nudge, "_synthetic": true},
        "not a message",
        {"role": "user", "content": 0},
    ]);
    assert_eq!(latest_user_text(msgs.clone()).unwrap(), "0");
    assert_eq!(
        user_texts(msgs.clone()).unwrap(),
        json!({"$tuple": ["hi", "0"]})
    );
    assert_eq!(
        assess_budget_data(msgs, false).unwrap()["turn_number"],
        json!(2)
    );
    assert!(defers_to_default(json!("I do not know, use a sensible default")).unwrap());
    assert!(!defers_to_default(json!("what is a default? up to you")).unwrap());
}

#[test]
fn numbers_are_equal_by_value_and_dicts_in_any_order() {
    let big = json!({ "$int": "100000000000000000000" });
    assert!(
        equal(&json!(1), &json!(1.0))
            && equal(&json!(true), &json!(1))
            && equal(&json!(-0.0), &json!(0))
    );
    assert!(equal(&big, &json!(1e20)) && !equal(&big, &json!(1e21)));
    assert!(equal(
        &json!({ "a": 1, "b": [2] }),
        &json!({ "b": [2.0], "a": true })
    ));
    assert!(
        !equal(&json!({ "$num": "NaN" }), &json!({ "$num": "NaN" }))
            && !equal(&json!("1"), &json!(1))
    );
    assert!(!equal(
        &json!(9007199254740993_i64),
        &json!(9007199254740992.0)
    ));
}

#[test]
fn ints_are_read_as_python_reads_them() {
    let read = |v: Value| py_int(&v).map(|n| n.to_string());
    assert_eq!(read(json!(" 1_0 ")).as_deref(), Ok("10"));
    assert_eq!(read(json!({ "$bytes": [32, 45, 51] })).as_deref(), Ok("-3"));
    assert_eq!(read(json!(-2.9)).as_deref(), Ok("-2"));
    let why = "ValueError: invalid literal for int() with base 10: ";
    assert_eq!(read(json!("1__0")), Err(format!("{why}'1__0'")));
    assert_eq!(
        read(json!({ "$bytes": [200, 39] })),
        Err(format!("{why}b\"\\xc8'\""))
    );
    assert_eq!(
        read(json!("x".repeat(300))).unwrap_err().len(),
        why.len() + 200
    );
}

#[test]
fn keys_sort_as_cpython_sorts_them() {
    let nan = json!({ "$num": "NaN" });
    let order = |keys: Vec<Value>| {
        let mut xs: Vec<(Value, Value)> = keys
            .into_iter()
            .enumerate()
            .map(|(i, k)| (k, json!(i)))
            .collect();
        sort_keys(&mut xs).map(|()| {
            xs.iter()
                .map(|p| p.1.as_u64().unwrap_or(0))
                .collect::<Vec<_>>()
        })
    };
    assert_eq!(
        order(vec![json!(10.0), json!(1.0), nan.clone()]),
        Ok(vec![1, 0, 2])
    );
    let mut mixed: Vec<Value> = (0..100).map(|i| json!(f64::from(i % 13))).collect();
    mixed[70] = json!("s");
    assert_eq!(
        order(mixed),
        Err("TypeError: '<' not supported between instances of 'str' and 'float'".to_owned())
    );
}

#[test]
fn a_users_dict_that_reads_like_a_marker_stays_a_dict() {
    let wrapped = json!({"goal": {"$object": {"$codepoints": [104, 105]}}, "why": {"$object": {"$utf16": [55357]}}});
    let carried = carry::unlone(wrapped.clone()).unwrap();
    assert_eq!(carried, wrapped);
    assert_eq!(carry::relone(carried.clone()), wrapped);
    assert_eq!(py_str(&carried["why"]).unwrap(), "{'$utf16': [55357]}");
    // nothing carried in this call: a plane-16 character is itself, as Python writes it
    assert_eq!(py_str(&json!(["\u{10fffd}"])).unwrap(), r"['\U0010fffd']");
    let half = carry::unlone(json!({"$utf16": [0xd83d]})).unwrap();
    assert_eq!(py_str(&json!([half])).unwrap(), r"['\ud83d']");
    assert_eq!(carry::answer(Ok(json!(1))), Ok(json!(1)));
    assert_eq!(py_str(&json!(["\u{10fffd}"])).unwrap(), r"['\U0010fffd']");
}

#[test]
fn nothing_carried_outlives_its_call() {
    // a carrying export whose way out is `relone`, not `answer`
    let carrying_export = |v: Value| {
        let _call = carry::call();
        let held = carry::unlone(v).unwrap();
        let shown = py_str(&json!([held.clone()])).unwrap();
        (carry::relone(held), shown)
    };
    let (back, shown) = carrying_export(json!({"$utf16": [0xd83d]}));
    assert_eq!(back, json!({"$codepoints": [0xd83d]}));
    assert_eq!(shown, r"['\ud83d']");
    // the next conversion on this thread carries nothing: a plane-16 character is itself
    assert_eq!(py_str(&json!(["\u{10f83d}"])).unwrap(), r"['\U0010f83d']");
    assert_eq!(
        str_or_empty(&json!({"k": "\u{10f83d}"})).unwrap(),
        r"{'k': '\U0010f83d'}"
    );
    // a call made inside another starts with nothing carried and leaves the outer call's carry as it was
    let half = carry::unlone(json!({"$utf16": [0xd83d]})).unwrap();
    {
        let _inner = carry::call();
        assert_eq!(py_str(&json!(["\u{10f83d}"])).unwrap(), r"['\U0010f83d']");
    }
    assert_eq!(py_str(&json!([half])).unwrap(), r"['\ud83d']");
    assert_eq!(carry::answer(Ok(json!(1))), Ok(json!(1)));
    assert_eq!(py_str(&json!(["\u{10f83d}"])).unwrap(), r"['\U0010f83d']");
}
