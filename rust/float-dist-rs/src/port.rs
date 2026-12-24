//! The Rust port of `src/meshpipeline/contracts/float_dist.py`: `math.dist` as CPython 3.12 computes it
//! (`math_dist_impl` and `vector_norm`: the differences scaled by a power of two, squared and summed in double length,
//! the root corrected once). The product's low part is `fma`'s, as CPython's `dl_mul` takes it where `fma` is reliable.

#![forbid(unsafe_code)]

/// The double-length product `x * y`: the rounded product and its exact error.
fn dl_mul(x: f64, y: f64) -> (f64, f64) {
    let z = x * y;
    (z, x.mul_add(y, -z))
}

/// The double-length sum of `a` and a `b` no larger in magnitude.
fn dl_fast_sum(a: f64, b: f64) -> (f64, f64) {
    let x = a + b;
    (x, b - (x - a))
}

/// `frexp(x)`'s exponent for a finite positive `x` (a subnormal's too).
fn frexp_exp(x: f64) -> i32 {
    let biased = ((x.to_bits() >> 52) & 0x7ff) as i32;
    if biased == 0 {
        return -1022 - ((x.to_bits() << 12).leading_zeros() as i32);
    }
    biased - 1022
}

/// `ldexp(1.0, e)` for `e` in -1024..=1023.
fn ldexp1(e: i32) -> f64 {
    if e >= -1022 {
        f64::from_bits(((e + 1023) as u64) << 52)
    } else {
        f64::from_bits(1u64 << (52 + e + 1022))
    }
}

/// CPython 3.12's `vector_norm`: the length of `vec`, `max` its largest absolute value.
pub fn vector_norm(vec: &mut [f64], max: f64, found_nan: bool) -> f64 {
    if max.is_infinite() {
        return max;
    }
    if found_nan {
        return f64::NAN;
    }
    if max == 0.0 || vec.len() <= 1 {
        return max;
    }
    let max_e = frexp_exp(max);
    if max_e < -1023 {
        vec.iter_mut().for_each(|x| *x /= f64::MIN_POSITIVE);
        return f64::MIN_POSITIVE * vector_norm(vec, max / f64::MIN_POSITIVE, found_nan);
    }
    let scale = ldexp1(-max_e);
    let (mut csum, mut frac1, mut frac2) = (1.0, 0.0, 0.0);
    for &x in vec.iter() {
        let pr = dl_mul(x * scale, x * scale);
        let sm = dl_fast_sum(csum, pr.0);
        (csum, frac1, frac2) = (sm.0, frac1 + pr.1, frac2 + sm.1);
    }
    let mut h = (csum - 1.0 + (frac1 + frac2)).sqrt();
    let pr = dl_mul(-h, h);
    let sm = dl_fast_sum(csum, pr.0);
    let x = sm.0 - 1.0 + ((frac1 + pr.1) + (frac2 + sm.1));
    h += x / (2.0 * h);
    h / scale
}

/// Port of `dist`: `math.dist(p, q)`.
pub fn dist(p: Vec<f64>, q: Vec<f64>) -> Result<f64, String> {
    if p.len() != q.len() {
        return Err("ValueError: both points must have the same number of dimensions".into());
    }
    let mut diffs: Vec<f64> = p.iter().zip(&q).map(|(a, b)| (a - b).abs()).collect();
    let found_nan = diffs.iter().any(|x| x.is_nan());
    let max = diffs
        .iter()
        .fold(0.0, |m: f64, &x| if x > m { x } else { m });
    Ok(vector_norm(&mut diffs, max, found_nan))
}
