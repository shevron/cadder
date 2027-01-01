"""cadder's pytest plugin: the generated tests run on a project, pass on a sound one and catch a
broken one."""

from pathlib import Path

import pytest

from cadder.cad import cube
from cadder.handles import Handle, handle
from cadder.part import Part
from cadder.testing.code_rules import shadowing, shadowing_offenders

pytest_plugins = ["pytester"]

FIXTURE = Path(__file__).parent / "fixture"

#: A project with one part floating above the print bed.
BROKEN_PROJECT = """
from pathlib import Path

from cadder.cad import cube

from cadder.part import Part
from cadder.project import Project

FLOATING = Part(name="floating", description="Above the bed", builder=lambda: cube(5).translate([0, 0, 1]))
PROJECT = Project(name="broken", spec="broken:PROJECT", root=Path(__file__).parent, parts=lambda: {"f": FLOATING})
"""


def run_on_fixture(pytester: pytest.Pytester, *args: str) -> pytest.RunResult:
    """pytest in an empty folder, rooted at the fixture project."""
    options = ("-c", str(FIXTURE / "pyproject.toml"), "--rootdir", str(FIXTURE), "-o", "pythonpath=src")
    return pytester.runpytest_subprocess(*options, "-p", "no:cacheprovider", *args)


def test_the_plugin_tests_the_fixture_project(pytester: pytest.Pytester) -> None:
    result = run_on_fixture(pytester, "-v")
    result.assert_outcomes(passed=41, skipped=2)  # the fixture has no assembly checks and no FEM joints
    result.stdout.fnmatch_lines(
        [
            "*cadder::test_part_is_printable?block? PASSED*",
            "*cadder::test_cut_part_is_one_piece_with_a_size?plate? PASSED*",
            "*cadder::test_part_handles_sit_on_its_faces?plate? PASSED*",
            "*cadder::test_material_part_is_registered_and_serializes?block? PASSED*",
            "*cadder::test_fem_region_touches_the_part?block-support/wall? PASSED*",
            "*cadder::test_bonded_check_members_are_registered_and_bonds_touch_both?glued_stack? PASSED*",
            "*cadder::test_bonded_region_touches_a_member?glued_stack-support/end? PASSED*",
            "*cadder::test_assembly_builds?stack? PASSED*",
            "*cadder::test_design_checks_pass PASSED*",
        ],
        consecutive=False,
    )


def test_printing_tests_leave_parts_that_are_not_printed_alone(pytester: pytest.Pytester) -> None:
    result = run_on_fixture(pytester, "-v", "-k", "printable or cut_part")
    result.stdout.no_fnmatch_line("*test_part_is_printable?plate?*")  # cut from sheet
    result.stdout.no_fnmatch_line("*test_part_is_printable?floor?*")  # reference geometry
    result.stdout.no_fnmatch_line("*test_cut_part_is_one_piece_with_a_size?floor?*")


def test_cadder_skip_turns_it_off(pytester: pytest.Pytester) -> None:
    assert run_on_fixture(pytester, "--cadder-skip").ret == pytest.ExitCode.NO_TESTS_COLLECTED


def test_a_run_of_named_test_files_leaves_it_out(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_one="def test_one():\n    pass\n")
    run_on_fixture(pytester, "test_one.py").assert_outcomes(passed=1)


def test_it_is_off_without_a_project(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_one="def test_one():\n    pass\n")
    pytester.runpytest_subprocess("-p", "no:cacheprovider").assert_outcomes(passed=1)


def test_it_catches_a_part_off_the_print_bed(pytester: pytest.Pytester) -> None:
    pytester.makepyprojecttoml(
        '[tool.cadder]\nproject = "broken:PROJECT"\n\n[tool.pytest.ini_options]\npythonpath = "."\n'
    )
    pytester.makepyfile(broken=BROKEN_PROJECT)
    result = pytester.runpytest_subprocess("-p", "no:cacheprovider")
    result.assert_outcomes(failed=1, passed=4, skipped=10)
    result.stdout.fnmatch_lines(["E * print face must lie on z = 0", "FAILED *cadder::test_part_is_printable?f?*"])


def test_a_missing_project_module_is_a_usage_error(pytester: pytest.Pytester) -> None:
    pytester.makepyprojecttoml('[tool.cadder]\nproject = "no_such_module:PROJECT"\n')
    result = pytester.runpytest_subprocess("-p", "no:cacheprovider")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*no_such_module*--cadder-skip*"])


def test_the_shadowing_scan_finds_a_hidden_name() -> None:
    source = "from os import path\n\ndef f():\n    path = 1\n    return path\n"
    assert list(shadowing(source)) == [(4, "path")]


def test_the_shadowing_scan_allows_fixtures_and_globals() -> None:
    source = (
        "import pytest\n\n@pytest.fixture\ndef tool():\n    return 1\n\n"
        "def test_it(tool):\n    global counter\n    counter = tool\n\ncounter = 0\n"
    )
    assert list(shadowing(source)) == []


def test_print_handles_are_in_the_output_orientation() -> None:
    part = Part(
        name="lying",
        description="Modeled standing, printed on its side",
        builder=lambda: cube([2, 2, 10]),
        handles={"top": Handle(handle([1, 1, 10]), "face")},
        print_pose=handle([0, 0, 0], [0, 90, 0]),
    )
    (top,) = part.print_handles("top")
    assert [row[3] for row in top[:3]] == pytest.approx([10, 1, -1])


def test_no_local_name_in_cadder_shadows_a_module_level_name() -> None:
    """cadder's own code follows the rule the plugin checks in projects (CODING_STANDARDS.md §2)."""
    assert shadowing_offenders(Path(__file__).parents[1], ["src", "tests", "freecad-addon"]) == []
