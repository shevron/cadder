"""Assemblies: parts placed or checked together.

* :class:`Assembly`: parts and sub-assemblies placed by connecting their handles
  (:mod:`cadder.assembly.model`, :mod:`cadder.assembly.builder`), for fit checks, renders, the
  design diff and the bill of materials.
* :class:`AssemblyCheck`: parts checked together on the sum of their FEM deflections and the
  play between them (:mod:`cadder.assembly.checks`).
* :class:`BondedCheck`: parts glued together or pressing on each other, checked in one FEM model,
  each by its own material (:mod:`cadder.assembly.bonded`).

FreeCAD assemblies with rigid bodies and joints are :mod:`cadder.freecad`.
"""

from cadder.assembly.bonded import Bond, BondedCheck, Contact, Fastening, Member
from cadder.assembly.builder import Assembly, AssemblyBuilder, InstanceRef, handedness_problems, registration_problems
from cadder.assembly.checks import AssemblyCheck, AssemblyLimit, AssemblyTerm
from cadder.assembly.model import (
    AssemblyModel,
    AssemblyNode,
    Connection,
    Fixed,
    HandleRef,
    Instance,
    Joint,
    Parameter,
    PlacedPart,
    Revolute,
    Slider,
)

__all__ = [
    "Assembly",
    "AssemblyBuilder",
    "AssemblyCheck",
    "AssemblyLimit",
    "AssemblyModel",
    "AssemblyNode",
    "AssemblyTerm",
    "Bond",
    "BondedCheck",
    "Connection",
    "Contact",
    "Fastening",
    "Fixed",
    "HandleRef",
    "Instance",
    "InstanceRef",
    "Joint",
    "Member",
    "Parameter",
    "PlacedPart",
    "Revolute",
    "Slider",
    "handedness_problems",
    "registration_problems",
]
