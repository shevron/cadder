"""Bonded checks: an FEM check of several parts of their own materials, glued together.

A part's own check (:class:`cadder.part.MaterialPart`) holds what it is fastened to as supports.
Where parts are glued over whole faces (a skin on its stringers), that misses how each stiffens
the other: a :class:`BondedCheck` places its :class:`Member` parts in one frame and solves them
in one model, tied together where a :class:`Bond` says they are glued.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from cadder.assembly.model import IDENTITY, AssemblyModel
from cadder.handles import compose, invert
from cadder.part import FemSpec, MaterialPart, RigidLoad, plain
from cadder.regions import Region
from cadder.types import Matrix, Vec3


@dataclass(frozen=True)
class Member:
    """A part in a bonded check: its analysis frame placed into the check's frame."""

    name: str  #: unique in the check (``"stringer_left"``); the same part may be placed twice
    part: MaterialPart
    #: the part's analysis frame → the check's frame
    placement: Matrix = field(default_factory=lambda: [list(row) for row in IDENTITY])
    #: element size near loads and supports (mm); ``None``: the check's ``fem.mesh_size_mm``
    mesh_size_mm: float | None = None

    @classmethod
    def placed(
        cls, model: AssemblyModel, path: str, name: str | None = None, mesh_size_mm: float | None = None
    ) -> Member:
        """The part at ``path`` of an assembly model, where the model places it (the check's
        frame is then the assembly's); ``name`` defaults to the path."""
        instance = model.instance(path)
        part = instance.component
        if not isinstance(part, MaterialPart):
            raise TypeError(f"{path} ({part.name}) has no material: it can't be in a bonded check")
        placement = model.placement(path)
        if part.frame == "output" and part.print_pose is not None:  # its analysis frame is the output
            placement = compose(placement, invert(part.print_pose))
        return cls(name or path.replace("/", "_"), part, placement, mesh_size_mm)

    @property
    def axis(self) -> Vec3:
        """The part's material axis in the check's frame."""
        turned = np.asarray(self.placement, dtype=float)[:3, :3] @ np.asarray(self.part.axis, dtype=float)
        x, y, z = (float(v) for v in turned / np.linalg.norm(turned))
        return x, y, z

    def to_dict(self) -> dict[str, object]:
        """The member as JSON-ready data (with its part's)."""
        return {
            "name": self.name,
            "part": self.part.to_dict(),
            "placement": [[float(v) for v in row] for row in self.placement],
            "material_axis_in_check": list(self.axis),
            "mesh_size_mm": self.mesh_size_mm,
        }


@dataclass(frozen=True)
class Bond:
    """Two members glued where both have faces inside ``region`` that face each other (their
    outward normals opposite): a thin box around the glued face. They are tied there, so neither
    slides nor lifts off the other."""

    first: str
    second: str
    region: Region
    description: str


@dataclass(frozen=True)
class BondedCheck:
    """Parts glued together, checked in one FEM model: loads, supports and limits are given in
    the check's frame as for a part (``fem``); each member is judged by its own material."""

    name: str
    description: str
    members: tuple[Member, ...]
    bonds: tuple[Bond, ...]
    fem: FemSpec
    source: str = ""  #: where the model's choices come from

    def __post_init__(self) -> None:
        """Member names are unique and every bond joins two of them."""
        names = [m.name for m in self.members]
        if not names or len(set(names)) != len(names):
            raise ValueError(f"bonded check {self.name}: member names must be unique, and there must be one")
        for bond in self.bonds:
            if bond.first == bond.second or not {bond.first, bond.second} <= set(names):
                raise ValueError(f"bonded check {self.name}: bond {bond.first}-{bond.second} must join two members")
        if any(m.mesh_size_mm is not None and m.mesh_size_mm <= 0 for m in self.members):
            raise ValueError(f"bonded check {self.name}: mesh_size_mm must be > 0")
        if self.fem.rigid_bodies or any(isinstance(load, RigidLoad) for c in self.fem.load_cases for load in c.loads):
            raise ValueError(f"bonded check {self.name}: rigid bodies are not supported yet")

    def member(self, name: str) -> Member:
        """The member called ``name``."""
        return next(m for m in self.members if m.name == name)

    def parts(self) -> list[MaterialPart]:
        """The distinct parts of the members, in order."""
        found: list[MaterialPart] = []
        for member in self.members:
            if member.part.name not in (p.name for p in found):
                found.append(member.part)
        return found

    def describe(self) -> list[str]:
        """A readable summary, line by line."""
        lines = [f"{self.name}: {self.description}", "  bonded check (several parts in one FEM model)"]
        for m in self.members:
            lines.append(f"  member {m.name}: part {m.part.name} ({m.part.material.name}), material axis {m.axis}")
        lines += [f"  bond {b.first}-{b.second}: {b.description}" for b in self.bonds]
        return lines + self.fem.describe()

    def to_dict(self) -> dict[str, object]:
        """Everything the check (or its reviewer) needs, as JSON-ready data. Hashed for the
        verdicts: keep the keys and their order stable."""
        return {
            "name": self.name,
            "description": self.description,
            "type": "bonded check",
            "units": "mm, N, MPa, degrees, mm/s²; displacement and loads in the check's frame",
            "members": [m.to_dict() for m in self.members],
            "bonds": plain(self.bonds),
            "fem": self.fem.to_dict(),
            "source": self.source,
        }


def covering_checks(checks: Sequence[BondedCheck]) -> dict[str, list[str]]:
    """Part name → the bonded checks it is a member of."""
    found: dict[str, list[str]] = {}
    for check in checks:
        for part in check.parts():
            found.setdefault(part.name, []).append(check.name)
    return found
