"""No circular imports: two modules never need each other at run time (CODING_STANDARDS.md §2).

An import inside a function counts too: it hides a cycle, it does not break it. Imports under
``if TYPE_CHECKING:`` don't count: they never run.
"""

import ast
from collections.abc import Iterator, Mapping
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

ROOT = Path(__file__).parents[1]


def _modules(folder: Path) -> dict[str, Path]:
    """The modules below ``folder`` by dotted name (a package by its ``__init__.py``)."""
    found = {}
    for path in folder.rglob("*.py"):
        parts = path.relative_to(folder).with_suffix("").parts
        found[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return found


def _running(node: ast.AST) -> Iterator[ast.AST]:
    """``node`` and everything below it, without the ``if TYPE_CHECKING:`` blocks."""
    yield node
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.If) and "TYPE_CHECKING" in ast.unparse(child.test):
            for other in child.orelse:
                yield from _running(other)
        else:
            yield from _running(child)


def _imported(source: str) -> Iterator[str]:
    """What ``source`` may import: ``from a import b`` gives ``a.b``, then ``a``."""
    for node in _running(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0 and node.module is not None, "relative import"
            for alias in node.names:
                yield f"{node.module}.{alias.name}"
                yield node.module


def _cycle(sources: Mapping[str, str]) -> list[str]:
    """The modules of one import cycle among ``sources`` (source code by module name), or none."""
    graph: dict[str, set[str]] = {}
    for name, source in sources.items():
        graph[name] = set()
        previous = ""
        for target in _imported(source):
            # ``from package import module`` needs the module, not the names in the package's __init__
            if (
                target in sources
                and target != name
                and not (previous in sources and previous.startswith(f"{target}."))
            ):
                graph[name].add(target)
            previous = target
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as error:
        return list(error.args[1])
    return []


def test_the_scan_finds_cycles_hidden_in_functions_and_allows_type_checking() -> None:
    first = "from pkg import second\n"
    hidden = "def run():\n    from pkg.first import thing\n"
    typed = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pkg.first import Thing\n"
    package = "from pkg.first import thing\n"
    assert set(_cycle({"pkg": package, "pkg.first": first, "pkg.second": hidden})) == {"pkg.first", "pkg.second"}
    assert _cycle({"pkg": package, "pkg.first": first, "pkg.second": typed}) == []


def test_no_circular_imports() -> None:
    paths = _modules(ROOT / "src") | _modules(ROOT / "freecad-addon" / "CPSK")
    assert len(paths) > 100
    cycle = _cycle({name: path.read_text() for name, path in paths.items()})
    assert not cycle, f"circular import: {' → '.join(cycle)}"
