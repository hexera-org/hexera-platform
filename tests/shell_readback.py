# Responsibility: Read the shell decks back (CalculiX / Abaqus .inp, Ansys .cdb) for the round trip the tests hold
# every written shell file to. Tests only: the product writes these decks (engines/shell_writers) and never reads
# them back.
# Boundaries: pure parsers over the files engines/shell_writers writes; nothing here is product code.
from __future__ import annotations

from pathlib import Path

from meshpipeline.engines.shell_writers import _PROP_SET, ShellReadBack


def read_inp(path: Path | str) -> ShellReadBack:
    nodes: dict[int, tuple[float, float, float]] = {}
    elements: dict[int, tuple[int, ...]] = {}
    sets: dict[str, set[int]] = {}
    nsets: dict[str, set[int]] = {}
    walls: dict[int, float] = {}
    nodal: dict[int, float] = {}
    mode, name = "", ""
    part_label: str | None = None
    part_set: dict[str, str] = {}
    lines = Path(path).read_text(encoding="ascii").splitlines()
    for ln in lines:
        if ln.startswith("** PART "):
            part_label = ln[len("** PART "):].strip()
            continue
        if ln.startswith("**") or not ln.strip():
            continue
        if part_label is not None and ln.upper().startswith("*ELSET"):
            part_set[[x.strip() for x in ln.split(",")][1].split("=", 1)[1]] = part_label
        part_label = None
        if ln.startswith("*"):
            head = [x.strip() for x in ln.split(",")]
            key = head[0].upper()
            opts = dict(x.split("=", 1) for x in head[1:] if "=" in x)
            mode = key
            if key == "*ELSET":
                name = opts["ELSET"]
                sets.setdefault(name, set())
            elif key == "*NSET" and opts.get("NSET") != "NALL":
                name = opts["NSET"]
                nsets.setdefault(name, set())
            elif key == "*SHELL SECTION":
                name = opts["ELSET"]
            continue
        vals = [v.strip() for v in ln.split(",") if v.strip()]
        if mode == "*NODE":
            nodes[int(vals[0])] = tuple(float(v) for v in vals[1:4])  # type: ignore[assignment]
        elif mode == "*ELEMENT":
            elements[int(vals[0])] = tuple(int(v) for v in vals[1:])
        elif mode == "*ELSET":
            sets[name].update(int(v) for v in vals)
        elif mode == "*NSET":
            nsets[name].update(int(v) for v in vals)
        elif mode == "*NODAL THICKNESS":
            nodal[int(vals[0])] = float(vals[1])
        elif mode == "*SHELL SECTION":
            walls[int(name.split("_")[1])] = float(vals[0])
    prop = {e: int(k.split("_")[1]) for k, es in sets.items() if _PROP_SET.match(k) for e in es}
    corner = {e: tuple(nodal[n] for n in conn) for e, conn in elements.items() if all(n in nodal for n in conn)}
    groups = {k: v for k, v in sets.items() if not _PROP_SET.match(k)}
    names = {}
    for ln_i, ln in enumerate(lines[:-1]):
        # each property's name is the comment above its ELSET P_k
        nxt = lines[ln_i + 1]
        if ln.startswith("** ") and nxt.startswith("*ELSET, ") and _PROP_SET.match(nxt.partition("ELSET=")[2]):
            names[int(lines[ln_i + 1].split("=P_")[1])] = ln[3:]
    parts = {label: set(sets.get(nm, set())) for nm, label in part_set.items()}
    return ShellReadBack(nodes, elements, prop, walls, corner, groups, nsets, names, parts=parts)


def read_cdb(path: Path | str) -> ShellReadBack:
    nodes: dict[int, tuple[float, float, float]] = {}
    elements: dict[int, tuple[int, ...]] = {}
    prop: dict[int, int] = {}
    walls: dict[int, float] = {}
    groups: dict[str, set[int]] = {}
    junctions: dict[str, set[int]] = {}
    lines = Path(path).read_text(encoding="ascii").splitlines()
    i = 0
    sec = 0
    names: dict[int, str] = {}
    part_comp: dict[str, str] = {}
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("!   CM ") and " = " in ln:
            cm, _, label = ln[len("!   CM "):].partition(" = ")
            part_comp[cm.strip()] = label
        if ln.startswith("SECTYPE"):
            sec = int(ln.split(",")[1])
            names[sec] = ln.split(",")[4] if len(ln.split(",")) > 4 else ""
        elif ln.startswith("SECDATA"):
            walls[sec] = float(ln.split(",")[1])
        elif ln.startswith("NBLOCK"):
            i += 2
            while not lines[i].startswith("N,"):
                r = lines[i]
                nodes[int(r[0:9])] = (float(r[27:48]), float(r[48:69]), float(r[69:90]))
                i += 1
        elif ln.startswith("EBLOCK"):
            i += 2
            while lines[i].strip() != "-1":
                v = [int(lines[i][k:k + 9]) for k in range(0, len(lines[i]), 9)]
                conn = tuple(v[11:15])
                elements[v[10]] = conn[:3] if conn[2] == conn[3] else conn
                prop[v[10]] = v[3]
                i += 1
        elif ln.startswith("CMBLOCK"):
            parts = ln.split(",")
            nm, kind, count = parts[1], parts[2], int(parts[3])
            i += 2
            ids: list[int] = []
            while len(ids) < count:
                ids += [int(lines[i][k:k + 10]) for k in range(0, len(lines[i]), 10)]
                i += 1
            (groups if kind == "ELEM" else junctions)[nm] = set(ids)
            continue
        i += 1
    part_sets = {label: set(groups.get(cm, set())) for cm, label in part_comp.items()}
    return ShellReadBack(nodes, elements, prop, walls, {}, groups, junctions, names, parts=part_sets)

