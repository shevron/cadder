# Sheet metal: design rules and background

For parts cut from flat sheet (laser, plasma, water jet) and bent on a press brake. Read it before
designing or reviewing one. The `cadder:sheet-metal-expert` sub-agent reads it first.

## Which value wins

1. The owner's words in the request.
2. The project's sheet-metal rules (`Project.notes["sheet_metal"]`, usually `docs/sheet-metal.md`)
   and its decision log.
3. The shop's own bend chart or design rules, if the project has them.
4. The default rules below.
5. The rules of thumb at the end. They are not limits.

## What a project states

| Parameter | Default |
|---|---|
| Material and grade | none: must be given |
| Sheet thickness `t` | none: must be given |
| Inside bend radius `r` | none: must be given (the shop's tooling) |
| Corner radius | 5 mm |
| Gap between edges that meet | 0.1 mm |
| Relief slot: width | `t`, and at least 1 mm (round end, radius half the width) |
| Relief slot: depth past the bend's tangent line | `t` + `r` |
| Anything else: brake length, die opening, shortest flange, cutting process, finish, joining | not assumed |

A missing value with no default is a question for the owner, not a guess.

## Default rules

1. **One flat blank.** A part is one piece of one thickness that unfolds flat without overlapping
   itself. Anything welded or riveted on is its own part, and only if the project allows joining.
2. **Bends are bends.** One inside radius, the given one, on a straight bend line. The model's bend
   faces are true cylinders (in STEP too), not a row of flat facets.
3. **Free corners are rounded** to the corner radius. Not rounded: a corner on a bend line, at a
   relief, or one that meets another edge. Rounding those opens large ragged notches and stops
   edges from meeting.
4. **Edges that should meet, nearly touch:** the gap between meeting edges, and no more. Bending is
   no reason for a wider one.
   - Two panels **at an angle** meet **corner to corner**, not edge to face: each ends at the plane of
     the other's inner face. Only the corner lines on the inside of the two panels come close, the gap
     apart; outside them a `t` x `t` notch stays open. Neither edge face rests on the other panel's
     face, and they don't overlap. In section, for panels at 90 degrees:

     ```text
          ┌───┐
          │ B │
          │   │   inside
          └───┘┌──────────
      notch    │ A
      (t x t)  └──────────
     ```

   - Two panels **in one plane** meet edge to edge, the gap apart.
   - **The default gap is smaller than a brake's accuracy** (some tenths of a mm), so edges drawn that
     close may touch or collide when bent. It is what the design aims at: ask the shop what gap it can
     hold.
5. **A relief only where one is needed:** where a bend stops and the sheet's edge carries on, straight
   or turning back past the bend line. Where the edge turns away (an outside corner of the blank), the
   bend runs right to the corner and there is no relief. A flange starts and ends where its bend does;
   no flap sticks out past it.
6. **A relief is a narrow slot square to the bend line,** with a round end, of the stated width,
   reaching the stated depth past the bend's tangent line. No larger, unless there is a stated reason (say,
   stress at that spot), recorded in the decision log. Never two reliefs piled on one spot.
7. **A part standing next to a flange or wall gets as close as bending allows** when the owner wants
   no gap: check the tool can still reach.
8. **Cut-outs have dimensions in parameters** (slots, windows, holes), never magic numbers.
9. **No bought hardware or extra process** (welding, inserts, machining) unless the project allows it.

## Can it be made?

- **Flat pattern:** flanges don't collide or overlap in the blank, and the blank fits the stock and the
  cutter.
- **Bend order:** there is an order in which every bend can be made, with the punch, the die and the
  brake's beam clear of flanges bent before. A channel deeper than about its width, a closed box, or a
  short lip between two walls is a warning sign.
- **Die room:** a hole, slot or edge close to a bend line sits over the die opening and is pulled out
  of shape.
- **Flange length:** the flange is long enough to rest on both shoulders of the die.
- **Cutting:** slots and webs are wide enough for the process.
- **Assembly:** bolt heads, washers and tools reach their holes after bending.

Reject the part for sheet metal if it needs a compound curve or stretched form, has no possible bend
order, can't unfold without overlap, or needs a radius, flange or thickness the shop can't make. Say
which process or split would work.

## Rules of thumb (confirm with the shop)

Sources differ, and tooling decides.

| Item | Usual figure for mild steel, air bending |
|---|---|
| Die opening `V` | about 8 `t` |
| Inside radius that die forms | about 0.16 `V` |
| Shortest flange | about 0.7 `V`; some say 3 `t`, or 2 `t` + `r` |
| Hole or slot edge to bend tangent line | at least 2 `t` + `r` to 2.5 `t` + `r` |
| Relief width | `t` or more (the default); a narrower slot needs laser or water jet and a shop that agrees |
| Relief depth past the tangent line | more than `r`, often `t` + `r` (the default) |
| Flat length of a bend | angle (radians) x (`r` + `K` `t`), with `K` about 0.33 to 0.45 |
| Brake accuracy | some tenths of a mm and about ±1 degree: a 0.1 mm gap is a design intent, not a promise |

Stronger or harder grades need a larger radius; bending across the rolling direction cracks less.

Sources: thefabricator.com on
[minimum flange lengths](https://www.thefabricator.com/article/bending/press-brake-bending-tips-for-forming-tapered-bends-and-determining-minimum-flange-lengths),
[bend relief, holes and flanges](https://www.thefabricator.com/article/bending/design-tips-for-sheet-metal-bend-relief-small-holes-hole-distortion-near-bends-and-minimum-flange-widths)
and [die openings](https://www.thefabricator.com/thefabricator/article/bending/bending-basics-dissecting-bend-deductions-and-die-openings).
The hole-to-bend and `K` figures are general shop practice, not checked against a source.

## Looking closely

Whole-part renders hide bend ends. Cut out **each end of each bend**, and each place where edges meet, and
look at it from every side:

```bash
uv run cadder render NAME --at X,Y,Z --at X,Y,Z --size 20 --out DIR
```

- **The point** is in the part's model frame, as in its source, in mm. Repeat `--at` for each spot.
- **`--size`** is the side of the cube that is cut out. A small one shows more: 20 for a bend end or a relief,
  10 or less for a 0.1 mm gap.
- **The pictures** are `DIR/inspect/NAME_at_X_Y_Z_VIEW.png`, seven views of each spot. `DIR` is a new folder
  from `mktemp -d`, outside the project.
- **The outer faces of a close-up** may be where the cube cut the part, not edges of the sheet.
