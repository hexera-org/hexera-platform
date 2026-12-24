"""Face maps for the live checks (check_opus_message.sh, check_dispute.sh, check_card_press.sh): a made-up part's face map
made the way the product makes it (cad/face_map.from_surface over a labelled surface, then to_bytes) and kept the way the
product keeps it beside the stored check (application/face_pick.keep: `faces.npz` with the facts' token, or the scout's
`faces_<digest>.npz` named by the upload's digest), or a check that names a map whose object is gone, or none at all.

Each seed uses a fresh token and digest: Python keeps up to four maps in its process by session and token (or early
name), so a token reused over another map's bytes would be read from its memory, not the store."""
from __future__ import annotations

import io
import json
import math

import numpy as np

from meshpipeline.cad import face_map as FM

KINDS = ["plane", "cylinder", "sphere", "torus", "cone", "bspline", ""]


class _Surface:
    def __init__(self, xyz, tris, label, names):
        self.xyz, self.tris, self.label, self.names = xyz, tris, label, names


def _box(r, first, names):
    size, origin = [r.uniform(1.0, 120.0) for _ in range(3)], [r.uniform(-50, 50) for _ in range(3)]
    xyz, tris, label = [], [], []
    sx, sy, sz = size
    sides = [((0, 0, 0), (sx, 0, 0), (0, sy, 0)), ((0, 0, sz), (sx, 0, 0), (0, sy, 0)), ((0, 0, 0), (sx, 0, 0), (0, 0, sz)),
             ((0, sy, 0), (sx, 0, 0), (0, 0, sz)), ((0, 0, 0), (0, sy, 0), (0, 0, sz)), ((sx, 0, 0), (0, sy, 0), (0, 0, sz))]
    for f, (o, u, v) in enumerate(sides):
        b = len(xyz)
        xyz += [[origin[k] + o[k] + u[k] * i + v[k] * j for k in range(3)] for i in (0, 1) for j in (0, 1)]
        tris += [[b, b + 2, b + 3], [b, b + 3, b + 1]]
        label += [first + f] * 2
    return xyz, tris, label, names[first:first + 6]


def _tube(r, first, names):
    n, rad, length = r.randrange(6, 16), r.uniform(1.0, 30.0), r.uniform(5.0, 80.0)
    xyz, tris, label = [], [], []
    for i in range(n):
        t = 2 * math.pi * i / n
        xyz += [[rad * math.cos(t), rad * math.sin(t), 0.0], [rad * math.cos(t), rad * math.sin(t), length]]
    for i in range(n):
        a, b = 2 * i, 2 * ((i + 1) % n)
        tris += [[a, b, b + 1], [a, b + 1, a + 1]]
        label += [first, first]
    return xyz, tris, label, names[first:first + 1]


def face_map(r):
    """(a made-up part's face map, its face names)."""
    style = r.choice(["cad", "cad", "asm", "tri"])
    shapes = [r.choice([_box, _tube]) for _ in range(r.randrange(1, 4))]
    faces = sum(6 if s is _box else 1 for s in shapes)
    names = ([f"Face_{k + 1}" for k in range(faces)] if style == "cad" else
             [f"Part_{k // 6 + 1}_Face_{k % 6 + 1}" for k in range(faces)] if style == "asm" else
             [f"Region_{k + 1}" for k in range(faces)])
    xyz, tris, label, first = [], [], [], 0
    for shape in shapes:
        px, pt, pl, _ = shape(r, first, names)
        b = len(xyz)
        xyz += px
        tris += [[a + b for a in t] for t in pt]
        label += pl
        first += 6 if shape is _box else 1
    tri = style == "tri"
    fm = FM.from_surface(_Surface(xyz, tris, label, names), kinds=None if tri else [r.choice(KINDS) for _ in names],
                         radii_mm=None if tri else [r.choice([None, 3.0, 12.5, 0.4]) for _ in names],
                         scale_to_m=0.001, basis="triangles" if tri else "cad")
    return fm, names


def seeded(r, check: dict | None):
    """(the stored check with the face map's facts or the upload's digest put in, {object name beside the check: bytes
    or None to delete}, the face names on the map, what was seeded). `check`: the stored check as seeded (a dict), or
    None for none."""
    fm, names = face_map(r)
    return seeded_with(r, check, fm, names)


def split_quads(r, n=3):
    """(a face map of n tilted quads each split along its diagonal into two coplanar faces, its names, [(the shared
    edge's two corner indices, the quads' normal)]): clicks on those edges are where the BLAS kernel decides."""
    xyz, tris, label, names, edges = [], [], [], [], []
    for q in range(n):
        o = [r.uniform(-0.05, 0.05) for _ in range(3)]
        u = [r.uniform(-0.03, 0.03) for _ in range(3)]
        v = [r.uniform(-0.03, 0.03) for _ in range(3)]
        b = len(xyz)
        xyz += [o, [o[k] + u[k] for k in range(3)], [o[k] + u[k] + v[k] for k in range(3)], [o[k] + v[k] for k in range(3)]]
        tris += [[b, b + 1, b + 2], [b, b + 2, b + 3]]
        label += [2 * q, 2 * q + 1]
        names += [f"Face_{2 * q + 1}", f"Face_{2 * q + 2}"]
        edges.append((b, b + 2, [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]))
    fm = FM.from_surface(_Surface([[x * 1000.0 for x in p] for p in xyz], tris, label, names),
                         kinds=["plane"] * len(names), radii_mm=[None] * len(names), scale_to_m=0.001)
    return fm, names, edges


def seeded_with(r, check: dict | None, fm, names):
    """`seeded` with the face map given."""
    data = FM.to_bytes(fm)
    what = r.choice(["kept"] * 4 + ["early"] * 3 + ["kept, object gone", "early, object gone", "none", "odd bytes",
                                                    "float64 points", "odd scale"])
    token, sha = f"{r.getrandbits(128):032x}", f"{r.getrandbits(256):064x}"
    early = f"faces_{sha[:16]}.npz"
    out = dict(check) if isinstance(check, dict) else {"status": "done", "facts": {}}
    facts = dict(out.get("facts") or {}) if isinstance(out.get("facts"), dict) else {}
    objs: dict[str, bytes | None] = {}
    kept = {"token": token, "faces": len(names), "triangles": int(len(fm.tris)), "basis": fm.basis}
    if what.startswith("kept") or what in ("odd bytes", "float64 points", "odd scale"):
        facts["face_map"] = kept
        objs["faces.npz"] = None if what.endswith("gone") else data
    elif what.startswith("early"):
        facts.pop("face_map", None)
        out["source"] = {**(out.get("source") if isinstance(out.get("source"), dict) else {}), "sha256": sha}
        objs[early] = None if what.endswith("gone") else data
    else:
        facts.pop("face_map", None)
        objs["faces.npz"] = None
    if what == "odd bytes":
        objs["faces.npz"] = data[: len(data) // 2]
    elif what == "float64 points":
        buf = io.BytesIO()
        np.savez_compressed(buf, **{**dict(np.load(io.BytesIO(data))), "xyz": fm.xyz.astype(np.float64)})
        objs["faces.npz"] = buf.getvalue()
    elif what == "odd scale":
        facts["scale_to_m"] = r.choice(["abc", [1], "0.001", True, 0, 0.0254])
    out["facts"] = facts
    return out, objs, names, what


def picked(r, names, *, most=4):
    """Faces picked as the console sends them ({"id", "label"}): on the map, not on it, twice."""
    pool = list(names) + ["Face_999", "Part_9_Face_9", "Region_99", "Face_0"]
    out = []
    for _ in range(r.randrange(1, most + 1)):
        fid = r.choice(pool)
        out.append({"id": fid, "label": r.choice(["", f"{fid.replace('_', ' ')} · flat 2 × 3 mm", "my chip"])})
    if r.random() < 0.1 and out:
        out.append(dict(out[0]))
    return out


def dumps(v) -> bytes:
    return json.dumps(v).encode()
