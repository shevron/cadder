"""CalculiX: write the input deck for one load case, run it and read the .frd results."""

import dataclasses
import math
import os
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from cadder.fem.mesh import Mesh, TriFace
from cadder.part import force_axis, push_axis
from cadder.tools import find_ccx
from cadder.types import Axes, Vec3

Tensor = tuple[float, float, float, float, float, float]  #: xx, yy, zz, xy, yz, zx

#: CPU seconds (all threads together) one CalculiX run may take, from the mesh size alone: at least
#: CCX_LIMIT_FLOOR_S, else CCX_CPU_S_PER_KTET times the thousands of tets to the power
#: CCX_SIZE_EXPONENT (15-25 times what runs of 170k and 650k tets took).
CCX_LIMIT_FLOOR_S, CCX_CPU_S_PER_KTET = 900.0, 0.1
#: How a run's work grows with the mesh (tets to this power): 1.5 to 2.2 measured on parts and
#: bonded checks of 65k to 650k tets.
CCX_SIZE_EXPONENT = 2.0
#: A run's limit is this many times what a run on another mesh of the same subject predicts.
CCX_LIMIT_SAFETY = 5.0
#: Wall seconds a run with a limit may go without using any CPU time before it is stopped as hung.
CCX_STALL_S = 600.0
#: Longest wait (s) between two looks at a running solve.
CCX_POLL_S = 0.25
#: 1 g/cm³ in the solver's unit system (mm, N, MPa → tonne/mm³).
G_CM3_TO_T_MM3 = 1e-9


class Failure(StrEnum):
    """What kind of failure ended a solve, for a program to match."""

    CRASHED = "crashed"  #: a signal that a program's own fault raises (SIGSEGV, SIGABRT, ...)
    KILLED = "killed"  #: a signal from outside, as the system sends when memory runs out
    REFUSED_DECK = "refused_deck"
    BAD_ELEMENTS = "bad_elements"  #: elements turned inside out or without a volume
    NOT_CONVERGED = "not_converged"
    OUT_OF_MEMORY = "out_of_memory"
    OUT_OF_TIME = "out_of_time"
    OTHER = "other"


#: The signals that another program sends, not a fault of the one they end.
OUTSIDE_SIGNALS = (signal.SIGKILL, signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGXCPU)
#: What CalculiX 2.24 and SPOOLES print, in lower case, on each kind of failure after which they exit by themselves.
FAILURE_SIGNS = (
    (Failure.BAD_ELEMENTS, ("nonpositive jacobian",)),
    (
        Failure.OUT_OF_MEMORY,
        ("allocating memory", "allocate failure", "allocate error", "malloc fail", "not enough memory"),
    ),
    (
        Failure.NOT_CONVERGED,
        ("no convergence", "too many cutbacks", "increment size smaller than minimum", "of increments reached"),
    ),
    (Failure.REFUSED_DECK, ("*error reading", "*error in splitline", "message while reading the")),
)


class SolveError(RuntimeError):
    """A solve that failed: what kind of failure it was, and on which load case."""

    kind: Failure = Failure.OTHER
    case: str = ""  #: the load case (``"preload"``: the preload alone), once known


class CalculixError(SolveError):
    """CalculiX failed on a mesh, in a way that another mesh may not repeat."""

    def __init__(self, message: str, kind: Failure = Failure.OTHER) -> None:
        """A failure of ``kind``, described by ``message``."""
        super().__init__(message)
        self.kind = kind


class SolverCrashError(SolveError):
    """CalculiX crashed: a fault of its own or of the deck, which another mesh would only hide."""

    kind = Failure.CRASHED

    def __init__(self, message: str, inp: Path) -> None:
        """A crash on the deck ``inp``, described by ``message``."""
        super().__init__(message)
        self.inp = inp


class SolverMissingError(RuntimeError):
    """The CalculiX binary was built without the solver the input asks for (``--solver``)."""


class SolverTimeoutError(SolveError):
    """A CalculiX run was stopped at its time limit, or as hung: no CPU progress for a while."""

    kind = Failure.OUT_OF_TIME

    def __init__(
        self, inp: str, cpu_s: float, wall_s: float, limit_s: float, contact_pass: int = 1, stalled_s: float = 0.0
    ) -> None:
        """A run on ``inp`` stopped after ``cpu_s`` CPU and ``wall_s`` wall seconds (on contact pass
        ``contact_pass``), its limit being ``limit_s`` CPU seconds; ``stalled_s`` > 0: stopped as hung,
        having used no CPU time for that many wall seconds."""
        self.inp, self.cpu_s, self.wall_s, self.limit_s = inp, cpu_s, wall_s, limit_s
        self.contact_pass, self.stalled_s = contact_pass, stalled_s
        super().__init__(str(self))

    def __str__(self) -> str:
        """Where the run stopped, how long it ran and why."""
        on = f"{self.inp}, contact pass {self.contact_pass}" if self.contact_pass > 1 else self.inp
        ran = f"CalculiX stopped on {on} after {self.cpu_s:.0f} CPU s ({self.wall_s:.0f} s wall)"
        if self.stalled_s:
            return f"{ran}: no CPU progress for {self.stalled_s:.0f} s, so it was taken as hung"
        return f"{ran}, its limit being {self.limit_s:.0f} CPU s (set it with --ccx-timeout)"

    def on_pass(self, contact_pass: int) -> SolverTimeoutError:
        """The same timeout, on contact pass ``contact_pass``."""
        return SolverTimeoutError(self.inp, self.cpu_s, self.wall_s, self.limit_s, contact_pass, self.stalled_s)


class SolverMemoryError(SolveError):
    """A CalculiX run would need more memory than the solves may take (see
    :func:`cadder.fem.pool.memory_budget_gb`): run, it would swap for hours or exhaust the machine."""

    kind = Failure.OUT_OF_MEMORY

    def __init__(self, unknowns: int, need_gb: float, budget_gb: float) -> None:
        """A run of ``unknowns`` unknowns, estimated to need ``need_gb`` GB, over ``budget_gb``."""
        self.unknowns, self.need_gb, self.budget_gb = unknowns, need_gb, budget_gb
        super().__init__(str(self))

    def __str__(self) -> str:
        """How much it would need, of how much."""
        return (
            f"a CalculiX run{f' on {self.unknowns / 1e6:.1f} M unknowns' if self.unknowns else ''} would need "
            f"~{self.need_gb:.0f} GB, over the {self.budget_gb:.0f} GB the solves may take "
            "(set CADDER_FEM_MEMORY_GB to allow more)"
        )


class DeckError(SolveError):
    """CalculiX rejected the input deck as written (a card it can't read): no other mesh helps."""

    kind = Failure.REFUSED_DECK


#: How CalculiX starts the errors of reading a deck
DECK_ERRORS = ("*ERROR reading", "*ERROR in splitline")


class SolveCancelledError(RuntimeError):
    """A CalculiX run stopped because another load case solved beside it failed."""


def size_limit(tets: int) -> float:
    """CPU seconds a CalculiX run on ``tets`` tetrahedra may take, from the mesh size alone."""
    return max(CCX_LIMIT_FLOOR_S, CCX_CPU_S_PER_KTET * float((tets / 1000) ** CCX_SIZE_EXPONENT))


def scaled_limit(cpu_s: float, tets: int, other_tets: int) -> float:
    """CPU seconds a CalculiX run on ``other_tets`` tetrahedra may take, when the slowest run on
    ``tets`` tetrahedra of the same subject took ``cpu_s``: the machine, the part and its
    contact search are then known, not guessed."""
    predicted = cpu_s * float((other_tets / tets) ** CCX_SIZE_EXPONENT)
    return max(CCX_LIMIT_FLOOR_S, CCX_LIMIT_SAFETY * predicted)


@dataclass(frozen=True)
class SolverMaterial:
    """Transversely isotropic material (MPa, g/cm³); material axis 3 is the material's axis."""

    modulus_axial: float
    modulus_transverse: float
    nu_axial: float
    nu_transverse: float
    shear_modulus_axial: float
    density_g_cm3: float


@dataclass(frozen=True)
class Radial:
    """The cylinder of a radial support (see :class:`cadder.part.Support`): its axis through
    ``center`` along ``axis`` (a unit vector); ``sign`` +1 where it pushes away from the axis
    (a pin in a hole), -1 toward it (a bore round a pin)."""

    center: Vec3
    axis: Vec3
    sign: float

    def frame(self, point: Vec3) -> tuple[Vec3, Vec3, Vec3]:
        """CalculiX's cylindrical axes at ``point`` (``*TRANSFORM, TYPE=C``): radial, tangential, axial."""
        relative = [point[i] - self.center[i] for i in range(3)]
        along = sum(relative[i] * self.axis[i] for i in range(3))
        radial = [relative[i] - along * self.axis[i] for i in range(3)]
        length = math.sqrt(sum(c * c for c in radial))
        e_r = (radial[0] / length, radial[1] / length, radial[2] / length)
        a = self.axis
        e_t = (a[1] * e_r[2] - a[2] * e_r[1], a[2] * e_r[0] - a[0] * e_r[2], a[0] * e_r[1] - a[1] * e_r[0])
        return e_r, e_t, a

    def push(self, point: Vec3) -> Vec3:
        """The direction the support pushes the part at ``point``."""
        e_r = self.frame(point)[0]
        return e_r[0] * self.sign, e_r[1] * self.sign, e_r[2] * self.sign


@dataclass(frozen=True)
class Supports:
    """Nodes held in the directions marked in ``constrain``; with ``pushes``, a resting contact
    that may only push the part that way; with ``preload``, a screw's head seat (see
    :class:`cadder.part.Support`), held after the preload at the displacements in ``settled``
    (node, displacement along the preload's axis)."""

    nodes: frozenset[int]
    constrain: Axes
    name: str = ""
    pushes: Vec3 | None = None
    preload: Vec3 | None = None
    settled: tuple[tuple[int, float], ...] = ()
    clearance: float = 0.0  #: a push-only support's play: nodes in contact are held this far along it
    stiffness: float = 0.0  #: N/mm³: held through springs (see :class:`cadder.part.Support`); 0 is rigid
    #: a radial support's cylinder: its nodes are held along their radius only (``constrain`` is
    #: then all three axes, for the reactions)
    radial: Radial | None = None
    #: the nodes of its region that another support holds instead of it (a radial support's: they
    #: can't take its axes too)
    shared: frozenset[int] = frozenset()

    def own_nodes(self, face: TriFace) -> tuple[int, ...]:
        """The nodes it holds of a boundary ``face`` in its region; empty for a face outside it, or
        one that other supports hold altogether."""
        own = tuple(n for n in face.nodes if n not in self.shared)
        return own if self.nodes.issuperset(own) else ()

    @property
    def push_only(self) -> bool:
        """It only pushes the part: along ``pushes``, or radially."""
        return self.pushes is not None or self.radial is not None

    @property
    def base_shift(self) -> float | None:
        """Where a push-only support with play holds its nodes along its axis, or ``None``."""
        if self.pushes is None or not self.clearance:
            return None
        axis = push_axis(self.pushes)
        assert axis is not None
        return -self.clearance * self.pushes[axis]


def spring_axes(support: Supports) -> tuple[int, ...]:
    """The axes an elastic support holds through springs: a push-only one along its push, any
    other along each axis it constrains. None for a rigid support."""
    if not support.stiffness:
        return ()
    if support.pushes is not None:
        axis = push_axis(support.pushes)
        assert axis is not None
        return (axis,)
    return tuple(i for i in range(3) if support.constrain[i])


@dataclass(frozen=True)
class Spring:
    """A grounded spring on a node along one axis (N/mm); its far end sits ``offset`` along it."""

    node: int
    axis: int
    stiffness: float
    offset: float = 0.0


def springs(mesh: Mesh, supports: Sequence[Supports]) -> list[Spring]:
    """The springs of the elastic supports: on each node they hold, along each of their spring
    axes, their stiffness times the area the node carries, shared as an even pressure is (a 6-node
    face's mid-edge nodes take a third of its area each, its corners none). A node a rigid support
    holds along an axis gets no spring along it."""
    rigid = _rigid_dofs(supports)
    found = []
    for support in supports:
        axes = spring_axes(support)
        if not axes or not support.nodes:
            continue
        area: dict[int, float] = {}
        for face in mesh.faces:
            if support.nodes.issuperset(face.nodes):
                for n in face.nodes[3:]:
                    area[n] = area.get(n, 0.0) + face.area / 3
        offset = support.base_shift or 0.0
        found += [
            Spring(n, axis, support.stiffness * a, offset if support.pushes is not None else 0.0)
            for n, a in sorted(area.items())
            for axis in axes
            if (n, axis) not in rigid
        ]
    return found


def _rigid_dofs(supports: Sequence[Supports]) -> set[tuple[int, int]]:
    """The (node, axis) pairs a rigid support holds."""
    return {
        (n, axis)
        for s in supports
        for axis in range(3)
        if s.constrain[axis] and axis not in spring_axes(s)
        for n in s.nodes
    }


def with_spring_reactions(results: Results, mesh: Mesh, supports: Sequence[Supports]) -> Results:
    """``results`` with the springs' forces as the reactions of an elastic support's nodes along
    its spring axes (none on a node without a spring, such as a face's corner). CalculiX reports
    there no spring force, only the nodal forces applied to the node (a seat's play, a body
    load's share), which are not reactions."""
    rigid = _rigid_dofs(supports)
    force: dict[tuple[int, int], float] = {
        (n, axis): 0.0 for s in supports for axis in spring_axes(s) for n in s.nodes if (n, axis) not in rigid
    }
    for spring in springs(mesh, supports):
        key = (spring.node, spring.axis)
        force[key] = force.get(key, 0.0) - spring.stiffness * (
            results.displacement[spring.node][spring.axis] - spring.offset
        )
    if not force:
        return results
    reaction = dict(results.reaction)
    for (n, axis), f in force.items():
        r = list(reaction.get(n, (0.0, 0.0, 0.0)))
        r[axis] = f
        reaction[n] = (r[0], r[1], r[2])
    return dataclasses.replace(results, reaction=reaction)


@dataclass(frozen=True)
class RigidTie:
    """Mesh nodes that move as one rigid body with two extra nodes at ``point``: the reference
    node (its translation; forces on it act on the body) and the rotation node (its displacement
    is the body's rotation in radians; forces on it are couples)."""

    name: str
    nodes: frozenset[int]
    reference_node: int
    rotation_node: int
    point: Vec3
    held: Axes = (False, False, False)  #: the reference node's translations held


@dataclass(frozen=True)
class Results:
    """Nodal results of one run."""

    displacement: dict[int, Vec3]  #: mesh nodes
    stress: dict[int, Tensor]  #: global axes
    reaction: dict[int, Vec3]
    #: the reference and rotation nodes of rigid ties (see :class:`RigidTie`), and the gap nodes of
    #: contacts (see :class:`Gap`)
    tie_motion: dict[int, Vec3] = field(default_factory=dict)
    cpu_s: float = 0.0  #: CPU seconds the CalculiX run took (0: not a run of its own, e.g. scaled)

    def scaled(self, k: float) -> Results:
        """The results of a load case ``k`` times as large (the analysis is linear)."""
        return Results(
            {n: (u[0] * k, u[1] * k, u[2] * k) for n, u in self.displacement.items()},
            {n: (s[0] * k, s[1] * k, s[2] * k, s[3] * k, s[4] * k, s[5] * k) for n, s in self.stress.items()},
            {n: (r[0] * k, r[1] * k, r[2] * k) for n, r in self.reaction.items()},
            {n: (u[0] * k, u[1] * k, u[2] * k) for n, u in self.tie_motion.items()},
        )

    def moved_from(self, start: Results) -> Results:
        """These results with displacements counted from ``start`` (e.g. a part clamped by its
        screws' preload) instead of from the unloaded part; stresses and reactions stay total."""

        def less(u: Vec3, u0: Vec3) -> Vec3:
            return (u[0] - u0[0], u[1] - u0[1], u[2] - u0[2])

        return Results(
            {n: less(u, start.displacement[n]) for n, u in self.displacement.items()},
            self.stress,
            self.reaction,
            {n: less(u, start.tie_motion[n]) for n, u in self.tie_motion.items()},
        )

    def tie(self, tie: RigidTie) -> tuple[Vec3, Vec3]:
        """Translation (mm) and rotation (radians) of a rigid tie's body."""
        return self.tie_motion[tie.reference_node], self.tie_motion[tie.rotation_node]


def local_axes(axis: Vec3) -> tuple[Vec3, Vec3, Vec3]:
    """Material axes: 1 and 2 span the transverse plane, 3 is the material axis (right-handed)."""
    axis_length = math.sqrt(sum(c * c for c in axis))
    e3 = (axis[0] / axis_length, axis[1] / axis_length, axis[2] / axis_length)
    helper = (1.0, 0.0, 0.0) if abs(e3[0]) < 0.9 else (0.0, 1.0, 0.0)
    projection = sum(h * c for h, c in zip(helper, e3, strict=True))
    e1 = (helper[0] - projection * e3[0], helper[1] - projection * e3[1], helper[2] - projection * e3[2])
    e1_length = math.sqrt(sum(c * c for c in e1))
    e1 = (e1[0] / e1_length, e1[1] / e1_length, e1[2] / e1_length)
    e2 = (
        e3[1] * e1[2] - e3[2] * e1[1],
        e3[2] * e1[0] - e3[0] * e1[2],
        e3[0] * e1[1] - e3[1] * e1[0],
    )
    return e1, e2, e3


#: Solver passed to ``*STATIC`` (``""``: CalculiX's default, SPOOLES).
DEFAULT_SOLVER = ""


@dataclass(frozen=True)
class Body:
    """Elements of one material: a part, or a member of a bonded check (its own material and
    material axis)."""

    name: str
    material: SolverMaterial
    axis: Vec3
    elements: range  #: indices into the mesh's tetrahedra
    group: int = 0  #: bodies that nothing but contacts join have another number: they move on their own


#: How far a tied node may be from the face it is tied to (mm), if both are flat; a node in contact
#: likewise
BOND_TOLERANCE_MM = 0.2


@dataclass(frozen=True)
class TiedNode:
    """A ``node`` of one body that moves with a face of another. Its displacement along each global axis is
    the sum of ``follows``, for that axis: nodes of the face, the axis of theirs, and the weight."""

    node: int
    follows: tuple[tuple[tuple[int, int, float], ...], ...]


@dataclass(frozen=True)
class BondTie:
    """Two bodies glued on a face: nodes of one, which lie on the other, are tied to the other's faces."""

    name: str
    tied: tuple[TiedNode, ...]
    #: every node of the glued faces, of both members (inside the joint: no support holds them)
    glued: frozenset[int] = frozenset()

    @property
    def nodes(self) -> frozenset[int]:
        """The nodes that are tied."""
        return frozenset(t.node for t in self.tied)

    def without(self, nodes: Set[int]) -> BondTie:
        """The same tie, leaving ``nodes`` untied."""
        return dataclasses.replace(self, tied=tuple(t for t in self.tied if t.node not in nodes))


@dataclass(frozen=True)
class Gap:
    """The gap between a ``node`` of one member and the point it faces on another. The displacement
    of the extra node ``gap_node`` is how far the node has moved off that point along ``axes``: how
    far the gap opened, then the slip along the faces (only where a fastening resists it)."""

    node: int
    gap_node: int
    axes: tuple[Vec3, Vec3, Vec3]  #: unit vectors: off the other member, and two along the faces
    opposite: tuple[tuple[int, float], ...]  #: the point: nodes of the other member and their weights
    area: float  #: the area of the face the node carries (mm²)

    @property
    def lead(self) -> int:
        """The axis (0, 1, 2) nearest to the way the gap opens: the displacement its equation sets."""
        return max(range(3), key=lambda i: abs(self.axes[0][i]))


@dataclass(frozen=True)
class Fastened:
    """The ``nodes`` of a contact that a fastening holds, its stiffness across the faces (``pull``,
    N/mm; 0 is rigid) and along them (``slip``; 0 is free) shared among them by area."""

    name: str
    nodes: frozenset[int]
    pull: float
    slip: float


@dataclass(frozen=True)
class ContactJoint:
    """Two members that press on each other without friction. The gaps at the nodes in ``closed``
    are held at zero (or through springs, with a ``stiffness`` in N/mm³); the others are free."""

    name: str
    gaps: tuple[Gap, ...]
    closed: frozenset[int]
    stiffness: float = 0.0
    fastened: tuple[Fastened, ...] = ()

    @property
    def bound(self) -> frozenset[int]:
        """The nodes a rigid fastening keeps in contact."""
        return frozenset(n for f in self.fastened if not f.pull for n in f.nodes)

    @property
    def shut(self) -> frozenset[int]:
        """The nodes whose gap is held at zero."""
        return self.bound if self.stiffness else self.bound | self.closed

    @property
    def slip_nodes(self) -> frozenset[int]:
        """The nodes where a fastening resists slip."""
        return frozenset(n for f in self.fastened if f.slip for n in f.nodes)

    def springs(self) -> list[Spring]:
        """The springs on the gap nodes: an elastic contact's where it is closed, and the
        fastenings'."""
        shut, found = self.shut, []
        for gap in self.gaps:
            across = self.stiffness * gap.area if gap.node in self.closed else 0.0
            along = 0.0
            for f, area in self._fastened_areas:
                if gap.node in f.nodes:
                    across += f.pull * gap.area / area
                    along += f.slip * gap.area / area
            if across and gap.node not in shut:
                found.append(Spring(gap.gap_node, 0, across))
            if along:
                found += [Spring(gap.gap_node, axis, along) for axis in (1, 2)]
        return found

    @property
    def _fastened_areas(self) -> list[tuple[Fastened, float]]:
        """The fastenings with the area of the faces each holds."""
        return [(f, sum(g.area for g in self.gaps if g.node in f.nodes)) for f in self.fastened]


def _gap_equations(joint: ContactJoint, mesh: Mesh, supports: Sequence[Supports]) -> list[str]:
    """The ``*EQUATION`` cards that make each gap node's displacement the gap's."""
    # the degrees of freedom of a radial support's nodes are along its cylindrical axes
    frames = {n: s.radial.frame(mesh.nodes[n]) for s in supports if s.radial is not None for n in s.nodes}
    global_axes: tuple[Vec3, Vec3, Vec3] = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    sliding, out = joint.slip_nodes, []
    for gap in joint.gaps:
        if gap.node in sliding:  # each displacement of the node, set by the point's and the gap's
            rows = [
                (axis, [(gap.node, axis, 1.0), *((gap.gap_node, k, -gap.axes[k][axis]) for k in range(3))])
                for axis in range(3)
            ]
            directions = [global_axes[axis] for axis, _ in rows]
        else:
            off = gap.axes[0]
            order = sorted(range(3), key=lambda i: i != gap.lead)  # the first term is the one set
            rows = [(gap.lead, [*((gap.node, i, off[i]) for i in order), (gap.gap_node, 0, -1.0)])]
            directions = [off]
        for (_, terms), direction in zip(rows, directions, strict=True):
            for n, weight in gap.opposite:
                axes = frames.get(n, global_axes)
                terms += [(n, i, -weight * sum(direction[j] * axes[i][j] for j in range(3))) for i in range(3)]
            out += _equation(terms)
    return out


def _bond_equations(bond: BondTie) -> list[str]:
    """The ``*EQUATION`` cards that tie the bond's nodes."""
    return [
        line
        for tied in bond.tied
        for axis, follows in enumerate(tied.follows)
        for line in _equation([(tied.node, axis, 1.0), *((n, i, -weight) for n, i, weight in follows)])
    ]


def _equation(terms: Sequence[tuple[int, int, float]]) -> list[str]:
    """The ``*EQUATION`` card that makes the sum of ``terms`` (node, axis, coefficient) zero; it sets the first one."""
    cards = [f"{n},{i + 1},{c:.10g}" for n, i, c in terms if abs(c) > 1e-10]
    return ["*EQUATION", str(len(cards)), *(",".join(cards[i : i + 4]) for i in range(0, len(cards), 4))]


def with_gap_forces(
    results: Results, supports: Sequence[Supports], joints: Sequence[ContactJoint], loads: Mapping[int, Vec3]
) -> Results:
    """``results`` (under the nodal ``loads``, the body load's included) with the force each gap puts
    on its node, along the gap's axes, as the reaction of its extra node, and with the reactions of
    supported nodes that a contact also loads made whole. CalculiX reports for a gap held at zero the
    force on its node with the load applied there, but 0 if the gap also has springs along the faces:
    that force is then read at the node itself. It leaves the forces of an equation out of the
    reactions of the nodes in it."""
    if not joints:
        return results
    rigid = _rigid_dofs(supports)
    reaction = {n: list(r) for n, r in results.reaction.items()}
    for joint in joints:
        force = {g.gap_node: [0.0, 0.0, 0.0] for g in joint.gaps}
        shut, sliding = joint.shut, joint.slip_nodes
        for gap in joint.gaps:
            if gap.node in shut:
                away = gap.axes[0]
                if gap.node in sliding:
                    held = sum(f * c for f, c in zip(results.reaction[gap.node], away, strict=True))
                else:
                    held = results.reaction[gap.gap_node][0]
                applied = loads.get(gap.node, (0.0, 0.0, 0.0))
                force[gap.gap_node][0] = held - sum(f * c for f, c in zip(applied, away, strict=True))
        for spring in joint.springs():
            force[spring.node][spring.axis] = -spring.stiffness * results.tie_motion[spring.node][spring.axis]
        for gap in joint.gaps:
            own = force[gap.gap_node]
            total = [sum(own[k] * gap.axes[k][i] for k in range(3)) for i in range(3)]
            for n, weight in ((gap.node, -1.0), *gap.opposite):
                for i in range(3):
                    if (n, i) in rigid:
                        reaction.setdefault(n, [0.0, 0.0, 0.0])[i] += weight * total[i]
        reaction |= force
    return dataclasses.replace(results, reaction={n: (r[0], r[1], r[2]) for n, r in reaction.items()})


def write_input(
    path: Path,
    mesh: Mesh,
    bodies: Sequence[Body],
    supports: Sequence[Supports],
    forces: Mapping[int, Vec3],
    acceleration: Vec3 | None = None,
    solver: str = DEFAULT_SOLVER,
    ties: Sequence[RigidTie] = (),
    bonds: Sequence[BondTie] = (),
    joints: Sequence[ContactJoint] = (),
) -> None:
    """Write a static analysis deck with the given bodies (each its own material and axis),
    supports, rigid ties, bonds, contacts (``joints``), nodal forces (on mesh nodes and on the ties' reference and
    rotation nodes) and body acceleration."""
    out = ["*NODE, NSET=ALL"]
    out += [f"{n},{p[0]:.10g},{p[1]:.10g},{p[2]:.10g}" for n, p in mesh.nodes.items()]
    for tie in ties:
        out += [f"{n},{tie.point[0]:.10g},{tie.point[1]:.10g},{tie.point[2]:.10g}" for n in _tie_nodes(tie)]
    for joint in joints:
        out += [f"{g.gap_node}," + ",".join(f"{c:.10g}" for c in mesh.nodes[g.node]) for g in joint.gaps]
    for index, body in enumerate(bodies):
        out.append(f"*ELEMENT, TYPE=C3D10, ELSET=E{index}")
        out += [f"{i + 1}," + ",".join(map(str, mesh.tets[i])) for i in body.elements]
    out += ["*ELSET, ELSET=EALL", *(f"E{index}" for index in range(len(bodies)))]
    for index, body in enumerate(bodies):
        out += _section(index, body)
    for index, support in enumerate(supports):
        out.append(f"*NSET, NSET=SUP{index}")
        out += [str(n) for n in sorted(support.nodes)]
        if support.radial is not None and support.nodes:
            # cylindrical axes on its nodes: their dof 1 is radial (loads on them too are in these axes)
            ends = (
                *support.radial.center,
                *(c + a for c, a in zip(support.radial.center, support.radial.axis, strict=True)),
            )
            out += [f"*TRANSFORM, NSET=SUP{index}, TYPE=C", ",".join(f"{c:.8g}" for c in ends)]
    for index, tie in enumerate(ties):
        out.append(f"*NSET, NSET=TIE{index}")
        out += [str(n) for n in sorted(tie.nodes)]
        out.append(f"*RIGID BODY, NSET=TIE{index}, REF NODE={tie.reference_node}, ROT NODE={tie.rotation_node}")
    for bond in bonds:
        out += _bond_equations(bond)
    for joint in joints:
        out += _gap_equations(joint, mesh, supports)
    extra = [n for tie in ties for n in _tie_nodes(tie)] + [g.gap_node for joint in joints for g in joint.gaps]
    if extra:
        # one node a line: CalculiX reads at most 16 entries (and 132 characters) a line
        out += ["*NSET, NSET=TIEPOINTS", *(str(n) for n in extra)]
    # elastic supports: grounded springs; a seat with play has their far ends that far off (a force
    # k * offset on the node)
    loads = {n: list(f) for n, f in forces.items()}
    for support in supports:
        if support.radial is not None:
            for n in support.nodes & loads.keys():
                axes = support.radial.frame(mesh.nodes[n])
                loads[n] = [sum(loads[n][i] * axis[i] for i in range(3)) for axis in axes]
    grounded = springs(mesh, supports) + [spring for joint in joints for spring in joint.springs()]
    # every *ELEMENT card, then every *SPRING card: alternating, they make two blocks a spring, and
    # CalculiX (2.24) misreads a deck of over 100,000 blocks at random (see docs/design/fem.md)
    numbered = list(enumerate(grounded, start=len(mesh.tets) + 1))
    for element, spring in numbered:
        out += [f"*ELEMENT, TYPE=SPRING1, ELSET=SPR{element}", f"{element},{spring.node}"]
    for element, spring in numbered:
        out += [
            f"*SPRING, ELSET=SPR{element}",
            str(spring.axis + 1),
            f"{spring.stiffness:#.8g}",  # "#": without a decimal point CalculiX reads no data
        ]
        if spring.offset:
            loads.setdefault(spring.node, [0.0, 0.0, 0.0])[spring.axis] += spring.stiffness * spring.offset
    out += ["*STEP", f"*STATIC, SOLVER={solver}" if solver else "*STATIC", "*BOUNDARY"]
    for index, support in enumerate(supports):
        if support.radial is not None:
            if support.nodes:
                out.append(f"SUP{index},1,1")
            continue
        moved = force_axis(support.preload) if support.preload is not None and support.settled else None
        elastic = spring_axes(support)
        shift = support.base_shift if support.nodes and not elastic else None
        seat = push_axis(support.pushes) if support.pushes is not None and shift is not None else None
        for dof, fixed in enumerate(support.constrain, start=1):
            if fixed and dof - 1 not in (moved, seat, *elastic):
                out.append(f"SUP{index},{dof},{dof}")
        if moved is not None:
            out += [f"{n},{moved + 1},{moved + 1},{u:.8g}" for n, u in support.settled]
        if shift is not None and seat is not None:
            out.append(f"SUP{index},{seat + 1},{seat + 1},{shift:.8g}")
    for tie in ties:  # a held body: its reference node held, free to turn about it
        out += [f"{tie.reference_node},{dof},{dof}" for dof, fixed in enumerate(tie.held, start=1) if fixed]
    for joint in joints:
        shut = joint.shut
        sliding = joint.slip_nodes
        out += [f"{g.gap_node},1,1" for g in joint.gaps if g.node in shut]
        # unused, but CalculiX crashes on a spring at a node of no element with free directions
        out += [f"{g.gap_node},2,3" for g in joint.gaps if g.node not in sliding]
    if loads:
        out.append("*CLOAD")
        for node, f in loads.items():
            out += [f"{node},{d},{c:.8g}" for d, c in enumerate(f, start=1) if c]
    if acceleration is not None and any(acceleration):
        acceleration_magnitude = math.sqrt(sum(c * c for c in acceleration))
        direction = ",".join(f"{-c / acceleration_magnitude:.8g}" for c in acceleration)
        out += ["*DLOAD", f"EALL,GRAV,{acceleration_magnitude:.8g},{direction}"]
    if extra:  # the extra nodes belong to no element, so the .frd leaves them out
        out += ["*NODE PRINT, NSET=TIEPOINTS", "U,RF"]
    out += ["*NODE FILE", "U,RF", "*EL FILE", "S", "*END STEP"]
    path.write_text("\n".join(out) + "\n")


def _section(index: int, body: Body) -> list[str]:
    """The material, orientation and section of body ``index``."""
    e1, e2, _ = local_axes(body.axis)
    m = body.material
    g_transverse = m.modulus_transverse / (2 * (1 + m.nu_transverse))
    return [
        f"*MATERIAL, NAME=MAT{index}",
        "*ELASTIC, TYPE=ENGINEERING CONSTANTS",
        f"{m.modulus_transverse:g},{m.modulus_transverse:g},{m.modulus_axial:g},{m.nu_transverse:g},"
        f"{m.nu_axial:g},{m.nu_axial:g},{g_transverse:g},{m.shear_modulus_axial:g},",
        f"{m.shear_modulus_axial:g}",
        "*DENSITY",
        f"{m.density_g_cm3 * G_CM3_TO_T_MM3:g}",
        f"*ORIENTATION, NAME=OR{index}, SYSTEM=RECTANGULAR",
        ",".join(f"{c:.8g}" for c in (*e1, *e2)),
        f"*SOLID SECTION, ELSET=E{index}, MATERIAL=MAT{index}, ORIENTATION=OR{index}",
    ]


def _tie_nodes(tie: RigidTie) -> tuple[int, int]:
    """A tie's reference and rotation nodes."""
    return tie.reference_node, tie.rotation_node


def run_ccx(inp: Path, threads: int = 1, limit_s: float | None = None, stop: threading.Event | None = None) -> Results:
    """Run CalculiX on ``inp`` with ``threads`` threads and read ``<name>.frd``. The run is stopped
    after ``limit_s`` CPU seconds (``None``: no limit), counted over all its threads so that other
    work on the machine doesn't use it up, or when ``stop`` is set (another load case failed). A run
    with a limit is also stopped when it uses no CPU time for :data:`CCX_STALL_S` wall seconds (hung)."""
    command = [str(find_ccx()), inp.stem]
    if limit_s is not None:  # the soft limit only: at a hard one Linux sends SIGKILL, not SIGXCPU
        command = ["/bin/sh", "-c", 'ulimit -S -t "$0" && exec "$@"', str(math.ceil(limit_s)), *command]
    with tempfile.TemporaryFile("w+") as out:
        process = subprocess.Popen(
            command, cwd=inp.parent, stdout=out, stderr=subprocess.STDOUT, text=True, env=_thread_env(threads)
        )
        try:
            returncode, cpu_s, wall_s, stopped, stalled = _wait(process, limit_s, stop or threading.Event())
        except BaseException:  # interrupted: don't leave the solver running
            process.kill()
            raise
        out.seek(0)
        text = out.read()
    if stopped:
        raise SolveCancelledError(f"CalculiX stopped on {inp.name}: another load case failed")
    if limit_s is not None and (returncode == -signal.SIGXCPU or stalled):
        raise SolverTimeoutError(inp.name, cpu_s, wall_s, limit_s, stalled_s=CCX_STALL_S if stalled else 0.0)
    frd = inp.with_suffix(".frd")
    if returncode != 0 or not frd.is_file():
        errors = [ln.strip() for ln in text.splitlines() if "ERROR" in ln or "nonpositive" in ln]
        unlinked = next((e for e in errors if "library is not linked" in e), None)
        if unlinked is not None:
            raise SolverMissingError(
                f"{find_ccx()} can't run the solver asked for ({unlinked.removeprefix('*')}): set CADDER_CCX"
                " to a ccx built with it, or leave --solver out for SPOOLES"
            )
        deck = _deck_error(text)
        if deck is not None:
            raise DeckError(f"CalculiX can't read {inp.name}: {deck}")
        kind = failure_kind(returncode, text)
        said = "; ".join(errors[:3])
        if returncode < 0:  # the end of what it printed says nothing: a crash loses its last output
            name = _signal_name(-returncode)
            ended = f"crashed ({name})" if kind is Failure.CRASHED else f"killed from outside ({name})"
            said = f"{ended}{f'; {said}' if said else ''}"
        message = f"CalculiX failed on {inp.name}: {said or text[-300:]}"
        if kind is Failure.CRASHED:
            raise SolverCrashError(message, inp)
        raise CalculixError(message, kind)
    results = dataclasses.replace(read_frd(frd), cpu_s=cpu_s)
    dat = inp.with_suffix(".dat")
    if not dat.is_file():
        return results
    # a held body's reaction is on its reference node, which the .frd leaves out
    reaction = {**results.reaction, **read_dat_vectors(dat, "forces")}
    return dataclasses.replace(results, tie_motion=read_dat_displacements(dat), reaction=reaction)


def failure_kind(returncode: int, text: str) -> Failure:
    """What kind of failure a CalculiX run is that ended with ``returncode`` (negative: the signal that
    ended it) after printing ``text``. A signal comes first: an error printed before a crash didn't end the run."""
    if returncode < 0:
        return Failure.KILLED if -returncode in OUTSIDE_SIGNALS else Failure.CRASHED
    lowered = text.lower()
    return next((kind for kind, signs in FAILURE_SIGNS if any(sign in lowered for sign in signs)), Failure.OTHER)


def _signal_name(number: int) -> str:
    """``"SIGSEGV"``, or ``"signal 99"`` for one without a name."""
    try:
        return signal.Signals(number).name
    except ValueError:
        return f"signal {number}"


def _deck_error(text: str) -> str | None:
    """The first error of reading the deck in CalculiX's output ``text``, its continuation lines
    joined; ``None`` if there is none."""
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.strip().startswith(DECK_ERRORS)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if not lines[i].strip() or "ERROR" in lines[i]), len(lines))
    return " ".join(ln.strip() for ln in lines[start:end]).removeprefix("*")


def _wait(
    process: subprocess.Popen[str], limit_s: float | None, stop: threading.Event
) -> tuple[int, float, float, bool, bool]:
    """Wait for ``process``, killing it when ``stop`` is set or, with a limit, when its CPU time
    hasn't grown for :data:`CCX_STALL_S` wall seconds (looked at ten times in that window): its
    exit code, CPU and wall seconds, whether ``stop`` ended it and whether it stalled."""
    began = time.monotonic()
    progress_at = looked_at = began
    last_cpu_s = 0.0
    pause, stopped, stalled = 0.01, False, False
    while True:
        pid, status, usage = os.wait4(process.pid, os.WNOHANG)
        if pid:
            break
        now = time.monotonic()
        if limit_s is not None and now - looked_at >= CCX_STALL_S / 10:
            looked_at = now
            cpu_s = _cpu_seconds(process.pid)
            if cpu_s is not None and cpu_s > last_cpu_s:
                last_cpu_s, progress_at = cpu_s, now
            stalled = now - progress_at >= CCX_STALL_S
        stopped = stop.is_set()
        if stopped or stalled:
            process.kill()
            _, status, usage = os.wait4(process.pid, 0)
            break
        stop.wait(pause)
        pause = min(2 * pause, CCX_POLL_S)
    process.returncode = os.waitstatus_to_exitcode(status)
    return process.returncode, usage.ru_utime + usage.ru_stime, time.monotonic() - began, stopped, stalled


def _cpu_seconds(pid: int) -> float | None:
    """CPU seconds (user and system, all threads) the running process ``pid`` has used so far, or
    ``None`` if it can't be read (e.g. it just exited). From ``/proc`` on Linux (clock ticks), else
    from ``ps`` (macOS: hundredths of a second)."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        pass
    else:  # the fields after the command name, which is in parentheses: utime and stime are 14 and 15
        fields = stat.rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    try:
        shown = subprocess.run(["ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True).stdout
    except OSError:
        return None
    return _clock_seconds(shown.strip()) if shown.strip() else None


def _clock_seconds(text: str) -> float:
    """Seconds in a ``ps`` time: ``[dd-][hh:]mm:ss[.ss]``."""
    days, _, clock = text.rpartition("-")
    seconds = 0.0
    for part in clock.split(":"):
        seconds = 60 * seconds + float(part)
    return seconds + 86400 * float(days or 0)


def _thread_env(threads: int) -> dict[str, str]:
    """Environment that makes CalculiX use ``threads`` threads."""
    thread_count = str(max(1, threads))
    return {
        **os.environ,
        "OMP_NUM_THREADS": thread_count,
        "CCX_NPROC_STIFFNESS": thread_count,
        "CCX_NPROC_EQUATION_SOLVER": thread_count,
        "CCX_NPROC_RESULTS": thread_count,
    }


def read_dat_displacements(path: Path) -> dict[int, Vec3]:
    """Nodal displacements printed to a .dat file (``*NODE PRINT``)."""
    return read_dat_vectors(path, "displacements")


def read_dat_vectors(path: Path, block: str) -> dict[int, Vec3]:
    """Nodal vectors of the ``block`` blocks (``displacements``, ``forces``) printed to a .dat file
    (``*NODE PRINT``)."""
    found: dict[int, Vec3] = {}
    reading = False
    for line in path.read_text().splitlines():
        if line.lstrip().startswith(block):
            reading = True
            continue
        fields = line.split()
        if reading and len(fields) == 4 and fields[0].isdigit():
            found[int(fields[0])] = (float(fields[1]), float(fields[2]), float(fields[3]))
        elif reading and fields:
            reading = False
    return found


def read_frd(path: Path) -> Results:
    """Parse displacements (DISP), stresses (STRESS) and reactions (FORC) from a .frd file."""
    blocks: dict[str, dict[int, tuple[float, ...]]] = {}
    current: dict[int, tuple[float, ...]] | None = None
    for line in path.read_text().split("\n"):
        if line.startswith(" -4"):
            current = blocks.setdefault(line.split()[1], {})
        elif line.startswith(" -3") or line.startswith("    3"):
            current = None
        elif line.startswith(" -1") and current is not None:
            node = int(line[3:13])
            values = line[13:].rstrip()
            current[node] = tuple(
                float(values[i : i + 12]) for i in range(0, len(values), 12) if values[i : i + 12].strip()
            )
    disp = {n: (v[0], v[1], v[2]) for n, v in blocks.get("DISP", {}).items()}
    stress = {n: (v[0], v[1], v[2], v[3], v[4], v[5]) for n, v in blocks.get("STRESS", {}).items()}
    reaction = {n: (v[0], v[1], v[2]) for n, v in blocks.get("FORC", {}).items()}
    if not disp or not stress:
        raise SolveError(f"{path.name}: no displacement or stress results")
    return Results(disp, stress, reaction)
