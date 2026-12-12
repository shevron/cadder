# cadder

A framework for **software-driven CAD projects** written for
[PythonSCAD](https://pythonscad.org): a project describes its parts, assemblies and checks in
plain Python, and cadder exports them (STL, renders, FreeCAD assemblies, 1:1 drawings), checks
them (design rules, FEM) and compares revisions (a visual design diff).

cadder never imports a project; its tests use their own fixture project (`tests/fixture`).
Projects using it: [plotzker](https://github.com/shevron/plotzker), a DIY pen plotter (its first).

| File | Purpose |
|---|---|
| `README.md` (this file) | What cadder offers, the command line, starting a project, development |
| [`CODING_STANDARDS.md`](CODING_STANDARDS.md) | How code is written, in cadder and in the projects built on it |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | The working process: hand-over checklist, FEM checks, measuring, docs |
| [`CLAUDE.md`](CLAUDE.md) | Instructions for AI agents working on cadder |
| [`docs/`](docs) | Guides, RFCs and the [decision log](docs/decisions.md) |
| [`claude/`](claude) | cadder's Claude Code plugin: the `fem-analyst` sub-agent and the `cadder-project` skill |

## Starting a project

```bash
git clone git@github.com:shevron/cadder.git          # optional: to develop cadder alongside
uvx --from git+https://github.com/shevron/cadder cadder init my-thing --cadder-path cadder
cd my-thing && git init && make develop && make check test
```

`cadder init PATH [--name PACKAGE] [--cadder-path CHECKOUT]` writes a complete small project: the
package with parameters, an example printed part with an FEM spec, an assembly, materials and a
print profile, tests, a `Makefile`, `preview.py` (for the PythonSCAD app), a `README.md`, a
`CLAUDE.md` and `CODING_STANDARDS.md` that point to cadder's, FEM notes, and
`.claude/settings.json` enabling cadder's Claude Code plugin. With `--cadder-path` the project
installs that checkout editable (a change there is picked up at once); without it, cadder comes
from GitHub.

## A project

A project is a Python package with a `cadder.project.Project`, named in its `pyproject.toml`:

```toml
[tool.cadder]
project = "mypackage.project:PROJECT"
```

```python
from cadder.project import Project

PROJECT = Project(
    name="mypackage",
    spec="mypackage.project:PROJECT",
    root=Path(__file__).resolve().parents[2],  # the repository
    parts=lambda: PARTS,  # name -> Part
    assemblies=lambda: ASSEMBLIES,  # name -> Assembly
    root_assembly="machine",  # the registered assembly that is the whole project (its tree: `bom`, studio)
    assembly_checks=lambda: ASSEMBLY_CHECKS,  # name -> AssemblyCheck (FEM across parts)
    bonded_checks=lambda: BONDED_CHECKS,  # name -> BondedCheck (glued parts in one FEM model)
    freecad_assemblies=lambda: {"Machine": MACHINE},
    design_checks=design_checks,  # yields (ok, message)
    report=key_numbers,  # text printed by `check`
    commands=add_my_commands,  # extra Typer commands
    params_file="src/mypackage/params.py",  # shown next to changed parts in the diff
)
```

The registries are functions, so the command line starts without building any geometry. The
demo project in [`tests/fixture/src/demo/project.py`](tests/fixture/src/demo/project.py) is a
complete small example.

## Building blocks

| Module | What it gives a project |
|---|---|
| `cadder.component` | `Component`: the base of parts and assemblies (name, description, `handles` as data, in its own frame; a group of handles is a tuple, `handle(name, i)`, `all_handles()`) |
| `cadder.part` | `Part`: a component with geometry. `part.solid()` (built once by `build()`: a subclass overrides it, or the part gets a `builder`) is the model frame, where its handles are and assemblies place it; `print_pose` turns it onto the bed or cutting sheet (`print_solid()`, the STL); `mirrored()`. Parts compare by their fields. Its `kind` (`PartKind`, C9) says how it comes to be and what lists and checks it: `PRINTED` (the default: STL, print plates, printing tests), `CUT` (stock cut to length) and `SHEET` (cut from sheet; both on the cut list: `cut_piece()`, measured from the geometry, `stock` names what it is cut from), `PURCHASED` (bill of materials only), `REFERENCE` (existing site geometry: shown in assemblies and the studio, in no bill of materials, cut list or plate, C11). → `PurchasedPart` (bought) and `MaterialPart` (material, material axis, analysis frame: `installed` = the model frame or `output`, FEM spec: load cases, supports, displacement limits, rigid bodies fastened to it with their loads and limits) → `PrintedPart` (print profile, build direction) |
| `cadder.assembly` | `Assembly` (a component): `define(asm, **parameters)` adds part and sub-assembly instances and connects their handles (`AssemblyBuilder`: `ground`, `add`, `place`, `connect`, `expose`; joints `Fixed`, `Revolute`, `Slider`; `check=True` connections and `check_group` verify that redundant handles line up; `fasten` adds a screw and checks its length: how far it reaches past its thread, a nut or a threaded hole, and not past a hole's `depth`; a part whose print pose mirrors it is a mirror-image model and mates mirrored); `model(**values)` solves the placements along the joint tree into an `AssemblyModel` (`walk`, `solids`, `bom`, `problems`, `to_dict`, `assembly_tree`: the tree of its sub-assemblies, `AssemblyNode`), and `cadder check` reports its problems. `AssemblyCheck` (FEM budget across parts: their deflections plus the play between them). `BondedCheck` (C12: parts of their own materials glued together, checked in one FEM model: `Member` parts placed in the check's frame, by hand or `Member.placed` from an assembly model, `Bond`s where they are glued, and an `FemSpec` in that frame) |
| `cadder.freecad` | `FreeCadAssembly` with `Component`s, rigid `Body`s and `Joint`s (Slider, Revolute, ...), written by hand or derived from an assembly model (`from_model.from_assembly`: a component per part, the moving connections as joints, the rest as rigid bodies); exported with shared STLs (equal parts, or congruent components) and built into an `.FCStd` by FreeCAD 1.x |
| `cadder.handles` | `Handle`: a 4×4 frame and what connects to it (kind, size, symmetry; `compatible`, `transformed`). Convention: z is the contact face's outward normal. `mate_placement` / `mate` put two handles' faces together (offset, angle, or `aligned`). Frame helpers: `handle`, `frame_handle`, `face_handle`, `shift_handle`, `mirror_matrix`, `compose`, `invert`, `place_in_frame`. |
| `cadder.geometry` | Facet settings (`FN`, `CADDER_FN`), `box`, teardrop holes, the sketch loader `load_sketch` (SVG, and CPSK files solved with `params` overrides), small vector helpers |
| `cadder.cpsk` | CPSK parametric sketches ([spec](docs/cpsk/spec-0.1.md)): everything in `cpsk_core`, plus `solve` (FreeCAD's PlaneGCS solver through `planegcs`; degrees of freedom, redundant and conflicting constraints as diagnostics; `strict`), `to_svg` (a profile for `load_sketch`) |
| `cpsk_core` | The CPSK format without a solver, standard library only and Python ≥ 3.11 so FreeCAD's Python can use it: the lossless `Document` (parse, build, canonical `write`, canonical constraint placement `nest_constraints`), `load`/`loads`/`compile_document` (validation, nesting, formulas, variable overrides) into a `Sketch` |
| `pythonscad-stubs` | Type information for `pythonscad` (which ships none), as a PEP 561 stub-only package: installing cadder is enough for mypy to check a project's PythonSCAD calls, `Solid` included (import it under `if TYPE_CHECKING:`) |
| `cpsk_freecad` | The FreeCAD addon's package (`freecad-addon/CPSK/`, runs in FreeCAD's Python; not in the wheel): `export_sketch` writes a Sketcher sketch as a `.cpsk` file, refusing unsupported features with a list; `import_sketch` creates a sketch and its VarSet from one; ids, names and metadata survive both round trips. The addon (`Init.py`, `importCPSK.py`) adds `.cpsk` to FreeCAD's File > Open, Import and Export; `make freecad-addon` installs it ([plan](docs/cpsk/freecad-plugin-plan.md)) |
| `cadder.printing` | `Tolerances` for FDM prints (clearance holes, nut traps, fits) and `nut_slot`, a hex pocket for a nut pressed in sideways |
| `cadder.hardware` | Vendor parts as `Hardware` classes (a `PurchasedPart` whose fields are its spec): `SocketHeadScrew(5, 42)`, `LowHeadScrew` (DIN 7984), `HexNut`, `Washer`, `CountersunkScrew`, `TNut`, `Spring`, `Bearing` (`B608`...), `Gt2Pulley`/`Gt2Idler`/`Gt2Belt`, `Nema17`, `ServoFt90m`/`ServoHorn`, `TubularMotor` (roller-shutter, optional manual override), `VSlot` (SVG profiles), `VWheel`, `EccentricSpacer`, `Shaft`, `Sk10`, `Scs10uu`, `Hinge` (fixed leaf and pin; `moving_leaf()` is reference geometry placed with what it is screwed to), `SwivelPulley` (a sheave on a swivel block, for a rope from a changing direction), `ConstantForceSpring` (a coiled strip that pulls with a constant force; its coil size follows from its extension), `RotaryDamper`, `LevelingFoot` (a swivelling pad on a threaded stud); metal stock cut to length (`RectTube`, `RoundTube`, `AngleBar`, `FlatBar`, optional `material=`: cut parts on the cut list) and its sections (`rect_tube_section`..., extruded by `along_x`) for a project's own cut and welded parts; dimension tables as `*_SPEC`. The name says what to buy ("SHCS M5×42 (ISO 4762)"); `handles` are the standard ones (listed in each docstring) |
| `cadder.materials` | `Material` (transversely isotropic about its axis, C10: axial and transverse moduli, Poisson ratios, strengths, shear strength; `Material.isotropic(...)` for metals), `PrintProfile` and `MaterialLibrary`, which reads a project's materials TOML (isotropic tables give `e_mpa`, `nu`, `strength_mpa`) and print profiles folder |
| `cadder.regions` | `Box` / `Cylinder` regions that select faces and nodes for loads, supports and limits; `Placement`; `bond_zone` and `clamp_zone` (the areas a screw clamps) |
| `cadder.checks` | `DesignError`, `run_design_checks` |
| `cadder.drawing` | `SvgDrawing` (sheets in mm with y up, 1:1 or scaled, with dimension labels: drilling templates, cutting layouts), `write_pdf` and `markdown_table` |
| `cadder.drilling` | `DrilledBoard` and `Hole`: a flat board's holes (from the project's parameters) and the cutters that drill them in the model; `DrillingSheets` draws its drilling template (`write`: 1:1 SVG, A0 PDF, A4 dimension sheets, hole table); registered in `Project.drilled_boards` for `cadder drilling` |
| `cadder.fem` | The FEM check (the `fem` extra; CalculiX from `cadder fem-setup`): STL cleaning, meshing, CalculiX, failure index, verdicts with spec and geometry hashes, reports and pictures |
| `cadder.diff` | The design diff between git revisions: per-revision snapshots, part and assembly comparison (instances by node path, or by geometry for revisions without assembly models), `run_diff`, the report data and a self-contained HTML report (the studio's Changes tab built into one file) |
| `cadder.render` | STL export and PythonSCAD renders (normal and all-sides inspection views). The geometry is built in the project's Python and handed to the PythonSCAD app as an OpenSCAD CSG file: the signed app can't load native extensions such as numpy |
| `cadder.photo` | Measuring parts from photos: a printed ChArUco target, rectification (camera pose, scale, perspective), sub-pixel edges and holes in mm, parallax correction, a photo quality check, a feature file drawn back onto the photo (`photo` extra) |
| `cadder.studio` | `cadder studio`, the project in a browser (the `studio` extra: FastAPI, uvicorn, watchfiles): assemblies and parts in 3D (each assembly listed once, in the tree of the top-level one that holds it: `Project.assembly_trees()`; it opens on the root assembly, or the first top-level one), picking, handles and connections, parameter sliders, an information panel (with a part's FEM verdict, whether it is stale, the latest result's criteria and pictures, and a button that runs the check), STL and print-plate downloads, a **Changes** tab (the design diff between two revisions, run in a subprocess; changed nodes marked in the tree); a worker subprocess builds and meshes the project and restarts on **Reload** when the sources change. The page's sources are in `studio-app/` (Vite, TypeScript, Lit, Web Awesome, three.js); `make studio` builds them into `studio/static/` (not committed), with `report.html`, the diff report's page ([RFC §5](docs/rfc/studio.md)) |
| `cadder.bom` | Bills of materials: `bom(model, path)` → `Bom` (the assembly's listed parts, sub-assemblies included, one line per IPN with its count; `path` picks a sub-assembly), `bom_text`, `bom_csv` (`ipn, qty, name, description, kind, material, manufacturer, mpn, supplier_url`), `write_bom`, `Bom.to_dict` (the studio's JSON), `BomError` (two parts with one IPN). The CLI and the studio use only these |
| `cadder.naming` | What a part is called in a bill of materials ([C13](docs/decisions.md)): `BomInfo` (a part's own `bom=` name, description, IPN, manufacturer, MPN, supplier URL; empty fields are generated), the helpers a class's hooks `bom_name()`, `bom_description()`, `ipn_parts()` use (`num`, `num_up`, `join`, `ascii_name`, `humanize`, `slug`), `check_ipn`, and the IPN's sourcing segments `COTS`, `VEND`, `CUST` |
| `cadder.ledger` | The optional IPN ledger (`Project(ipn_ledger="ipn.toml")`): a committed file of sequential numbers (`CUST-PRN-0007`) for the project's own parts instead of numbers from their names. `IpnLedger` (`load`, `synced`, `problems`, `write`); `cadder ipn --sync` numbers new parts and retires gone ones (numbers are never reused), `cadder check` and the BOM fail while a part has no entry |
| `cadder.cutlist` | Cut lists: `cut_list(model)` (an assembly's cut and sheet parts with their stock, material, length or outline, and count, grouped by stock), `cut_list_text` (with each stock's total length or area), `cut_list_csv`, `write_cut_list` |
| `cadder.layout` | Print plates: `printed_parts(model)` (an assembly's printed parts, counted), `pack(parts, bed, gap, height)` lays them out on as few beds as it finds (footprints from the print geometry, turned 90° where that packs better; `rectpack`; parts printed differently, `print_setup`, on plates of their own) into a `Layout` (plates, parts too big for the printer, `parts_list()`), `plate_mesh`, `stl_bytes` (binary STL, separate bodies), `plates_zip`, `write_plates` |
| `cadder.testing` | Measurements on solids for a project's tests: volume, bounding box, shells, touching, connected groups, points inside (`contains`), a part's handles that break the convention or left its geometry (`handle_problems(part)`) |
| `cadder.cli` | The command line, and `make_app` / `run` for a project's own entry point |
| `cadder.scaffold` | `cadder init`: a new project from `templates/project` |

## Command line

`cadder COMMAND` in a project's repository (or `cadder --project SPEC COMMAND`):

| Command | What it does |
|---|---|
| `check` | Design checks and the project's key numbers |
| `stl [NAMES]` | Export the printed parts to `stl/` |
| `render [NAMES] [--inspect]` | PNGs of parts and assemblies (needs the PythonSCAD app) |
| `csg NAME [--out FILE]` | A part or assembly as OpenSCAD CSG, for showing it in the PythonSCAD app (a project's preview script) |
| `part [--list] [NAME] [--json] [--stl PATH]` | A part's (or bonded check's) material, profile and FEM specification |
| `fem NAMES... [--viz]` | FEM check of parts, bonded checks and assembly checks; results in `fem/results/`, verdicts in `fem/verdicts.toml` |
| `fem-summary` | One line per check from its recorded result: verdict, fresh or stale, governing criterion, change since the previous run (`--stale`, `--all`, `--json`) |
| `fem-status` | FEM state of every part and bonded check; stale verdicts flagged |
| `plates ASSEMBLY [--bed 220x220] [--height 200] [--gap 5] [--out DIR]` | Lay out an assembly's printed parts on print beds, a plate per material and print profile: `plates/<assembly>/plate_N.stl` and `parts.txt` (defaults: `Project.print_bed_mm`, `print_height_mm`); exit code 1 if a part doesn't fit the printer |
| `ipn [--sync]` | The project's IPN ledger (needs `ipn_ledger`): printed with the problems it has, or with `--sync` updated: new parts numbered, parts no longer registered retired |
| `bom [ASSEMBLY] [--format csv\|txt]... [--out DIR]` | The bill of materials of the project's `root_assembly` (or of the registered assembly named), sub-assemblies included: printed; with `--format` written to `bom/<assembly>.csv` / `.txt` instead. Studio: the BOM of any selected assembly, with *Download BOM (CSV)* |
| `cutlist ASSEMBLY [--out DIR]` | An assembly's parts cut from stock and sheet, grouped by stock with each one's total: `cutlist/<assembly>.csv` and `.txt` |
| `studio [--port 8766] [--no-open]` | Browse the project's assemblies and parts at http://127.0.0.1:8766/ (needs the `studio` extra and `make studio` once) |
| `diff [A [B]]` | What changed between two git revisions (default `HEAD` → working tree) |
| `freecad [NAMES] [--export-only]` | Build the project's FreeCAD assemblies into `freecad/<name>.FCStd` |
| `drilling [NAMES] [--out DIR]` | Drilling templates of the project's boards (`Project.drilled_boards`, `cadder.drilling.DrilledBoard`): a 1:1 SVG and a PDF centered on A0, A4 dimension sheets and a hole table, in `drawings/` |
| `all` | `check`, `stl`, `drilling`, the project's extra outputs (`Project.all_steps`), `render` |
| `init PATH [--name] [--cadder-path]` | Start a new project (no project needed; see "Starting a project") |
| `photo COMMAND` | Measure parts from photos: `target`, `info`, `convert`, `rectify`, `crop`, `edges`, `holes`, `point`, `overlay`, `table` (also `python -m cadder.photo`; needs the `photo` extra) |

Guides: [FEM checks](docs/fem.md), [design diff](docs/diff.md), [photos](docs/photo.md),
[FreeCAD assemblies](docs/freecad.md), [CPSK sketch format](docs/cpsk/spec-0.1.md) (draft),
[CPSK FreeCAD addon](freecad-addon/CPSK/README.md); background:
[decisions](docs/decisions.md), [parametric sketch formats](docs/sketch-formats.md), [CPSK RFC](docs/rfc/parametric-sketch-format.md); plan: [assemblies by connected handles and cadder studio](docs/rfc/studio.md).

`cadder` is the one command line of every project: it finds the project through
`[tool.cadder] project` in the nearest `pyproject.toml`. What a project produces goes through
its registries (parts, assemblies, FreeCAD assemblies, drilled boards); a one-off output can
still be added as a command (`Project.commands`) and to `all` (`Project.all_steps`), and it
shows under `cadder` too. Output folders: `Project.outputs` (defaults:
`cadder.project.DEFAULT_OUTPUTS`).

Environment: `CADDER_FN` lowers the facet count (the FEM export uses 20);
`CADDER_CCX` picks the CalculiX binary for the FEM checks, `CADDER_FEM_MEMORY_GB` the memory
their solves may take together, in all processes (default 60 % of the machine's), `CADDER_POOL_DIR` where that pool keeps its state, `CADDER_TOOLS_DIR` where
`cadder fem-setup` installs it (default `~/.cache/cadder/tools`); `CADDER_FREECAD_BIN_DIR` points
to FreeCAD's `bin` folder (`freecadcmd`, and the fallback `ccx`, `gmsh` and Python with VTK;
default: `/Applications/FreeCAD.app/Contents/Resources/bin`); `PYTHONSCAD` to the PythonSCAD app.

## Claude Code plugin

This repository is a Claude Code plugin marketplace (`.claude-plugin/marketplace.json`) with one
plugin, `cadder` (`claude/`): the **`cadder:fem-analyst`** sub-agent, an independent FEM check
of one or several parts (C6), and the **`cadder-project`** skill, a guide for agents working in any cadder
project. A project enables it in its committed `.claude/settings.json` (`cadder init` writes it):

```json
{
  "extraKnownMarketplaces": {"cadder": {"source": {"source": "github", "repo": "shevron/cadder"}}},
  "enabledPlugins": {"cadder@cadder": true}
}
```

Each user installs it once (`claude plugin install cadder@cadder --scope project`). The plugin
stays generic: a project's own FEM modeling notes reach the agent through `Project.notes`
(`cadder part NAME --json`). To develop the plugin, use your checkout as the marketplace, so
edits load in place at the next session (or `/reload-plugins`): put
`{"extraKnownMarketplaces": {"cadder": {"source": {"source": "directory", "path": "/absolute/path/to/cadder"}}}}`
in the project's `.claude/settings.local.json`. `claude plugin validate .` checks it.

## Development

```bash
make develop                         # .venv on pyenv's Python 3.14, all extras, CalculiX
make check test                      # strict types, lint, dependencies (deptry), tests (on the fixture project)
make test-cpsk-core                  # cpsk_core's tests on FreeCAD's Python 3.11
make freecad-addon                   # link the CPSK addon into FreeCAD's Mod folder
make studio                          # build the studio's page (needs Node.js)
make studio-run                      # the studio on the fixture project
cd studio-app && npm run dev         # the page with hot reload, its API proxied to a running `cadder studio`
```

The `diff` extra (numpy, manifold3d) is needed for the design diff, the `photo` extra (OpenCV,
Pillow, pillow-heif) for `cadder photo`, the `studio` extra (FastAPI, uvicorn, watchfiles) for
`cadder studio`. `planegcs` (the CPSK
solver) has no macOS wheels; it builds from source with Eigen and Boost (`brew install eigen boost`). Conventions (code style,
typing, testing) are in [`CODING_STANDARDS.md`](CODING_STANDARDS.md), the process in
[`CONTRIBUTING.md`](CONTRIBUTING.md).

## License

Copyright © 2026 Shahar Evron and the cadder contributors.
[LGPL-3.0-or-later](LICENSES/LGPL-3.0-or-later.txt), for all of cadder: code, hardware models,
documentation, the CPSK format and the FreeCAD addon. See [`LICENSE`](LICENSE).
