"""drop_funcs.py FILE name [name...]: delete top-level defs (with decorators) by name, keep the rest byte for byte."""
import ast, sys
path, names = sys.argv[1], set(sys.argv[2:])
src = open(path).read()
lines = src.splitlines(keepends=True)
tree = ast.parse(src)
body = tree.body
cut = []
for i, node in enumerate(body):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names:
        start = min([d.lineno for d in node.decorator_list] + [node.lineno]) - 1
        end = body[i + 1].lineno - 1 if i + 1 < len(body) else len(lines)
        if i + 1 < len(body):
            nxt = body[i + 1]
            end = min([d.lineno for d in getattr(nxt, "decorator_list", [])] + [nxt.lineno]) - 1
        cut.append((start, end)); names.discard(node.name)
if names:
    sys.exit(f"not found: {names}")
for s, e in sorted(cut, reverse=True):
    del lines[s:e]
open(path, "w").write("".join(lines).rstrip("\n") + "\n")
