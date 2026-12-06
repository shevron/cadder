"""Assemblies: parts placed or checked together.

* :class:`Assembly`: parts and sub-assemblies placed by connecting their handles
  (:mod:`cadder.assembly.model`, :mod:`cadder.assembly.builder`), for fit checks, renders, the
  design diff and the bill of materials.
* :class:`AssemblyCheck`: parts checked together on the sum of their FEM deflections and the
  play between them (:mod:`cadder.assembly.checks`).

FreeCAD assemblies with rigid bodies and joints are :mod:`cadder.freecad`.
"""

from cadder.assembly.builder import AssemblyBuilder, InstanceRef, handedness_problems, registration_problems
from cadder.assembly.checks import AssemblyCheck, AssemblyLimit, AssemblyTerm
from cadder.assembly.model import (
    Assembly,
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
    "Connection",
    "Fixed",
    "HandleRef",
    "Instance",
    "InstanceRef",
    "Joint",
    "Parameter",
    "PlacedPart",
    "Revolute",
    "Slider",
    "handedness_problems",
    "registration_problems",
]
