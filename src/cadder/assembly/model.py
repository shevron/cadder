"""Assemblies: components placed by connecting their handles.

An :class:`Assembly` is defined by a function that adds instances of parts and sub-assemblies
and connects their handles (:class:`~cadder.assembly.builder.AssemblyBuilder`). Building it with
parameter values (:meth:`Assembly.model`) solves the placements: an :class:`AssemblyModel`, a
tree of :class:`Instance` objects from which the solids, the bill of materials and the checks are
derived. No geometry is built until :meth:`AssemblyModel.solids` asks for it.
"""

from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

from cadder.component import Component
from cadder.handles import Handle, compose, handle
from cadder.part import Part, plain
from cadder.types import Matrix

if TYPE_CHECKING:
    from pythonscad import Solid

IDENTITY: Matrix = handle([0, 0, 0])


@dataclass(frozen=True)
class Parameter:
    """A value the assembly's definition takes, which the GUI can change: a joint's position
    (only the placements change) or a build option."""

    name: str
    default: float
    unit: str = ""
    range: tuple[float, float] | None = None
    description: str = ""

    def problem(self, value: float) -> str | None:
        """Why ``value`` is not allowed, or ``None``."""
        if self.range is not None and not self.range[0] <= value <= self.range[1]:
            low, high = self.range
            return f"parameter {self.name} = {value:g} {self.unit} is outside {low:g}..{high:g}".replace("  ", " ")
        return None


# --- joints -------------------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class Joint:
    """How a connection holds two handles: their faces together (z axes opposite; ``aligned``:
    the same way), ``offset`` apart along the target's z (a gap; negative: overlap) and turned
    ``angle`` degrees about it, plus the joint's own motion at its current value."""

    KIND: ClassVar[str] = ""
    UNIT: ClassVar[str] = ""

    offset: float = 0.0
    angle: float = 0.0
    aligned: bool = False

    def motion(self) -> tuple[float, float]:
        """The joint's current motion: extra (offset, angle) in the target's frame."""
        return 0.0, 0.0

    @property
    def slides(self) -> bool:
        """Free to move along the target's z."""
        return False

    @property
    def turns(self) -> bool:
        """Free to turn about the target's z."""
        return False

    def limit_problem(self) -> str | None:
        """Why the joint's value is not allowed, or ``None``."""
        return None

    def to_dict(self) -> dict[str, object]:
        """The joint as JSON-ready data."""
        data = plain(self)
        assert isinstance(data, dict)
        return {**data, "type": self.KIND}


@dataclass(frozen=True, kw_only=True)
class Fixed(Joint):
    """No motion."""

    KIND = "Fixed"


@dataclass(frozen=True)
class _Moving(Joint):
    """A joint with one value, within optional limits."""

    value: float = 0.0
    limits: tuple[float, float] | None = None

    def limit_problem(self) -> str | None:
        if self.limits is not None and not self.limits[0] <= self.value <= self.limits[1]:
            low, high = self.limits
            return f"{self.KIND} at {self.value:g} {self.UNIT}, outside its limits {low:g}..{high:g}"
        return None


@dataclass(frozen=True)
class Revolute(_Moving):
    """Turns about the target's z axis by ``value`` degrees (right-handed)."""

    KIND = "Revolute"
    UNIT = "°"

    def motion(self) -> tuple[float, float]:
        return 0.0, self.value

    @property
    def turns(self) -> bool:
        return True


@dataclass(frozen=True)
class Slider(_Moving):
    """Slides ``value`` mm into the target, along its -z axis: from a shaft's or a rail's end
    face (z pointing out of it) along the shaft or rail. Usually ``aligned``, so the moving
    part's handle faces the same way as the end face."""

    KIND = "Slider"
    UNIT = "mm"

    def motion(self) -> tuple[float, float]:
        return -self.value, 0.0

    @property
    def slides(self) -> bool:
        return True


# --- the built model ----------------------------------------------------------------------------


@dataclass(frozen=True)
class HandleRef:
    """A handle of an instance in an assembly: ``holes[1]`` for an element of a group."""

    instance: str
    name: str

    def __str__(self) -> str:
        return f"{self.instance}.{self.name}"


@dataclass(frozen=True)
class Connection:
    """Two handles connected by a joint. A placing connection places ``own``'s instance; a
    ``check`` connection only verifies that the two handles already line up (a redundant
    screw of a pattern)."""

    own: HandleRef
    target: HandleRef
    joint: Joint
    check: bool = False

    def to_dict(self) -> dict[str, object]:
        """The connection as JSON-ready data."""
        return {
            "own": {"instance": self.own.instance, "handle": self.own.name},
            "target": {"instance": self.target.instance, "handle": self.target.name},
            "joint": self.joint.to_dict(),
            "check": self.check,
        }


@dataclass(frozen=True)
class Instance:
    """A component used in an assembly: a part, or a sub-assembly with its built model."""

    name: str  #: unique among its siblings
    component: Component
    placement: Matrix  #: in the parent assembly's frame
    color: str | None = None
    model: AssemblyModel | None = None  #: a sub-assembly's

    def handle(self, name: str) -> Handle:
        """The handle ``name`` (``holes[1]``: an element of a group) in the instance's own frame."""
        found = self.model.exposed if self.model is not None else self.component.all_handles()
        try:
            return found[name]
        except KeyError:
            known = ", ".join(found) or "none"
            raise KeyError(f"{self.name} ({self.component.name}) has no handle {name!r} (handles: {known})") from None


@dataclass(frozen=True)
class PlacedPart:
    """A part where it ended up in the assembly's frame."""

    path: str  #: ``carriage/wheel_top_0``
    part: Part
    placement: Matrix
    color: str | None = None


@dataclass(frozen=True)
class AssemblyModel:
    """An assembly built with parameter values: instances placed in its frame, its connections,
    the handles it exposes and what its checks found."""

    assembly: Assembly
    values: Mapping[str, float]
    instances: tuple[Instance, ...]
    connections: tuple[Connection, ...]
    exposed: Mapping[str, Handle]  #: in the assembly's frame
    own_problems: tuple[str, ...] = ()

    def problems(self) -> list[str]:
        """What the checks found here and in the sub-assemblies (by path)."""
        found = list(self.own_problems)
        for instance in self.instances:
            if instance.model is not None:
                found += [f"{instance.name}/{problem}" for problem in instance.model.problems()]
        return found

    def instance(self, path: str) -> Instance:
        """The instance at ``path`` (``carriage/wheel_top_0``)."""
        head, _, rest = path.partition("/")
        found = next((i for i in self.instances if i.name == head), None)
        if found is None:
            raise KeyError(f"{self.assembly.name} has no instance {head!r}")
        if not rest:
            return found
        if found.model is None:
            raise KeyError(f"{head} is a part, it has no instance {rest!r}")
        return found.model.instance(rest)

    def placement(self, path: str) -> Matrix:
        """Where the instance at ``path`` is, in this assembly's frame."""
        head, _, rest = path.partition("/")
        found = self.instance(head)
        if not rest:
            return found.placement
        assert found.model is not None
        return compose(found.placement, found.model.placement(rest))

    def walk(self, transform: Matrix = IDENTITY, prefix: str = "") -> Iterator[PlacedPart]:
        """Every part of the tree, placed in this assembly's frame (or by ``transform``)."""
        for instance in self.instances:
            placement = compose(transform, instance.placement)
            if instance.model is not None:
                yield from instance.model.walk(placement, f"{prefix}{instance.name}/")
            else:
                assert isinstance(instance.component, Part)
                yield PlacedPart(prefix + instance.name, instance.component, placement, instance.color)

    def solids(self) -> list[Solid]:
        """Every part's solid, placed and colored (this builds the geometry)."""
        solids = []
        for placed in self.walk():
            solid = placed.part.solid().align(placed.placement)
            solids.append(solid.color(placed.color) if placed.color else solid)
        return solids

    def bom(self) -> list[tuple[Part, int]]:
        """The bill of materials: each distinct part (equal parts are one line) and how many,
        by name."""
        counts = Counter(placed.part for placed in self.walk())
        return sorted(counts.items(), key=lambda item: item[0].name)

    def to_dict(self) -> dict[str, object]:
        """The model as JSON-ready data: the tree, the connections and the checks."""
        return {
            "name": self.assembly.name,
            "description": self.assembly.description,
            "parameters": [plain(p) | {"value": self.values[p.name]} for p in self.assembly.parameters],  # type: ignore[operator]
            "instances": [_instance_dict(i) for i in self.instances],
            "connections": [c.to_dict() for c in self.connections],
            "exposed": {name: found.to_dict() for name, found in self.exposed.items()},
            "problems": list(self.own_problems),
        }


def _instance_dict(instance: Instance) -> dict[str, object]:
    data: dict[str, object] = {
        "name": instance.name,
        "component": instance.component.name,
        "class": type(instance.component).__name__,
        "placement": instance.placement,
        "color": instance.color,
    }
    if instance.model is not None:
        data["model"] = instance.model.to_dict()
    return data


# --- the assembly -------------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class Assembly(Component):
    """Parts and sub-assemblies placed together; the name is the registry key and render name.

    ``define(asm, **parameters)`` adds the instances and connects their handles
    (:class:`~cadder.assembly.builder.AssemblyBuilder`); its exposed handles are the
    assembly's own, where a parent connects it. ``build`` is the older form, a function
    returning the placed, colored solids (no tree, no connections); it goes once every project
    has moved over.
    """

    define: Callable[..., None] | None = None
    parameters: tuple[Parameter, ...] = ()
    build: Callable[[], list[Solid]] | None = None

    def __post_init__(self) -> None:
        """Exactly one of ``define`` and ``build``."""
        if (self.define is None) == (self.build is None):
            raise ValueError(f"assembly {self.name}: give either `define` or `build`")
        names = [p.name for p in self.parameters]
        if len(set(names)) != len(names):
            raise ValueError(f"assembly {self.name}: parameter names must be unique")

    def model(self, **values: float) -> AssemblyModel:
        """The assembly built with ``values`` for its parameters (defaults for the others)."""
        from cadder.assembly.builder import build_model

        if self.define is None:
            raise TypeError(f"assembly {self.name} is a list of solids (`build`), not a model")
        unknown = set(values) - {p.name for p in self.parameters}
        if unknown:
            raise TypeError(f"assembly {self.name} has no parameter {', '.join(sorted(unknown))}")
        return build_model(self, {p.name: p.default for p in self.parameters} | values)

    def solids(self, **values: float) -> list[Solid]:
        """The placed, colored solids (a render, a fit check, the design diff)."""
        if self.build is not None:
            return list(_flatten(self.build()))
        return self.model(**values).solids()


def _flatten(items: object) -> Iterator[Solid]:
    if isinstance(items, (list, tuple)):
        for item in items:
            yield from _flatten(item)
    else:
        yield items  # type: ignore[misc]
