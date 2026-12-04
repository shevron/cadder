"""cadder's pytest plugin: the tests every cadder project wants, generated from its registries.

pytest loads it in every environment that has cadder installed (the ``pytest11`` entry point).
It is active when the ``pyproject.toml`` at or above pytest's root directory names a project
(``[tool.cadder] project``); ``--cadder-skip`` turns it off. The tests themselves are in
:mod:`cadder.testing.project_tests`; they join a run that collects the default test paths (no
paths on the command line), shown as ``cadder::test_…``.
"""

from pathlib import Path

import pytest

from cadder.project import Project, find_spec, load_project
from cadder.tools import tools_available

#: Marks a test that runs the mesher and the FEM solver: skipped where they are not installed.
needs_solvers = pytest.mark.skipif(not tools_available(), reason="gmsh and CalculiX not installed")

PROJECT_KEY = pytest.StashKey[Project]()
TESTS = Path(__file__).with_name("project_tests.py")


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("cadder")
    group.addoption(
        "--cadder-skip", action="store_true", help="don't run cadder's generated tests of the project's registries"
    )


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("cadder_skip"):
        return
    spec = find_spec(config.rootpath)
    if spec is None:
        return
    try:
        config.stash[PROJECT_KEY] = load_project(spec)
    except ImportError as error:
        raise pytest.UsageError(
            f"cadder: can't load the project {spec} ([tool.cadder] project): {error}. Install its package or "
            "put its source folder on pytest's pythonpath; --cadder-skip turns cadder's tests off."
        ) from error


@pytest.hookimpl(tryfirst=True)  # before the -k and -m selection, which runs on the whole list
def pytest_collection_modifyitems(session: pytest.Session, config: pytest.Config, items: list[pytest.Item]) -> None:
    if PROJECT_KEY not in config.stash or config.args_source is pytest.Config.ArgsSource.ARGS:
        return
    module = pytest.Module.from_parent(session, path=TESTS, nodeid="cadder")
    items.extend(item for item in session.genitems(module) if isinstance(item, pytest.Item))


@pytest.fixture
def cadder_project(request: pytest.FixtureRequest) -> Project:
    """The project the plugin tests (from ``[tool.cadder] project``)."""
    return request.config.stash[PROJECT_KEY]
