"""How a picture is framed: cropped to what it shows, and turned to show it large.

A picture is shown as large as fits its place on a page, keeping its aspect, so its scale is set
by its width or its height, whichever is tighter. :func:`best_view` picks, among views a few
degrees round the one that shows the subject best, the one whose outline fits that place best:
only the place's aspect (width / height) matters.
"""

import numpy as np

from cadder.render_vtk import camera_direction
from cadder.types import Vec3

#: Of the larger side of the content: what a cropped picture keeps round it
MARGIN = 0.025
#: Alpha above which a pixel is part of the content
VISIBLE = 4


def content_box(pixels: np.ndarray) -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom) of the RGBA image's visible pixels, ``None`` if there are none."""
    rows, columns = np.nonzero(pixels[:, :, 3] > VISIBLE)
    if not len(rows):
        return None
    return int(columns.min()), int(rows.min()), int(columns.max()) + 1, int(rows.max()) + 1


def fit_scale(points: np.ndarray, view: Vec3, aspect: float) -> float:
    """How large the outline of ``points`` seen from ``view`` can be shown in a place of ``aspect``
    (width / height) one unit high, margins included (orthographic: the camera is far enough)."""
    direction, up = (np.asarray(vector, dtype=float) for vector in camera_direction(view))
    right = np.cross(up, direction)
    right /= np.linalg.norm(right)
    width = np.ptp(points @ right)
    height = np.ptp(points @ np.cross(direction, right))
    return float(min(aspect / (width * (1 + 2 * MARGIN)), 1 / (height * (1 + 2 * MARGIN))))


def best_view(
    points: np.ndarray, base: Vec3, aspect: float, turn: float = 20, tilt: float = 8, step: float = 4
) -> Vec3:
    """The view within ``turn`` degrees round the vertical axis and ``tilt`` degrees of elevation
    of ``base`` in which ``points`` can be shown largest in a place of ``aspect``. The elevation
    of a view from above (and not straight down) doesn't cross the horizon or the zenith."""
    rx0, ry0, rz0 = base
    best, best_score = base, -1.0
    for dz in np.arange(-turn, turn + 1e-9, step):
        for dx in np.arange(-tilt, tilt + 1e-9, step):
            rx = rx0 + dx
            if 5 <= rx0 <= 85 and not 5 <= rx <= 85:
                continue
            view = (float(rx), ry0, float(rz0 + dz))
            score = fit_scale(points, view, aspect) * (1 - 0.002 * (abs(dz) + abs(dx)))  # stay near the base
            if score > best_score:
                best, best_score = view, score
    return best
