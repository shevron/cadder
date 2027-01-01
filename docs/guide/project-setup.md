# Setting up a project

A project is a Python package with a `cadder.project.Project`, named in its `pyproject.toml`:

```toml
[tool.cadder]
project = "mypackage.project:PROJECT"
```

`cadder` is the one command line of every project: it finds the project through this setting in the
nearest `pyproject.toml`. [`cadder init`](getting-started.md) writes all of this.

## The project object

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
    bonded_checks=lambda: BONDED_CHECKS,  # name -> BondedCheck (joined parts in one FEM model)
    freecad_assemblies=lambda: {"Machine": MACHINE},
    drilled_boards=lambda: {"baseboard": BASEBOARD},  # drilling templates
    stock=lambda: STOCK,  # what stock is sold in, for cut plans
    design_checks=design_checks,  # yields (ok, message)
    report=key_numbers,  # text printed by `check`
    commands=add_my_commands,  # extra Typer commands
    params_file="src/mypackage/params.py",  # shown next to changed parts in the diff
    notes={"fem": "docs/fem.md", "design": "docs/design-brief.md"},  # for the sub-agents
)
```

- **The registries are functions,** or `"module:ATTRIBUTE"` strings, so the command line starts without
  building any geometry.
- **What a project produces goes through its registries.** A one-off output can still be added as a
  command (`commands`) and to `cadder all` (`all_steps`); it shows under `cadder` too. A project that
  wants an entry point of its own uses `cadder.cli.make_app` or `run`.
- **Output folders** are in `outputs` (defaults: `cadder.project.DEFAULT_OUTPUTS`), relative to `root`.
- **The printer** is `print_bed_mm` (default 220 × 220) and `print_height_mm`.

The other fields are described in `cadder.project.Project`. The demo project in
[`tests/fixture/src/demo/project.py`](../../tests/fixture/src/demo/project.py) is a complete small example.

## Building blocks

What a project imports from cadder. How the pieces fit together is in the design of the
[object model](../design/object-model.md) and of the [geometry](../design/geometry.md); the conventions
for using them are in the [coding standards](../../CODING_STANDARDS.md#5-cad-conventions).

All classes and functions are in the [API reference](../reference/api/README.md).

### Geometry

- **`cadder.cad`** is the geometry API (`cube`, `cylinder`, `linear_extrude`, `Solid`, `export`, ...).
  Projects import geometry from here, never from a geometry library.
- **`cadder.geometry`** has `box`, teardrop holes, small vector helpers and `load_sketch`, which reads
  2D sketches: SVG, and CPSK files solved with `params` overrides.
- **`cadder.cpsk`** works on CPSK sketches directly: `solve` (with `strict`, and the degrees of freedom
  and redundant or conflicting constraints as diagnostics) and `to_svg`.
- **`cadder.printing`** has `Tolerances` for FDM prints (clearance holes, nut traps, fits) and
  `nut_slot`, a hex pocket for a nut pressed in sideways.

### Parts

| Class (`cadder.part`) | For |
|---|---|
| `Part` | Any part: geometry from a `builder` (or a `build()` override), handles, a `print_pose` that turns it onto the bed or cutting sheet |
| `PurchasedPart` | A bought part |
| `MaterialPart` | A part with a material and, if it is checked, an [FEM specification](fem.md) |
| `PrintedPart` | A `MaterialPart` with a print profile and a build direction |

`part.solid()` is the part in its model frame, `part.print_solid()` as it is printed or cut, and
`part.mirrored()` its mirror image. A part's `kind` (`PartKind`) says how it comes to be, and with that
what lists and checks it:

| Kind | Is | Appears in |
|---|---|---|
| `PRINTED` (default) | 3D-printed | STL, print plates, printing tests, BOM |
| `CUT` | Stock cut to length | Cut list, cut plan, BOM |
| `SHEET` | Cut from sheet | Cut list, cut plan, BOM |
| `PURCHASED` | Bought | BOM |
| `REFERENCE` | Existing site geometry, such as a wall | Assemblies and studio only |

A cut or sheet part's size is measured from its geometry; its `stock` names what it is cut from.

### Handles

A `Handle` (`cadder.handles`) is a named place where a part connects: a frame whose z axis is the contact
face's outward normal, with a kind, a size and a symmetry. A group of handles, such as a hole pattern, is
a tuple. `handle`, `face_handle`, `frame_handle` and `shift_handle` make the frames; `mate` and
`mate_placement` put two handles' faces together.

### Hardware

`cadder.hardware` has vendor parts as classes whose fields are the specification. The name says what to
buy ("SHCS M5×42 (ISO 4762)"), and each class's docstring lists its handles.

| Group | Classes |
|---|---|
| Screws, nuts, washers | `SocketHeadScrew`, `HexBolt`, `HexNut`, `Washer`, `CountersunkScrew`, `TNut`, `WoodTNut` |
| Fixings | `CornerBracket`, `FurnitureFoot`, `LevelingFoot` (a swiveling pad on a threaded stud), `Hinge` (the fixed leaf and pin; `moving_leaf()` is reference geometry, placed with what it is screwed to) |
| Motion | `Bearing` (`B608`, ...), `Shaft`, `Sk10`, `Scs10uu`, `Gt2Pulley`, `Gt2Idler`, `Gt2Belt`, `SwivelPulley` (for a rope from a changing direction) |
| Profiles | `VSlot` (SVG profiles), `VWheel`, `EccentricSpacer` |
| Motors | `Nema17`, `ServoFt90m`, `ServoHorn`, `TubularMotor` (roller shutter, optional manual override) |
| Springs, dampers | `Spring`, `ConstantForceSpring` (its coil size follows from its extension), `RotaryDamper` |
| Electrical | `C14Inlet`, `Xt60Female`, `EndstopBoard` |
| Metal stock cut to length | `RectTube`, `RoundTube`, `AngleBar`, `FlatBar` (`material=` is optional): cut parts, on the cut list |

- **Standard fasteners** come from a class method per standard: `SocketHeadScrew.iso4762(5, 42)`,
  `SocketHeadScrew.din7984` (low head), `HexBolt.iso4017`, `HexNut.iso4032(4)`, `Washer.iso7089`,
  `Washer.iso7093` (large). Sizes run from M2 or M3 to M20; the dimensions alone are in the tables
  (`ISO_4032[4].height`).
- **Any other fastener** is made from its dimensions: `HexNut(7, across_flats=11, height=5.5)`. The bill of
  materials names it by them.
- **Screw lengths** are ones that are sold: `HexBolt.iso4017(8, stock_length(37.5))`,
  `through_nut_length`.
- **Stock sections** (`rect_tube_section`, ..., extruded by `along_x`) are for a project's own cut and
  welded parts.
- **Dimension tables** are `*_SPEC`.

### Materials and print profiles

`cadder.materials.MaterialLibrary` reads the project's materials TOML and its folder of print profiles
into `Material` and `PrintProfile`. A material has values along and across an axis (a print's build
direction, wood's grain); a metal's table gives only `e_mpa`, `nu` and `strength_mpa`, as
`Material.isotropic(...)` does. cadder ships no material data. The fields are explained in the
[FEM guide](fem.md#defining-a-parts-fem-spec).

### Assemblies

`cadder.assembly.Assembly` takes a function `define(asm, **parameters)`, which adds instances and connects
their handles:

| Call | Does |
|---|---|
| `asm.ground(part)`, `asm.place(part, at)` | An instance that stays where it is; `place` is for what has no natural handle |
| `asm.add(part)`, then `.connect(own, target, joint)` | An instance placed by mating two handles; joints are `Fixed`, `Revolute`, `Slider` |
| `connect(..., check=True)`, `asm.check_group(...)` | Verify that redundant handles line up |
| `asm.fasten(screw, seat, thread=...)` | Adds a screw and checks that it reaches past its thread, and not past a hole's depth |
| `asm.expose(name, handle)` | A handle of the assembly itself, for the assembly that holds it |

`assembly.model(**values)` solves the placements into an `AssemblyModel`: `walk`, `solids`, `bom`,
`problems`, `to_dict`, `assembly_tree`. `cadder check` reports the problems of every registered assembly.
An `AssemblyCheck` or a `BondedCheck` [checks strength across parts](fem.md#assembly-checks-deflections-and-play-that-add-up).

### Design rules

`design_checks()` yields `(ok, message)` pairs. `cadder check` and every export run them first, and a
broken one raises `cadder.checks.DesignError`.

### Drawings and pictures

- **`cadder.drawing`**: `SvgDrawing` makes sheets in mm with y up, at 1:1 or scaled, with dimension
  labels; `write_pdf` and `markdown_table` write the rest.
- **`cadder.drilling`** makes [drilling templates](bom-and-cut-plans.md#drilling-templates).
- **`cadder.illustrate`** draws pictures for instructions on a transparent background: take an assembly's
  `pieces`, `select` them by path or glob, `paint` them (`GHOST`, `HIGHLIGHT`), `explode` them, `place` a
  part that is in no assembly, and `render`, with arrows and letters on top. A `Picture` is saved as PNG
  or as SVG with annotations that a stylesheet can restyle. Its docstring has an example. A
  [booklet](booklet.md) does all this for you.

## Tests

cadder's pytest plugin adds the tests that every project wants from its registries, shown as
`cadder::test_...`: prints are one piece and fit the bed, handles sit on faces, FEM joints fit and regions touch the
part, assemblies build, the design rules pass. They run when pytest gets no paths; `--cadder-skip` leaves
them out.

For a project's own tests, `cadder.testing` measures solids: `volume`, `bounding_box`, `shell_count`,
`shared_volumes` (what a solid shares with each of others), `collisions` (the colliding pairs of an
assembly), `touching`, `connected_groups`, `contains` (points inside) and `handle_problems(part)`. They
work on meshes extracted once per solid, which is much faster than `volume(a & b)`.

## Extras

Optional features are extras of the cadder dependency: `cadder[diff,fem,studio]`.

| Extra | For | Also needs |
|---|---|---|
| `diff` | The [design diff](diff.md); installs nothing more, kept for the projects that name it | `make studio` once, for the HTML report |
| `docs` | [Booklets](booklet.md), and the arrows and letters `cadder.illustrate` draws into PNGs | Pango, for the PDF |
| `fem` | [FEM checks](fem.md) | CalculiX: `cadder fem-setup` |
| `photo` | [Measuring from photos](photo.md) | |
| `studio` | [cadder studio](studio.md) | `make studio` once |

`make studio` runs in a cadder checkout and needs Node.js.

## Claude Code

cadder's repository is a Claude Code plugin marketplace with one plugin, `cadder`:

| In the plugin | What it does |
|---|---|
| `cadder:fem-analyst` | A sub-agent: an independent FEM check of one or several parts (C6) |
| `cadder:design-reviewer` | A sub-agent: advice on simpler and cheaper designs (C16) |
| `cadder:sheet-metal-expert` | A sub-agent: a manufacturability review of cut-and-bent sheet metal parts (C22) |
| `cadder-project` | A skill: how to work in a cadder project |

A project enables it in its committed `.claude/settings.json`, which `cadder init` writes:

```json
{
  "extraKnownMarketplaces": {"cadder": {"source": {"source": "github", "repo": "shevron/cadder"}}},
  "enabledPlugins": {"cadder@cadder": true}
}
```

Each user installs it once: `claude plugin install cadder@cadder --scope project`. The project's own FEM
modeling notes and design brief reach the sub-agents through `Project.notes`
(`cadder part NAME --json` prints them).

**`AGENTS.md`** holds the project's instructions for AI agents. Claude Code reads it directly from version
**2.1.277**; before 2.1.281 some setups (Amazon Bedrock, telemetry disabled) don't, so use 2.1.281 or
later. It is skipped when a `CLAUDE.md` or `CLAUDE.local.md` is in the same folder or one above it. A
project that still has a `CLAUDE.md` can rename it to `AGENTS.md`.
