"""Meshing an STL: gmsh, gmsh after collapsing needle triangles, fTetWild where both fail."""

import dataclasses
import math
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
from demo.project import LIBRARY

import cadder.fem.mesh
from cadder.cad import cube, cylinder, export
from cadder.fem.mesh import (
    ATTEMPTS,
    GMSH,
    TETWILD,
    WALL_ANGLE_DEG,
    Mesh,
    SizeField,
    check_mesh,
    mesh_stl,
    quadratic_mesh,
    read_msh,
)
from cadder.fem.runner import RunOptions, analyze
from cadder.fem.stl import CleanStl, clean_stl, collapse_needles, longest_wall_facet, read_triangles
from cadder.hardware import round_tube_section
from cadder.hardware.stock import along_x
from cadder.part import DisplacementLimit, FemSpec, Force, LoadCase, MaterialPart, Support
from cadder.regions import Box
from cadder.testing.plugin import needs_solvers
from test_fem import H, L, W, beam_part, expected_tip

if TYPE_CHECKING:
    from cadder.cad import Solid

WIDTH, WALL_Y, PLATE = 20.0, 12.0, 4.0
#: The radius and facet count of a tangent cove that gmsh fails on (one of each three it is
#: given: a needle triangle where the cove meets the plate)
COVE_RADIUS, COVE_FACETS = 3.0, 24


def cove_block() -> Solid:
    """A wall on a plate with a tangent cove (a concave fillet) where they meet."""
    plate = cube([WIDTH, 30, PLATE])
    wall = cube([WIDTH, 6, 16]).translate([0, WALL_Y, 0])
    corner = cube([WIDTH, COVE_RADIUS + 0.01, COVE_RADIUS + 0.01]).translate([0, WALL_Y - COVE_RADIUS, PLATE - 0.01])
    cove = (
        cylinder(r=COVE_RADIUS, h=WIDTH + 2, sides=COVE_FACETS)
        .rotate([0, 90, 0])
        .translate([-1, WALL_Y - COVE_RADIUS, PLATE + COVE_RADIUS])
    )
    return plate | wall | (corner - cove)


@pytest.fixture
def cove_stl(tmp_path: Path) -> CleanStl:
    raw = tmp_path / "cove_raw.stl"
    export(cove_block(), str(raw))
    return clean_stl(raw, tmp_path / "cove.stl")


def boundary_volume(mesh: Mesh) -> float:
    """The volume the boundary faces enclose (divergence theorem): equals the mesh's only if
    every face normal points out."""
    return sum(f.area * float(np.dot(f.normal, f.centroid)) for f in mesh.faces) / 3


def test_collapsing_needles_keeps_the_shape(cove_stl, tmp_path):
    collapsed = collapse_needles(cove_stl.path, tmp_path / "collapsed.stl")
    assert collapsed.triangles < cove_stl.triangles
    assert collapsed.volume_mm3 == pytest.approx(cove_stl.volume_mm3, rel=1e-4)
    assert np.array(collapsed.bbox) == pytest.approx(np.array(cove_stl.bbox), abs=1e-3)


@needs_solvers
def test_ftetwild_meshes_to_the_size_field_with_outward_faces(cove_stl, tmp_path):
    near, far = 1.0, 2.5
    fine_box = ((-1.0, -1.0, -1.0), (WIDTH + 1, 8.0, PLATE + 1))
    field = SizeField(near, far, (fine_box,), transition=3 * near)
    tetwild_only = next(i for i, attempt in enumerate(ATTEMPTS) if attempt.mesher == TETWILD)
    mesh = mesh_stl(cove_stl.path, field, tmp_path, "coarse", tetwild_only)

    assert mesh.mesher == TETWILD
    assert mesh.min_tet_volume() > 0
    assert mesh.volume() == pytest.approx(cove_stl.volume_mm3, rel=2e-3)
    assert boundary_volume(mesh) == pytest.approx(mesh.volume(), rel=1e-9)
    centroids = np.array([f.centroid for f in mesh.faces])
    in_box = np.all((centroids > fine_box[0]) & (centroids < fine_box[1]), axis=1)
    areas = np.array([f.area for f in mesh.faces])
    assert areas[in_box].mean() < areas[~in_box].mean() / 2  # finer where the box asks
    written = read_msh(tmp_path / "coarse.msh", near)
    assert len(written.tets) == len(mesh.tets)
    assert written.volume() == pytest.approx(mesh.volume())
    assert not list(tmp_path.glob("__tracked_surface*"))


def test_quadratic_tetrahedra_have_their_mid_edge_nodes_in_calculix_order():
    points = np.array([(0.0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)])
    mesh = quadratic_mesh(points, np.array([[0, 2, 1, 3]], dtype=np.int32), 1.0)  # inside out

    tet = mesh.tets[0]
    assert mesh.min_tet_volume() == pytest.approx(1 / 6)
    corners = [np.array(mesh.nodes[n]) for n in tet[:4]]
    for mid, (i, j) in zip(tet[4:], ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)), strict=True):
        assert mesh.nodes[mid] == pytest.approx(tuple((corners[i] + corners[j]) / 2))
    assert len(mesh.faces) == 4
    assert boundary_volume(mesh) == pytest.approx(1 / 6)


def test_a_mesh_is_equal_only_to_itself_and_says_its_size():
    points = np.array([(0.0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)])
    one, other = (quadratic_mesh(points, np.array([[0, 1, 2, 3]], dtype=np.int32), 1.0) for _ in range(2))

    assert one.nodes == other.nodes and one != other  # no comparing every node
    assert len({one, other}) == 2
    assert repr(one) == "Mesh(10 nodes, 1 tets, 4 faces, size 1)"


@needs_solvers
def test_a_beam_meshed_by_ftetwild_bends_as_theory_says_and_the_result_says_how_it_was_meshed(tmp_path, monkeypatch):
    def gmsh_fails(*_: object) -> Mesh:
        raise RuntimeError("gmsh failed (test)")

    monkeypatch.setattr(cadder.fem.mesh, "_mesh_gmsh", gmsh_fails)
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    part = beam_part((0, 0, 1))
    result = analyze(part, tmp_path, RunOptions(size=2.5, refine="never", graded=False), lambda _: None, stl)

    properties = part.effective_properties()
    tip = next(c for c in result.criteria if c.name == "tip")
    assert tip.value == pytest.approx(
        expected_tip(properties["e_transverse_mpa"], properties["g_axial_mpa"]), rel=0.05
    )
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    assert result.mesh["mesher"] == TETWILD
    assert any("fTetWild" in note for note in result.notes)
    assert (tmp_path / "beam" / "final.msh").is_file()


@needs_solvers
def test_a_part_gmsh_meshes_says_so_without_a_note(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    result = analyze(beam_part((0, 0, 1)), tmp_path, RunOptions(size=4.0, graded=False), lambda _: None, stl)
    assert result.mesh["mesher"] == GMSH
    assert not any("meshed by" in note for note in result.notes)


#: A round tube (outer diameter, wall) and its length, much longer than its elements.
TUBE_DIA, TUBE_WALL, TUBE_LENGTH = 48.3, 2.6, 1000.0
TUBE_LOAD_N = 100.0


def tube_part() -> MaterialPart:
    """A steel tube along x as a cantilever, fixed at x = 0, pushed down at the free end."""
    radius = TUBE_DIA / 2 + 1
    wall, end = (
        Box((x - 0.5, -radius, -radius), (x + 0.5, radius, radius), facing=(side, 0, 0))
        for x, side in ((0, -1), (TUBE_LENGTH, 1))
    )
    return MaterialPart(
        name="tube",
        description="test tube",
        builder=lambda: along_x(round_tube_section(TUBE_DIA, TUBE_WALL), TUBE_LENGTH),
        material=LIBRARY.material("steel"),
        material_axis=(0, 0, 1),
        fem=FemSpec(
            load_cases=(LoadCase("tip", "", (Force(end, (0, 0, -TUBE_LOAD_N)),), "test"),),
            supports=(Support("wall", wall, ""),),
            displacement_limits=(DisplacementLimit("tip", dataclasses.replace(end, facing=None), 5.0, (0, 0, 1)),),
        ),
    )


@needs_solvers
def test_a_long_round_tube_is_meshed_to_size_and_bends_as_theory_says(tmp_path):
    """gmsh left the wall of a long tube in facets as long as the tube, or failed on it."""
    size, part, stl = 12.5, tube_part(), tmp_path / "tube.stl"
    export(part.solid(), str(stl))
    result = analyze(part, tmp_path, RunOptions(size=size, refine="never", graded=False), lambda _: None, stl)

    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    assert result.mesh["mesher"] == GMSH
    mesh = read_msh(tmp_path / "tube" / "final.msh", size)
    assert mesh.oversize_share(2 * size) == 0
    steel = LIBRARY.material("steel")
    modulus, shear_modulus = steel.e_transverse_mpa, steel.e_transverse_mpa / (2 + 2 * steel.nu_transverse)
    inner = TUBE_DIA - 2 * TUBE_WALL
    inertia, area = math.pi / 64 * (TUBE_DIA**4 - inner**4), math.pi / 4 * (TUBE_DIA**2 - inner**2)
    bending = TUBE_LOAD_N * TUBE_LENGTH**3 / (3 * modulus * inertia)
    shear = TUBE_LOAD_N * TUBE_LENGTH / (0.5 * shear_modulus * area)  # a thin ring's shear factor
    tip = next(c for c in result.criteria if c.name == "tip")
    assert tip.value == pytest.approx(bending + shear, rel=0.03)


def test_a_mesh_that_lost_the_part_or_ignores_the_size_is_rejected():
    points = np.array([(0.0, 0, 0), (100, 0, 0), (0, 1, 0), (0, 0, 1)])
    mesh = quadratic_mesh(points, np.array([[0, 1, 2, 3]], dtype=np.int32), 1.0)
    volume = mesh.volume()

    check_mesh(mesh, volume, SizeField(100, 100))
    with pytest.raises(RuntimeError, match="volume is -99%"):
        check_mesh(mesh, 100 * volume, SizeField(100, 100))
    with pytest.raises(RuntimeError, match="100% of the mesh"):
        check_mesh(mesh, volume, SizeField(1, 2))


def test_the_longest_facet_of_a_curved_wall_is_a_tubes_length_and_nothing_on_a_box(tmp_path):
    lengths = {}
    for name, solid in (("tube", tube_part().solid()), ("box", cube([TUBE_LENGTH, 20, 10]))):
        export(solid, str(tmp_path / f"{name}.stl"))
        lengths[name] = longest_wall_facet(*read_triangles(tmp_path / f"{name}.stl"), WALL_ANGLE_DEG)
    assert lengths["tube"] == pytest.approx(TUBE_LENGTH, rel=1e-3)
    assert lengths["box"] == 0
