"""A project's registries given as ``"module:ATTRIBUTE"`` strings, and its materials beside a module."""

import dataclasses
from pathlib import Path

import pytest
from demo import project
from demo.materials import HERE, LIBRARY

from cadder.materials import MaterialLibrary
from cadder.project import Project


def test_string_registries_are_imported_when_read():
    assert project.PROJECT.parts() is project.PARTS
    assert project.PROJECT.assemblies() is project.ASSEMBLIES
    moved = dataclasses.replace(project.PROJECT, name="copy")
    assert moved.parts() is project.PARTS


def test_registries_take_functions_and_default_to_empty():
    demo = Project(name="d", spec="demo.project:PROJECT", root=Path(), parts=lambda: project.PARTS)
    assert demo.parts() is project.PARTS
    assert demo.assemblies() == {} and demo.assembly_checks() == {} and demo.freecad_assemblies() == {}


def test_a_project_needs_its_parts():
    with pytest.raises(TypeError, match="needs parts"):
        Project(name="d", spec="demo.project:PROJECT", root=Path())


def test_bad_registry_string_fails_when_read():
    demo = Project(name="d", spec="demo.project:PROJECT", root=Path(), parts="demo.project")
    with pytest.raises(ValueError, match="module:ATTRIBUTE"):
        demo.parts()


def test_material_library_beside_a_module():
    library = MaterialLibrary(HERE / "materials.toml", HERE / "profiles")
    assert (library.materials_file, library.profiles_dir) == (LIBRARY.materials_file, LIBRARY.profiles_dir)
    assert LIBRARY.profile().material in LIBRARY.material_names()
