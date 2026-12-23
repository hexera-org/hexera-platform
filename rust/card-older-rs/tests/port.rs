//! What the port must keep, through its exports: a card of a kind gone, a bad state, an older row's unit, the far
//! field's two distances, an aim judged as pydantic judges it, and commands kept only while they still read.

use card_older_rs::port::{card, form};
use serde_json::{Value, json};

fn plan(goal: Value, rows: Value) -> Value {
    let mut settings = vec![json!({"key": "mesher", "value": "bodyfit"})];
    settings.extend(rows.as_array().cloned().unwrap_or_default());
    json!({"goal": goal, "settings": settings})
}

fn far() -> Value {
    json!({"analysis": "cfd", "flow": "external", "text": "Round the car."})
}

fn row<'a>(form: &'a Value, key: &str) -> Option<&'a Value> {
    form["settings"]
        .as_array()?
        .iter()
        .find(|r| r["key"] == key)
}

#[test]
fn a_card_of_a_kind_gone_is_none_and_a_bad_state_withdrawn() {
    assert_eq!(card(json!({"kind": "poster"})), Ok(None));
    let got = card(json!({"kind": "version", "state": "lost", "revision": "7.9"})).unwrap();
    let got = got.unwrap();
    assert_eq!(got["state"], json!("withdrawn"));
    assert_eq!(
        (&got["revision"], &got["at"], &got["title"]),
        (&json!(7), &json!(0.0), &json!("Version"))
    );
    assert!(
        card(json!({"kind": ["plan"]}))
            .unwrap_err()
            .starts_with("TypeError")
    );
}

#[test]
fn a_plan_that_cannot_be_read_is_unread() {
    let got = card(json!({"kind": "plan", "form": {"settings": "none"}}))
        .unwrap()
        .unwrap();
    assert_eq!((&got["form"], &got["unread"]), (&Value::Null, &json!(true)));
    let got = card(json!({"kind": "study", "form": {"settings": "none"}}))
        .unwrap()
        .unwrap();
    assert!(got["form"].is_object() && got.get("unread").is_none());
}

#[test]
fn a_length_in_metres_is_millimetres_today_and_a_furlong_is_said() {
    let rows = json!([{"key": "domain.upstream", "value": 1.5, "unit": "m"},
                      {"key": "size.base", "value": 2, "unit": "furlongs"}]);
    let got = form(plan(far(), rows), json!("plan")).unwrap().unwrap();
    let up = row(&got, "domain.upstream").unwrap();
    assert_eq!((&up["value"], &up["unit"]), (&json!(1500), &json!("mm")));
    assert!(row(&got, "size.base").is_none());
    assert_eq!(got["earlier"], json!(["Size base 2 furlongs"]));
}

#[test]
fn the_far_field_s_two_distances_are_one() {
    let rows = json!([{"key": "domain.top", "value": 600}, {"key": "domain.bottom", "value": 900}]);
    let got = form(plan(far(), rows), json!("plan")).unwrap().unwrap();
    assert_eq!(row(&got, "domain.top").unwrap()["value"], json!(600));
    assert_eq!(got["earlier"], json!(["Domain bottom 900"]));
}

#[test]
fn an_aim_is_kept_only_as_pydantic_reads_it() {
    let aim = |tolerance: Value| {
        let was =
            json!({"goal": {"aim": {"field": "cells", "better": "low", "tolerance": tolerance}}});
        form(was, json!("study")).unwrap().unwrap()["goal"]
            .get("aim")
            .is_some()
    };
    assert!(aim(json!(true)) && aim(json!("1_0.5")) && aim(json!(" 1_0")) && aim(json!("-INF")));
    assert!(
        !aim(json!(" 1_0.5 ")) && !aim(json!("1__0")) && !aim(json!("0x10")) && !aim(json!([1]))
    );
}

#[test]
fn a_command_is_kept_while_it_still_reads() {
    let fea = json!({"analysis": "fea", "text": "A bracket."});
    let commands = json!([{"op": "graded_size", "from": ["F1"], "near_mm": 0.5},
                          {"op": "graded_size", "from": [1, 2], "near_mm": 0.5},
                          {"op": "graded_size", "from": ["F2"], "near_mm": [0.5]}, {"size_mm": 3}]);
    let was = json!({"goal": fea, "settings": [{"key": "mesher", "value": "gmsh"}], "commands": commands});
    let got = form(was, json!("plan")).unwrap().unwrap();
    assert_eq!(got["commands"], json!([commands[0]]));
}
