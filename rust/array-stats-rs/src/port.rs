//! The Rust port of `src/meshpipeline/contracts/array_stats.py`: numpy 1.26's reductions over rows of floats,
//! measured bit for bit against it (rust/RULES.md). numpy's `minimum` / `maximum` down a column of 3-wide rows keep the
//! value so far only when it is strictly past the next one or NaN (a later equal value wins, a NaN stays); `add` along
//! a column goes row by row from zero (a single column: pairwise), along a row or a flat array pairwise from zero
//! (`pairwise_sum`, loops_utils.h, over each 8192-value buffer). No BLAS call is made. Other ports reduce through the
//! `pub` helpers.

#![forbid(unsafe_code)]

use b64_buffers_rs::port::float_value as fv;
use serde_json::{Value, json};

type R<T> = Result<T, String>;

/// `np.asarray(rows, dtype=float)`'s shape: (rows, columns), None for no rows (a flat empty array), or numpy's error
/// for rows of different lengths.
pub fn shape(rows: &[Vec<f64>]) -> R<Option<(usize, usize)>> {
    let Some(first) = rows.first() else {
        return Ok(None);
    };
    if rows.iter().any(|r| r.len() != first.len()) {
        return Err(format!(
            "ValueError: setting an array element with a sequence. The requested array has an inhomogeneous shape \
             after 1 dimensions. The detected shape was ({},) + inhomogeneous part.",
            rows.len()
        ));
    }
    Ok(Some((rows.len(), first.len())))
}

/// numpy's `pairwise_sum` over contiguous doubles: 8 partial sums, blocks over 128 halved.
pub fn pairwise(a: &[f64]) -> f64 {
    let n = a.len();
    if n < 8 {
        return a.iter().fold(0.0, |s, x| s + x);
    }
    if n > 128 {
        let half = n / 2 - (n / 2) % 8;
        return pairwise(&a[..half]) + pairwise(&a[half..]);
    }
    let mut r = [a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]];
    let full = n - n % 8;
    for block in a[8..full].chunks(8) {
        r.iter_mut().zip(block).for_each(|(s, x)| *s += x);
    }
    let head = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
    a[full..].iter().fold(head, |s, x| s + x)
}

/// `np.add.reduce` of a flat array: from zero, pairwise over each 8192 values the buffered loop hands over at a time.
pub fn add_reduce(a: &[f64]) -> f64 {
    a.chunks(8192).fold(0.0, |s, block| s + pairwise(block))
}

/// numpy's `minimum` (`least`) or `maximum` of the value so far and the next.
fn pick(so_far: f64, next: f64, least: bool) -> f64 {
    let past = if least { so_far < next } else { so_far > next };
    [next, so_far][usize::from(past || so_far.is_nan())]
}

/// `[p.min(axis=0), p.max(axis=0)]` of `np.asarray(points).reshape(-1, 3)`: each column reduced row by row.
pub fn corners(points: &[Vec<f64>]) -> R<[Vec<f64>; 2]> {
    shape(points)?;
    let flat = points.concat();
    if !flat.len().is_multiple_of(3) {
        let n = flat.len();
        return Err(format!(
            "ValueError: cannot reshape array of size {n} into shape (3)"
        ));
    }
    let empty = "ValueError: zero-size array to reduction operation minimum which has no identity";
    let Some((first, rest)) = flat.split_first_chunk::<3>() else {
        return Err(empty.into());
    };
    let (mut lo, mut hi) = (*first, *first);
    for row in rest.chunks(3) {
        (0..3)
            .for_each(|j| (lo[j], hi[j]) = (pick(lo[j], row[j], true), pick(hi[j], row[j], false)));
    }
    Ok([lo.to_vec(), hi.to_vec()])
}

/// `.mean(axis=0)` of rows (`shape` checked first): each column summed row by row from zero (a single column
/// pairwise), then divided.
pub fn column_means(rows: &[Vec<f64>]) -> Vec<f64> {
    let n = rows.len() as f64;
    if rows.first().is_some_and(|r| r.len() == 1) {
        let column: Vec<f64> = rows.iter().map(|r| r[0]).collect();
        return vec![add_reduce(&column) / n];
    }
    let width = rows.first().map_or(0, Vec::len);
    let mut sums = vec![0.0; width];
    for row in rows {
        sums.iter_mut().zip(row).for_each(|(s, x)| *s += x);
    }
    sums.into_iter().map(|s| s / n).collect()
}

/// `np.linalg.norm(row)` of each row: the root of its squares added pairwise from zero.
pub fn norms(rows: &[Vec<f64>]) -> Vec<f64> {
    rows.iter()
        .map(|r| add_reduce(&r.iter().map(|x| x * x).collect::<Vec<_>>()).sqrt())
        .collect()
}

/// `.mean()` of a flat array (NaN when empty).
pub fn flat_mean(xs: &[f64]) -> f64 {
    add_reduce(xs) / xs.len() as f64
}

/// `.std()` of a flat array: the root of the mean squared distance from the mean (NaN when empty).
pub fn flat_std(xs: &[f64]) -> f64 {
    let m = flat_mean(xs);
    let dev: Vec<f64> = xs.iter().map(|x| (x - m) * (x - m)).collect();
    (add_reduce(&dev) / xs.len() as f64).sqrt()
}

/// A list of floats as the bindings carry it.
fn floats(xs: Vec<f64>) -> Vec<Value> {
    xs.into_iter().map(fv).collect()
}

/// Port of `box_corners`.
pub fn box_corners(points: Vec<Vec<f64>>) -> Result<Value, String> {
    let [lo, hi] = corners(&points)?;
    Ok(json!([floats(lo), floats(hi)]))
}

/// Port of `column_mean`: a flat empty array's mean (NaN) for no rows.
pub fn column_mean(rows: Vec<Vec<f64>>) -> Result<Value, String> {
    if shape(&rows)?.is_none() {
        return Ok(fv(f64::NAN));
    }
    Ok(json!(floats(column_means(&rows))))
}

/// Port of `row_norms`.
pub fn row_norms(rows: Vec<Vec<f64>>) -> Result<Vec<Value>, String> {
    if shape(&rows)?.is_none() {
        let text = "axis 1 is out of bounds for array of dimension 1";
        let error = json!({"$error": {"type": "numpy.exceptions.AxisError", "message": text, "args": [1, 1, null]}});
        return Err(error.to_string());
    }
    Ok(floats(norms(&rows)))
}

/// Port of `mean`.
pub fn mean(xs: Vec<f64>) -> Result<f64, String> {
    Ok(flat_mean(&xs))
}

/// Port of `std`.
pub fn std(xs: Vec<f64>) -> Result<f64, String> {
    Ok(flat_std(&xs))
}
