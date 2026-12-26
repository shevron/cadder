# RFC: cut plan requests: chosen parts, stock on hand and the way of cutting

| | |
|---|---|
| **State** | **IMPLEMENTED** |
| **Version** | 1.1 |
| **Created** | 2026-12-26 |
| **Updated** | 2026-12-26 |
| **Decisions** | C19 ([`decisions.md`](../../decisions.md)) |
| **Design** | [`design/cutplan.md`](../../design/cutplan.md) |

> An archived record: it says what was proposed and learned, not how cadder works now.

## Problem

`cadder cutplan` plans a whole assembly, for a shop that can make any cut. Real jobs differ:

1. **Only some parts are needed:** the rest is cut already, or a few came out wrong.
2. **There is stock to use up,** in an order of preference: this 800 × 900 leftover first, then full sheets.
3. **Not every cut is practical.** With a 1.5 m track saw and a small table saw, a 2400 mm rip is hard. Crosscutting
   the sheet first keeps every cut within its 1200 mm width.
4. **Large pieces are hard to handle,** so it helps to halve the stock first and work outwards.

A person at the command line, an agent in a session and later the studio should all be able to ask for this.

### What the planner does today

Tried on the current code:

| Case | Today |
|---|---|
| A 900 × 800 leftover, four 600 × 400 pieces and two 1000 × 500 | One small piece is cut from the leftover, though two fit, with one new sheet either way |
| 40 random jobs with that leftover | It is filled to 70 % on average; at least 88 % was possible with no more new sheets |
| A piece that fits the leftover, but no size that is sold | Refused: "larger than the largest sheet" |
| A leftover that holds every piece, of stock with no spec | Refused: "no stock defined" |

The order of leftovers can't be given, and a plan of some parts would overwrite the files of the full plan.

## Proposal

### 1. One request, one implementation

A `CutRequest` holds everything that is asked, as frozen data that converts from and to JSON.
One function plans it, and every interface only builds a request:

```
command line flags ─┐
JSON file or stdin ─┼─► CutRequest ─► plan_request(project, request) ─► CutPlan ─► text · CSV · JSON · PDF
Python, the studio ─┘
```

```json
{
  "assembly": "cabinet",
  "parts": [{"part": "CUST-SHELF", "count": 2}, {"part": "Side panel"}],
  "stock": [
    {"stock": "Plywood 20 mm (birch)", "length_mm": 900, "width_mm": 800, "priority": 1},
    {"stock": "Plywood 20 mm (birch)", "length_mm": 2400, "width_mm": 600, "count": 2, "priority": 2}
  ],
  "use_inventory": true,
  "buy": true,
  "cutting": {"layout": "crosscut-first", "max_cut_mm": 1400, "order": "middle-out"}
}
```

Every field but `assembly` is optional; `{"assembly": "cabinet"}` is today's plan. The remaining options of today
(`kerf_mm`, `seed`, `effort`, the default sizes) are fields too.

- **A wrong request is an error:** an unknown field, part or stock is refused, naming the closest matches. A request that
  is right but can't be met in full is still a plan with `problems`, as now.
- **The plan's JSON includes the request** with its defaults filled in, so a plan can be repeated or changed.
- **"API" here is Python and JSON.** `cadder cutplan --request - --json` is enough for an agent. HTTP comes with
  the studio, which would `POST` the same JSON instead of the query in [its RFC](../cutplan-studio.md).

### 2. Which parts

| Command line | JSON | Means |
|---|---|---|
| `--part CUST-SHELF=2` | `parts` | Cut only these. No count: as many as the assembly has |
| `--done "Side panel=3"` | `done` | Cut everything but these. No count: all of them |

- A part is named by its IPN (`cadder bom`) or its name (`cadder cutlist`, which gets an IPN column). If an IPN
  covers two lengths, the name is needed.
- `parts` may ask for more than the assembly has, for spares. `done` may not.
- Pieces keep the numbers of the full plan, so old and new drawings agree.
- A partial plan writes `<assembly>-partial.*`, or the name given with `--name`. The full plan's files stay.

### 3. Stock on hand, in order

`priority` is a whole number, and the lowest is cut first. It works in a request and in the inventory file. Stock
without one comes after the stock with one, and is chosen from freely. Stock to buy always comes last.

`--stock "Plywood 20 mm (birch)=900x800"` adds a piece for this plan only, before the inventory, in the order
given. For a sheet the first number is **along the grain**; `*2` at the end means two.

- **Each priority is filled as far as possible** before the next one is used, unless that means buying more.
- **Stock on hand needs no spec** (the plan then notes the kerf it assumes), and may hold pieces that no size on sale can.
- **`--no-buy`** plans only what fits the stock on hand. The other pieces are listed as `uncut`, which is an answer
  and not a problem.

### 4. How to cut

| Setting | Values |
|---|---|
| `layout` | `free` (today's default); `rip-first` (today's `--strips`); **`crosscut-first`**: crosscut the whole sheet into sections, rip each section, trim to length |
| `max_cut_mm` | The longest cut the saw can make. None by default |
| `order` | `edge` (today's); **`middle-out`**: of the cuts possible at each step, the one nearest the middle |

`layout` decides where the pieces go, `order` only which cut comes first. Bars have only `order`.

These describe a workshop, so a project can set them once, as `Project.cutting`, and a request overrides them.

**The cost,** for 40 random jobs on 2400 × 1200 sheets (pieces up to 1140 mm, free to turn), from a trial of the
packers:

| | Sheets | Cuts | Longest cut | Cuts over 1400 mm |
|---|---|---|---|---|
| `free` | 82 | 1087 | 2400 | 159 |
| `free`, with the order of cuts avoiding long ones | 82 | 1238 | 2385 | 43 |
| `rip-first` | 86 | 1146 | 2400 | 247 |
| `crosscut-first` | 88 | 1361 | **1200** | **0** |

As built, the search also looks for layouts without long cuts: `free` with `max_cut_mm` 1400 then takes 83 sheets and
1204 cuts, none longer than 1393 mm. `middle-out` with `free` takes no more sheets, 10 % more cuts and 22 % less handling.

So crosscutting first costs about 7 % more sheets and 25 % more cuts, and removes the long cuts. `middle-out` on top
of it adds no cuts, and lowers the area of material handled, summed over the cuts, by 23 %.

- **A piece longer than `max_cut_mm` may force a longer cut.** The plan makes as few as it can, marks them in every
  output and says so in `notes`.
- **Middle-out relies on the kerf.** A first cut through the middle leaves room for several pieces and their kerfs, so
  if the real kerf is larger than `kerf_mm`, the last piece comes out short by the difference. The guide will say to
  measure the kerf and round it up.

### 5. What is a good plan

In order (new in bold):

1. **the fewest cuts longer than `max_cut_mm`**
2. the lowest cost
3. **the most area (or length) cut from stock on hand, by priority**
4. the fewest boards, then the fewest cuts
5. **with `middle-out`, the least material handled**
6. the free space gathered into large offcuts

The same request still gives the same plan.

### 6. Changes in the code

| Module | Change |
|---|---|
| `request` (new) | `CutRequest`, `CuttingRules`, JSON in and out, validation |
| `service` (new) | `plan_request`: resolves the parts, stock and defaults, and calls the planner |
| `plan` | Split into `plan_bars` and `plan_sheets`; both take one ordered list of stock, on hand or for sale |
| `sheets` | Fills given sheets by priority and returns what doesn't fit; `crosscut-first` is `rip-first` with the axes swapped; the order of cuts becomes a rule of its own |
| `bars` | The same filling; `Cut` gets the length of bar it divides, to measure from |
| `report`, `draw` | Name, `uncut`, long cuts marked; the JSON's `schema` becomes 2 |
| `cli` | Flags make a request; flags override `--request` |

### 7. Order of work

Each step is useful alone, and is one pull request with its tests, guide and reference:

1. The request, choosing parts, `--request`, the split of `plan`
2. Stock by priority, `--no-buy`, stock without a spec
3. `crosscut-first` and `max_cut_mm`
4. `middle-out`, for sheets and bars

## Not in scope

The studio's page; what each saw can do (one limit covers all); grouping cuts by fence setting; recording which parts
are cut (`done` is given each time).

## Decided on acceptance

1. **Cost comes before using up leftovers.** A leftover is filled as far as possible, but never at the price of
   another new sheet.
2. **`max_cut_mm` comes before cost, but is not absolute.** It may cost a sheet; where a piece makes a long cut
   unavoidable, the plan is made and says so.
3. **`on_hand` goes from `SheetSize` and `BarLength`** (step 2). The inventory and the request cover it, and a plan
   can't update it. Projects that use it must move those lines.
4. **`--strips` becomes `--layout rip-first`** (step 3), without keeping the old name: one setting is clearer than
   two that exclude each other.
