"""The OpenCASCADE backend: exact (B-rep) solids built with build123d, with OpenSCAD's semantics.

A 3D :class:`Solid` is worked on as a triangle mesh (:mod:`cadder.cad._mesh`, manifold3d):
booleans, hulls, measuring, renders and STL take milliseconds. It also remembers how it was
made, and builds its exact B-rep from that only when something needs it: STEP export. Primitives
and extrusions are B-rep solids from the start, and 2D sketches are B-rep faces throughout.

Colors are kept per face: a face a boolean splits keeps its color, a face a tool makes takes
the tool's, as OpenSCAD does. ``fn=`` is accepted and ignored: circles are exact in the B-rep,
and the tessellation tolerance (``CADDER_MESH_TOL``) says how finely meshes cut them.

Known differences from OpenSCAD (``docs/rfc/geometry-backend.md``): round holes are exact, not
polygons; ``linear_extrude`` has no twist or scale.

OpenCASCADE can get a boolean of 3D solids wrong without saying so (tangent or nearly coincident
surfaces): it returns an invalid solid, one that cannot be meshed, or one with a piece missing. So
each B-rep boolean is checked against the same boolean of the operands' meshes, tried again in
other ways if it is wrong, and reported as a :class:`BooleanError` if none works. A 3D hull is
faceted in the B-rep too, up to :data:`HULL_MARGIN` outside curved surfaces.
"""

from __future__ import annotations

import functools
import math
import numbers
import os
import tempfile
import warnings
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeIs

import numpy as np
from numpy.typing import NDArray
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_BuilderAlgo, BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp_Face
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism, BRepPrimAPI_MakeRevol
from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
from OCP.collections import List_TopoDS_Shape
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.GeomAbs import GeomAbs_SurfaceType
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopAbs import TopAbs_Orientation
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from cadder._manifold import from_mesh
from cadder.cad import _mesh
from cadder.cad._b3d import b3d
from cadder.cad._errors import BooleanError
from cadder.cad._mesh import MESH_TOLERANCE, SNAP_DECIMALS
from cadder.cad._step import StepNode

if TYPE_CHECKING:
    from build123d import Face, Shape, Wire

#: Angular tolerance (radians) of the same: about the angle between neighboring facets of a circle
MESH_ANGLE = float(os.environ.get("CADDER_MESH_ANGLE", "0.2"))
#: Tolerance (mm) of the 2D outlines :meth:`Solid.mesh` returns for a sketch
OUTLINE_TOLERANCE = 0.0005
#: Tolerance (mm) and angle (radians) of the tessellation a 3D hull takes its points from, and how far (mm)
#: it pushes them off curved surfaces so that its flat facets enclose them. Fixed: ``CADDER_MESH_TOL`` and
#: ``CADDER_MESH_ANGLE`` coarsen the facets of the FEM export, which must not swell the hull it is made from.
HULL_TOLERANCE = 0.01
HULL_ANGLE = 0.2
HULL_MARGIN = 2 * HULL_TOLERANCE
#: Fuzzy values (mm) a boolean is tried with: exact first, then joining nearly coincident geometry
FUZZY_VALUES = (0.0, 1e-5)
#: The most tools a boolean that goes wrong is tried with one at a time (each step costs as much as the whole)
ONE_AT_A_TIME_MAX = 50

RGBA = tuple[float, float, float, float]
Vec = Sequence[float]

#: What OpenSCAD paints faces nobody colored, when others in the same object are
UNCOLORED: RGBA = (0.9764705896377563, 0.843137264251709, 0.1725490242242813, 1.0)

__all__ = [
    "BooleanError",
    "Solid",
    "StepNode",
    "circle",
    "cube",
    "cylinder",
    "export",
    "export_step",
    "hull",
    "linear_extrude",
    "mirror",
    "multmatrix",
    "osimport",
    "paint",
    "polygon",
    "rotate_extrude",
    "sphere",
    "square",
    "translate",
    "union",
]


#: ``fn`` up to this builds the regular polygon (a hex nut is ``fn=6``); more is a facet count
POLYGON_FN_MAX = 8


def _polygon_fn(fn: int | None) -> int | None:
    """The side count when ``fn`` asks for a polygon; otherwise warn that ``fn`` is deprecated
    (circles are exact here) and return ``None``."""
    if fn is None:
        return None
    if fn <= POLYGON_FN_MAX:
        return fn
    warnings.warn(
        "fn= above 8 is ignored by the OCCT backend (circles are exact) and is deprecated",
        DeprecationWarning,
        stacklevel=3,
    )
    return None


def _regular_polygon(radius: float, sides: int) -> Face:
    """A regular polygon with its first corner on +x, as OpenSCAD makes a circle of ``fn`` facets."""
    corners = [
        (radius * math.cos(2 * math.pi * i / sides), radius * math.sin(2 * math.pi * i / sides), 0.0)
        for i in range(sides)
    ]
    return _upward(b3d.Face(b3d.Wire.make_polygon(corners, close=True)))


def _key(face: Shape) -> int:
    """What identifies a face in a color table: its shape and location (not its orientation)."""
    return hash(face.wrapped)


def parse_color(value: str | Sequence[float], alpha: float | None = None) -> RGBA:
    """An RGBA color from a CSS name, ``#rgb``/``#rrggbb``, or a sequence of 3 or 4 floats (0 to 1)."""
    if isinstance(value, str):
        if value.startswith("#"):
            digits = value[1:]
            if len(digits) in (3, 4):
                digits = "".join(c * 2 for c in digits)
            channels = [int(digits[i : i + 2], 16) / 255 for i in range(0, len(digits), 2)]
        else:
            named = tuple(b3d.Color(value))
            channels = list(named)
        red, green, blue = channels[:3]
        opacity = channels[3] if len(channels) > 3 else 1.0
    else:
        red, green, blue = (float(c) for c in value[:3])
        opacity = float(value[3]) if len(value) > 3 else 1.0
    return (red, green, blue, opacity if alpha is None else float(alpha))


def _trsf(matrix: NDArray[np.float64]) -> gp_Trsf:
    """An OpenCASCADE transformation from an orthogonal 4×4 matrix (a mirror image included)."""
    transform = gp_Trsf()
    transform.SetValues(*(float(v) for v in matrix[:3, :4].ravel()))
    return transform


class Solid:
    """A 3D solid or a 2D sketch (faces in the XY plane), with the colors of its faces.

    A *leaf* holds a B-rep shape (a primitive, an extrusion, a sketch). A *composite* (a boolean or
    hull of 3D solids, or one moved or painted) holds a mesh, and the recipe for its B-rep.
    """

    __slots__ = ("_body", "_built", "_face_colors", "_inputs", "_make", "_parts", "_placed", "_shape", "flat")

    def __init__(
        self,
        shape: Shape | None,
        colors: dict[int, RGBA] | None = None,
        *,
        flat: bool = False,
        parts: tuple[Solid, ...] = (),
    ) -> None:
        self._shape = shape
        self._face_colors: dict[int, RGBA] = colors if colors is not None else {}
        self._parts = parts  #: of a B-rep union: the solids it was made of, to unite again if it goes wrong
        self.flat = flat  #: a 2D sketch
        self._body: _mesh.Body | None = None
        self._placed: tuple[Solid, NDArray[np.float64]] | None = None  #: of a moved leaf: (source, matrix)
        self._inputs: tuple[Solid, ...] = ()
        self._make: Callable[[list[Solid]], Solid] | None = None  #: of a composite
        self._built: Solid | None = None

    @classmethod
    def _composite(cls, body: _mesh.Body, inputs: Sequence[Solid], make: Callable[[list[Solid]], Solid]) -> Solid:
        """A solid known by its mesh; ``make`` builds its B-rep from those of ``inputs``."""
        solid = cls(None)
        solid._body, solid._inputs, solid._make = body, tuple(inputs), make
        return solid

    # --- the two representations --------------------------------------------------------------

    def exact(self) -> Solid:
        """This solid as a B-rep leaf, built on first use (for a composite: all its booleans, each
        checked; a :class:`BooleanError` if OpenCASCADE cannot do one)."""
        if self._make is None:
            return self
        waiting = [self]  # not recursion: a long chain of booleans is as deep as it is long
        while waiting:
            solid = waiting[-1]
            unbuilt = [s for s in solid._inputs if s._make is not None and s._built is None]
            if solid._built is not None:
                waiting.pop()
            elif unbuilt:
                waiting += unbuilt
            else:
                assert solid._make is not None
                solid._built = solid._make([s if s._make is None else s._built for s in solid._inputs])  # type: ignore[misc]
                waiting.pop()
        assert self._built is not None
        return self._built

    @property
    def shape(self) -> Shape:
        """The B-rep shape (built on first use)."""
        shape = self.exact()._shape
        assert shape is not None
        return shape

    @property
    def _colors(self) -> dict[int, RGBA]:
        """The colors of the B-rep's faces."""
        return self.exact()._face_colors

    def body(self) -> _mesh.Body:
        """The mesh of a 3D solid (made on first use)."""
        if self._body is None:
            if self._placed is not None:
                source, matrix = self._placed
                self._body = _mesh.transformed(source.body(), matrix)
            else:
                self._body = _leaf_body(self.shape, self._colors)
        return self._body

    # --- placement ----------------------------------------------------------------------------

    def _moved(self, matrix: NDArray[np.float64]) -> Solid:
        """This object transformed by a rigid (or mirroring) 4×4 matrix."""
        if self._make is not None:
            return Solid._composite(
                _mesh.transformed(self.body(), matrix), (self,), lambda built: built[0]._moved(matrix)
            )
        det = float(np.linalg.det(matrix[:3, :3]))
        if det > 0 and abs(det - 1) < 1e-9:
            moved = self.shape.moved(_location(matrix))
        else:  # a mirror image (or a scaling): the geometry is copied, a location can't hold it
            moved = b3d.Shape.cast(BRepBuilderAPI_Transform(self.shape.wrapped, _trsf(matrix), True).Shape())
        parts = tuple(part._moved(matrix) for part in self._parts)
        result = Solid(moved, self._carry(moved), flat=self.flat, parts=parts)
        if not self.flat:  # mesh the source once, however often it is placed
            source, before = self._placed or (self, np.eye(4))
            result._placed = (source, matrix @ before)
        return result

    def _carry(self, moved: Shape) -> dict[int, RGBA]:
        """The face colors for ``moved``, a transformed copy of this shape (its faces in the same order)."""
        if not self._colors:
            return {}
        return {
            _key(new): self._colors[_key(old)]
            for old, new in zip(self.shape.faces(), moved.faces(), strict=True)
            if _key(old) in self._colors
        }

    def baked(self) -> Solid:
        """The B-rep with its placement applied to the geometry. A moved shape only refers to its
        geometry, and a STEP file then loses the colors of its faces."""
        exact = self.exact()
        location = exact.shape.wrapped.Location()
        if location.IsIdentity():
            return exact
        unmoved = exact.shape.wrapped.Located(TopLoc_Location())
        copied = b3d.Shape.cast(BRepBuilderAPI_Transform(unmoved, location.Transformation(), True).Shape())
        return Solid(copied, exact._carry(copied), flat=self.flat)

    def translate(self, v: Vec) -> Solid:
        """Moved by the vector ``v`` (mm)."""
        matrix = np.eye(4)
        matrix[: len(v), 3] = v
        return self._moved(matrix)

    def rotate(self, v: Vec | float) -> Solid:
        """Rotated about x, then y, then z (degrees: OpenSCAD's order), about the origin."""
        x, y, z = (0.0, 0.0, float(v)) if _is_number(v) else (*map(float, v), 0.0, 0.0)[:3]
        cx, sx = math.cos(math.radians(x)), math.sin(math.radians(x))
        cy, sy = math.cos(math.radians(y)), math.sin(math.radians(y))
        cz, sz = math.cos(math.radians(z)), math.sin(math.radians(z))
        rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
        ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
        rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
        matrix = np.eye(4)
        matrix[:3, :3] = rz @ ry @ rx
        return self._moved(matrix)

    def mirror(self, v: Vec) -> Solid:
        """The mirror image through the plane through the origin with normal ``v``."""
        normal = np.asarray(v, dtype=float)
        normal = normal / np.linalg.norm(normal)
        matrix = np.eye(4)
        matrix[:3, :3] -= 2 * np.outer(normal, normal)
        return self._moved(matrix)

    def scale(self, v: Vec | float) -> Solid:
        """Scaled about the origin (by one factor: a uniform scaling)."""
        factors = [float(v)] * 3 if _is_number(v) else [float(f) for f in v]
        if len(set(factors)) > 1:
            raise NotImplementedError("the OCCT backend scales uniformly only")
        if self._make is not None:
            matrix = np.diag([*factors, 1.0])
            return Solid._composite(_mesh.transformed(self.body(), matrix), (self,), lambda built: built[0].scale(v))
        transform = gp_Trsf()
        transform.SetScale(_origin(), factors[0])
        moved = b3d.Shape.cast(BRepBuilderAPI_Transform(self.shape.wrapped, transform, True).Shape())
        parts = tuple(part.scale(v) for part in self._parts)
        return Solid(moved, self._carry(moved), flat=self.flat, parts=parts)

    def align(
        self,
        refmat: Sequence[Sequence[float]],
        objmat: Sequence[Sequence[float]] | None = None,
        flip: bool = False,
    ) -> Solid:
        """Moved by the 4×4 matrix ``refmat`` (a handle: rotation and translation; a mirror image
        is allowed)."""
        if objmat is not None or flip:
            raise NotImplementedError("align(objmat=..., flip=...) is not supported by the OCCT backend")
        return self._moved(np.asarray(refmat, dtype=float))

    # --- 2D ------------------------------------------------------------------------------------

    def offset(self, r: float | None = None, delta: float | None = None, chamfer: bool = False) -> Solid:
        """A 2D sketch grown by ``r`` (rounded corners) or by ``delta`` (sharp corners; with
        ``chamfer`` they are cut at distance ``delta`` from the original corner)."""
        if not self.flat:
            raise ValueError("offset is for 2D sketches")
        if chamfer and delta is None:
            raise ValueError("chamfer needs delta")
        amount = delta if chamfer or r is None else r
        if amount is None:
            raise ValueError("offset needs r or delta")
        cut = chamfer and amount > 0  # (a shrunk sketch has no convex corner to cut)
        if cut:
            for face in self.shape.faces():
                _corners(face)  # holes and curved edges are an error, whatever the outlines do
        return _offset_sketch(self, amount, round_corners=r is not None and not chamfer, chamfer=cut)

    # --- colors --------------------------------------------------------------------------------

    def color(self, value: str | Sequence[float], alpha: float | None = None) -> Solid:
        """This object with all its faces in one color (a CSS name, ``#rgb``, or floats)."""
        rgba = parse_color(value, alpha)
        if self._make is not None:
            return Solid._composite(_mesh.painted(self.body(), rgba), (self,), lambda built: built[0].color(rgba))
        parts = tuple(part.color(rgba) for part in self._parts)
        return Solid(self.shape, {_key(f): rgba for f in self.shape.faces()}, flat=self.flat, parts=parts)

    # --- operators -----------------------------------------------------------------------------

    def __or__(self, other: Solid | Sequence[Solid]) -> Solid:
        return _boolean(BRepAlgoAPI_Fuse, self, _many(other))

    def __add__(self, other: Solid | Sequence[Solid] | Vec) -> Solid:
        """The union, or (with a vector of numbers) this moved by it."""
        if _is_vector(other):
            return self.translate(other)
        return self | other

    def __mul__(self, factor: float | Vec) -> Solid:
        """This scaled by a factor (or a vector of equal factors)."""
        if _is_number(factor) or _is_vector(factor):
            return self.scale(factor)
        return NotImplemented

    def __sub__(self, other: Solid | Sequence[Solid] | Vec) -> Solid:
        """The difference, or (with a vector of numbers) this moved by its opposite."""
        if _is_vector(other):
            return self.translate([-float(c) for c in other])
        return _boolean(BRepAlgoAPI_Cut, self, _many(other))

    def __and__(self, other: Solid | Sequence[Solid]) -> Solid:
        result = self
        for tool in _many(other):
            result = _boolean(BRepAlgoAPI_Common, result, [tool])
        return result

    # --- output --------------------------------------------------------------------------------

    def mesh(self, triangulate: bool = False, color: bool = False) -> Any:
        """The surface as ``(points, faces)``; with ``color`` also ``(palette, face_colors)``, the
        RGBA palette and each face's index in it (both empty when nothing is colored). A 2D sketch
        gives its outlines: a list of point lists, outer ones counterclockwise, holes clockwise.

        Faces are always triangles here, and vertices are shared between faces. A 3D solid whose
        surface cannot be meshed closed is a ``RuntimeError``.
        """
        if self.flat:
            return _outlines(self.shape)
        if not color:
            points, triangles = self.body().geometry()
            return points.tolist(), triangles.tolist()
        points, triangles, colors = self.body().arrays()
        palette: list[list[float]] = []
        face_colors: list[int] = []
        if any(rgba is not None for rgba in colors):
            index: dict[RGBA, int] = {}
            for found in colors:
                rgba = UNCOLORED if found is None else found
                if rgba not in index:
                    index[rgba] = len(palette)
                    palette.append(list(rgba))
                face_colors.append(index[rgba])
        return points.tolist(), triangles.tolist(), palette, face_colors

    @property
    def volume(self) -> float:
        """The volume (mm³) of a 3D solid: exact for a leaf, of the mesh for a composite."""
        if self._make is not None:
            return self.body().volume
        return float(self.shape.volume)

    def _extent(self) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """The lowest and highest corner of the bounding box: exact for a leaf (its B-rep's own
        extent, not the tessellation's), of the mesh for a composite."""
        if self._make is not None:
            points = np.asarray(self.body().geometry()[0], dtype=float).reshape(-1, 3)
            return points.min(axis=0), points.max(axis=0)
        box = self.shape.bounding_box()
        return np.array([box.min.X, box.min.Y, box.min.Z]), np.array([box.max.X, box.max.Y, box.max.Z])

    @property
    def size(self) -> tuple[float, float, float]:
        """The extent of the bounding box along x, y and z."""
        low, high = self._extent()
        x, y, z = (float(v) for v in high - low)
        return x, y, z

    @property
    def position(self) -> tuple[float, float, float]:
        """The lowest corner of the bounding box."""
        x, y, z = (float(v) for v in self._extent()[0])
        return x, y, z

    def __repr__(self) -> str:
        if self._make is not None:
            return f"<occt solid, a mesh of {len(self.body().geometry()[1])} triangles>"
        kind = "sketch" if self.flat else "solid"
        return f"<occt {kind} with {len(self.shape.faces())} faces>"


def _leaf_body(shape: Shape, colors: dict[int, RGBA]) -> _mesh.Body:
    """The mesh of a B-rep leaf; separate solids in it (an extrusion of several outlines) are united."""
    solids = shape.solids()
    bodies = []
    for solid in solids if len(solids) > 1 else [shape]:
        points, triangles, owners = _closed_mesh(solid)
        faces = solid.faces() if colors else []
        by_face = [colors.get(_key(face)) for face in faces]
        bodies.append(_mesh.from_triangles(points, triangles, [by_face[o] if by_face else None for o in owners]))
    return bodies[0] if len(bodies) == 1 else _mesh.boolean(_mesh.UNION, bodies, MESH_TOLERANCE)


def _is_number(value: object) -> TypeIs[float]:
    """Whether ``value`` is a number (a NumPy one included)."""
    return isinstance(value, numbers.Real)


def _is_vector(other: object) -> TypeIs[Sequence[float]]:
    """Whether ``other`` is a vector of numbers (a translation), not a solid or a list of solids."""
    return isinstance(other, Sequence | np.ndarray) and len(other) > 0 and all(_is_number(c) for c in other)


def _many(other: Solid | Sequence[Solid]) -> list[Solid]:
    return [other] if isinstance(other, Solid) else list(other)


def _origin() -> Any:
    return gp_Pnt(0, 0, 0)


def _location(matrix: NDArray[np.float64]) -> Any:
    return b3d.Location(_trsf(matrix))


def _compound(faces: Sequence[Shape]) -> Shape:
    """One face as itself, several as a compound."""
    return faces[0] if len(faces) == 1 else b3d.Compound(list(faces))


# --- booleans -----------------------------------------------------------------------------------


def _boolean(operation: type[BRepAlgoAPI_BuilderAlgo], first: Solid, tools: list[Solid]) -> Solid:
    """``first`` combined with all ``tools``: 2D sketches in OpenCASCADE, 3D solids as meshes."""
    if not tools:
        return first
    if first.flat:
        algo = _run(operation, first, tools)
        if algo is None:
            raise BooleanError(f"{_name(operation)} of 2D sketches failed")
        return Solid(_unified_faces(b3d.Shape.cast(algo.Shape())), flat=True)
    kind = {
        BRepAlgoAPI_Fuse: _mesh.UNION,
        BRepAlgoAPI_Cut: _mesh.DIFFERENCE,
        BRepAlgoAPI_Common: _mesh.INTERSECTION,
    }[operation]
    operands = [first, *tools]
    body = _mesh.boolean(kind, [solid.body() for solid in operands], MESH_TOLERANCE)
    return Solid._composite(body, operands, lambda built: _exact_boolean(operation, built[0], built[1:]))


def _exact_boolean(operation: type[BRepAlgoAPI_BuilderAlgo], first: Solid, tools: list[Solid]) -> Solid:
    """The B-rep of a boolean: ``first`` combined with all ``tools`` in one OpenCASCADE operation,
    with the colors carried through its history, checked and tried again if wrong."""
    parts = _leaves([first, *tools]) if operation is BRepAlgoAPI_Fuse else ()
    expected = _expected_solid(operation, first, tools)
    for attempt_first, attempt_tools in _arrangements(operation, first, tools):
        for fuzzy in FUZZY_VALUES:
            result = _checked(operation, attempt_first, attempt_tools, expected, fuzzy)
            if result is not None:
                return Solid(result.shape, result._colors, parts=parts)
    result = _one_at_a_time(operation, first, tools, expected)
    if result is not None:
        return Solid(result.shape, result._colors, parts=parts)
    raise BooleanError(
        f"OpenCASCADE cannot compute the B-rep (for STEP) of this {_name(operation)} of {len(tools) + 1} solids: "
        "every attempt gave an invalid or incomplete solid. The usual cause is surfaces that are tangent or nearly "
        "coincide (spheres on the ends of cylinders of the same radius): make one a little larger (0.001 mm) or "
        "move it."
    )


def _name(operation: type[BRepAlgoAPI_BuilderAlgo]) -> str:
    return {BRepAlgoAPI_Fuse: "union", BRepAlgoAPI_Cut: "difference", BRepAlgoAPI_Common: "intersection"}[operation]


def _leaves(solids: Sequence[Solid]) -> tuple[Solid, ...]:
    """The solids, with each union replaced by the solids it was made of."""
    return tuple(leaf for solid in solids for leaf in (solid._parts or (solid,)))


def _arrangements(
    operation: type[BRepAlgoAPI_BuilderAlgo], first: Solid, tools: list[Solid]
) -> Iterator[tuple[Solid, list[Solid]]]:
    """The operands as given; then other ways to say the same, one of which OpenCASCADE often gets
    right when that goes wrong: earlier unions taken apart, and a union in the opposite order."""
    yield first, tools
    if operation is BRepAlgoAPI_Fuse:
        operands = [first, *tools]
        leaves = list(_leaves(operands))
        if len(leaves) > len(operands):
            yield leaves[0], leaves[1:]
        if len(leaves) > 2:
            yield leaves[-1], leaves[-2::-1]
    elif operation is BRepAlgoAPI_Cut:
        parts = list(_leaves(tools))
        if len(parts) > len(tools):
            yield first, parts


def _one_at_a_time(
    operation: type[BRepAlgoAPI_BuilderAlgo], first: Solid, tools: list[Solid], expected: Any
) -> Solid | None:
    """The last resort: one operation per tool, each checked. ``None`` if a step goes wrong."""
    if not 2 <= len(tools) <= ONE_AT_A_TIME_MAX:
        return None
    result = first
    for tool in tools:
        step_expected = _expected_solid(operation, result, [tool])
        for fuzzy in FUZZY_VALUES:
            step = _checked(operation, result, [tool], step_expected, fuzzy)
            if step is not None:
                break
        else:
            return None
        result = step
    return result


def _run(
    operation: type[BRepAlgoAPI_BuilderAlgo], first: Solid, tools: list[Solid], fuzzy: float = 0.0
) -> BRepAlgoAPI_BuilderAlgo | None:
    """The finished OpenCASCADE operation, or ``None`` if it failed."""
    algo = operation()
    arguments, tool_list = List_TopoDS_Shape(), List_TopoDS_Shape()
    arguments.Append(first.shape.wrapped)
    for tool in tools:
        tool_list.Append(tool.shape.wrapped)
    algo.SetArguments(arguments)
    algo.SetTools(tool_list)
    algo.SetRunParallel(True)
    if fuzzy:
        algo.SetFuzzyValue(fuzzy)
    algo.Build()
    return algo if algo.IsDone() else None


def _checked(
    operation: type[BRepAlgoAPI_BuilderAlgo],
    first: Solid,
    tools: list[Solid],
    expected: Any,
    fuzzy: float,
) -> Solid | None:
    """The result of one OpenCASCADE operation, or ``None`` if it is wrong: it failed, is invalid,
    cannot be meshed closed, or is not the ``expected`` solid (:func:`_expected_solid`)."""
    algo = _run(operation, first, tools, fuzzy)
    if algo is None:
        return None
    shape = b3d.Shape.cast(algo.Shape())
    solids = shape.solids()
    if len(solids) == 1:
        shape = solids[0]
    if not BRepCheck_Analyzer(shape.wrapped).IsValid():
        return None
    points, triangles, _ = _triangulate(shape)
    if not _is_closed(triangles):
        return None
    used = [first, *tools]
    if expected is not None and not _agrees(points, triangles, expected, used):
        return None
    colors = _history_colors(algo, shape, used) if any(s._colors for s in used) else {}
    return Solid(shape, colors)


def _manifold(points: NDArray[np.float64], triangles: NDArray[np.int64]) -> Any:
    """The mesh as a manifold3d solid, or ``None`` if it is not one (solids that touch along an edge)."""
    import manifold3d

    mesh = manifold3d.Mesh64(vert_properties=points, tri_verts=triangles.astype(np.uint64))
    try:
        return from_mesh(mesh, "not a closed surface")
    except ValueError:
        return None


def _expected_solid(operation: type[BRepAlgoAPI_BuilderAlgo], first: Solid, tools: list[Solid]) -> Any:
    """The same boolean of the operands' meshes, which is robust where OpenCASCADE is not;
    ``None`` if a mesh is not a manifold."""
    import manifold3d

    meshes = []
    for solid in (first, *tools):
        points, triangles, _ = _triangulate(solid.shape)
        mesh = _manifold(points, triangles)
        if mesh is None:
            return None
        meshes.append(mesh)
    kind = {
        BRepAlgoAPI_Fuse: manifold3d.OpType.Add,
        BRepAlgoAPI_Cut: manifold3d.OpType.Subtract,
        BRepAlgoAPI_Common: manifold3d.OpType.Intersect,
    }[operation]
    return manifold3d.Manifold.batch_boolean(meshes, kind)


def _agrees(points: NDArray[np.float64], triangles: NDArray[np.int64], expected: Any, operands: list[Solid]) -> bool:
    """Whether a result's mesh and the ``expected`` one are the same solid, as far as facets can
    tell: where they differ, only by skins no thicker than :data:`MESH_TOLERANCE` (curved faces
    that meet or touch facet differently; a missing or extra piece is thick)."""
    volume = _mesh_volume(points, triangles) if len(triangles) else 0.0
    if abs(volume - expected.volume()) <= 1e-6 * abs(volume) + 1e-6:
        return True
    result = _manifold(points, triangles) if len(triangles) else None
    if result is None and len(triangles):  # no telling where they differ: allow what the facets could
        curved = sum(face.area for solid in operands for face in solid.shape.faces() if not _is_planar(face))
        return bool(abs(volume - expected.volume()) <= 0.5 * curved * MESH_TOLERANCE)
    differences = [expected] if result is None else [expected - result, result - expected]
    return not any(_has_thick_piece(difference.to_mesh64()) for difference in differences)


def _has_thick_piece(mesh: Any) -> bool:
    """Whether a connected piece of this manifold3d mesh is thicker on average (twice its volume by
    its area) than :data:`MESH_TOLERANCE`; pieces under 0.001 mm³ don't count."""
    triangles = np.asarray(mesh.tri_verts).astype(np.int64)
    if not len(triangles):
        return False
    points = np.asarray(mesh.vert_properties)[:, :3]
    piece = _pieces(triangles, len(points))
    a, b, c = (points[triangles[:, i]] for i in range(3))
    normals = np.cross(b - a, c - a)
    volumes = np.bincount(piece, np.einsum("ij,ij->i", a, normals) / 6)
    areas = np.bincount(piece, np.linalg.norm(normals, axis=1) / 2)
    _enclose_cavities(volumes, areas, piece, points[triangles])
    return bool(np.any((volumes > 1e-3) & (2 * volumes > MESH_TOLERANCE * areas)))


def _pieces(triangles: NDArray[np.int64], points: int) -> NDArray[np.intp]:
    """The number (0, 1, ...) of the connected piece each triangle belongs to."""
    lowest = np.arange(points)
    while True:
        joined = lowest.copy()
        np.minimum.at(joined, triangles.ravel(), np.repeat(lowest[triangles].min(axis=1), 3))
        joined = joined[joined]
        if np.array_equal(joined, lowest):
            return np.unique(lowest[triangles[:, 0]], return_inverse=True)[1]
        lowest = joined


def _enclose_cavities(
    volumes: NDArray[np.float64], areas: NDArray[np.float64], piece: NDArray[np.intp], corners: NDArray[np.float64]
) -> None:
    """Count each cavity (a surface facing inward, of negative volume) with the smallest piece
    around it, so a hollow skin is as thin as it is, not as thick as its outer surface alone."""
    cavities = np.flatnonzero(volumes < -1e-3)
    if not len(cavities):
        return
    low = np.full((len(volumes), 3), np.inf)
    high = -low
    np.minimum.at(low, piece, corners.min(axis=1))
    np.maximum.at(high, piece, corners.max(axis=1))
    for cavity in cavities:
        around = (
            (volumes > 0) & np.all(low <= low[cavity] + 1e-6, axis=1) & np.all(high >= high[cavity] - 1e-6, axis=1)
        )
        if around.any():
            shell = np.flatnonzero(around)[np.argmin(volumes[around])]
            volumes[shell] += volumes[cavity]
            areas[shell] += areas[cavity]


def _is_planar(face: Shape) -> bool:
    return bool(BRepAdaptor_Surface(face.wrapped).GetType() == GeomAbs_SurfaceType.GeomAbs_Plane)


def _mesh_volume(points: NDArray[np.float64], triangles: NDArray[np.int64]) -> float:
    a, b, c = (points[triangles[:, i]] for i in range(3))
    return float(np.einsum("ij,ij->", a, np.cross(b, c))) / 6


def _history_colors(algo: BRepAlgoAPI_BuilderAlgo, result: Shape, operands: list[Solid]) -> dict[int, RGBA]:
    """The face colors of ``result``: each operand face's color goes to the faces it became."""
    colors: dict[int, RGBA] = {}
    for operand in operands:
        table = operand._colors
        for face in operand.shape.faces():
            rgba = table.get(_key(face))
            if rgba is None or algo.IsDeleted(face.wrapped):
                continue
            became = algo.Modified(face.wrapped)
            if became.Size() == 0:
                colors[_key(face)] = rgba  # untouched: the same face is in the result
            for piece in became:
                colors[hash(piece)] = rgba
    kept = {_key(f) for f in result.faces()}
    return {key: rgba for key, rgba in colors.items() if key in kept}


def _unified_faces(shape: Shape) -> Shape:
    """The faces of a 2D boolean result, with the pieces of one region merged."""
    unify = ShapeUpgrade_UnifySameDomain(shape.wrapped, True, True, True)
    unify.Build()
    faces = b3d.Shape.cast(unify.Shape()).faces()
    return _compound(list(faces))


# --- primitives ---------------------------------------------------------------------------------


def _size3(size: float | Vec) -> tuple[float, float, float]:
    if isinstance(size, int | float):
        return (float(size),) * 3
    x, y, z = (float(v) for v in size)
    return x, y, z


def cube(size: float | Vec = 1, center: bool = False) -> Solid:
    """A box with its corner at the origin (``center``: centered on it)."""
    x, y, z = _size3(size)
    box = Solid(b3d.Solid.make_box(x, y, z))
    return box.translate([-x / 2, -y / 2, -z / 2]) if center else box


def cylinder(
    h: float = 1,
    r1: float | None = None,
    r2: float | None = None,
    center: bool = False,
    r: float | None = None,
    d: float | None = None,
    d1: float | None = None,
    d2: float | None = None,
    fn: int | None = None,
) -> Solid:
    """A cylinder or cone along +z from the origin (``center``: centered on it), with OpenSCAD's
    arguments: ``r1``/``d1`` and ``r2``/``d2`` are the radii of the two ends, each taking
    ``r``/``d`` when not given. Without those, the bottom radius is 1 and the top one equals
    the bottom one."""
    sides = _polygon_fn(fn)
    both_ends = r if r is not None else (d / 2 if d is not None else None)
    start = r1 if r1 is not None else (d1 / 2 if d1 is not None else both_ends)
    start = 1.0 if start is None else start
    end = r2 if r2 is not None else (d2 / 2 if d2 is not None else both_ends)
    end = start if end is None else end
    if math.isclose(start, end):  # OpenCASCADE takes no cone with equal radii
        if sides:
            return linear_extrude(Solid(_regular_polygon(start, sides), flat=True), height=h, center=center)
        shape = b3d.Solid.make_cylinder(start, h)
    else:
        if sides:
            raise NotImplementedError("a polygonal cone is not supported by the OCCT backend")
        shape = b3d.Solid.make_cone(start, end, h)
    solid = Solid(shape)
    return solid.translate([0, 0, -h / 2]) if center else solid


def sphere(r: float | None = None, d: float | None = None, fn: int | None = None) -> Solid:
    """A sphere centered on the origin."""
    _polygon_fn(fn)
    return Solid(b3d.Solid.make_sphere(r if r is not None else (d / 2 if d is not None else 1.0)))


def square(size: float | Vec = 1, center: bool = False) -> Solid:
    """A 2D rectangle with its corner at the origin (``center``: centered on it)."""
    width, height = (float(size),) * 2 if isinstance(size, int | float) else (float(size[0]), float(size[1]))
    sketch = Solid(
        b3d.Face(b3d.Wire.make_polygon([(0, 0, 0), (width, 0, 0), (width, height, 0), (0, height, 0)])), flat=True
    )
    return sketch.translate([-width / 2, -height / 2]) if center else sketch


def circle(r: float | None = None, d: float | None = None, fn: int | None = None) -> Solid:
    """A 2D circle centered on the origin."""
    radius = r if r is not None else (d / 2 if d is not None else 1.0)
    sides = _polygon_fn(fn)
    if sides:
        return Solid(_regular_polygon(radius, sides), flat=True)
    return Solid(b3d.Face(b3d.Wire.make_circle(radius)), flat=True)


def polygon(points: Sequence[Vec], paths: object = None) -> Solid:
    """A 2D polygon through the points."""
    if paths is not None:
        raise NotImplementedError("polygon(paths=...) is not supported by the OCCT backend")
    outline = b3d.Wire.make_polygon([(float(p[0]), float(p[1]), 0.0) for p in points], close=True)
    return Solid(_upward(b3d.Face(outline)), flat=True)


def _upward(face: Face) -> Face:
    """``face`` with its normal along +z (a polygon's winding decides it)."""
    return -face if face.normal_at().Z < 0 else face


def union(*objects: Solid | Sequence[Solid]) -> Solid:
    """The union of the objects (or of one list of them)."""
    flat = [o for item in objects for o in _many(item)]
    if not flat:
        raise ValueError("union of nothing: give it at least one solid")
    return flat[0] | flat[1:] if len(flat) > 1 else flat[0]


def translate(objects: Solid | Sequence[Solid], v: Vec) -> Solid:
    """``objects`` (united) moved by the vector ``v``: the function form of :meth:`Solid.translate`."""
    return union(objects).translate(v)


def mirror(objects: Solid | Sequence[Solid], v: Vec) -> Solid:
    """``objects`` (united) mirrored: the function form of :meth:`Solid.mirror`."""
    return union(objects).mirror(v)


def multmatrix(objects: Solid | Sequence[Solid], m: Sequence[Sequence[float]]) -> Solid:
    """``objects`` (united) moved by the 4×4 matrix ``m``, as :meth:`Solid.align` does."""
    return union(objects).align(m)


def rotate_extrude(
    sketch: Solid | Sequence[Solid],
    angle: float = 360,
    fn: int | None = None,
    convexity: int | None = None,
) -> Solid:
    """A 2D sketch (or a list of them, united) revolved about the z axis, as OpenSCAD does it: the
    sketch's x is the radius and its y becomes z; ``angle`` (degrees) is measured from +x,
    counterclockwise (clockwise if negative), and 360 or more is a full turn. The sketch must lie
    on one side of the axis (x ≥ 0, or x ≤ 0)."""
    if _polygon_fn(fn):
        raise NotImplementedError(
            "a rotate_extrude of fn <= 8 (a polygonal turn) is not supported by the OCCT backend"
        )
    flat = sketch if isinstance(sketch, Solid) else union(*sketch)
    bounds = flat.shape.bounding_box()
    if bounds.min.X < -1e-6 and bounds.max.X > 1e-6:
        raise ValueError(
            f"rotate_extrude: the sketch must not cross the axis (x from {bounds.min.X:g} to {bounds.max.X:g})"
        )
    axis = gp_Ax1(_origin(), gp_Dir(0, 0, 1 if angle >= 0 else -1))
    turn = math.radians(abs(angle))
    solids = []
    for face in flat.rotate([90, 0, 0]).shape.faces():  # the profile stands in the x-z plane
        if turn >= math.tau - 1e-9:
            revolved = BRepPrimAPI_MakeRevol(face.wrapped, axis)
        else:
            revolved = BRepPrimAPI_MakeRevol(face.wrapped, axis, turn)
        solid = b3d.Shape.cast(revolved.Shape())
        if solid.volume < 0:  # a profile left of the axis turns the solid inside out
            solid = b3d.Shape.cast(solid.wrapped.Reversed())
        solids.append(solid)
    return Solid(solids[0] if len(solids) == 1 else b3d.Compound(solids))


def paint(*args: Any, **kwargs: Any) -> Solid:
    """``color(solid, value)``: the function form of :meth:`Solid.color`."""
    solid, *rest = args
    painted: Solid = solid.color(*rest, **kwargs)
    return painted


def linear_extrude(
    sketch: Solid | Sequence[Solid],
    height: float,
    center: bool = False,
    twist: float | None = None,
    scale: float | None = None,
    convexity: int | None = None,
    slices: int | None = None,
    fn: int | None = None,
) -> Solid:
    """A 2D sketch (or a list of them, united) extruded ``height`` along +z (``center``: about z = 0)."""
    if twist or (scale not in (None, 1)):
        raise NotImplementedError("linear_extrude with twist or scale is not supported by the OCCT backend")
    flat = sketch if isinstance(sketch, Solid) else union(*sketch)
    solids = []
    for face in flat.shape.faces():
        prism = BRepPrimAPI_MakePrism(_upward(face).wrapped, gp_Vec(0, 0, height))
        solids.append(b3d.Shape.cast(prism.Shape()))
    shape = solids[0] if len(solids) == 1 else b3d.Compound(solids)
    result = Solid(shape)
    return result.translate([0, 0, -height / 2]) if center else result


# --- hull ---------------------------------------------------------------------------------------


def hull(*objects: Solid | Sequence[Solid]) -> Solid:
    """The convex hull of the objects: exact for 2D sketches; faceted for 3D solids (in the B-rep,
    enclosing them up to :data:`HULL_MARGIN` outside their curved surfaces)."""
    items = [o for item in objects for o in _many(item)]
    if all(item.flat for item in items):
        edges = [edge for item in items for face in item.shape.faces() for edge in face.outer_wire().edges()]
        return Solid(_upward(b3d.Face(b3d.Wire.make_convex_hull(edges))), flat=True)
    return Solid._composite(_mesh.hull([item.body() for item in items]), items, _exact_hull)


def _exact_hull(items: list[Solid]) -> Solid:
    """The B-rep of a 3D hull: the hull of the meshes of B-rep solids, as a polyhedron (coplanar triangles merged)."""
    import manifold3d

    points = np.vstack([_hull_points(item.shape) for item in items])
    _, unique = np.unique(np.round(points, 6), axis=0, return_index=True)
    surface = manifold3d.Manifold.hull_points(points[unique]).to_mesh64()  # to_mesh() rounds to 32 bits
    vertices = np.asarray(surface.vert_properties)[:, :3]
    faces = [
        b3d.Face(b3d.Wire.make_polygon([tuple(map(float, vertices[i])) for i in triangle], close=True))
        for triangle in np.asarray(surface.tri_verts)
    ]
    shell = b3d.Shell(faces)
    solid = b3d.Solid(shell)
    if solid.volume < 0:
        solid = b3d.Solid(b3d.Shell([-f for f in faces]))
    return Solid(solid.clean())


def _hull_points(shape: Shape) -> NDArray[np.float64]:
    """The points a hull of ``shape`` is made of: the vertices of its mesh, those on curved faces
    pushed out by :data:`HULL_MARGIN`.

    A facet between points on a curved surface runs just inside it, so a union of the hull with
    what it wraps would leave slivers that cannot be meshed. A push stays in the planes of the flat
    faces at the point, so those keep their place.
    """
    _closed_mesh(shape, HULL_TOLERANCE, HULL_ANGLE)
    on_planes: dict[tuple[float, ...], list[NDArray[np.float64]]] = {}
    on_curves: dict[tuple[float, ...], list[NDArray[np.float64]]] = {}
    position: dict[tuple[float, ...], NDArray[np.float64]] = {}
    for face in shape.faces():
        location = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face.wrapped, location)
        if mesh is None:
            continue
        transform = location.Transformation()
        planar = _is_planar(face)
        for k in range(1, mesh.NbNodes() + 1):
            node = mesh.Node(k).Transformed(transform)
            point = np.array([node.X(), node.Y(), node.Z()])
            key = tuple(np.round(point, 6))
            position[key] = point
            normal = _node_normal(face, mesh, k)
            if normal is not None:
                (on_planes if planar else on_curves).setdefault(key, []).append(normal)
    result = []
    for key, point in position.items():
        pushed = False
        for normal in on_curves.get(key, []):
            direction = normal
            for flat in _orthonormal(on_planes.get(key, [])):
                direction = direction - float(direction @ flat) * flat
            length = float(direction @ direction)
            if length > 1e-4:  # else the curve is tangent to the flat face: nothing sticks out
                result.append(point + HULL_MARGIN * direction / max(length, 0.25))
                pushed = True
        if not pushed:
            result.append(point)
    return np.asarray(result)


def _node_normal(face: Shape, mesh: Any, k: int) -> NDArray[np.float64] | None:
    """The outward unit normal of ``face`` at node ``k`` of its triangulation."""
    surface = BRepGProp_Face(face.wrapped)
    uv = mesh.UVNode(k)
    low_u, high_u, low_v, high_v = BRepTools.UVBounds_s(face.wrapped)
    u, v = uv.X(), uv.Y()
    for nudge in (0.0, 1e-6):  # at a pole of a sphere there is no normal: take it from just beside it
        point, normal = gp_Pnt(), gp_Vec()
        surface.Normal(u + nudge * ((low_u + high_u) / 2 - u), v + nudge * ((low_v + high_v) / 2 - v), point, normal)
        if normal.Magnitude() > 1e-9:
            return np.asarray([normal.X(), normal.Y(), normal.Z()], dtype=np.float64) / float(normal.Magnitude())
    return None


def _orthonormal(vectors: list[NDArray[np.float64]]) -> list[NDArray[np.float64]]:
    """An orthonormal basis of the space the vectors span."""
    basis: list[NDArray[np.float64]] = []
    for vector in vectors:
        rest = vector
        for other in basis:
            rest = rest - float(rest @ other) * other
        length = float(np.linalg.norm(rest))
        if length > 1e-3:
            basis.append(rest / length)
    return basis


# --- offsets ------------------------------------------------------------------------------------


def _offset_sketch(sketch: Solid, amount: float, *, round_corners: bool, chamfer: bool = False) -> Solid:
    """``sketch`` grown by ``amount`` (shrunk if negative): exact curves where no outline merges,
    splits or loses a piece, and polygons (Clipper's, as OpenSCAD makes them) where one does.
    OpenCASCADE's wire offset fails or crashes on those, and chamfered outlines overlap
    themselves, so Clipper says beforehand."""
    faces = sketch.shape.faces()
    if amount == 0 or not faces:
        return sketch
    grown = _clipper_offset(_cross_section(sketch.shape), amount, round_corners, chamfer)
    if _keeps_outlines(sketch.shape, amount):
        try:
            exact = _union_faces(
                [_chamfered_offset(f, amount) if chamfer else _offset_face(f, amount, round_corners) for f in faces]
            )
        except Exception:  # OpenCASCADE gave up: the polygons will do
            pass
        else:
            if _same_area(exact.shape, grown):
                return exact
    return _sketch_from_polygons(grown)


def _union_faces(faces: Sequence[Shape]) -> Solid:
    """The faces as one sketch, overlapping ones merged."""
    if not faces:
        return Solid(b3d.Compound([]), flat=True)
    return union([Solid(face, flat=True) for face in faces])


def _cross_section(shape: Shape) -> Any:
    """A sketch as Clipper's polygons."""
    import manifold3d

    return manifold3d.CrossSection([np.asarray(o) for o in _outlines(shape)])


def _clipper_offset(section: Any, amount: float, round_corners: bool, chamfer: bool = False) -> Any:
    import manifold3d

    join = manifold3d.JoinType.Round if round_corners else manifold3d.JoinType.Miter
    if chamfer:
        join = manifold3d.JoinType.Square  # cuts at ``amount`` from the corner, as OpenSCAD's chamfer
    # facets per turn that keep a rounded corner within the outline tolerance
    segments = max(16, math.ceil(math.pi / math.acos(1 - min(OUTLINE_TOLERANCE / abs(amount), 0.5))))
    return section.offset(amount, join, 1e6, segments)


def _keeps_outlines(shape: Shape, amount: float) -> bool:
    """Whether offsetting by ``amount`` leaves every outline and hole in one piece, none of them
    merged or new, and nothing lost: offsetting back with sharp corners restores the area."""
    section = _cross_section(shape)
    there = _clipper_offset(section, amount, False)
    outlines = _outlines(shape)
    if there.num_contour() != len(outlines):
        return False
    back = _clipper_offset(there, -amount, False)
    slack = OUTLINE_TOLERANCE * _outline_length(outlines)
    return bool(back.num_contour() == len(outlines) and abs(back.area() - section.area()) <= slack)


def _same_area(shape: Shape, section: Any) -> bool:
    """Whether the exact sketch ``shape`` covers what Clipper says it should."""
    slack = 2 * OUTLINE_TOLERANCE * _outline_length(_outlines(shape))
    return bool(abs(sum(float(face.area) for face in shape.faces()) - section.area()) <= slack)


def _outline_length(outlines: Sequence[Sequence[Sequence[float]]]) -> float:
    return sum(math.dist(a, b) for o in outlines for a, b in zip(o, [*o[1:], o[0]], strict=True))


def _sketch_from_polygons(section: Any) -> Solid:
    """Clipper's polygons as a sketch: one face per outline, with its holes."""
    faces = []
    for part in section.decompose():
        polygons = sorted(part.to_polygons(), key=_signed_area, reverse=True)  # the outline first
        if not polygons:  # an offset that leaves nothing
            continue
        wires = [b3d.Wire.make_polygon([(float(x), float(y), 0.0) for x, y in p], close=True) for p in polygons]
        faces.append(_upward(b3d.Face(wires[0], wires[1:]) if len(wires) > 1 else b3d.Face(wires[0])))
    return Solid(_compound(faces) if faces else b3d.Compound([]), flat=True)


def _offset_face(face: Face, amount: float, round_corners: bool) -> Shape:
    """``face`` grown by ``amount``, its corners rounded or sharp."""
    kind = b3d.Kind.ARC if round_corners else b3d.Kind.INTERSECTION
    outer = face.outer_wire().offset_2d(amount, kind=kind)
    holes = [inner.offset_2d(-amount, kind=kind) for inner in face.inner_wires()]
    return _upward(b3d.Face(outer, holes) if holes else b3d.Face(outer))


def _chamfered_offset(face: Face, delta: float) -> Shape:
    """A polygon grown by ``delta`` with every convex corner cut square to its bisector, at distance
    ``delta`` from the corner (OpenSCAD's ``offset(delta=, chamfer=true)``)."""
    points = _corners(face)
    if _signed_area(points) < 0:
        points = points[::-1]
    count = len(points)
    result: list[tuple[float, float]] = []
    for i in range(count):
        previous, corner, following = points[i - 1], points[i], points[(i + 1) % count]
        incoming = _unit(np.subtract(corner, previous))
        outgoing = _unit(np.subtract(following, corner))
        n1 = np.array([incoming[1], -incoming[0]])  # outward normals of a counterclockwise polygon
        n2 = np.array([outgoing[1], -outgoing[0]])
        cross = incoming[0] * outgoing[1] - incoming[1] * outgoing[0]
        if abs(cross) < 1e-12:  # collinear
            result.append((corner[0] + delta * n1[0], corner[1] + delta * n1[1]))
            continue
        bisector = _unit(n1 + n2)
        miter = np.asarray(corner) + (n1 + n2) * delta / (1 + float(n1 @ n2))
        if cross > 0 and float((miter - corner) @ bisector) > delta:  # convex: cut it at the chamfer line
            along1, along2 = _cut_points(np.asarray(corner), n1, n2, bisector, delta)
            result += [along1, along2]
        else:
            result.append((float(miter[0]), float(miter[1])))
    return _upward(b3d.Face(b3d.Wire.make_polygon([(x, y, 0.0) for x, y in result], close=True)))


def _cut_points(
    corner: NDArray[np.float64],
    n1: NDArray[np.float64],
    n2: NDArray[np.float64],
    bisector: NDArray[np.float64],
    delta: float,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """Where the chamfer line (perpendicular to the bisector, ``delta`` from the corner) meets the
    two offset edges through ``corner + delta·n``."""
    results = []
    for normal in (n1, n2):
        base = corner + delta * normal
        direction = np.array([-normal[1], normal[0]])
        # points base + t·direction with (p − corner)·bisector = delta
        t = (delta - float((base - corner) @ bisector)) / float(direction @ bisector)
        point = base + t * direction
        results.append((float(point[0]), float(point[1])))
    return results[0], results[1]


def _unit(v: Any) -> NDArray[np.float64]:
    vector = np.asarray(v, dtype=float)
    return vector / np.linalg.norm(vector)


def _signed_area(points: Sequence[Sequence[float]]) -> float:
    return sum((a[0] * b[1] - b[0] * a[1]) / 2 for a, b in zip(points, [*points[1:], points[0]], strict=True))


def _corners(face: Face) -> list[tuple[float, float]]:
    """The corners of a polygon, in order (holes and curved edges are an error)."""
    if face.inner_wires():
        raise NotImplementedError("a chamfered offset of a sketch with holes")
    wire = face.outer_wire()
    points: list[tuple[float, float]] = []
    explorer = BRepTools_WireExplorer(wire.wrapped)
    while explorer.More():
        edge = b3d.Shape.cast(explorer.Current())
        if edge.geom_type.name != "LINE":
            raise NotImplementedError("a chamfered offset of a sketch with curved edges")
        start = edge.start_point()  # (which follows the edge's orientation in the wire)
        points.append((start.X, start.Y))
        explorer.Next()
    return points


# --- sketches and files ------------------------------------------------------------------------


def osimport(path: str, fn: int | None = None) -> Solid:
    """A 2D sketch from an SVG file: 1 user unit = 1 mm, the viewBox's bottom-left corner is the
    origin. Every closed outline is a filled area however it is painted (an unclosed one only if
    it is filled); sub-paths of one element cut holes, and separate elements are united."""
    _polygon_fn(fn)
    if Path(path).suffix.lower() != ".svg":
        raise ValueError(f"osimport reads SVG files here, not {Path(path).suffix}")
    faces = _import_svg(path)
    if not faces:
        raise ValueError(f"{path} has no closed shapes")
    sketch = _union_faces(faces)
    factor = _svg_scale()
    return sketch.scale(1 / factor) if abs(factor - 1) > 1e-12 else sketch


def _import_svg(path: str) -> list[Face]:
    """The areas of an SVG's elements, y up from the bottom of the viewBox."""
    from ocpsvg.ocp import faces_from_wire_soup
    from ocpsvg.svg import wires_from_svg_document

    document = wires_from_svg_document(path, metadata_factory=None)
    upward = gp_Trsf()  # SVG's y points down: y → height − y
    upward.SetValues(1, 0, 0, 0, 0, -1, 0, document.viewbox.height, 0, 0, 1, 0)
    faces = []
    for wires, is_filled, _ in document:
        outlines = [w for w in wires if is_filled or BRep_Tool.IsClosed_s(w)]
        if not outlines:
            continue
        for face in faces_from_wire_soup(outlines):
            moved = BRepBuilderAPI_Transform(face, upward, True).Shape()
            faces.append(_upward(b3d.Face(TopoDS.Face(moved))))
    return faces


@functools.cache
def _svg_scale() -> float:
    """The error of the SVG importer's millimeter: it reads a 1000 mm square as this many mm, not 1000."""
    with tempfile.TemporaryDirectory() as folder:
        calibration = Path(folder) / "calibration.svg"
        calibration.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="1000mm" height="1000mm" viewBox="0 0 1000 1000">'
            '<path d="M0,0 H1000 V1000 H0 Z"/></svg>'
        )
        box = _import_svg(str(calibration))[0].bounding_box()
    return float(box.max.X) / 1000


def exact_size(solid: Solid) -> tuple[float, float, float]:
    """The extent of the bounding box of ``solid`` along x, y and z, exact also for a boolean result: its
    B-rep is built for it (the cut list asks; ``Solid.size`` stays the mesh's, which is free). If
    OpenCASCADE cannot build it, the mesh's extent: this never raises."""
    try:
        return solid.exact().size
    except RuntimeError:  # BooleanError, or a surface that cannot be built
        return solid.size


def export_step(root: StepNode, path: str) -> None:
    """Write a tree of parts and assemblies as STEP (names, face colors, placements, shared shapes)."""
    from cadder.cad._occt_step import write_step

    write_step(root, path)


def export(solid: Solid, path: str) -> None:
    """Write ``solid`` to ``path``: an ASCII STL (``.stl``), a STEP file (``.step``, ``.stp``) or
    OpenCASCADE's own BREP file (``.brep``: the exact solid, without colors)."""
    suffix = Path(path).suffix.lower()
    if suffix == ".brep":
        BRepTools.Write_s(solid.baked().shape.wrapped, str(path))
        return
    if suffix in (".step", ".stp"):
        export_step(StepNode(Path(path).stem, solid), path)
        return
    if suffix != ".stl":
        raise ValueError(f"the OCCT backend exports .stl, .step and .brep, not {suffix or path}")
    # a B-rep is written as OpenCASCADE triangulates it (manifold3d, which carries the mesh of a moved
    # one, may flip diagonals)
    points, triangles, _ = _closed_mesh(solid.shape) if solid._make is None else solid.body().arrays()
    corners = points[triangles]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    normals = normals / np.where(lengths > 0, lengths, 1)[:, None]
    lines = ["solid part"]
    for normal, triangle in zip(normals, corners, strict=True):
        lines.append("facet normal {:.9e} {:.9e} {:.9e}\n outer loop".format(*normal))
        lines += ["  vertex {:.9e} {:.9e} {:.9e}".format(*corner) for corner in triangle]
        lines.append(" endloop\nendfacet")
    lines.append("endsolid part")
    Path(path).write_text("\n".join(lines) + "\n")


# --- tessellation -------------------------------------------------------------------------------


def _closed_mesh(
    shape: Shape, tolerance: float = MESH_TOLERANCE, angle: float = MESH_ANGLE
) -> tuple[NDArray[np.float64], NDArray[np.int64], list[int]]:
    """:func:`_triangulate` of a 3D solid, meshed again more finely if it has holes; a
    ``RuntimeError`` if it still does."""
    for finer in (1.0, 0.5, 0.1):
        if finer < 1.0:
            BRepTools.Clean_s(shape.wrapped)
        mesh = _triangulate(shape, tolerance * finer, angle)
        if _is_closed(mesh[1]):
            return mesh
    raise RuntimeError("the surface of this solid cannot be meshed without holes (it has degenerate faces)")


def _is_closed(triangles: NDArray[np.int64]) -> bool:
    """Whether every edge is run through as often one way as the other: no holes."""
    edges = triangles[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    forward = edges[np.lexsort((edges[:, 1], edges[:, 0]))]
    backward = edges[:, ::-1][np.lexsort((edges[:, 0], edges[:, 1]))]
    return bool(np.array_equal(forward, backward))


def _triangulate(
    shape: Shape, tolerance: float = MESH_TOLERANCE, angle: float = MESH_ANGLE
) -> tuple[NDArray[np.float64], NDArray[np.int64], list[int]]:
    """Welded vertices, triangles (outward-facing) and the index of the face each came from.

    Where OpenCASCADE's mesher leaves holes in a flat face (seen on a large face with many
    outlines), the face is triangulated again from its own boundary points."""
    BRepMesh_IncrementalMesh(shape.wrapped, tolerance, False, angle, True)
    corners: list[tuple[float, float, float]] = []
    triangles: list[tuple[int, int, int]] = []
    owners: list[int] = []
    first_corner: dict[int, int] = {}
    faces = shape.faces()
    for number, face in enumerate(faces):
        location = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face.wrapped, location)
        if mesh is None:
            continue
        transform = location.Transformation()
        base = first_corner[number] = len(corners)
        for k in range(1, mesh.NbNodes() + 1):
            node = mesh.Node(k).Transformed(transform)
            corners.append((node.X(), node.Y(), node.Z()))
        reverse = face.wrapped.Orientation() == TopAbs_Orientation.TopAbs_REVERSED
        for k in range(1, mesh.NbTriangles() + 1):
            a, b, c = mesh.Triangle(k).Get()
            triangles.append(
                (base + a - 1, base + c - 1, base + b - 1) if reverse else (base + a - 1, base + b - 1, base + c - 1)
            )
            owners.append(number)
    if not corners:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64), []
    # Corners within 1e-7 mm are one vertex, but it keeps its own coordinates (snapped to the grid moved
    # bodies are on): rounding them to 1e-7 would put a face a hair from the same face of a moved body.
    _, first, inverse = np.unique(np.round(np.asarray(corners), 7), axis=0, return_index=True, return_inverse=True)
    welded = np.round(np.asarray(corners)[first], SNAP_DECIMALS)
    result = _welded(inverse.reshape(-1), triangles, owners)
    if _is_closed(result[0]):
        return welded, result[0], result[1]
    again = {number: faces[number] for number in _open_faces(*result) if _is_planar(faces[number])}
    if again:
        kept = [(t, o) for t, o in zip(triangles, owners, strict=True) if o not in again]
        for number, face in again.items():
            for a, b, c in _flat_triangles(face, np.asarray(corners[first_corner[number] :])):
                base = first_corner[number]
                kept.append(((base + a, base + b, base + c), number))
        result = _welded(inverse.reshape(-1), [t for t, _ in kept], [o for _, o in kept])
    return welded, result[0], result[1]


def _welded(
    weld: NDArray[np.intp], triangles: list[tuple[int, int, int]], owners: list[int]
) -> tuple[NDArray[np.int64], list[int]]:
    """The triangles on welded vertices, without those the welding made degenerate."""
    index = weld[np.asarray(triangles, dtype=np.int64)]
    keep = (index[:, 0] != index[:, 1]) & (index[:, 1] != index[:, 2]) & (index[:, 0] != index[:, 2])
    return index[keep], [o for o, k in zip(owners, keep, strict=True) if k]


def _open_faces(triangles: NDArray[np.int64], owners: list[int]) -> set[int]:
    """The faces at edges that are not run through as often one way as the other."""
    balance: dict[tuple[int, int], int] = {}
    at: dict[tuple[int, int], set[int]] = {}
    for (a, b, c), owner in zip(triangles.tolist(), owners, strict=True):
        for start, end in ((a, b), (b, c), (c, a)):
            edge = (start, end) if start < end else (end, start)
            balance[edge] = balance.get(edge, 0) + (1 if start < end else -1)
            at.setdefault(edge, set()).add(owner)
    return {owner for edge, count in balance.items() if count for owner in at[edge]}


def _flat_triangles(face: Shape, nodes: NDArray[np.float64]) -> list[tuple[int, int, int]]:
    """A planar face's triangles (as indices of its mesh ``nodes``), made from the points the mesher
    put on its outlines."""
    import manifold3d

    location = TopLoc_Location()
    mesh = BRep_Tool.Triangulation_s(face.wrapped, location)
    plane = BRepAdaptor_Surface(face.wrapped).Plane()
    axes = np.array([plane.XAxis().Direction().Coord(), plane.YAxis().Direction().Coord()])
    loops = []
    for wire in face.wires():
        loop: list[int] = []
        explorer = BRepTools_WireExplorer(wire.wrapped, face.wrapped)
        while explorer.More():
            boundary = BRep_Tool.PolygonOnTriangulation_s(explorer.Current(), mesh, location)
            along = [boundary.Node(k) - 1 for k in range(1, boundary.NbNodes() + 1)]
            if explorer.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
                along.reverse()
            loop += along[:-1]
            explorer.Next()
        loops.append(loop)
    flat = nodes[: mesh.NbNodes()] @ axes.T
    areas = [_signed_area(flat[loop].tolist()) for loop in loops]
    outer = int(np.argmax(np.abs(areas)))
    for number, loop in enumerate(loops):  # the outline counterclockwise, holes clockwise
        if (areas[number] > 0) != (number == outer):
            loop.reverse()
    order = [node for loop in loops for node in loop]
    triangles = np.asarray(manifold3d.triangulate([flat[loop] for loop in loops]))
    reverse = face.wrapped.Orientation() == TopAbs_Orientation.TopAbs_REVERSED
    return [(order[a], order[c], order[b]) if reverse else (order[a], order[b], order[c]) for a, b, c in triangles]


def _outlines(shape: Shape) -> list[list[list[float]]]:
    """The outlines of the faces of a sketch: outer ones counterclockwise, holes clockwise."""
    outlines: list[list[list[float]]] = []
    for face in shape.faces():
        for wire, outer in [(face.outer_wire(), True), *((w, False) for w in face.inner_wires())]:
            points = _discretize(wire)
            if (_signed_area(points) > 0) != outer:
                points.reverse()
            outlines.append([[x, y] for x, y in points])
    return outlines


def _discretize(wire: Wire) -> list[tuple[float, float]]:
    """The points along a wire, within :data:`OUTLINE_TOLERANCE` of its curves, one per vertex first."""
    points: list[tuple[float, float]] = []
    explorer = BRepTools_WireExplorer(wire.wrapped)
    while explorer.More():
        edge = explorer.Current()
        curve = BRepAdaptor_Curve(edge)
        sampler = GCPnts_QuasiUniformDeflection(curve, OUTLINE_TOLERANCE)
        along = [
            (curve.Value(sampler.Parameter(k)).X(), curve.Value(sampler.Parameter(k)).Y())
            for k in range(1, sampler.NbPoints() + 1)
        ]
        if edge.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
            along.reverse()
        points += along[:-1]
        explorer.Next()
    return points
