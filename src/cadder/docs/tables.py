"""Tables and lists as docutils nodes, from the model's bill of materials and cut list."""

from collections.abc import Sequence

from docutils import nodes

from cadder.assembly import AssemblyModel
from cadder.bom import bom
from cadder.cutlist import cut_list
from cadder.docs.model import letters, under
from cadder.docs.values import number
from cadder.ledger import IpnLedger
from cadder.part import CutPiece


def table(headers: Sequence[str], rows: Sequence[Sequence[str | nodes.Node]], classes: str) -> nodes.table:
    """A table with a header row; a cell is text or a node."""
    body = nodes.tbody()
    head = nodes.thead()
    group = nodes.tgroup(cols=len(headers))
    group.extend(nodes.colspec(colwidth=1) for _ in headers)
    group += head
    group += body
    head += _row(headers)
    body.extend(_row(row) for row in rows)
    built = nodes.table(classes=[classes, "colwidths-auto"])
    built += group
    return built


def _row(cells: Sequence[str | nodes.Node]) -> nodes.row:
    row = nodes.row()
    for cell in cells:
        entry = nodes.entry()
        entry += nodes.inline(text=cell) if isinstance(cell, str) else cell
        row += entry
    return row


def letter_badge(letter: str) -> nodes.inline:
    """A module's letter, as the drawing shows it."""
    return nodes.inline(text=letter, classes=["cadder-letter"])


def _size(piece: CutPiece) -> str:
    width = "" if piece.width_mm is None else f" × {number(piece.width_mm)}"
    return number(piece.length_mm) + width


def cut_table(model: AssemblyModel) -> nodes.table:
    """The cut list: what to cut from each stock."""
    rows = [
        [f"{row.count}×", row.part.replace("_", " ").capitalize(), _size(row.piece), row.piece.stock]
        for row in cut_list(model)
    ]
    return table(["Qty", "Part", "Size (mm)", "Stock"], rows, "cadder-cutlist")


def bom_table(model: AssemblyModel, path: str, ledger: IpnLedger | None) -> nodes.table:
    """The bill of materials."""
    rows = [[f"{line.count}×", line.info.name, line.info.description] for line in bom(model, path, ledger).lines]
    return table(["Qty", "Part", "Description"], rows, "cadder-bom")


def module_table(model: AssemblyModel, base: str) -> nodes.table:
    """A module's parts by letter: how many, what, and the size of those that are cut."""
    lettered = letters(model, base)
    found: dict[str, list[str]] = {}
    for placed in model.walk():
        if placed.path in lettered:
            found.setdefault(lettered[placed.path], []).append(placed.path)
    parts = {placed.path: placed.part for placed in model.walk() if not base or under(placed.path, base)}
    rows: list[list[str | nodes.Node]] = []
    for letter, paths in found.items():
        part = parts[paths[0]]
        piece = part.cut_piece() if part.kind.cut else None
        rows.append(
            [
                letter_badge(letter),
                f"{len(paths)}×",
                part.bom_entry().name,
                f"{_size(piece)} {piece.stock}" if piece else "",
            ]
        )
    headers = ["", "Qty", "Part", "Size (mm)"]
    if not any(row[-1] for row in rows):  # nothing in it is cut: no sizes to give
        headers, rows = headers[:-1], [row[:-1] for row in rows]
    return table(headers, rows, "cadder-parts-table")
