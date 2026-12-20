# Responsibility: Read a CAD file's named component structure, and say which names a translator made up.
# Owns: the assembly/component read (components_of) and the meaningful-name test.
# Boundaries: it reads; it tessellates nothing and decides no engine's capability.
# Collaborates with: cad/ingest (canonical, surface: meaningful names), engines/snappy_multiregion (the components).
from __future__ import annotations

from pathlib import Path

#: Strings a translator writes when the file named nothing. Kept deliberately narrow: "solid" and
#: "fluid" look generic but are the real part names in a conjugate-heat file, and discarding them
#: would report a file as structureless when it distinguishes its parts perfectly well.
_GENERATED_PREFIXES = ("open cascade", "opencascade", "step translator")


def _meaningful(name: str) -> bool:
    n = (name or "").strip()
    if not n or len(n) < 2:
        return False
    low = n.lower()
    if any(low.startswith(p) for p in _GENERATED_PREFIXES):
        return False
    # A hash-like token carries no meaning even though it is unique: mixed case, no separator,
    # and long enough that no one typed it as a part name.
    return not (len(n) >= 12 and n.isalnum() and any(c.isdigit() for c in n)
                and any(c.isupper() for c in n) and any(c.islower() for c in n))


def components_of(path: Path):
    # THE read of a CAD file's component structure, and the only one. Both what a file offers and
    # what gets tessellated from it are decided here, so the count reported to a user and the
    # solids written for the mesher cannot disagree about what the file contains.
    #
    # The document is returned with the labels because it OWNS them: let it fall out of scope and
    # every label goes stale, GetShape_s answers null, and a file with regions silently reads as
    # having none. The caller holds it for as long as it uses what is returned.
    #
    # The XDE reader, not STEPControl_Reader: the plain reader's OneShape() returns geometry with
    # the assembly and its names already dropped, which is why a file that names its parts and one
    # that does not are indistinguishable downstream.
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDF import TDF_LabelSequence
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFDoc import XCAFDoc_DocumentTool

    doc = TDocStd_Document(TCollection_ExtendedString("cad"))
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.ReadFile(str(path))
    reader.Transfer(doc)
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())

    def named(label) -> str:
        attr = TDataStd_Name()
        if label.FindAttribute(TDataStd_Name.GetID_s(), attr):
            return str(attr.Get().ToExtString())
        return ""

    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    found: list[tuple] = []
    for i in range(1, roots.Length() + 1):
        root = roots.Value(i)
        subs = TDF_LabelSequence()
        tool.GetComponents_s(root, subs)
        if subs.Length():
            found.extend((subs.Value(j), named(subs.Value(j)))
                         for j in range(1, subs.Length() + 1))
        else:
            found.append((root, named(root)))
    return doc, tool, found, roots.Length()


__all__ = ["components_of"]
