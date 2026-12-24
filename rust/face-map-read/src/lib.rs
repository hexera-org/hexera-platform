//! A session's stored face map (`cad/face_map.to_bytes`: `np.savez_compressed` of fourteen arrays) read as
//! `cad/face_map.from_bytes` reads it - CPython's `zipfile` over the archive, numpy's format 1.0 arrays, a unicode
//! cell's trailing NULs dropped as numpy's `str` drops them - but only in the exact form `to_bytes` writes it: a zip
//! laid out as `zipfile` writes one (the first local header at the start, the central directory then the end record
//! last, no comment, no extra field or entry comment in the directory, no zip64 locator), each member stored or deflated, its CRC-32 right, each array's
//! header exactly as numpy writes it (C order), its dtype and shape the ones `to_bytes` gives, the counts agreeing, the
//! data exactly as long as the header says, every text valid Unicode. Anything else is `None`: the caller then leaves
//! the read to Python, whatever Python makes of it (reads it, or raises).
//!
//! Checked by rust/tools/check_face_map_read.sh: every archive `to_bytes` writes for made-up parts is read here to the
//! bit as `from_bytes` reads it, and no altered archive is read here where `from_bytes` raises or reads otherwise.

#![forbid(unsafe_code)]

use std::collections::HashMap;

/// A face map's arrays, as `from_bytes` gives them (`FaceMap`).
#[derive(Debug, Clone, PartialEq)]
pub struct FaceMap {
    /// `len(xyz)`, `len(tris)`
    pub points: usize,
    pub triangles: usize,
    /// the points (float32, the skin's metres when the map was made), the triangles' corners and their faces
    pub xyz: Vec<[f32; 3]>,
    pub tris: Vec<[i32; 3]>,
    pub label: Vec<i32>,
    pub names: Vec<String>,
    pub kind: Vec<String>,
    pub radius_mm: Vec<f64>,
    pub area_m2: Vec<f64>,
    pub centroid_m: Vec<[f64; 3]>,
    pub normal: Vec<[f64; 3]>,
    pub extent_mm: Vec<[f64; 2]>,
    pub flat: Vec<bool>,
    pub scale_to_m: f64,
    pub basis: String,
}

#[derive(Clone, Copy)]
enum Dim {
    Count(char),
    Fixed(usize),
}

/// The arrays `to_bytes` writes: dtype (`<U`: any width) and shape by the counts (`p` points, `m` triangles, `f` faces).
const ARRAYS: [(&str, &str, &[Dim]); 14] = [
    ("version", "<i4", &[]),
    ("xyz", "<f4", &[Dim::Count('p'), Dim::Fixed(3)]),
    ("tris", "<i4", &[Dim::Count('m'), Dim::Fixed(3)]),
    ("label", "<i4", &[Dim::Count('m')]),
    ("names", "<U", &[Dim::Count('f')]),
    ("kind", "<U", &[Dim::Count('f')]),
    ("radius_mm", "<f8", &[Dim::Count('f')]),
    ("area_m2", "<f8", &[Dim::Count('f')]),
    ("centroid_m", "<f8", &[Dim::Count('f'), Dim::Fixed(3)]),
    ("normal", "<f8", &[Dim::Count('f'), Dim::Fixed(3)]),
    ("extent_mm", "<f8", &[Dim::Count('f'), Dim::Fixed(2)]),
    ("flat", "|b1", &[Dim::Count('f')]),
    ("scale_to_m", "<f8", &[]),
    ("basis", "<U", &[]),
];

fn u16_at(b: &[u8], at: usize) -> Option<usize> {
    Some(usize::from(u16::from_le_bytes(
        b.get(at..at + 2)?.try_into().ok()?,
    )))
}

fn u32_at(b: &[u8], at: usize) -> Option<usize> {
    usize::try_from(u32::from_le_bytes(b.get(at..at + 4)?.try_into().ok()?)).ok()
}

/// One entry of the central directory.
struct Entry {
    name: Vec<u8>,
    flags: usize,
    method: usize,
    crc: u32,
    csize: usize,
    size: usize,
    offset: usize,
}

/// The archive's members (name, bytes) as `zipfile` reads them, when it is laid out as `zipfile` writes one.
fn members(data: &[u8]) -> Option<Vec<(String, Vec<u8>)>> {
    let n = data.len();
    if n < 22 || !data.starts_with(b"PK\x03\x04") || data[n - 22..n - 18] != *b"PK\x05\x06" {
        return None;
    }
    let (cd_size, cd_offset, comment) = (
        u32_at(data, n - 10)?,
        u32_at(data, n - 6)?,
        u16_at(data, n - 2)?,
    );
    // (no zip64 end locator's signature just before the end record: `zipfile` then looks for a zip64 record)
    let locator = n >= 42 && data[n - 42..n - 38] == *b"PK\x06\x07";
    if comment != 0 || locator || cd_offset.checked_add(cd_size)? != n - 22 {
        return None;
    }
    let mut entries = Vec::new();
    let mut at = cd_offset;
    while at < n - 22 {
        let e = data.get(at..at + 46)?;
        // (`zipfile` refuses an entry whose version to extract is past 6.3)
        if e[..4] != *b"PK\x01\x02" || e[6] > 63 {
            return None;
        }
        let (fname, extra, note) = (u16_at(e, 28)?, u16_at(e, 30)?, u16_at(e, 32)?);
        let end = at.checked_add(46 + fname + extra + note)?;
        if end > n - 22 || extra != 0 || note != 0 {
            return None;
        }
        entries.push(Entry {
            name: data[at + 46..at + 46 + fname].to_vec(),
            flags: u16_at(e, 8)?,
            method: u16_at(e, 10)?,
            crc: u32::from_le_bytes(e[16..20].try_into().ok()?),
            csize: u32_at(e, 20)?,
            size: u32_at(e, 24)?,
            offset: u32_at(e, 42)?,
        });
        at = end;
    }
    let mut starts: Vec<usize> = entries.iter().map(|e| e.offset).collect();
    starts.sort_unstable();
    let mut out = Vec::new();
    for e in &entries {
        // encrypted, patched or strongly encrypted; a method other than stored or deflated; a name not ASCII
        if e.flags & 0x61 != 0 || !(e.method == 0 || e.method == 8) || !e.name.is_ascii() {
            return None;
        }
        if e.method == 0 && e.csize != e.size {
            return None;
        }
        let local = data.get(e.offset..e.offset + 30)?;
        if local[..4] != *b"PK\x03\x04"
            || data.get(e.offset + 30..e.offset + 30 + u16_at(local, 26)?)? != e.name
        {
            return None;
        }
        let start = e.offset + 30 + u16_at(local, 26)? + u16_at(local, 28)?;
        let stop = start.checked_add(e.csize)?;
        // (`zipfile`'s overlapped entries: a member past the next header, or past the directory)
        let next = starts
            .iter()
            .copied()
            .find(|s| *s > e.offset)
            .unwrap_or(cd_offset);
        if stop > next {
            return None;
        }
        let raw = data.get(start..stop)?;
        let bytes = if e.method == 0 {
            raw.to_vec()
        } else {
            inflate(raw, e.size)?
        };
        let mut crc = flate2::Crc::new();
        crc.update(&bytes);
        if crc.sum() != e.crc {
            return None;
        }
        out.push((String::from_utf8(e.name.clone()).ok()?, bytes));
    }
    Some(out)
}

/// Raw deflate, exactly `size` bytes out and the stream ended; None for anything else (a stream that fails or ends
/// short, or goes on past `size`: zlib then decodes past what `zipfile` keeps, and may fail there).
fn inflate(raw: &[u8], size: usize) -> Option<Vec<u8>> {
    let mut out = Vec::with_capacity(size + 1);
    let mut z = flate2::Decompress::new(false);
    loop {
        let (before_in, before_out) = (z.total_in(), out.len());
        let consumed = usize::try_from(before_in).ok()?;
        let status = z
            .decompress_vec(
                raw.get(consumed..)?,
                &mut out,
                flate2::FlushDecompress::None,
            )
            .ok()?;
        if status == flate2::Status::StreamEnd {
            return (out.len() == size).then_some(out);
        }
        if out.len() > size
            || (z.total_in() == before_in && out.len() == before_out && out.len() < out.capacity())
        {
            return None;
        }
        if out.len() == out.capacity() {
            out.reserve(1024);
        }
    }
}

/// A member's array: dtype, shape and data, when its header is numpy's own (format 1.0, C order:
/// `{'descr': D, 'fortran_order': False, 'shape': S, }` padded with spaces to a newline) and the data is exactly as
/// long as the header says.
struct Array<'a> {
    descr: String,
    shape: Vec<usize>,
    data: &'a [u8],
}

/// `0` or a number with no leading zero.
fn number(s: &str) -> Option<usize> {
    let plain = s == "0"
        || (s.starts_with(|c: char| ('1'..='9').contains(&c))
            && s.bytes().all(|b| b.is_ascii_digit()));
    if plain { s.parse().ok() } else { None }
}

fn array(raw: &[u8]) -> Option<Array<'_>> {
    if raw.len() < 10 || raw[..8] != *b"\x93NUMPY\x01\x00" {
        return None;
    }
    let size = u16_at(raw, 8)?;
    // numpy refuses a header past 10000 bytes (`max_header_size`)
    if size > 10_000 {
        return None;
    }
    let head: String = raw
        .get(10..10 + size)?
        .iter()
        .map(|b| char::from(*b))
        .collect();
    let (descr, rest) = head.strip_prefix("{'descr': '")?.split_once('\'')?;
    let unicode = descr
        .strip_prefix("<U")
        .is_some_and(|w| number(w).is_some_and(|w| w > 0));
    if !(matches!(descr, "<f4" | "<f8" | "<i4" | "<i8" | "|b1") || unicode) {
        return None;
    }
    let (inner, rest) = rest
        .strip_prefix(", 'fortran_order': False, 'shape': (")?
        .split_once(')')?;
    let pad = rest.strip_prefix(", }")?.strip_suffix('\n')?;
    if !pad.bytes().all(|b| b == b' ') {
        return None;
    }
    // `()`, `(n,)` or `(n, m)`
    let shape = match inner.strip_suffix(',') {
        _ if inner.is_empty() => Vec::new(),
        Some(one) => vec![number(one)?],
        None => {
            let (a, b) = inner.split_once(", ")?;
            vec![number(a)?, number(b)?]
        }
    };
    let item = match descr {
        "<f8" | "<i8" => 8,
        "<f4" | "<i4" => 4,
        "|b1" => 1,
        u => 4 * number(&u[2..])?,
    };
    let count = shape.iter().try_fold(1usize, |a, d| a.checked_mul(*d))?;
    if raw.len()
        != 10usize
            .checked_add(size)?
            .checked_add(item.checked_mul(count)?)?
    {
        return None;
    }
    Some(Array {
        descr: descr.to_owned(),
        shape,
        data: &raw[10 + size..],
    })
}

fn ints(a: &Array<'_>) -> Vec<i32> {
    a.data
        .as_chunks::<4>()
        .0
        .iter()
        .map(|c| i32::from_le_bytes(*c))
        .collect()
}

fn floats(a: &Array<'_>) -> Vec<f64> {
    a.data
        .as_chunks::<8>()
        .0
        .iter()
        .map(|c| f64::from_le_bytes(*c))
        .collect()
}

/// numpy's `str` of each cell of a `<U` array: its code points, trailing NULs dropped; None for a cell that is no
/// Unicode scalar.
fn texts(a: &Array<'_>) -> Option<Vec<String>> {
    let width = number(&a.descr[2..])?;
    a.data
        .chunks(4 * width)
        .map(|cell| {
            let s: Option<String> = cell
                .as_chunks::<4>()
                .0
                .iter()
                .map(|c| char::from_u32(u32::from_le_bytes(*c)))
                .collect();
            s.map(|s| s.trim_end_matches('\0').to_owned())
        })
        .collect()
}

/// The face map in `data`, or None when it is not one exactly as `to_bytes` writes it.
pub fn read(data: &[u8]) -> Option<FaceMap> {
    let members = members(data)?;
    let mut names: Vec<&str> = members.iter().map(|(n, _)| n.as_str()).collect();
    names.sort_unstable();
    let mut want: Vec<String> = ARRAYS.iter().map(|(k, _, _)| format!("{k}.npy")).collect();
    want.sort_unstable();
    if names != want {
        return None;
    }
    let mut counts: HashMap<char, usize> = HashMap::new();
    let mut arrays = HashMap::new();
    for (name, raw) in &members {
        let a = array(raw)?;
        let key = &name[..name.len() - 4];
        let (_, descr, dims) = ARRAYS.iter().find(|(k, _, _)| *k == key)?;
        // (a part with no face: `np.bincount` of no weights gives the areas as int64, an empty array)
        let empty_areas = key == "area_m2" && a.descr == "<i8" && a.shape == [0];
        let dtype_ok =
            a.descr == *descr || (*descr == "<U" && a.descr.starts_with("<U")) || empty_areas;
        if !dtype_ok || a.shape.len() != dims.len() {
            return None;
        }
        for (n, d) in a.shape.iter().zip(dims.iter()) {
            let fits = match d {
                Dim::Fixed(f) => n == f,
                Dim::Count(c) => counts.entry(*c).or_insert(*n) == n,
            };
            if !fits {
                return None;
            }
        }
        arrays.insert(key, a);
    }
    let a = |k: &str| arrays.get(k);
    let rows3 = |v: Vec<f64>| v.as_chunks::<3>().0.to_vec();
    Some(FaceMap {
        points: a("xyz")?.shape[0],
        triangles: a("tris")?.shape[0],
        xyz: a("xyz")?
            .data
            .as_chunks::<4>()
            .0
            .iter()
            .map(|c| f32::from_le_bytes(*c))
            .collect::<Vec<_>>()
            .as_chunks::<3>()
            .0
            .to_vec(),
        tris: ints(a("tris")?).as_chunks::<3>().0.to_vec(),
        label: ints(a("label")?),
        names: texts(a("names")?)?,
        kind: texts(a("kind")?)?,
        radius_mm: floats(a("radius_mm")?),
        area_m2: floats(a("area_m2")?),
        centroid_m: rows3(floats(a("centroid_m")?)),
        normal: rows3(floats(a("normal")?)),
        extent_mm: floats(a("extent_mm")?).as_chunks::<2>().0.to_vec(),
        flat: a("flat")?.data.iter().map(|b| *b != 0).collect(),
        scale_to_m: *floats(a("scale_to_m")?).first()?,
        basis: texts(a("basis")?)?.pop()?,
    })
}

/// The map as the check compares it: every float as its bit pattern (hex), so NaN, -0 and the last bit are compared.
pub fn to_json(fm: &FaceMap) -> serde_json::Value {
    let bits = |x: &f64| format!("{:016x}", x.to_bits());
    let all = |xs: &[f64]| xs.iter().map(bits).collect::<Vec<_>>();
    serde_json::json!({
        "points": fm.points,
        "triangles": fm.triangles,
        "xyz": fm.xyz.iter().map(|p| p.map(f32::to_bits)).collect::<Vec<_>>(),
        "tris": fm.tris,
        "label": fm.label,
        "names": fm.names,
        "kind": fm.kind,
        "radius_mm": all(&fm.radius_mm),
        "area_m2": all(&fm.area_m2),
        "centroid_m": fm.centroid_m.iter().map(|r| all(r)).collect::<Vec<_>>(),
        "normal": fm.normal.iter().map(|r| all(r)).collect::<Vec<_>>(),
        "extent_mm": fm.extent_mm.iter().map(|r| all(r)).collect::<Vec<_>>(),
        "flat": fm.flat,
        "scale_to_m": bits(&fm.scale_to_m),
        "basis": fm.basis,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn junk_is_no_face_map() {
        assert!(read(b"").is_none());
        assert!(read(b"PK\x03\x04 nothing").is_none());
        assert_eq!(number("012"), None);
        assert_eq!(number("0"), Some(0));
        assert_eq!(number("12"), Some(12));
    }

    #[test]
    fn headers_as_numpy_writes_them() {
        let mut raw = b"\x93NUMPY\x01\x00".to_vec();
        let head = "{'descr': '<f8', 'fortran_order': False, 'shape': (2,), }          \n";
        raw.extend(u16::try_from(head.len()).unwrap_or(0).to_le_bytes());
        raw.extend(head.as_bytes());
        raw.extend(1.5f64.to_le_bytes());
        raw.extend((-0.0f64).to_le_bytes());
        let a = array(&raw).map(|a| {
            (
                a.descr,
                a.shape,
                floats(&Array {
                    descr: String::new(),
                    shape: vec![],
                    data: a.data,
                }),
            )
        });
        assert_eq!(
            a.map(|(d, s, f)| (d, s, f[0], f[1].is_sign_negative())),
            Some(("<f8".into(), vec![2], 1.5, true))
        );
        raw.push(0);
        assert!(array(&raw).is_none());
    }
}
