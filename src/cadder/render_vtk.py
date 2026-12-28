"""PNG renders of solids with VTK.

The solids' meshes (:meth:`cadder.cad.Solid.mesh`, in their face colors) are drawn off screen from
the same camera angles ``cadder.render.INSPECT_VIEWS`` names, in OpenSCAD's convention: ``(rx, 0,
rz)`` is a view tilted ``rx`` degrees from looking straight down (0: from the top, 90: from the
side), with the camera turned ``rz`` degrees counterclockwise about z (0: from the front, i.e. from -y;
90: from +x). The distance is chosen to show the whole scene. VTK is the ``occt`` extra's.

:func:`draw` is the one place that draws: ``cadder render``, the pictures of
:mod:`cadder.illustrate` and the studio's PNG of its view differ only in the camera and the look they
give it. :func:`render_image` makes a PNG of what it draws.

Faces are shaded here (:func:`shade`), not by VTK's lights, so that each stays close to its own
color from every view. Transparent faces (alpha below 1) are blended by depth peeling.
"""

import math
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from cadder.pixels import cropped, on_background, png_bytes
from cadder.types import Vec3

if TYPE_CHECKING:
    import vtk

    from cadder.cad import Solid

#: Image size, background (OpenSCAD's "Tomorrow" color scheme) and field of view (degrees)
IMAGE_SIZE = (1600, 1200)
BACKGROUND = (248 / 255, 248 / 255, 248 / 255)
VIEW_ANGLE = 30.0
#: What OpenSCAD paints faces nobody colored
UNCOLORED = (0.9764705896377563, 0.843137264251709, 0.1725490242242813, 1.0)
#: The share of its color every face shows, what the light adds to it (up to the whole color), and
#: where the light comes from, relative to the camera: (right, up, towards the viewer)
AMBIENT = 0.66
DIFFUSE = 0.38
LIGHT = (-0.3, 0.6, 0.75)
#: Renders are drawn this many times larger and scaled down, to smooth the edges (depth peeling
#: does not work with the render window's own multisampling)
SUPERSAMPLING = 2
#: The largest image drawn (pixels, before it is cropped): larger ones need gigabytes of graphics memory
MAX_PIXELS = 32_000_000
#: Rows of an image that are scaled down at once
_STRIP = 128


@dataclass(frozen=True)
class Edges:
    """The lines drawn along the parts' sharp edges."""

    color: tuple[float, float, float] = (0.17, 0.17, 0.19)
    width: float = 2.4  #: pixels of the picture
    angle: float = 30  #: the angle between two faces from which a line is drawn
    opacity: float = 1


#: The lines drawn unless told otherwise
EDGES = Edges()


@dataclass(frozen=True)
class Camera:
    """A perspective camera."""

    position: Vec3
    target: Vec3
    up: Vec3
    view_angle: float = VIEW_ANGLE  #: from the bottom of the image to its top, degrees
    #: where in the image the target is, from its middle to its edges: (-1 left to 1 right, -1 bottom to 1 top)
    target_at: tuple[float, float] = (0.0, 0.0)


@dataclass(frozen=True)
class Section:
    """A plane that cuts the scene open: what is on the side its normal points to is drawn."""

    origin: Vec3
    normal: Vec3


@dataclass(frozen=True)
class ImageOptions:
    """What the image of a render is like."""

    transparent: bool = False  #: no background
    crop: bool = False  #: cut down to what it shows, and a margin
    scale: float = 1  #: how many times larger than its usual size, up to :data:`MAX_PIXELS`


@dataclass(frozen=True, eq=False)
class Mesh:
    """Triangles to draw: vertices, vertex numbers per triangle, and one RGBA color (0 to 1) per triangle."""

    points: np.ndarray
    triangles: np.ndarray
    colors: np.ndarray


def camera_direction(
    rotation: tuple[float, float, float],
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Where the camera is (a unit vector from the scene's center) and its up vector, for an
    OpenSCAD camera rotation ``(rx, ry, rz)`` in degrees (``ry`` is not used by any view)."""
    rx, _, rz = (math.radians(a) for a in rotation)
    elevation = math.pi / 2 - rx
    azimuth = -math.pi / 2 + rz
    position = (
        math.cos(elevation) * math.cos(azimuth),
        math.cos(elevation) * math.sin(azimuth),
        math.sin(elevation),
    )
    up = (0.0, 0.0, 1.0) if rx > 1e-9 else (-math.sin(rz), math.cos(rz), 0.0)
    return position, up


def solid_mesh(solid: Solid) -> Mesh:
    """The solid's mesh in its face colors (:data:`UNCOLORED` where it has none)."""
    vertices, faces, palette, indexes = solid.mesh(color=True, triangulate=True)
    if palette:
        colors = np.asarray(palette, dtype=float)[np.asarray(indexes, dtype=np.int64)]
    else:
        colors = np.tile(UNCOLORED, (len(faces), 1))
    return Mesh(
        np.asarray(vertices, dtype=float).reshape(-1, 3), np.asarray(faces, dtype=np.int64).reshape(-1, 3), colors
    )


def joined(meshes: Sequence[Mesh]) -> Mesh:
    """All ``meshes`` as one."""
    meshes = [mesh for mesh in meshes if len(mesh.triangles)]
    if not meshes:
        raise ValueError("nothing to render: no geometry")
    offsets = np.cumsum([0, *(len(mesh.points) for mesh in meshes[:-1])])
    return Mesh(
        np.vstack([mesh.points for mesh in meshes]),
        np.vstack([mesh.triangles + offset for mesh, offset in zip(meshes, offsets, strict=True)]),
        np.vstack([mesh.colors for mesh in meshes]),
    )


def scene(solids: Sequence[Solid]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vertices, triangles and one RGBA color (0 to 1) per triangle of all ``solids`` together."""
    whole = joined([solid_mesh(solid) for solid in solids])
    return whole.points, whole.triangles, whole.colors


def shade(
    points: np.ndarray,
    triangles: np.ndarray,
    colors: np.ndarray,
    camera: np.ndarray,
    up: np.ndarray,
) -> np.ndarray:
    """The RGBA ``colors`` of the triangles as lit, seen from the position ``camera`` with ``up``
    upwards. A face seen from behind (through a transparent one) is lit like one seen from the front."""
    corners = points[triangles]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    away = np.einsum("ij,ij->i", normals, camera - corners.mean(axis=1)) < 0
    normals[away] *= -1

    towards = camera - (points.min(axis=0) + points.max(axis=0)) / 2
    towards /= np.linalg.norm(towards)
    right = np.cross(up, towards)
    right /= np.linalg.norm(right)
    light = np.asarray(LIGHT) @ np.vstack([right, np.cross(towards, right), towards])
    light /= np.linalg.norm(light)

    shaded = colors.copy()
    shaded[:, :3] *= np.minimum(1.0, AMBIENT + DIFFUSE * np.maximum(0.0, normals @ light))[:, None]
    return shaded


def _actor(points: np.ndarray, triangles: np.ndarray, colors: np.ndarray) -> vtk.vtkActor:
    """An unlit VTK actor drawing the triangles in exactly their RGBA colors."""
    import vtk
    from vtk.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray

    poly = vtk.vtkPolyData()
    vtk_points = vtk.vtkPoints()
    vtk_points.SetData(numpy_to_vtk(np.ascontiguousarray(points), deep=True))
    poly.SetPoints(vtk_points)
    offsets = np.arange(0, 3 * len(triangles) + 1, 3, dtype=np.int64)
    cell_array = vtk.vtkCellArray()
    cell_array.SetData(
        numpy_to_vtkIdTypeArray(offsets, deep=True), numpy_to_vtkIdTypeArray(triangles.ravel(), deep=True)
    )
    poly.SetPolys(cell_array)
    rgba = numpy_to_vtk(np.ascontiguousarray((colors * 255).round().astype(np.uint8)), deep=True)
    rgba.SetName("color")
    poly.GetCellData().SetScalars(rgba)

    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(poly)
    mapper.SetScalarModeToUseCellData()
    mapper.ScalarVisibilityOn()
    mapper.SetColorModeToDirectScalars()
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetLighting(False)
    return actor


def offscreen_window(size: tuple[int, int]) -> tuple[vtk.vtkRenderWindow, vtk.vtkRenderer]:
    """An off-screen window and its renderer for an image of ``size``: :data:`SUPERSAMPLING` times
    as large, with an alpha channel, and set up to blend transparent faces (depth peeling)."""
    import vtk

    renderer = vtk.vtkRenderer()
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetMultiSamples(0)
    window.SetAlphaBitPlanes(1)
    window.AddRenderer(renderer)
    window.SetSize(size[0] * SUPERSAMPLING, size[1] * SUPERSAMPLING)
    renderer.SetUseDepthPeeling(1)
    renderer.SetMaximumNumberOfPeels(100)
    renderer.SetOcclusionRatio(0.0)
    return window, renderer


def framing_camera(
    rotation: tuple[float, float, float], low: np.ndarray, high: np.ndarray, size: tuple[int, int]
) -> Camera:
    """The camera that looks from ``rotation`` at the box from ``low`` to ``high``, at the distance
    that shows all of it in an image of ``size``."""
    direction, up = camera_direction(rotation)
    center = (low + high) / 2
    half_angle = math.atan(math.tan(math.radians(VIEW_ANGLE) / 2) * min(1.0, size[0] / size[1]))
    radius = float(np.linalg.norm(high - low)) / 2 or 0.5
    x, y, z = (center + np.asarray(direction) * radius / math.sin(half_angle)).tolist()
    cx, cy, cz = center.tolist()
    return Camera((x, y, z), (cx, cy, cz), up)


def _aim(renderer: vtk.vtkRenderer, camera: Camera) -> None:
    active = renderer.GetActiveCamera()
    active.SetViewAngle(camera.view_angle)
    active.SetFocalPoint(*camera.target)
    active.SetPosition(*camera.position)
    active.SetViewUp(*camera.up)
    active.SetWindowCenter(-camera.target_at[0], -camera.target_at[1])


def add_mesh(
    renderer: vtk.vtkRenderer, points: np.ndarray, triangles: np.ndarray, colors: np.ndarray
) -> list[vtk.vtkActor]:
    """Draw the triangles in their (lit) colors: an actor for the opaque ones and one for the
    transparent ones."""
    opaque = colors[:, 3] >= 1
    actors = [_actor(points, triangles[chosen], colors[chosen]) for chosen in (opaque, ~opaque) if chosen.any()]
    for actor in actors:
        renderer.AddActor(actor)
    return actors


def edge_actor(mesh: Mesh, edges: Edges) -> vtk.vtkActor:
    """A line actor for the sharp edges of one solid's mesh."""
    import vtk
    from vtk.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray

    points, triangles = mesh.points, mesh.triangles
    poly = vtk.vtkPolyData()
    vtk_points = vtk.vtkPoints()
    vtk_points.SetData(numpy_to_vtk(np.ascontiguousarray(points), deep=True))
    poly.SetPoints(vtk_points)
    cells = vtk.vtkCellArray()
    offsets = np.arange(0, 3 * len(triangles) + 1, 3, dtype=np.int64)
    cells.SetData(numpy_to_vtkIdTypeArray(offsets, deep=True), numpy_to_vtkIdTypeArray(triangles.ravel(), deep=True))
    poly.SetPolys(cells)
    merge = vtk.vtkCleanPolyData()
    merge.SetInputData(poly)
    merge.SetTolerance(1e-6)
    found = vtk.vtkFeatureEdges()
    found.SetInputConnection(merge.GetOutputPort())
    found.BoundaryEdgesOff()
    found.NonManifoldEdgesOff()
    found.ManifoldEdgesOff()
    found.FeatureEdgesOn()
    found.SetFeatureAngle(edges.angle)
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputConnection(found.GetOutputPort())
    mapper.ScalarVisibilityOff()
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    prop = actor.GetProperty()
    prop.SetColor(*edges.color)
    prop.SetLineWidth(edges.width * SUPERSAMPLING / 2)
    prop.SetOpacity(edges.opacity)
    prop.SetLighting(False)
    return actor


@contextmanager
def edges_over_faces() -> Iterator[None]:
    """Render with faces pushed back and lines pulled forward, so that an edge isn't half hidden
    in its own faces. VTK has these settings for the whole process: they are put back after."""
    import vtk

    mode = vtk.vtkMapper.GetResolveCoincidentTopology()
    polygon = vtk.reference(0.0), vtk.reference(0.0)
    line = vtk.reference(0.0), vtk.reference(0.0)
    vtk.vtkMapper.GetResolveCoincidentTopologyPolygonOffsetParameters(*polygon)
    vtk.vtkMapper.GetResolveCoincidentTopologyLineOffsetParameters(*line)
    vtk.vtkMapper.SetResolveCoincidentTopologyToPolygonOffset()
    vtk.vtkMapper.SetResolveCoincidentTopologyPolygonOffsetParameters(1, 1)
    vtk.vtkMapper.SetResolveCoincidentTopologyLineOffsetParameters(-1, -1)
    try:
        yield
    finally:
        vtk.vtkMapper.SetResolveCoincidentTopology(mode)
        vtk.vtkMapper.SetResolveCoincidentTopologyPolygonOffsetParameters(*(float(v) for v in polygon))
        vtk.vtkMapper.SetResolveCoincidentTopologyLineOffsetParameters(*(float(v) for v in line))


def draw(
    meshes: Sequence[Mesh],
    camera: Camera,
    size: tuple[int, int] = IMAGE_SIZE,
    *,
    edges: Edges | None = None,
    section: Section | None = None,
) -> np.ndarray:
    """``meshes`` (one per solid) seen from ``camera``, on a transparent background: straight-alpha
    RGBA rows from the top. ``edges``: with lines along the solids' sharp edges."""
    import vtk

    whole = joined(meshes)
    window, renderer = offscreen_window(size)
    # black and clear: what is drawn then comes out with its color multiplied by its alpha
    renderer.SetBackground(0, 0, 0)
    renderer.SetBackgroundAlpha(0)
    _aim(renderer, camera)
    lit = shade(whole.points, whole.triangles, whole.colors, np.asarray(camera.position), np.asarray(camera.up))
    actors = add_mesh(renderer, whole.points, whole.triangles, lit)
    if edges is not None:
        lines = [edge_actor(mesh, edges) for mesh in meshes if len(mesh.triangles)]
        for actor in lines:
            renderer.AddActor(actor)
        actors += lines
    if section is not None:
        plane = vtk.vtkPlane()
        plane.SetOrigin(*section.origin)
        plane.SetNormal(*section.normal)
        for actor in actors:
            actor.GetMapper().AddClippingPlane(plane)
    renderer.ResetCameraClippingRange()
    with edges_over_faces() if edges is not None else nullcontext():
        pixels = _shrunk(window)
    window.Finalize()
    return pixels


def _shrunk(window: vtk.vtkRenderWindow) -> np.ndarray:
    """Render the window: its image scaled down, as straight-alpha RGBA rows from the top. The pixels are
    averaged with their color multiplied by alpha, so that the background's color bleeds into no
    outline."""
    import vtk
    from vtk.util.numpy_support import vtk_to_numpy

    grab = vtk.vtkWindowToImageFilter()
    grab.SetInput(window)
    grab.SetInputBufferTypeToRGBA()
    grab.ReadFrontBufferOff()
    grab.Update()
    image = grab.GetOutput()
    width, height, _ = image.GetDimensions()
    large = vtk_to_numpy(image.GetPointData().GetScalars()).reshape(height, width, 4)[::-1]
    small = np.empty((height // SUPERSAMPLING, width // SUPERSAMPLING, 4), dtype=np.uint8)
    for top in range(0, len(small), _STRIP):  # in strips: the sums of a large image would take gigabytes
        rows = large[top * SUPERSAMPLING : (top + _STRIP) * SUPERSAMPLING]
        total = np.zeros((len(rows) // SUPERSAMPLING, small.shape[1], 4), dtype=np.float32)
        for y, x in np.ndindex(SUPERSAMPLING, SUPERSAMPLING):
            total += rows[y::SUPERSAMPLING, x::SUPERSAMPLING]
        alpha = total[..., 3:]
        color = np.divide(total[..., :3] * 255, alpha, out=np.zeros_like(total[..., :3]), where=alpha > 0)
        small[top : top + _STRIP, :, :3] = np.minimum(color, 255).round()
        small[top : top + _STRIP, :, 3:] = (alpha / SUPERSAMPLING**2).round()
    return small


def render_image(
    meshes: Sequence[Mesh],
    camera: Camera,
    size: tuple[int, int] = IMAGE_SIZE,
    *,
    background: tuple[float, float, float] = BACKGROUND,
    edges: Edges | None = None,
    section: Section | None = None,
    options: ImageOptions | None = None,
) -> bytes:
    """A PNG of ``meshes`` seen from ``camera``. ``size`` is the image at a scale of 1, before it is
    cropped; the edges' lines grow with the scale."""
    options = options or ImageOptions()
    scale = min(options.scale, math.sqrt(MAX_PIXELS / (size[0] * size[1])))
    drawn = max(1, round(size[0] * scale)), max(1, round(size[1] * scale))
    lines = edges and replace(edges, width=edges.width * scale)
    pixels = draw(meshes, camera, drawn, edges=lines, section=section)
    if options.crop:
        pixels = cropped(pixels)
    return png_bytes(pixels if options.transparent else on_background(pixels, background))


def render_png(
    solids: Sequence[Solid],
    path: Path,
    rotation: tuple[float, float, float] = (55, 0, 25),
    size: tuple[int, int] = IMAGE_SIZE,
    edges: Edges | None = None,
    options: ImageOptions | None = None,
) -> None:
    """Draw ``solids`` (a part, or an assembly's placed parts) seen from ``rotation`` into the PNG
    ``path``, with lines along their sharp edges if ``edges`` says how."""
    meshes = [solid_mesh(solid) for solid in solids]
    points = joined(meshes).points
    camera = framing_camera(rotation, points.min(axis=0), points.max(axis=0), size)
    path.write_bytes(render_image(meshes, camera, size, edges=edges, options=options))
