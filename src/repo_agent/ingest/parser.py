"""Python AST extraction for function, class, import, and call metadata."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Symbol:
    file: str
    kind: str
    name: str
    signature: str
    docstring: str
    start_line: int
    end_line: int
    bases: tuple[str, ...] = ()


@dataclass(frozen=True)
class CallSite:
    file: str
    caller: str
    callee: str
    line: int


@dataclass(frozen=True)
class ParsedFile:
    path: str
    symbols: tuple[Symbol, ...]
    imports: tuple[str, ...]
    calls: tuple[CallSite, ...]


def parse_file(path: Path, root: Path | None = None) -> ParsedFile:
    """Parse one Python file using the standard AST parser."""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    file_name = path.relative_to(root).as_posix() if root else path.as_posix()
    symbols: list[Symbol] = []
    imports: list[str] = []
    calls: list[CallSite] = []

    class Visitor(ast.NodeVisitor):
        scope: list[str]

        def __init__(self) -> None:
            self.scope = []

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            symbols.append(Symbol(file_name, "class", ".".join([*self.scope, node.name]), "class",
                                  ast.get_docstring(node) or "", node.lineno,
                                  node.end_lineno or node.lineno, tuple(ast.unparse(base) for base in node.bases)))
            self.scope.append(node.name)
            self.generic_visit(node)
            self.scope.pop()

        def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
            args = ast.unparse(node.args)
            name = ".".join([*self.scope, node.name])
            symbols.append(Symbol(file_name, "function", name, f"{node.name}({args})", ast.get_docstring(node) or "", node.lineno, node.end_lineno or node.lineno))
            self.scope.append(node.name)
            self.generic_visit(node)
            self.scope.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Import(self, node: ast.Import) -> None:
            imports.extend(alias.name for alias in node.names)

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            imports.append("." * node.level + (node.module or ""))

        def visit_Call(self, node: ast.Call) -> None:
            func = node.func
            callee = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            if callee:
                calls.append(CallSite(file_name, ".".join(self.scope), callee, node.lineno))
            self.generic_visit(node)

    Visitor().visit(tree)
    return ParsedFile(file_name, tuple(symbols), tuple(imports), tuple(calls))


def parse_repository(root: Path) -> list[ParsedFile]:
    """Parse Python files while excluding common generated and vendor directories."""
    ignored = {".git", ".venv", "venv", "build", "dist", "node_modules", "__pycache__"}
    return [parse_file(path, root) for path in root.rglob("*.py") if not ignored.intersection(path.parts)]
