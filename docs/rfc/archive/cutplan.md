# RFC: cut plans: how much stock a project needs and how to cut it

| | |
|---|---|
| **State** | **IMPLEMENTED** |
| **Version** | 1.0 |
| **Created** | 2026-12-17 |
| **Updated** | 2026-12-22 |
| **Decisions** | C19 ([`decisions.md`](../../decisions.md)); it was drafted as C17, which went to another decision |
| **Design** | [`design/cutplan.md`](../../design/cutplan.md) |
| **Split** | Phase 3d (the studio's section) is its own RFC: [`cutplan-studio.md`](../cutplan-studio.md) |

> An archived record: it says what was proposed and learned, not how cadder works now. Accepted by
> the owner on 2026-12-22, after phases 0–3c and 3e–3g were built, with the recommendations of §11.

## 1. Problem

`cadder cutlist ASSEMBLY` lists the parts cut from stock (C9): per stock and material, each
part's length or outline and count, with a total length or area. It answers "what do I cut?" but
not the questions a workshop asks:

* **How much stock do I buy?** Six 600 mm tubes and four 450 mm ones are 3 780 mm "in all", but
  the number of 3 m bars depends on how the pieces share them, and on the saw's kerf.
* **How do I cut it?** Which pieces come from which bar or sheet, in what order, where the
  offcuts are, and which way the grain runs.
* **What does it cost, and what is left over?**

Nothing in cadder knows what sizes stock is sold in, what the saw takes away, or which way a
plywood's grain runs, so nothing can pack. Today this is done by hand in a separate tool.

## 2. What it is

`cadder cutplan ASSEMBLY` reads the cut list, packs the pieces into stock, and writes:

| File | Content |
|---|---|
| `<assembly>.pdf` | page 1: **what to buy** (stock, count, cost, waste) and the parts legend; then one page per distinct sheet or set of bars: scaled drawing with every piece numbered and dimensioned, the numbered cuts, the grain, the offcuts, and the cut sequence beside it |
| `<assembly>.txt` | the same, as text (and what the command prints) |
| `<assembly>.csv` | the purchase list: stock, size, count, price |
| `<assembly>.json` | the whole plan as data (for the studio, the sub-agents and tests) |

It is deterministic (same project, same bytes) and generic (C1): sizes of stock come from the
project, never from cadder.

## 3. Inputs

### 3.1 The pieces: `CutRow`s

Already there (`cadder.cutlist.cut_list`): `CutPiece(stock, material, length_mm, width_mm)` and a
count. Two gaps:

* **Grain.** A `CutPiece` sorts its sides (`length ≥ width`), so it forgets which side was the
  part's x. Convention, using what exists: a cut part's geometry is in its **output frame**
  (`print_pose` "turns it onto the cutting sheet"), and **x is along the grain**, the sheet's
  long side. `CutPiece` gains `lengthwise: bool`: the longer side is the part's x side. Nothing
  changes for a project that does not use grain. The `cut_piece()` docstring states the
  convention; `test_cut_part_is_one_piece_with_a_size` is unchanged.
* **Outline.** A sheet part is its bounding rectangle (round plates and plates with holes
  included). v1 packs the rectangle and says so on the page; drawing and nesting the true outline
  is §9.

### 3.2 The stock: a catalog in the project

What is sold is the project's knowledge, like `Project.drilled_boards`: a new registry
`Project.stock` (name → spec), output folder `cutplan` in `DEFAULT_OUTPUTS`.

```python
@dataclass(frozen=True)
class SheetSpec:  # plywood, MDF, plate; also a wide board (grain=True, narrow)
    sizes: tuple[SheetSize, ...]  # SheetSize(length_mm, width_mm, price=None, on_hand=0)
    kerf_mm: float = 3.0  # what the saw takes
    trim_mm: float = 0  # squared off every edge of a new sheet (0: the edge is straight)
    grain: bool = False  # pieces keep their x along the sheet's length
    min_offcut_mm: float = 150  # a leftover bigger than this both ways is kept, not waste


@dataclass(frozen=True)
class BarSpec:  # tube, angle, flat bar, lumber
    lengths: tuple[BarLength, ...]  # BarLength(length_mm, price=None, on_hand=0)
    kerf_mm: float = 3.0
    trim_mm: float = 0  # squared off each end of a new bar
    min_offcut_mm: float = 300
```

The registry key is what the cut list prints: `"Plywood 18 mm"`, or with material
`"Square tube 20×20×2 (S235)"` (tried first; then the stock alone). Prices are optional; with
none, the plan minimizes stock and waste only. `on_hand` is leftover stock already in the
workshop, used before buying (phase 3).

A group without a spec is not guessed: the report lists it ("no stock defined for ...") with a
paste-ready snippet, and the command exits non-zero. For a first try, `--default-sheet 2440x1220`
and `--default-bar 6000` stand in for the missing ones. A piece larger than every size of its stock is
an error naming the piece and the sizes.

## 4. Packing

All lengths are rounded to 0.01 mm first (the cut list measures floats such as 599.99999); every
comparison has a 1e-6 tolerance.

### 4.1 Bars (1D)

A cutting-stock problem with kerf: bar length `L`, usable `L - 2·trim`, a piece of length `p`
takes `p + kerf` (the last piece's kerf is free; the formula counts it and adds `kerf` back to the
bar).

* **Heuristic:** first-fit and best-fit decreasing, over several orderings, then a seeded local
  search (moves and swaps of pieces between bars; objective below). It is within a bar of the
  optimum for the sizes a project has (tens of pieces), and runs in well under a second.
* **Several lengths** (3 m and 6 m): each new bar takes the length that minimizes the cost of what
  it will hold (price, else length); the last bar of a group is shrunk to the shortest length
  that holds its pieces.
* **Exact for small groups:** up to ~12 pieces, branch and bound proves the optimum (and tests
  use it as the oracle).
* The remainder of a bar longer than `min_offcut_mm` is an **offcut**, listed and drawn; the rest
  is waste.

### 4.2 Sheets (2D)

Rectangular pieces from rectangular sheets by **guillotine cuts only**: every cut runs the whole
width of the piece of sheet it divides, which is what a table saw, a panel saw or a track saw can do.
That also gives the cut sequence for free.

* **Kerf:** each piece and each free rectangle is inflated by the kerf, the usual exact trick for
  guillotine cutting. Free rectangles are split by one full-length line per placement.
* **Grain:** with `grain=True` a piece keeps its x along the sheet's length unless it is square;
  otherwise pieces turn 90° where that packs better.
* **Own packer, not `rectpack`.** `cadder.layout` packs print plates with `rectpack` (whose
  `MaxRects` is not guillotine, and whose rotation is all-or-nothing per packer, so it cannot say
  "this piece must not turn"; it also works in whole units). The cut planner needs per-piece
  rotation, exact kerf, the cut tree, and several sheet sizes, which is a few hundred lines of
  free-rectangle guillotine packing: placement rules (best short side, best area, best long side) ×
  split rules (shorter or longer leftover axis) × piece orderings, plus seeded perturbations of
  the order, `--effort` restarts in all. `rectpack` stays for plates.
* **Cut tree:** the placements are turned back into a guillotine tree (the full-length cut that
  crosses no piece, recursively). Its cuts are numbered breadth-first by sheet region, first cuts
  along the long side (rips), so the sequence is "rip, then crosscut each strip".
* **Offcuts and waste:** free rectangles larger than `min_offcut_mm` both ways are offcuts;
  kerf and the small remainder are waste. Among equally good plans, the one that gathers the free
  area on the last sheet into one big rectangle wins (a reusable offcut instead of slivers).

Phase 2 as built: the packer tries 5 split rules × 3 placement rules × 4 piece orders, then
`--effort` seeded random ones, and keeps the plan with the fewest sheets, then the fewest cuts,
then the fewest sheets that start with a crosscut (rips first), then the free space gathered on few
sheets. Each stock size in the catalog is packed on its own and the cheapest result wins; a plan
that mixes sizes (a half sheet for the last few pieces) is phase 3. The offcuts are the free leaves
of the cut tree, and the sums of §5 hold exactly: pieces + kerf + kept offcuts + waste = the area bought.

### 4.3 The objective (both)

Lexicographic: (1) lowest cost (price, else number of sheets or total bar length bought);
(2) fewest cuts; (3) largest single offcut. Both are over every size of the stock in the catalog.
Everything is seeded (`--seed`, default 0): the same inputs give the same plan.

## 5. The plan: data model

```python
@dataclass(frozen=True)
class Piece:
    label: int
    part: str
    length_mm: float
    width_mm: float | None


@dataclass(frozen=True)
class Cut:
    number: int
    axis: str
    at_mm: float
    of: Region  # a sheet's cut, or a bar's


@dataclass(frozen=True)
class Board:
    size: SheetSize | BarLength
    placed: tuple[Placement, ...]
    cuts: tuple[Cut, ...]
    offcuts: tuple[Rect, ...]


@dataclass(frozen=True)
class GroupPlan:
    stock: str
    material: str
    spec: SheetSpec | BarSpec
    boards: tuple[tuple[Board, int], ...]  # (layout, how many identical)


@dataclass(frozen=True)
class CutPlan:
    groups: tuple[GroupPlan, ...]
    unmatched: tuple[str, ...]
```

Identical boards (the same pieces in the same places, common when a project has many equal
parts) are one layout with a count, so a plan of 12 identical bars is one drawing. `CutPlan` has
`.purchase()` (stock, size, count, cost), `.waste()` per group (reusable offcut, waste, kerf, each
as an area or length and a percentage) and `.to_dict()`.

## 6. Layout in the repository

Following `cadder.cutlist` and `cadder.drilling`, one package:

```
src/cadder/cutplan/
    __init__.py     # plan(model_or_rows, project_stock, options) -> CutPlan; the public names
    spec.py         # SheetSpec, BarSpec, lookup by the cut list's names
    bars.py         # 1D packer
    sheets.py       # 2D guillotine packer and the cut tree
    plan.py         # the data model of §5, purchase(), waste(), text, csv, json
    draw.py         # the PDF (and SVG) pages, on cadder.drawing
```

`cadder.cutplan` is the layer the CLI and the studio share (§6a): it computes and renders to text
and bytes; `cli.py` and, later, `studio/handlers.py` only call it.

The CLI command `cutplan` (in `cli.py`, after `cutlist`) writes the files of §2 and prints the
text; `cadder cutlist` is unchanged (the unoptimized list stays a cheap read-only listing).

Dependencies: none new. Drawing uses `cadder.drawing.SvgDrawing` and `write_pdf` (reportlab,
svglib: already dependencies); the packers are plain Python (numpy not needed).

## 6a. Reusable by the studio (not built now, but designed for)

The studio shows the plate layout of an assembly through the same code as `cadder plates`
([`studio.md`](studio.md) §5.4, G13): `cadder.layout` computes, `studio/handlers.py` calls it in the worker,
`server.py` serves JSON and downloads. The cut plan follows that split, so the studio tab is
thin glue added later, with no change to the packers or the plan. The rules that keep it so:

1. **No I/O, printing or CLI types in the logic.** `cadder.cutplan` takes data and returns a
   `CutPlan`: `plan(rows, stock, options) -> CutPlan`, where `rows` is `cut_list(model)`, `stock`
   is `Project.stock()` and `options` is a frozen `PlanOptions` (kerf override, seed, effort,
   default sheet and bar). Only `cli.py` parses `--paper` or `--default-sheet LxW` into those
   (`parse_size`, like `layout.parse_bed`, lives in the package so the studio parses the same
   text); only `cli.py` writes files or echoes.
2. **Every output is a pure function of the plan that returns text or bytes, not a file:**
   `plan_dict(plan, part_id)`, `plan_text(plan)`, `plan_csv(plan)`, `plan_pdf(plan, paper) -> bytes`,
   `board_svg(group, board) -> str`. `write_cut_plan(plan, out_dir, name)` only calls them (as
   `write_plates` calls `plates_zip`'s helpers). `write_pdf` today takes a path; it gains a
   `pdf_bytes(pages)` twin that `write_pdf` uses, so the studio can stream a download without a temp file.
3. **JSON is the contract** (`plan_dict`): plain data, millimeters, no Python objects, and a part's
   `id` from the caller's `part_id` callable (the studio's `ids.id`, as `layout_dict`), so the web
   client can highlight a part in the 3D view from a piece on a sheet. It holds everything a
   client needs to *draw*: each board's size, trim, pieces (position, size, turned, grain), cuts
   (number, axis, position, extent) and offcuts, so the web page draws its own SVG or canvas
   from it, and the PDF's drawing code and the web's agree because both read the same dict. The
   dict has a `schema` integer, bumped on a breaking change.
4. **The inputs are reachable without a CLI project:** `Project.stock` is a registry
   like the others, so the worker reads it (`project.stock()`); the assembly's parameter
   `values` (the studio's sliders) change part sizes, so a plan is always computed from
   `assembly.model(**values).`, never from a cached file. The studio's `GET /api/project` gains the
   stock names and which ones lack a spec.
5. **Fast enough to run on request,** and deterministic: the packers take `effort`, a number of
   seeded restarts of the search, **not a time budget** (a time limit would make the plan depend on
   the machine, and the same project must give the same bytes). Measured in phase 1: 60 pieces take
   0.1 s and 120 pieces 0.4 s at the default 100, so a slider drag can ask for a small effort and a
   button for a larger one. The packers use no global state, so a worker may run them in a thread.
6. **Errors are data:** unmatched stock, a piece too big for its stock, a bad spec are
   `CutPlan.problems` (a list of strings the CLI turns into an exit code and the studio into a
   banner), not exceptions through the middle of a request. Only a malformed spec (programmer
   error) raises.

What the studio adds later, for reference (so that the API is shaped right now):

| Endpoint | Returns |
|---|---|
| `GET /api/assembly/{name}/cutplan?values=&kerf=&effort=` | `plan_dict` (JSON) |
| `GET /api/assembly/{name}/cutplan.pdf?...` | `plan_pdf` (a download) |
| `GET /api/assembly/{name}/cutplan.csv?...` | `plan_csv`, the purchase list (a download) |

and a "Cut plan" section in the assembly panel next to the plates: the purchase table, a board
picker, the board drawn from the JSON, a click on a piece selecting its part in the 3D view, and
a PDF download. None of it is in phases 0-3.

## 7. The PDF

Pages are A4 landscape by default (`--paper a4|a3|letter`), with a scale chosen per page
(1 : 10 for a sheet, a bar drawn as a strip, longer than the page ones wrapped to several rows).

* **Page 1, "buy":** project and assembly name, date, kerf and stock per group; the purchase table
  (stock, size, count, price, total); per group the used, offcut, kerf and waste percentages; the
  parts legend (number, part name, size, count) so the numbers on the drawings are readable.
* **A sheet page:** the sheet outline with its trim, pieces filled with a pale per-part color,
  labeled `number` and, when it fits, `length × width`; a grain arrow in each piece of a grained
  stock (and one on the sheet); numbered cut lines (heavy) with the kerf drawn to scale only
  where it is visible; offcuts hatched and dimensioned; chain dimensions on two edges; "× 3" when
  identical sheets collapse. Beside it the **cut sequence**: "1. Rip at 600. 2. Strip A (600 ×
  1 220): cross at 800 ...", with the same numbers as the drawing.
* **A bar page:** each bar as a strip with its pieces, cut marks numbered left to right, the
  length of each piece, the offcut, "× 4" for repeats.
* Text is escaped: **prerequisite fix**: `SvgDrawing.text` writes its text into the SVG
  unescaped, so a label with `&` or `<` produces invalid XML (verified: it fails to parse). Part
  names and descriptions come from projects, so the fix (`xml.sax.saxutils.escape`, with a test)
  goes first, in its own commit.

## 8. Command line

```
cadder cutplan ASSEMBLY [--out DIR] [--paper a4|a3|letter] [--kerf MM] [--seed N]
                        [--effort RESTARTS] [--strips] [--default-sheet LxW] [--default-bar L] [--json]
```

`--kerf` overrides every spec's kerf (a quick "what if the saw is thinner"); `--json` prints the
plan as data and writes nothing else, the form the sub-agents read. The output is compact by
default (the purchase table and one line per board), as `docs/rfc/token-efficiency.md` asks;
the PDF holds the pictures. The `design-reviewer` agent gains "run `cadder cutplan` to see how many
sheets and bars the design takes" next to `cutlist`, which makes its stock-size advice concrete.

## 9. Tests

On the fixture project (`tests/fixture`, package `demo`), which gains a plywood sheet stock and a
few cut pieces. The properties, which hold for any plan and are checked on seeded random inputs:

* **Conservation:** every piece appears exactly `count` times, no more.
* **Containment and spacing:** each piece lies inside its board's usable area; two pieces are at
  least one kerf apart; a grained piece is never turned.
* **Guillotine:** the cut tree rebuilt from the cuts reproduces the placements (and a layout
  that is not guillotine is rejected by the checker).
* **Bound:** bars used ≥ ⌈(sum of pieces + kerfs) / usable length⌉; sheets ≥ ⌈area / usable area⌉;
  for ≤ 12 bar pieces the plan equals the exact optimum; a fixture whose best plan is known
  (e.g. 4 pieces of 450 into 1 000 bars: 2 bars) is asserted on.
* **Determinism:** the same seed gives the same plan and the same PDF bytes.
* **Errors:** a piece larger than its stock, a group without a spec, a kerf larger than a piece.
* **Studio-readiness:** `plan_dict` is JSON-serializable (`json.dumps` round trip), is identical
  for the same inputs, and a client could redraw the board from it alone (a test rebuilds the
  pieces' rectangles from the dict and compares them with the plan); `plan_pdf` returns bytes
  with no file written; nothing in `cadder.cutplan` imports `typer` or `cadder.cli`.
* **Command:** `cutplan stack --out tmp` writes the four files, the PDF starts with `%PDF`, the
  page count matches the plan (a page per distinct board layout, plus the summary).

Not tested: the pictures' pixels (as for the drilling sheets: `test_drilling` checks pages and
sizes, not appearance); I review them by eye once per phase.

## 10. Phases

| # | Content | Done when |
|---|---|---|
| 0 | `SvgDrawing.text` escaping; `CutPiece.lengthwise`; `Project.stock` registry and `DEFAULT_OUTPUTS["cutplan"]` | tests; no behavior change for `cutlist` |
| 1 | **Bars** end to end (done 2026-12-17): specs, 1D packer, `CutPlan`, text, CSV, JSON, bar pages and the buy page of the PDF, the command | a fixture project's tubes give a plan and a PDF I have looked at |
| 2 | **Sheets** (done 2026-12-17): guillotine packer, grain, cut tree and sequence, sheet pages | the properties of §9 hold on random inputs |
| 3a | **Stock on hand and mixed sizes** (done 2026-12-17): `on_hand` bars and sheets are cut first and not bought (they are listed apart); a sheet with few pieces is cut from a cheaper, smaller size of the stock | tests |
| 3b | **Strips** (done 2026-12-17; `--strips`, not `--stages 2`): rips across the whole sheet, crosscuts of each strip, trims to width: three stages, because a piece narrower than its strip needs a trim; for a table saw with a crosscut sled | the stage pattern is tested on random layouts |
| 3c | **Mitered bar ends** (done 2026-12-17): each end's angle, lean and setback are read from the part's geometry (`CutPiece.start_miter`/`end_miter`, `cadder.miters`); a piece takes its long-point length, every mitered end has a cut of its own at its angle, and all cuts of a stock with miters use the kerf along the bar at the steepest angle (kerf / cos θ). Pieces are drawn with slanted ends | tests |
| 3f | **Interlocking miters** (done 2026-12-17, opt-in per stock: `BarSpec(interlock=True)`): neighbors whose faces are parallel (same angle and plane, opposite lean) share one cut and the second starts `kerf - setback` after the first one's end. A piece may lie turned half a turn about the bar's axis or end for end, which is valid only for a section that looks the same after the turn, so the project says so; the packer (`cutplan.interlock`) builds each bar piece by piece, preferring the interlocking placement. A piece counts by its mean length, the wedges nobody nests into as waste (the sums of §5 still hold). Not done: interlocking on bars already in stock, and a search beyond greedy placement with restarts | tests |
| 3e | **True outlines of sheet parts** (done 2026-12-17): a sheet part that is not a rectangle gets its silhouette from its mesh (`CutPiece.outline`, `cadder.outlines`: the faces that look along the thin axis, an interior edge counted twice, so pockets and steps do not show and holes do); pages draw the shape inside the dashed box it is cut from, the plan keeps each shape once (`PartLine.outline`) and per piece whether it lies a quarter turn from its frame, and the cutouts of the box count as waste. The box is still what is packed: **nesting shapes into each other is not done** (it needs a non-guillotine packer, and a different way to cut). | each on request |
| 3g | **Offcut feedback** (done 2026-12-17): leftovers live in an inventory file (`Project.inventory`, TOML: `[[bar]]` and `[[sheet]]` entries with the stock's name, size and count; `cadder.cutplan.inventory`), not in `on_hand` of `Project.stock` (code). A plan cuts them first and never buys them, says which it used, lists the offcuts worth keeping (each stock's `min_offcut_mm`), and writes `<assembly>.inventory.toml`, the inventory after the job: before, less what was used, plus what is kept. Planning never touches the file; `--update-inventory` writes it. A leftover sheet may be wider than it is long (its length is along the grain), so `SheetSize` no longer insists on the longer side first. Plans are chained by hand: the next job's inventory is the last one's | tests |
| 3d | The studio's cut-plan section (§6a: three endpoints, an assembly-panel section, a click on a piece selects its part) | on request |

## 11. Decisions I need from the project owner

| Question | Recommendation |
|---|---|
| A new package `cadder.cutplan` and command, or `cutlist --optimize`? | New: `cutlist` stays a fast listing, and the plan has its own options and outputs |
| Own guillotine packer, or `rectpack`'s `Guillotine*` classes? | Own (§4.2): per-piece grain, exact kerf, the cut tree |
| Grain: x of the part's output frame (§3.1)? | Yes: it reuses `print_pose`, which already means "onto the cutting sheet" |
| Default kerf 3 mm, trim 0 | Yes; both per stock in the catalog, and `--kerf` overrides |
| Rules of §6a (no I/O in the logic, JSON as the contract, errors as data) from phase 1, though the studio comes later? | Yes: retrofitting them costs more than following them, and they are also what makes the tests easy |
| Paper: A4 default, `letter` available | Yes |
| Phase 0 and 1 first (bars end to end), then sheets? | Yes: bars validate the catalog, the PDF and the command with the simpler packer |

## 12. Not in scope

* Nesting of arbitrary outlines (laser or CNC nesting, non-guillotine cuts): a different tool.
* CNC toolpaths or G-code, edge banding, veneer matching.
* Prices from vendors: the catalog holds what the project's owner types in.
* A cost optimum across suppliers or a purchasing workflow.
* The studio's cut-plan section itself (§6a only fixes the layering and the JSON it will use).
