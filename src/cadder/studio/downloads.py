"""The files the studio offers of a part and of an assembly: one entry per format.

The page builds its Download menus from these tables (``/api/project`` lists them) and one
endpoint each serves them, so a new format is a function that returns the file's bytes and an
entry here.
"""

from collections.abc import Callable
from dataclasses import dataclass

from cadder import layout
from cadder.assembly import AssemblyModel
from cadder.bom import bom, bom_csv
from cadder.part import Part
from cadder.project import Project
from cadder.step import assembly_node, assembly_stem, part_node, step_bytes
from cadder.studio.sources import NotFoundError


@dataclass(frozen=True)
class Format[Writer]:
    """A file format of a Download menu."""

    key: str  #: its name in the URL
    label: str  #: the menu's text
    hint: str  #: what the file holds, under the label
    suffix: str  #: what follows the part's or assembly's name in the file name
    media_type: str
    write: Writer  #: returns the file's bytes

    def to_dict(self) -> dict[str, str]:
        """What the page's menu needs."""
        return {"key": self.key, "label": self.label, "hint": self.hint}


@dataclass(frozen=True)
class Download:
    """A file to save."""

    filename: str
    media_type: str
    data: bytes


type PartFormat = Format[Callable[[Part], bytes]]
#: a writer gets the project, the assembly's (or sub-assembly's) model and its name
type AssemblyFormat = Format[Callable[[Project, AssemblyModel, str], bytes]]


def _part_stl(part: Part) -> bytes:
    return layout.stl_bytes(layout.print_mesh(part), part.name)


def _part_step(part: Part) -> bytes:
    return step_bytes(part_node(part))


def _assembly_step(_: Project, model: AssemblyModel, name: str) -> bytes:
    return step_bytes(assembly_node(model, name))


def _assembly_bom(project: Project, model: AssemblyModel, _: str) -> bytes:
    return bom_csv(bom(model, ledger=project.ledger())).encode()


PART_FORMATS: tuple[PartFormat, ...] = (
    Format("stl", "STL", "Mesh, as printed", ".stl", "model/stl", _part_stl),
    Format("step", "STEP", "Exact geometry, in the part's model frame", ".step", "model/step", _part_step),
)
ASSEMBLY_FORMATS: tuple[AssemblyFormat, ...] = (
    Format("step", "STEP", "Exact geometry, all parts in place", ".step", "model/step", _assembly_step),
    Format("bom", "BOM (CSV)", "Bill of materials", "-bom.csv", "text/csv; charset=utf-8", _assembly_bom),
)


def menus() -> dict[str, list[dict[str, str]]]:
    """The formats the page offers, for a part and for an assembly."""
    return {"part": [f.to_dict() for f in PART_FORMATS], "assembly": [f.to_dict() for f in ASSEMBLY_FORMATS]}


def part_download(part: Part, key: str) -> Download:
    """The part as the format ``key``."""
    found = _find(PART_FORMATS, key)
    return Download(part.name + found.suffix, found.media_type, found.write(part))


def assembly_download(project: Project, model: AssemblyModel, name: str, key: str) -> Download:
    """The assembly (or sub-assembly) ``model``, called ``name``, as the format ``key``."""
    found = _find(ASSEMBLY_FORMATS, key)
    shared = any(part_format.suffix == found.suffix for part_format in PART_FORMATS)
    stem = assembly_stem(project, name) if shared else name  # not the file name of a part's download
    return Download(stem + found.suffix, found.media_type, found.write(project, model, name))


def _find[Writer](formats: tuple[Format[Writer], ...], key: str) -> Format[Writer]:
    for found in formats:
        if found.key == key:
            return found
    raise NotFoundError(f"no download format {key!r} (there are: {', '.join(f.key for f in formats)})")
