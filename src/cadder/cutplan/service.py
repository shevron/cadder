"""From a request to a plan: the one way in for the command line, an agent and a web page.

:func:`plan_request` looks up what a :class:`~cadder.cutplan.request.CutRequest` names in the
project, and has :func:`cadder.cutplan.plan.plan` plan it::

    request = CutRequest(assembly="cabinet", parts=(PartCount("CUST-SHT-SHELF", 2),))
    cut_plan = plan_request(project, request)
"""

from collections.abc import Iterable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from cadder.cutlist import CutRow, cut_list, stock_groups
from cadder.cutplan.inventory import Leftover, load_inventory
from cadder.cutplan.model import CutPlan, PlanOptions
from cadder.cutplan.plan import plan
from cadder.cutplan.request import CutRequest, CuttingRules, Layout, Order, PartCount, RequestError, closest

if TYPE_CHECKING:
    from cadder.project import Project


def plan_request(project: Project, request: CutRequest, inventory: Sequence[Leftover] | None = None) -> CutPlan:
    """The cut plan ``request`` asks for, from the project's stock and the ``inventory`` of leftovers
    (``None``: the project's inventory file, if it keeps one). It writes nothing. Raises
    :class:`~cadder.cutplan.request.RequestError` for an assembly or part that is not there; what
    can't be planned is in the plan's ``problems``."""
    assemblies = project.assemblies()
    if request.assembly not in assemblies:
        raise RequestError(f"no assembly {request.assembly!r}: {closest(request.assembly, assemblies)}")
    if not request.use_inventory:
        inventory = ()
    elif inventory is None:
        path = project.inventory_path()
        inventory = () if path is None else load_inventory(path)
    cutting = request.cutting.over(project.cutting or CuttingRules()).over(CuttingRules(Layout.FREE, order=Order.EDGE))
    request = replace(request, cutting=cutting)
    whole = cut_list(assemblies[request.assembly].model(), project.ledger())
    rows, catalog = choose(whole, request), project.stock()
    _check_stock(request, whole, catalog)
    found = plan(
        list(rows.values()), catalog, _options(request), request.title, inventory, list(rows), on_hand=request.stock
    )
    notes = found.notes if rows or not request.partial else (*found.notes, "nothing is left to cut")
    return replace(found, notes=notes, request=request)


def _check_stock(request: CutRequest, rows: Sequence[CutRow], catalog: Iterable[str]) -> None:
    """The stock on hand is stock of the assembly or of the project."""
    known = {*catalog, *(row.piece.stock for row in rows)}
    known.update(f"{stock} ({material})" for stock, material in stock_groups(rows) if material)
    for item in request.stock:
        if item.stock not in known:
            raise RequestError(f"no stock {item.stock!r}: {closest(item.stock, known)}")


def _options(request: CutRequest) -> PlanOptions:
    sheet = request.default_sheet_mm
    return PlanOptions(
        kerf_mm=request.kerf_mm,
        seed=request.seed,
        effort=request.effort,
        default_bar_mm=request.default_bar_mm,
        default_sheet_mm=None if sheet is None else (max(sheet), min(sheet)),
        cutting=request.cutting,
        buy=request.buy,
    )


def choose(rows: Sequence[CutRow], request: CutRequest) -> dict[int, CutRow]:
    """The rows of the cut list that ``request`` asks for, with the counts to cut, by their number on
    the whole list: a piece has the same number in the drawings of every plan of the assembly."""
    numbered = dict(enumerate(rows, 1))
    if request.parts:
        wanted = _counts(numbered, request.parts)
        return {number: replace(numbered[number], count=wanted[number]) for number in sorted(wanted)}
    done = _counts(numbered, request.done)
    for number, count in done.items():
        if count > numbered[number].count:
            row = numbered[number]
            raise RequestError(f"{count} of {row.part!r} are done, but the assembly has only {row.count}")
    left = {number: row.count - done.get(number, 0) for number, row in numbered.items()}
    return {number: replace(numbered[number], count=count) for number, count in left.items() if count}


def _counts(numbered: dict[int, CutRow], entries: Sequence[PartCount]) -> dict[int, int]:
    """How many pieces of each row the ``entries`` name."""
    counts: dict[int, int] = {}
    for entry in entries:
        matching = [number for number, row in numbered.items() if entry.part in (row.ipn, row.part)]
        if not matching:
            known = [name for row in numbered.values() for name in (row.part, row.ipn) if name]
            raise RequestError(f"no part {entry.part!r} on the cut list: {closest(entry.part, known)}")
        if entry.count is not None and len(matching) > 1:
            choices = ", ".join(
                f"{numbered[number].part!r} ({numbered[number].ipn}, {numbered[number].piece.size} mm)"
                for number in matching
            )
            raise RequestError(
                f"{entry.part!r} is several different pieces: {choices}. "
                "Name one of them if their names differ, or leave out the count for all"
            )
        for number in matching:
            if number in counts:
                raise RequestError(f"part {entry.part!r} is given twice")
            counts[number] = numbered[number].count if entry.count is None else entry.count
    return counts
