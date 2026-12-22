"""What a booklet reads from the model: its instances as units, modules and hardware, and the
connections that say which way a thing goes in.

A *unit* is an instance that moves as one: a pattern's instance at the pattern's depth
(``box/*`` names each part of the box, ``box`` the whole box). *Hardware* is a unit of bought
parts only. A *module* is a top-level unit that is not hardware.
"""

from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass

import numpy as np

from cadder.assembly import AssemblyModel, Instance, PlacedPart
from cadder.handles import compose, handle
from cadder.illustrate import named
from cadder.part import Part, PartKind
from cadder.project import Project
from cadder.types import Matrix


class Models:
    """A project's assemblies, built once each."""

    def __init__(self, project: Project) -> None:
        self.project = project
        self._built: dict[str, AssemblyModel] = {}

    def __reduce__(self) -> tuple[type[None], tuple[()]]:
        """A build's cache: Sphinx pickles its settings, and this as nothing."""
        return type(None), ()

    def assembly(self, name: str | None = None) -> AssemblyModel:
        """The model of the assembly ``name`` (default: the root assembly)."""
        name = name or self.project.root_assembly
        if name is None:
            raise ValueError("name an assembly: the project has no root_assembly")
        if name not in self._built:
            assemblies = self.project.assemblies()
            if name not in assemblies:
                raise KeyError(f"no assembly is named {name!r}")
            self._built[name] = assemblies[name].model()
        return self._built[name]


def part_paths(model: AssemblyModel) -> list[str]:
    """The paths of the model's parts, reference geometry left out."""
    return [placed.path for placed in model.walk() if placed.part.kind.listed]


def under(path: str, unit: str) -> bool:
    """Whether ``path`` is ``unit`` or inside it."""
    return path == unit or path.startswith(unit + "/")


def matching(model: AssemblyModel, patterns: Sequence[str]) -> list[PlacedPart]:
    """The parts that any pattern names; a pattern that names none is a ``KeyError``."""
    parts = list(model.walk())
    for pattern in patterns:
        if not any(named(placed.path, pattern) for placed in parts):
            raise KeyError(f"nothing is named {pattern!r} in {model.assembly.name}")
    return [placed for placed in parts if any(named(placed.path, pattern) for pattern in patterns)]


def units(paths: Iterable[str], patterns: Sequence[str]) -> list[str]:
    """The units that ``patterns`` name among ``paths``, in the order of the paths."""
    found: dict[str, None] = {}
    for path in paths:
        for pattern in patterns:
            if named(path, pattern):
                found["/".join(path.split("/")[: len(pattern.split("/"))])] = None
                break
    return list(found)


def is_hardware(parts: Iterable[Part]) -> bool:
    """Whether all of a unit's parts are bought."""
    return all(part.kind is PartKind.PURCHASED for part in parts)


@dataclass(frozen=True)
class Contact:
    """Two connected parts, each with its handle's z (the contact face's outward normal) in the
    assembly's frame."""

    first: str
    first_normal: tuple[float, float, float]
    second: str
    second_normal: tuple[float, float, float]


def contacts(model: AssemblyModel, prefix: str = "", transform: Matrix | None = None) -> list[Contact]:
    """Every connection of the model and its sub-assemblies, between the parts that carry the
    handles (an exposed handle's is followed down to its part)."""
    transform = handle([0, 0, 0]) if transform is None else transform
    instances = {instance.name: instance for instance in model.instances}
    found = []
    for connection in model.connections:
        ends = []
        for ref in (connection.own, connection.target):
            instance = instances[ref.instance]
            matrix = compose(transform, instance.placement, instance.handle(ref.name).matrix)
            z = np.array(matrix)[:3, 2]
            x, y, w = (z / np.linalg.norm(z)).tolist()
            ends.append((prefix + _carrier(instance, ref.name), (x, y, w)))
        found.append(Contact(*ends[0], *ends[1]))
    for instance in model.instances:
        if instance.model is not None:
            inner = compose(transform, instance.placement)
            found += contacts(instance.model, f"{prefix}{instance.name}/", inner)
    return found


def _carrier(instance: Instance, name: str) -> str:
    """The path (from the instance's parent) of the part whose handle the instance's ``name`` is."""
    if instance.model is None or name not in instance.model.exposed_refs:
        return instance.name
    ref = instance.model.exposed_refs[name]
    return f"{instance.name}/{_carrier(instance.model.instance(ref.instance), ref.name)}"


def way_out(
    unit: str, placed: set[str], found: Sequence[Contact], stacked: Collection[str] = ()
) -> tuple[float, float, float] | None:
    """The direction ``unit`` is pulled out from the parts ``placed``: the normal of the face it
    sits on. Of several faces the most upward one; ``None`` if it touches none of them.

    A unit that sits on none may be stacked on others of ``stacked`` (a bolt on its washer): it
    then goes the way of the nearest of them that does sit on a face.
    """
    level, seen = [unit], {unit}
    while level:
        normals, above = [], []
        for current in level:
            for contact in found:
                for own, other, normal in (
                    (contact.first, contact.second, contact.second_normal),
                    (contact.second, contact.first, contact.first_normal),
                ):
                    if not under(own, current) or under(other, current):
                        continue
                    if other in placed:
                        normals.append(normal)
                    above += [next_one for next_one in stacked if next_one not in seen and under(other, next_one)]
        if normals:
            return max(normals, key=lambda normal: round(normal[2], 6))
        level = list(dict.fromkeys(above))
        seen.update(level)
    return None


@dataclass(frozen=True)
class Kind:
    """Equal units: how many there are, one of their paths, and what to call them."""

    path: str
    count: int
    name: str


def signature(model: AssemblyModel, path: str) -> tuple[tuple[Part, int], ...]:
    """What the unit at ``path`` is made of: its listed parts and how many of each."""
    parts = Counter(p.part for p in model.walk() if under(p.path, path) and p.part.kind.listed)
    return tuple(sorted(parts.items(), key=lambda item: item[0].name))


def module_kinds(model: AssemblyModel) -> list[Kind]:
    """The modules of the model: its top-level instances that are not hardware, those with the
    same bill of materials counted together."""
    found: dict[tuple[tuple[Part, int], ...], list[str]] = {}
    names: dict[tuple[tuple[Part, int], ...], dict[str, None]] = {}
    for instance in model.instances:
        key = signature(model, instance.name)
        if not key or is_hardware(part for part, _ in key):
            continue
        found.setdefault(key, []).append(instance.name)
        names.setdefault(key, {})[instance.component.name.replace("_", " ").capitalize()] = None
    return [Kind(paths[0], len(paths), " / ".join(names[key])) for key, paths in found.items()]


def letters(model: AssemblyModel, base: str) -> dict[str, str]:
    """A letter for each part of the module at ``base`` ("": the whole model), by path: equal parts
    share one, in the order the assembly adds them."""
    given: dict[str, str] = {}
    lettered = {}
    for placed in model.walk():
        if (base and not under(placed.path, base)) or not placed.part.kind.listed:
            continue
        name = placed.part.bom_entry().name
        if name not in given:
            number = len(given)
            given[name] = chr(ord("A") + number % 26) * (number // 26 + 1)
        lettered[placed.path] = given[name]
    return lettered
