"""Pictures for instructions: placed parts drawn with edges and shading on a transparent
background, framed and turned to show them large, with arrows and letters laid over them.

Take the pieces of an assembly (:func:`pieces`), choose and change them (:func:`select`,
:func:`paint`, :func:`explode`, :func:`place`) and draw them (:func:`render`)::

    whole = pieces(ASSEMBLY.model())
    lid = explode(select(whole, "lid"), {"lid": (0, 0, 80)})
    picture = render(paint(select(whole, "box"), GHOST) + lid, (60, 0, 30), arrows=[arrow_to(lid, (0, 0, 80))])
    picture.save(path)  # a PNG with the arrows drawn in; picture.svg() keeps them as vectors

Needs the ``docs`` extra to draw arrows and letters into a PNG.
"""

from cadder.illustrate.annotate import Arrow, ArrowStyle, Letter, LetterStyle, arrow_to
from cadder.illustrate.draw import render
from cadder.illustrate.framing import best_view, fit_scale
from cadder.illustrate.picture import Picture
from cadder.illustrate.scene import (
    GHOST,
    HIGHLIGHT,
    Piece,
    bounds,
    explode,
    named,
    overlaps,
    paint,
    pieces,
    place,
    select,
)
from cadder.render_vtk import Edges

__all__ = [
    "GHOST",
    "HIGHLIGHT",
    "Arrow",
    "ArrowStyle",
    "Edges",
    "Letter",
    "LetterStyle",
    "Picture",
    "Piece",
    "arrow_to",
    "best_view",
    "bounds",
    "explode",
    "fit_scale",
    "named",
    "overlaps",
    "paint",
    "pieces",
    "place",
    "render",
    "select",
]
