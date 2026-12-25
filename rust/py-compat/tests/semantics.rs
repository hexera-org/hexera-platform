//! py-compat's own cases (kept out of `src/` so they do not count toward the size of the ports that use it).

use py_compat::*;
use serde_json::json;

/// CPython 3.12's `repr(2.0 ** k)` where the nearest spelling of the shortest length does not
/// read back (the gap below a power of two is half the gap above), and two ties to even.
const POWERS_OF_TWO: [(i32, &str); 46] = [
    (-1017, "7.120236347223045e-307"),
    (-1007, "7.291122019556398e-304"),
    (-957, "8.209073602596753e-289"),
    (-921, "5.641232424577593e-278"),
    (-808, "5.858190679279809e-244"),
    (-791, "7.678447687145631e-239"),
    (-788, "6.142758149716505e-238"),
    (-778, "6.290184345309701e-235"),
    (-705, "5.940911144672375e-213"),
    (-695, "6.083493012144512e-210"),
    (-662, "5.225680706521042e-200"),
    (-652, "5.351097043477547e-197"),
    (-549, "5.426657103235053e-166"),
    (-509, "5.966672584960166e-154"),
    (-496, "4.887898181599368e-150"),
    (-489, "6.256509672447191e-148"),
    (-383, "5.075883674631299e-116"),
    (-366, "6.653062250012736e-111"),
    (-296, "7.854549544476363e-90"),
    (-140, "7.174648137343064e-43"),
    (-97, "6.310887241768095e-30"),
    (-77, "6.617444900424222e-24"),
    (-44, "5.684341886080802e-14"),
    (-24, "5.960464477539063e-08"),
    (89, "6.189700196426902e+26"),
    (122, "5.316911983139664e+36"),
    (132, "5.444517870735016e+39"),
    (172, "5.986310706507379e+51"),
    (182, "6.129982163463556e+54"),
    (275, "6.070840288205404e+82"),
    (305, "6.518515124270356e+91"),
    (345, "7.167183174968974e+103"),
    (378, "6.156563468186638e+113"),
    (398, "6.455624695217272e+119"),
    (405, "8.263199609878108e+121"),
    (481, "6.243497100631985e+144"),
    (534, "5.623642243178996e+160"),
    (544, "5.758609657015292e+163"),
    (554, "5.896816288783659e+166"),
    (574, "6.183260036827614e+172"),
    (594, "6.483618076376552e+178"),
    (710, "5.386379163185535e+213"),
    (803, "5.334411546303884e+241"),
    (863, "6.150157786156811e+259"),
    (896, "5.282945311356653e+269"),
    (976, "6.386688990511104e+293"),
];

#[test]
fn float_repr_of_powers_of_two_and_ties() {
    for (k, want) in POWERS_OF_TWO {
        let x = f64::from_bits(u64::try_from(k + 1023).unwrap() << 52);
        assert_eq!(repr_float(x), want, "2**{k}");
        assert_eq!(repr_float(-x), format!("-{want}"), "-2**{k}");
    }
    // a tie between two shortest spellings goes to the even one, as Python's does
    assert_eq!(repr_float(2f64.powi(-25)), "2.9802322387695312e-08");
    assert_eq!(repr_float(2f64.powi(49) + 0.25), "562949953421312.2");
    assert_eq!(shortest_e(2f64.powi(-25)), "2.9802322387695312e-8");
    assert_eq!(shortest_e(-2f64.powi(89)), "-6.189700196426902e26");
}

#[test]
fn float_repr_matches_python() {
    let cases = [
        (1e16, "1e+16"),
        (1e15, "1000000000000000.0"),
        (123456789012345678.0, "1.2345678901234568e+17"),
        (1.5e-7, "1.5e-07"),
        (0.0001, "0.0001"),
        (0.00001, "1e-05"),
        (1.0 / 3.0, "0.3333333333333333"),
        (5e-324, "5e-324"),
        (-1.0, "-1.0"),
        (100.0, "100.0"),
        (-0.0, "-0.0"),
    ];
    for (x, want) in cases {
        assert_eq!(repr_float(x), want, "{x}");
    }
}

#[test]
fn repr_matches_python() {
    let v = json!([1, "a", null, true, 1.5, {"k": "v"}, "it's", "q\"q", "b'\"", "\n\u{0}é😀\u{200b}\u{a0}"]);
    assert_eq!(
        repr(&v),
        r#"[1, 'a', None, True, 1.5, {'k': 'v'}, "it's", 'q"q', 'b\'"', '\n\x00é😀\u200b\xa0']"#
    );
    assert_eq!(repr(&json!({"$tuple": [1]})), "(1,)");
    assert_eq!(repr(&json!({"$set": []})), "set()");
    assert_eq!(
        repr(&json!({"$bytes": [97, 39, 34, 10, 0, 128]})),
        r#"b'a\'"\n\x00\x80'"#
    );
}

#[test]
fn truthiness() {
    for v in [
        json!(null),
        json!(0),
        json!(0.0),
        json!(""),
        json!([]),
        json!({}),
        json!({"$num": "-0"}),
        json!({"$tuple": []}),
    ] {
        assert!(!truthy(&v), "{v}");
    }
    for v in [
        json!(1),
        json!("x"),
        json!([0]),
        json!({"$num": "NaN"}),
        json!({"$int": "99999999999999999999"}),
    ] {
        assert!(truthy(&v), "{v}");
    }
}

#[test]
fn iteration() {
    assert_eq!(
        iterate(&json!({"a": 1, "b": 2})).unwrap(),
        vec![json!("a"), json!("b")]
    );
    assert_eq!(iterate(&json!("xy")).unwrap(), vec![json!("x"), json!("y")]);
    assert_eq!(
        iterate(&json!(true)).unwrap_err(),
        "TypeError: 'bool' object is not iterable"
    );
}

#[test]
fn whitespace_and_floats() {
    assert_eq!(collapse_ws(" a\u{1c}b \u{3000}c\n"), "a b c");
    assert_eq!(parse_float(" 1_000 "), Some(1000.0));
    assert_eq!(parse_float("1__0"), None);
}
