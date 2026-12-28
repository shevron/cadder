"""The studio's PNG of what its 3D view shows: the page says how it looks, and
:mod:`cadder.render_vtk` draws it from the cached meshes, as ``cadder render`` does."""

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from cadder.cad._occt import parse_color
from cadder.render_vtk import EDGES, Camera, Edges, ImageOptions, Mesh, Section, render_image
from cadder.studio.scene import decode_mesh
from cadder.types import Axis

if TYPE_CHECKING:
    from cadder.types import Matrix, Vec3

#: How opaque the faded parts are, and the lines along edges (as the page's viewer.ts has them)
GHOST_OPACITY = 0.12
EDGE_OPACITY = 0.45


@dataclass(frozen=True)
class SectionCut:
    """The section shown: what is below ``position`` on ``axis`` is kept."""

    axis: Axis
    position: float

    def plane(self) -> Section:
        """The plane that cuts."""
        x, y, z = (float(self.axis == axis) for axis in "xyz")
        return Section((x * self.position, y * self.position, z * self.position), (-x, -y, -z))


@dataclass(frozen=True, kw_only=True)
class ViewPicture:
    """What the page's 3D view shows, and the image to make of it. Colors are ``#rrggbb``."""

    camera: Camera
    size: tuple[int, int]  #: of the view, CSS pixels
    background: str
    kinds: dict[str, str]  #: by the kind of part, the color of parts and faces nobody colored
    edges: str | None = None  #: the color of the lines along edges, if they are shown
    section: SectionCut | None = None
    hidden: list[str] = field(default_factory=list)  #: paths of the parts that aren't drawn
    ghosts: list[str] = field(default_factory=list)  #: paths of the parts that are faded
    options: ImageOptions = field(default_factory=ImageOptions)

    def __post_init__(self) -> None:
        if min(self.size) < 1:
            raise ValueError("the view has no size")
        if not (self.options.scale > 0 and math.isfinite(self.options.scale)):
            raise ValueError("the scale must be above 0")
        for color in (self.background, *self.kinds.values(), *([self.edges] if self.edges else [])):
            if not (color.startswith("#") and len(color) == 7 and set(color[1:].lower()) <= set("0123456789abcdef")):
                raise ValueError(f"{color!r} is not a #rrggbb color")


@dataclass(frozen=True)
class ShownPart:
    """A part where the view shows it."""

    path: str
    mesh: bytes  #: :func:`cadder.studio.scene.mesh_bytes`
    kind: str
    placement: Matrix
    color: str | None = None  #: its instance's


def view_png(parts: Iterable[ShownPart], view: ViewPicture) -> bytes:
    """The PNG of ``view``, ``parts`` being all of the scene's. A ``ValueError`` if it shows none."""
    hidden, ghosts = set(view.hidden), set(view.ghosts)
    meshes = [_placed(part, view.kinds, part.path in ghosts) for part in parts if part.path not in hidden]
    if not any(len(mesh.triangles) for mesh in meshes):
        raise ValueError("the view shows no part")
    return render_image(
        meshes,
        view.camera,
        view.size,
        background=_rgb(view.background),
        edges=Edges(_rgb(view.edges), EDGES.width, EDGES.angle, EDGE_OPACITY) if view.edges else None,
        section=view.section.plane() if view.section else None,
        options=view.options,
    )


def _placed(part: ShownPart, kinds: dict[str, str], ghost: bool) -> Mesh:
    """The part's mesh where it is, colored as the page does: all of it in its instance's color,
    else each face in its own, and faces without one in the color of the part's kind."""
    points, triangles, palette, face_colors = decode_mesh(part.mesh)
    colors = palette[face_colors]
    unpainted = np.full(len(colors), True) if part.color else colors[:, 0] < 0
    colors[unpainted, :3] = _rgb(part.color or kinds.get(part.kind, "#a8acb2"))
    colors[:, 3] = GHOST_OPACITY if ghost else 1
    matrix = np.asarray(part.placement, dtype=float)
    return Mesh(points @ matrix[:3, :3].T + matrix[:3, 3], triangles.astype(np.int64), colors)


def _rgb(color: str) -> Vec3:
    red, green, blue, _ = parse_color(color)
    return red, green, blue
