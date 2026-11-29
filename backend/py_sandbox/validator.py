"""Static checks on user code. First layer only: an AST allow-list is not a security boundary.

The same checks run again inside the child before anything executes. They exist to give the user
fast, line-numbered feedback and to shrink what the runtime layers have to stop.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field

from .policy import (
    ALLOWED_MODULES,
    BANNED_NAMES,
    MAX_AST_DEPTH,
    MAX_AST_NODES,
    MAX_SOURCE_BYTES,
    attr_banned,
    import_allowed,
)


class PythonValidationError(Exception):
    """Raised for code the static check rejects. `message` is safe to show; `line` is the line in the user's code (or None)."""
    def __init__(self, message: str, line: int | None = None):
        super().__init__(message)
        self.message = message
        self.line = line


@dataclass
class Validated:
    """The accepted syntax tree plus the allow-listed modules the code imports."""
    tree: ast.Module
    imports: set[str] = field(default_factory=set)  # allow-listed modules the code imports


_FORBIDDEN_NODES: dict[type, str] = {
    ast.ClassDef: "class definitions are not available",
    ast.AsyncFunctionDef: "async code is not available",
    ast.AsyncFor: "async code is not available",
    ast.AsyncWith: "async code is not available",
    ast.Await: "async code is not available",
    ast.Yield: "generators are not available (generator expressions are fine)",
    ast.YieldFrom: "generators are not available (generator expressions are fine)",
    ast.Match: "match statements are not available",
    ast.TypeAlias: "type aliases are not available",
}
for _name in ("TemplateStr", "Interpolation", "TypeVar", "ParamSpec", "TypeVarTuple"):
    _node = getattr(ast, _name, None)
    if _node is not None:
        _FORBIDDEN_NODES[_node] = "this syntax is not available"



def _fail(node: ast.AST | None, message: str) -> PythonValidationError:
    return PythonValidationError(message, getattr(node, "lineno", None))


def _depth_ok(tree: ast.AST) -> None:
    stack = [(tree, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_AST_DEPTH:
            raise _fail(node, f"code is nested too deeply (limit {MAX_AST_DEPTH} levels)")
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))


def _check_import(node: ast.Import | ast.ImportFrom, found: set[str]) -> None:
    if isinstance(node, ast.Import):
        for alias in node.names:
            if not import_allowed(alias.name):
                raise _fail(node, f"import of '{alias.name}' is not allowed")
            found.add(alias.name)
        return
    if node.level or not node.module:
        raise _fail(node, "relative imports are not allowed")
    names = [a.name for a in node.names]
    if "*" in names:
        raise _fail(node, "'from ... import *' is not allowed")
    if not import_allowed(node.module, names):
        raise _fail(node, f"import from '{node.module}' is not allowed")
    for name in names:
        if attr_banned(name):
            raise _fail(node, f"'{name}' is not available")
    if node.module in ALLOWED_MODULES:
        found.add(node.module)
    else:
        found.update(f"{node.module}.{n}" for n in names)


def validate(source: str) -> Validated:
    """Parse and check ``source``. Raises ``PythonValidationError`` with a line number when known."""
    if not isinstance(source, str):
        raise PythonValidationError("code must be text")
    if len(source.encode("utf-8", "replace")) > MAX_SOURCE_BYTES:
        raise PythonValidationError(f"code is too long (limit {MAX_SOURCE_BYTES // 1000} KB)")
    if "\x00" in source:
        raise PythonValidationError("code contains a null character")
    try:
        tree = ast.parse(source, filename="<user>", mode="exec")
    except SyntaxError as exc:
        raise PythonValidationError(f"SyntaxError: {exc.msg}", exc.lineno) from None
    except (RecursionError, MemoryError, ValueError, OverflowError):
        raise PythonValidationError("code could not be parsed (too deeply nested or malformed)") from None

    _depth_ok(tree)
    imports: set[str] = set()
    count = 0
    for node in ast.walk(tree):
        count += 1
        if count > MAX_AST_NODES:
            raise PythonValidationError("code is too large (too many expressions)")
        forbidden = _FORBIDDEN_NODES.get(type(node))
        if forbidden:
            raise _fail(node, forbidden)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            _check_import(node, imports)
        elif isinstance(node, ast.Attribute):
            if attr_banned(node.attr):
                raise _fail(node, f"attribute '{node.attr}' is not available")
        elif isinstance(node, ast.Name):
            if node.id in BANNED_NAMES or node.id.startswith("__"):
                raise _fail(node, f"'{node.id}' is not available")
        elif isinstance(node, ast.arg):
            if node.arg.startswith("__"):
                raise _fail(node, f"argument name '{node.arg}' is not available")
        elif isinstance(node, ast.keyword):
            if node.arg and node.arg.startswith("__"):
                raise _fail(node, f"argument name '{node.arg}' is not available")
        elif isinstance(node, ast.FunctionDef):
            if node.name.startswith("__") or node.name in BANNED_NAMES:
                raise _fail(node, f"function name '{node.name}' is not available")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:
                if name in BANNED_NAMES or name.startswith("__"):
                    raise _fail(node, f"'{name}' is not available")
        elif isinstance(node, ast.ExceptHandler):
            if node.name and node.name.startswith("__"):
                raise _fail(node, f"'{node.name}' is not available")
    return Validated(tree=tree, imports=imports)
