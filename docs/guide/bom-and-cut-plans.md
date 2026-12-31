# Bills of materials, cut plans and print plates

What to buy, cut, print and drill for an assembly. All of it follows from the assembly model, so nothing is
listed by hand. Which list a part is on depends on its [kind](project-setup.md#parts).

| Command | Gives |
|---|---|
| `cadder bom [ASSEMBLY]` | Every part and how many |
| `cadder cutlist ASSEMBLY` | The pieces to cut from bars and sheets |
| `cadder cutplan ASSEMBLY` | The stock to buy and how to cut it |
| `cadder plates ASSEMBLY` | The printed parts laid out on print beds |
| `cadder drilling [NAMES]` | Drilling templates of flat boards |

All options are in the [command line reference](../reference/cli.md).

## Bill of materials

`cadder bom` lists the project's `root_assembly`, or the registered assembly you name, with its
sub-assemblies: one line per part number (IPN) with its count. It prints the list; `--format csv` or
`--format txt` writes `bom/<assembly>.csv` or `.txt` instead. The CSV's columns are `ipn, qty, name,
description, kind, material, manufacturer, mpn, supplier_url`. [cadder studio](studio.md) shows and
downloads the BOM of any selected assembly.

Reference geometry is left out.

### Names and part numbers

Every part's name, description and IPN are generated: hardware's from its fields, a project's own part's
from its registry name. State what you want otherwise in a `BomInfo`; empty fields are still generated:

```python
from cadder.naming import BomInfo

Part(..., bom=BomInfo(name="Power supply 24 V", manufacturer="...", mpn="...", supplier_url="..."))
```

- **An IPN starts with how the part is sourced:** `COTS` (any vendor's standard part), `VEND` (one maker's
  model), `CUST` (made by the project).
- **Two different parts with one IPN are an error** (`BomError`): equal numbers mean interchangeable parts.
- **A hardware class of your own** overrides `bom_name()`, `bom_description()` and `ipn_parts()`.
  `cadder.naming` has helpers that keep the spelling the same: `num`, `num_up`, `join`, `ascii_name`,
  `humanize`, `slug`, `check_ipn`.

### Sequential part numbers

By default renaming a part changes its number. A project that wants fixed, opaque numbers
(`CUST-PRN-0007`) keeps a ledger in a committed file:

```python
PROJECT = Project(..., ipn_ledger="ipn.toml")
```

`cadder ipn` prints it with its problems. `cadder ipn --sync` numbers new parts and retires those that are
no longer registered; a number is never reused. To rename a part and keep its number, rename its key in the
file. `cadder check` and `cadder bom` fail while a part has no entry.

How BOMs work and why is in their [design](../design/bom.md).

## Cut list

`cadder cutlist ASSEMBLY` lists the `CUT` and `SHEET` parts with their stock, material, length or outline
count and IPN, grouped by stock, with each stock's total length or area. It writes `cutlist/<assembly>.csv` and
`.txt`. It says what is needed, not how to cut it.

## Cut plan

`cadder cutplan ASSEMBLY` fits those pieces into the bars and sheets you can buy. Tell it what is sold, by
the name the cut list gives the stock, with the material in parentheses if you want to tell materials apart:

```python
from cadder.cutplan import BarLength, BarSpec, SheetSize, SheetSpec

STOCK = {
    "Plywood 18 mm": SheetSpec((SheetSize(2440, 1220, price=60),), kerf_mm=3, trim_mm=5, grain=True),
    "Square tube 20×20×2 (S235)": BarSpec((BarLength(3000, price=12), BarLength(6000, price=20)), interlock=True),
}
```

| Setting | Means |
|---|---|
| `kerf_mm`, `trim_mm` | What the saw takes away, and what is squared off a new bar's ends or sheet's edges |
| `price` | The cheapest stock is bought |
| `min_offcut_mm` | A larger leftover is kept, not waste |
| `grain` (sheet) | Pieces keep the direction of their grain |
| `interlock` (bar) | Mitered neighbors share a cut. Only for a section that looks the same after half a turn |

It writes into `cutplan/`:

| File | Holds |
|---|---|
| `<assembly>.pdf` | Scaled drawings with numbered pieces and cuts, saw angles of mitered ends, the order of the cuts of each sheet |
| `<assembly>.txt` | The plan as text |
| `<assembly>.csv` | What to buy |
| `<assembly>.json` | All of it as data |

- **Small layouts share a page** of the PDF, if all of the next one fits below the one before it.
- **Sheets** are cut by cuts through the whole piece, as on a table saw. [Which cuts](#cuts-that-suit-the-workshop) can be
  limited. Shaped parts are drawn in their true outline.
- **Stock with no spec** is a problem and the command exits with 1. `--default-bar` and `--default-sheet`
  give a size for a quick look.
- **The same input gives the same plan.** `--effort` searches longer, `--seed` elsewhere.

A sheet's layout is chosen for the fewest cuts, and of layouts with as many, the one whose pieces lie alike, in
identical rows and blocks, so that the saw is set anew less often.

### The order of the cuts

Make the cuts of a sheet in the order they are numbered. A piece that is cut off is cut up before the next cut of the
rest (of the two pieces a cut leaves, the smaller first), so only one piece at a time is in work.

### Cuts that suit the workshop

A 2400 mm rip is hard with a short track saw. Say what the workshop can do, once for the project:

```python
from cadder.cutplan import CuttingRules, Order

PROJECT = Project(..., cutting=CuttingRules(max_cut_mm=1400, order=Order.MIDDLE_OUT))
```

or for one plan, which comes before the project's rules:

```bash
cadder cutplan cabinet --max-cut 1400
cadder cutplan cabinet --layout crosscut-first --order middle-out
```

| Setting | Does |
|---|---|
| `max_cut_mm`, `--max-cut` | Avoids longer cuts, even if that takes another sheet. `0`: no limit, also where the project has one |
| `layout`, `--layout` | `free`: any cuts through the whole piece. `rip-first`: rip the whole sheet, crosscut each strip, trim to width. `crosscut-first`: crosscut the whole sheet into sections, rip each section, trim to length |
| `order`, `--order` | Which cut comes first, for sheets and bars. `edge`: the pieces come off one by one. `middle-out`: the cut nearest the middle, then the same with each half, so large stock gets small soon |

For 40 random jobs on 2400 × 1200 sheets, with pieces up to 1140 mm:

| | Sheets | Cuts | Longest cut |
|---|---|---|---|
| `free` | 82 | 1087 | 2400 |
| `free` with `--max-cut 1400` | 83 | 1204 | 1393 |
| `crosscut-first` | 88 | 1361 | 1200 |
| `rip-first` | 86 | 1146 | 2400 |

- **Start with `--max-cut`:** it takes the least material. `crosscut-first` always starts with the same kind of cut, and
  every section is then as wide as the sheet.
- **A piece longer than the limit** still needs a long cut. The plan makes it, marks it in the drawing and the list of
  cuts, and says so in its notes.
- **The limit is for the cuts in the plan.** To square off (`trim_mm`) the long edges of a sheet with short cuts, do it
  section by section, after the crosscuts.

`middle-out` takes the same number of sheets, and less heavy lifting. For the same jobs, the area on the saw, added up
over the cuts:

| | Cuts, `edge` → `middle-out` | Area handled |
|---|---|---|
| `free` | 1087 → 1192 | −22 % |
| `free` with `--max-cut 1400` | 1204 → 1264 | −14 % |
| `crosscut-first` | 1361 → 1361 | −23 % |

- **Measure your saw's kerf before you cut middle-out, and round it up** (`--kerf`, `kerf_mm`). The first cut leaves room
  for several pieces and the kerfs between them; if the saw takes more than the plan assumes, the last piece comes out short.
- **Bars cut middle-out are measured from the end of the piece in hand,** not of the whole bar: the drawing says
  "780 of the 1497".

### Some of the parts

Some parts are cut already, or a few came out wrong and are needed again:

```bash
cadder cutplan cabinet --part CUST-SHT-SHELF=2 --part side_panel   # only these
cadder cutplan cabinet --done CUST-SHT-SHELF=3                     # everything but these
```

- **A part is named** by its IPN or its name, as `cadder cutlist` prints them. Without a count, `--part` cuts as many
  as the assembly has, and `--done` leaves out all of them.
- `--part` may ask for more than the assembly has, for spares.
- Pieces keep the numbers they have in the full plan.
- The files are `cutplan/<assembly>-partial.*`, so the full plan's stay. `--name` gives another name.

### A plan from JSON

An agent or a script can ask for a plan as JSON, from a file or from stdin (`-`), and read it as JSON:

```bash
cadder cutplan --request request.json --json
```

```json
{
  "assembly": "cabinet",
  "parts": [{"part": "CUST-SHT-SHELF", "count": 2}, {"part": "side_panel"}],
  "stock": [{"stock": "Plywood 18 mm", "length_mm": 900, "width_mm": 800, "priority": 1}],
  "kerf_mm": 3.2,
  "cutting": {"max_cut_mm": 1400}
}
```

| Field | Same as |
|---|---|
| `assembly` | The argument; the only one that is required |
| `parts`, `done` | `--part`, `--done`: lists of `part` and, if wanted, `count`. Give one of the two |
| `name` | `--name` |
| `stock` | `--stock`: a list of `stock`, `length_mm`, `width_mm` (for a sheet) and, if wanted, `count` and `priority` |
| `buy` | `--no-buy` is `false` |
| `use_inventory` | `false`: leave the project's inventory out |
| `cutting.layout`, `cutting.max_cut_mm`, `cutting.order` | `--layout`, `--max-cut`, `--order` |
| `kerf_mm`, `seed`, `effort` | `--kerf`, `--seed`, `--effort` |
| `default_bar_mm`, `default_sheet_mm` | `--default-bar`, `--default-sheet` (a list of two sizes) |

Options given with `--request` override its fields; `--part` or `--done` replaces its whole choice of parts, and
`--stock` all of its stock. A field or a
part that is not known is an error. The plan's JSON holds the `request` it was made from, to repeat or change it.

In Python, `cadder.cutplan.plan_request(project, CutRequest(...))` does the same.

### Stock on hand

What is in the workshop changes with each job, so it is in a file, `Project(inventory="...")` or `--inventory FILE`:

```toml
[[bar]]
stock = "Square tube 20×20×2 (S235)"
length_mm = 1487.25
count = 1

[[sheet]]
stock = "Plywood 18 mm"
length_mm = 1924      # along the grain
width_mm = 700
count = 2
priority = 1          # cut first
```

For one plan only, give stock with `--stock`, in the order to use it. A sheet's size is given along the grain first, and
`*2` means two. It is used before the inventory, if that has no priority below 1, and is not taken from it:

```bash
cadder cutplan cabinet --stock "Plywood 18 mm=900x800" --stock "Plywood 18 mm=2440x600*2"
```

- **The lowest `priority` is cut first,** then the next. Stock without one comes last and is chosen from freely.
- **Each priority is filled as far as possible,** unless that means buying more or leaving more uncut.
- **Stock on hand needs no spec** in `Project.stock`: the plan then notes the kerf it assumes. It may be larger than
  any size you can buy.
- **`--no-buy`** cuts what fits the stock on hand and lists the other pieces as not cut.

A plan with an inventory also writes `cutplan/<assembly>.inventory.toml`, the inventory as it
would be afterwards; `--update-inventory` writes that over the inventory file.

How plans are made is in their [design](../design/cutplan.md).

## Print plates

`cadder plates ASSEMBLY` lays out an assembly's printed parts, in the right number, on as few beds as it
finds: `plates/<assembly>/plate_N.stl` and `parts.txt`. Parts of another material or print profile go on
plates of their own. The bed and the largest print height are the project's (`print_bed_mm`,
`print_height_mm`), or `--bed 220x220`, `--height 200`; `--gap` is the space between parts. The command
exits with 1 if a part doesn't fit the printer. For an assembly without printed parts it says so and writes nothing.

## Drilling templates

A `DrilledBoard` (`cadder.drilling`) is a flat board and its `Hole`s, taken from the project's parameters.
The same holes give the cutters that drill the board in the model, so the drawing can't differ from it.
Boards are registered in `Project.drilled_boards`:

```python
from cadder.drilling import DrilledBoard, Hole

BASEBOARD = DrilledBoard(
    name="Baseboard",
    size=(400, 300, 18),
    holes=(Hole("Feet", 20, 20, 5.5), Hole("Feet", 380, 20, 5.5, countersink_dia=11)),
)
```

`cadder drilling` writes into `drawings/`: a 1:1 template as SVG and as a PDF centered on A0, for a print
shop; A4 sheets with dimensions, for marking the holes by hand; and a table of the holes.
