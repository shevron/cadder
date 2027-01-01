"""The mesh layer of the OpenCASCADE backend (``cadder.cad._mesh``): bodies, skins, colors, errors."""

import math
from types import SimpleNamespace

import manifold3d
import numpy as np
import pytest

pytest.importorskip("build123d")

from cadder.cad import BooleanError, _mesh, _occt

RED = (1.0, 0.0, 0.0, 1.0)
BLUE = (0.0, 0.0, 1.0, 1.0)

#: The corners and the 12 triangles (outward) of a unit cube
CUBE_POINTS = np.array([[x, y, z] for x in (0.0, 1.0) for y in (0.0, 1.0) for z in (0.0, 1.0)])
CUBE_TRIANGLES = np.array(
    [
        *[(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1)],
        *[(2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)],
    ]
)


def box(size: float, at: float = 0.0, colors: tuple[_mesh.RGBA | None, ...] | None = None) -> _mesh.Body:
    """A cube of edge ``size`` from ``(at, 0, 0)``, in one color (``None``: uncolored) per triangle pair."""
    points = CUBE_POINTS * size + [at, 0, 0]
    chosen = colors or (None,) * len(CUBE_TRIANGLES)
    return _mesh.from_triangles(points, CUBE_TRIANGLES, chosen)


def test_a_closed_mesh_is_a_body_with_its_colors() -> None:
    body = box(2, colors=(RED,) * 6 + (BLUE,) * 6)
    assert body.volume == pytest.approx(8)
    points, triangles, colors = body.arrays()
    assert len(points) == 8 and len(triangles) == 12
    assert colors == [RED] * 6 + [BLUE] * 6  # the order and colors given, however manifold3d sorts them


def test_a_mesh_with_a_hole_is_a_boolean_error() -> None:
    with pytest.raises(BooleanError, match="not a closed surface"):
        _mesh.from_triangles(CUBE_POINTS, CUBE_TRIANGLES[:-1], [None] * (len(CUBE_TRIANGLES) - 1))


def test_no_triangles_are_an_empty_body() -> None:
    body = _mesh.from_triangles(np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64), [])
    assert body.volume == 0
    assert _mesh.boolean(_mesh.UNION, [body, box(1)], 0.01).volume == pytest.approx(1)


def test_a_boolean_keeps_each_operands_colors() -> None:
    both = _mesh.boolean(_mesh.UNION, [box(1, colors=(RED,) * 12), box(1, at=3, colors=(BLUE,) * 12)], 0.01)
    colors = set(both.arrays()[2])
    assert colors == {RED, BLUE}
    assert both.volume == pytest.approx(2)


def test_a_boolean_that_manifold3d_rejects_is_a_boolean_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class Failed:
        def status(self) -> manifold3d.Error:
            return manifold3d.Error.NotManifold

    bodies = [box(1), box(1, at=0.5)]
    fake = SimpleNamespace(**{**vars(manifold3d), "Manifold": SimpleNamespace(batch_boolean=lambda *_: Failed())})
    monkeypatch.setattr(_mesh, "manifold3d", fake)
    with pytest.raises(BooleanError, match="failed"):
        _mesh.boolean(_mesh.UNION, bodies, 0.01)


def test_painted_gives_every_face_one_color() -> None:
    body = _mesh.painted(box(1, colors=(RED,) * 6 + (BLUE,) * 6), BLUE)
    assert set(body.arrays()[2]) == {BLUE}
    assert body.volume == pytest.approx(1)


def test_a_moved_body_is_snapped_to_the_grid() -> None:
    matrix = np.eye(4)
    matrix[0, 3] = 10 / 3
    moved = _mesh.transformed(box(1), matrix)
    x = np.unique(moved.arrays()[0][:, 0])
    assert np.array_equal(x, np.round(x, _mesh.SNAP_DECIMALS))
    assert x[0] == pytest.approx(10 / 3, abs=1e-9)


def test_without_skins_drops_thin_pieces_and_keeps_thick_ones() -> None:
    thick = manifold3d.Manifold.cube([2, 2, 2])
    skin = manifold3d.Manifold.cube([10, 10, 0.001]).translate([5, 0, 0])  # 0.001 mm thick: not material
    both = manifold3d.Manifold.batch_boolean([thick, skin], _mesh.UNION)
    kept = _mesh.without_skins(both, 0.01)
    assert kept.volume() == pytest.approx(8)
    assert _mesh.without_skins(thick, 0.01).volume() == pytest.approx(8)  # nothing to drop: as it was
    assert _mesh.without_skins(manifold3d.Manifold(), 0.01).is_empty()
    assert _mesh.without_skins(skin, 0.01).is_empty()  # all of it a skin


def test_without_skins_drops_a_thin_cavity() -> None:
    block = manifold3d.Manifold.cube([10, 10, 10])
    gap = manifold3d.Manifold.cube([4, 4, 0.001]).translate([3, 3, 5])
    hollow = block - gap
    assert hollow.volume() < 1000
    assert _mesh.without_skins(hollow, 0.01).volume() == pytest.approx(1000, rel=1e-4)


class _NoDecompose:
    """A manifold that fails if it is split into pieces (everything else is the manifold's own)."""

    def __init__(self, solid: manifold3d.Manifold) -> None:
        self._solid = solid

    def __getattr__(self, name: str) -> object:
        if name == "decompose":
            raise AssertionError("the pieces of a solid are found on its triangles, not by splitting it")
        return getattr(self._solid, name)


def test_without_skins_does_not_split_the_solid_into_manifolds() -> None:
    """Splitting a big union into pieces took seconds; the pieces are told apart on the triangles."""
    cubes = [manifold3d.Manifold.cube([2, 2, 2]).translate([5 * i, 0, 0]) for i in range(40)]
    skin = manifold3d.Manifold.cube([1, 1, 0.001]).translate([0, 50, 0])
    clean = manifold3d.Manifold.batch_boolean(cubes, _mesh.UNION)
    unchanged = _NoDecompose(clean)
    assert _mesh.without_skins(unchanged, 0.01) is unchanged  # handed back as it was
    skinned = _mesh.without_skins(_NoDecompose(manifold3d.Manifold.batch_boolean([*cubes, skin], _mesh.UNION)), 0.01)
    assert skinned.volume() == pytest.approx(40 * 8)
    assert len(skinned.decompose()) == 40


def test_without_skins_keeps_the_colors_of_what_is_left() -> None:
    red = box(2, colors=(RED,) * 12)
    blue = box(2, at=10, colors=(BLUE,) * 12)
    skin = manifold3d.Manifold.cube([1, 1, 0.001]).translate([0, 50, 0])
    together = manifold3d.Manifold.batch_boolean([red.solid, blue.solid, skin], _mesh.UNION)
    cleaned = _mesh.without_skins(together, 0.01)
    mesh = cleaned.to_mesh64()
    colors = {**red.colors, **blue.colors}
    found = {colors[original] for original in np.asarray(mesh.run_original_id).tolist() if original in colors}
    assert found == {RED, BLUE}
    assert cleaned.volume() == pytest.approx(16)


def test_a_plain_mesh_is_made_without_the_per_triangle_colors() -> None:
    """A color per triangle is a list of tens of thousands of entries; volumes and bounds do not need it."""
    body = _mesh.boolean(_mesh.UNION, [box(2, colors=(RED,) * 12), box(2, at=1)], 0.01)
    points, faces = _occt.Solid._composite(body, (), lambda built: built[0]).mesh()
    assert len(faces) == len(body.geometry()[1]) and len(points) == len(body.geometry()[0])
    assert body._triangle_colors is None
    assert len(body.arrays()[2]) == len(faces)
    assert {color for color in body.arrays()[2] if color} == {RED}


def test_a_hull_is_the_convex_hull_of_the_vertices() -> None:
    hulled = _mesh.hull([box(1), box(1, at=4)])
    assert hulled.volume == pytest.approx(5)  # a 5 x 1 x 1 bar


def test_a_leaf_that_cannot_be_meshed_without_holes_is_a_runtime_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Not a ``BooleanError``: no boolean is involved."""
    solid = _occt.cube([2, 2, 2])
    open_mesh = (CUBE_POINTS, CUBE_TRIANGLES[:-1], list(range(len(CUBE_TRIANGLES) - 1)))
    monkeypatch.setattr(_occt, "_triangulate", lambda *args, **kwargs: open_mesh)
    with pytest.raises(RuntimeError, match="without holes") as raised:
        _occt._closed_mesh(solid.shape)
    assert not isinstance(raised.value, BooleanError)
    assert math.isclose(solid.volume, 8)


def test_a_union_cleans_only_the_operands_that_meet_and_keeps_the_others_as_they_are() -> None:
    near = [box(2), box(2, at=1.5, colors=(RED,) * 12)]  # overlap
    far = [box(1, at=10), box(1, at=20, colors=(BLUE,) * 12)]
    bodies = [*near, *far]
    cleaned = _mesh.boolean(_mesh.UNION, bodies, _mesh.MESH_TOLERANCE)
    assert _mesh._touching_groups(bodies, _mesh.MESH_TOLERANCE) == [[0, 1], [2], [3]]
    assert cleaned.volume == pytest.approx(3.5 * 2 * 2 + 1 + 1)
    assert (
        cleaned.solid.num_vert()
        == manifold3d.Manifold.batch_boolean([b.solid for b in bodies], _mesh.UNION).num_vert()
    )
    assert set(cleaned.colors.values()) == {RED, BLUE}


def test_a_union_of_overlapping_operands_beside_a_far_one_has_the_volume_of_the_whole() -> None:
    sliver = box(1, at=0.5)  # overlaps the first cube
    bodies = [box(1), sliver, box(1, at=30)]
    assert _mesh.boolean(_mesh.UNION, bodies, _mesh.MESH_TOLERANCE).volume == pytest.approx(1.5 + 1)
