---
name: cadder-project
description: How to work in a CAD project built on cadder (PythonSCAD parts, assemblies by handles, FEM checks, the cadder CLI). Use when changing parts, assemblies, hardware or FEM specs in a repository whose pyproject.toml has a [tool.cadder] section, or when starting a new cadder project.
---

# Working in a cadder project

A cadder project is a Python package on PythonSCAD whose `pyproject.toml` names its
`cadder.project.Project` under `[tool.cadder] project`. cadder is the framework; the rules for
code and process are cadder's, and the project adds only its own.

## Read first

- The project's `CLAUDE.md`, `README.md` and `CODING_STANDARDS.md` (its additions).
- cadder's `CODING_STANDARDS.md` (how code is written) and `CONTRIBUTING.md` (working process,
  hand-over checklist, FEM checks). In a project developed beside cadder they are at
  `../cadder/`; otherwise at <https://github.com/shevron/cadder>.

## Where code goes

Generic (another project could use it as is: a helper, a vendor part, a check, a test) → cadder,
with a cadder test, committed in the cadder repository first. About this design (dimensions,
parts, loads, layout) → the project. cadder never imports a project.

## Commands (run with `uv run`, from the project's root)

| Command | Use |
|---|---|
| `cadder check` | Design rules, assembly problems, key numbers |
| `cadder stl [NAMES]` | Export the parts' STLs |
| `cadder render [NAMES] --inspect` | Every view of what you changed (needs the PythonSCAD app); look at the PNGs |
| `cadder part [--list] [NAME] [--json]` | A part's print profile, material and FEM spec |
| `cadder fem-status` | Which FEM verdicts are missing or stale |
| `cadder diff [A [B]]` | What changed between revisions |
| `cadder plates ASSEMBLY` | Printed parts laid out on print beds |
| `cadder cutlist ASSEMBLY` | Parts cut from stock and sheet, grouped by stock |
| `cadder studio` | The project in the browser |
| `cadder drilling [NAMES]` | Drilling templates of the project's boards |

A project may wrap them in `make` targets; `cadder` is its only command line.

## Conventions in brief

- Parameters in frozen dataclasses with derived values as properties; no magic numbers in part
  modules; design rules in `design_checks()`.
- Parts are `Part` / `MaterialPart` / `PrintedPart` objects with a `builder` in their model frame
  and a `print_pose`; hardware is `cadder.hardware` classes, never bare solids. A part's `kind`
  (`cadder.part.PartKind`) says how it is made, which decides its outputs and tests: `PRINTED`
  (default), `CUT` (stock cut to length, e.g. `cadder.hardware.RectTube`) and `SHEET` (both on
  the cut list; `stock=` names what it is cut from), `PURCHASED`, `REFERENCE` (existing walls,
  floors: shown, never listed).
- Materials (`materials.toml`) are transversely isotropic about an axis: `e_axial_mpa`,
  `e_transverse_mpa`, ..., `shear_strength_mpa`; an isotropic table gives `e_mpa`, `nu`,
  `strength_mpa`.
- Assemblies connect handles (z = the contact face's outward normal); screws into modeled
  threads go in with `fasten`.
- Mark assumed values `ASSUMED`; measure with a caliper before designing around a dimension.

## FEM

For a structural part that is new or whose load path changed: define or update its
`PrintedPart` or `MaterialPart` FEM spec, then ask the **`cadder:fem-analyst`** sub-agent with the part name and what changed.
Parts glued together over whole faces are checked together as a `BondedCheck` (cadder's
`docs/fem.md`, "Bonded checks"); the sub-agent takes its name like a part's.
Several parts: one sub-agent per part, started together, so the checks run in parallel (each runs
its own `cadder fem NAME`; `cadder fem A B C` would run them one after another). Report each verdict. Never change loads, limits or safety factors to make a part pass without the
owner's agreement.

## Starting a new project

`cadder init PATH --name PACKAGE` writes a complete small project (package, tests, Makefile,
preview script, CLAUDE.md, the plugin enabled in `.claude/settings.json`); see cadder's README,
"Starting a project".
