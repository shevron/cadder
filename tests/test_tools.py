"""Finding the FEM tools: an explicit CalculiX wins, then cadder's own, then PATH, then FreeCAD."""

import pytest

from cadder.tools import find_ccx


def _executable(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


@pytest.fixture
def no_tools(tmp_path, monkeypatch):
    """No CalculiX anywhere: empty tools folder, FreeCAD folder and PATH."""
    monkeypatch.delenv("CADDER_CCX", raising=False)
    monkeypatch.setenv("CADDER_TOOLS_DIR", str(tmp_path / "tools"))
    monkeypatch.setenv("CADDER_FREECAD_BIN_DIR", str(tmp_path / "freecad"))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    return tmp_path


def test_ccx_is_found_in_order_of_preference(no_tools, monkeypatch):
    with pytest.raises(RuntimeError, match="fem-setup"):
        find_ccx()
    freecad = _executable(no_tools / "freecad" / "ccx")
    assert find_ccx() == freecad
    _executable(no_tools / "bin" / "ccx_2.9")
    newest = _executable(no_tools / "bin" / "ccx_2.23")
    assert find_ccx() == newest
    installed = _executable(no_tools / "tools" / "calculix" / "bin" / "ccx")
    assert find_ccx() == installed
    own = _executable(no_tools / "elsewhere" / "ccx")
    monkeypatch.setenv("CADDER_CCX", str(own))
    assert find_ccx() == own


def test_a_missing_explicit_ccx_is_an_error(no_tools, monkeypatch):
    _executable(no_tools / "freecad" / "ccx")
    monkeypatch.setenv("CADDER_CCX", str(no_tools / "nowhere" / "ccx"))
    with pytest.raises(RuntimeError, match="CADDER_CCX"):
        find_ccx()


def test_fem_setup_runs_outside_any_project(no_tools, monkeypatch):
    import cadder.fem.install
    from cadder.cli import main

    installed = []
    monkeypatch.setattr(cadder.fem.install, "install_calculix", lambda force, log: installed.append(force))
    monkeypatch.chdir(no_tools)  # no pyproject.toml here or above
    monkeypatch.setattr("sys.argv", ["cadder", "fem-setup", "--force"])
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == 0
    assert installed == [True]
