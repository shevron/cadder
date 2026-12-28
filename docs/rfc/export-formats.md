# RFC: export formats and technical drawings

| | |
|---|---|
| **State** | **ACCEPTED** |
| **Version** | 2.0 |
| **Created** | 2026-12-24 |
| **Updated** | 2026-12-28 |
| **Decisions** | Builds on C4, C9 and C15 ([`decisions.md`](../decisions.md)) |
| **Issues** | [#20](https://github.com/shevron/cadder/issues/20) |

## Problem

cadder writes STL, STEP and PNG. That leaves out:

- **Print plates as more than a mesh.** A plate is one STL: the slicer can't tell its parts apart, and the
  file has no units.
- **Sheet parts for a cutting service.** Laser and CNC services take a DXF or SVG outline.
- **A drawing of a part or assembly**: its outlines from several sides with the main measurements, to print, to
  send with a STEP file, or to check a part against.

The studio also offers files that make no sense for what is shown: an STL of a purchased part or a wall, and
**Lay out print plates** for an assembly without printed parts.

## Which formats for what

What is offered follows from the part's kind (C9). Bold is new.

| | STL | 3MF | STEP | DXF, SVG outline | Drawing (PDF, SVG) | PNG |
|---|---|---|---|---|---|---|
| Printed part | yes | **yes** | yes | | **yes** | yes |
| Sheet part | | | yes | **yes** | **yes** | yes |
| Cut part | | | yes | | **yes** | yes |
| Purchased, reference | | | yes | | | yes |
| Assembly | | **yes** | yes | | **yes** | yes |
| Print plates (only with printed parts) | yes | **yes** | | | | |

PNG exists on the command line (`cadder render`); in the studio it is new.

**Left out:**

- **AMF.** 3MF does the same job (units, several objects, materials) and is the format slicers now prefer. OrcaSlicer
  2.5.4 opens both, and Prusa lists AMF as supported but recommends 3MF. AMF would be a second format to test for no
  use found so far (decision 1).
- **DWG.** It is proprietary; services that take it take DXF.
- **DXF of a 3D part.** A cutting service needs one flat outline, and a 3D part has none. Its views are in the
  drawing.

## Proposal

### 1. One table of formats

`cadder.studio.downloads` already has a table of formats per subject, but only the studio uses it, and it offers
every format for every part. Move it to `cadder.formats` and give each entry a rule:

```python
Format(
    "dxf",
    "DXF",
    "Outline to cut, 1:1",
    ".dxf",
    "image/vnd.dxf",
    write=_part_dxf,
    applies=lambda part: part.kind is PartKind.SHEET,
)
```

- There are three subjects: a part, an assembly and a plate layout.
- The studio gets the formats **with each part and assembly**, not once for the project, and builds its menu from them.
- The command line gets `cadder export [NAMES] --format 3mf,dxf`, from the same table. `cadder stl`, `step` and `render` stay.
- The rule says what is **offered**. A mesh (STL, 3MF) of a part that isn't printed is not in the studio's menu, but
  `cadder export` writes it when the part is named (decision 2). A format that can't be made, such as a DXF of a
  printed part, is an error that says why.

### 2. Print plates only where there are printed parts

The studio shows the section only if the assembly has a printed part, and `cadder plates` says that there are none
instead of writing an empty `parts.txt`. This needs nothing else from this RFC.

### 3. 3MF

Written by cadder: a zip with three small XML files.

- **Part:** one object, in its print frame.
- **Plate:** one file per plate, an object per distinct part and an item per copy, so the slicer shows named, separate
  parts. The 3MF core format has no notion of several plates; OrcaSlicer's and Bambu's own project
  files do, but that is their format and may change.
- **Default for plates** (decision 5): `cadder plates` writes 3MF, and `--format stl` writes STL. In the studio the plates'
  format is a setting, 3MF unless changed to STL.
- **Assembly:** every part in place, sharing meshes as STEP does. A mirror image needs a mesh of its own here
  too.

### 4. Outlines of sheet parts

DXF and SVG at 1:1, in mm, in the output frame the cut list uses. The outline comes from the **exact B-rep**, so a hole
is a `CIRCLE`. `cadder.outlines` can't be used: it reads the mesh, which is enough to draw a cut plan but
turns a hole into a polygon.

A pocket or countersink is not in an outline. A part with one still gets its through-cuts, and the
export says what is missing. It is a warning only (decision 6).

### 5. Projected views

`cad.project(solids, view)` returns the visible and hidden edges seen from a direction, as exact curves,
using OpenCASCADE's hidden-line removal. The drawing uses it.

A view's name says **which side is seen**, for a viewer in front of the model at −y: `front` (−y), `rear`
(+y), `left` (−x), `right` (+x), `top`, `bottom`, `iso`. `cadder render --inspect` has `left` and `right` the other way
round today, and no `bottom`. Both will use one table, so those two are swapped there (decision 4).

### 6. Technical drawings

`cadder drawing NAME`, and **Drawing (PDF)** in the studio's menu. With no settings it gives a usable sheet:

| On the sheet | Default | Options |
|---|---|---|
| Views | Front, top, right, and isometric | `--views front,left,...`, `--views all` (six sides and isometric) |
| Projection | Third angle (the right view is drawn on the right), with its symbol on the sheet | First angle, as a project setting (decision 3) |
| Lines | Black outlines, no fill; hidden edges dashed and thin, not in the isometric view | `--no-hidden` |
| Scale | The largest standard one that fits (1:1, 1:2, 1:5...) | `--scale` |
| Paper | A4 landscape | `--paper a4, a3, letter`, as in `cadder cutplan` |
| Measurements | Overall size, once per axis | See below |
| Title block | Name, part number, material, kind, scale, units, revision, date | |

An assembly's drawing leaves out hidden edges by default (there are thousands) and gives its overall size. Numbered
balloons that refer to the bill of materials can come later.

**Measurements** are the open part of the interface. In steps:

| Step | What | Input from the author |
|---|---|---|
| A | Overall size | None |
| B | Holes: diameter, count and position, found from the B-rep's cylinders | None |
| C | Chosen measurements, declared on the part between its handles | A few lines |

```python
drawing = DrawingSpec(
    views=("front", "right", "iso"),
    dimensions=(Distance("mount_left", "mount_right", view="front"),),
)
```

Handles are already named points on the part that follow its parameters, so a measurement stays right when the design
changes. Choosing measurements by clicking in the studio is not proposed: the studio never edits the project (C4).

Build A first, and B and C after using it on real parts. Fully automatic dimensioning is a non-goal: a drawing
with every measurement is unreadable, and choosing the useful ones needs the author.

### 7. PNG in the studio

The Download menu gets a PNG of **what is shown now**: the camera, hidden parts and section as they are. This answers
"from what perspective" for pictures; `cadder render` keeps its fixed views.

**Python draws it,** from what the page says its view shows, with the code of `cadder render` and of the pictures of
instructions (decision 7). It can be cropped to the model with a margin, have a transparent background and a higher
resolution than the screen, by settings in the studio and as `--crop`, `--transparent` and `--scale` of
`cadder render`. The marks of the selection, handles and connections are left out, and the light is that of the
renders, not the screen's.

## What the trials showed

Throwaway scripts, on the fixture project and on a large downstream project:

| Question | Result |
|---|---|
| Does hidden-line removal work on real parts? | Yes. Three printed parts took 0.05 s a view or less, with arcs and ellipses kept |
| And on a large assembly? | 275 solids: 0.9 to 1.3 s a view. Building the exact geometry first took 43 s, with two other runs going |
| Exact or polygonal hidden-line removal? | Exact: as fast, and the polygonal one gives several times more lines, all straight |
| Is a DXF exact? | Yes: a plate with a hole gives 4 `LINE` and 1 `CIRCLE`, in mm |
| Is a hand-written 3MF good enough? | Yes: `lib3mf` in strict mode reads it without warnings, and OrcaSlicer 2.5.4 sees three separate, manifold copies |
| Is a drawing readable with only the defaults? | Yes for two real parts. Placing views and labels without overlaps needs real layout code |

**No new package gets installed.** `ezdxf` (MIT) already comes with build123d; cadder would declare it if it imports
it. PDF uses `SvgDrawing` and `pdf_bytes` of `cadder.drawing`, as the cut plans do.

## Work and effort

| | Work | Size | Risk | Needs |
|---|---|---|---|---|
| 1 | Print plates only with printed parts | XS | None | |
| 2 | Table of formats by kind, `cadder export`, menu per part | S | Low | |
| 3 | 3MF of parts, plates and assemblies | S | Low | 2 |
| 4 | DXF and SVG outlines of sheet parts | S to M | Pockets and countersinks | 2 |
| 5 | Projected views and drawings with overall size (step A) | L | Sheet layout | 2 |
| 6 | Holes and declared measurements (steps B, C) | L | Label placement; the interface | 5 |
| 7 | PNG of the current view in the studio, and one drawing code for all pictures | M | Low | |

XS is a few lines, S one module or less, M a module with its own design questions, L several modules.

**Order:** 1, 2, 3, then 5. 4 stays small and comes when it is needed: how often it will be used isn't known yet. 7
fits anywhere.

## Risks

- **A drawing needs the exact B-rep,** so it can fail with a `BooleanError`, and the first one of a large assembly
  is slow. The studio's worker answers one request at a time, so it holds up the others, as a STEP does now. If that hurts,
  both should become jobs.
- **A drawing looks official.** It shows nominal sizes and no tolerances, and should say so.

## Decided

By the owner, on 2026-12-24, who then accepted the RFC. Decision 7 is of 2026-12-28 (version 2.0): version 1.0 had
the page make the PNG from its own canvas.

| | Question | Decision |
|---|---|---|
| 1 | AMF | Not written; 3MF instead of it |
| 2 | STL of parts that aren't printed, which the studio offers today | Dropped from the studio's menu; `cadder export` still writes it for a part given by name |
| 3 | Third or first angle projection | Third by default, a project setting, with the symbol on the sheet |
| 4 | `left` and `right` of `cadder render --inspect` | Swapped, to match the drawings. It changes what those two files show |
| 5 | Default format of print plates | 3MF. STL by a setting in the studio and an argument of `cadder plates` |
| 6 | Pockets and countersinks in a DXF | A warning only for now, to keep the work on DXF small |
| 7 | Who draws the studio's PNG | Python, sharing its code with `cadder render`, instead of the page's canvas |
