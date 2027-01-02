"""Joints of a FEM specification: how a part is held, said as what the joint is instead of as supports.

* :class:`Screwed`: a face clamped to a base by preloaded screws;
* :class:`Resting`: a face that lies on a base, which only pushes;
* :class:`Pinned`: a hole round a pin, or a pin in a hole;
* :class:`Glued`: a whole face glued or welded down.

They go in :attr:`cadder.part.FemSpec.joints` and name the part's handles; the check makes the supports
(:mod:`cadder.fem.joints`). The joints that say how the parts of an assembly move are others
(:mod:`cadder.assembly`).
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import ClassVar

from cadder.handles import Handle
from cadder.regions import Box
from cadder.types import Vec3

#: The handles that a joint can name, in the frame of its specification: each name's, one or a group.
Handles = Mapping[str, tuple[Handle, ...]]

#: How far (as a sine) a handle may lean from the frame's axes: a support acts along them.
AXIS_TOL = 1e-4


class JointError(ValueError):
    """A joint that doesn't fit its part."""


def axis_normal(handle: Handle) -> Vec3 | None:
    """The outward normal of a ``handle`` as an axis direction, such as ``(0, 0, -1)``; ``None`` if it leans."""
    length = math.hypot(*handle.z)
    x, y, z = (float(round(c / length)) for c in handle.z)
    off = math.dist((x, y, z), [c / length for c in handle.z])
    return (x, y, z) if off <= AXIS_TOL and abs(x) + abs(y) + abs(z) == 1 else None


@dataclass(frozen=True, kw_only=True)
class Joint:
    """What the joints have in common."""

    #: what the joint does, for :meth:`describe`
    MEANS: ClassVar[str] = ""

    name: str = ""  #: what the results call it ("": its first handle's name)
    description: str = ""  #: what the part is joined to

    @property
    def handle_names(self) -> tuple[str, ...]:
        """The handles it names, the one it is called after first."""
        raise NotImplementedError

    @property
    def label(self) -> str:
        """What the results call it."""
        return self.name or self.handle_names[0]

    @property
    def kind(self) -> str:
        """Its class, as results name it."""
        return type(self).__name__

    def error(self, problem: str) -> JointError:
        """``problem`` of this joint."""
        return JointError(f"joint {self.label} ({self.kind}): {problem}")

    def check(self, handles: Handles) -> None:
        """Raise :class:`JointError` unless ``handles`` has those it names, along the frame's axes. Whether they fit
        the geometry is known when the check has it."""
        for name in self.handle_names:
            if name not in handles:
                raise self.error(f"no handle {name!r} (handles: {', '.join(sorted(handles)) or 'none'})")
            for handle in handles[name]:
                if axis_normal(handle) is None:
                    raise self.error(
                        f"handle {name} points along {tuple(round(c, 3) for c in handle.z)}, and a joint needs one "
                        "along x, y or z of the frame that the FEM spec is in"
                    )

    def places(self, handles: Handles) -> dict[str, object]:
        """Where its handles are, as JSON-ready data: a verdict depends on it, and not only on their names."""
        return {
            name: [{"origin": list(h.origin), "normal": list(h.z), "size": h.size} for h in handles[name]]
            for name in self.handle_names
        }

    def assumed_inputs(self) -> list[str]:
        """Its values that are assumptions."""
        return []

    def describe(self) -> str:
        """Its line in a part's summary."""
        words = f": {self.description}" if self.description else ""
        return f"joint {self.label} ({self.kind}, {self.MEANS}){words}"


@dataclass(frozen=True)
class _FaceJoint(Joint):
    """A joint on a flat face: all of the part's surface in the handle's plane that faces the same way."""

    face: str  #: the handle on the face
    #: only the part of the face inside this box: where the neighbor is smaller than the face
    within: Box | None = None

    @property
    def handle_names(self) -> tuple[str, ...]:
        return (self.face,)

    def check(self, handles: Handles) -> None:
        super().check(handles)
        if len(handles[self.face]) != 1:
            raise self.error(f"handle {self.face} is a group of {len(handles[self.face])}, and a joint has one face")


@dataclass(frozen=True)
class Resting(_FaceJoint):
    """A face that lies on a base: the base pushes it and never pulls, and there is no friction."""

    MEANS: ClassVar[str] = "its base only pushes"


@dataclass(frozen=True)
class Glued(_FaceJoint):
    """A face glued or welded down: held in every direction, and the only joint that may pull."""

    MEANS: ClassVar[str] = "held in every direction"


@dataclass(frozen=True, kw_only=True)
class Screwed(_FaceJoint):
    """A face clamped to its base by screws: the base only pushes, each screw's head presses on the part with the
    preload, and friction holds the face round each screw. Whether the face slips is checked in every load case.

    ``screws`` are handles of kind ``"hole"`` (or groups of them) on the side of the heads, whose size is the
    screw's. The preload and the friction have no default."""

    MEANS: ClassVar[str] = "the base only pushes, preloaded heads, friction round the screws"

    screws: tuple[str, ...]
    preload_n: float  #: the pull of each screw (N)
    friction: float  #: the coefficient between the face and its base
    source: str  #: where the preload and the friction come from
    assumed: bool = True  #: one of them is an assumption, not measured or from a data sheet
    #: the diameter that presses on the part: the washer's, or a head's that isn't the one of ISO 4762 (``None``: that)
    head_dia: float | None = None

    def __post_init__(self) -> None:
        """The values are possible, and the screws a tuple of names."""
        if isinstance(self.screws, str) or not self.screws or len(set(self.screws)) != len(self.screws):
            raise self.error(f"screws is a tuple of different handle names, such as ('screw',), not {self.screws!r}")
        if not (self.preload_n > 0 and self.friction > 0) or (self.head_dia is not None and self.head_dia <= 0):
            raise self.error("preload_n, friction and head_dia must be > 0")
        if not self.source.strip():
            raise self.error("source must say where the preload and the friction come from, or how they were assumed")

    @property
    def handle_names(self) -> tuple[str, ...]:
        return (self.face, *self.screws)

    def check(self, handles: Handles) -> None:
        super().check(handles)
        down = axis_normal(handles[self.face][0])
        assert down is not None
        for name in self.screws:
            for handle in handles[name]:
                if handle.kind != "hole":
                    raise self.error(
                        f"handle {name} is of kind {handle.kind!r}, and a screw here needs a clearance hole with a "
                        "flat seat for its head (kind 'hole'); write other seats as Supports"
                    )
                if handle.size is None:
                    raise self.error(f"handle {name} has no size: give it the screw's")
                if axis_normal(handle) != (-down[0] + 0.0, -down[1] + 0.0, -down[2] + 0.0):
                    raise self.error(
                        f"handle {name} points along {axis_normal(handle)}: it must be on the side of the screw's "
                        f"head, opposite to face {self.face}, which points along {down}"
                    )

    def assumed_inputs(self) -> list[str]:
        if not self.assumed:
            return []
        return [f"joint {self.label}: preload {self.preload_n:g} N a screw, friction {self.friction:g}: {self.source}"]

    def describe(self) -> str:
        values = f"{self.preload_n:g} N a screw at {', '.join(self.screws)}, friction {self.friction:g}"
        return f"{super().describe()}; {values}{' (assumed)' if self.assumed else ''}"


@dataclass(frozen=True)
class Pinned(Joint):
    """A hole round a fixed pin, or with a handle of kind ``"shaft"`` or ``"shaft_end"`` a pin in a fixed hole. The
    wall is only pushed, without friction, so the part turns on the pin and slides along it.

    With ``shoulder_dia`` it is held along the pin too, both ways, at a ring of that diameter round the handle: a
    washer, a collar or a shoulder."""

    MEANS: ClassVar[str] = "the pin only pushes, free to turn"

    at: str  #: the handle at the mouth of the hole (or the end of the pin), or a group of them
    shoulder_dia: float | None = None

    def __post_init__(self) -> None:
        """The diameter is one."""
        if self.shoulder_dia is not None and self.shoulder_dia <= 0:
            raise self.error("shoulder_dia must be > 0")

    @property
    def handle_names(self) -> tuple[str, ...]:
        return (self.at,)

    def describe(self) -> str:
        along = "free to slide" if self.shoulder_dia is None else f"held along it over Ø{self.shoulder_dia:g} mm"
        return f"{super().describe()}; {along}"


AnyJoint = Screwed | Resting | Pinned | Glued
