# RFC: the cut plan in cadder studio

| | |
|---|---|
| **State** | **DRAFT** |
| **Version** | 0.1 |
| **Created** | 2026-12-22 |
| **Updated** | 2026-12-22 |
| **Decisions** | Builds on C19 ([`decisions.md`](../decisions.md)) |
| **Split** | Phase 3d and §6a of [`cutplan.md`](archive/cutplan.md) |

## Problem

`cadder cutplan` says what stock to buy and how to cut it, but only on the command line. In the
studio an assembly's parameters change with sliders, and what that does to the stock can't be seen.

## Proposal

A **Cut plan** section in the assembly panel, next to the print plates:

- the purchase table;
- a board picker, and the chosen board drawn from the plan's JSON;
- a click on a piece selects its part in the 3D view;
- downloads of the PDF and the purchase list.

| Endpoint | Returns |
|---|---|
| `GET /api/assembly/{name}/cutplan?values=&kerf=&effort=` | `plan_dict` (JSON) |
| `GET /api/assembly/{name}/cutplan.pdf?...` | `plan_pdf` (a download) |
| `GET /api/assembly/{name}/cutplan.csv?...` | `plan_csv`, the purchase list (a download) |

`GET /api/project` also gives the names of the project's stock and which ones have no spec.

`cadder.cutplan` was built for this ([`design/cutplan.md`](../design/cutplan.md), Layers): it does no
I/O, its JSON holds all a client needs to draw a board, and its errors are data. The studio needs no
change to the packers or the plan: the requests run in the build worker, as the plates' do. The plan
is computed from the model with the shown parameter values, never from a file.

## Open questions

1. Should a slider drag compute a plan with a small `effort`, or only a button?
2. Should the plan use the project's inventory of leftovers, and say so? It should not write it.
3. The studio's Download menu is a table of formats now (`cadder.studio.downloads`). Do the PDF and
   the CSV belong there instead of having endpoints of their own?
