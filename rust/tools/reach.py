"""Import reachability for src/meshpipeline.

Usage: python3 -I reach.py <repo> <root-module> [<root-module> ...]

Edges: `import x` / `from x import y` (absolute and relative, incl. `from pkg import submodule`),
plus any string literal that names a module as `meshpipeline.a.b` or a path `meshpipeline/a/b.py`
(subprocess launches, importlib, entry tables). Importing a module also reaches its parent packages'
__init__. Prints unreachable modules with line counts as JSON on stdout.
"""
import ast
import json
import re
import sys
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
from pathlib import Path

repo = Path(sys.argv[1])
roots = sys.argv[2:]
src = repo / "src"
mods: dict[str, Path] = {}
for p in (src / "meshpipeline").rglob("*.py"):
    rel = p.relative_to(src).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    mods[".".join(parts)] = p

STR_MOD = re.compile(r"meshpipeline(?:[./][A-Za-z_][A-Za-z0-9_]*)+")


def resolve(name: str) -> list[str]:
    """Longest existing module prefix of a dotted name."""
    parts = name.split(".")
    for i in range(len(parts), 0, -1):
        cand = ".".join(parts[:i])
        if cand in mods:
            return [cand]
    return []


edges: dict[str, set[str]] = {}
fstrings: list = []
for mod, path in mods.items():
    out: set[str] = set()
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        edges[mod] = out
        continue
    is_pkg = path.name == "__init__.py"
    pkg = mod if is_pkg else mod.rpartition(".")[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.update(resolve(a.name))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg.split(".")
                base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
                prefix = ".".join(base)
                full = f"{prefix}.{node.module}" if node.module else prefix
            else:
                full = node.module or ""
            out.update(resolve(full))
            for a in node.names:
                sub = f"{full}.{a.name}"
                if sub in mods:
                    out.add(sub)
        elif isinstance(node, ast.JoinedStr):
            head = "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
            if "meshpipeline" in head and any(isinstance(v, ast.FormattedValue) for v in node.values):
                fstrings.append((mod, node.lineno, ast.unparse(node)))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            v = node.value
            if "." in v and f"meshpipeline.{v}" in mods:
                out.add(f"meshpipeline.{v}")
            for m in STR_MOD.findall(node.value):
                dotted = m.replace("/", ".")
                dotted = re.sub(r"\.py$", "", dotted)
                out.update(resolve(dotted))
    edges[mod] = out

# Package scanners (pkgutil / computed f-string imports), each checked by hand in the source.
def under(prefix, leaf=None):
    return {m for m in mods if m.startswith(prefix + ".") and (leaf is None or m.endswith("." + leaf))}
SCANNERS = {
    "meshpipeline.engines.registry": under("meshpipeline.engines", "spec"),
    "meshpipeline.engines.runtime": under("meshpipeline.engines", "adapter"),
    "meshpipeline.engines.dispatch": under("meshpipeline.engines", "foam_exec"),
    "meshpipeline.api.v1.workspace": under("meshpipeline.api.v1.workspace"),
    "meshpipeline.cad.repair_v4.ops": under("meshpipeline.cad.repair_v4.ops"),
    "meshpipeline.engineer.ws_registry": under("meshpipeline.engineer.ws_tools"),
}
for k, extra in SCANNERS.items():
    edges.setdefault(k, set()).update(extra)

seen: set[str] = set()
stack = [x for r in roots for x in resolve(r)]
missing = [r for r in roots if not resolve(r)]
while stack:
    m = stack.pop()
    if m in seen:
        continue
    seen.add(m)
    parts = m.split(".")
    for i in range(1, len(parts)):
        parent = ".".join(parts[:i])
        if parent in mods and parent not in seen:
            stack.append(parent)
    stack.extend(e for e in edges.get(m, ()) if e not in seen)

dead = sorted(set(mods) - seen)
lines = {m: sum(1 for _ in mods[m].open(encoding="utf-8", errors="replace")) for m in mods}
print(json.dumps({
    "missing_roots": missing,
    "modules": len(mods),
    "reachable": len(seen),
    "reachable_lines": sum(lines[m] for m in seen),
    "dead_lines": sum(lines[m] for m in dead),
    "fstrings": [f for f in fstrings if f[0] in seen],
    "dead": [[m, str(mods[m].relative_to(repo)), lines[m]] for m in dead],
}, indent=1))
