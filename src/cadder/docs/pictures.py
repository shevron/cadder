"""The pictures of a booklet: what each one asks for, and drawing them.

A directive only records a :class:`PictureRequest`. :func:`draw_pictures` then draws them all
at once, in a process each, and keeps every result under a hash of the request and the geometry
it shows, so that editing the text draws nothing again.
"""

import hashlib
import json
import multiprocessing
import os
import re
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

import cadder.illustrate
import cadder.pixels
import cadder.render_vtk
from cadder.docs.model import Models, contacts, is_hardware, under, units, way_out
from cadder.illustrate import (
    GHOST,
    HIGHLIGHT,
    Arrow,
    ArrowStyle,
    Letter,
    Piece,
    arrow_to,
    bounds,
    explode,
    named,
    overlaps,
    paint,
    pieces,
    place,
    render,
    select,
)
from cadder.pixels import png_bytes
from cadder.project import Project, load_project
from cadder.render_vtk import scene as meshed
from cadder.types import Vec3

if TYPE_CHECKING:
    from cadder.assembly import AssemblyModel

#: Image pixels per mm of its place on the page (about 200 dpi)
PIXELS_PER_MM = 8
#: What an SVG names its image until the page says where that is
IMAGE = "@IMAGE@"
#: Processes drawing at once
WORKERS = 4


@dataclass(frozen=True)
class PictureRequest:
    """One picture as a directive asks for it."""

    target: str | None  #: an assembly or a part; ``None``: the project's root assembly
    width: float  #: of its place on the page, mm
    height: float
    view: Vec3 = (55, 0, 25)
    show: tuple[str, ...] = ()  #: patterns of the pieces drawn; none: all
    focus: tuple[str, ...] = ()  #: patterns of what the camera frames
    ghost: tuple[str, ...] = ()  #: patterns of the pieces drawn grey
    explode: tuple[tuple[str, Vec3], ...] = ()  #: pattern and how far it is pulled out
    place: str | None = None  #: ``part.handle on instance.handle``
    lift: float = 0.0
    arrow: str = "#ffffff"
    arrow_outline: str = "#373e4a"
    #: a step's patterns: what it adds, and what earlier steps have added (drawn grey). Given,
    #: only those are drawn, and what is new is pulled out the way it goes in
    new: tuple[str, ...] = ()
    before: tuple[str, ...] = ()
    only: tuple[str, ...] = ()  #: of a step's pieces, draw just these
    #: a module's instance path: only it is drawn, exploded; the patterns are relative to it
    base: str = ""
    letters: tuple[tuple[str, str], ...] = ()  #: piece path and its letter
    pad: float = 0.0  #: what the camera frames round the focus, mm
    printed: bool = False  #: a part as it is printed or cut, not where its model has it


@dataclass(frozen=True)
class Scene:
    """What a request comes to in the model: the arguments of :func:`cadder.illustrate.render`,
    and what is wrong with what it asks for."""

    shown: list[Piece]
    focus: list[Piece] | None
    arrows: list[Arrow]
    warnings: list[str]
    letters: list[Letter]


@dataclass(frozen=True)
class Drawn:
    """A drawn picture: its PNG, and the SVG over it if it has annotations."""

    png: Path
    svg: str | None


def expand_braces(pattern: str) -> list[str]:
    """``slat_{3,4}`` as ``slat_3`` and ``slat_4``."""
    found = re.search(r"\{([^{}]*)\}", pattern)
    if not found:
        return [pattern]
    head, tail = pattern[: found.start()], pattern[found.end() :]
    return [done for choice in found[1].split(",") for done in expand_braces(head + choice.strip() + tail)]


def build_scene(project: Project, request: PictureRequest, models: Models) -> Scene:
    """The pieces, focus, arrows and letters of ``request``.

    A name the project or the model doesn't have is a ``KeyError`` or ``ValueError``.
    """
    name = request.target or project.root_assembly
    if name is None:
        raise ValueError("name an assembly or a part: the project has no root_assembly")
    model = None
    if request.printed and name not in project.parts():
        raise ValueError(f"only a part has a print pose, and {name!r} is none")
    if name in project.assemblies():
        model = models.assembly(name)
        shown = pieces(model)
    elif name in project.parts():
        part = project.parts()[name]
        shown = [Piece(name, part.print_solid() if request.printed else part.solid(), part)]
    else:
        raise KeyError(f"no assembly or part is named {name!r}")
    if request.new or request.base:
        if model is None:
            raise ValueError(f"steps and modules are of an assembly, and {name} is a part")
        return _built_up(project, request, model, shown)
    warnings: list[str] = []
    if request.show:
        shown = select(shown, *request.show)
    if request.ghost:
        ghosted = set(select(shown, *request.ghost))
        shown = [paint([piece], GHOST)[0] if piece in ghosted else piece for piece in shown]
    shown = explode(shown, dict(request.explode))
    arrows = [arrow_to(select(shown, pattern), vector) for pattern, vector in request.explode]
    if request.place:
        if model is None:
            raise ValueError(f"a part is placed in an assembly, and {name} is a part")
        placed, lifted_by = _placed(project, request, model, shown, warnings)
        shown = [*shown, placed]
        if request.lift:
            arrows.append(arrow_to([placed], lifted_by))
    focus = select(shown, *request.focus) if request.focus else None
    return Scene(shown, focus, arrows, warnings, [])


def _built_up(project: Project, request: PictureRequest, model: AssemblyModel, every: list[Piece]) -> Scene:
    """A step's or a module's scene: what is new is pulled out the way it goes in (``:explode:``
    says otherwise), and drawn in front of what is already there."""
    base = f"{request.base}/" if request.base else ""
    explicit = [(base + pattern, vector) for pattern, vector in request.explode]
    if request.base:
        shown = select(every, request.base)
        moving = units([p.path for p in shown], [f"{base}*"]) or [request.base]
        already: list[str] = []
    else:
        already = [p.path for p in select(every, *request.before)] if request.before else []
        shown = select(every, *request.before, *request.new)
        moving = units([p.path for p in shown if p.path not in already], request.new)
    if request.only:
        shown = select(shown, *request.only)
    parts = {piece.path: piece.part for piece in every}
    hardware = {unit for unit in moving if is_hardware(part for path, part in parts.items() if under(path, unit))}
    moves = _moves(request, model, shown, moving, hardware, set(already), explicit)

    painted = []
    for piece in shown:
        if piece.path in already:
            piece = paint([piece], GHOST)[0]
        elif not request.base and any(under(piece.path, unit) for unit in hardware):
            piece = paint([piece], HIGHLIGHT)[0]
        painted.append(piece)
    shown = [
        moved
        for piece in painted
        for moved in explode([piece], {unit: by for unit, by in moves.items() if under(piece.path, unit)})
    ]
    arrows = []
    for group, by in _axes(shown, moves, hardware):
        moved = [p for p in shown if any(under(p.path, unit) for unit in group)]
        # thinner for hardware and in a module's drawing, where arrows are short and many
        arrows.append(arrow_to(moved, by, weight=0.6 if request.base or group[0] in hardware else 1.0))

    letters: dict[tuple[str, tuple[float, ...]], list[Piece]] = {}
    lettered = dict(request.letters)
    for piece in shown:
        if piece.path in lettered:
            by = next((by for unit, by in moves.items() if under(piece.path, unit)), (0, 0, 0))
            letters.setdefault((lettered[piece.path], tuple(np.round(by, 1))), []).append(piece)
    marks = [Letter(_middle(group), letter) for (letter, _), group in letters.items()]

    warnings: list[str] = []
    if request.place:
        placed, lifted_by = _placed(project, request, model, shown, warnings)
        shown = [*shown, placed]
        if request.lift:
            arrows.append(arrow_to([placed], lifted_by))
    focus = select(shown, *(base + pattern for pattern in request.focus)) if request.focus else None
    return Scene(shown, focus, arrows, warnings, marks)


def _moves(
    request: PictureRequest,
    model: AssemblyModel,
    shown: list[Piece],
    moving: list[str],
    hardware: set[str],
    already: set[str],
    explicit: list[tuple[str, Vec3]],
) -> dict[str, Vec3]:
    """How far each unit that moves is pulled out: as ``explicit`` says, else along the normal of
    the face it sits on."""
    for pattern, _ in explicit:
        select(shown, pattern)
    found = contacts(model)
    points = meshed([piece.solid for piece in shown])[0]
    reach = float(np.linalg.norm(np.ptp(points, axis=0)))
    there = set(already)
    #: what hardware goes into: what was there, and what else the step adds
    made = {p.path for p in shown if not any(under(p.path, unit) for unit in hardware)}
    moves: dict[str, Vec3] = {}
    for unit in moving:
        own = [p for p in shown if under(p.path, unit)]
        if not own:
            continue
        given = [vector for pattern, vector in explicit if any(named(p.path, pattern) for p in own)]
        if given:
            x, y, z = np.sum(given, axis=0).tolist()
            if (x, y, z) != (0, 0, 0):
                moves[unit] = x, y, z
        else:
            placed = there | made if unit in hardware else there
            direction = way_out(unit, placed, found, hardware if unit in hardware else ())
            if direction is not None:
                along = np.ptp(meshed([p.solid for p in own])[0] @ np.asarray(direction))
                far = max(30.0, 2 * along, 0.06 * reach) if unit in hardware else along + 0.15 * reach
                x, y, z = (np.asarray(direction) * far).round(3).tolist()
                moves[unit] = x, y, z
        if request.base:  # a module is put together in the order its parts are added
            there |= {p.path for p in own}
    return moves


def _axes(shown: list[Piece], moves: dict[str, Vec3], hardware: set[str]) -> list[tuple[list[str], Vec3]]:
    """The arrows to draw: a unit each, but one for the hardware stacked on one axis (a bolt and
    its washer), as long as the farthest pulled one."""
    axes: list[tuple[list[str], Vec3, np.ndarray]] = []
    for unit, by in moves.items():
        middle = np.asarray(_middle([p for p in shown if under(p.path, unit)])) - np.asarray(by)
        unit_way = np.asarray(by) / np.linalg.norm(by)
        for index, (group, other, start) in enumerate(axes):
            way = np.asarray(other) / np.linalg.norm(other)
            apart = middle - start
            if (
                unit in hardware
                and group[0] in hardware
                and unit_way @ way > 0.999
                and np.linalg.norm(apart - way * (apart @ way)) < 1
            ):
                axes[index] = [*group, unit], max(by, other, key=np.linalg.norm), start
                break
        else:
            axes.append(([unit], by, middle))
    return [(group, by) for group, by, _ in axes]


def _middle(group: list[Piece]) -> Vec3:
    low, high = bounds(group)
    x, y, z = ((low + high) / 2).tolist()
    return x, y, z


def _placed(
    project: Project, request: PictureRequest, model: AssemblyModel, shown: list[Piece], warnings: list[str]
) -> tuple[Piece, Vec3]:
    """The piece that ``:place:`` asks for, and how far ``:lift:`` holds it from home."""
    found = re.fullmatch(r"\s*([^.\s]+)\.(\S+)\s+on\s+(\S+)\s*", request.place or "")
    if not found:
        raise ValueError(f":place: {request.place!r} is not 'part.handle on instance.handle'")
    name, handle, on = found.groups()
    if name not in project.parts():
        raise KeyError(f"no part is named {name!r}")
    part = project.parts()[name]
    home = place(part, handle, model, on)
    for path, volume in overlaps(home, shown):
        warnings.append(f"{name} placed on {on} runs into {path} ({volume:.0f} mm³)")
    if not request.lift:
        return home, (0, 0, 0)
    lifted = place(part, handle, model, on, lift=request.lift)
    moved = np.add(*bounds([lifted])) / 2 - np.add(*bounds([home])) / 2
    x, y, z = moved.tolist()
    return lifted, (x, y, z)


@cache
def _renderer_fingerprint() -> str:
    """A hash of the code that draws, so that a changed renderer draws again."""
    sources = sorted(Path(cadder.illustrate.__file__).parent.glob("*.py"))
    digest = hashlib.sha256()
    drawing = [Path(cadder.render_vtk.__file__), Path(cadder.pixels.__file__)]
    for source in [*sources, *drawing, Path(__file__), Path(__file__).with_name("model.py")]:
        digest.update(source.read_bytes())
    return digest.hexdigest()


def picture_key(request: PictureRequest, scene: Scene) -> str:
    """A hash of everything the picture depends on."""
    digest = hashlib.sha256(_renderer_fingerprint().encode())
    arrows = [asdict(arrow) for arrow in scene.arrows] + [asdict(letter) for letter in scene.letters]
    focus = [piece.path for piece in scene.focus or []]
    asked = asdict(request) | {"arrows": arrows, "focus": focus}
    digest.update(json.dumps(asked, sort_keys=True).encode())
    for piece in scene.shown:
        digest.update(piece.path.encode())
        for data in piece.solid.mesh(color=True, triangulate=True):
            digest.update(np.asarray(data).round(6).tobytes())
    return digest.hexdigest()[:20]


def draw(scene: Scene, request: PictureRequest, folder: Path, key: str) -> None:
    """Draw the picture into ``folder`` as ``key.png`` and ``key.json``."""
    size = round(request.width * PIXELS_PER_MM), round(request.height * PIXELS_PER_MM)
    style = ArrowStyle(fill=_rgb(request.arrow), outline=_rgb(request.arrow_outline))
    picture = render(
        scene.shown,
        request.view,
        size=size,
        focus=scene.focus,
        pad=request.pad if scene.focus else 0.0,
        aspect=request.width / request.height,
        arrows=scene.arrows,
        letters=scene.letters,
        arrow_style=style,
    )
    svg = None
    if picture.arrows or picture.letters:
        svg = picture.svg(IMAGE)
    _write(folder / f"{key}.png", png_bytes(picture.pixels))
    _write(folder / f"{key}.json", json.dumps({"svg": svg}).encode())


def draw_pictures(
    project: Project, requests: Sequence[PictureRequest], folder: Path
) -> dict[PictureRequest, tuple[Drawn | None, list[str]]]:
    """Every request's picture (drawn, or already in ``folder``) and what is wrong with it: a
    request that names what isn't there has no picture."""
    folder.mkdir(parents=True, exist_ok=True)
    models = Models(project)
    results: dict[PictureRequest, tuple[Drawn | None, list[str]]] = {}
    keys: dict[PictureRequest, str] = {}
    missing: dict[str, tuple[PictureRequest, Scene]] = {}
    for request in dict.fromkeys(requests):
        try:
            scene = build_scene(project, request, models)
        except (KeyError, ValueError) as error:
            results[request] = None, [str(error.args[0])]
            continue
        key = picture_key(request, scene)
        keys[request] = key
        results[request] = None, scene.warnings
        if not (folder / f"{key}.json").is_file():
            missing[key] = request, scene
    _draw_missing(project, missing, folder)
    for request, key in keys.items():
        svg = json.loads((folder / f"{key}.json").read_text())["svg"]
        results[request] = Drawn(folder / f"{key}.png", svg), results[request][1]
    return results


def _draw_missing(project: Project, missing: dict[str, tuple[PictureRequest, Scene]], folder: Path) -> None:
    if len(missing) < 2:
        for key, (request, scene) in missing.items():
            draw(scene, request, folder, key)
        return
    workers = min(WORKERS, os.cpu_count() or 1, len(missing))
    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        jobs = [
            pool.submit(_draw_in_worker, project.spec, request, folder, key) for key, (request, _) in missing.items()
        ]
        for job in jobs:
            job.result()


#: A worker's built assemblies, by project
_MODELS: dict[str, Models] = {}


def _draw_in_worker(spec: str, request: PictureRequest, folder: Path, key: str) -> None:
    """Draw one picture in its own process: solids don't cross processes, so it builds them."""
    if spec not in _MODELS:
        _MODELS[spec] = Models(load_project(spec))
    draw(build_scene(_MODELS[spec].project, request, _MODELS[spec]), request, folder, key)


def _write(path: Path, data: bytes) -> None:
    """Write the file whole or not at all: a cached picture must not be half written."""
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(data)
    partial.replace(path)


def _rgb(color: str) -> tuple[int, int, int]:
    found = re.fullmatch(r"#([0-9a-fA-F]{6})", color)
    if not found:
        raise ValueError(f"{color!r} is not a #rrggbb color")
    return int(found[1][0:2], 16), int(found[1][2:4], 16), int(found[1][4:6], 16)
