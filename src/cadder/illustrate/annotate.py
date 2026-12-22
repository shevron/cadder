"""The arrows and letters of a drawing: flat annotations laid over the render, not parts of it.

An :class:`Arrow` or a :class:`Letter` is given in 3D. It is projected into the image
(:func:`flatten_arrows`, :func:`flatten_letters`) and drawn flat on top, in a color no part has,
so that no part can hide it: as SVG
(:func:`svg`) or into the pixels (:func:`draw`, which needs Pillow). A browser's stylesheet can
restyle the SVG by the classes ``arrow`` and ``letter``; WeasyPrint takes its attributes only.
Sizes are shares of the image's height as rendered, so they stay when the picture is cropped.
"""

import io
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from cadder.illustrate.scene import Piece, bounds

if TYPE_CHECKING:
    from cadder.types import Vec3

Point = tuple[float, float]
Color = tuple[int, int, int]
#: Supersampling of what :func:`draw` draws
_SCALE = 3


@dataclass(frozen=True)
class Arrow:
    """An arrow from ``tail`` to ``tip`` (mm), ``weight`` times the usual width."""

    tail: Vec3
    tip: Vec3
    weight: float = 1.0


@dataclass(frozen=True)
class Letter:
    """A letter in a circle, at a point (mm)."""

    at: Vec3
    text: str


@dataclass(frozen=True)
class ArrowStyle:
    """How arrows look: white with a thin dark outline, as in a drawing. Sizes are shares of the
    image's height."""

    fill: Color = (255, 255, 255)
    outline: Color = (55, 62, 74)
    outline_width: float = 0.0022
    shaft: float = 0.013
    head_width: float = 0.046
    head_length: float = 0.05


@dataclass(frozen=True)
class LetterStyle:
    """How letters look. Sizes are shares of the image's height; ``font`` is a TrueType file
    (default: the one that comes with Pillow, or in SVG a sans serif)."""

    fill: Color = (255, 255, 255)
    outline: Color = (0, 0, 0)
    text: Color = (0, 0, 0)
    radius: float = 0.026
    font_size: float = 0.032
    outline_width: float = 0.0029
    font: Path | None = None


@dataclass(frozen=True)
class FlatArrow:
    """An arrow in the image: pixels, with the height its sizes are shares of."""

    tail: Point
    tip: Point
    weight: float
    height: float
    kept: float = 1.0  #: the share of the arrow shown: below 1, its tip was outside the image

    def shifted(self, dx: float, dy: float) -> FlatArrow:
        """The arrow moved by (``dx``, ``dy``) pixels."""
        return replace(self, tail=(self.tail[0] + dx, self.tail[1] + dy), tip=(self.tip[0] + dx, self.tip[1] + dy))

    def outline(self, style: ArrowStyle) -> list[Point]:
        """The polygon of the arrow: a shaft and a triangular head."""
        tail, tip = np.asarray(self.tail), np.asarray(self.tip)
        length = float(np.hypot(*(tip - tail)))
        along = (tip - tail) / length
        across = np.array([-along[1], along[0]])
        half = self.height * style.shaft * self.weight / 2
        head_half = self.height * style.head_width * self.weight / 2
        neck = tip - along * min(self.height * style.head_length * self.weight, length * 0.6)
        points = [tail + across * half, neck + across * half, neck + across * head_half, tip]
        points += [neck - across * head_half, neck - across * half, tail - across * half]
        return [(float(x), float(y)) for x, y in points]


@dataclass(frozen=True)
class FlatLetter:
    """A letter in the image: pixels, with the height its sizes are shares of."""

    at: Point
    text: str
    height: float

    def shifted(self, dx: float, dy: float) -> FlatLetter:
        """The letter moved by (``dx``, ``dy``) pixels."""
        return replace(self, at=(self.at[0] + dx, self.at[1] + dy))


def arrow_to(moved: Sequence[Piece], by: Vec3, *, start: float = 0.1, end: float = 0.9, weight: float = 1.0) -> Arrow:
    """The arrow of pieces pulled out by ``by``: from their middle back towards where they go,
    from ``start`` to ``end`` of the way."""
    low, high = bounds(moved)
    middle = (low + high) / 2
    way = np.asarray(by, dtype=float)
    return Arrow(tuple((middle - way * start).tolist()), tuple((middle - way * end).tolist()), weight)


def flatten_arrows(
    arrows: Sequence[Arrow], project: Callable[[Vec3], Point], size: tuple[int, int], margin: float = 0.03
) -> list[FlatArrow]:
    """The arrows in an image of ``size``, ``project`` giving the pixel of a 3D point. An arrow
    whose tail is outside the image is left out (it belongs to something not shown); one whose tip
    is outside is pulled back along its way until the tip is ``margin`` inside."""
    width, height = size
    edge = margin * height
    flat = []
    for arrow in arrows:
        tail = project(arrow.tail)
        if not (0 <= tail[0] <= width and 0 <= tail[1] <= height):
            continue
        start, end = np.asarray(arrow.tail, dtype=float), np.asarray(arrow.tip, dtype=float)
        kept = 1.0
        while True:
            x, y = project(tuple((start + (end - start) * kept).tolist()))
            if (edge <= x <= width - edge and edge <= y <= height - edge) or kept <= 0.3:
                break
            kept -= 0.05
        flat.append(FlatArrow(tail, (x, y), arrow.weight, height, kept))
    return flat


def flatten_letters(
    letters: Sequence[Letter], project: Callable[[Vec3], Point], size: tuple[int, int], style: LetterStyle
) -> list[FlatLetter]:
    """The letters in an image of ``size``, pushed apart where their circles would overlap."""
    height = size[1]
    apart = 2.3 * style.radius * height
    spots = [np.asarray(project(letter.at), dtype=float) for letter in letters]
    for _ in range(200):
        moved = False
        for i in range(len(spots)):
            for j in range(i + 1, len(spots)):
                between = spots[j] - spots[i]
                distance = math.hypot(*between)
                if distance < apart - 1e-6:
                    unit = between / distance if distance > 0.01 else np.array([1.0, 0.0])
                    push = unit * (apart - distance) / 2
                    spots[i], spots[j] = spots[i] - push, spots[j] + push
                    moved = True
        if not moved:
            break
    return [
        FlatLetter((float(x), float(y)), letter.text, height) for letter, (x, y) in zip(letters, spots, strict=True)
    ]


def extent(
    arrows: Sequence[FlatArrow],
    letters: Sequence[FlatLetter],
    arrow_style: ArrowStyle,
    letter_style: LetterStyle,
) -> tuple[float, float, float, float] | None:
    """(left, top, right, bottom) of the annotations as drawn, ``None`` if there are none."""
    points: list[Point] = []
    for arrow in arrows:
        half = arrow_style.outline_width * arrow.height * arrow.weight / 2
        points += [(x + side * half, y + side * half) for x, y in arrow.outline(arrow_style) for side in (-1, 1)]
    for letter in letters:
        reach = letter_style.radius * letter.height
        points += [(letter.at[0] + side * reach, letter.at[1] + side * reach) for side in (-1, 1)]
    if not points:
        return None
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def draw(
    pixels: np.ndarray,
    arrows: Sequence[FlatArrow],
    letters: Sequence[FlatLetter],
    arrow_style: ArrowStyle,
    letter_style: LetterStyle,
) -> np.ndarray:
    """The RGBA ``pixels`` with the annotations drawn over them, anti-aliased. Needs Pillow (the
    ``docs`` extra)."""
    if not arrows and not letters:
        return pixels
    from PIL import Image, ImageDraw, ImageFont  # noqa: PLC0415 - needs an extra (docs or photo)

    image = Image.fromarray(pixels)
    layer = Image.new("RGBA", (image.width * _SCALE, image.height * _SCALE), (0, 0, 0, 0))
    pen = ImageDraw.Draw(layer)
    for arrow in arrows:
        points = [(x * _SCALE, y * _SCALE) for x, y in arrow.outline(arrow_style)]
        width = max(1, round(arrow_style.outline_width * arrow.height * _SCALE * arrow.weight))
        pen.polygon(points, fill=(*arrow_style.fill, 255))
        pen.line([*points, points[0]], fill=(*arrow_style.outline, 255), width=width, joint="curve")
    for letter in letters:
        x, y = letter.at[0] * _SCALE, letter.at[1] * _SCALE
        radius = letter_style.radius * letter.height * _SCALE
        size = letter_style.font_size * letter.height * _SCALE
        font = ImageFont.truetype(str(letter_style.font), size) if letter_style.font else ImageFont.load_default(size)
        pen.ellipse(
            (x - radius, y - radius, x + radius, y + radius),
            fill=(*letter_style.fill, 255),
            outline=(*letter_style.outline, 255),
            width=max(1, round(letter_style.outline_width * letter.height * _SCALE)),
        )
        pen.text((x, y), letter.text, fill=(*letter_style.text, 255), font=font, anchor="mm")
    # Pillow's "RGBa" (premultiplied) keeps the outlines' color where the layer is transparent
    smooth = layer.convert("RGBa").resize(image.size, Image.Resampling.LANCZOS).convert("RGBA")
    return np.asarray(Image.alpha_composite(image, smooth))


def png_bytes(pixels: np.ndarray) -> bytes:
    """The RGBA ``pixels`` as a PNG file's content."""
    import vtk
    from vtk.util.numpy_support import numpy_to_vtk

    data = vtk.vtkImageData()
    data.SetDimensions(pixels.shape[1], pixels.shape[0], 1)
    scalars = numpy_to_vtk(np.ascontiguousarray(pixels[::-1]).reshape(-1, 4), deep=True)
    data.GetPointData().SetScalars(scalars)
    writer = vtk.vtkPNGWriter()
    writer.SetInputData(data)
    writer.SetWriteToMemory(True)
    writer.Write()
    with io.BytesIO() as out:
        out.write(memoryview(writer.GetResult()))
        return out.getvalue()


def svg(
    size: tuple[int, int],
    href: str,
    arrows: Sequence[FlatArrow],
    letters: Sequence[FlatLetter],
    arrow_style: ArrowStyle,
    letter_style: LetterStyle,
) -> str:
    """An SVG of ``size`` showing the image at ``href`` with the annotations as vectors over it."""
    width, height = size
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
        f'<image href="{escape(href)}" width="{width}" height="{height}"/>',
    ]
    for arrow in arrows:
        points = " ".join(f"{x:.1f},{y:.1f}" for x, y in arrow.outline(arrow_style))
        lines.append(
            f'<polygon class="arrow" points="{points}" fill="{_hex(arrow_style.fill)}" '
            f'stroke="{_hex(arrow_style.outline)}" stroke-linejoin="round" '
            f'stroke-width="{arrow_style.outline_width * arrow.height * arrow.weight:.2f}"/>'
        )
    for letter in letters:
        x, y = letter.at
        lines.append(
            f'<g class="letter"><circle cx="{x:.1f}" cy="{y:.1f}" r="{letter_style.radius * letter.height:.1f}" '
            f'fill="{_hex(letter_style.fill)}" stroke="{_hex(letter_style.outline)}" '
            f'stroke-width="{letter_style.outline_width * letter.height:.2f}"/>'
            f'<text x="{x:.1f}" y="{y:.1f}" fill="{_hex(letter_style.text)}" font-family="sans-serif" '
            f'font-size="{letter_style.font_size * letter.height:.1f}" text-anchor="middle" '
            f'dominant-baseline="central">{escape(letter.text)}</text></g>'
        )
    return "\n".join([*lines, "</svg>"])


def _hex(color: Color) -> str:
    return "#{:02x}{:02x}{:02x}".format(*color)
