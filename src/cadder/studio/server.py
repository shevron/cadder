"""cadder studio's web server: a FastAPI app on 127.0.0.1 that serves the built front end and
the project's data from the build worker (:mod:`cadder.studio.worker`).

| Endpoint | Returns |
|---|---|
| ``GET /api/project`` | name, parts, assemblies (with parameters), their trees, settings defaults |
| ``GET /api/assembly/{name}?values={json}`` | the tree, placements, connections, BOM, problems |
| ``GET /api/assembly/{name}/info?values=&path=`` | its size, mass and materials (or those of a sub-assembly) |
| ``GET /api/part/{id}`` | the part's information (handles, size, mass, source) |
| ``GET /api/part/{id}/fem?geometry=false`` | its FEM state (:func:`cadder.fem.report.fem_state`) |
| ``GET /api/part/{id}/fem?geometry=true`` | the same with its current geometry compared (an export: seconds; cached) |
| ``GET /api/part/{id}/mesh`` | its mesh in its model frame (binary, :func:`scene.mesh_bytes`) |
| ``GET /api/part/{id}/download/{format}`` | its file as ``stl`` or ``step`` (:mod:`cadder.formats`) |
| ``GET /api/assembly/{name}/plates?values=&bed=220x220&height=200&gap=5`` | its printed parts laid out on beds |
| ``GET /api/assembly/{name}/plates.zip?...`` | those plates' STLs and ``parts.txt`` (a download) |
| ``GET /api/assembly/{name}/download/{format}?values=&path=`` | its ``step`` or ``bom`` (or that of a sub-assembly) |
| ``POST /api/part/{id}/picture`` | a PNG of its 3D view (body: :class:`cadder.studio.picture.ViewPicture`) |
| ``POST /api/assembly/{name}/picture?values=`` | the same of an assembly |
| ``GET /api/status`` | the worker's generation and whether the sources changed since it started |
| ``POST /api/reload`` | starts a new worker with the current sources |
| ``GET /api/revisions`` | what the Changes tab can compare: the working tree, HEAD, branches, commits |
| ``POST /api/diff?a=HEAD&b=WORKTREE`` | starts a design diff (:mod:`cadder.studio.diffjob`) |
| ``GET /api/diff`` | its state (running, done, error) and step |
| ``GET /api/diff/data`` | its result (:func:`cadder.diff.report.report_data`: parts, assemblies, meshes) |
| ``GET /api/fem/{name}/files/{path}`` | a file of the part's official FEM result (pictures, ``report.md``) |
| ``POST /api/fem/{name}`` | starts its official FEM check, ``cadder fem NAME --viz`` (:mod:`cadder.studio.femjob`) |
| ``GET /api/fem`` | that check's state (running, finished), exit code and output |
"""

import asyncio
import contextlib
import json
import threading
import webbrowser
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from watchfiles import awatch

from cadder.diff import source
from cadder.diff.snapshot import WORKTREE
from cadder.fem.report import current_geometry_hash, mark_geometry
from cadder.layout import parse_bed
from cadder.studio.diffjob import DiffJob
from cadder.studio.femjob import FemJob
from cadder.studio.picture import ViewPicture
from cadder.studio.sources import SOURCE_SUFFIXES, NotFoundError, source_folders, sources_hash
from cadder.studio.worker import Worker, WorkerError

#: The built front end (``make studio``; not committed)
STATIC_DIR = Path(__file__).parent / "static"
#: The files of an FEM result the page may fetch, by suffix, and what they are served as
FEM_FILES = {".png": "image/png", ".md": "text/plain; charset=utf-8", ".json": "application/json"}


@dataclass(eq=False)
class _State:
    """What the app keeps between requests. Mutable, since the requests update it; one per app,
    so it compares by identity."""

    worker: Worker
    folders: list[Path]
    loaded: str  #: hash of the sources the worker loads
    diff: DiffJob | None = None  #: the Changes tab's latest diff
    fem: FemJob | None = None  #: the latest FEM check started from the page
    fem_folder: Path | None = None  #: where the official FEM results are (asked once)
    #: current geometry hashes of parts, by part name and sources hash
    geometry: dict[tuple[str, str], str] = field(default_factory=dict)
    changed: bool = False  #: the sources changed since the worker started


def create_app(
    spec: str,
    root: Path,
    source_dirs: tuple[str, ...] = ("src",),
    *,
    static_dir: Path | None = STATIC_DIR,
    watch: bool = True,
) -> FastAPI:
    """The studio app for the project ``spec`` (at ``root``). ``watch``: notice source changes
    (the page then offers a reload)."""
    folders = source_folders(root, source_dirs)
    state = _State(Worker(spec, root / "build" / "studio" / "meshes"), folders, sources_hash(folders))

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        watcher = asyncio.create_task(_watch(state)) if watch else None
        try:
            yield
        finally:
            if watcher is not None:
                watcher.cancel()
            state.worker.close()
            if state.diff is not None:
                state.diff.stop()
            if state.fem is not None:
                state.fem.stop()

    app = FastAPI(title="cadder studio", lifespan=lifespan)
    app.state.studio = state

    def ask(operation: str, *args: Any) -> Any:
        try:
            return state.worker.call(operation, *args)
        except NotFoundError as error:
            raise HTTPException(404, str(error.args[0])) from None
        except WorkerError as error:
            raise HTTPException(500, str(error)) from None

    @app.get("/api/project")
    def project() -> Any:
        return ask("project")

    @app.get("/api/assembly/{name}")
    def assembly(name: str, values: str = Query("{}", description="parameter values as a JSON object")) -> Any:
        return ask("assembly", name, _values(values))

    @app.get("/api/assembly/{name}/info")
    def assembly_info(name: str, values: str = "{}", path: str = "") -> Any:
        return ask("assembly_info", name, _values(values), path)

    @app.get("/api/assembly/{name}/plates")
    def plates(
        name: str, values: str = "{}", bed: str = "220x220", height: float | None = None, gap: float = 5
    ) -> Any:
        return ask("plates", name, _values(values), _printer(bed, height, gap))

    @app.get("/api/assembly/{name}/plates.zip")
    def plates_zip(
        name: str, values: str = "{}", bed: str = "220x220", height: float | None = None, gap: float = 5
    ) -> Response:
        found = ask("plates_zip", name, _values(values), _printer(bed, height, gap))
        return _download(found.data, found.filename, found.media_type)

    @app.get("/api/assembly/{name}/download/{key}")
    def assembly_download(name: str, key: str, values: str = "{}", path: str = "") -> Response:
        found = ask("assembly_download", name, key, _values(values), path)
        return _download(found.data, found.filename, found.media_type)

    @app.post("/api/assembly/{name}/picture")
    def assembly_picture(name: str, view: ViewPicture, values: str = "{}") -> Response:
        found = ask("assembly_picture", name, _values(values), view)
        return _download(found.data, found.filename, found.media_type)

    @app.get("/api/part/{part_id}")
    def part(part_id: str) -> Any:
        return ask("part", part_id)

    @app.get("/api/part/{part_id}/mesh")
    def mesh(part_id: str) -> Response:
        return Response(ask("mesh", part_id), media_type="application/octet-stream")

    @app.get("/api/part/{part_id}/download/{key}")
    def part_download(part_id: str, key: str) -> Response:
        found = ask("part_download", part_id, key)
        return _download(found.data, found.filename, found.media_type)

    @app.post("/api/part/{part_id}/picture")
    def part_picture(part_id: str, view: ViewPicture) -> Response:
        found = ask("part_picture", part_id, view)
        return _download(found.data, found.filename, found.media_type)

    @app.get("/api/part/{part_id}/fem")
    def fem(part_id: str, geometry: bool = False) -> Any:
        found = ask("fem", part_id)
        if not geometry or (found["verdict"] is None and found["result"] is None):
            return found
        key = found["checked_as"], sources_hash(state.folders)
        try:
            if key not in state.geometry:
                state.geometry[key] = current_geometry_hash(found["checked_as"], spec)
        except RuntimeError as error:
            return found | {"geometry_error": str(error)}
        return mark_geometry(found, state.geometry[key])

    @app.get("/api/fem/{name}/files/{path:path}")
    def fem_file(name: str, path: str) -> Response:
        if state.fem_folder is None:
            state.fem_folder = Path(ask("fem_folder"))
        folder = (state.fem_folder / name).resolve()
        file = (folder / path).resolve()
        if not file.is_relative_to(folder) or file.suffix not in FEM_FILES or not file.is_file():
            raise HTTPException(404, f"no FEM result file {name}/{path}")
        return FileResponse(file, media_type=FEM_FILES[file.suffix], headers={"Cache-Control": "no-cache"})

    @app.post("/api/fem/{name}")
    def start_fem(name: str) -> Any:
        if state.fem is not None and state.fem.state == "running":
            raise HTTPException(409, f"the check of {state.fem.part} is still running")
        state.fem = FemJob(spec, name, root, source_dirs)
        return state.fem.status()

    @app.get("/api/fem")
    def fem_job() -> Any:
        return state.fem.status() if state.fem else {"state": "none"}

    @app.get("/api/revisions")
    def revisions() -> Any:
        try:
            return {"revisions": source.revisions(root)}
        except RuntimeError as error:
            raise HTTPException(400, f"no git history to compare: {error}") from None

    @app.post("/api/diff")
    def start_diff(a: str = "HEAD", b: str = WORKTREE) -> Any:
        if state.diff is not None:
            state.diff.stop()
        state.diff = DiffJob(spec, a, b, root / "build" / "diff")
        return state.diff.status()

    @app.get("/api/diff")
    def diff_status() -> Any:
        return state.diff.status() if state.diff else {"state": "none"}

    @app.get("/api/diff/data")
    def diff_data() -> Response:
        if state.diff is None or state.diff.state != "done":
            raise HTTPException(409, "no finished diff")
        return FileResponse(state.diff.result_file, media_type="application/json")

    @app.get("/api/status")
    def status() -> dict[str, object]:
        return {"generation": state.worker.generation, "changed": state.changed}

    @app.post("/api/reload")
    def reload() -> dict[str, object]:
        state.loaded = sources_hash(state.folders)
        state.worker.restart()
        state.fem_folder = None
        state.changed = False
        return status()

    @app.exception_handler(HTTPException)
    async def _error(request: Any, error: HTTPException) -> JSONResponse:
        return JSONResponse({"detail": error.detail}, status_code=error.status_code)

    if static_dir is not None and (static_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
    return app


def _values(text: str) -> dict[str, Any]:
    """The ``values`` query: parameter values as a JSON object."""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        raise HTTPException(400, "values must be a JSON object") from None
    if not isinstance(parsed, dict):
        raise HTTPException(400, "values must be a JSON object")
    return parsed


def _printer(bed: str, height: float | None, gap: float) -> tuple[tuple[float, float], float | None, float]:
    """The ``bed``, ``height`` and ``gap`` queries, checked."""
    try:
        size = parse_bed(bed)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None
    if min(size) <= 0 or (height is not None and height <= 0):
        raise HTTPException(400, f"bed {bed!r}, height {height}: sizes must be larger than 0")
    if gap < 0:
        raise HTTPException(400, "the gap can't be negative")
    return size, height, gap


def _download(data: bytes, filename: str, media_type: str) -> Response:
    """A file the browser saves as ``filename``."""
    quoted = quote(filename, safe=" ")
    plain = quoted == filename  # a header is Latin-1, and a quote would end the name: others are encoded
    name = f'filename="{filename}"' if plain else f"filename*=UTF-8''{quote(filename, safe='')}"
    return Response(data, media_type=media_type, headers={"Content-Disposition": f"attachment; {name}"})


async def _watch(state: _State) -> None:
    """Flag a source change (the page polls ``/api/status``)."""
    folders = [str(folder) for folder in state.folders if folder.is_dir()]

    def relevant(_: object, path: str) -> bool:
        return path.endswith(SOURCE_SUFFIXES) and "__pycache__" not in path

    # the hash, not the event: an event for a change the worker already loaded (one saved just
    # before a reload, reported after watchfiles' debounce) is no change
    async for _ in awatch(*folders, watch_filter=relevant):
        state.changed = await asyncio.to_thread(sources_hash, state.folders) != state.loaded


def run(spec: str, root: Path, source_dirs: tuple[str, ...], port: int, open_browser: bool) -> None:
    """Serve the studio on 127.0.0.1:``port`` until interrupted."""
    if not (STATIC_DIR / "index.html").is_file():
        raise SystemExit(
            "cadder studio's front end isn't built: run `make studio` in the cadder checkout (needs Node.js)"
        )
    app = create_app(spec, root, source_dirs)
    url = f"http://127.0.0.1:{port}/"
    if open_browser:
        timer = threading.Timer(1.0, webbrowser.open, args=(url,))
        timer.daemon = True
        timer.start()
    print(f"cadder studio for {spec} at {url} (Ctrl-C to stop)")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
