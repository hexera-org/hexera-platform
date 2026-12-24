#!/usr/bin/env bash
# A session's stored face map read in Rust (rust/face-map-read) against cad/face_map.from_bytes, the read
# application/face_pick._load makes. Made-up parts' face maps are made the way the product makes them
# (cad/face_map.from_surface from labelled surfaces: boxes, tubes, assemblies, triangle-file regions; names, kinds and
# radii of every shape the label reads, NaN, infinities and -0 among the numbers, text with NULs and non-ASCII) and
# written by cad/face_map.to_bytes: every one must be read in Rust, to the bit (floats compared as bit patterns), as
# from_bytes reads it. Then each is altered (bytes flipped, cut, grown, moved; members stored, bzip2'd, re-headed,
# re-typed, dropped, doubled, padded; arrays of other dtypes, orders, versions and lengths; texts no Unicode scalar):
# where Rust reads an altered archive at all, from_bytes must read it and read the same. Rust reading less than
# Python is allowed (the caller then leaves the read to Python); reading more, or otherwise, is a failure.
# N (default 400) maps; exit 0 when they agree.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DIR="${CHECK_TMP:-${TMPDIR:-/tmp}}/face-map-read"
rm -rf "$DIR"; mkdir -p "$DIR"
CAP_CPU=100% CAP_MEM=1500M CARGO_BUILD_JOBS=1 "$ROOT/rust/capped.sh" \
  cargo build -q --manifest-path "$ROOT/rust/face-map-read/Cargo.toml" --bin face_map_read
BIN="$ROOT/rust/face-map-read/target/debug/face_map_read"
ROOT="$ROOT" CAP_CPU=100% CAP_MEM=1500M "$ROOT/rust/capped.sh" "$ROOT/.venv/bin/python" -I - "$DIR" "$BIN" "${N:-400}" <<'PY'
import io, json, math, os, random, struct, subprocess, sys, warnings, zipfile
warnings.simplefilter("ignore")
sys.modules["dotenv"] = None
sys.path.insert(0, os.path.join(os.environ["ROOT"], "src"))
import numpy as np
from meshpipeline.cad import face_map as FM

DIR, BIN, N = sys.argv[1], sys.argv[2], int(sys.argv[3])
r = random.Random(int(os.environ.get("SEED", "5")))


class Surface:
    def __init__(self, xyz, tris, label, names):
        self.xyz, self.tris, self.label, self.names = xyz, tris, label, names


def box(nx, size, origin, first):
    xyz, tris, label = [], [], []
    sx, sy, sz = size
    sides = [((0, 0, 0), (sx, 0, 0), (0, sy, 0)), ((0, 0, sz), (sx, 0, 0), (0, sy, 0)), ((0, 0, 0), (sx, 0, 0), (0, 0, sz)),
             ((0, sy, 0), (sx, 0, 0), (0, 0, sz)), ((0, 0, 0), (0, sy, 0), (0, 0, sz)), ((sx, 0, 0), (0, sy, 0), (0, 0, sz))]
    for f, (o, u, v) in enumerate(sides):
        base = len(xyz)
        for i in range(nx + 1):
            for j in range(nx + 1):
                xyz.append([origin[k] + o[k] + u[k] * i / nx + v[k] * j / nx for k in range(3)])
        for i in range(nx):
            for j in range(nx):
                a = base + i * (nx + 1) + j
                tris += [[a, a + nx + 1, a + nx + 2], [a, a + nx + 2, a + 1]]
                label += [first + f] * 2
    return xyz, tris, label


def tube(radius, length, n, first, faces):
    xyz, tris, label = [], [], []
    for i in range(n):
        t = 2 * math.pi * i / n
        xyz += [[radius * math.cos(t), radius * math.sin(t), 0.0], [radius * math.cos(t), radius * math.sin(t), length]]
    for i in range(n):
        a, b = 2 * i, 2 * ((i + 1) % n)
        tris += [[a, b, b + 1], [a, b + 1, a + 1]]
        label += [first + i % faces] * 2
    return xyz, tris, label


def name_pool(style, k):
    if style == "cad":
        return f"Face_{k + 1}"
    if style == "asm":
        return f"Part_{k // 6 + 1}_Face_{k % 6 + 1}"
    if style == "tri":
        return f"Region_{k + 1}"
    return r.choice([f"Face_{k + 1}", "Wärme_Face_2", "a" * r.randrange(1, 120), "Face_3\x00", "F\x00ace", "", "x y",
                     "\U0001f600_Face_1", "Part_7_Face_33", "名前_Face_9", "\x00\x00", " Face_1 "])


def surface():
    parts, faces = [], 0
    for _ in range(r.randrange(0, 4)):
        if r.random() < 0.6:
            nx = r.choice([1, 1, 2, 3, 20 if r.random() < 0.05 else 4])
            p = box(nx, [r.uniform(1e-6, 500) for _ in range(3)], [r.uniform(-50, 50) for _ in range(3)], faces)
            faces += 6
        else:
            n = r.randrange(3, 40)
            k = r.randrange(1, 4)
            p = tube(r.uniform(0.01, 80), r.uniform(0.01, 300), n, faces, k)
            faces += k
        parts.append(p)
    xyz, tris, label = [], [], []
    for p in parts:
        b = len(xyz)
        xyz += p[0]
        tris += [[a + b for a in t] for t in p[1]]
        label += p[2]
    style = r.choice(["cad", "asm", "tri", "odd"])
    return Surface(xyz, tris, label, [name_pool(style, k) for k in range(faces)]), faces, style


def odd_number():
    return r.choice([float("nan"), float("inf"), -float("inf"), -0.0, 0.0, 5e-324, 1e308, -1.5, 99.95, 1e-7])


def a_map():
    s, faces, style = surface()
    kinds = [r.choice(["plane", "cylinder", "sphere", "torus", "cone", "bspline", "", "offset", "ébauche"])
             for _ in range(faces)] if style != "tri" else None
    radii = [r.choice([None, r.uniform(0.001, 1000), 3.0, 1e-9, 123456.0]) for _ in range(faces)] if kinds else None
    fm = FM.from_surface(s, kinds=kinds, radii_mm=radii, scale_to_m=r.choice([0.001, 1.0, 0.0254, 0.1, 0.0, -1.0,
                                                                              float("nan")]),
                         basis="triangles" if style == "tri" else "cad")
    for arr in (fm.radius_mm, fm.area_m2, fm.centroid_m, fm.normal, fm.extent_mm):
        if len(arr) and r.random() < 0.3:
            flat = arr.reshape(-1)
            flat[r.randrange(len(flat))] = odd_number()
    if r.random() < 0.1:
        fm.basis = r.choice(["", "triangles\x00", "cad ✓"])
    return fm


def reference(data):
    try:
        fm = FM.from_bytes(data)
    except Exception as exc:  # noqa: BLE001 - Python raises: Rust must not read it
        return {"raises": type(exc).__name__}
    bits = lambda x: struct.pack(">d", float(x)).hex()  # noqa: E731
    return {"points": int(len(fm.xyz)), "triangles": int(len(fm.tris)),
            "xyz": np.ascontiguousarray(fm.xyz, dtype="<f4").reshape(-1, 3).view("<u4").tolist(),
            "tris": fm.tris.tolist(), "label": fm.label.tolist(), "names": list(fm.names), "kind": list(fm.kind),
            "radius_mm": [bits(x) for x in fm.radius_mm], "area_m2": [bits(x) for x in fm.area_m2],
            "centroid_m": [[bits(v) for v in row] for row in fm.centroid_m],
            "normal": [[bits(v) for v in row] for row in fm.normal],
            "extent_mm": [[bits(v) for v in row] for row in fm.extent_mm], "flat": [bool(x) for x in fm.flat],
            "scale_to_m": bits(fm.scale_to_m), "basis": str(fm.basis)}


def arrays_of(fm):
    return dict(version=np.int32(FM.VERSION), xyz=fm.xyz, tris=fm.tris, label=fm.label,
                names=np.array(fm.names, dtype=str), kind=np.array(fm.kind, dtype=str), radius_mm=fm.radius_mm,
                area_m2=fm.area_m2, centroid_m=fm.centroid_m, normal=fm.normal, extent_mm=fm.extent_mm, flat=fm.flat,
                scale_to_m=np.float64(fm.scale_to_m), basis=np.array(fm.basis))


def rezip(data, *, method=zipfile.ZIP_DEFLATED, comment=b"", edit=None, extra=b"", skip=(), double=(), add=None):
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            if info.filename in skip:
                continue
            body = src.read(info)
            if edit:
                body = edit(info.filename, body)
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.compress_type, zi.extra = method, extra
            dst.writestr(zi, body)
            if info.filename in double:
                dst.writestr(info.filename + "", body)
        if add:
            dst.writestr(*add)
        dst.comment = comment
    return out.getvalue()


def npy(arr, version=(1, 0)):
    b = io.BytesIO()
    np.lib.format.write_array(b, arr, version=version)
    return b.getvalue()


def altered(fm, data):
    """(what, bytes) for one alteration of the archive `data` of `fm`."""
    a = arrays_of(fm)
    key = r.choice(sorted(a))
    kind = r.randrange(26)
    if kind == 0:
        b = bytearray(data)
        for _ in range(r.randrange(1, 4)):
            b[r.randrange(len(b))] ^= 1 << r.randrange(8)
        return "flip", bytes(b)
    if kind == 1:
        return "cut", data[: r.randrange(len(data))]
    if kind == 2:
        return "grown", data + bytes(r.randrange(1, 40))
    if kind == 3:
        return "prefixed", bytes(r.randrange(1, 40)) + data
    if kind == 4:
        return "stored", rezip(data, method=zipfile.ZIP_STORED)
    if kind == 5:
        return "bzip2", rezip(data, method=r.choice([zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA]))
    if kind == 6:
        return "comment", rezip(data, comment=b"made elsewhere")
    if kind == 7:
        return "extra", rezip(data, extra=b"\x99\x99\x02\x00ab")
    if kind == 8:
        return "missing", rezip(data, skip=(key + ".npy",))
    if kind == 9:
        return "doubled", rezip(data, double=(key + ".npy",))
    if kind == 10:
        return "added", rezip(data, add=("more.npy", npy(np.zeros(3))))
    if kind == 11:
        arr = np.asarray(a[key])
        return "fortran", rezip(data, edit=lambda n, b: npy(np.asfortranarray(arr)) if n == key + ".npy" else b)
    if kind == 12:
        return "v2", rezip(data, edit=lambda n, b: npy(np.asarray(a[key]), (r.choice([2, 3]), 0)) if n == key + ".npy" else b)
    if kind == 13:
        arr = np.asarray(a[key])
        other = r.choice(["<f8", ">f8", "<f4", "<i8", "<i4", "|b1", "<u4", "S5", "<U3", "|u1"])
        try:
            changed = arr.astype(other)
        except Exception:  # noqa: BLE001
            changed = np.zeros(arr.shape, other)
        return "dtype", rezip(data, edit=lambda n, b: npy(changed) if n == key + ".npy" else b)
    if kind == 14:
        arr = np.asarray(a[key])
        shorter = arr[:-1] if arr.ndim and len(arr) else np.zeros((1,) + arr.shape[1:], arr.dtype) if arr.ndim else arr.reshape(1)
        return "count", rezip(data, edit=lambda n, b: npy(shorter) if n == key + ".npy" else b)
    if kind == 15:
        return "trailing", rezip(data, edit=lambda n, b: b + bytes(r.randrange(1, 9)) if n == key + ".npy" else b)
    if kind == 16:
        return "short", rezip(data, edit=lambda n, b: b[:-1] if n == key + ".npy" and len(b) > 0 else b)
    if kind == 17:
        def pad(n, b):
            if n != key + ".npy":
                return b
            hl = int.from_bytes(b[8:10], "little")
            head = b[10:10 + hl].rstrip(b"\n") + b" " * r.choice([1, 64, 10001]) + b"\n"
            return b[:8] + len(head).to_bytes(2, "little") + head + b[10 + hl:] if len(head) < 65536 else b
        return "padded", rezip(data, edit=pad)
    if kind == 18:
        def spell(n, b):
            if n != key + ".npy":
                return b
            hl = int.from_bytes(b[8:10], "little")
            head = b[10:10 + hl]
            head = r.choice([head.replace(b"'descr'", b'"descr"'), head.replace(b"False", b"0"),
                             head.replace(b", }", b"}"), head.replace(b": ", b":"), head.replace(b",)", b")"),
                             head.replace(b"'fortran_order': False, ", b"") + b"", head.replace(b"(", b"( ")])
            return b[:8] + len(head).to_bytes(2, "little") + head + b[10 + hl:]
        return "header", rezip(data, edit=spell)
    if kind == 19:
        target = r.choice(["names", "kind", "basis"])
        def cells(n, b):
            if n != target + ".npy" or len(b) < 4 or (len(b) - 10 - int.from_bytes(b[8:10], "little")) < 4:
                return b
            hl = 10 + int.from_bytes(b[8:10], "little")
            at = hl + 4 * r.randrange((len(b) - hl) // 4)
            return b[:at] + struct.pack("<I", r.choice([0xD800, 0xDFFF, 0x110000, 0xFFFFFFFF, 0])) + b[at + 4:]
        return "cell", rezip(data, edit=cells)
    if kind == 20:
        return "magic", rezip(data, edit=lambda n, b: b"\x93NUMPX" + b[6:] if n == key + ".npy" else b)
    if kind == 21:
        b = bytearray(data)
        at = b.rfind(b"PK\x05\x06")
        b[at + 4: at + 8] = bytes([1, 0, 1, 0])
        return "disk", bytes(b)
    if kind == 22:
        b = bytearray(data)
        at = b.find(b"PK\x01\x02")
        flag = r.choice([0x01, 0x08, 0x20, 0x40, 0x800, 0x02])
        b[at + 8] |= flag & 0xFF
        b[at + 9] |= flag >> 8
        return "flags", bytes(b)
    if kind == 23:
        b = bytearray(data)
        at = b.find(b"PK\x01\x02")
        b[at + 6] = r.choice([20, 45, 63, 64, 99])
        return "version", bytes(b)
    if kind == 24:
        pick = r.randrange(4)
        if pick == 0:
            return "rewritten", rezip(data)
        if pick == 1:
            # an entry's comment in the directory, now and then starting like a zip64 end locator
            b = bytearray(data)
            note = r.choice([b"PK\x06\x07" + bytes(16), b"note"])
            end = len(b) - 22
            at = b.rfind(b"PK\x01\x02", 0, end)
            b[at + 32:at + 34] = len(note).to_bytes(2, "little")
            b[end:end] = note
            cd_size = int.from_bytes(b[-10 - 0:-6], "little") if False else int.from_bytes(b[len(b) - 10:len(b) - 6], "little")
            b[len(b) - 10:len(b) - 6] = (cd_size + len(note)).to_bytes(4, "little")
            return "entry comment", bytes(b)
        # a member's deflate stream with more after the member's size: extra output, then bytes that are no stream
        import zlib
        target = key + ".npy"
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
            for info in src.infolist():
                body = src.read(info)
                if info.filename != target:
                    dst.writestr(info.filename, body, compress_type=zipfile.ZIP_DEFLATED)
                    continue
                c = zlib.compressobj(6, zlib.DEFLATED, -15)
                extra = body + c.compress(bytes(r.randrange(1, 9000))) if pick == 2 else body
                stream = c.compress(extra) + c.flush() if pick == 2 else zlib.compress(body, 6)[2:-4] + bytes([0xFF]) * 8
                zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                zi.compress_type = zipfile.ZIP_STORED
                dst.writestr(zi, stream)
                patch = (target, len(body), zlib.crc32(body))
        b = bytearray(out.getvalue())
        # the member marked deflated, its size and CRC those of the array alone
        at = 0
        while (at := b.find(b"PK\x01\x02", at)) >= 0:
            n = int.from_bytes(b[at + 28:at + 30], "little")
            if b[at + 46:at + 46 + n].decode() == patch[0]:
                b[at + 10:at + 12] = (8).to_bytes(2, "little")
                b[at + 16:at + 20] = patch[2].to_bytes(4, "little")
                b[at + 24:at + 28] = patch[1].to_bytes(4, "little")
                off = int.from_bytes(b[at + 42:at + 46], "little")
                b[off + 8:off + 10] = (8).to_bytes(2, "little")
            at += 4
        return "deflate tail", bytes(b)
    fm2 = FM.FaceMap(**{**fm.__dict__, "names": fm.names[::-1]})
    return "reordered", FM.to_bytes(fm2)


written, alt, alt_read, bad = [], [], 0, []
for i in range(N):
    fm = a_map()
    data = FM.to_bytes(fm)
    p = os.path.join(DIR, f"w{i}.npz")
    open(p, "wb").write(data)
    written.append(p)
    for j in range(6):
        what, b = altered(fm, data)
        q = os.path.join(DIR, f"a{i}_{j}_{what}.npz")
        open(q, "wb").write(b)
        alt.append(q)
for extra in (b"", b"PK\x03\x04", b"PK\x05\x06" + bytes(18)):
    q = os.path.join(DIR, f"a_junk_{len(extra)}.npz")
    open(q, "wb").write(extra)
    alt.append(q)


def rust(paths):
    out = []
    for k in range(0, len(paths), 400):
        got = subprocess.run([BIN, *paths[k:k + 400]], capture_output=True, text=True, check=True).stdout.splitlines()
        out += [json.loads(line) for line in got]
    return out


for p, got in zip(written, rust(written), strict=True):
    want = reference(open(p, "rb").read())
    if got != want:
        bad.append(("written", p, want if "raises" in want else "differs"))
kinds = {}
for p, got in zip(alt, rust(alt), strict=True):
    what = p.rsplit("_", 1)[-1][:-4]
    if got is None:
        kinds.setdefault(what, [0, 0])[1] += 1
        continue
    alt_read += 1
    kinds.setdefault(what, [0, 0])[0] += 1
    want = reference(open(p, "rb").read())
    if got != want:
        bad.append(("altered", p, want.get("raises", "differs")))
print(f"face map read: {len(written)} written maps read alike: {len(written) - sum(1 for b in bad if b[0] == 'written')}; "
      f"{len(alt)} altered archives, {alt_read} read by Rust and checked against from_bytes")
print("  altered (read by Rust, left to Python):", ", ".join(f"{k} {v[0]}/{v[1]}" for k, v in sorted(kinds.items())))
for b in bad[:10]:
    print("  DIFFER:", b)
sys.exit(1 if bad else 0)
PY
