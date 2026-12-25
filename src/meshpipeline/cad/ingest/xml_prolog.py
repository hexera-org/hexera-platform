# Responsibility: Refuse any XML document that declares a DTD or an entity, decided by the same XML parser that reads it - not by searching its bytes.
# Owns: the prolog check every uploaded XML part (3MF model and relationship parts, COLLADA) passes before it is parsed.
# Boundaries: reads only up to the first element (and at most MAX_PROLOG_BYTES); never builds a tree, never fetches anything.
# Collaborates with: cad/ingest/readers.py (3MF), cad/ingest/collada.py and cad/ingest/upload_check.py (COLLADA).
from __future__ import annotations

from xml.parsers import expat

#: Bytes of XML declaration, comments and processing instructions a document may carry before its
#: first element. Real exporters write a few hundred; past this the file is refused.
MAX_PROLOG_BYTES = 1024 * 1024
_READ = 64 * 1024


class _Stop(Exception):
    pass


class _Declared(Exception):
    pass


def dtd_refusal(source, what: str = "the file") -> str:
    """Why this XML must not be parsed - it declares a DTD or an entity, or its first element is
    buried past MAX_PROLOG_BYTES - as a sentence; "" when it may be.

    `source` is bytes or a binary file object (read from its current position). The check runs
    expat itself, so whatever encoding the document declares, a declaration is seen exactly as
    the parser that reads the document afterwards would see it."""
    parser = expat.ParserCreate()
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)

    def declared(*_a):
        raise _Declared

    def first_element(*_a):
        raise _Stop

    parser.StartDoctypeDeclHandler = declared
    parser.EntityDeclHandler = declared
    parser.UnparsedEntityDeclHandler = declared
    parser.NotationDeclHandler = declared
    parser.ExternalEntityRefHandler = declared
    parser.StartElementHandler = first_element
    fed = 0
    try:
        while fed <= MAX_PROLOG_BYTES:
            if isinstance(source, (bytes, bytearray, memoryview)):
                chunk = bytes(source[fed:fed + _READ])
            else:
                chunk = source.read(_READ)
            if not chunk:
                parser.Parse(b"", True)   # no element at all: raises "no element found"
                return ""
            fed += len(chunk)
            parser.Parse(chunk, False)
    except _Stop:
        return ""
    except _Declared:
        return (f"{what} declares a DTD or XML entities, which a model file never needs, so it "
                "is not read")
    except expat.ExpatError as exc:
        # fail closed: a prolog this parser cannot follow is never handed to the one that reads
        return f"{what} is not well-formed XML ({str(exc)[:80]})"
    return f"{what} has no XML element in its first {MAX_PROLOG_BYTES // 1024} KB"
