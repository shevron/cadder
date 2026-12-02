"""The build worker's requests, run in the worker's process (:mod:`cadder.studio.worker`)."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cadder.project import load_project
from cadder.studio import scene
from cadder.studio.worker import NotFoundError, source_folders, sources_hash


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
        assemblies = self.project.assemblies()
        if name not in assemblies:
            raise NotFoundError(f"no assembly {name!r}")
        assembly = assemblies[name]
        known = {p.name for p in assembly.parameters}
        return scene.assembly_scene(assembly, {k: float(v) for k, v in values.items() if k in known}, self.ids)

    def _part(self, part_id: str) -> dict[str, object]:
        return scene.part_info(self._find(part_id), self.ids, self.project)

    def _mesh(self, part_id: str) -> bytes:
        part = self._find(part_id)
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
