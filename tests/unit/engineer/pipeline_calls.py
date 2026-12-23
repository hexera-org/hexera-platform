# Responsibility: Who starts a mesh, and how often, read from the source for the guard tests: every place that calls a route's
#   build, what leads there, and which functions start the build again after a first start (found path by path, with ast).
# Boundaries: reads only (pipeline_source reads the files). What is allowed stands in the tests, not here.
from __future__ import annotations

import ast
import functools
from collections.abc import Callable, Iterator
from typing import Any

from tests.unit.engineer.pipeline_source import ROOT, Place, Source, source, sources

ROUTES = "engineer.routes"
FULL = f"meshpipeline.{ROUTES}"
#: where a route's build may be called from: everything that runs with or round a run
AROUND = ("engineer", "engines", "application", "agents", "pipeline", "runtime", "adapters", "api")


# ------------------------------------------------------------------------------------------------- who calls a build
def _of_a_route(s: Source, node: ast.Attribute) -> bool:
    """Whether this `x.build` can be a route's: x is no imported module or class (one of the routes' own modules is), and
    what it is called with has room for a run folder, a build's name and the commands."""
    if s.module.startswith(ROUTES) or isinstance(node.value, ast.Name) and node.value.id == "self":
        return False                        # (inside a route: built_twice reads those; self is no route out here)
    name = s.full(node.value)
    if name.split(".")[0] == "meshpipeline" and not name.startswith(FULL):
        return False
    call = s.up.get(node)
    if isinstance(call, ast.Call) and call.func is node:
        return len(call.args) + len(call.keywords) >= 3
    return True                             # (handed on, to be called elsewhere: asyncio.to_thread(route.build, ...))


@functools.cache
def _around(word: str) -> tuple[Source, ...]:
    """The modules round a run whose text has this word (the others need no reading)."""
    files = [f for top in AROUND for f in sorted((ROOT / top).rglob("*.py"))]
    return tuple(source(f) for f in files if word in f.read_text(encoding="utf-8"))


@functools.cache
def route_builds() -> tuple[Place, ...]:
    """Every place outside the routes that calls a route's build, or hands it on to be called."""
    return tuple(Place(s.module, s.name_of(n), f"{ast.unparse(n)}(...)", n.lineno) for s in _around(".build")
                 for n in ast.walk(s.tree)
                 if isinstance(n, ast.Attribute) and n.attr == "build" and isinstance(n.ctx, ast.Load) and _of_a_route(s, n))


@functools.cache
def _named(module: str) -> dict[str, list[tuple[str, int]]]:
    """{a name: [(the function that uses it, line)]} in one module; a method is written with its dot (self.x -> .x)."""
    s, got = at(module), {}
    for n in ast.walk(s.tree):
        name = "." + n.attr if isinstance(n, ast.Attribute) else n.id if isinstance(n, ast.Name) else ""
        if name and isinstance(n.ctx, ast.Load):
            got.setdefault(name, []).append((s.name_of(n), n.lineno))
    return got


def at(module: str) -> Source:
    path = ROOT / (module.replace(".", "/") + ".py")
    return source(path if path.exists() else path.with_suffix("") / "__init__.py")


def callers(module: str, function: str) -> list[Place]:
    """Who calls this function or method in its own module."""
    outer, _, name = function.rpartition(".")
    method = any(isinstance(n, ast.ClassDef) and n.name == outer for n in at(module).tree.body)
    return [Place(module, f, name, line) for f, line in _named(module).get("." + name if method else name, [])
            if f != function and not f.startswith(function + ".")]


def ways_to(module: str, function: str) -> list[tuple[str, ...]]:
    """Every way to this function through its module, first caller first, up to one nobody in the module calls."""
    out: list[tuple[str, ...]] = []

    def up(way: tuple[str, ...]) -> None:
        before = list(dict.fromkeys(c.function for c in callers(module, way[0])))
        if not before:
            out.append(way)
        for b in before:
            if b not in way:
                up((b, *way))
    up((function,))
    return out


def turns() -> list[Place]:
    """Every place that starts a build turn of a session (EngineerSession.turn)."""
    return [Place(s.module, s.name_of(n), ast.unparse(n), n.lineno) for s in _around(".turn(") for n in ast.walk(s.tree)
            if isinstance(n, ast.Attribute) and n.attr == "turn" and isinstance(n.ctx, ast.Load)
            and isinstance(n.value, ast.Name) and n.value.id != "self" and isinstance(s.up.get(n), ast.Call)
            and _is_session(s, n.value.id, n)]


def _is_session(s: Source, name: str, node: ast.AST) -> bool:
    fn = s.functions.get(s.name_of(node))
    return any(isinstance(a, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in a.targets)
               and isinstance(a.value, ast.Call) and s.full(a.value.func).endswith("EngineerSession")
               for a in ast.walk(fn or s.tree))


# ------------------------------------------------------------------------------------------------- built twice in one build
#: a path never needs more than this to be wrong
TWICE = 2
Way = tuple[int | None, int | None, int | None, int | None]       # starts on the paths that go on, return, break, continue


def _most(*n: int | None) -> int | None:
    known = [x for x in n if x is not None]
    return max(known) if known else None


def _after(a: int | None, b: int | None) -> int | None:
    return None if a is None or b is None else min(TWICE, a + b)


def starts_a_build(s: Source, call: ast.Call) -> bool:
    """A child program or the mesh machine started to make a mesh: run_child of a route's module whose first word is no other
    work (scene, plan, measure), or the flow meshers' run_case."""
    name = s.full(call.func).split(".")[-1]
    if name == "run_case":
        return True
    if name != "run_child" or len(call.args) < 2:
        return False
    module, words = _value(s, call.args[0]), call.args[1]
    first = words.elts[0] if isinstance(words, ast.List | ast.Tuple) and words.elts else None
    word = first.value if isinstance(first, ast.Constant) else None
    return (module is None or module.startswith(FULL)) and word in (None, "build")


def _value(s: Source, node: ast.AST) -> str | None:
    """A module's own constant by its name, None when it is not one."""
    if isinstance(node, ast.Constant):
        return str(node.value)
    if isinstance(node, ast.Name):
        for a in s.tree.body:
            if isinstance(a, ast.Assign) and any(isinstance(t, ast.Name) and t.id == node.id for t in a.targets) \
                    and isinstance(a.value, ast.Constant):
                return str(a.value.value)
    return None


class Builds:
    """Counts the starts of one kind (`is_start`) on every path through a function, and through what it calls. `twice`: the
    functions with a path that starts it a second time, each with the lines of its starts."""

    def __init__(self, is_start: Callable[[Source, ast.Call], bool] = starts_a_build) -> None:
        self.is_start, self.twice = is_start, {}
        self.known: dict[tuple, int] = {}

    # ---- what a name stands for
    def _class(self, s: Source, name: str) -> tuple[Source, ast.ClassDef] | None:
        for n in s.tree.body:
            if isinstance(n, ast.ClassDef) and n.name == name:
                return s, n
        full = s.names.get(name, name)
        if full.startswith(FULL) and full.count(".") > FULL.count("."):
            module, _, cls = full.rpartition(".")
            return self._class(at(module.removeprefix("meshpipeline.")), cls) if cls else None
        return None

    def order(self, s: Source, name: str) -> list[tuple[Source, ast.ClassDef]]:
        """The class and the ones it is made from, in Python's own order (each before what it is made from)."""
        got = self._class(s, name)
        if got is None:
            return []
        out = [got]
        rows = [self.order(got[0], b.id) for b in got[1].bases if isinstance(b, ast.Name)]
        rows = [r for r in rows if r]
        while rows:
            head = next(r[0] for r in rows if not any(r[0][1] is x[1] for o in rows for x in o[1:]))
            out.append(head)
            rows = [k for r in rows if (k := [x for x in r if x[1] is not head[1]])]
        return out

    def _method(self, order: list, name: str, after: ast.ClassDef | None = None):
        if after is not None:
            order_from = next((i + 1 for i, (_s, c) in enumerate(order) if c is after), 0)
        else:
            order_from = 0
        for s, c in order[order_from:]:
            for n in c.body:
                if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n.name == name:
                    return s, n, c
        return None

    def _found(self, s: Source, func: ast.AST, here: ast.ClassDef | None, order: list, env: dict):
        if isinstance(func, ast.Name):
            if func.id in env:
                return env[func.id]
            for n in s.tree.body:
                if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n.name == func.id:
                    return s, n, None
            return self._elsewhere(s.full(func))
        if isinstance(func, ast.Attribute):
            v = func.value
            if isinstance(v, ast.Name) and v.id in ("self", "cls", "route") and order:
                return self._method(order, func.attr)
            if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id == "super" and order:
                return self._method(order, func.attr, after=here)
            return self._elsewhere(s.full(func))
        return None

    @staticmethod
    def _elsewhere(full: str):
        if not full.startswith("meshpipeline.engineer."):
            return None
        module, _, name = full.rpartition(".")
        path = ROOT / (module.removeprefix("meshpipeline.").replace(".", "/") + ".py")
        if not path.exists():
            return None
        there = source(path)
        node = there.functions.get(name)
        return (there, node, None) if node is not None else None

    # ---- counting
    def function(self, s: Source, node: Any, here: ast.ClassDef | None, order: list, env: dict | None = None) -> int:
        """1 when a path through it starts one, 0 when none does; a path that starts two is kept in `twice`."""
        env = dict(env or {})
        key = (s.module, s.name_of(node), order[0][1].name if order else "", tuple(sorted((k, id(v[1])) for k, v in env.items())))
        if key in self.known:
            return self.known[key]
        self.known[key] = 0                         # (a function that calls itself starts nothing by that alone)
        inner = {n.name: (s, n, here) for n in node.body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)}
        walk = _Paths(self, s, here, order, {**env, **inner})
        most = _most(*walk.block(node.body)) or 0
        if most >= TWICE:
            self.twice.setdefault((s.module, s.name_of(node)), Place(
                s.module, s.name_of(node), "starts at line " + ", ".join(map(str, sorted(walk.lines))), node.lineno))
        self.known[key] = min(1, most)
        return self.known[key]

    def none_first(self, got: tuple) -> bool:
        """Whether a function says None only before it has started anything: whoever builds on None builds instead of it, not again."""
        s, fn, cls = got
        walk, name = _Paths(self, s, cls, [], {}), s.name_of(fn)
        ends = walk.block(fn.body)[0] is None
        bare = [n.lineno for n in ast.walk(fn) if isinstance(n, ast.Return) and s.name_of(n) == name
                and (n.value is None or isinstance(n.value, ast.Constant) and n.value.value is None)]
        return ends and bool(bare) and bool(walk.lines) and max(bare) < min(walk.lines)


class _Paths:
    def __init__(self, b: Builds, s: Source, here: Any, order: list, env: dict) -> None:
        self.b, self.s, self.here, self.order, self.env = b, s, here, order, env
        self.lines: set[int] = set()

    def expr(self, node: ast.AST | None) -> int:
        if node is None or isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            return 0
        if isinstance(node, ast.Lambda):
            return self.expr(node.body)             # (counted once, where it is written)
        if isinstance(node, ast.IfExp):
            return min(TWICE, self.expr(node.test) + max(self.expr(node.body), self.expr(node.orelse)))
        if isinstance(node, ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp):
            return TWICE if any(self.expr(c) for c in ast.iter_child_nodes(node)) else 0
        n = sum(self.expr(c) for c in ast.iter_child_nodes(node))
        if isinstance(node, ast.Call):
            n += self.call(node)
        return min(TWICE, n)

    def call(self, node: ast.Call) -> int:
        if self.b.is_start(self.s, node):
            self.lines.add(node.lineno)
            return 1
        handed = [(i, got) for i, a in enumerate(node.args) if isinstance(a, ast.Name | ast.Attribute)
                  and (got := self.b._found(self.s, a, self.here, self.order, self.env)) is not None]
        got = self.b._found(self.s, node.func, self.here, self.order, self.env)
        if got is None:
            n = max([self._go(g) for _i, g in handed], default=0)      # (handed on, and called there)
        else:
            s, fn, cls = got
            names = [a.arg for a in [*fn.args.posonlyargs, *fn.args.args]]
            skip = 1 if names[:1] in (["self"], ["cls"]) else 0
            env = {names[i + skip]: g for i, g in handed if i + skip < len(names)}
            mine = cls is not None or any(isinstance(a, ast.Name) and a.id == "self" for a in node.args[:1])
            nested = isinstance(node.func, ast.Name) and node.func.id in self.env
            n = self.b.function(s, fn, cls, self.order if mine or nested else [], {**(self.env if nested else {}), **env})
        if n:
            self.lines.add(node.lineno)
        return n

    def _go(self, got: tuple) -> int:
        s, fn, cls = got
        return self.b.function(s, fn, cls, self.order if cls is not None else [], {})

    def block(self, body: list[ast.stmt]) -> Way:
        on: int | None = 0
        ret = brk = cont = None
        done = False
        for st, after in zip(body, [*body[1:], None], strict=False):
            if on is None:
                break
            if done:                                # (counted with the one before it)
                done = False
                continue
            done = self._instead(st, after)
            f, r, b, c = self._either(0, self.one(st), self.one(after)) if done and after is not None else self.one(st)
            ret, brk, cont = _most(ret, _after(on, r)), _most(brk, _after(on, b)), _most(cont, _after(on, c))
            on = _after(on, f)
        return on, ret, brk, cont

    def _instead(self, st: ast.stmt, after: ast.stmt | None) -> bool:
        """`r = ask(...)` and then a build only where r is None, when `ask` says None before it starts anything (none_first)."""
        if not (isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name)) or after is None:
            return False
        name, asked = st.targets[0].id, st.value
        if isinstance(asked, ast.IfExp) and ast.unparse(asked.orelse) == "None":
            asked = asked.body
        if isinstance(after, ast.If):
            only = ast.unparse(after.test) == f"{name} is None"
        else:
            only = isinstance(after, ast.Assign) and ast.unparse(after).startswith(f"{name} = {name} or ")
        got = self.b._found(self.s, asked.func, self.here, self.order, self.env) if only and isinstance(asked, ast.Call) else None
        return got is not None and self.b.none_first(got)

    def one(self, st: ast.stmt) -> Way:
        if isinstance(st, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            return 0, None, None, None
        if isinstance(st, ast.Return | ast.Raise):
            return None, sum(self.expr(c) for c in ast.iter_child_nodes(st)), None, None
        if isinstance(st, ast.Break):
            return None, None, 0, None
        if isinstance(st, ast.Continue):
            return None, None, None, 0
        if isinstance(st, ast.If):
            return self._either(self.expr(st.test), self.block(st.body), self.block(st.orelse))
        if isinstance(st, ast.Match):
            return self._either(self.expr(st.subject), *[self.block(c.body) for c in st.cases], (0, None, None, None))
        if isinstance(st, ast.For | ast.AsyncFor | ast.While):
            head = self.expr(st.iter if not isinstance(st, ast.While) else st.test)
            f, r, b, c = self.block(st.body)
            round_ = _most(f, c) or 0               # (starts of a round that is followed by another round)
            many = TWICE if round_ else 0
            after = _most(many, _after(many, b))
            f2, r2, b2, c2 = self.block(st.orelse)
            return (_after(_after(head, after), f2), _most(_after(_after(head, many), r), r2), b2, c2)
        if isinstance(st, ast.With | ast.AsyncWith):
            return self._either(min(TWICE, sum(self.expr(i.context_expr) for i in st.items)), self.block(st.body))
        if isinstance(st, ast.Try):
            body = self.block([*st.body, *st.orelse])
            most = _most(*body) or 0                # (it may fail after any of its starts)
            ways = [body, *[tuple(_after(most, x) for x in self.block(h.body)) for h in st.handlers]]
            f, r, b, c = (_most(*[w[i] for w in ways]) for i in range(4))
            last = self.block(st.finalbody)
            return tuple(_after(x, last[0]) for x in (f, r, b, c))     # type: ignore[return-value]
        return min(TWICE, sum(self.expr(c) for c in ast.iter_child_nodes(st))), None, None, None

    @staticmethod
    def _either(before: int, *ways: Way) -> Way:
        return tuple(_after(before, _most(*[w[i] for w in ways])) for i in range(4))     # type: ignore[return-value]


def route_classes() -> Iterator[tuple[Source, str]]:
    """Every class of the routes that has a build, its own or one it is made from."""
    b = Builds()
    for s in sources(ROUTES):
        for n in s.tree.body:
            if isinstance(n, ast.ClassDef) and b._method(b.order(s, n.name), "build") is not None:
                yield s, n.name


def built_twice() -> dict[tuple[str, str], tuple[Place, set[str]]]:
    """{(module, function): (the place, the routes it belongs to)}: every function of a route with a path that starts the
    build a second time in one build()."""
    got: dict[tuple[str, str], tuple[Place, set[str]]] = {}
    for s, name in route_classes():
        b = Builds()
        order = b.order(s, name)
        there, node, cls = b._method(order, "build")
        b.function(there, node, cls, order)
        for key, place in b.twice.items():
            got.setdefault(key, (place, set()))[1].add(name)
    return got


# ------------------------------------------------------------------------------------------------- made again inside the mesher's own program
def _fills(dim: int) -> Callable[[Source, ast.Call], bool]:
    """gmsh asked for a mesh of this dimension, or of one only known when it runs."""
    def is_start(_s: Source, call: ast.Call) -> bool:
        if not isinstance(call.func, ast.Attribute) or not ast.unparse(call.func).endswith("mesh.generate") or not call.args:
            return False
        return not isinstance(call.args[0], ast.Constant) or call.args[0].value == dim
    return is_start


def programs() -> dict[str, int]:
    """{a route's module whose own program meshes with gmsh: the dimension of what it makes}, from its `_build`."""
    out = {}
    for s in sources(ROUTES):
        if "_build" not in s.functions:
            continue
        for dim in (3, 2):
            if Builds(_fills(dim)).function(s, s.functions["_build"], None, []):
                out[s.module] = dim
                break
    return out


def made_again(module: str, dim: int) -> dict[tuple[str, str], Place]:
    """The functions of one such program with a path that makes the mesh of that dimension twice."""
    s, b = at(module), Builds(_fills(dim))
    b.function(s, s.functions["_build"], None, [])
    return b.twice


def rounds(module: str, dim: int) -> list[tuple[int, int | None, bool]]:
    """The loops of a program's `_build` that make the whole mesh in each round: (line, the most rounds it can make, whether
    another round is written into the build's notes)."""
    s, out = at(module), []
    for n in ast.walk(s.functions["_build"]):
        if not isinstance(n, ast.For | ast.While):
            continue
        walk = _Paths(Builds(_fills(dim)), s, None, [], {})
        if not _most(*walk.block(n.body)):
            continue
        def notes(among: ast.AST) -> list[ast.Call]:
            return [c for c in ast.walk(among) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == "append"
                    and "notes" in ast.unparse(c.func.value)]
        # (told in the round itself, or written down there and put into the notes after it)
        kept = {ast.unparse(t) for st in n.body for a in ast.walk(st) if isinstance(a, ast.Assign) for t in a.targets
                if isinstance(t, ast.Subscript)}
        told = any(notes(st) for st in n.body) or any(ast.unparse(a) in kept for c in notes(s.functions["_build"])
                                                      if c.lineno > n.lineno for a in c.args)
        out.append((n.lineno, _length(s, n.iter, s.functions["_build"]) if isinstance(n, ast.For) else None, told))
    return out


def _length(s: Source, node: ast.AST, fn: ast.AST | None = None) -> int | None:
    """The most rounds a `range(...)` of whole numbers makes, None when the source does not say."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "range" and len(node.args) == 1:
        return _length(s, node.args[0], fn)
    if isinstance(node, ast.IfExp):
        a, b = _length(s, node.body, fn), _length(s, node.orelse, fn)
        return None if a is None or b is None else max(a, b)
    v = _value(s, node)
    if v is None and fn is not None and isinstance(node, ast.Name):         # (a name set in the function itself, whichever way it is set)
        most = [_length(s, a.value) for a in ast.walk(fn) if isinstance(a, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == node.id for t in a.targets)]
        return None if not most or None in most else max(m for m in most if m is not None)
    return int(v) if v is not None and v.isdigit() else None
