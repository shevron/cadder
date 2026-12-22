"""The values a booklet's text takes from the model, so that no size in it is typed."""

import importlib
import re
from collections.abc import Sequence

from cadder.docs.config import DocsConfig
from cadder.docs.model import Models, matching, module_kinds, part_paths, under, units
from cadder.part import Part
from cadder.project import Project
from cadder.testing import volume as measured_volume

_STEP = re.compile(r"\.?([A-Za-z]\w*)|\[(\d+)\]")


def number(value: float, decimals: int = 1) -> str:
    """A number as a booklet prints it: rounded, without trailing zeros."""
    text = f"{value:.{decimals}f}"
    text = text.rstrip("0").rstrip(".") if "." in text else text
    return "0" if text == "-0" else text


def printed(value: object, decimals: int = 1) -> str:
    """A value as text: a number rounded, several as "a, b and c", a part by its name."""
    if isinstance(value, Part):
        return value.bom_entry().name
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return number(value, decimals)
    if isinstance(value, Sequence) and value:
        listed = [printed(item, decimals) for item in value]
        return listed[0] if len(listed) == 1 else f"{', '.join(listed[:-1])} and {listed[-1]}"
    raise ValueError(f"a {type(value).__name__} is not a value to print")


def params_module(project: Project, settings: DocsConfig) -> str:
    """The module ``{param}`` reads: the settings', or the one in the project's ``params_file``."""
    if settings.params:
        return settings.params
    if project.params_file is None:
        raise ValueError("{param} needs [tool.cadder.docs] params, or the project's params_file")
    path = project.params_file.removesuffix(".py")
    for source in project.source_dirs:
        path = path.removeprefix(f"{source}/")
    return path.replace("/", ".")


def parameter(project: Project, settings: DocsConfig, text: str) -> str:
    """``SPEC.name``, ``SPEC.holes[0]`` or ``SPEC.name:.2f`` read from the parameters' module."""
    path, _, form = text.partition(":")
    value: object = importlib.import_module(params_module(project, settings))
    done = 0
    for found in _STEP.finditer(path):
        if found.start() != done:
            break
        done = found.end()
        name, index = found.groups()
        try:
            value = getattr(value, name) if name else value[int(index)]  # type: ignore[index]
        except AttributeError, IndexError, TypeError:
            raise KeyError(f"there is no parameter {path!r}") from None
    if done != len(path) or not path:
        raise ValueError(f"{path!r} is not a parameter's name")
    if form:
        return format(value, form)
    return printed(value)


def handle_position(models: Models, text: str) -> str:
    """``part.handle.x``: how far the handle is from the part's lowest face along that axis, in
    the part's own frame (a hole's distance from an edge). ``part`` is a registered part, or an
    instance's path in the root assembly; a group's handle is ``name[0]``."""
    found = re.fullmatch(r"(.+?)\.([A-Za-z]\w*(?:\[\d+\])?)\.([xyz])", text.strip())
    if not found:
        raise ValueError(f"{text!r} is not 'part.handle.x'")
    name, handle, axis = found.groups()
    part = _part(models, name)
    handles = part.all_handles()
    if handle not in handles:
        raise KeyError(f"{part.name} has no handle {handle!r} (handles: {', '.join(handles) or 'none'})")
    index = "xyz".index(axis)
    points = part.solid().mesh(triangulate=True)[0]
    return number(handles[handle].origin[index] - min(point[index] for point in points))


def _part(models: Models, name: str) -> Part:
    """A registered part, or the part at an instance's path in the root assembly."""
    part = models.project.parts().get(name)
    if part is None:
        component = models.assembly().instance(name).component
        if not isinstance(component, Part):
            raise ValueError(f"{name!r} is an assembly, not a part")
        part = component
    return part


def size(models: Models, name: str) -> str:
    """A part's size: a cut or sheet part's as on the cut list, another's as printed (x × y × z)."""
    part = _part(models, name.strip())
    if part.kind.cut:
        piece = part.cut_piece()
        sides = [piece.length_mm] if piece.width_mm is None else [piece.length_mm, piece.width_mm]
    else:
        points = part.print_solid().mesh(triangulate=True)[0]
        sides = [max(point[axis] for point in points) - min(point[axis] for point in points) for axis in range(3)]
    return " × ".join(number(side) for side in sides)


def volume(models: Models, name: str) -> str:
    """A part's volume in cm³."""
    return number(measured_volume(_part(models, name.strip()).solid()) / 1000, 0)


def count(models: Models, text: str) -> str:
    """How many the root assembly has of: ``modules``, or what a pattern names."""
    model = models.assembly()
    if text == "modules":
        return str(sum(kind.count for kind in module_kinds(model)))
    matching(model, [text])
    paths = part_paths(model)
    return str(len([unit for unit in units(paths, [text]) if any(under(path, unit) for path in paths)]))
