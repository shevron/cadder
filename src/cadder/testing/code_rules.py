"""Rules of cadder's CODING_STANDARDS.md §2 that no linter in the toolchain checks."""

import ast
from collections.abc import Iterable, Iterator
from pathlib import Path

#: The nodes that open a local scope.
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _module_names(tree: ast.Module) -> set[str]:
    """Imports, functions, classes and variables bound at module level (also under an ``if``)."""
    names: set[str] = set()
    statements = list(tree.body)
    for statement in statements:  # grows while walking into conditional blocks
        match statement:
            case ast.If(body=body, orelse=orelse):
                statements += [*body, *orelse]
            case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
                names |= {(alias.asname or alias.name).split(".")[0] for alias in aliases}
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                names.add(name)
            case ast.Assign(targets=targets):
                names |= {target.id for target in targets if isinstance(target, ast.Name)}
            case ast.AnnAssign(target=ast.Name(id=name)):
                names.add(name)
    return names


def _fixtures(tree: ast.Module) -> set[str]:
    """Pytest fixtures of the module: a test requests one by naming a parameter after it."""
    return {
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and any("fixture" in ast.unparse(d) for d in node.decorator_list)
    }


def shadowing(source: str) -> Iterator[tuple[int, str]]:
    """Line and name of each local or parameter in ``source`` that hides a module-level name."""
    tree = ast.parse(source)
    module_names, fixtures = _module_names(tree), _fixtures(tree)
    for scope in ast.walk(tree):
        if not isinstance(scope, SCOPES):
            continue
        declared_global = {name for node in ast.walk(scope) if isinstance(node, ast.Global) for name in node.names}
        for node in ast.walk(scope):
            match node:
                case ast.Name(id=name, ctx=ast.Store()) if name not in declared_global:
                    pass
                case ast.arg(arg=name) if name not in fixtures:
                    pass
                case _:
                    continue
            if name in module_names:
                yield node.lineno, name


def shadowing_offenders(root: Path, folders: Iterable[str]) -> list[str]:
    """``file:line name`` of every shadowing local in the Python files under ``folders``
    (relative to ``root``; missing folders are skipped), sorted."""
    return sorted(
        {
            f"{file.relative_to(root)}:{line} {name}"
            for folder in folders
            for file in (root / folder).rglob("*.py")
            for line, name in shadowing(file.read_text())
        }
    )
