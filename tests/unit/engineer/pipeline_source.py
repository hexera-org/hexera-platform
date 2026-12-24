# Responsibility: Read the source for the guard tests: which function starts another program, who calls whom, and what an
#   `except` round a call does with the failure. Everything is found with ast, also through import aliases; no file is named here.
# Boundaries: reads only. What is allowed stands in the tests, not here.
from __future__ import annotations

import ast
import functools
import re
from dataclasses import dataclass
from pathlib import Path

import meshpipeline

ROOT = Path(meshpipeline.__file__).parent
#: every way to start another process in Python, by its full name (a trailing * takes every name that starts so)
STARTERS = re.compile(
    r"^(subprocess\.(run|Popen|call|check_call|check_output|getoutput|getstatusoutput)"
    r"|os\.(fork|forkpty|system|popen|spawn\w*|posix_spawnp?|exec[lv]\w*)|pty\.(fork|spawn)"
    r"|multiprocessing(\.\w+)?\.(Process|Pool|get_context|ForkServerContext|SpawnContext|ForkContext)"
    r"|concurrent\.futures(\.process)?\.ProcessPoolExecutor|asyncio(\.subprocess)?\.create_subprocess_(exec|shell))$")


@dataclass(frozen=True)
class Place:
    """One place in the source: `module` below meshpipeline (engineer.routes.base), `function` (Class.method), what stands there."""
    module: str
    function: str
    what: str
    line: int

    @property
    def key(self) -> tuple[str, str]:
        return self.module, self.function

    def __str__(self) -> str:
        return f"src/meshpipeline/{self.module.replace('.', '/')}.py:{self.line} {self.function}: {self.what}"


class Source:
    """One module, read once: its tree, what each imported name stands for, and the function round every node."""

    def __init__(self, path: Path) -> None:
        self.path = path
        rel = path.relative_to(ROOT).with_suffix("")
        self.package = path.name == "__init__.py"
        self.module = ".".join(rel.parts[:-1] if self.package else rel.parts)
        self.text = path.read_text(encoding="utf-8")
        self.tree = ast.parse(self.text)
        self.names: dict[str, str] = {}
        self.up: dict[ast.AST, ast.AST] = {}
        self.functions: dict[str, ast.AST] = {}
        self.calls: list[ast.Call] = []
        full = f"meshpipeline.{self.module}".rstrip(".")
        given: list[ast.Assign] = []
        todo: list[ast.AST] = [self.tree]
        while todo:
            node = todo.pop()
            for field in node._fields:
                value = getattr(node, field, None)
                for child in value if isinstance(value, list) else (value,):
                    if isinstance(child, ast.AST):
                        self.up[child] = node
                        todo.append(child)
            if isinstance(node, ast.Call):
                self.calls.append(node)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    self.names[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    parts = full.split(".")
                    base = ".".join([*parts[:len(parts) - node.level + (1 if self.package else 0)], *([base] if base else [])])
                for a in node.names:
                    self.names[a.asname or a.name] = f"{base}.{a.name}"
            elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                given.append(node)
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                self.functions[self.name_of(node)] = node
        # a name given to a starter by hand (`go = subprocess.run`) is the starter too
        for made in given:
            full_name = self.full(made.value)
            if full_name and STARTERS.match(full_name):
                self.names.setdefault(made.targets[0].id, full_name)  # type: ignore[attr-defined]

    def name_of(self, node: ast.AST) -> str:
        """Class.method or outer.inner of a function or class node."""
        got = []
        at: ast.AST | None = node
        while at is not None:
            if isinstance(at, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                got.append(at.name)
            at = self.up.get(at)
        return ".".join(reversed(got)) or "(module)"

    def full(self, node: ast.AST) -> str:
        """What a name or a dotted name stands for, imports followed: `sp.run` is subprocess.run. "" when it can't be told."""
        got = []
        while isinstance(node, ast.Attribute):
            got.append(node.attr)
            node = node.value
        if not isinstance(node, ast.Name):
            return ""
        return ".".join([self.names.get(node.id, node.id), *reversed(got)])

    def is_type(self, node: ast.AST) -> bool:
        """Is this name only a type in a signature (nothing runs there)?"""
        at: ast.AST | None = node
        while at is not None:
            up = self.up.get(at)
            if isinstance(up, ast.arg | ast.AnnAssign) and up.annotation is at:
                return True
            if isinstance(up, ast.FunctionDef | ast.AsyncFunctionDef) and up.returns is at:
                return True
            at = up
        return False


@functools.cache
def source(path: Path) -> Source:
    return Source(path)


@functools.cache
def sources(*packages: str) -> tuple[Source, ...]:
    """Every module below these packages of meshpipeline (none given: all of it)."""
    tops = [ROOT / p.replace(".", "/") for p in packages] or [ROOT]
    return tuple(source(f) for t in tops for f in sorted(t.rglob("*.py")) if "__pycache__" not in f.parts)


#: a module that holds none of these words starts nothing (read as text first: the whole source is 1,000 files)
MAY_START = re.compile(r"subprocess|multiprocessing|concurrent|\bpty\b|\bos\b")


def _holding(words: re.Pattern[str], *packages: str) -> list[Source]:
    tops = [ROOT / p.replace(".", "/") for p in packages] or [ROOT]
    return [source(f) for t in tops for f in sorted(t.rglob("*.py")) if words.search(f.read_text(encoding="utf-8"))]


def starts(*packages: str) -> list[Place]:
    """Every place that names a way to start a process, called there or handed on to be called."""
    got = []
    for s in _holding(MAY_START, *packages):
        seen = set()
        for node in ast.walk(s.tree):
            if not isinstance(node, ast.Name | ast.Attribute) or isinstance(s.up.get(node), ast.Attribute):
                continue
            name = s.full(node)
            if isinstance(node.ctx, ast.Load) and STARTERS.match(name) and not s.is_type(node):
                at = Place(s.module, s.name_of(node), name, node.lineno)
                if at not in seen:
                    seen.add(at)
                    got.append(at)
    return got


# ------------------------------------------------------------------------------------------------- a failure swallowed
#: what a handler that does nothing about a failure is made of: a log line, a flag, an empty answer
LOGS = re.compile(r"^(logger|log|logging|warnings)\.|^(print|_log|contextlib\.suppress)$")


def round_it(s: Source, node: ast.AST) -> list[ast.ExceptHandler]:
    """The handlers that a failure of `node` reaches inside its own function, the nearest `try` first."""
    got: list[ast.ExceptHandler] = []
    at: ast.AST | None = node
    while at is not None and not isinstance(at, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        up = s.up.get(at)
        if isinstance(up, ast.Try) and any(at is x for x in up.body):
            got += up.handlers
        at = up
    return got


def _empty(node: ast.AST | None) -> bool:
    """None, False, 0, "" or an empty list, dict or set, or several of them: an answer that says nothing."""
    if node is None or (isinstance(node, ast.Constant) and not node.value):
        return True
    if isinstance(node, ast.List | ast.Tuple | ast.Set):
        return all(_empty(x) for x in node.elts)
    if isinstance(node, ast.Dict):
        return all(_empty(x) for x in node.values)
    return isinstance(node, ast.Call) and not node.args and not node.keywords and isinstance(node.func, ast.Name) \
        and node.func.id in ("dict", "list", "set", "tuple")


def swallows(s: Source, handler: ast.ExceptHandler) -> bool:
    """Whether a handler loses the failure: it raises nothing, hands the failure to nothing but a log, and says no word of it."""
    skip: set[ast.AST] = set()
    for node in ast.walk(ast.Module(body=handler.body, type_ignores=[])):
        if isinstance(node, ast.Call) and LOGS.match(s.full(node.func)):
            skip.update(ast.walk(node))
    for node in ast.walk(ast.Module(body=handler.body, type_ignores=[])):
        if node in skip:
            continue
        if isinstance(node, ast.Raise):
            return False
        if handler.name and isinstance(node, ast.Name) and node.id == handler.name and isinstance(node.ctx, ast.Load):
            return False
        # a sentence, or a fact with a value, given to something that is kept
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and " " in node.value.strip():
            return False
        if isinstance(node, ast.Return) and not _empty(node.value) and isinstance(node.value, ast.Call | ast.Dict):
            return False
        # a flag set, that the code after it reads (timed_out = True)
        if isinstance(node, ast.Assign) and not _empty(node.value):
            return False
    return True


# ------------------------------------------------------------------------------------------------- who calls whom
def stands_for(s: Source, node: ast.AST) -> str:
    """The full name of the function a name stands for, as far as the source says: an imported one, one of this module (also
    one defined inside the function round it), or a method of the class it is named in. "" when it can't be told."""
    full = s.full(node)
    if full.startswith("meshpipeline."):
        return full
    here = f"meshpipeline.{s.module}"
    if isinstance(node, ast.Name):
        scope = s.name_of(node).split(".")
        while scope:
            if ".".join([*scope, node.id]) in s.functions:
                return ".".join([here, *scope, node.id])
            scope.pop()
        return f"{here}.{node.id}" if node.id in s.functions else ""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in ("self", "cls"):
        return f"{here}.{s.name_of(node).split('.')[0]}.{node.attr}"
    return ""


def called(s: Source, call: ast.Call) -> list[str]:
    """What a call calls: the function itself, and any function handed on to be called (asyncio.to_thread(build, ...))."""
    handed = [a for a in (*call.args, *(k.value for k in call.keywords)) if isinstance(a, ast.Name | ast.Attribute)]
    return [n for n in (stands_for(s, x) for x in (call.func, *handed)) if n]


def _broad(handler: ast.ExceptHandler) -> bool:
    return handler.type is None or any(isinstance(n, ast.Name) and n.id in ("Exception", "BaseException")
                                       for n in ast.walk(handler.type))


def _module_of(full: str) -> str:
    """The last name of the module a function stands in (meshpipeline.engineer.routes.base.run_child: base)."""
    parts = full.split(".")[1:]
    while parts and not (ROOT.joinpath(*parts).with_suffix(".py").is_file() or ROOT.joinpath(*parts, "__init__.py").is_file()):
        parts.pop()
    return parts[-1] if parts else ""


def reached(runners: set[str], *packages: str) -> tuple[list[tuple[Source, ast.Call, str]], set[str]]:
    """Every call of these functions and of the functions a failure of theirs passes through on its way up (no `except
    Exception` round the call), and the names of all of them."""
    texts = {f: f.read_text(encoding="utf-8") for p in packages or ("",) for f in sorted((ROOT / p.replace(".", "/")).rglob("*.py"))}
    known: set[str] = set()
    new, got, seen = set(runners), [], set()
    while new:
        known |= new
        short = {n.rsplit(".", 1)[-1] for n in new}
        homes = {_module_of(n) for n in new}
        words = re.compile(r"\b(" + "|".join(map(re.escape, sorted(short))) + r")\b")
        home = re.compile(r"\b(" + "|".join(map(re.escape, sorted(homes))) + r")\b")
        up: set[str] = set()
        for f, text in texts.items():
            if not words.search(text) or not (home.search(text) or f.stem in homes):
                continue
            s = source(f)
            for node in s.calls:
                for name in called(s, node):
                    if name not in new or (id(node), name) in seen:
                        continue
                    seen.add((id(node), name))
                    got.append((s, node, name))
                    if not any(_broad(h) for h in round_it(s, node)):
                        up.add(f"meshpipeline.{s.module}.{s.name_of(node)}")
        new = up - known
    return got, known
