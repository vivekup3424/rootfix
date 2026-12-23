"""Symbols, references and HTTP edges of the Python files in a checkout.

Static and name-based (ast only, nothing is imported or run):
- symbols: functions, classes, methods, nested functions, module-level variables
- refs: names that resolve to a module-level symbol of the same module or to an
  imported repo symbol (`from orders import clients` ... `clients.reserve()`);
  `self.m()` resolves within the class; a method call on any other object
  resolves only if exactly one class in the repo has a method of that name and
  the name isn't one a builtin type also has (close, get, ...)
- routes: FastAPI-style `@app.post("/charge")` decorators
- client calls: `http.post(f"{PAYMENTS_URL}/charge", ...)`; the service is named
  by the `<SERVICE>_URL` variable, a convention of the target repo
"""

import ast
import io
import re
from pathlib import Path

from .model import ClientCall, Code, Ref, Route, Symbol, service_of

VERBS = {"get", "post", "put", "patch", "delete"}
# Method names too generic to resolve by name alone: x.close() is rarely ours.
BUILTIN_METHODS = {n for t in (str, bytes, dict, list, set, tuple, int, float, object, io.IOBase, Exception)
                   for n in dir(t)}
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache"}


def py_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if not SKIP_DIRS & set(p.relative_to(root).parts))


def norm_path(path: str) -> str:
    """/orders/{order_id} and /orders/{} are the same endpoint."""
    return re.sub(r"\{[^}]*\}", "{}", path) or "/"


class Module:
    def __init__(self, root: Path, path: Path):
        self.rel = path.relative_to(root).as_posix()
        self.tree = ast.parse(path.read_text(), filename=self.rel)
        self.symbols: dict[str, Symbol] = {}     # qualified name -> symbol
        self.imports: dict[str, tuple[str, str | None]] = {}  # local name -> (module, attr)

    def add(self, name: str, kind: str, node: ast.AST, parent: str = "", start: int | None = None) -> Symbol:
        s = Symbol(f"{self.rel}::{name}", self.rel, name, kind, start or node.lineno, node.end_lineno, parent)
        self.symbols[name] = s
        return s


def _def_start(node: ast.AST) -> int:
    decorators = getattr(node, "decorator_list", [])
    return min([node.lineno] + [d.lineno for d in decorators])


def _collect(mod: Module) -> None:
    """Pass 1: declare symbols and record imports."""
    def visit_def(node: ast.AST, prefix: str, parent: str, in_class: bool) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            s = mod.add(prefix + node.name, "method" if in_class else "function", node, parent, _def_start(node))
            for child in ast.walk(node):
                if child is not node and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    if _enclosing_def(node, child) is node:
                        visit_def(child, s.name + ".", s.id, False)
        elif isinstance(node, ast.ClassDef):
            s = mod.add(prefix + node.name, "class", node, parent, _def_start(node))
            for child in node.body:
                visit_def(child, s.name + ".", s.id, True)

    for node in mod.tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            visit_def(node, "", "", False)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                for name in ([t] if isinstance(t, ast.Name) else t.elts if isinstance(t, ast.Tuple) else []):
                    if isinstance(name, ast.Name):
                        mod.add(name.id, "var", node)
        elif isinstance(node, ast.Import):
            for a in node.names:
                mod.imports[a.asname or a.name.split(".")[0]] = (a.name, None)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for a in node.names:
                mod.imports[a.asname or a.name] = (node.module, a.name)


def _enclosing_def(top: ast.AST, target: ast.AST) -> ast.AST | None:
    """The nearest def/class inside top (or top itself) that contains target."""
    found = None

    def walk(node: ast.AST, owner: ast.AST) -> None:
        nonlocal found
        for child in ast.iter_child_nodes(node):
            if child is target:
                found = owner
                return
            walk(child, child if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else owner)

    walk(top, top)
    return found


def _locals(fn: ast.AST) -> set[str]:
    """Names bound inside a function: parameters and assignment targets."""
    names: set[str] = set()
    args = fn.args
    for a in args.posonlyargs + args.args + args.kwonlyargs + [x for x in (args.vararg, args.kwarg) if x]:
        names.add(a.arg)
    for node in ast.walk(fn):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
    return names


def extract(root: Path) -> Code:
    root = Path(root)
    mods: dict[str, Module] = {}
    for path in py_files(root):
        try:
            m = Module(root, path)
        except SyntaxError:
            continue
        _collect(m)
        mods[m.rel] = m

    def module_file(dotted: str) -> str | None:
        base = dotted.replace(".", "/")
        return next((c for c in (base + ".py", base + "/__init__.py") if c in mods), None)

    methods: dict[str, list[Symbol]] = {}
    for m in mods.values():
        for s in m.symbols.values():
            if s.kind == "method":
                methods.setdefault(s.name.rsplit(".", 1)[-1], []).append(s)

    code = Code()
    seen: set[Ref] = set()

    def ref(src: Symbol, dst: Symbol | None, kind: str) -> None:
        if dst is None or dst.id == src.id:
            return
        if dst.kind not in ("function", "method"):
            kind = "uses"
        r = Ref(src.id, dst.id, kind)
        if r not in seen and Ref(src.id, dst.id, "calls") not in seen:
            seen.add(r)
            code.refs.append(r)

    def resolve_name(m: Module, name: str) -> Symbol | None:
        if name in m.symbols:
            return m.symbols[name]
        if name in m.imports:
            module, attr = m.imports[name]
            f = module_file(module)
            if f and attr:
                return mods[f].symbols.get(attr)
        return None

    def resolve_attr(m: Module, node: ast.Attribute) -> Symbol | None:
        """`clients.reserve` where `clients` is an imported repo module."""
        if isinstance(node.value, ast.Name) and node.value.id in m.imports:
            module, attr = m.imports[node.value.id]
            f = module_file(f"{module}.{attr}" if attr else module)
            if f:
                return mods[f].symbols.get(node.attr)
        return None

    def scan(m: Module, src: Symbol, body: list[ast.AST], local: set[str], own_defs: set[ast.AST]) -> None:
        """Record what the statements in body reference, not descending into nested defs."""
        stack = list(body)
        while stack:
            node = stack.pop()
            if node in own_defs:
                continue
            if isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Name) and fn.id not in local:
                    ref(src, resolve_name(m, fn.id), "calls")
                elif isinstance(fn, ast.Attribute):
                    target = resolve_attr(m, fn)
                    if target is None and isinstance(fn.value, ast.Name) and fn.value.id == "self" and src.parent:
                        target = m.symbols.get(src.parent.split("::")[1] + "." + fn.attr)
                    elif (target is None and len(methods.get(fn.attr, [])) == 1 and fn.attr not in BUILTIN_METHODS
                          and not _is_module(m, fn.value)):
                        target = methods[fn.attr][0]
                    ref(src, target, "calls")
                    call = _client_call(node)
                    if call:
                        code.client_calls.append(ClientCall(src.id, *call))
            elif isinstance(node, ast.Attribute):
                ref(src, resolve_attr(m, node), "uses")
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id not in local:
                ref(src, resolve_name(m, node.id), "uses")
            stack.extend(ast.iter_child_nodes(node))

    def _is_module(m: Module, value: ast.AST) -> bool:
        return isinstance(value, ast.Name) and value.id in m.imports

    def walk_def(m: Module, node: ast.AST, prefix: str, outer_local: set[str]) -> None:
        sym = m.symbols[prefix + node.name]
        nested = [c for c in ast.walk(node) if c is not node
                  and isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                  and _enclosing_def(node, c) is node]
        if isinstance(node, ast.ClassDef):
            scan(m, sym, node.bases + [c for c in node.body if c not in nested], set(), set(nested))
            for c in nested:
                walk_def(m, c, sym.name + ".", set())
            return
        local = _locals(node) | {c.name for c in nested}
        for dec in node.decorator_list:
            route = _route(dec)
            if route:
                code.routes.append(Route(sym.id, service_of(m.rel), *route))
        scan(m, sym, node.body + node.args.defaults, local, set(nested))
        for c in nested:  # a nested def is called by name from its parent
            if any(isinstance(n, ast.Name) and n.id == c.name for n in ast.walk(node)):
                ref(sym, m.symbols.get(sym.name + "." + c.name), "calls")
            walk_def(m, c, sym.name + ".", local)

    for m in mods.values():
        code.symbols += m.symbols.values()
        for node in m.tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                walk_def(m, node, "", set())
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    for name in ([t] if isinstance(t, ast.Name) else t.elts if isinstance(t, ast.Tuple) else []):
                        if isinstance(name, ast.Name):
                            scan(m, m.symbols[name.id], [node.value], set(), set())
    return code


def _route(dec: ast.AST) -> tuple[str, str] | None:
    """@app.post("/charge") -> ("POST", "/charge")"""
    if (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr in VERBS and dec.args
            and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str)
            and dec.args[0].value.startswith("/")):
        return dec.func.attr.upper(), norm_path(dec.args[0].value)
    return None


def _client_call(call: ast.Call) -> tuple[str, str, str] | None:
    """http.post(f"{PAYMENTS_URL}/charge") -> ("payments", "POST", "/charge")"""
    if not (call.func.attr in VERBS and call.args and isinstance(call.args[0], ast.JoinedStr)):
        return None
    parts = call.args[0].values
    head = parts[0]
    if not (isinstance(head, ast.FormattedValue) and isinstance(head.value, ast.Name) and head.value.id.endswith("_URL")):
        return None
    path = "".join(p.value if isinstance(p, ast.Constant) else "{}" for p in parts[1:])
    return head.value.id[:-len("_URL")].lower(), call.func.attr.upper(), norm_path(path)
