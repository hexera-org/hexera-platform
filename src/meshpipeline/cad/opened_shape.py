# Responsibility: A STEP file opened once: its shape as the CAD kernel read it, with the names of its bodies, kept beside the file for every program that opens it after that.
# Owns: the opening with names, the names' form (the path from the file's root to the body, as gmsh's own import writes them) and the two files kept beside the STEP.
# Boundaries: it scales, repairs and joins nothing. A file it cannot open or keep is opened by each program itself, as before.
# Collaborates with: engineer/part_input.py (keeps it, at the first reading), engineer/gmsh_facts.load (opens it).
# gmsh's import of a STEP looks every body's name up among all the others: 85 s for 1,000 bodies the kernel opens in 7 s.
from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

STEP_SUFFIXES = (".step", ".stp")
#: added to the STEP's own name
SHAPE, NAMES = ".opened.brep", ".opened.json"


def open_step(path: Path) -> tuple[Any, list[str]]:
    """(the shape, the name of each of its solids in their order) of a STEP file, in millimetres."""
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDF import TDF_LabelSequence
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFDoc import XCAFDoc_DocumentTool

    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    for other in (reader.SetColorMode, reader.SetLayerMode, reader.SetPropsMode):
        other(False)
    Interface_Static.SetCVal_s("xstep.cascade.unit", "MM")
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError(f"the STEP file could not be read: {Path(path).name}")
    document = TDocStd_Document(TCollection_ExtendedString("part"))
    if not reader.Transfer(document):
        raise ValueError(f"the STEP file holds no shape: {Path(path).name}")
    tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    whole = reader.ChangeReader().OneShape()        # (its bodies in the order gmsh's own import numbers them in)
    return whole, _names(tool, roots, whole)


def _names(tool: Any, roots: Any, whole: Any) -> list[str]:
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDF import TDF_Label, TDF_LabelSequence
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp, TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopTools import TopTools_IndexedMapOfShape

    solids = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(whole, TopAbs_SOLID, solids)
    names = [""] * solids.Extent()

    def named(label: Any, before: str) -> str:
        got = TDataStd_Name()
        if not label.FindAttribute(TDataStd_Name.GetID_s(), got):
            return before
        name = got.Get().ToExtString()
        if not name or name.startswith("=>["):              # (a reference the file gives no name: the kernel's own label)
            return before
        return f"{before}/{name}" if before else name

    def walk(label: Any, at: Any, before: str) -> None:
        path = named(label, before)
        of = TDF_Label()
        if tool.IsReference_s(label) and tool.GetReferredShape_s(label, of):
            walk(of, at.Multiplied(tool.GetLocation_s(label)), path)
            return
        inside = TDF_LabelSequence()
        if tool.GetComponents_s(label, inside) and inside.Length():
            for i in range(1, inside.Length() + 1):
                walk(inside.Value(i), at, path)
            return
        body = TopExp_Explorer(tool.GetShape_s(label).Moved(at), TopAbs_SOLID)
        while body.More():
            if row := solids.FindIndex(body.Current()):
                names[row - 1] = path
            body.Next()
    for i in range(1, roots.Length() + 1):
        walk(roots.Value(i), TopLoc_Location(), named(tool.BaseLabel(), ""))
    return names


def beside(path: str | Path) -> tuple[Path, list[str]] | None:
    """The shape kept beside this file and its bodies' names; None when none is."""
    at = Path(path)
    shape, names = at.with_name(at.name + SHAPE), at.with_name(at.name + NAMES)
    if not shape.is_file() or not names.is_file():
        return None
    try:
        return shape, [str(n) for n in json.loads(names.read_text(encoding="utf-8"))["names"]]
    except (OSError, ValueError, KeyError):
        logger.warning("opened shape: the names kept beside %s were not read", at.name, exc_info=True)
        return None


def keep(path: Path, folder: Path, shape: Any, names: list[str]) -> Path:
    """The opened shape and its names kept in `folder` under the STEP's name; returns that name there. Whole or not at all:
    several builds may keep the same part at once."""
    from OCP.BRepTools import BRepTools
    Path(folder).mkdir(parents=True, exist_ok=True)
    at = Path(folder) / Path(path).name
    with tempfile.TemporaryDirectory(dir=folder, prefix=".opened-") as tmp:
        if not BRepTools.Write_s(shape, str(Path(tmp) / "shape")):
            raise OSError("the opened shape was not written")
        (Path(tmp) / "names").write_text(json.dumps({"names": names}), encoding="utf-8")
        os.replace(Path(tmp) / "shape", at.with_name(at.name + SHAPE))
        os.replace(Path(tmp) / "names", at.with_name(at.name + NAMES))
    return at


def linked(path: Path, at: Path) -> Path:
    """The STEP itself put beside its opened shape, for the programs that read its text (its units, its names)."""
    if at.resolve() != Path(path).resolve():
        at.unlink(missing_ok=True)
        try:
            os.link(path, at)
        except OSError:
            shutil.copyfile(path, at)
    return at


__all__ = ["STEP_SUFFIXES", "beside", "keep", "linked", "open_step"]
