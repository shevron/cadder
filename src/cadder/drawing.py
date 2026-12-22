"""2D drawings for the workshop: SVG sheets (drilling templates, cutting layouts, dimension
drawings), their PDF export and Markdown tables.

:class:`SvgDrawing` draws in model millimetres with y pointing **up** (the model's frame seen
from above) and writes an SVG whose user unit is 1 mm and whose printed size is the sheet's
size in mm, so it prints at 1:1 (or at the drawing's ``scale``). Styles are SVG presentation attributes; :func:`stroke`
builds the common ones.
"""

import itertools
from collections.abc import Iterable, Sequence
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

#: Font of all text
FONT = "Helvetica, Arial, sans-serif"
#: Text color
INK = "#222"


def spread(positions: Sequence[float], gap: float) -> list[float]:
    """Positions moved apart to at least ``gap`` from each other, each cluster centered on the
    positions it came from. ``positions`` must be ascending; used to keep labels legible."""
    clusters: list[list[float]] = []
    for position in positions:
        cluster = [position]
        while clusters:
            previous = clusters[-1]
            previous_end = sum(previous) / len(previous) + gap * (len(previous) - 1) / 2
            start = sum(cluster) / len(cluster) - gap * (len(cluster) - 1) / 2
            if start - previous_end >= gap - 1e-9:
                break
            cluster = clusters.pop() + cluster
        clusters.append(cluster)
    return [
        sum(cluster) / len(cluster) + gap * (i - (len(cluster) - 1) / 2)
        for cluster in clusters
        for i in range(len(cluster))
    ]


def stroke(color: str = "#000", width: float = 0.4, dash: str | None = None, fill: str = "none") -> str:
    """SVG attributes of an outline: ``fill``, ``stroke``, ``stroke-width`` and an optional
    ``stroke-dasharray``."""
    style = f'fill="{fill}" stroke="{color}" stroke-width="{width:g}"'
    return style + (f' stroke-dasharray="{dash}"' if dash else "")


class SvgDrawing:
    """An SVG sheet of ``width`` × ``height`` mm.

    Coordinates are model mm with y up. A model point lands on the sheet at
    ``origin + scale × point``, measured from the sheet's bottom-left corner. Positions, rectangle
    sizes and radii follow ``scale``; text sizes, line widths, crosshair arms and dimension
    spacings are always in sheet mm.
    """

    def __init__(self, width: float, height: float, origin: tuple[float, float] = (0, 0), scale: float = 1) -> None:
        self.width = width
        self.height = height
        self.origin = origin
        self.scale = scale
        self.elements: list[str] = []

    def x(self, x: float) -> float:
        """SVG x of model x."""
        return self.origin[0] + self.scale * x

    def y(self, y: float) -> float:
        """SVG y (down from the top edge) of model y."""
        return self.height - self.origin[1] - self.scale * y

    def raw(self, element: str) -> None:
        """Add an SVG element as is (in SVG coordinates)."""
        self.elements.append(element)

    def rect(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        style: str,
        label: str = "",
        label_size: float = 7,
    ) -> None:
        """A rectangle between two corners, with an optional label centered in it."""
        self.raw(
            f'<rect x="{self.x(x0):g}" y="{self.y(y1):g}" width="{self.scale * (x1 - x0):g}" '
            f'height="{self.scale * (y1 - y0):g}" {style}/>'
        )
        if label:
            self.text((x0 + x1) / 2, (y0 + y1) / 2, label, anchor="middle", size=label_size)

    def text(self, x: float, y: float, text: str, anchor: str = "start", size: float = 6, angle: float = 0) -> None:
        """Text with its baseline at ``(x, y)``; ``anchor``: start, middle or end; ``angle``:
        counterclockwise rotation in degrees about that point."""
        self._sheet_text(self.x(x), self.y(y), text, anchor, size, angle)

    def line(self, x1: float, y1: float, x2: float, y2: float, color: str = "#000", width: float = 0.4) -> None:
        """A straight line."""
        self._sheet_line(self.x(x1), self.y(y1), self.x(x2), self.y(y2), color, width)

    def circle(self, x: float, y: float, radius: float, style: str) -> None:
        """A circle of radius ``radius``."""
        self.raw(f'<circle cx="{self.x(x):g}" cy="{self.y(y):g}" r="{self.scale * radius:g}" {style}/>')

    def crosshair(self, x: float, y: float, half: float = 6, color: str = "#000", width: float = 0.3) -> None:
        """A center mark: a cross of arms ``half`` long."""
        cx, cy = self.x(x), self.y(y)
        self.raw(
            f'<path d="M{cx - half:g},{cy:g}H{cx + half:g}M{cx:g},{cy - half:g}V{cy + half:g}" '
            f'stroke="{color}" stroke-width="{width:g}"/>'
        )

    def scale_bar(self, x: float, y: float, length: float = 100, tick: float = 4) -> None:
        """A bar ``length`` mm long with end ticks, to check the printed scale."""
        cx, cy, bar = self.x(x), self.y(y), self.scale * length
        self.raw(
            f'<path d="M{cx:g},{cy:g}h{bar:g}" stroke="#000" stroke-width="1"/>'
            f'<path d="M{cx:g},{cy - tick:g}v{2 * tick:g}M{cx + bar:g},{cy - tick:g}'
            f'v{2 * tick:g}" stroke="#000" stroke-width="1"/>'
        )

    def ordinate_dimensions(
        self, values: Iterable[float], axis: str, edge: float, side: int, size: float = 2.5
    ) -> None:
        """Baseline dimensions: each position along ``axis`` ("x" or "y") labeled with its distance
        from zero, outside the edge at ``edge`` of the other axis, on its ``side`` (-1 below or
        left, 1 above or right)."""
        stations = sorted(set(values))
        self._labels(stations, [f"{value:g}" for value in stations], axis, edge, side, size)

    def chain_dimensions(self, values: Iterable[float], axis: str, edge: float, side: int, size: float = 2.5) -> None:
        """Spacings between neighboring positions along ``axis``, as a dimension line with ticks
        outside the edge at ``edge`` (arguments as in :meth:`ordinate_dimensions`)."""
        stations = sorted(set(values))
        line_at = self._across(axis, edge) + self._outward(axis, side) * 2
        for start, end in itertools.pairwise(stations):
            self._dimension_line(axis, self._along(axis, start), line_at, self._along(axis, end), line_at)
        for value in stations:
            along = self._along(axis, value)
            self._dimension_line(axis, along, line_at - 1, along, line_at + 1)
        middles = [(start + end) / 2 for start, end in itertools.pairwise(stations)]
        spacings = [f"{round(end - start, 2):g}" for start, end in itertools.pairwise(stations)]
        self._labels(middles, spacings, axis, edge, side, size, start=2)

    def _labels(
        self,
        values: Sequence[float],
        texts: Sequence[str],
        axis: str,
        edge: float,
        side: int,
        size: float,
        start: float = 0,
    ) -> None:
        """Texts outside an edge, each joined to its position by a leader that jogs aside where
        neighbors would overlap."""
        outward = self._outward(axis, side)
        base = self._across(axis, edge) + outward * start
        points = [self._along(axis, value) for value in values]
        order = sorted(range(len(points)), key=points.__getitem__)
        placed = spread([points[i] for i in order], size * 1.25)
        for i, label_at in zip(order, placed, strict=True):
            knee, bend, end = base + outward * 2, base + outward * 5, base + outward * 7
            self._dimension_line(axis, points[i], base, points[i], knee)
            self._dimension_line(axis, points[i], knee, label_at, bend)
            self._dimension_line(axis, label_at, bend, label_at, end)
            text_at = end + outward * 0.8
            anchor = "start" if side > 0 else "end"
            if axis == "x":
                self._sheet_text(label_at + size * 0.35, text_at, texts[i], anchor, size, 90)
            else:
                self._sheet_text(text_at, label_at + size * 0.35, texts[i], anchor, size, 0)

    def _along(self, axis: str, value: float) -> float:
        return self.x(value) if axis == "x" else self.y(value)

    def _across(self, axis: str, value: float) -> float:
        return self.y(value) if axis == "x" else self.x(value)

    @staticmethod
    def _outward(axis: str, side: int) -> int:
        return -side if axis == "x" else side  # SVG y runs downward

    def _dimension_line(self, axis: str, along1: float, across1: float, along2: float, across2: float) -> None:
        if axis == "x":
            self._sheet_line(along1, across1, along2, across2, "#444", 0.15)
        else:
            self._sheet_line(across1, along1, across2, along2, "#444", 0.15)

    def _sheet_line(self, x1: float, y1: float, x2: float, y2: float, color: str, width: float) -> None:
        self.raw(f'<line x1="{x1:g}" y1="{y1:g}" x2="{x2:g}" y2="{y2:g}" stroke="{color}" stroke-width="{width:g}"/>')

    def _sheet_text(self, x: float, y: float, text: str, anchor: str, size: float, angle: float) -> None:
        turn = f' transform="rotate({-angle:g} {x:g} {y:g})"' if angle else ""
        self.raw(
            f'<text x="{x:g}" y="{y:g}" font-size="{size:g}" text-anchor="{anchor}" '
            f'font-family="{FONT}" fill="{INK}"{turn}>{escape(text)}</text>'
        )

    def to_svg(self) -> str:
        """The whole document."""
        width, height = self.width, self.height
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:g}mm" height="{height:g}mm" '
            f'viewBox="0 0 {width:g} {height:g}">\n' + "\n".join(self.elements) + "\n</svg>\n"
        )


def pdf_bytes(pages: Sequence[SvgDrawing]) -> bytes:
    """Drawings as the pages of a PDF, each page the size of its sheet, so printing at 100 % keeps
    the drawing's scale. The same drawings give the same bytes."""
    from reportlab.graphics import renderPDF
    from reportlab.pdfgen.canvas import Canvas
    from svglib.svglib import svg2rlg

    buffer = BytesIO()
    canvas = Canvas(buffer, invariant=1)
    for page in pages:
        graphic = svg2rlg(BytesIO(page.to_svg().encode()))
        if graphic is None:
            raise ValueError("cannot convert a drawing to PDF")
        canvas.setPageSize((graphic.width, graphic.height))
        renderPDF.draw(graphic, canvas, 0, 0)
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def write_pdf(path: Path, pages: Sequence[SvgDrawing]) -> None:
    """Write drawings as the pages of a PDF (:func:`pdf_bytes`)."""
    path.write_bytes(pdf_bytes(pages))


def markdown_table(headers: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    """A Markdown table; values are written with ``str`` (floats with ``:g``)."""

    def cell(value: object) -> str:
        return f"{value:g}" if isinstance(value, float) else str(value)

    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join("-" * max(3, len(h) + 2) for h in headers) + "|",
    ]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)
