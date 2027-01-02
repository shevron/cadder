"""The tests :mod:`cadder.testing.plugin` runs on a project: its printed parts are sane printable
solids that fit the bed, its cut parts are sane solids with a size for the cut list, their
handles and FEM specs agree with their geometry, its assemblies build, its design rules pass and
its code follows the rules no linter checks. Purchased parts and reference geometry are checked
for their handles only.

Each test names what it runs on by its parameter (``part``, ``assembly``, ``check``, ``region``,
``bonded``, ``bonded_region``, ``jointed``);
:func:`pytest_generate_tests` fills them in from the project's registries, and a test of parts
names the ones it checks in its name (:data:`PART_TESTS`).
"""

import json
import math
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest

from cadder.assembly import Assembly, AssemblyCheck, BondedCheck
from cadder.assembly.bonded import covering_checks, joint_labels
from cadder.bom import bom
from cadder.cad import union
from cadder.fem.joints import Surface, member_surfaces, place_joints
from cadder.layout import pack
from cadder.part import MaterialPart, Part
from cadder.project import Project
from cadder.regions import Region
from cadder.render import export_stls
from cadder.testing import (
    OVERLAP,
    bounding_box,
    flatten,
    handle_problems,
    shared_volumes,
    shell_count,
    volume,
)
from cadder.testing.code_rules import shadowing_offenders
from cadder.testing.plugin import PROJECT_KEY

if TYPE_CHECKING:
    from cadder.cad import Solid


def _regions(part: MaterialPart | BondedCheck) -> Iterator[tuple[str, Region]]:
    """Every region of a part's or bonded check's FEM spec, labeled for test ids."""
    spec = part.fem
    if spec is None:
        return
    for case in spec.load_cases:
        yield from ((f"{case.name}/load", load.region) for load in case.loads if hasattr(load, "region"))
    yield from ((f"support/{s.name}", s.region) for s in spec.supports)
    yield from ((f"limit/{limit.name}", limit.region) for limit in spec.displacement_limits)
    for body in spec.rigid_bodies:
        yield from ((f"rigid/{body.name}/{index}", seat) for index, seat in enumerate(body.seats, start=1))


#: Which parts a test of parts runs on, by a word in its name (the first that matches)
PART_TESTS: tuple[tuple[str, Callable[[Part], bool]], ...] = (
    ("handles", lambda part: bool(part.handles)),
    ("cut_part", lambda part: part.kind.cut),
    ("material_part", lambda part: isinstance(part, MaterialPart)),
    ("", lambda part: part.kind.printed),
)


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    """Parametrize each test over the project's parts, assemblies, assembly checks or FEM regions."""
    project = metafunc.config.stash[PROJECT_KEY]
    parts = project.parts()
    function = metafunc.function.__name__
    if "bonded_region" in metafunc.fixturenames:
        bonded = project.bonded_checks()
        metafunc.parametrize(
            ("bonded", "bonded_region"),
            [
                pytest.param(check, region, id=f"{name}-{label}")
                for name, check in bonded.items()
                for label, region in _regions(check)
            ],
        )
    elif "bonded" in metafunc.fixturenames:
        bonded = project.bonded_checks()
        metafunc.parametrize("bonded", list(bonded.values()), ids=list(bonded))
    if "jointed" in metafunc.fixturenames:
        checked: dict[str, MaterialPart | BondedCheck] = {**project.material_parts(), **project.bonded_checks()}
        names = [name for name, item in checked.items() if item.fem is not None and item.fem.joints]
        metafunc.parametrize("jointed", [checked[n] for n in names], ids=names)
    if "region" in metafunc.fixturenames:
        params = [
            pytest.param(part, region, id=f"{name}-{label}")
            for name, part in project.material_parts().items()
            for label, region in _regions(part)
        ]
        metafunc.parametrize(("part", "region"), params)
    elif "part" in metafunc.fixturenames:
        selected = next(test for word, test in PART_TESTS if word in function)
        names = [name for name, part in parts.items() if selected(part)]
        metafunc.parametrize("part", [parts[n] for n in names], ids=names)
    if "assembly" in metafunc.fixturenames:
        assemblies = project.assemblies()
        metafunc.parametrize("assembly", list(assemblies.values()), ids=list(assemblies))
    if "check" in metafunc.fixturenames:
        checks = project.assembly_checks()
        metafunc.parametrize("check", list(checks.values()), ids=list(checks))


def test_part_is_printable(part: Part) -> None:
    """A printed part: one piece with no enclosed voids, resting on the print bed, with real
    volume."""
    solid = part.print_solid()
    low, high = bounding_box(solid)
    assert shell_count(solid) == 1, "loose pieces or enclosed voids"
    assert low[2] == pytest.approx(0, abs=1e-6), "print face must lie on z = 0"
    assert 0 < volume(solid) <= math.prod(h - lo for lo, h in zip(low, high, strict=True)) + 1e-6


def test_part_fits_the_bed(part: Part, cadder_project: Project) -> None:
    """The printer can print it: ``cadder plates`` finds it a place on the bed."""
    layout = pack([(part, 1)], cadder_project.print_bed_mm, height=cadder_project.print_height_mm)
    assert layout.too_big == ()


def test_stl_export_writes_every_part(cadder_project: Project, tmp_path: Path) -> None:
    written = export_stls(cadder_project, out_dir=tmp_path, log=lambda _: None)
    expected = [f"{name}.stl" for name, part in cadder_project.parts().items() if part.kind.printed]
    assert sorted(path.name for path in written) == sorted(expected)
    assert all(path.stat().st_size > 0 for path in written)


def test_cut_part_is_one_piece_with_a_size(part: Part) -> None:
    """A part cut from stock or sheet: one piece with real volume, and a size on the cut list."""
    solid = part.print_solid()
    assert shell_count(solid) == 1, "loose pieces or enclosed voids"
    assert volume(solid) > 0
    piece = part.cut_piece()
    assert piece.length_mm > 0 and (piece.width_mm is None or piece.width_mm > 0)


def test_part_handles_sit_on_its_faces(part: Part) -> None:
    """Handles declared on a part follow cadder's convention and sit on its geometry."""
    assert handle_problems(part) == []


def test_material_part_is_registered_and_serializes(part: MaterialPart, cadder_project: Project) -> None:
    """Registered under its own name; its data is JSON; its FEM status is the one its fields give."""
    parts = cadder_project.parts()
    assert parts[part.name] is part
    data = json.loads(json.dumps(part.to_dict()))
    if not part.structural:
        assert data["fem_status"] == "not structural"
    elif part.mirror_of:
        mirrored = parts[part.mirror_of]
        assert isinstance(mirrored, MaterialPart) and mirrored.fem is not None, "mirror of a part with no FEM spec"
        assert data["fem_status"] == f"mirror of {part.mirror_of}"
    elif part.fem is None and part.name in covering_checks(list(cadder_project.bonded_checks().values())):
        assert data["fem_status"] == "missing"  # checked with the parts it is glued to
    else:
        assert data["fem_status"] == "specified", "a structural part needs an FEM spec (or a bonded check)"
        assert data["fem"]["load_cases"] and (data["fem"]["supports"] or data["fem"].get("joints"))


def test_fem_region_touches_the_part(part: MaterialPart, region: Region) -> None:
    """Every load, support and displacement-limit region reaches the part's material."""
    assert shared_volumes(part.analysis_geometry(), [region.solid()])[0] > OVERLAP


def test_fem_joints_fit_the_part(jointed: MaterialPart | BondedCheck) -> None:
    """Each joint of a FEM spec finds its face, its holes and room for its screws' heads, as the check will."""
    assert jointed.fem is not None
    solids = _placed(jointed) if isinstance(jointed, BondedCheck) else {jointed.name: jointed.analysis_geometry()}
    surfaces = member_surfaces({name: _surface(solid) for name, solid in solids.items()})
    assert place_joints(jointed.fem, jointed.analysis_handles(), surfaces)


def _surface(solid: Solid) -> Surface:
    points, faces = solid.mesh(triangulate=True)
    return np.asarray(points, dtype=np.float64), np.asarray(faces, dtype=np.int64)


def _placed(check: BondedCheck) -> dict[str, Solid]:
    """Each member's geometry, placed in the check's frame."""
    return {m.name: m.part.analysis_geometry().align(m.placement) for m in check.members}


def test_bonded_check_members_are_registered_and_bonds_touch_both(
    bonded: BondedCheck, cadder_project: Project
) -> None:
    """A bonded check's parts are the registered ones, its data is JSON, and each bond's region
    reaches both of the members it glues."""
    parts = cadder_project.parts()
    for part in bonded.parts():
        assert parts.get(part.name) == part, f"{part.name} is not the registered part"
    json.dumps(bonded.to_dict())
    placed = _placed(bonded)
    for bond, label in zip(bonded.bonds, joint_labels(bonded.bonds), strict=True):
        for member in (bond.first, bond.second):
            shared = shared_volumes(placed[member], [bond.region.solid()])[0]
            assert shared > OVERLAP, f"bond {label}: {member}"


def test_bonded_region_touches_a_member(bonded: BondedCheck, bonded_region: Region) -> None:
    """Every load, support and displacement-limit region of a bonded check reaches a member."""
    assert max(shared_volumes(bonded_region.solid(), list(_placed(bonded).values()))) > OVERLAP


def test_assembly_check_members_and_criteria_exist(check: AssemblyCheck, cadder_project: Project) -> None:
    """The parts an assembly check sums are registered, with the criteria it names."""
    parts = cadder_project.parts()
    for member in check.members:
        assert member in parts, member
    for limit in check.limits:
        for term in limit.terms:
            if term.part is None:
                continue
            part = parts[term.part]
            assert isinstance(part, MaterialPart), term.part
            base = parts[part.mirror_of or term.part]
            assert isinstance(base, MaterialPart) and base.fem is not None, f"{base.name} has no FEM spec"
            assert term.criterion in {lim.name for lim in base.fem.displacement_limits}, term.criterion


def test_assembly_builds(assembly: Assembly) -> None:
    assert volume(union(*flatten(assembly.solids()))) > 0


def test_assembly_bom_has_unique_part_numbers(assembly: Assembly) -> None:
    """Every listed part has a valid IPN, and no IPN is two different parts (C13)."""
    assert bom(assembly.model()).total >= 0


def test_design_checks_pass(cadder_project: Project) -> None:
    """The design rules hold, and the assemblies' checks find nothing (``cadder check``)."""
    rules = cadder_project.design_checks() if cadder_project.design_checks is not None else []
    failures = [message for passed, message in rules if not passed]
    assert [*failures, *cadder_project.assembly_problems()] == []


def test_no_local_name_shadows_a_module_level_name(cadder_project: Project) -> None:
    """In the project's sources and tests (CODING_STANDARDS.md §2)."""
    assert shadowing_offenders(cadder_project.root, [*cadder_project.source_dirs, "tests"]) == []
