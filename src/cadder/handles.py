"""Handles: named frames where things connect to a part, and the maths of connecting them.

A :class:`Handle` is a 4×4 frame plus what may connect to it (kind, size, symmetry). Parts and
assemblies declare their handles as data (:attr:`cadder.component.Component.handles`); placing
one part against another mates two handles (:func:`mate_placement`).

**Convention.** A handle sits on a contact face; its z axis is the face's outward normal
(pointing away from the material) and its x axis sets the clocking. Mating two handles puts the
faces together: the origins coincide, the z axes are opposite and the x axes aligned.

Handles set on solids as matrix attributes (:func:`set_handles`, :func:`get_handle`) follow the
solid through transforms; they are how parts declared handles before
:class:`~cadder.component.Component`, and stay until every project has moved over. PythonSCAD
merges the attributes of all operands of a boolean, and ``multmatrix`` fails on a solid with
non-matrix attributes (``solid.align(matrix)`` does the same and works).
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from cadder.types import Matrix, Vec3

if TYPE_CHECKING:
    from pythonscad import Solid

#: Kinds of axial connections (screws, holes, nuts, washers, bearings, bores, shafts): any two
#: of them connect when their sizes match. Other kinds connect only to the same kind.
AXIAL_KINDS = frozenset(
    {
        "screw_seat",
        "countersunk_seat",
        "screw_tip",
        "hole",
        "countersink",
        "threaded_hole",
        "nut",
        "nut_trap",
        "washer",
        "bearing_face",
        "bore",
        "shaft_end",
        "shaft",
        "spring",
        "eccentric_boss",
    }
)

#: Relative and absolute tolerance on sizes and on alignment checks (mm).
SIZE_TOL = 1e-6

#: Turns a frame's z axis around, keeping its x axis: the flip between two mated handles.
FLIP: Matrix = [[1, 0, 0, 0], [0, -1, 0, 0], [0, 0, -1, 0], [0, 0, 0, 1]]


@dataclass(frozen=True)
class Handle:
    """A handle's frame and what may connect to it.

    ``size`` is the nominal size of what fits (a screw's thread, a bore's shaft diameter), not
    the printed hole's diameter. A ``symmetric`` handle is round: its clocking doesn't matter.
    ``extra`` holds values that checks need (a hole's ``depth``, a clamped ``thickness``).
    """

    matrix: Matrix
    kind: str = ""  #: empty: connects to anything (a reference handle)
    size: float | None = None
    symmetric: bool = False
    extra: Mapping[str, float] = field(default_factory=dict)

    @property
    def origin(self) -> Vec3:
        """The handle's position."""
        return self.matrix[0][3], self.matrix[1][3], self.matrix[2][3]

    @property
    def z(self) -> Vec3:
        """The handle's z axis (the face's outward normal)."""
        return self.matrix[0][2], self.matrix[1][2], self.matrix[2][2]

    def moved(self, matrix: Matrix) -> Handle:
        """The same handle at another frame."""
        return Handle(matrix, self.kind, self.size, self.symmetric, self.extra)

    def transformed(self, transform: Matrix) -> Handle:
        """The handle carried along by ``transform`` (as the solid it sits on)."""
        return self.moved(compose(transform, self.matrix))

    def compatible(self, other: Handle) -> tuple[bool, str]:
        """Whether ``other`` may connect to this handle, and why not."""
        if not self.kind or not other.kind:
            return True, ""
        axial = self.kind in AXIAL_KINDS and other.kind in AXIAL_KINDS
        if not axial and self.kind != other.kind:
            return False, f"a {self.kind} handle doesn't connect to a {other.kind} handle"
        if (
            self.size is not None
            and other.size is not None
            and not math.isclose(self.size, other.size, abs_tol=SIZE_TOL)
        ):
            return False, f"size {self.size:g} doesn't match size {other.size:g}"
        return True, ""

    def to_dict(self) -> dict[str, object]:
        """The handle as JSON-ready data."""
        return {
            "matrix": [list(row) for row in self.matrix],
            "kind": self.kind,
            "size": self.size,
            "symmetric": self.symmetric,
            "extra": dict(self.extra),
        }


def handle(position: Sequence[float], rotation: Sequence[float] = (0, 0, 0)) -> Matrix:
    """A handle at ``position`` turned by ``rotation`` (degrees about x, y, z, as ``rotate``).

    ``part.align(handle)`` puts a part modeled at the origin where
    ``part.rotate(rotation).translate(position)`` would.
    """
    ax, ay, az = (math.radians(a) for a in rotation)
    cx, cy, cz = math.cos(ax), math.cos(ay), math.cos(az)
    sx, sy, sz = math.sin(ax), math.sin(ay), math.sin(az)
    return [  # Rz · Ry · Rx, then the translation
        [cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx, position[0]],
        [sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx, position[1]],
        [-sy, cy * sx, cy * cx, position[2]],
        [0, 0, 0, 1],
    ]


def mirror_matrix(normal: Sequence[float]) -> Matrix:
    """The mirror image through the plane through the origin with ``normal`` (as ``mirror``)."""
    n = np.asarray(normal, dtype=float)
    n = n / np.linalg.norm(n)
    result = np.eye(4)
    result[:3, :3] -= 2 * np.outer(n, n)
    matrix: Matrix = result.tolist()
    return matrix


def frame_handle(origin: Sequence[float], u: Sequence[float], v: Sequence[float], w: Sequence[float]) -> Matrix:
    """A handle from an origin and three axis vectors (the columns of its rotation). Unlike
    :func:`handle` the axes may be left-handed: a mirrored, chiral part keeps its own frame."""
    return [[u[i], v[i], w[i], origin[i]] for i in range(3)] + [[0, 0, 0, 1]]


def face_handle(origin: Sequence[float], normal: Sequence[float], x: Sequence[float] = (1, 0, 0)) -> Matrix:
    """A right-handed handle on a face: z along the outward ``normal``, x along ``x`` (which must
    be perpendicular to it)."""
    z = np.asarray(normal, dtype=float)
    x_axis = np.asarray(x, dtype=float)
    if not math.isclose(float(z @ x_axis), 0, abs_tol=1e-9):
        raise ValueError(f"x axis {tuple(x)} is not perpendicular to the normal {tuple(normal)}")
    z = z / np.linalg.norm(z)
    x_axis = x_axis / np.linalg.norm(x_axis)
    y = np.cross(z, x_axis)
    return frame_handle(origin, x_axis.tolist(), y.tolist(), z.tolist())


def frame_axes(mat: Matrix) -> tuple[list[float], list[float], list[float], list[float]]:
    """Origin and axes ``(origin, u, v, w)`` of a handle (the inverse of :func:`frame_handle`)."""
    return (
        [mat[i][3] for i in range(3)],
        [mat[i][0] for i in range(3)],
        [mat[i][1] for i in range(3)],
        [mat[i][2] for i in range(3)],
    )


def shift_handle(mat: Matrix, offset: Sequence[float]) -> Matrix:
    """``mat`` moved by ``offset`` in the frame it is expressed in (not along its own axes)."""
    moved = [row[:] for row in mat]
    for i in range(3):
        moved[i][3] += offset[i]
    return moved


def compose(*matrices: Matrix) -> Matrix:
    """The product of 4×4 matrices, left to right."""
    product = np.eye(4)
    for mat in matrices:
        product = product @ np.asarray(mat, dtype=float)
    result: Matrix = product.tolist()
    return result


def invert(mat: Matrix) -> Matrix:
    """The inverse of a 4×4 matrix."""
    result: Matrix = np.linalg.inv(np.asarray(mat, dtype=float)).tolist()
    return result


def right_handed(mat: Matrix) -> Matrix:
    """``mat`` with the same origin, x and z axes, and y = z × x (a left-handed frame's y turned
    around; a right-handed frame is unchanged)."""
    origin, x, _, z = frame_axes(mat)
    y = np.cross(z, x).tolist()
    return frame_handle(origin, x, y, z)


def set_handles(solid: Solid, **handles: Matrix | list[Matrix]) -> Solid:
    """Attach named handle matrices to ``solid``; they follow it through transforms, mirroring
    and boolean operations (but not ``fillet``).

    A list becomes the numbered handles ``name_0``, ``name_1``... (PythonSCAD only transforms
    attributes that are matrices, not lists of them); read it with :func:`get_handles`.
    """
    for name, value in handles.items():
        if value and isinstance(value[0][0], list):
            for i, matrix in enumerate(value):
                setattr(solid, f"{name}_{i}", matrix)
        else:
            setattr(solid, name, value)
    return solid


def get_handle(solid: Solid, name: str) -> Matrix:
    """The handle ``name`` of ``solid``; a missing name raises ``AttributeError``."""
    value: Matrix = getattr(solid, name)
    return value


def get_handles(solid: Solid, name: str) -> list[Matrix]:
    """The numbered handles ``name_0``, ``name_1``... set from a list, in order."""
    found: list[Matrix] = []
    while hasattr(solid, f"{name}_{len(found)}"):
        found.append(get_handle(solid, f"{name}_{len(found)}"))
    if not found:
        raise AttributeError(f"{name}_0")
    return found


def mate_placement(
    target: Matrix,
    own: Matrix,
    *,
    aligned: bool = False,
    offset: float = 0.0,
    angle: float = 0.0,
) -> Matrix:
    """The transform that moves a solid so that its handle ``own`` mates with ``target``.

    Always a rigid motion: the handles are matched by origin, z and x only (a mirrored part's
    left-handed handle mates without mirroring the part back).

    The faces go together (z axes opposite, x axes aligned), or with ``aligned`` the z axes point
    the same way. ``offset`` separates the faces along ``target``'s z axis (a gap; negative:
    overlap) and ``angle`` turns the solid about that axis (degrees).
    """
    flip = handle([0, 0, 0]) if aligned else FLIP
    mated = compose(right_handed(target), handle([0, 0, offset], [0, 0, angle]), flip)
    return compose(mated, invert(right_handed(own)))


def mate(
    solid: Solid,
    own: Handle,
    target: Handle,
    *,
    aligned: bool = False,
    offset: float = 0.0,
    angle: float = 0.0,
) -> Solid:
    """``solid`` (with its handle ``own``) moved so that ``own`` mates with ``target`` (see
    :func:`mate_placement`).

    Raises ``ValueError`` when the two handles' kinds or sizes don't connect.
    """
    ok, reason = own.compatible(target)
    if not ok:
        raise ValueError(f"can't mate: {reason}")
    return solid.align(mate_placement(target.matrix, own.matrix, aligned=aligned, offset=offset, angle=angle))


def place_in_frame(
    solid: Solid,
    origin: Sequence[float],
    u: Sequence[float],
    v: Sequence[float],
    w: Sequence[float],
) -> Solid:
    """``solid`` (modeled in its own frame) with its axes along ``u``, ``v``, ``w``."""
    return solid.align(frame_handle(origin, u, v, w))
