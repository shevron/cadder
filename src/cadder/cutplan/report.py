"""A cut plan as text, CSV and plain data (the JSON a web page can draw it from).

Every function returns a string or a dict: writing files is the caller's (:func:`write_cut_plan`).
"""

import csv
import io
import json
from collections.abc import Callable, Sequence
from pathlib import Path

from cadder.cutplan.inventory import Leftover, inventory_toml
from cadder.cutplan.model import Bar, CutPlan, GroupPlan, PartLine, Sheet
from cadder.miters import Miter, describe
from cadder.outlines import Outline

#: bumped when the data of :func:`plan_dict` changes in a way a client must know about
SCHEMA = 2


def mm(value: float) -> str:
    """A length with at most two decimals: ``600``, ``12.5``."""
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _percent(part: float, whole: float) -> str:
    return f"{100 * part / whole:.1f} %" if whole else "-"


def group_totals(group: GroupPlan) -> dict[str, float]:
    """What the group's boards are made of: ``bought``, ``pieces``, ``kerf``, ``kept`` (offcuts
    worth keeping) and ``waste`` (trimmed edges and small offcuts); in mm for bars, in mm² for
    sheets."""
    totals = {"bought": 0.0, "pieces": 0.0, "kerf": 0.0, "kept": 0.0, "waste": 0.0}
    for board, count in group.boards:
        totals["bought"] += count * board.bought_amount
        totals["pieces"] += count * board.pieces_amount
        totals["kerf"] += count * board.kerf_amount
        totals["kept"] += count * board.kept_amount
        totals["waste"] += count * board.waste_amount
    return totals


def shares(group: GroupPlan) -> str:
    """``"pieces 91.2 %, kerf 1.1 %, kept offcuts 0.0 %, waste 7.7 %"``: of what is bought."""
    totals = group_totals(group)
    bought = totals["bought"]
    return (
        f"pieces {_percent(totals['pieces'], bought)}, kerf {_percent(totals['kerf'], bought)}, "
        f"kept offcuts {_percent(totals['kept'], bought)}, waste {_percent(totals['waste'], bought)}"
    )


def sheet_steps(sheet: Sheet) -> list[str]:
    """The cuts of a sheet in the order to make them, as sentences: ``"3. Crosscut 2440 × 600 at
    800 from the left edge"`` (rip: along the sheet's long side; crosscut: across it; each cut
    divides the piece of sheet it names, measured from that piece's edge)."""
    steps = []
    for cut in sheet.cuts:
        _, _, length, width = cut.region
        kind, edge = ("Rip", "bottom") if cut.axis == "y" else ("Crosscut", "left")
        long = f" (too long: a cut of {mm(cut.length_mm)} mm)" if cut.too_long else ""
        steps.append(
            f"{cut.number}. {kind} {mm(length)} × {mm(width)} at {mm(cut.offset_mm)} from the {edge} edge{long}"
        )
    return steps


def bar_steps(bar: Bar) -> list[str]:
    """The cuts of a bar in the order to make them: ``"2. Cut 1497 at 780 from its left end, saw at 45°"``
    (each divides the piece of the bar it names)."""
    steps = []
    for cut in bar.cuts:
        angle = f", saw at {cut.angle_deg:g}°" if cut.angle_deg else ""
        shared = ", shared by two pieces" if cut.shared else ""
        steps.append(
            f"{cut.number}. Cut {mm(cut.piece_length_mm)} at {mm(cut.offset_mm)} from its left end{angle}{shared}"
        )
    return steps


def kerf_text(group: GroupPlan) -> str:
    """``"3 mm"``, or with miters ``"3 mm (4.25 mm along the bar at the steepest miter)"``."""
    text = f"{mm(group.spec.kerf_mm)} mm"
    along = next((board.kerf_mm for board, _ in group.boards if isinstance(board, Bar)), group.spec.kerf_mm)
    return (
        text
        if abs(along - group.spec.kerf_mm) < 1e-9
        else f"{text} ({mm(along)} mm along the bar at the steepest miter)"
    )


def leftover_text(item: Leftover) -> str:
    """``"2 × 1924 × 700 mm  Plywood 18 mm (birch)"``."""
    size = mm(item.length_mm) + ("" if item.width_mm is None else f" × {mm(item.width_mm)}")
    return f"{item.count} × {size} mm  {item.stock}"


def uncut_text(line: PartLine) -> str:
    """``"2 × shelf (600 × 300 mm), number 3"``."""
    size = mm(line.length_mm) + ("" if line.width_mm is None else f" × {mm(line.width_mm)}")
    return f"{line.count} × {line.part} ({size} mm), number {line.label}"


def plan_text(plan: CutPlan) -> str:
    """The plan as text: what to buy, then each group's boards, what is wrong, what was left out."""
    lines = [f"Cut plan{f' for {plan.name}' if plan.name else ''}"]
    if plan.groups:
        lines += ["", "Buy:"]
        for line in plan.purchase():
            price = "" if line.price is None else f", {mm(line.price)} each, {mm(line.cost or 0)} in all"
            title = line.stock + (f" ({line.material})" if line.material else "")
            lines.append(f"  {line.count} × {line.size} mm  {title}{price}")
        if plan.total_cost is not None:
            lines.append(f"  Total {mm(plan.total_cost)}")
        if plan.stock_used():
            lines.append("From stock on hand:")
            for line in plan.stock_used():
                title = line.stock + (f" ({line.material})" if line.material else "")
                lines.append(f"  {line.count} × {line.size} mm  {title}")
    if plan.leftovers_kept():
        lines += ["Offcuts worth keeping:", *(f"  {leftover_text(item)}" for item in plan.leftovers_kept())]
    for group in plan.groups:
        unit = f"{group.noun}{'s' if group.board_count != 1 else ''}"
        stock = f" ({group.from_stock_count} from stock)" if group.from_stock_count else ""
        lines += ["", f"{group.title}: {group.board_count} {unit}{stock}, kerf {kerf_text(group)}"]
        lines.append(f"  {shares(group)}")
        lines += [_board_line(board, count) for board, count in group.boards]
    if plan.uncut:
        lines += ["", "Not cut:", *(f"  {uncut_text(line)}" for line in plan.uncut)]
    if plan.problems:
        lines += ["", "Problems:", *(f"  {problem}" for problem in plan.problems)]
    if plan.notes:
        lines += ["", "Notes:", *(f"  {note}" for note in plan.notes)]
    return "\n".join(lines) + "\n"


def _board_line(board: Bar | Sheet, count: int) -> str:
    origin = " [stock]" if board.from_stock else ""
    if isinstance(board, Bar):
        pieces = " + ".join(
            f"{placement.label}:{mm(placement.length_mm)}"
            + (f"[{miters}]" if (miters := describe(placement.start_miter, placement.end_miter)) else "")
            for placement in board.placements
        )
        leftover = f"{'keep' if board.reusable else 'waste'} {mm(board.offcut_mm)}"
        return f"  {count:>3} × {mm(board.size.length_mm)}{origin}: {pieces}  ({leftover})"
    pieces = " + ".join(
        f"{placement.label}:{mm(placement.length_mm)}×{mm(placement.width_mm)}" for placement in board.placements
    )
    too_long = sum(1 for cut in board.cuts if cut.too_long)
    long = f", {too_long} too long" if too_long else ""
    kept = [f"{mm(offcut.length_mm)}×{mm(offcut.width_mm)}" for offcut in board.offcuts if offcut.reusable]
    return (
        f"  {count:>3} × {mm(board.size.length_mm)}×{mm(board.size.width_mm)}{origin}: {pieces}  "
        f"({len(board.cuts)} cuts{long}; keep {', '.join(kept) if kept else 'nothing'})"
    )


def plan_csv(plan: CutPlan) -> str:
    """The purchase list as CSV: stock, material, length_mm, width_mm (empty for bars), count, price, cost."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["stock", "material", "length_mm", "width_mm", "count", "price", "cost"])
    for line in plan.purchase():
        width = "" if line.width_mm is None else mm(line.width_mm)
        price = "" if line.price is None else mm(line.price)
        cost = "" if line.cost is None else mm(line.cost)
        writer.writerow([line.stock, line.material, mm(line.length_mm), width, line.count, price, cost])
    return buffer.getvalue()


def plan_dict(plan: CutPlan, part_id: Callable[[str], str] = lambda name: name) -> dict[str, object]:
    """The plan as plain data, millimeters: all a client needs to draw the boards. ``part_id`` turns
    a part's name into the id the client knows it by (the studio's)."""
    return {
        "schema": SCHEMA,
        "name": plan.name,
        "request": None if plan.request is None else plan.request.to_dict(),
        "problems": list(plan.problems),
        "notes": list(plan.notes),
        "total_cost": plan.total_cost,
        "parts": [
            {
                "label": line.label,
                "part": part_id(line.part),
                "name": line.part,
                "stock": line.stock,
                "material": line.material,
                "length_mm": line.length_mm,
                "width_mm": line.width_mm,
                "count": line.count,
                "start_miter": _miter_dict(line.start_miter),
                "end_miter": _miter_dict(line.end_miter),
                "outline": _outline_dict(line.outline),
            }
            for line in plan.parts
        ],
        "purchase": [
            {
                "stock": line.stock,
                "material": line.material,
                "length_mm": line.length_mm,
                "width_mm": line.width_mm,
                "count": line.count,
                "price": line.price,
                "cost": line.cost,
            }
            for line in plan.purchase()
        ],
        "stock_used": [
            {
                "stock": line.stock,
                "material": line.material,
                "length_mm": line.length_mm,
                "width_mm": line.width_mm,
                "count": line.count,
            }
            for line in plan.stock_used()
        ],
        "leftovers_used": [_leftover_dict(item) for item in plan.leftovers_used()],
        "leftovers_kept": [_leftover_dict(item) for item in plan.leftovers_kept()],
        "uncut": [{"label": line.label, "part": part_id(line.part), "count": line.count} for line in plan.uncut],
        "groups": [_group_dict(group, part_id) for group in plan.groups],
    }


def _group_dict(group: GroupPlan, part_id: Callable[[str], str]) -> dict[str, object]:
    return {
        "kind": group.kind,
        "stock": group.stock,
        "material": group.material,
        "kerf_mm": group.spec.kerf_mm,
        "trim_mm": group.spec.trim_mm,
        "grain": getattr(group.spec, "grain", False),
        "totals": group_totals(group),  # mm for bars, mm² for sheets
        "boards": [
            _bar_dict(board, count, part_id) if isinstance(board, Bar) else _sheet_dict(board, count, part_id)
            for board, count in group.boards
        ],
    }


def _leftover_dict(item: Leftover) -> dict[str, object]:
    return {
        "stock": item.stock,
        "length_mm": item.length_mm,
        "width_mm": item.width_mm,
        "count": item.count,
        "priority": item.priority,
    }


def _outline_dict(outline: Outline | None) -> dict[str, object] | None:
    """A shaped part's silhouette: rings of [x, y] (fill them even-odd), from the lower left corner of
    their box in the part's own frame; a piece with ``rotated`` lies a quarter turn counterclockwise."""
    if outline is None:
        return None
    return {
        "size_x_mm": outline.size_x,
        "size_y_mm": outline.size_y,
        "area_mm2": outline.area_mm2,
        "rings": [[list(point) for point in ring] for ring in outline.rings],
    }


def _miter_dict(miter: Miter) -> dict[str, object]:
    return {"angle_deg": miter.angle_deg, "side": miter.side, "setback_mm": miter.setback_mm}


def _bar_dict(bar: Bar, count: int, part_id: Callable[[str], str]) -> dict[str, object]:
    return {
        "count": count,
        "from_stock": bar.from_stock,
        "length_mm": bar.size.length_mm,
        "price": bar.size.price,
        "trim_mm": bar.trim_mm,
        "pieces": [
            {
                "label": placement.label,
                "part": part_id(placement.part),
                "start_mm": placement.start_mm,
                "length_mm": placement.length_mm,
                "start_miter": _miter_dict(placement.start_miter),
                "end_miter": _miter_dict(placement.end_miter),
                "joined": placement.joined,
                "orientation": placement.orientation,
            }
            for placement in bar.placements
        ],
        "cuts": [
            {
                "number": cut.number,
                "at_mm": cut.at_mm,
                "angle_deg": cut.angle_deg,
                "shared": cut.shared,
                "piece_start_mm": cut.piece_start_mm,
                "piece_length_mm": cut.piece_length_mm,
                "offset_mm": cut.offset_mm,
            }
            for cut in bar.cuts
        ],
        "steps": bar_steps(bar),
        "offcut_mm": bar.offcut_mm,
        "reusable": bar.reusable,
    }


def _sheet_dict(sheet: Sheet, count: int, part_id: Callable[[str], str]) -> dict[str, object]:
    return {
        "count": count,
        "from_stock": sheet.from_stock,
        "length_mm": sheet.size.length_mm,
        "width_mm": sheet.size.width_mm,
        "price": sheet.size.price,
        "trim_mm": sheet.trim_mm,
        "pieces": [
            {
                "label": placement.label,
                "part": part_id(placement.part),
                "x_mm": placement.x_mm,
                "y_mm": placement.y_mm,
                "length_mm": placement.length_mm,
                "width_mm": placement.width_mm,
                "turned": placement.turned,
                "rotated": placement.rotated,
                "area_mm2": placement.area_mm2 or None,
            }
            for placement in sheet.placements
        ],
        "cuts": [
            {
                "number": cut.number,
                "axis": cut.axis,
                "at_mm": cut.at_mm,
                "offset_mm": cut.offset_mm,
                "start_mm": cut.start_mm,
                "end_mm": cut.end_mm,
                "length_mm": cut.length_mm,
                "too_long": cut.too_long,
                "region": list(cut.region),
            }
            for cut in sheet.cuts
        ],
        "steps": sheet_steps(sheet),
        "offcuts": [
            {
                "x_mm": offcut.x_mm,
                "y_mm": offcut.y_mm,
                "length_mm": offcut.length_mm,
                "width_mm": offcut.width_mm,
                "reusable": offcut.reusable,
            }
            for offcut in sheet.offcuts
        ],
    }


def write_cut_plan(
    plan: CutPlan,
    out_dir: Path,
    name: str,
    pdf: bytes | None = None,
    inventory: Sequence[Leftover] | None = None,
) -> list[Path]:
    """Write ``<name>.txt``, ``.csv``, ``.json`` (and ``.pdf``, from ``pdf``) into ``out_dir``, and, if
    the ``inventory`` of leftovers before the plan is given, ``<name>.inventory.toml``: the inventory
    after it is cut. Returns the paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    contents: dict[str, str | bytes] = {
        f"{name}.txt": plan_text(plan),
        f"{name}.csv": plan_csv(plan),
        f"{name}.json": json.dumps(plan_dict(plan), indent=2, ensure_ascii=False) + "\n",
    }
    if pdf is not None:
        contents[f"{name}.pdf"] = pdf
    if inventory is not None:
        contents[f"{name}.inventory.toml"] = inventory_toml(plan.inventory_after(inventory))
    written = []
    for filename, content in contents.items():
        path = out_dir / filename
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content)
        written.append(path)
    return written
