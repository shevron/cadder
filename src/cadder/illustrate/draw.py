"""Drawing pieces with VTK: cadder's shading, the parts' sharp edges, a transparent background."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from cadder.illustrate.annotate import Arrow, ArrowStyle, Letter, LetterStyle, flatten_arrows, flatten_letters
from cadder.illustrate.framing import best_view
from cadder.illustrate.picture import Picture
from cadder.render_vtk import (
    EDGES,
    IMAGE_SIZE,
    SUPERSAMPLING,
    Edges,
    add_mesh,
    aim_camera,
    edge_actor,
    edges_over_faces,
    offscreen_window,
    scene,
    shade,
)

if TYPE_CHECKING:
    import vtk

    from cadder.illustrate.scene import Piece
    from cadder.types import Vec3


@dataclass(frozen=True)
class _Camera:
    """A perspective camera, to find the pixel of a 3D point."""

    position: np.ndarray
    right: np.ndarray
    up: np.ndarray
    forward: np.ndarray
    view_angle: float  #: vertical, degrees
    size: tuple[int, int]

    def project(self, point: Vec3) -> tuple[float, float]:
        """The pixel (from the top left) at which ``point`` is seen."""
        offset = np.asarray(point, dtype=float) - self.position
        focal = self.size[1] / 2 / math.tan(math.radians(self.view_angle) / 2)
        scale = focal / float(offset @ self.forward)
        return (
            self.size[0] / 2 + float(offset @ self.right) * scale,
            self.size[1] / 2 - float(offset @ self.up) * scale,
        )


def render(
    shown: Sequence[Piece],
    view: Vec3 = (55, 0, 25),
    *,
    size: tuple[int, int] = IMAGE_SIZE,
    focus: Sequence[Piece] | None = None,
    pad: float | Vec3 = 0.0,
    frame: tuple[Vec3, Vec3] | None = None,
    aspect: float | None = None,
    turn: float = 20,
    tilt: float = 8,
    arrows: Sequence[Arrow] = (),
    letters: Sequence[Letter] = (),
    edges: Edges | None = EDGES,
    arrow_style: ArrowStyle | None = None,
    letter_style: LetterStyle | None = None,
    crop: bool = True,
) -> Picture:
    """Draw ``shown`` from ``view`` (OpenSCAD's camera rotation, see :mod:`cadder.render_vtk`).

    The camera frames the box round ``focus`` (default: everything shown) and ``pad`` mm (a
    number, or per axis) round it, or the box ``frame`` (lowest and highest corner); what reaches
    beyond may still be in the picture. With
    ``aspect``, the width / height of the place the picture will be shown in, the view is turned
    up to ``turn`` degrees and tilted up to ``tilt`` so that what is framed is shown largest
    (:func:`cadder.illustrate.best_view`). ``size`` is the image before it is cropped to its
    content (``crop``).
    """
    if not shown:
        raise ValueError("nothing to render: no pieces")
    solids = [piece.solid for piece in shown]
    points, triangles, colors = scene(solids)
    framed = points if focus is None else scene([piece.solid for piece in focus])[0]
    if frame is None:
        low = framed.min(axis=0) - np.asarray(pad, dtype=float)
        high = framed.max(axis=0) + np.asarray(pad, dtype=float)
    else:
        low, high = (np.asarray(corner, dtype=float) for corner in frame)
    if aspect is not None:
        whole = focus is None and frame is None
        inside = points if whole else points[np.all((points >= low) & (points <= high), axis=1)]
        view = best_view(inside if len(inside) else framed, view, aspect, turn, tilt)

    window, renderer = offscreen_window(size)
    # black and clear: what is drawn then comes out with its color multiplied by its alpha
    renderer.SetBackground(0, 0, 0)
    renderer.SetBackgroundAlpha(0)
    up = aim_camera(renderer, view, low, high)
    camera = _camera(renderer, size)
    add_mesh(renderer, points, triangles, shade(points, triangles, colors, camera.position, np.asarray(up)))
    if edges is not None:
        for solid in solids:
            renderer.AddActor(edge_actor(solid, edges))
    renderer.ResetCameraClippingRange()
    with edges_over_faces():
        window.Render()
        pixels = _shrunk(window)  # grabbing renders again, so it needs the same settings
    window.Finalize()

    letter_look = letter_style or LetterStyle()
    picture = Picture(
        pixels,
        view,
        flatten_arrows(arrows, camera.project, size),
        flatten_letters(letters, camera.project, size, letter_look),
        arrow_style,
        letter_look,
    )
    return picture.cropped() if crop else picture


def _camera(renderer: vtk.vtkRenderer, size: tuple[int, int]) -> _Camera:
    active = renderer.GetActiveCamera()
    position = np.asarray(active.GetPosition())
    forward = np.asarray(active.GetFocalPoint()) - position
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, np.asarray(active.GetViewUp()))
    right /= np.linalg.norm(right)
    return _Camera(position, right, np.cross(right, forward), forward, active.GetViewAngle(), size)


def _shrunk(window: vtk.vtkRenderWindow) -> np.ndarray:
    """The window's image scaled down, as straight-alpha RGBA rows from the top. The pixels are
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
    blocks = large.reshape(height // SUPERSAMPLING, SUPERSAMPLING, width // SUPERSAMPLING, SUPERSAMPLING, 4)
    mean = blocks.mean(axis=(1, 3), dtype=np.float32)
    alpha = mean[..., 3:]
    color = np.divide(mean[..., :3] * 255, alpha, out=np.zeros_like(mean[..., :3]), where=alpha > 0)
    return np.concatenate([np.minimum(color, 255), alpha], axis=2).round().astype(np.uint8)
