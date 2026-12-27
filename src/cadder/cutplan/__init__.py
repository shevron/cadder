"""Cut plans: how much stock a project needs and how to cut it (``docs/design/cutplan.md``).

This package holds what the command line and the studio share: it computes and renders to text
and bytes, and does no I/O of its own.

* :mod:`~cadder.cutplan.spec`: the stock catalog (:class:`SheetSpec`, :class:`BarSpec`), registered
  in ``Project.stock`` under the name the cut list gives the stock, found by :func:`find_spec`.
* :mod:`~cadder.cutplan.bars`, :mod:`~cadder.cutplan.sheets`: the packers (one and two dimensions).
* :mod:`~cadder.cutplan.model`: the plan as data (:class:`CutPlan`, :class:`Bar`, :class:`Sheet`).
* :mod:`~cadder.cutplan.plan`: :func:`plan` turns the cut list's rows into a :class:`CutPlan`.
* :mod:`~cadder.cutplan.request`: what is asked, as data or JSON (:class:`CutRequest`).
* :mod:`~cadder.cutplan.service`: :func:`plan_request` plans a request of a project: every interface's way in.
* :mod:`~cadder.cutplan.report`: the plan as text, CSV and plain data (``plan_dict``, the studio's JSON).
* :mod:`~cadder.cutplan.draw`: the plan as a PDF.

It plans bars (cut to length) and sheets (rectangles by guillotine cuts)::

    request = CutRequest(assembly="cabinet", done=(PartCount("side_panel", 1),))
    cut_plan = plan_request(project, request)
    print(plan_text(cut_plan))
"""

from cadder.cutplan.draw import PAPERS, bar_svg, plan_pages, plan_pdf, sheet_svg
from cadder.cutplan.model import Bar, CutPlan, GroupPlan, PlanOptions, PurchaseLine, Sheet
from cadder.cutplan.plan import plan
from cadder.cutplan.report import bar_steps, plan_csv, plan_dict, plan_text, sheet_steps, write_cut_plan
from cadder.cutplan.request import CutRequest, CuttingRules, Layout, Order, PartCount, RequestError
from cadder.cutplan.service import plan_request
from cadder.cutplan.spec import BarLength, BarSpec, SheetSize, SheetSpec, StockSpec, find_spec, parse_sheet_size

__all__ = [
    "PAPERS",
    "Bar",
    "BarLength",
    "BarSpec",
    "CutPlan",
    "CutRequest",
    "CuttingRules",
    "GroupPlan",
    "Layout",
    "Order",
    "PartCount",
    "PlanOptions",
    "PurchaseLine",
    "RequestError",
    "Sheet",
    "SheetSize",
    "SheetSpec",
    "StockSpec",
    "bar_steps",
    "bar_svg",
    "find_spec",
    "parse_sheet_size",
    "plan",
    "plan_csv",
    "plan_dict",
    "plan_pages",
    "plan_pdf",
    "plan_request",
    "plan_text",
    "sheet_steps",
    "sheet_svg",
    "write_cut_plan",
]
