"""The file formats a project's parts, assemblies and print plates are exported in.

One table per subject, used by ``cadder export`` and by the studio's Download menus: a new format is a
function that returns the file's bytes and an entry here. An entry's ``offered`` says for which
subjects the format makes sense (it follows from a part's kind, C9). That is what a menu lists and what
an export without names writes; a part given by name is written in any format of the table.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from cadder import layout
from cadder.assembly.model import AssemblyModel
from cadder.bom import bom, bom_csv
from cadder.ledger import IpnLedger
from cadder.part import Part
from cadder.project import Project
from cadder.render import select, shown
from cadder.step import EmptyAssemblyError, assembly_node, assembly_stem, part_node, step_bytes


class UnknownFormatError(ValueError):
    """A format that a part, an assembly or a print plate can't be exported in."""


@dataclass(frozen=True)
class NamedAssembly:
    """An assembly (or sub-assembly) to export: its model, its name and the project's part numbers."""

    model: AssemblyModel
    name: str
    ledger: IpnLedger | None = None


def _always(_: object) -> bool:
    return True


@dataclass(frozen=True)
class Format[Subject]:
    """A file format of a part, an assembly or a layout of print plates."""

    key: str  #: its name on the command line and in the studio's URLs
    label: str  #: the menu's text
    hint: str  #: what the file holds, under the label
    suffix: str  #: what follows the subject's name in the file name
    media_type: str
    write: Callable[[Subject], bytes]  #: returns the file's bytes
    offered: Callable[[Subject], bool] = _always  #: whether it makes sense for the subject


@dataclass(frozen=True)
class ExportedFile:
    """A file to save."""

    filename: str
    media_type: str
    data: bytes


def _part_stl(part: Part) -> bytes:
    return layout.stl_bytes(layout.print_mesh(part), part.name)


def _part_step(part: Part) -> bytes:
    return step_bytes(part_node(part))


def _assembly_step(assembly: NamedAssembly) -> bytes:
    return step_bytes(assembly_node(assembly.model, assembly.name))


def _step_without_reference(assembly: NamedAssembly) -> bytes:
    try:
        return step_bytes(assembly_node(assembly.model, assembly.name, include_reference=False))
    except EmptyAssemblyError as error:
        raise UnknownFormatError(str(error)) from None


def _has_both_kinds(assembly: NamedAssembly) -> bool:
    """A second STEP file makes sense only if it differs from the first and still has parts."""
    return {placed.part.kind.listed for placed in assembly.model.walk()} == {True, False}


def _assembly_bom(assembly: NamedAssembly) -> bytes:
    return bom_csv(bom(assembly.model, ledger=assembly.ledger)).encode()


PART_FORMATS: tuple[Format[Part], ...] = (
    Format("stl", "STL", "Mesh, as printed", ".stl", "model/stl", _part_stl, lambda part: part.kind.printed),
    Format("step", "STEP", "Exact geometry, in the part's model frame", ".step", "model/step", _part_step),
)
ASSEMBLY_FORMATS: tuple[Format[NamedAssembly], ...] = (
    Format("step", "STEP", "Exact geometry, all parts in place", ".step", "model/step", _assembly_step),
    Format(
        "step-no-reference",
        "STEP without reference geometry",
        "Only the parts to make or buy",
        ".step",
        "model/step",
        _step_without_reference,
        _has_both_kinds,
    ),
    Format("bom", "BOM (CSV)", "Bill of materials", "-bom.csv", "text/csv; charset=utf-8", _assembly_bom),
)
PLATE_FORMATS: tuple[Format[layout.Layout], ...] = (
    Format("stl", "STL (zip)", "A mesh per plate", "-plates.zip", "application/zip", layout.plates_zip),
)


def menu[Subject](formats: Sequence[Format[Subject]], subject: Subject) -> list[dict[str, str]]:
    """The formats offered for ``subject``, as a menu needs them."""
    return [{"key": f.key, "label": f.label, "hint": f.hint} for f in formats if f.offered(subject)]


def part_file(part: Part, key: str, name: str | None = None) -> ExportedFile:
    """The part as the format ``key``, also when the format is not offered for it; ``name`` is the
    file's (default: the part's)."""
    found = _find(PART_FORMATS, key, "a part")
    return ExportedFile((name or part.name) + found.suffix, found.media_type, found.write(part))


def assembly_file(project: Project, assembly: NamedAssembly, key: str) -> ExportedFile:
    """The assembly (or sub-assembly) as the format ``key``."""
    found = _find(ASSEMBLY_FORMATS, key, "an assembly")
    shared = any(part_format.suffix == found.suffix for part_format in PART_FORMATS)
    stem = assembly.name
    if shared:
        stem = assembly_stem(project, stem, include_reference=key != "step-no-reference")
    return ExportedFile(stem + found.suffix, found.media_type, found.write(assembly))


def plates_file(plates: layout.Layout, name: str, key: str) -> ExportedFile:
    """The print plates of the assembly ``name`` as the format ``key``."""
    found = _find(PLATE_FORMATS, key, "print plates")
    return ExportedFile(name + found.suffix, found.media_type, found.write(plates))


def export_files(
    project: Project,
    keys: Iterable[str],
    names: Iterable[str] | None = None,
    out_dir: Path | None = None,
    log: Callable[[str], None] = print,
) -> list[Path]:
    """Export parts and assemblies in the formats ``keys``; returns the paths.

    With ``names``, each of them in every format (a name that is both a part and an assembly is
    exported as each one that has the format). Without, the assemblies and the parts the project
    makes, each in those of the formats that are offered for it. Nothing is written if a format is
    wrong for a name.
    """
    keys, names = list(dict.fromkeys(keys)), list(dict.fromkeys(names or ()))
    part_keys, assembly_keys = [f.key for f in PART_FORMATS], [f.key for f in ASSEMBLY_FORMATS]
    known = list(dict.fromkeys([*part_keys, *assembly_keys]))
    if not keys:
        raise UnknownFormatError(f"no format given (there are: {', '.join(known)})")
    for key in keys:
        if key not in known:
            raise UnknownFormatError(f"no format {key!r} (there are: {', '.join(known)})")
    project.check_design()
    parts, assemblies = project.parts(), project.assemblies()
    select(names, [*parts, *assemblies])  # refuses unknown names
    for name in names:
        for key in keys:
            if not (name in parts and key in part_keys) and not (name in assemblies and key in assembly_keys):
                formats, what = (PART_FORMATS, "a part") if name in parts else (ASSEMBLY_FORMATS, "an assembly")
                raise UnknownFormatError(f"{name}: {_refusal(formats, key, what)}")

    out_dir = out_dir or project.path("export")
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []

    def save(found: ExportedFile) -> None:
        path = out_dir / found.filename
        path.write_bytes(found.data)
        log(f"wrote {shown(project, path)}")
        written.append(path)

    for name in names or [n for n, part in parts.items() if part.kind.made]:
        if name in parts:
            part = parts[name]
            for part_format in PART_FORMATS:
                if part_format.key in keys and (names or part_format.offered(part)):
                    save(part_file(part, part_format.key, name))
    for name in names or assemblies:
        if name in assemblies and set(assembly_keys).intersection(keys):
            assembly = NamedAssembly(assemblies[name].model(), name, project.ledger())
            for assembly_format in ASSEMBLY_FORMATS:
                if assembly_format.key in keys and (names or assembly_format.offered(assembly)):
                    save(assembly_file(project, assembly, assembly_format.key))
    return written


def _find[Subject](formats: Sequence[Format[Subject]], key: str, what: str) -> Format[Subject]:
    for found in formats:
        if found.key == key:
            return found
    raise UnknownFormatError(_refusal(formats, key, what))


def _refusal[Subject](formats: Sequence[Format[Subject]], key: str, what: str) -> str:
    """Why ``what`` can't be exported as ``key``."""
    return f"{what} can't be exported as {key!r}, only as {', '.join(f.key for f in formats)}"
