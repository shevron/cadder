"""What a picture shows: named, placed pieces, chosen and changed before they are drawn.

Nothing here changes a model: a piece that is moved, painted or placed is a new piece, so no
assembly, bill of materials or cut list is affected by what a picture shows.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING

import numpy as np

from cadder.handles import compose, mate_placement
from cadder.render_vtk import scene
from cadder.testing import shared_volumes

if TYPE_CHECKING:
    from cadder.assembly import AssemblyModel
    from cadder.cad import Solid
    from cadder.part import Part
    from cadder.types import Vec3

#: The color of what is only there for context, and of what stands out from it (such as fasteners)
GHOST = "#d6d6d6"
HIGHLIGHT = "#e0561c"


@dataclass(frozen=True, eq=False)
class Piece:
    """A solid where a picture shows it, under the name it is selected by."""

    path: str  #: the instance's path in the assembly (``slide/sled/screw_0``)
    solid: Solid  #: placed and colored
    part: Part


def pieces(model: AssemblyModel) -> list[Piece]:
    """Every part of ``model`` as a piece, placed and in its instance's color."""
    found = []
    for placed in model.walk():
        solid = placed.part.solid().align(placed.placement)
        if placed.color:
            solid = solid.color(placed.color)
        found.append(Piece(placed.path, solid, placed.part))
    return found


def select(shown: Sequence[Piece], *patterns: str) -> list[Piece]:
    """The pieces that any of ``patterns`` names, in their order in ``shown``.

    A pattern is an instance's path, or the first names of one (a sub-assembly: everything in
    it); each name may be a glob (``lid``, ``box/screw_*``, ``*/screw_[01]``). A pattern that
    names nothing is an error.
    """
    for pattern in patterns:
        if not any(named(piece.path, pattern) for piece in shown):
            raise KeyError(f"nothing is named {pattern!r} (pieces: {', '.join(p.path for p in shown) or 'none'})")
    return [piece for piece in shown if any(named(piece.path, pattern) for pattern in patterns)]


def named(path: str, pattern: str) -> bool:
    """Whether ``pattern`` (:func:`select`) names the instance at ``path``."""
    names, wanted = path.split("/"), pattern.split("/")
    return len(wanted) <= len(names) and all(
        fnmatchcase(name, glob) for name, glob in zip(names, wanted, strict=False)
    )


def paint(shown: Iterable[Piece], color: str | Sequence[float]) -> list[Piece]:
    """The pieces all in one color (:data:`GHOST`, :data:`HIGHLIGHT`, or any ``Solid.color`` takes)."""
    return [replace(piece, solid=piece.solid.color(color)) for piece in shown]


def explode(shown: Sequence[Piece], moves: Mapping[str, Vec3]) -> list[Piece]:
    """The pieces with those that ``moves`` names (:func:`select`'s patterns) pulled out by its
    vectors (mm). A piece that several patterns name moves by all of them."""
    for pattern in moves:
        select(shown, pattern)
    moved = []
    for piece in shown:
        vectors = [vector for pattern, vector in moves.items() if named(piece.path, pattern)]
        if vectors:
            piece = replace(piece, solid=piece.solid.translate(np.sum(vectors, axis=0).tolist()))
        moved.append(piece)
    return moved


def place(
    part: Part,
    handle: str,
    model: AssemblyModel,
    on: str,
    *,
    lift: float = 0.0,
    angle: float = 0.0,
    name: str | None = None,
) -> Piece:
    """``part``, which is in no assembly (a jig, a template, a tool), as a piece placed by
    mating its handle ``handle`` to a handle in ``model``.

    ``on`` is ``instance.handle``, the instance by its path in ``model`` however deep
    (``panel/slat_5.top``); its handle need not be exposed. ``lift`` holds the part that far off
    along the target handle's z (shown on its way on) and ``angle`` turns it about that axis.
    The piece is named ``name``, or after the part.
    """
    path, _, target_name = on.rpartition(".")
    if not path:
        raise ValueError(f"{on!r} is not instance.handle")
    own = part.all_handles().get(handle)
    if own is None:
        known = ", ".join(part.all_handles()) or "none"
        raise KeyError(f"{part.name} has no handle {handle!r} (handles: {known})")
    target = model.instance(path).handle(target_name)
    ok, reason = own.compatible(target)
    if not ok:
        raise ValueError(f"can't place {part.name}.{handle} on {on}: {reason}")
    placement = mate_placement(compose(model.placement(path), target.matrix), own.matrix, offset=lift, angle=angle)
    return Piece(name or part.name, part.solid().align(placement), part)


def overlaps(piece: Piece, others: Sequence[Piece]) -> list[tuple[str, float]]:
    """The paths of ``others`` that ``piece`` runs into, each with the volume shared (mm³): a
    placed jig that no longer fits. A piece that is clear of them can still be in the wrong place."""
    volumes = shared_volumes(piece.solid, [other.solid for other in others])
    return [(other.path, volume) for other, volume in zip(others, volumes, strict=True) if volume > 1e-3]


def bounds(shown: Sequence[Piece]) -> tuple[np.ndarray, np.ndarray]:
    """The lowest and highest corner of the box round the pieces."""
    points, _, _ = scene([piece.solid for piece in shown])
    return points.min(axis=0), points.max(axis=0)
