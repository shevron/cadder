"""STEP files of a project's parts and assemblies (``cadder step``).

A part is one solid in its model frame (or, with ``print_frame``, as it is printed); an assembly
is a tree of the assembly model's instances, each placed by its matrix, with every distinct part
stored once however often it is placed, the faces' colors, and the instance paths as names
(``gantry/carriage/wheel_0``).
"""

import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path

import numpy as np

from cadder import cad
from cadder.assembly.model import AssemblyModel
from cadder.cad import StepNode
from cadder.handles import compose, mirror_matrix
from cadder.part import Part
from cadder.project import Project
from cadder.render import select, shown

#: the reflection a mirror image's geometry is mirrored through (a placement can't mirror)
_MIRROR = mirror_matrix((1, 0, 0))


def part_node(part: Part, name: str | None = None, *, print_frame: bool = False) -> StepNode:
    """A part as a STEP leaf: its model frame, or the frame it is printed in."""
    solid = part.print_solid() if print_frame else part.solid()
    return StepNode(name or part.name, solid, key=(part, False), product=part.name)


def assembly_node(model: AssemblyModel, name: str | None = None) -> StepNode:
    """An assembly model as a STEP tree: sub-assemblies nest, equal parts share one shape."""
    children = []
    for instance in model.instances:
        if instance.model is not None:
            node = assembly_node(instance.model, instance.name)
            children.append(_placed(node, instance.placement))
            continue
        part = instance.component
        assert isinstance(part, Part)
        mirrored = float(np.linalg.det(np.array(instance.placement)[:3, :3])) < 0
        solid = part.solid().align(_MIRROR) if mirrored else part.solid()
        placement = compose(instance.placement, _MIRROR) if mirrored else instance.placement
        children.append(
            StepNode(
                instance.name,
                solid,
                placement=placement,
                color=instance.color,
                key=(part, mirrored),
                product=part.name + (" (mirrored)" if mirrored else ""),
            )
        )
    return StepNode(name or model.assembly.name, children=tuple(children))


def _placed(node: StepNode, placement: list[list[float]]) -> StepNode:
    return StepNode(node.name, node.solid, node.children, placement, node.color, node.key, node.product)


def assembly_stem(project: Project, name: str) -> str:
    """The file name (without suffix) of the assembly ``name``: a part of that name has its own file."""
    return f"{name}_assembly" if name in project.parts() else name


def step_bytes(node: StepNode) -> bytes:
    """The STEP file of a tree of parts, in memory."""
    with tempfile.TemporaryDirectory() as folder:  # OpenCASCADE's writer takes a path
        path = Path(folder) / "model.step"
        cad.export_step(node, str(path))
        return path.read_bytes()


def export_steps(
    project: Project,
    names: Iterable[str] | None = None,
    out_dir: Path | None = None,
    *,
    print_frame: bool = False,
    log: Callable[[str], None] = print,
) -> list[Path]:
    """Export parts and assemblies of the project as STEP (default: its assemblies and the parts it
    makes); returns the paths."""
    project.check_design()
    parts, assemblies = project.parts(), project.assemblies()
    default = [*(n for n, p in parts.items() if p.kind.made), *(n for n in assemblies if n not in parts)]
    default += [n for n in assemblies if n in parts]  # (a name that is both: its part and its assembly)
    default = list(dict.fromkeys(default))  # once each: a name's part and assembly are written together
    out_dir = out_dir or project.path("step")
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name in select(names, [*parts, *assemblies]) if names else default:
        if name in parts:  # a name can be both a part and an assembly: each is exported
            written.append(
                _write(project, part_node(parts[name], print_frame=print_frame), out_dir / f"{name}.step", log)
            )
        if name in assemblies:
            node = assembly_node(assemblies[name].model(), name)
            written.append(_write(project, node, out_dir / f"{assembly_stem(project, name)}.step", log))
    return written


def _write(project: Project, node: StepNode, path: Path, log: Callable[[str], None]) -> Path:
    cad.export_step(node, str(path))
    log(f"wrote {shown(project, path)}")
    return path
