"""The build worker's requests, run in the worker's process (:mod:`cadder.studio.worker`)."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cadder import formats, layout
from cadder.assembly import Assembly, AssemblyModel
from cadder.fem.report import fem_state
from cadder.handles import handle
from cadder.part import Part
from cadder.project import load_project
from cadder.studio import scene
from cadder.studio.picture import ShownPart, ViewPicture, view_png
from cadder.studio.sources import NotFoundError, source_folders, sources_hash

#: what plates are laid out for: the bed (x, y), the largest print height (None: any) and the gap
Printer = tuple[tuple[float, float], float | None, float]


class Handlers:
    """The project, loaded once, and what the server asks of it."""

    def __init__(self, spec: str, cache_dir: Path) -> None:
        self.project = load_project(spec)
        self.ids = scene.PartIds()
        self.cache_dir = cache_dir
        self.sources = sources_hash(source_folders(self.project.root, self.project.source_dirs))

    def handle(self, operation: str, args: tuple[Any, ...]) -> Any:
        """Run one request."""
        method = getattr(self, f"_{operation}", None)
        if method is None:
            raise ValueError(f"unknown request {operation!r}")
        return method(*args)

    def _project(self) -> dict[str, object]:
        return scene.project_summary(self.project, self.ids)

    def _assembly(self, name: str, values: Mapping[str, float]) -> dict[str, object]:
        assembly, known = self._find_assembly(name, values)
        return scene.assembly_scene(assembly, known, self.ids, self.project.ledger())

    def _assembly_info(self, name: str, values: Mapping[str, float], path: str) -> dict[str, object]:
        """Size, mass and materials of the assembly, or of its sub-assembly at ``path``."""
        return scene.assembly_info(self._submodel(name, values, path), self._mesh_of)

    def _plates(self, name: str, values: Mapping[str, float], printer: Printer) -> dict[str, object]:
        return layout.layout_dict(self._layout(name, values, printer), self.ids.id)

    def _plates_zip(self, name: str, values: Mapping[str, float], printer: Printer) -> formats.ExportedFile:
        return formats.plates_file(self._layout(name, values, printer), name, "stl")

    def _part_download(self, part_id: str, key: str) -> formats.ExportedFile:
        """The part as a file of the format ``key``."""
        part = self._find(part_id)
        try:
            return formats.part_file(part, key)
        except formats.UnknownFormatError as error:
            raise NotFoundError(str(error)) from None

    def _assembly_download(self, name: str, key: str, values: Mapping[str, float], path: str) -> formats.ExportedFile:
        """The assembly, or its sub-assembly at ``path``, as a file of the format ``key``."""
        model = self._submodel(name, values, path)
        assembly = formats.NamedAssembly(model, path.rpartition("/")[2] or name, self.project.ledger())
        try:
            return formats.assembly_file(self.project, assembly, key)
        except formats.UnknownFormatError as error:
            raise NotFoundError(str(error)) from None

    def _assembly_picture(self, name: str, values: Mapping[str, float], view: ViewPicture) -> formats.ExportedFile:
        """A PNG of the assembly as the page's 3D view shows it."""
        assembly, known = self._find_assembly(name, values)
        placed = assembly.model(**known).walk()
        shown = [ShownPart(p.path, self._mesh_of(p.part), p.part.kind.value, p.placement, p.color) for p in placed]
        return _picture(name, shown, view)

    def _part_picture(self, part_id: str, view: ViewPicture) -> formats.ExportedFile:
        """A PNG of the part as the page's 3D view shows it."""
        part = self._find(part_id)
        return _picture(part.name, [ShownPart("", self._mesh_of(part), part.kind.value, handle([0, 0, 0]))], view)

    def _layout(self, name: str, values: Mapping[str, float], printer: Printer) -> layout.Layout:
        assembly, known = self._find_assembly(name, values)
        bed, height, gap = printer
        return layout.pack(layout.printed_parts(assembly.model(**known)), bed, gap, height)

    def _submodel(self, name: str, values: Mapping[str, float], path: str) -> AssemblyModel:
        """The assembly built with ``values``, or its sub-assembly at ``path``."""
        assembly, known = self._find_assembly(name, values)
        try:
            return assembly.model(**known).submodel(path)
        except KeyError as error:
            raise NotFoundError(error.args[0]) from None

    def _find_assembly(self, name: str, values: Mapping[str, float]) -> tuple[Assembly, dict[str, float]]:
        """The assembly, and those of ``values`` that are its parameters."""
        assemblies = self.project.assemblies()
        if name not in assemblies:
            raise NotFoundError(f"no assembly {name!r}")
        assembly = assemblies[name]
        known = {p.name for p in assembly.parameters}
        return assembly, {k: float(v) for k, v in values.items() if k in known}

    def _part(self, part_id: str) -> dict[str, object]:
        return scene.part_info(self._find(part_id), self.ids, self.project)

    def _fem(self, part_id: str) -> dict[str, object]:
        """The part's FEM state (:func:`cadder.fem.report.fem_state`; the geometry not compared)."""
        project = self.project
        return fem_state(self._find(part_id), project.parts(), project.verdicts, project.path("fem"))

    def _fem_folder(self) -> str:
        """Where the official FEM results are."""
        return str(self.project.path("fem"))

    def _mesh(self, part_id: str) -> bytes:
        return self._mesh_of(self._find(part_id))

    def _mesh_of(self, part: Part) -> bytes:
        """The part's mesh, from the cache if it is there."""
        path = self.cache_dir / self.sources / f"{scene.fingerprint(part)}.mesh"
        if path.is_file():
            return path.read_bytes()
        data = scene.mesh_bytes(part)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return data

    def _find(self, part_id: str) -> Any:
        if part_id not in self.ids.parts:  # a new worker: learn the ids in the order the page did
            self._project()
            for name in self.project.assemblies():
                if part_id in self.ids.parts:
                    break
                self._assembly(name, {})
        part = self.ids.parts.get(part_id)
        if part is None:
            raise NotFoundError(f"no part {part_id!r} (ids come from the project and the assemblies shown)")
        return part


def _picture(name: str, parts: list[ShownPart], view: ViewPicture) -> formats.ExportedFile:
    try:
        return formats.ExportedFile(f"{name}.png", "image/png", view_png(parts, view))
    except ValueError as error:
        raise NotFoundError(str(error)) from None
