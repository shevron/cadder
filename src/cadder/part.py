"""Parts: what a project makes or buys, with everything the checks need to know about it.

* :class:`Part`: a :class:`~cadder.component.Component` with geometry. ``part.solid()`` is the
  geometry in the part's model frame (where its handles are, and where assemblies place it);
  ``part.print_solid()`` turns it onto the print bed or cutting sheet by ``print_pose``. Its
  :class:`PartKind` (printed, cut, sheet, purchased, reference) decides which outputs list it and
  which of the project tests check it.
* :class:`PurchasedPart`: bought, not made (no STL); :mod:`cadder.hardware` subclasses it.
* :class:`MaterialPart`: a concrete part of a known material (a plywood or metal plate, a tube
  cut to length, a purchased part, a print; its ``kind`` says which), with an optional
  :class:`FemSpec`: load cases, how it is held (joints or supports), allowed deflections and the stiff bodies
  fastened to it (:class:`RigidBody`, such as a motor on its plate).
* :class:`PrintedPart`: an FDM print, adding the print profile and the build direction (layer
  normal), which is also the material's axis.

Units: mm, N, MPa, degrees, mm/s². Loads, supports and limits are given in the part's analysis
frame (:attr:`MaterialPart.frame`): its output frame (the STL) or the installed frame (its model
frame, where it sits in assemblies and loads are easiest to state).
"""

import contextlib
import dataclasses
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import ClassVar, Literal, Self

import numpy as np

from cadder import cad
from cadder.cad import Solid
from cadder.component import Component, transform_handles
from cadder.geometry import lever_couple
from cadder.handles import Handle, compose, mirror_matrix
from cadder.joints import AnyJoint, Handles, JointError
from cadder.materials import Material, PrintProfile
from cadder.miters import NO_MITER, Miter, end_miters
from cadder.naming import CUST, VEND, BomInfo, check_ipn, humanize, slug
from cadder.outlines import Outline, sheet_outline
from cadder.regions import Cylinder, Region
from cadder.types import Axes, Frame, Matrix, Vec3

#: The solid of every part built so far: equal parts (the screws of one size, however many instances
#: an assembly has) are one solid, built and meshed once
_SOLIDS: dict[Component, Solid] = {}

#: Safety factor on strength when a part doesn't state one: deliberately large while the
#: material values are assumed.
DEFAULT_SAFETY_FACTOR = 3.0
#: Allowed displacement when a part states no limits (mm).
DEFAULT_DISPLACEMENT_LIMIT_MM = 0.1
#: Field metadata: :func:`plain` leaves the field out while it has its default, so adding such
#: a field doesn't change the spec hashes (and verdicts) of parts that don't use it.
OMIT_DEFAULT = "omit_default"


class PartKind(StrEnum):
    """How a part comes to be: what lists it and what the project tests check on it."""

    #: 3D-printed: an STL, print plates, and the printing tests (one piece, on the bed, fits it)
    PRINTED = "printed"
    #: cut to length from stock (tube, bar, lumber): the cut list gives its length
    CUT = "cut"
    #: cut from sheet or plate (plywood, sheet metal): the cut list gives its outline
    SHEET = "sheet"
    #: bought ready-made: the bill of materials only
    PURCHASED = "purchased"
    #: existing geometry modeled for context (a wall, a floor): shown in assemblies and the
    #: studio, but in no bill of materials, cut list or print plate
    REFERENCE = "reference"

    @property
    def printed(self) -> bool:
        """It is printed: exported as STL and laid out on print plates."""
        return self is PartKind.PRINTED

    @property
    def cut(self) -> bool:
        """It is on the cut list (cut stock or sheet)."""
        return self in (PartKind.CUT, PartKind.SHEET)

    @property
    def made(self) -> bool:
        """The project makes it (printed or cut): its registered part is the one it makes."""
        return self.printed or self.cut

    @property
    def listed(self) -> bool:
        """It is in the bill of materials (everything but reference geometry)."""
        return self is not PartKind.REFERENCE


@dataclass(frozen=True)
class CutPiece:
    """A cut part as the cut list gives it: what it is cut from and its size (mm)."""

    stock: str  #: what it is cut from: "Square tube 40×40×2", "Plywood 18 mm"
    material: str  #: "" if the part names none
    length_mm: float  #: a cut part's length; a sheet part's longer side
    width_mm: float | None = None  #: a sheet part's shorter side (None: cut to length)
    #: a sheet part's longer side is its x side in the output frame, which is along the grain
    #: (:meth:`Part.cut_piece`); False: the grain runs along the shorter side
    lengthwise: bool = True
    #: how a cut part's two ends lean from a square cut (:mod:`cadder.miters`); its ``length_mm``
    #: is long point to long point, the length of bar it takes
    start_miter: Miter = NO_MITER
    end_miter: Miter = NO_MITER
    #: a sheet part's true shape if it is not a rectangle (:mod:`cadder.outlines`); ``length_mm`` and
    #: ``width_mm`` are then its bounding rectangle
    outline: Outline | None = None
    #: a cut part's cross section, its two sides (smaller first; (0, 0): not known), which says how
    #: wide a strip it is when it is ripped from a board (:class:`~cadder.cutplan.SheetSpec`); not
    #: part of what makes two cut pieces equal
    section_mm: tuple[float, float] = field(default=(0.0, 0.0), compare=False)

    @property
    def size(self) -> str:
        """``"600"`` or ``"400 × 300"``."""
        return _mm(self.length_mm) + ("" if self.width_mm is None else f" × {_mm(self.width_mm)}")


@dataclass(frozen=True)
class Force:
    """A force spread over the faces of a region (total vector, N)."""

    region: Region
    vector: Vec3
    #: Bearing load (an axle in a bore): the share of each face falls off with the cosine of the
    #: angle between its normal and the force, so it is zero at the edges of the contact.
    bearing: bool = False


@dataclass(frozen=True)
class Moment:
    """A pure couple applied to the faces of a region as linearly varying forces (N·mm)."""

    region: Region
    vector: Vec3


@dataclass(frozen=True)
class Acceleration:
    """Inertial load of the whole part from an acceleration (mm/s²)."""

    vector: Vec3


def axes_label(axes: Axes) -> str:
    """The axes marked in ``axes``, e.g. ``yz``."""
    return "".join(name for name, marked in zip("xyz", axes, strict=True) if marked)


@dataclass(frozen=True)
class RigidBody:
    """A stiff body fastened to the part, such as a motor screwed to its plate: the mesh nodes on
    its ``seats`` (the clamped areas, e.g. :func:`cadder.regions.clamp_zone`) move with it as one
    rigid body. Its loads (:class:`RigidLoad`) act on it, and its limits
    (:class:`RigidShiftLimit`, :class:`RigidTiltLimit`) judge its motion, at ``reference``: the
    point that matters, such as a pulley's belt center.

    With ``held`` (x, y, z) the body is held at its reference along the marked axes, free to turn
    about it: a pin or a ball joint. A hinge's leaf held at its pin, a cable's eye held along the
    cable: the part is held through the body's seats, without the couples a support on the part's
    faces would carry."""

    name: str
    seats: tuple[Region, ...]
    reference: Vec3
    description: str
    held: Axes = field(default=(False, False, False), metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True)
class RigidLoad:
    """A force (N) acting at ``point`` (default: the body's reference) and a couple (N·mm) on a
    :class:`RigidBody`; the body carries them to its seats."""

    body: str
    force: Vec3 = (0.0, 0.0, 0.0)
    moment: Vec3 = (0.0, 0.0, 0.0)
    point: Vec3 | None = None


Load = Force | Moment | Acceleration | RigidLoad


def _unit(vector: Sequence[float]) -> Vec3:
    """``vector`` scaled to length 1."""
    length = math.sqrt(sum(c * c for c in vector))
    return vector[0] / length, vector[1] / length, vector[2] / length


@dataclass(frozen=True)
class LoadCase:
    """Loads that act together, with where the numbers come from."""

    name: str
    description: str
    loads: tuple[Load, ...]
    source: str
    assumed: bool = True  #: the magnitudes are assumptions, not measurements
    sustained: bool = False  #: acts continuously (creep applies), vs. a short peak
    safety_factor: float | None = None  #: overrides the part's


@dataclass(frozen=True)
class Support:
    """Faces of a region held fixed in the directions marked in ``constrain`` (x, y, z).

    With ``pushes`` (an axis direction, e.g. ``(0, 0, 1)`` for a foot resting on a base) the
    support is a resting contact along that axis: it can only push the part that way. The check
    releases the nodes it would have to pull and solves again until every node it holds is pushed
    (and none it released is pressed into the base).

    With ``preload`` (a force along one constrained axis, N, e.g. ``(0, 0, -150)``) the support is
    the seat of a screw's head that clamps the part to a push-only base. First the preload alone
    squeezes the part onto its base, with the seat free along that axis. Then, in every load case,
    the seat stays where the preload left it along that axis: the screw is far stiffer than a
    printed part, so its head barely moves once tightened.

    A push-only support with ``clearance_mm`` has play: its base is that far from the part, which
    touches it only after moving that far toward it.

    With ``stiffness_n_mm3`` the support gives instead of holding rigidly: along each axis it
    holds, it pushes back with that pressure (MPa) per mm the part moves. A push-only one is an
    elastic seat. A rigid support's sharp edge puts a stress peak in the part that grows as the
    mesh gets finer, and a small rigid patch (a screw) also stops the part's face from turning or
    stretching under it; a real seat or screw gives a little. A seat of thickness ``t`` (or, for
    a large block, the width of the bearing) in a material of modulus ``E`` across its face has a
    stiffness of about ``E / t``; a screw, about its slip modulus (N/mm) over the patch's area.

    With ``radial`` the support is a pin in a hole (``"outward"``: the pin pushes the hole's wall
    away from the axis) or a bore round a pin (``"inward"``): on a :class:`~cadder.regions.Cylinder`
    region, the faces are held only along the radius through each node, and only pushed
    (push-only, as with ``pushes``). Frictionless: the part slides along the axis and turns about
    it freely, so the support carries no moment about the axis and puts no peak at the edge of a
    held patch. It holds nothing along the axis; another support must. ``constrain`` stays as is.
    """

    name: str
    region: Region
    description: str
    constrain: Axes = (True, True, True)
    pushes: Vec3 | None = field(default=None, metadata={OMIT_DEFAULT: True})
    preload: Vec3 | None = field(default=None, metadata={OMIT_DEFAULT: True})
    #: a push-only support's play (mm): the part touches its base only after moving this far toward
    #: it (a tread in a housing with clearance, a stage in its guide)
    clearance_mm: float = field(default=0.0, metadata={OMIT_DEFAULT: True})
    #: the support's stiffness (N/mm³: pressure per mm the part moves); 0 is rigid
    stiffness_n_mm3: float = field(default=0.0, metadata={OMIT_DEFAULT: True})
    #: a radial, push-only, frictionless support on a cylinder: a pin in a hole (``"outward"``) or a
    #: bore round a pin (``"inward"``)
    radial: Literal["outward", "inward"] | None = field(default=None, metadata={OMIT_DEFAULT: True})

    def __post_init__(self) -> None:
        """A push-only support pushes, and a preload acts, along one of the constrained axes; a
        radial one is on a cylinder and is nothing else."""
        if self.radial is not None:
            plain_support = Support(self.name, self.region, self.description)
            if (
                self.radial not in ("outward", "inward")
                or not isinstance(self.region, Cylinder)
                or dataclasses.replace(self, radial=None) != plain_support
            ):
                raise ValueError(
                    f"support {self.name}: radial is 'outward' or 'inward', on a Cylinder region, with no constrain, "
                    "pushes, preload, clearance or stiffness"
                )
        if self.pushes is not None:
            axis = push_axis(self.pushes)
            if axis is None or not self.constrain[axis]:
                raise ValueError(
                    f"support {self.name}: pushes must be a constrained axis direction, got {self.pushes}"
                )
        if self.clearance_mm and (self.pushes is None or self.clearance_mm < 0):
            raise ValueError(f"support {self.name}: clearance_mm needs a push-only support and must be >= 0")
        if self.stiffness_n_mm3 and (self.preload is not None or self.stiffness_n_mm3 < 0):
            raise ValueError(f"support {self.name}: stiffness_n_mm3 must be >= 0, and not on a screw's preloaded seat")
        if self.preload is not None:
            axis = force_axis(self.preload)
            if axis is None or not self.constrain[axis] or self.pushes is not None:
                raise ValueError(
                    f"support {self.name}: preload must be a force along a constrained axis, not on a push-only "
                    f"support, got {self.preload}"
                )

    @property
    def push_only(self) -> bool:
        """It only pushes the part (``pushes`` or ``radial``): the check finds where it stays in contact."""
        return self.pushes is not None or self.radial is not None


def force_axis(force: Vec3) -> int | None:
    """The axis (0, 1, 2) a force acts along, if it has exactly one nonzero component."""
    nonzero = [i for i, c in enumerate(force) if c]
    return nonzero[0] if len(nonzero) == 1 else None


def push_axis(direction: Vec3) -> int | None:
    """The axis (0, 1, 2) of an axis direction such as ``(0, 0, -1)``, or ``None``."""
    nonzero = [i for i, c in enumerate(direction) if c]
    return nonzero[0] if len(nonzero) == 1 and abs(direction[nonzero[0]]) == 1 else None


@dataclass(frozen=True)
class DisplacementLimit:
    """Allowed displacement of the mesh nodes in a region.

    With a ``direction`` the check is on the displacement component along it (absolute value),
    otherwise on the magnitude. Several limits on one region give directional budgets.
    """

    name: str
    region: Region
    limit_mm: float
    direction: Vec3 | None = None
    load_cases: tuple[str, ...] = ()  #: empty: all load cases
    assumed: bool = True


@dataclass(frozen=True)
class RigidShiftLimit:
    """Allowed displacement (mm) of a point carried by a :class:`RigidBody` (default: its
    reference), along ``direction`` (absolute value) or as a magnitude."""

    name: str
    body: str
    limit: float
    direction: Vec3 | None = None
    point: Vec3 | None = None
    load_cases: tuple[str, ...] = ()  #: empty: all load cases
    assumed: bool = True
    unit: ClassVar[str] = "mm"

    def value(self, body: RigidBody, translation: Vec3, rotation: Vec3) -> float:
        """The displacement of the point, from the body's motion at its reference (a small
        rotation in radians)."""
        point = self.point or body.reference
        arm = tuple(point[i] - body.reference[i] for i in range(3))
        turn = lever_couple(rotation, arm)
        moved = [translation[i] + turn[i] for i in range(3)]
        if self.direction is None:
            return math.sqrt(sum(c * c for c in moved))
        unit = _unit(self.direction)
        return abs(sum(moved[i] * unit[i] for i in range(3)))


@dataclass(frozen=True)
class RigidTiltLimit:
    """Allowed angle (degrees) through which a :class:`RigidBody` turns its ``axis`` (such as a
    motor shaft): the rotation across the axis; turning about the axis itself doesn't count."""

    name: str
    body: str
    limit: float
    axis: Vec3
    load_cases: tuple[str, ...] = ()  #: empty: all load cases
    assumed: bool = True
    unit: ClassVar[str] = "°"

    def value(self, body: RigidBody, translation: Vec3, rotation: Vec3) -> float:
        """The tilt of the axis, from the body's rotation (small, in radians)."""
        unit = _unit(self.axis)
        along = sum(rotation[i] * unit[i] for i in range(3))
        across = [rotation[i] - along * unit[i] for i in range(3)]
        return math.degrees(math.sqrt(sum(c * c for c in across)))


RigidLimit = RigidShiftLimit | RigidTiltLimit


@dataclass(frozen=True)
class FemSpec:
    """What the FEM check needs besides geometry and material."""

    load_cases: tuple[LoadCase, ...]
    #: what holds the part, region by region, for what no joint describes
    supports: tuple[Support, ...] = ()
    displacement_limits: tuple[DisplacementLimit, ...] = ()
    safety_factor: float = DEFAULT_SAFETY_FACTOR
    #: Allowed displacement (mm) of the whole part when no limits are given; ``None``: strength
    #: only (parts that carry only abuse loads, where deflection doesn't matter)
    default_displacement_limit_mm: float | None = DEFAULT_DISPLACEMENT_LIMIT_MM
    #: Stiff bodies fastened to the part, and the limits on their motion
    rigid_bodies: tuple[RigidBody, ...] = ()
    rigid_limits: tuple[RigidLimit, ...] = ()
    #: Element size (mm) near loads and supports, for a part too large for cadder's default (sized
    #: for printed parts): elsewhere elements are ``GRADING`` times as large. About a third of
    #: the thinnest wall that carries load; ``None``: the default
    mesh_size_mm: float | None = None
    #: How the part is joined to what holds it (:mod:`cadder.joints`), by its handles: the check makes the supports
    joints: tuple[AnyJoint, ...] = ()

    def __post_init__(self) -> None:
        """Check names, supports and references between the pieces."""
        if self.mesh_size_mm is not None and self.mesh_size_mm <= 0:
            raise ValueError("mesh_size_mm must be > 0")
        names = [c.name for c in self.load_cases]
        if not names or len(set(names)) != len(names):
            raise ValueError("load case names must be unique and there must be at least one")
        if not self.supports and not self.joints and not any(any(b.held) for b in self.rigid_bodies):
            raise ValueError("a part needs at least one joint or support (or a held rigid body)")
        labels = [joint.label for joint in self.joints]
        if len(set(labels)) != len(labels):
            raise ValueError(f"joint names must be unique, got {', '.join(labels)}: give one a name")
        known = set(names)
        for limit in self.displacement_limits:
            if limit.limit_mm <= 0 or not set(limit.load_cases) <= known:
                raise ValueError(f"displacement limit {limit.name}: bad limit or load case name")
        bodies = [b.name for b in self.rigid_bodies]
        if len(set(bodies)) != len(bodies) or any(not b.seats for b in self.rigid_bodies):
            raise ValueError("rigid body names must be unique, and each body needs a seat")
        for rigid in self.rigid_limits:
            if rigid.limit <= 0 or rigid.body not in bodies or not set(rigid.load_cases) <= known:
                raise ValueError(f"limit {rigid.name}: bad limit, rigid body or load case name")
        for case in self.load_cases:
            for load in case.loads:
                if isinstance(load, RigidLoad) and load.body not in bodies:
                    raise ValueError(f"load case {case.name}: no rigid body {load.body!r}")

    def rigid_body(self, name: str) -> RigidBody:
        """The rigid body called ``name``."""
        return next(b for b in self.rigid_bodies if b.name == name)

    def describe(self) -> list[str]:
        """Its lines in a part's summary."""
        lines = [f"  safety factor {self.safety_factor:g}"]
        for case in self.load_cases:
            kind = "sustained" if case.sustained else "peak"
            lines.append(f"  load case {case.name} ({kind}): {case.description}")
        lines += [f"  {joint.describe()}" for joint in self.joints]
        lines += [f"  support {s.name}: {s.description}" for s in self.supports]
        for limit in self.displacement_limits:
            along = f"along {limit.direction}" if limit.direction else "magnitude"
            lines.append(f"  limit {limit.name}: {limit.limit_mm:g} mm {along}")
        for body in self.rigid_bodies:
            held = f", held along {axes_label(body.held)}" if any(body.held) else ""
            lines.append(f"  rigid body {body.name} (reference {body.reference}{held}): {body.description}")
        lines += [f"  limit {r.name}: {r.limit:g} {r.unit} of rigid body {r.body}" for r in self.rigid_limits]
        return lines

    def to_dict(self, handles: Handles) -> dict[str, object]:
        """The specification as JSON-ready data, with where the ``handles`` are that its joints name."""
        limits = self.displacement_limits
        data: dict[str, object] = {
            "safety_factor": self.safety_factor,
            "load_cases": plain(self.load_cases),
            "supports": plain(self.supports),
            "displacement_limits": plain(limits),
            "default_displacement_limit_mm": None if self.has_limits else self.default_displacement_limit_mm,
        }
        if self.rigid_bodies:  # only when used, so the spec hashes of other parts don't change
            data["rigid_bodies"] = plain(self.rigid_bodies)
            data["rigid_limits"] = plain(self.rigid_limits)
        if self.joints:  # likewise
            data["joints"] = [{**_plain_fields(joint), "places": joint.places(handles)} for joint in self.joints]
        return data

    @property
    def has_limits(self) -> bool:
        """The part states its own displacement limits (so the default one doesn't apply)."""
        return bool(self.displacement_limits or self.rigid_limits)


@dataclass(frozen=True, kw_only=True)
class Part(Component):
    """A part of the project: a component with geometry.

    Every part gives its geometry the same way: :meth:`solid`, built once by :meth:`build`. A
    subclass overrides :meth:`build` (as the hardware classes do); a project part without its
    own class passes a ``builder`` instead. Parts compare equal by their fields (equal hardware
    is interchangeable); the geometry, the handles and the print pose don't take part.
    """

    #: makes the geometry in the model frame (``None``: the subclass overrides :meth:`build`)
    builder: Callable[[], Solid] | None = None
    #: turns the model frame onto the print bed or cutting sheet (``None``: it already is); not
    #: compared: it places the part rather than defining it, and a list would make it unhashable
    print_pose: Matrix | None = field(default=None, compare=False)
    #: how it comes to be: what lists it (STL, plates, cut list, bill of materials) and checks it
    kind: PartKind = PartKind.PRINTED
    #: what a cut or sheet part is cut from ("Plywood 18 mm"); "": the cut list gives its section
    #: or thickness as measured
    stock: str = ""
    #: what the bill of materials says about it: a field left empty is generated by the hooks below
    bom: BomInfo = field(default_factory=BomInfo)

    # --- the bill of materials: a class overrides the hooks, a one-off part passes ``bom`` ---

    def bom_name(self) -> str:
        """The short, unique, accurate name ("ISO 4762 SHCS M5x16 A2"); by default the registry name
        as a title ("x_motor_mount" → "X Motor Mount")."""
        return humanize(self.name)

    def bom_description(self) -> str:
        """The human-friendly, equally accurate description."""
        return self.description

    def ipn_prefix(self) -> str:
        """The IPN's leading segments: how the part is sourced (and for what the project makes,
        which way)."""
        suffix = {PartKind.PRINTED: "PRN", PartKind.CUT: "CUT", PartKind.SHEET: "SHT"}.get(self.kind)
        return f"{CUST}-{suffix}" if suffix else VEND

    def ipn_parts(self) -> tuple[str, ...]:
        """The IPN's segments after the prefix: the registry name, upper-cased."""
        return (slug(self.name),)

    def bom_entry(self) -> BomInfo:
        """Everything the bill of materials says about the part, with the generated values where
        the part's own ``bom`` gives none."""
        info = self.bom
        generated = "-".join([self.ipn_prefix(), *(p for p in self.ipn_parts() if p)])
        return BomInfo(
            name=info.name or self.bom_name(),
            description=info.description or self.bom_description(),
            ipn=check_ipn(info.ipn or generated),
            manufacturer=info.manufacturer,
            mpn=info.mpn,
            supplier_url=info.supplier_url,
        )

    def build(self) -> Solid:
        """Make the geometry in the model frame (called once, by :meth:`solid`)."""
        if self.builder is None:
            raise NotImplementedError(f"part {self.name}: no geometry (give a builder or override build())")
        return self.builder()

    def solid(self) -> Solid:
        """The geometry in the model frame, built on first use. Don't modify it: transforms
        return new solids, but setting attributes on it would change every later call's."""
        cached: Solid | None = self.__dict__.get("_solid")
        if cached is None:
            try:
                cached = _SOLIDS.get(self)
            except TypeError:  # a field that cannot be hashed: only this instance keeps its solid
                cached = None
            if cached is None:
                cached = self.build()
                with contextlib.suppress(TypeError):
                    _SOLIDS[self] = cached
            object.__setattr__(self, "_solid", cached)
        return cached

    @property
    def model_mirrored(self) -> bool:
        """The real part is the model's mirror image (its print pose mirrors it): a right-hand
        part modeled in its left-hand twin's frame. Assemblies place it mirrored."""
        return self.print_pose is not None and bool(np.linalg.det(np.asarray(self.print_pose)[:3, :3]) < 0)

    def print_solid(self) -> Solid:
        """The geometry in its output orientation: on the print bed (the STL) or cutting sheet."""
        return self.solid() if self.print_pose is None else self.solid().align(self.print_pose)

    def print_handles(self, group: str) -> list[Matrix]:
        """The matrices of the handle group ``group`` in the output orientation (as
        :meth:`print_solid` places the part): a mirrored part's are mirror images."""
        pose = self.print_pose if self.print_pose is not None else np.eye(4).tolist()
        return [compose(pose, found.matrix) for found in self.handle_group(group)]

    def mirrored(self, normal: Sequence[float], *, name: str, description: str | None = None) -> Self:
        """The mirror image through the plane through the origin with ``normal``: geometry and
        handles mirrored together (the handles become left-handed), printed the same side up."""
        mirror = mirror_matrix(normal)
        pose = None if self.print_pose is None else _mirrored_pose(self.print_pose, normal)
        changes: dict[str, object] = {
            "name": name,
            "description": self.description if description is None else description,
            "bom": BomInfo(),
            "builder": lambda: self.solid().mirror(list(normal)),
            "handles": transform_handles(self.handles, mirror),
            "print_pose": pose,
            **self._mirrored_fields(normal, pose),
        }
        return dataclasses.replace(self, **changes)  # type: ignore[arg-type]

    def _mirrored_fields(self, normal: Sequence[float], pose: Matrix | None) -> dict[str, object]:
        """Fields of a subclass that change in the mirror image."""
        return {}

    def analysis_geometry(self) -> Solid:
        """The part in its analysis frame."""
        return self.print_solid()

    def cut_piece(self) -> CutPiece:
        """The part on the cut list, measured on its output geometry (:meth:`print_solid`, which
        should lie along the axes): a cut part's length is its longest side, a sheet part's
        outline its two longest sides and its thickness the shortest. The sides are the solid's
        own exact bounding box (a round sheet, or one with holes, is not measured on its facets: the
        B-rep of a boolean result is built for it, and if that fails the mesh is measured).

        A sheet part's x axis in the output frame is the grain direction (the cutting sheet's
        long side), so ``lengthwise`` says whether its longer side is along the grain; a sheet part that is
        not a rectangle also gives its ``outline``. A cut part's
        ends are checked for miters (:func:`cadder.miters.end_miters`): its length is then the
        longest side of the piece, long point to long point."""
        if not self.kind.cut:
            raise ValueError(f"part {self.name} is {self.kind}, not cut: it is on no cut list")

        size_x, size_y, size_z = (float(v) for v in cad.exact_size(self.print_solid()))
        small, middle, large = sorted((size_x, size_y, size_z))
        if self.kind is PartKind.SHEET:
            lengthwise = size_x >= size_y - 1e-6  # a square sheet part may go either way
            points, faces = self.print_solid().mesh(triangulate=True)
            thin = min(range(3), key=lambda index: (size_x, size_y, size_z)[index])
            outline = sheet_outline(points, faces, thin)
            name = self.stock or f"Sheet {_mm(small)} mm"
            return CutPiece(name, self._cut_material(), large, middle, lengthwise=lengthwise, outline=outline)
        axis = max(range(3), key=lambda index: (size_x, size_y, size_z)[index])
        points, faces = self.print_solid().mesh(triangulate=True)
        start, end = end_miters(points, faces, axis)
        name = self.stock or f"Section {_mm(middle)} × {_mm(small)}"
        return CutPiece(
            name, self._cut_material(), large, start_miter=start, end_miter=end, section_mm=(small, middle)
        )

    def _cut_material(self) -> str:
        """The material the cut list names."""
        return ""

    @property
    def fem_status(self) -> str:
        """FEM state for listings: a part without a material has no data for a check."""
        return "no material or FEM data yet"

    def unchecked_state(self) -> str | None:
        """Why no FEM verdict applies to this part, or ``None`` if one should."""
        return self.fem_status

    def listing(self) -> str:
        """Its line in the list of parts."""
        return f"{self.name:<28} {self.kind:<9} ({self.fem_status})"

    def describe(self) -> list[str]:
        """A readable summary, line by line."""
        return [f"{self.name}: {self.description}", f"  {self.kind}", f"  {self.fem_status}"]

    def to_dict(self) -> dict[str, object]:
        """Everything an FEM check (or its reviewer) needs about the part, as JSON-ready data.

        Hashed for the FEM verdicts: keep the keys and their order stable.
        """
        return {**self._header(), "fem_status": self.fem_status}

    def _header(self) -> dict[str, object]:
        return {
            "name": self.name,
            "description": self.description,
            "kind": self.kind.value,
            "units": "mm, N, MPa, degrees, mm/s²; displacement and loads in the analysis frame",
        }


@dataclass(frozen=True, kw_only=True)
class MaterialPart(Part):
    """A concrete part of a known material, with an optional FEM specification."""

    material: Material
    #: the material's distinct axis (panel normal of plywood, layer normal of a print) in
    #: ``frame``; ``None`` for an isotropic material
    material_axis: Vec3 | None = None
    frame: Frame = "output"
    structural: bool = True  #: carries load, so it needs an FEM check
    fem: FemSpec | None = None
    mirror_of: str | None = None  #: exact mirror image of this part: its check applies

    def __post_init__(self) -> None:
        """Check the axis, the analysis geometry and the FEM state."""
        if self.material_axis is not None and math.isclose(math.hypot(*self.material_axis), 0):
            raise ValueError(f"part {self.name}: zero material axis")
        if self.fem is not None and not self.structural:
            raise ValueError(f"part {self.name}: a non-structural part has no FEM spec")
        if self.fem is not None and self.fem.joints:
            check_joints(f"part {self.name}", self.fem, self.analysis_handles())

    def analysis_geometry(self) -> Solid:
        """The part in its analysis frame: the model frame, or the output frame."""
        return self.solid() if self.frame == "installed" else self.print_solid()

    def analysis_handles(self) -> dict[str, tuple[Handle, ...]]:
        """The handles in the analysis frame, each name's as a group: what the joints of its FEM spec name."""
        pose = None if self.frame == "installed" else self.print_pose
        return {
            name: tuple(h if pose is None else h.transformed(pose) for h in self.handle_group(name))
            for name in self.handles
        }

    def _mirrored_fields(self, normal: Sequence[float], pose: Matrix | None) -> dict[str, object]:
        """The image is covered by this part's FEM check; its material axis is mirrored."""
        axis = None if self.material_axis is None else self._mirror_in_frame(self.material_axis, normal, pose)
        return {"fem": None, "mirror_of": self.name, "material_axis": axis}

    def _mirror_in_frame(self, vector: Vec3, normal: Sequence[float], pose: Matrix | None) -> Vec3:
        """A direction given in the analysis frame, in the mirror image's analysis frame."""
        mirror = np.asarray(mirror_matrix(normal))
        if self.frame == "output":  # from this print to the image's print (model frames between)
            original = np.eye(4) if self.print_pose is None else np.asarray(self.print_pose)
            image = np.eye(4) if pose is None else np.asarray(pose)
            mirror = image @ mirror @ np.linalg.inv(original)
        x, y, z = (float(v) for v in mirror[:3, :3] @ np.asarray(vector, dtype=float))
        return x, y, z

    @property
    def axis(self) -> Vec3:
        """The material axis, or z for an isotropic material (any axis will do)."""
        return self.material_axis or (0.0, 0.0, 1.0)

    def effective_properties(self) -> dict[str, float]:
        """Material values of the real part: the solid values, scaled by its knockdowns (axial:
        along :attr:`axis`, transverse: across it)."""
        stiffness, strength = self._knockdowns()
        material = self.material
        strengths = {
            "strength_axial_mpa": material.strength_axial_mpa * strength,
            "strength_transverse_mpa": material.strength_transverse_mpa * strength,
            "shear_strength_mpa": material.shear_strength_mpa * strength,
            "strength_transverse_compression_mpa": material.compression_transverse_mpa * strength,
            **(
                {}
                if material.strength_bending_mpa is None
                else {"strength_bending_mpa": material.strength_bending_mpa * strength}
            ),
        }
        return {
            "e_axial_mpa": material.e_axial_mpa * stiffness,
            "e_transverse_mpa": material.e_transverse_mpa * stiffness,
            "g_axial_mpa": material.g_axial_mpa * stiffness,
            **strengths,
            **{f"sustained_{key}": value * material.sustained_factor for key, value in strengths.items()},
        }

    def _knockdowns(self) -> tuple[float, float]:
        """Stiffness and strength factors on the solid material values: none for a solid part."""
        return 1.0, 1.0

    def _cut_material(self) -> str:
        return self.material.name

    def assumed_inputs(self) -> list[str]:
        """Inputs of the check that are assumptions, for its report."""
        if self.material.assumed:
            return [f"material {self.material.name}: {self.material.source}"]
        return []

    @property
    def fem_status(self) -> str:
        """``specified``, ``missing`` (structural, no spec yet) or ``not structural``."""
        if not self.structural:
            return "not structural"
        if self.mirror_of:
            return f"mirror of {self.mirror_of}"
        return "specified" if self.fem else "missing"

    def unchecked_state(self) -> str | None:
        """Why no FEM verdict applies to this part, or ``None`` if one should."""
        if not self.structural:
            return "not structural"
        if self.mirror_of:
            return f"covered by {self.mirror_of}"
        return None if self.fem else "NEEDS A SPEC"

    @property
    def frame_name(self) -> str:
        """The analysis frame as reports and the serialized form call it."""
        return self.frame

    def listing(self) -> str:
        return f"{self.name:<28} {self.kind:<9} {self._setup_label()} FEM: {self.fem_status}"

    def describe(self) -> list[str]:
        assumed = " (assumed values)" if self.material.assumed else ""
        lines = [
            f"{self.name}: {self.description}",
            f"  {self.kind}",
            *self._setup_lines(),
            f"  material {self.material.name}: {self.material.description}{assumed}",
            f"  FEM: {self.fem_status}",
        ]
        if self.fem:
            lines += self.fem.describe()
        return lines

    def _setup_label(self) -> str:
        return f"{self.material.name:<14}"

    def _setup_lines(self) -> list[str]:
        return [f"  analysis frame: {self.frame}; material axis {self.material_axis}"]

    def to_dict(self) -> dict[str, object]:
        data = {
            **self._header(),
            "frame": self.frame_name,
            **self._axis_entry(),
            "structural": self.structural,
            "fem_status": self.fem_status,
            "mirror_of": self.mirror_of,
            **self._profile_entry(),
            "material": plain(self.material),
            "effective_properties": self.effective_properties(),
        }
        if self.fem is not None:
            data["fem"] = self.fem.to_dict(self.analysis_handles() if self.fem.joints else {})
        return data

    def _axis_entry(self) -> dict[str, object]:
        return {"material_axis": None if self.material_axis is None else list(self.material_axis)}

    def _profile_entry(self) -> dict[str, object]:
        return {}


@dataclass(frozen=True, kw_only=True)
class PrintedPart(MaterialPart):
    """An FDM-printed part: print profile and build direction (layer normal)."""

    #: name of the output frame in reports and the serialized form (the print bed)
    OUTPUT_FRAME: ClassVar[str] = "print"

    profile: PrintProfile
    build_direction: Vec3  #: layer normal, pointing up from the bed, in ``frame``
    kind: PartKind = field(default=PartKind.PRINTED, init=False)

    def __post_init__(self) -> None:
        """The build direction is the material axis."""
        if math.isclose(math.hypot(*self.build_direction), 0):
            raise ValueError(f"part {self.name}: zero build direction")
        object.__setattr__(self, "material_axis", self.build_direction)
        super().__post_init__()

    @property
    def frame_name(self) -> str:
        return self.OUTPUT_FRAME if self.frame == "output" else self.frame

    def _knockdowns(self) -> tuple[float, float]:
        return self.profile.stiffness_factor, self.profile.strength_factor

    def _mirrored_fields(self, normal: Sequence[float], pose: Matrix | None) -> dict[str, object]:
        """The build direction is the material axis: mirrored with it."""
        fields = super()._mirrored_fields(normal, pose)
        fields["build_direction"] = self._mirror_in_frame(self.build_direction, normal, pose)
        del fields["material_axis"]  # set from the build direction
        return fields

    def _setup_label(self) -> str:
        return f"{self.profile.name}/{self.material.name:<6}"

    def _setup_lines(self) -> list[str]:
        return [
            f"  analysis frame: {self.frame_name}; build direction {self.build_direction}",
            f"  print profile '{self.profile.name}': {self.profile.description}",
        ]

    def _axis_entry(self) -> dict[str, object]:
        return {"build_direction": list(self.build_direction)}

    def _profile_entry(self) -> dict[str, object]:
        return {"profile": plain(self.profile)}

    def assumed_inputs(self) -> list[str]:
        """The material's assumptions and the profile's knockdown factors."""
        return [
            *super().assumed_inputs(),
            f"print profile {self.profile.name}: infill knockdown factors",
        ]


@dataclass(frozen=True, kw_only=True)
class PurchasedPart(Part):
    """A part that is bought, not made: no STL. :mod:`cadder.hardware` subclasses it; a
    project's own bought parts (a power supply, a controller board) can too, or use it with a
    ``builder``."""

    kind: PartKind = PartKind.PURCHASED


def check_joints(owner: str, spec: FemSpec, handles: Handles) -> None:
    """Raise :class:`~cadder.joints.JointError` if a joint of ``spec`` names a handle that ``handles`` of ``owner``
    lacks, or one that can't be what the joint needs."""
    for joint in spec.joints:
        try:
            joint.check(handles)
        except JointError as error:
            raise JointError(f"{owner}: {error}") from None


def _mirrored_pose(pose: Matrix, normal: Sequence[float]) -> Matrix:
    """The print pose of a mirror image: the original's print, mirrored through a vertical plane,
    so it lies on the bed the same side up (through x = 0 if the mirror plane lies flat)."""
    turned = np.asarray(pose, dtype=float)[:3, :3] @ np.asarray(normal, dtype=float)
    bed_normal = turned if not math.isclose(math.hypot(turned[0], turned[1]), 0, abs_tol=1e-9) else (1, 0, 0)
    bed_normal = (float(bed_normal[0]), float(bed_normal[1]), 0.0)
    return compose(mirror_matrix(bed_normal), pose, mirror_matrix(normal))


def _mm(value: float) -> str:
    return f"{value:.1f}".removesuffix(".0")


def part_fields(part: Part) -> dict[str, object]:
    """The fields a part class adds (a screw's size and length): plain values only. What tells
    same-named parts apart (studio, bill of materials)."""
    own = {f.name for f in dataclasses.fields(Part)}
    found: dict[str, object] = {}
    for item in dataclasses.fields(part):
        value = getattr(part, item.name)
        if item.name in own or callable(value) or isinstance(value, Mapping):
            continue
        if isinstance(value, str | int | float | bool) or (
            isinstance(value, tuple) and all(isinstance(v, int | float | str) for v in value)
        ):
            found[item.name] = value
        elif dataclasses.is_dataclass(value) and hasattr(value, "name"):
            found[item.name] = value.name
    return found


def _plain_fields(obj: object) -> dict[str, object]:
    """A dataclass as :func:`plain` gives it."""
    data = plain(obj)
    assert isinstance(data, dict)
    return data


def plain(obj: object) -> object:
    """Dataclasses, tuples and dicts as JSON-ready dicts and lists. A dataclass gets a ``type``:
    its class's ``SERIAL_NAME``, or the lower-case class name."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        data = {
            f.name: plain(getattr(obj, f.name))
            for f in dataclasses.fields(obj)
            if not (f.metadata.get(OMIT_DEFAULT) and getattr(obj, f.name) == f.default)
        }
        kind = getattr(type(obj), "SERIAL_NAME", type(obj).__name__.lower())
        return {"type": kind, **data}
    if isinstance(obj, tuple | list):
        return [plain(v) for v in obj]
    if isinstance(obj, dict):
        return {k: plain(v) for k, v in obj.items()}
    return obj
