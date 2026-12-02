"""Defining an assembly (:class:`AssemblyBuilder`) and solving its placements.

Solving follows a tree of joints (no constraint solver): grounded instances are placed where
the definition says; every other instance has one placing connection, and its placement is
its target's placement times the mate of the two handles (:func:`cadder.handles.mate_placement`)
at the joint's current value. ``check`` connections place nothing: they report handles that
don't line up (a hole pattern that doesn't match).
"""

import math
import re
from collections.abc import Mapping

import numpy as np

from cadder.assembly.model import (
    IDENTITY,
    Assembly,
    AssemblyModel,
    Connection,
    Fixed,
    HandleRef,
    Instance,
    Joint,
)
from cadder.component import Component
from cadder.handles import FLIP, Handle, compose, handle, invert, mate_placement, right_handed
from cadder.part import Part
from cadder.types import Matrix

#: Redundant connections line up when their origins are this close (mm)...
POSITION_TOL = 0.02
#: ...and their axes this close (degrees).
ANGLE_TOL = 0.1


class InstanceRef:
    """An instance being defined: its handles, and connecting it to another instance's."""

    def __init__(self, builder: AssemblyBuilder, name: str) -> None:
        self._builder = builder
        self.name = name

    def handle(self, name: str, index: int | None = None) -> HandleRef:
        """The handle ``name`` (or element ``index`` of the group ``name``)."""
        full = name if index is None else f"{name}[{index}]"
        self._builder.instance(self.name).handle(full)  # raises if there is none
        return HandleRef(self.name, full)

    def handles(self, name: str) -> tuple[HandleRef, ...]:
        """The handles of the group ``name``, in order (a single handle: a group of one)."""
        own = self._builder.instance(self.name)
        found = own.model.exposed if own.model is not None else own.component.all_handles()
        if name in found:
            return (HandleRef(self.name, name),)
        group = sorted(
            (int(m.group(1)), key) for key in found if (m := re.fullmatch(rf"{re.escape(name)}\[(\d+)\]", key))
        )
        if not group:
            own.handle(name)  # raises with the list of handles
        return tuple(HandleRef(self.name, key) for _, key in group)

    def connect(
        self, own: str | HandleRef, target: HandleRef, joint: Joint | None = None, *, check: bool = False
    ) -> None:
        """Place this instance by mating its handle ``own`` with ``target`` (``check``: only
        verify that they already line up)."""
        own_ref = own if isinstance(own, HandleRef) else self.handle(own)
        if own_ref.instance != self.name:
            raise ValueError(f"{own_ref} is not a handle of {self.name}")
        self._builder.connect(own_ref, target, joint, check=check)


class AssemblyBuilder:
    """What an assembly's ``define`` function gets: add instances, connect their handles,
    expose the assembly's own handles."""

    def __init__(self, assembly: Assembly) -> None:
        self.assembly = assembly
        self._instances: dict[str, Instance] = {}
        self._grounded: set[str] = set()
        self._connections: list[Connection] = []
        self._exposed: dict[str, HandleRef] = {}

    def instance(self, name: str) -> Instance:
        """The instance ``name`` added so far (placed at the origin until solved)."""
        try:
            return self._instances[name]
        except KeyError:
            raise KeyError(f"{self.assembly.name} has no instance {name!r}") from None

    def add(
        self, component: Component, *, name: str | None = None, color: str | None = None, **values: float
    ) -> InstanceRef:
        """Add an instance of a part or a sub-assembly (built with ``values`` for its
        parameters); connect it to place it."""
        if values and not isinstance(component, Assembly):
            raise TypeError(f"{component.name} is a part: it takes no parameters")
        model = component.model(**values) if isinstance(component, Assembly) else None
        if not isinstance(component, (Part, Assembly)):
            raise TypeError(f"can't add {component!r}: not a part or an assembly")
        name = self._unique(name or _slug(component.name))
        self._instances[name] = Instance(name, component, IDENTITY, color, model)
        return InstanceRef(self, name)

    def ground(
        self,
        component: Component,
        handle_name: str | None = None,
        *,
        at: Matrix = IDENTITY,
        name: str | None = None,
        color: str | None = None,
        **values: float,
    ) -> InstanceRef:
        """Add an instance at fixed coordinates: its handle ``handle_name`` (or its own origin)
        at ``at`` in the assembly's frame."""
        ref = self.add(component, name=name, color=color, **values)
        own = self._instances[ref.name]
        local = IDENTITY if handle_name is None else right_handed(own.handle(handle_name).matrix)
        self._instances[ref.name] = Instance(own.name, own.component, compose(at, invert(local)), own.color, own.model)
        self._grounded.add(ref.name)
        return ref

    def place(
        self, component: Component, at: Matrix, *, name: str | None = None, color: str | None = None
    ) -> InstanceRef:
        """Add an instance at fixed coordinates (its origin at ``at``): for geometry without
        natural handles, and while an assembly moves over from lists of placed solids."""
        return self.ground(component, at=at, name=name, color=color)

    def connect(self, own: HandleRef, target: HandleRef, joint: Joint | None = None, *, check: bool = False) -> None:
        """Connect two handles (see :meth:`InstanceRef.connect`); their kinds must fit."""
        own_handle, target_handle = self._handle(own), self._handle(target)
        ok, reason = own_handle.compatible(target_handle)
        if not ok:
            raise ValueError(f"{self.assembly.name}: can't connect {own} to {target}: {reason}")
        if own.instance == target.instance:
            raise ValueError(f"{self.assembly.name}: {own} and {target} are on the same instance")
        self._connections.append(Connection(own, target, joint or Fixed(), check))

    def expose(self, name: str, ref: HandleRef) -> None:
        """Make an instance's handle the assembly's own handle ``name``."""
        self._handle(ref)
        if name in self._exposed:
            raise ValueError(f"{self.assembly.name}: handle {name!r} exposed twice")
        self._exposed[name] = ref

    def _handle(self, ref: HandleRef) -> Handle:
        return self.instance(ref.instance).handle(ref.name)

    def _unique(self, name: str) -> str:
        if name not in self._instances:
            return name
        count = 1
        while f"{name}_{count}" in self._instances:
            count += 1
        return f"{name}_{count}"

    def solve(self, values: Mapping[str, float]) -> AssemblyModel:
        """Place every instance along its placing connection and run the checks."""
        if not self._grounded:
            raise ValueError(f"{self.assembly.name}: nothing is grounded (use `ground` or `place`)")
        placing: dict[str, Connection] = {}
        for connection in self._connections:
            if connection.check:
                continue
            name = connection.own.instance
            if name in self._grounded or name in placing:
                raise ValueError(
                    f"{self.assembly.name}: {name} is placed twice ({connection.own} → {connection.target});"
                    " make the extra connections `check=True`"
                )
            placing[name] = connection
        placements = {name: self._instances[name].placement for name in self._grounded}
        for name in self._instances:
            self._place(name, placing, placements, ())
        instances = tuple(
            Instance(i.name, i.component, placements[i.name], i.color, i.model) for i in self._instances.values()
        )
        exposed = {
            name: self._handle(ref).transformed(placements[ref.instance]) for name, ref in self._exposed.items()
        }
        problems = [p.problem(values[p.name]) for p in self.assembly.parameters]
        for connection in self._connections:
            limit = connection.joint.limit_problem()
            problems.append(f"{connection.own} → {connection.target}: {limit}" if limit else None)
            if connection.check:
                problems.append(self._misalignment(connection, placements))
        return AssemblyModel(
            self.assembly,
            dict(values),
            instances,
            tuple(self._connections),
            exposed,
            tuple(p for p in problems if p),
        )

    def _place(
        self,
        name: str,
        placing: Mapping[str, Connection],
        placements: dict[str, Matrix],
        chain: tuple[str, ...],
    ) -> None:
        if name in placements:
            return
        if name in chain:
            raise ValueError(f"{self.assembly.name}: connections go round in a loop: {' → '.join((*chain, name))}")
        connection = placing.get(name)
        if connection is None:
            raise ValueError(f"{self.assembly.name}: {name} is neither grounded nor connected")
        target = connection.target.instance
        self._place(target, placing, placements, (*chain, name))
        joint = connection.joint
        extra_offset, extra_angle = joint.motion()
        placements[name] = mate_placement(
            compose(placements[target], self._handle(connection.target).matrix),
            self._handle(connection.own).matrix,
            aligned=joint.aligned,
            offset=joint.offset + extra_offset,
            angle=joint.angle + extra_angle,
        )

    def _misalignment(self, connection: Connection, placements: Mapping[str, Matrix]) -> str | None:
        """How far a check connection's handles are from lining up, or ``None``."""
        joint = connection.joint
        own, target = self._handle(connection.own), self._handle(connection.target)
        extra_offset, extra_angle = joint.motion()
        expected = np.asarray(
            compose(
                placements[connection.target.instance],
                target.matrix,
                handle([0, 0, joint.offset + extra_offset], [0, 0, joint.angle + extra_angle]),
                IDENTITY if joint.aligned else FLIP,
            )
        )
        actual = np.asarray(compose(placements[connection.own.instance], own.matrix))
        issues = []
        z_expected, z_actual = _unit(expected[:3, 2]), _unit(actual[:3, 2])
        tilt = _angle(z_expected, z_actual)
        if tilt > ANGLE_TOL:
            issues.append(f"axes {tilt:.1f}° apart")
        offset = actual[:3, 3] - expected[:3, 3]
        if joint.slides:
            offset -= (offset @ z_expected) * z_expected
        if float(np.linalg.norm(offset)) > POSITION_TOL:
            issues.append(f"{float(np.linalg.norm(offset)):.2f} mm off")
        if not (joint.turns or own.symmetric or target.symmetric):
            turn = _angle(_unit(expected[:3, 0]), _unit(actual[:3, 0]))
            if turn > ANGLE_TOL:
                issues.append(f"turned {turn:.1f}°")
        if not issues:
            return None
        return f"{connection.own} doesn't line up with {connection.target}: {', '.join(issues)}"


def _unit(vector: np.ndarray) -> np.ndarray:
    result: np.ndarray = vector / np.linalg.norm(vector)
    return result


def _angle(a: np.ndarray, b: np.ndarray) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, float(a @ b)))))


def _slug(name: str) -> str:
    """An instance name from a component's name: ``SHCS M5×42 (ISO 4762)`` → ``shcs_m5_42_iso_4762``."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "instance"


def build_model(assembly: Assembly, values: Mapping[str, float]) -> AssemblyModel:
    """Run the assembly's definition with ``values`` and solve it."""
    builder = AssemblyBuilder(assembly)
    assert assembly.define is not None
    assembly.define(builder, **values)
    return builder.solve(values)


def registration_problems(model: AssemblyModel, parts: Mapping[str, Part]) -> list[str]:
    """Printed instances (parts with an STL) that are not the project's registered part of that
    name: their STL would not be exported, or would be another part's."""
    problems = []
    for placed in model.walk():
        if placed.part.stl and parts.get(placed.part.name) != placed.part:
            problems.append(f"{placed.path}: printed part {placed.part.name} is not a registered part")
    return problems
