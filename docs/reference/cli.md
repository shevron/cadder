<!-- Written by `make cli-reference` from the help of the commands: change it there. -->

# Command line

`cadder COMMAND` in a project's repository, or `cadder --project package.module:PROJECT COMMAND` from
elsewhere. Without `--project` it uses `[tool.cadder] project` in the nearest `pyproject.toml`.
`cadder COMMAND --help` shows what is on this page.

A project can add commands of its own (`Project.commands`). Output folders are the defaults; a project can
change them (`Project.outputs`), and most commands take `--out`.

| Command | What it does |
|---|---|
| [`check`](#check) | Run the design checks and print the project's key numbers. |
| [`stl`](#stl) | Export the printed parts to STL, into stl/. |
| [`step`](#step) | Export parts and assemblies to STEP, into step/. |
| [`export`](#export) | Export parts and assemblies in one or more formats, into export/. |
| [`render`](#render) | Render parts and assemblies to PNG, into renders/. |
| [`part`](#part) | Show a part's print profile, material and FEM properties. |
| [`fem`](#fem) | FEM check of parts, bonded checks and assembly checks (needs the fem extra and `fem-setup`). |
| [`fem-status`](#fem-status) | Show the FEM state of every part and bonded check; stale verdicts are flagged. |
| [`fem-summary`](#fem-summary) | Show one line per check from its recorded result. Runs nothing. |
| [`fem-setup`](#fem-setup) | Install CalculiX (conda-forge's build) for the FEM checks and show the tools they use (needs no project). |
| [`diff`](#diff) | Show the parts added, removed or changed between two git revisions. |
| [`plates`](#plates) | Lay out an assembly's printed parts on print beds: one STL per plate and parts.txt. |
| [`cutlist`](#cutlist) | List an assembly's parts cut from stock and sheet, grouped by stock with each one's total. |
| [`cutplan`](#cutplan) | Plan how to cut an assembly's parts from stock: what to buy and how to cut it. |
| [`bom`](#bom) | List an assembly's parts and how many of each (bill of materials), sub-assemblies included. |
| [`docs`](#docs) | Build the project's booklet from Markdown: HTML and PDF (needs the docs extra). |
| [`ipn`](#ipn) | Show the project's IPN ledger (sequential part numbers for its own parts), or update it. |
| [`studio`](#studio) | Browse the project's assemblies and parts in 3D (cadder studio; needs the studio extra). |
| [`freecad`](#freecad) | Build the project's FreeCAD assemblies into freecad/\<name\>.FCStd (needs FreeCAD 1.x for the build step). |
| [`drilling`](#drilling) | Write drilling templates of the project's boards (Project.drilled_boards), into drawings/. |
| [`all`](#all) | Run check, stl, drilling, the project's extra outputs and render. |
| [`help`](#help) | Print cadder's guide, by topic and section (needs no project). |
| [`init`](#init) | Start a new cadder project: package, example part and assembly, tests, Makefile, docs. |
| [`photo`](#photo) | Measure parts from photos: target, check, rectify, crop, edges, holes, overlay. |

## `check`

```text
cadder check [OPTIONS]
```

Run the design checks and print the project's key numbers.

## `stl`

```text
cadder stl [OPTIONS] [names]...
```

Export the printed parts to STL, into stl/.

| Argument or option | What it does | Default |
|---|---|---|
| `names...` | Part names (default: all). |  |
| `--out <path>` | Output folder. |  |

## `step`

```text
cadder step [OPTIONS] [names]...
```

Export parts and assemblies to STEP, into step/.

The files have exact surfaces, names, face colors and placements, and one shape per distinct part. A name that is both a part and an assembly gives NAME.step and NAME_assembly.step. With --no-reference the assembly goes into NAME-no-reference.step without walls, floors and other reference geometry.

| Argument or option | What it does | Default |
|---|---|---|
| `names...` | Part or assembly names (default: the assemblies and the made parts). |  |
| `--out <path>` | Output folder. |  |
| `--print-frame`, `--no-print-frame` | Export parts as they are printed (default: their model frame). |  |
| `--reference`, `--no-reference` | Include reference geometry in assemblies. | on |

## `export`

```text
cadder export [OPTIONS] [names]...
```

Export parts and assemblies in one or more formats, into export/.

Without names, everything is written in those of the formats that fit it: an STL only for printed parts. A part given by name is written in any format a part has. These are the files of the studio's Download menu.

| Argument or option | What it does | Default |
|---|---|---|
| `names...` | Part or assembly names (default: the assemblies and the made parts). |  |
| `--format <str>` | Formats, separated by commas: stl, step, step-no-reference and bom (last two for assemblies only). |  |
| `--out <path>` | Output folder. |  |

## `render`

```text
cadder render [OPTIONS] [names]...
```

Render parts and assemblies to PNG, into renders/.

| Argument or option | What it does | Default |
|---|---|---|
| `names...` | Part or assembly names (default: all). |  |
| `--out <path>` | Output folder. |  |
| `--inspect`, `--no-inspect` | Render all views (iso, rear iso, front, rear, left, right, top) to renders/inspect/. |  |
| `--at X,Y,Z` | Close-ups of the spot round this point of one part or assembly (mm, in its model frame), cut out and with its edges drawn, in all views to renders/inspect/. Repeat it for more spots. |  |
| `--size <float>` | Side of the cube that --at shows, in mm (default: 30). |  |
| `--transparent` | No background. |  |
| `--crop` | Cut the pictures down to what they show, and a small margin. |  |
| `--scale <float range>` | Size of the pictures: 1 is 1600 x 1200 pixels before --crop. | `1` |

## `part`

```text
cadder part [OPTIONS] [name]
```

Show a part's print profile, material and FEM properties.

| Argument or option | What it does | Default |
|---|---|---|
| `name` | Part name, or bonded check name. |  |
| `--list` | List all parts and bonded checks. |  |
| `--json` | Print as JSON. |  |
| `--stl <path>` | Write the part (analysis frame) to this STL file. |  |

## `fem`

```text
cadder fem [OPTIONS] [names]...
```

FEM check of parts, bonded checks and assembly checks (needs the fem extra and `fem-setup`).

Exits with 1 unless all pass or are marginal. Ends each part with its summary. The results are in fem/results/, with the solver log in run.log of each check's folder; the verdicts are in fem/verdicts.toml.

Guide: [`fem.md`](../guide/fem.md).

| Argument or option | What it does | Default |
|---|---|---|
| `names...` | Part names, bonded check names, or assembly check names (judged from the members' recorded results; checks whose members were all just checked are included). |  |
| `--stale` | Check every part and bonded check with no result or an out-of-date one: one process each, all at once, held back by the memory pool. Ends with their summaries. With --out DIR, each check's result goes to DIR/NAME (as for one part); with --no-record, no verdict is recorded. |  |
| `--changed-since REV` | Like --stale, for the parts whose geometry changed since git revision REV (and the bonded checks with such a member); with --stale, both. |  |
| `--size <float>` | Element size near loads in mm (default by size). |  |
| `--refine <auto\|always\|never>` | Solve a finer second mesh: only near a limit, always, or never. | `auto` |
| `--uniform`, `--no-uniform` | Same element size everywhere. |  |
| `--solver <str>` | CalculiX solver (default: SPOOLES). |  |
| `--viz`, `--no-viz` | Also write pictures and .vtu files. |  |
| `--ccx-timeout <float range>` | CPU seconds (all threads) one CalculiX run may take; 0: no limit. Default: from the mesh size, and on the fine mesh from how long the coarse mesh's runs took. |  |
| `--no-record` | Diagnostic run: leave the verdicts file alone (use --out to keep results apart). |  |
| `--verbose` | Also print the solver log (it is always in \<result\>/run.log). |  |
| `--quick` | Not a verdict: a coarse single mesh (sizes x1.75 unless --size), no pictures, nothing recorded, results in \<results\>/_quick. For iterating on a design. |  |
| `--bypass-quick-run` | Run the official check although the stored quick run of the same inputs failed (a failed sanity check or a solver error), which otherwise refuses it. |  |
| `--out <path>` | Output folder. |  |

## `fem-status`

```text
cadder fem-status [OPTIONS]
```

Show the FEM state of every part and bonded check; stale verdicts are flagged.

Guide: [`fem.md`](../guide/fem.md).

| Argument or option | What it does | Default |
|---|---|---|
| `--no-geometry` | Skip the geometry hash (spec changes only). |  |

## `fem-summary`

```text
cadder fem-summary [OPTIONS] [names]...
```

Show one line per check from its recorded result. Runs nothing.

The line has the verdict, whether it is fresh or stale, the governing criterion, what changed since the previous run and what to doubt.

Guide: [`fem.md`](../guide/fem.md).

| Argument or option | What it does | Default |
|---|---|---|
| `names...` | Part or bonded check names (default: all). |  |
| `--stale` | Only checks with no result or an out-of-date one. |  |
| `--all` | Every checkable part and bonded check (the default). |  |
| `--json` | JSON: one object per check. |  |
| `--no-geometry` | Skip the geometry hash (spec changes only). |  |
| `--out <path>` | Output folder. |  |

## `fem-setup`

```text
cadder fem-setup [OPTIONS]
```

Install CalculiX (conda-forge's build) for the FEM checks and show the tools they use (needs no project).

Guide: [`fem.md`](../guide/fem.md).

| Argument or option | What it does | Default |
|---|---|---|
| `--force`, `--no-force` | Reinstall CalculiX even if it is installed. |  |

## `diff`

```text
cadder diff [OPTIONS] [rev_a] [rev_b]
```

Show the parts added, removed or changed between two git revisions.

Guide: [`diff.md`](../guide/diff.md).

| Argument or option | What it does | Default |
|---|---|---|
| `rev_a` | Base revision. | `HEAD` |
| `rev_b` | Revision to compare (default: working tree). | `WORKTREE` |
| `--all` | Also list unchanged parts. |  |
| `--json` | Print the comparison as JSON. |  |
| `--open` | Open the HTML report in the browser. |  |
| `--serve` | Serve the report on localhost. |  |
| `--port <int>` | Port for --serve. | `8765` |
| `--no-html` | Skip the HTML report. |  |
| `--out <path>` | Output folder. |  |

## `plates`

```text
cadder plates [OPTIONS] {assembly}
```

Lay out an assembly's printed parts on print beds: one STL per plate and parts.txt.

Each material and print profile gets plates of its own. The files go into plates/\<assembly\>/. Exits with 1 if a part doesn't fit the printer. Writes nothing for an assembly without printed parts.

Guide: [`bom-and-cut-plans.md`](../guide/bom-and-cut-plans.md).

| Argument or option | What it does | Default |
|---|---|---|
| `assembly` | The assembly whose printed parts to lay out. |  |
| `--bed <str>` | Bed size WIDTHxDEPTH in mm (default: the project's). |  |
| `--height <float>` | Largest print height in mm (default: the project's). |  |
| `--gap <float>` | Space between parts (mm). | `5` |
| `--out <path>` | Output folder. |  |

## `cutlist`

```text
cadder cutlist [OPTIONS] {assembly}
```

List an assembly's parts cut from stock and sheet, grouped by stock with each one's total.

Printed, and written to cutlist/\<assembly\>.csv and .txt.

Guide: [`bom-and-cut-plans.md`](../guide/bom-and-cut-plans.md).

| Argument or option | What it does | Default |
|---|---|---|
| `assembly` | The assembly whose cut parts to list. |  |
| `--out <path>` | Output folder. |  |

## `cutplan`

```text
cadder cutplan [OPTIONS] [assembly]
```

Plan how to cut an assembly's parts from stock: what to buy and how to cut it.

Bars cut to length and rectangles cut from sheet (by cuts through the whole sheet, in an order the plan gives). Writes \<assembly\>.pdf (drawings to print), .txt, .csv (what to buy) and .json into cutplan/. --part and --done plan some of the parts, into \<assembly\>-partial.\*. The stock a project buys is in Project.stock; leftovers from earlier jobs are in its inventory file, which the plan cuts first, by priority; --stock adds more for one plan. With an inventory, \<assembly\>.inventory.toml is the inventory after the plan (--update-inventory writes it over the inventory file). Exits with 1 if some part could not be planned.

Guide: [`bom-and-cut-plans.md`](../guide/bom-and-cut-plans.md).

| Argument or option | What it does | Default |
|---|---|---|
| `assembly` | The assembly whose cut parts to plan (optional with --request). |  |
| `--part PART[=COUNT]` | Cut only this part, by IPN or name (repeat for more; no count: all the assembly has). |  |
| `--done PART[=COUNT]` | Leave out this part, which is cut already (repeat for more). |  |
| `--request FILE` | Read the request from a JSON file (-: stdin); other options override it. |  |
| `--name <str>` | Name of the plan and its files (default: ASSEMBLY, or ASSEMBLY-partial for some parts). |  |
| `--out <path>` | Output folder. |  |
| `--paper <str>` | Paper of the PDF: a4, a3 or letter (landscape). | `a4` |
| `--kerf <float>` | The saw's kerf in mm, for all stock (default: each stock's). |  |
| `--seed <int>` | Seed of the search: the same seed gives the same plan (default: 0). |  |
| `--effort <int>` | Restarts of the search (more: slower, maybe fewer bars; default: 100). |  |
| `--default-bar <float>` | Length (mm) of bars for stock that Project.stock does not list. |  |
| `--default-sheet <str>` | Size (LENGTHxWIDTH, mm) of sheets for stock that Project.stock does not list. |  |
| `--layout LAYOUT` | How sheets are cut: free (any cuts through the whole piece), rip-first (rip the whole sheet, crosscut each strip, trim) or crosscut-first (crosscut the whole sheet, rip each section, trim) (default: Project.cutting, or free). |  |
| `--order ORDER` | Which cut of a sheet or bar comes first: edge (the pieces come off one by one) or middle-out (halve it, then each half) (default: Project.cutting, or edge). |  |
| `--max-cut <float>` | The longest cut of a sheet (mm) the saw can make; 0: any (default: Project.cutting). |  |
| `--stock STOCK=SIZE[*COUNT]` | Stock on hand for this plan, cut first and in the order given: 'Plywood 18 mm=900x800' (along the grain first), or a bar's length (repeat for more). |  |
| `--buy`, `--no-buy` | Buy what the stock on hand doesn't hold, or list those pieces as not cut. |  |
| `--inventory <path>` | Leftover stock to cut first (default: Project.inventory). |  |
| `--update-inventory`, `--no-update-inventory` | Write the inventory as it is after this plan (less what it uses, plus the offcuts it keeps). |  |
| `--json` | Print the plan as JSON and write nothing. |  |

## `bom`

```text
cadder bom [OPTIONS] [assembly]
```

List an assembly's parts and how many of each (bill of materials), sub-assemblies included.

Printed; with --format written to bom/\<assembly\>.csv or .txt instead.

Guide: [`bom-and-cut-plans.md`](../guide/bom-and-cut-plans.md).

| Argument or option | What it does | Default |
|---|---|---|
| `assembly` | The assembly to list; none: the project's root. |  |
| `--format <list[csv\|txt]>` | Write a file (csv, txt; repeat for both), not print. |  |
| `--out <path>` | Output folder. |  |

## `docs`

```text
cadder docs [OPTIONS] [source]
```

Build the project's booklet from Markdown: HTML and PDF (needs the docs extra).

Writes index.html and \<project\>.pdf into build/docs/.

Guide: [`booklet.md`](../guide/booklet.md).

| Argument or option | What it does | Default |
|---|---|---|
| `source` | The booklet's Markdown folder (default: [tool.cadder.docs] source, booklet/). |  |
| `--format <list[html\|pdf]>` | What to build (default: both). |  |
| `--out <path>` | Output folder. |  |
| `--strict`, `--no-strict` | Fail on a warning. |  |

## `ipn`

```text
cadder ipn [OPTIONS]
```

Show the project's IPN ledger (sequential part numbers for its own parts), or update it.

Needs ``ipn_ledger`` in the project; without it IPNs come from the parts' names.

Guide: [`bom-and-cut-plans.md`](../guide/bom-and-cut-plans.md).

| Argument or option | What it does | Default |
|---|---|---|
| `--sync` | Number the new parts and retire the ones that are gone. |  |

## `studio`

```text
cadder studio [OPTIONS]
```

Browse the project's assemblies and parts in 3D (cadder studio; needs the studio extra).

Guide: [`studio.md`](../guide/studio.md).

| Argument or option | What it does | Default |
|---|---|---|
| `--port <int>` | Port on 127.0.0.1. | `8766` |
| `--open`, `--no-open` | Open it in the browser. | on |

## `freecad`

```text
cadder freecad [OPTIONS] [names]...
```

Build the project's FreeCAD assemblies into freecad/\<name\>.FCStd (needs FreeCAD 1.x for the build step).

Guide: [`freecad.md`](../guide/freecad.md).

| Argument or option | What it does | Default |
|---|---|---|
| `names...` | FreeCAD assembly names (default: all). |  |
| `--export-only` | Write STLs and manifest, skip FreeCAD. |  |
| `--out <path>` | Output folder. |  |

## `drilling`

```text
cadder drilling [OPTIONS] [names]...
```

Write drilling templates of the project's boards (Project.drilled_boards), into drawings/.

A 1:1 template as SVG and as a PDF centered on A0, A4 dimension sheets and a hole table.

Guide: [`bom-and-cut-plans.md`](../guide/bom-and-cut-plans.md).

| Argument or option | What it does | Default |
|---|---|---|
| `names...` | Board names (default: all). |  |
| `--out <path>` | Output folder. |  |

## `all`

```text
cadder all [OPTIONS]
```

Run check, stl, drilling, the project's extra outputs and render.

## `help`

```text
cadder help [OPTIONS] [topic] [section]...
```

Print cadder's guide, by topic and section (needs no project).

Part of a name is enough, in any case. For the options of a command, use `cadder COMMAND --help`; for a project's own booklet, `cadder docs`.

| Argument or option | What it does | Default |
|---|---|---|
| `topic` | A topic (default: list them), such as fem. |  |
| `section...` | A section of it (default: list them), such as supports. |  |
| `--all` | Print the text of the sections inside it too. |  |

## `init`

```text
cadder init [OPTIONS] {path}
```

Start a new cadder project: package, example part and assembly, tests, Makefile, docs.

Guide: [`getting-started.md`](../guide/getting-started.md).

| Argument or option | What it does | Default |
|---|---|---|
| `path` | Folder of the new project (missing or empty). |  |
| `--name <str>` | Python package name (default: the folder's name). |  |
| `--cadder-path <path>` | A cadder checkout to install editable (default: cadder from GitHub). |  |

## `photo`

```text
cadder photo [OPTIONS] COMMAND [ARGS]...
```

Measure parts from photos: target, check, rectify, crop, edges, holes, overlay.

Guide: [`photo.md`](../guide/photo.md).

### `photo info`

```text
cadder photo info [OPTIONS] {photos}...
```

Size and camera data (EXIF focal length, zoom, focal length in pixels) of photos.

| Argument or option | What it does | Default |
|---|---|---|
| `photos...` |  |  |
| `--json` | Print JSON. |  |

### `photo convert`

```text
cadder photo convert [OPTIONS] {photos}...
```

Convert photos (e.g. HEIC) to upright JPEGs, keeping EXIF.

| Argument or option | What it does | Default |
|---|---|---|
| `photos...` |  |  |
| `--out <path>` | Output folder (default: next to each). |  |

### `photo target`

```text
cadder photo target [OPTIONS] [out]
```

Write a printable ChArUco target (print at 100 %, then measure 10 squares).

By default the middle is a plain white field for the part (a dark part's edges vanish over black squares); the corners around it are enough to rectify.

| Argument or option | What it does | Default |
|---|---|---|
| `out` | PDF to write. | `charuco-target.pdf` |
| `--squares <str>` | Squares along x and y, e.g. 12x17. | `12x17` |
| `--square <float>` | Square size, mm. | `15.0` |
| `--marker <float>` | Marker size, mm. | `11.0` |
| `--paper <str>` | A4, LETTER or A3. | `A4` |
| `--field <str>` | White field for the part: squares x0,y0,x1,y1, or 'none'. | `3,4,9,13` |

### `photo rectify`

```text
cadder photo rectify [OPTIONS] {photo}
```

Find the target, solve the camera pose and write a square-on image in mm (+ sidecar).

Writes PHOTO.rect.png and PHOTO.rect.json, or PHOTO.h\<H\>.rect.\* with --height H. With --region, the pose comes from the target corners nearest the region (curled paper).

| Argument or option | What it does | Default |
|---|---|---|
| `photo` |  |  |
| `--square <float>` | Printed square size as measured, mm (default: nominal). |  |
| `--squares <str>` | Board squares, e.g. 12x17. | `12x17` |
| `--nominal-square <float>` | Board's nominal square, mm. | `15.0` |
| `--nominal-marker <float>` | Board's nominal marker, mm. | `11.0` |
| `--height <float>` | Rectify the plane this far above the paper, mm. | `0.0` |
| `--region <str>` | x0,y0,x1,y1 in target mm (default: whole board). |  |
| `--ppmm <float>` | Output pixels per mm. |  |
| `--focal <float>` | Focal length in pixels. |  |
| `--camera <path>` | A camera file from `calibrate` (same phone and zoom). |  |
| `--out <path>` | Output folder (default: photo's). |  |

### `photo calibrate`

```text
cadder photo calibrate [OPTIONS] {photos}...
```

Calibrate the camera from several photos of the target taken at the same zoom.

Views from different angles pin down the focal length and lens distortion; use the result with `rectify --camera`. Phones change lens and focal length with the zoom: one camera file per zoom setting.

| Argument or option | What it does | Default |
|---|---|---|
| `photos...` |  |  |
| `--square <float>` | Printed square size as measured, mm (default: nominal). |  |
| `--out <path>` | Camera file to write. | `camera.json` |

### `photo crop`

```text
cadder photo crop [OPTIONS] {image} {x0} {y0} {x1} {y1}
```

An enlarged crop with a labeled grid, for finding points by eye (mm on rectified images).

| Argument or option | What it does | Default |
|---|---|---|
| `image` |  |  |
| `x0` |  |  |
| `y0` |  |  |
| `x1` |  |  |
| `y1` |  |  |
| `--grid <float>` | Grid step (mm or px). |  |
| `--size <int>` | Longest side of the output, px. | `1400` |
| `--out <path>` | Output image. |  |

### `photo edges`

```text
cadder photo edges [OPTIONS] {image} {x0} {y0} {x1} {y1}
```

Edges along the line (x0, y0) → (x1, y1), to sub-pixel (mm on rectified images).

To place an object's outer edge, start the line outside it and use --first (with --polarity), so print or texture inside the object doesn't win.

| Argument or option | What it does | Default |
|---|---|---|
| `image` |  |  |
| `x0` |  |  |
| `y0` |  |  |
| `x1` |  |  |
| `y1` |  |  |
| `--band <float>` | Width averaged across the line, px. | `5` |
| `--count <int>` | Edges to report. | `6` |
| `--first` | The first edges from the start, not the strongest. |  |
| `--polarity <str>` | Only 'rising' (dark→light) or 'falling' edges. |  |
| `--min-strength <float>` | Weakest edge kept (gray levels / px). | `8` |
| `--json` | Print JSON. |  |

### `photo holes`

```text
cadder photo holes [OPTIONS] {image} {x0} {y0} {x1} {y1}
```

Round features in the box (holes, pads, screw heads): center, diameters, fit RMS.

A hole's concentric edges (wall, plating, mask ring) are listed as its rings, inside out.

| Argument or option | What it does | Default |
|---|---|---|
| `image` |  |  |
| `x0` |  |  |
| `y0` |  |  |
| `x1` |  |  |
| `y1` |  |  |
| `--dmin <float>` | Smallest diameter (mm or px). | `1` |
| `--dmax <float>` | Largest diameter (mm or px). | `10` |
| `--count <int>` | Most holes to report (each with all its rings). | `4` |
| `--json` | Print JSON. |  |

### `photo point`

```text
cadder photo point [OPTIONS] {sidecar} {u} {v}
```

Where a feature really is (target mm), given where it is seen and its height.

Parallax: a feature above the rectified plane appears shifted away from the camera.

| Argument or option | What it does | Default |
|---|---|---|
| `sidecar` | A rectification's .rect.json. |  |
| `u` |  |  |
| `v` |  |  |
| `--height <float>` | The feature's height above the paper, mm. | `0` |
| `--photo` | U V are photo pixels (default: rectified mm). |  |

### `photo triangulate`

```text
cadder photo triangulate [OPTIONS] {views}...
```

A feature's height from two or more photos taken from different places.

Give where the same feature (a corner, a hole center, a screw head) appears on each photo's rectified image; prints its x, y, z (target mm) and how well the rays meet.

| Argument or option | What it does | Default |
|---|---|---|
| `views...` | Two or more SIDECAR:X,Y (the feature on each rectified plane, mm). |  |

### `photo overlay`

```text
cadder photo overlay [OPTIONS] {features}
```

Draw a feature file onto a photo (colors by source) to check it by eye.

| Argument or option | What it does | Default |
|---|---|---|
| `features` |  |  |
| `--on <str>` | photo or rectified. | `photo` |
| `--rect <path>` | Draw on this photo's rectification instead (another photo of the set). |  |
| `--crop <float>` | Crop to the features plus this margin (mm). |  |
| `--labels <str>` | names, numbers (with a legend) or none. | `names` |
| `--out <path>` | Output image. |  |

### `photo height`

```text
cadder photo height [OPTIONS] {reference} {others}...
```

The height of a flat face above the paper, from several photos (a plane sweep).

Put the box on print or texture that lies on one face (silkscreen on a PCB, a label); the photos must show the part unmoved. Each other photo gives a height where its view of the patch stops shifting against the reference; they are combined by how much parallax each sees.

| Argument or option | What it does | Default |
|---|---|---|
| `reference` | The reference photo's .rect.json. |  |
| `others...` | Other photos' .rect.json (same set). |  |
| `--box <str>` | x0,y0,x1,y1 (target mm): a flat, textured patch. |  |
| `--zmin <float>` | Lowest height tried, mm. | `0.0` |
| `--zmax <float>` | Highest height tried, mm. | `20.0` |
| `--step <float>` | Height step, mm. | `0.25` |
| `--search <float>` | How far a match may shift, mm. | `2.0` |
| `--curve` | Print the sweep. |  |
| `--json` | Print JSON. |  |

### `photo outline`

```text
cadder photo outline [OPTIONS] {image} {x0} {y0} {x1} {y1}
```

Fit a rotated rectangle to a part's outline (a board, a plate) in the box.

Prints the center, length, width and angle (the part frame for a feature file), the fit's RMS and the edge points used per side, and writes a crop with them drawn to check.

| Argument or option | What it does | Default |
|---|---|---|
| `image` |  |  |
| `x0` |  |  |
| `y0` |  |  |
| `x1` |  |  |
| `y1` |  |  |
| `--light` | A light part on a dark background. |  |
| `--guess <str>` | x,y,length,width,angle: skip the threshold first guess. |  |
| `--avoid <list[str]>` | x0,y0,x1,y1: no measuring lines here (overhanging parts); repeatable. |  |
| `--lines <int>` | Measuring lines per side. | `16` |
| `--span <float>` | Share of each side measured (corners left). | `0.7` |
| `--out <path>` | Check image (default: crops/). |  |
| `--json` | Print JSON. |  |

### `photo check`

```text
cadder photo check [OPTIONS] {photos}...
```

Are these photos good enough to measure on? A verdict per photo, in seconds.

| Argument or option | What it does | Default |
|---|---|---|
| `photos...` |  |  |
| `--square <float>` | Printed square size as measured, mm (default: nominal). |  |
| `--camera <path>` | A camera file from `calibrate`. |  |

### `photo table`

```text
cadder photo table [OPTIONS] {features}
```

Print a feature file as a Markdown table (for the report).

| Argument or option | What it does | Default |
|---|---|---|
| `features` |  |  |
