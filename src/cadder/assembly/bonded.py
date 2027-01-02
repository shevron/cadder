"""Bonded checks: an FEM check of several parts of their own materials, joined together.

A part's own check (:class:`cadder.part.MaterialPart`) holds what it is fastened to as supports.
Where parts are glued over whole faces (a skin on its stringers), that misses how each stiffens
the other: a :class:`BondedCheck` places its :class:`Member` parts in one frame and solves them
in one model, tied together where a :class:`Bond` says they are glued. Where they only press on
each other, a :class:`Contact` lets them slide and lift, held by its :class:`Fastening` places.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from cadder.assembly.model import IDENTITY, AssemblyModel
from cadder.handles import Handle, compose, invert
from cadder.part import OMIT_DEFAULT, FemSpec, MaterialPart, PartKind, check_joints, plain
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
    #: how far (mm) from the edge of the bonded faces strength is judged, on every mesh; ``None``: 1.5
    #: element sizes, as beside a load. For welds of ductile metal under static load only: half the
    #: thinnest wall's thickness. The mesh beside the bond is then made fine enough for it
    judged_from_mm: float | None = field(default=None, metadata={OMIT_DEFAULT: True})
    #: element size (mm) of both members beside the bond, where it is finer than theirs; ``None``: as
    #: elsewhere. For a bond far from the loads. It doesn't change how far from the bond strength is judged
    mesh_size_mm: float | None = field(default=None, metadata={OMIT_DEFAULT: True})

    def __post_init__(self) -> None:
        """The distance and the element size are lengths."""
        for name, length in (("judged_from_mm", self.judged_from_mm), ("mesh_size_mm", self.mesh_size_mm)):
            if length is not None and length <= 0:
                raise ValueError(f"bond {self.first}-{self.second}: {name} must be > 0")


@dataclass(frozen=True)
class Fastening:
    """A place in a :class:`Contact` where a screw (or a clip, a bolt) holds the two members
    together across their faces: the part of the contact inside ``region``. Its tightening force is
    not modeled, and it is not checked itself."""

    name: str  #: unique in its contact
    region: Region
    description: str = ""
    #: stiffness across the faces (N/mm), against parting them; 0 is rigid
    pull_n_mm: float = 0.0
    #: stiffness along the faces (N/mm), such as a screw's slip modulus; 0 lets them slide (a slot)
    slip_n_mm: float = 0.0


@dataclass(frozen=True)
class Contact:
    """Two members that touch where both have faces inside ``region`` that face each other, as for
    a :class:`Bond`, but are not glued: they only push on each other, without friction, so they
    slide along the faces and lift off each other, except where a fastening holds them."""

    first: str
    second: str
    region: Region
    description: str
    fastenings: tuple[Fastening, ...] = ()
    #: how the faces give under pressure (N/mm³: pressure per mm they sink into each other); 0 is rigid
    stiffness_n_mm3: float = 0.0

    def __post_init__(self) -> None:
        """Fastening names are unique, and no stiffness is negative."""
        names = [f.name for f in self.fastenings]
        if len(set(names)) != len(names):
            raise ValueError(f"contact {self.first}-{self.second}: fastening names must be unique")
        if min(self.stiffness_n_mm3, *(k for f in self.fastenings for k in (f.pull_n_mm, f.slip_n_mm)), 0.0) < 0:
            raise ValueError(f"contact {self.first}-{self.second}: a stiffness must be >= 0")


def joint_labels(joints: Sequence[Bond | Contact]) -> list[str]:
    """What each of the bonds (or of the contacts) of a check is called in its report:
    ``"<first>-<second>"``, numbered in order (``"<first>-<second> #1"``) where several have the
    same name."""
    names = [f"{joint.first}-{joint.second}" for joint in joints]
    return [
        name if names.count(name) == 1 else f"{name} #{names[: index + 1].count(name)}"
        for index, name in enumerate(names)
    ]


@dataclass(frozen=True)
class BondedCheck:
    """Parts glued together (``bonds``) or pressing on each other (``contacts``), checked in one FEM
    model: loads, supports and limits are given in the check's frame as for a part (``fem``); each
    member is judged by its own material."""

    name: str
    description: str
    members: tuple[Member, ...]
    bonds: tuple[Bond, ...]
    fem: FemSpec
    source: str = ""  #: where the model's choices come from
    contacts: tuple[Contact, ...] = ()  #: members that touch but are not glued

    def __post_init__(self) -> None:
        """Member names are unique and every bond and contact joins two of them."""
        names = [m.name for m in self.members]
        if not names or len(set(names)) != len(names):
            raise ValueError(f"bonded check {self.name}: member names must be unique, and there must be one")
        for bond in self.bonds:
            if bond.first == bond.second or not {bond.first, bond.second} <= set(names):
                raise ValueError(f"bonded check {self.name}: bond {bond.first}-{bond.second} must join two members")
            if bond.judged_from_mm is not None:
                for part in (self.member(bond.first).part, self.member(bond.second).part):
                    if part.kind is PartKind.PRINTED or not part.material.is_isotropic:
                        raise ValueError(
                            f"bonded check {self.name}: bond {bond.first}-{bond.second}: judged_from_mm is for welds "
                            f"of ductile metal, not for {part.name} ({part.material.name})"
                        )
        for contact in self.contacts:
            label = f"contact {contact.first}-{contact.second}"
            if contact.first == contact.second or not {contact.first, contact.second} <= set(names):
                raise ValueError(f"bonded check {self.name}: {label} must join two members")
        if any(m.mesh_size_mm is not None and m.mesh_size_mm <= 0 for m in self.members):
            raise ValueError(f"bonded check {self.name}: mesh_size_mm must be > 0")
        if self.fem.joints:
            check_joints(f"bonded check {self.name}", self.fem, self.analysis_handles())

    def analysis_handles(self) -> dict[str, tuple[Handle, ...]]:
        """The members' handles in the check's frame, as ``"<member>/<handle>"``: what its joints name."""
        return {
            f"{member.name}/{name}": tuple(handle.transformed(member.placement) for handle in group)
            for member in self.members
            for name, group in member.part.analysis_handles().items()
        }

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
        lines += [
            f"  bond {label}: {b.description}"
            + (f" (strength judged from {b.judged_from_mm:g} mm)" if b.judged_from_mm is not None else "")
            + (f" (elements of {b.mesh_size_mm:g} mm beside it)" if b.mesh_size_mm is not None else "")
            for label, b in zip(joint_labels(self.bonds), self.bonds, strict=True)
        ]
        for label, c in zip(joint_labels(self.contacts), self.contacts, strict=True):
            held = f" (fastened at {', '.join(f.name for f in c.fastenings)})" if c.fastenings else ""
            lines.append(f"  contact {label}: {c.description}{held}")
        return lines + self.fem.describe()

    def to_dict(self) -> dict[str, object]:
        """Everything the check (or its reviewer) needs, as JSON-ready data. Hashed for the
        verdicts: keep the keys and their order stable (``contacts`` only where there are any)."""
        return {
            "name": self.name,
            "description": self.description,
            "type": "bonded check",
            "units": "mm, N, MPa, degrees, mm/s²; displacement and loads in the check's frame",
            "members": [m.to_dict() for m in self.members],
            "bonds": plain(self.bonds),
            "fem": self.fem.to_dict(self.analysis_handles() if self.fem.joints else {}),
            "source": self.source,
            **({"contacts": plain(self.contacts)} if self.contacts else {}),
        }


def covering_checks(checks: Sequence[BondedCheck]) -> dict[str, list[str]]:
    """Part name → the bonded checks it is a member of."""
    found: dict[str, list[str]] = {}
    for check in checks:
        for part in check.parts():
            found.setdefault(part.name, []).append(check.name)
    return found
