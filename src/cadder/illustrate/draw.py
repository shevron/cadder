"""Drawing pieces with VTK: cadder's shading, the parts' sharp edges, a transparent background."""

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING

import numpy as np

from cadder.illustrate.annotate import Arrow, ArrowStyle, Letter, LetterStyle, flatten_arrows, flatten_letters
from cadder.illustrate.framing import best_view
from cadder.illustrate.picture import Picture
from cadder.render_vtk import (
    EDGES,
    IMAGE_SIZE,
    Camera,
    Edges,
    draw,
    framing_camera,
    joined,
    scene,
    solid_mesh,
)

if TYPE_CHECKING:
    from cadder.illustrate.scene import Piece
    from cadder.types import Vec3


class _Projection:
    """Finds the pixel of a 3D point in the image of ``size`` that ``camera`` sees."""

    def __init__(self, camera: Camera, size: tuple[int, int]) -> None:
        self.position = np.asarray(camera.position)
        forward = np.asarray(camera.target) - self.position
        self.forward = forward / np.linalg.norm(forward)
        right = np.cross(self.forward, np.asarray(camera.up))
        self.right = right / np.linalg.norm(right)
        self.up = np.cross(self.right, self.forward)
        self.focal = size[1] / 2 / math.tan(math.radians(camera.view_angle) / 2)
        self.size = size

    def pixel(self, point: Vec3) -> tuple[float, float]:
        """The pixel (from the top left) at which ``point`` is seen."""
        offset = np.asarray(point, dtype=float) - self.position
        scale = self.focal / float(offset @ self.forward)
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
    meshes = [solid_mesh(piece.solid) for piece in shown]
    points = joined(meshes).points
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

    camera = framing_camera(view, low, high, size)
    pixels = draw(meshes, camera, size, edges=edges)
    seen_at = _Projection(camera, size).pixel

    letter_look = letter_style or LetterStyle()
    picture = Picture(
        pixels,
        view,
        flatten_arrows(arrows, seen_at, size),
        flatten_letters(letters, seen_at, size, letter_look),
        arrow_style,
        letter_look,
    )
    return picture.cropped() if crop else picture
