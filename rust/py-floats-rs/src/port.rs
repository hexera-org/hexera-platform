//! The Rust port of `src/meshpipeline/contracts/py_floats.py`: CPython 3.12's `sum` of floats (`builtin_sum_impl`'s
//! float path: Neumaier's compensation, added back only when it is finite and not zero) and `sorted` (`list.sort` on
//! fewer than 64 floats: the first run counted, the rest put in by binary insertion, `<` alone). Other ports call
//! `py_sum` and `sorted_short`.

#![forbid(unsafe_code)]

/// CPython 3.12's `sum` of floats from 0.0: Neumaier's compensation, added back only when finite and not zero.
pub fn py_sum(xs: impl IntoIterator<Item = f64>) -> f64 {
    let (mut f, mut c) = (0.0f64, 0.0f64);
    for x in xs {
        let t = f + x;
        c += if f.abs() >= x.abs() {
            (f - t) + x
        } else {
            (x - t) + f
        };
        f = t;
    }
    if c != 0.0 && c.is_finite() { f + c } else { f }
}

/// CPython's `sorted` of fewer than 64 floats (`<` alone, so a NaN lands where CPython leaves it): the first run
/// counted (a strictly falling one reversed), the rest put in by binary insertion.
pub fn sorted_short(mut xs: Vec<f64>) -> Vec<f64> {
    let n = xs.len();
    if n < 2 {
        return xs;
    }
    let falling = xs[1] < xs[0];
    let mut run = 2;
    while run < n && (xs[run] < xs[run - 1]) == falling {
        run += 1;
    }
    if falling {
        xs[..run].reverse();
    }
    for start in run..n {
        let (mut l, mut r) = (0, start);
        while l < r {
            let p = l + ((r - l) >> 1);
            if xs[start] < xs[p] { r = p } else { l = p + 1 }
        }
        xs[l..=start].rotate_right(1);
    }
    xs
}

/// Port of `float_sum`.
pub fn float_sum(xs: Vec<f64>) -> Result<f64, String> {
    Ok(py_sum(xs))
}

/// Port of `middle`: `sorted([a, b, c])[1]`.
pub fn middle(a: f64, b: f64, c: f64) -> Result<f64, String> {
    Ok(sorted_short(vec![a, b, c])[1])
}
