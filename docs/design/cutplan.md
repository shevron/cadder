# Cut plans

`cadder cutplan` says how much stock to buy and how to cut it: which piece comes from which bar or
sheet, in what order, and where the saw goes (C19). Code: `cadder.cutplan`, on the pieces that
`cadder.cutlist` lists. The cut list stays a cheap listing with no optimization.

## Layers

```
command line · JSON · Python ─► CutRequest ─► plan_request() ─┐
                                                             │
cut_list(model), the parts asked for ─┐                      │
Project.stock ────────────────────────┼─► plan() ◄───────────┘
inventory ────────────────────────────┘     │
                                            └─► CutPlan ─► text · CSV · JSON · PDF
```

| Module | Does |
|---|---|
| `request` | What is asked, as data that converts from and to JSON (`CutRequest`) |
| `service` | `plan_request`: looks up the request's assembly, parts and stock in the project, and has them planned |
| `spec` | The stock catalog: sizes sold, kerf, trim, grain, prices (`BarSpec`, `SheetSpec`) |
| `inventory` | The file of the stock on hand |
| `on_hand` | The stock on hand as the planners take it: board by board, in tiers by priority |
| `bars`, `interlock`, `sheets` | The packers |
| `plan`, `plan_bars`, `plan_sheets`, `model` | Rows and catalog in, a `CutPlan` of plain frozen data out |
| `report`, `draw` | The plan as text, CSV, data and PDF |

- **Every interface makes a request.** The command line only turns its options into a `CutRequest`, so a web page or an
  agent that sends one gets the same plan. The plan's JSON holds the request.
- **A wrong request is an error, not a guess:** an unknown field or part raises `RequestError` with the names like it.
- **A piece's number is its row on the assembly's whole cut list,** so the drawings of a partial plan agree with the full
  one's.
- **The logic does no I/O,** but for `service`, which reads the project's inventory if it is not given one. Every output is a function of the plan that returns text, bytes or a dict;
  only the writers and the command line touch files. A web page can use the same functions.
- **The JSON is a contract** (`plan_dict`, with a `schema` number): it holds all that is needed to draw
  a board.
- **Problems are data.** Stock with no spec or a piece that fits nothing is in `CutPlan.problems`, with
  the rest still planned; the command then exits 1. Nothing is guessed for stock to buy. `CutPlan.uncut` lists
  every piece asked for that is on no board, so nothing is lost; with `buy=False` that is an answer, not a problem.
- **The same input gives the same plan.** The search is seeded, and `effort` counts restarts, not
  seconds, or the plan would depend on the machine.

Lengths are whole units of 0.01 mm inside the packers, so no comparison needs a tolerance.

## Bars

A piece takes its length plus one kerf, and a bar holds its usable length plus one kerf, since the last
cut may not exist. Up to 12 pieces are packed exactly by branch and bound; more by first-fit and best-fit
decreasing with seeded restarts, improved by moves and swaps.

**Miters.** The angles of a bar's ends are read from the part's mesh (`cadder.miters`). With
`BarSpec(interlock=True)` neighbors with parallel faces share one cut and nest into each other. What a
piece takes then depends on its neighbor, so sizes no longer add up and `interlock` has a packer of its
own.

## Sheets

Pieces are cut by **guillotine cuts** only: each cut goes right through the piece of sheet it divides,
as on a table saw or a track saw. A layout is cut with as few cuts as it can be (`cut_tree`), after as few
cuts longer than `max_cut_mm` as it can be: the offcuts are what differ, as a cut across a margin splits it in
two. The search remembers what each part of a sheet takes, and where the pieces along a cut reach it from one
side or the other all the way, so that no offcut lies across it, it makes that cut without trying others. In
stages the count is made within their order; `middle-out` fixes each cut instead, whatever that takes.

The same gives the order of the cuts: of the two pieces
a cut leaves, the smaller is cut up entirely before the larger, so one piece at a time is in work and the large
stock waits. Pieces cut alike then follow each other, so the saw's setting is often used again; the order never
leaves a half-cut piece to save a change of setting. Of cuts that are as good, rips and crosscuts alternate, the
first cut of a sheet being a rip, and a cut that trims all the pieces on a piece of sheet at once comes first (not
in stages or `middle-out`).

The layouts to choose from are made by placing the pieces in many orders: nearly sorted by size, and fully
shuffled, which finds rows and blocks that are alike. Fewer cuts can leave
no sheet that fits a cheaper size, which the search does not know, so where a cheaper size is on sale the sheets
are also packed without the shuffled orders, and the cheaper result is taken.

`CuttingRules` limit it further, for the project (`Project.cutting`) or a request:

- **`layout`:** `rip-first` cuts in three stages: rips over the whole sheet, then crosscuts, then trims. `crosscut-first` is
  the same packer with the axes swapped.
- **`max_cut_mm`:** the longest cut the saw can make. Of the cuts possible at a step, one within the limit is made first,
  which shortens the others; the search also tries layouts in stages, which avoid long cuts best. It is not
  absolute: a piece longer than the limit is still cut, and its cut is marked (`SheetCut.too_long`).
- **`order`:** with `middle-out`, the cut made first is the one that leaves the smaller larger half, so large stock is
  divided early. In stages it only reorders the cuts of a stage; without, it may cross either side, which can take a few
  more cuts. Bars are reordered the same way, with the pieces where they were. Each cut names the piece it divides
  (`SheetCut.region`, `Cut.piece_start_mm`), as that is what there is to measure from. It relies on the kerf: a first
  cut leaves room for several kerfs.

- **Why not `rectpack`,** which lays out print plates: it can't keep one piece from turning, and has no
  kerf or cut tree.
- **Kerf:** every piece and the sheet are made one kerf larger, so pieces tile without gaps.
- **Grain** runs along x of a part's output frame, the frame that `print_pose` turns onto the sheet.
- **Shape:** a piece is packed as its rectangle and drawn in its true outline (`cadder.outlines`).

## What is a good plan

In order:

1. the least left uncut (only without buying, or for pieces that no stock holds)
2. the fewest cuts longer than `max_cut_mm`
3. the lowest cost, by price, else by the amount bought
4. the most cut from the stock on hand, by priority
5. the fewest boards, then the fewest cuts
6. with `middle-out`, the least material handled: the area on the saw, added up over the cuts
7. the free space gathered into large offcuts
8. alike cuts: the fewest different ones (direction, size of the piece cut, where), then the fewest changes of the
   saw's setting from one cut to the next. Pieces then lie in identical rows and blocks, not staggered

**Stock on hand** is filled one priority after the other, in several ways that leave different pieces. For each the
cheapest stock for the rest is found, as what is left decides how much to buy: filling a leftover best can leave
pieces that need one more sheet. So a way that packs all stock at once is always among them. A bar is filled exactly
(a subset sum); sheets by many shuffled orders, as which pieces are chosen matters more than where they go.

Everything adds up exactly: bought = pieces + kerf + kept offcuts + waste.

Stock that is *sold* is in the project's code; what is on hand changes with each job, so it is in a file,
and only `--update-inventory` changes it. Stock given in a request is for that plan only: it is not taken from the file,
even if the file has the same size.

## Not in scope

Nesting of free outlines, toolpaths, edge banding, vendors' prices.

## Open proposals

- [The cut plan in the studio](../rfc/cutplan-studio.md)
