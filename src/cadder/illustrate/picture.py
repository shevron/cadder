"""A rendered picture: its pixels on a transparent background, and its annotations."""

import base64
import math
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from cadder.illustrate import annotate
from cadder.illustrate.annotate import ArrowStyle, FlatArrow, FlatLetter, LetterStyle
from cadder.illustrate.framing import MARGIN, content_box
from cadder.types import Vec3


class Picture:
    """A render as straight-alpha RGBA ``pixels`` (rows from the top), the view it was drawn from,
    and the arrows and letters that lie over it, in its pixels."""

    def __init__(
        self,
        pixels: np.ndarray,
        view: Vec3,
        arrows: Sequence[FlatArrow] = (),
        letters: Sequence[FlatLetter] = (),
        arrow_style: ArrowStyle | None = None,
        letter_style: LetterStyle | None = None,
    ) -> None:
        self.pixels = pixels
        self.view = view
        self.arrows = tuple(arrows)
        self.letters = tuple(letters)
        self.arrow_style = arrow_style or ArrowStyle()
        self.letter_style = letter_style or LetterStyle()

    @property
    def size(self) -> tuple[int, int]:
        """(width, height) in pixels."""
        return self.pixels.shape[1], self.pixels.shape[0]

    def cropped(self, margin: float = MARGIN) -> Picture:
        """The picture cut down to what it shows, annotations included, and a ``margin`` (of the
        content's larger side)."""
        boxes = [
            found
            for found in (
                content_box(self.pixels),
                annotate.extent(self.arrows, self.letters, self.arrow_style, self.letter_style),
            )
            if found is not None
        ]
        if not boxes:
            return self
        left, top = (min(box[i] for box in boxes) for i in (0, 1))
        right, bottom = (max(box[i] for box in boxes) for i in (2, 3))
        pad = int(margin * max(right - left, bottom - top))
        width, height = self.size
        x0, y0 = max(math.floor(left) - pad, 0), max(math.floor(top) - pad, 0)
        x1, y1 = min(math.ceil(right) + pad, width), min(math.ceil(bottom) + pad, height)
        return Picture(
            self.pixels[y0:y1, x0:x1].copy(),
            self.view,
            [arrow.shifted(-x0, -y0) for arrow in self.arrows],
            [letter.shifted(-x0, -y0) for letter in self.letters],
            self.arrow_style,
            self.letter_style,
        )

    def flattened(self) -> np.ndarray:
        """The pixels with the annotations drawn in (needs the ``docs`` extra if there are any)."""
        return annotate.draw(self.pixels, self.arrows, self.letters, self.arrow_style, self.letter_style)

    def save(self, path: Path) -> None:
        """Write the picture, annotations drawn in, as a transparent PNG."""
        path.write_bytes(annotate.png_bytes(self.flattened()))

    def svg(self, href: str | None = None) -> str:
        """The picture as SVG, the annotations as vectors a stylesheet can restyle. ``href`` is
        where the render's PNG is (without annotations); by default it is embedded."""
        if href is None:
            href = "data:image/png;base64," + base64.b64encode(annotate.png_bytes(self.pixels)).decode()
        return annotate.svg(self.size, href, self.arrows, self.letters, self.arrow_style, self.letter_style)
