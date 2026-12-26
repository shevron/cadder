"""PNG renders of solids with VTK.

The solids' meshes (:meth:`cadder.cad.Solid.mesh`, in their face colors) are drawn off screen from
the same camera angles ``cadder.render.INSPECT_VIEWS`` names, in OpenSCAD's convention: ``(rx, 0,
rz)`` is a view tilted ``rx`` degrees from looking straight down (0: from the top, 90: from the
side), with the camera turned ``rz`` degrees counterclockwise about z (0: from the front, i.e. from -y;
90: from +x). The distance is chosen to show the whole scene. VTK is the ``occt`` extra's.

Faces are shaded here (:func:`shade`), not by VTK's lights, so that each stays close to its own
color from every view. Transparent faces (alpha below 1) are blended by depth peeling.
"""

import math
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    import vtk

    from cadder.cad import Solid

#: Image size, background (OpenSCAD's "Tomorrow" color scheme) and field of view (degrees)
IMAGE_SIZE = (1600, 1200)
BACKGROUND = (248 / 255, 248 / 255, 248 / 255)
VIEW_ANGLE = 22.5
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


@dataclass(frozen=True)
class Edges:
    """The lines drawn along the parts' sharp edges."""

    color: tuple[float, float, float] = (0.17, 0.17, 0.19)
    width: float = 2.4  #: pixels of the picture
    angle: float = 30  #: the angle between two faces from which a line is drawn


#: The lines drawn unless told otherwise
EDGES = Edges()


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


def scene(solids: Sequence[Solid]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vertices, triangles and one RGBA color (0 to 1) per triangle of all ``solids`` together."""
    points: list[np.ndarray] = []
    triangles: list[np.ndarray] = []
    colors: list[np.ndarray] = []
    offset = 0
    for solid in solids:
        vertices, faces, palette, indexes = solid.mesh(color=True, triangulate=True)
        if not faces:
            continue
        points.append(np.asarray(vertices, dtype=float).reshape(-1, 3))
        triangles.append(np.asarray(faces, dtype=np.int64).reshape(-1, 3) + offset)
        if palette:
            table = np.asarray(palette, dtype=float)
            colors.append(table[np.asarray(indexes, dtype=np.int64)])
        else:
            colors.append(np.tile(UNCOLORED, (len(faces), 1)))
        offset += len(vertices)
    if not points:
        raise ValueError("nothing to render: no geometry")
    return np.vstack(points), np.vstack(triangles), np.vstack(colors)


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


def aim_camera(
    renderer: vtk.vtkRenderer, rotation: tuple[float, float, float], low: np.ndarray, high: np.ndarray
) -> tuple[float, float, float]:
    """Point the renderer's camera from ``rotation`` at the box from ``low`` to ``high``, at the
    distance that shows all of it. Returns the up vector."""
    direction, up = camera_direction(rotation)
    center = (low + high) / 2
    camera = renderer.GetActiveCamera()
    camera.SetViewAngle(VIEW_ANGLE)
    camera.SetFocalPoint(*center)
    camera.SetPosition(*(center + np.asarray(direction)))
    camera.SetViewUp(*up)
    renderer.ResetCamera([bound for axis in zip(low, high, strict=True) for bound in axis])
    return up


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


def edge_actor(solid: Solid, edges: Edges) -> vtk.vtkActor:
    """A line actor for the sharp edges of the solid."""
    import vtk
    from vtk.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray

    points, triangles, _ = scene([solid])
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


def render_png(
    solids: Sequence[Solid],
    path: Path,
    rotation: tuple[float, float, float] = (55, 0, 25),
    size: tuple[int, int] = IMAGE_SIZE,
    edges: Edges | None = None,
) -> None:
    """Draw ``solids`` (a part, or an assembly's placed parts) seen from ``rotation`` into the PNG
    ``path``, with lines along their sharp edges if ``edges`` says how."""
    import vtk

    points, triangles, colors = scene(solids)
    window, renderer = offscreen_window(size)
    renderer.SetBackground(*BACKGROUND)
    up = aim_camera(renderer, rotation, points.min(axis=0), points.max(axis=0))
    camera = renderer.GetActiveCamera()

    lit = shade(points, triangles, colors, np.asarray(camera.GetPosition()), np.asarray(up))
    add_mesh(renderer, points, triangles, lit)
    if edges is not None:
        for solid in solids:
            renderer.AddActor(edge_actor(solid, edges))
    renderer.ResetCameraClippingRange()
    grab = vtk.vtkWindowToImageFilter()
    with edges_over_faces() if edges is not None else nullcontext():
        window.Render()
        grab.SetInput(window)
        grab.Update()  # renders again, so it needs the same settings
    shrink = vtk.vtkImageShrink3D()
    shrink.SetInputConnection(grab.GetOutputPort())
    shrink.SetShrinkFactors(SUPERSAMPLING, SUPERSAMPLING, 1)
    shrink.AveragingOn()
    writer = vtk.vtkPNGWriter()
    writer.SetFileName(str(path))
    writer.SetInputConnection(shrink.GetOutputPort())
    writer.Write()
    window.Finalize()
