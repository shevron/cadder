# Getting started

## What you need

- Python ≥ 3.14 and [uv](https://docs.astral.sh/uv/), on macOS or Linux.
- On macOS, `brew install eigen boost`: the sketch solver (`planegcs`) has no macOS wheels and is
  built from source.
- Node.js, to build the page of [cadder studio](studio.md).
- Pango, for the PDF of a [booklet](booklet.md) (`brew install pango`, or the system's `libpango`).

FreeCAD is needed only to build [FreeCAD assemblies](freecad.md). The FEM solver is installed by a
command (below).

## A new project

```bash
git clone https://github.com/shevron/cadder.git
uvx --from git+https://github.com/shevron/cadder cadder init my-thing --cadder-path cadder
cd my-thing && git init && make develop && make check test
```

`cadder init PATH [--name PACKAGE] [--cadder-path CHECKOUT]` writes a complete small project. With
`--cadder-path` it installs that checkout editable, so a change there is picked up at once. Without it,
cadder comes from GitHub and no clone is needed, but then cadder studio has no page to show: it is built
in a checkout.

`make develop` runs `uv sync` and `cadder fem-setup`, which installs CalculiX for the FEM checks.

| Written | What it is |
|---|---|
| `src/<package>/params.py` | Parameters, derived values and design rules |
| `src/<package>/parts/` | An example printed part with an FEM specification, and a base plate |
| `src/<package>/assemblies/` | An assembly of the two |
| `src/<package>/materials.toml`, `profiles/` | Materials and a print profile |
| `src/<package>/project.py` | The [project](project-setup.md) that cadder's commands use |
| `tests/` | The project's own tests, beside the ones cadder generates |
| `docs/fem.md`, `docs/design-brief.md` | FEM modeling notes, and how the design is made and what matters most |
| `README.md`, `CODING_STANDARDS.md`, `AGENTS.md` | For people and AI agents; they point to cadder's rules |
| `Makefile`, `pyproject.toml` | Shortcuts (`make` lists them) and settings |
| `.claude/settings.json` | Enables cadder's [Claude Code plugin](project-setup.md#claude-code) |

## First commands

Run them in the project's folder with `uv run`, or in its activated `.venv`.

```bash
cadder check                        # design rules, assembly problems, key numbers
cadder render --inspect bracket     # pictures of a part from every side
cadder stl                          # STLs of the printed parts
cadder step                         # STEP files of parts and assemblies
cadder fem bracket --viz            # does the part hold its load?
cadder diff                         # what changed since the last commit
```

### Exporting files

`cadder export [NAMES] --format stl,step` writes parts and assemblies in one or more formats into `export/`:

| Format | Of | File |
|---|---|---|
| `stl` | Parts | A mesh, in the position it is printed in, with its lowest corner at the origin |
| `step` | Parts and assemblies | Exact geometry |
| `step-no-reference` | Assemblies | Exact geometry of the parts to make or buy |
| `bom` | Assemblies | The bill of materials as CSV |

Without names it exports the assemblies and the parts the project makes, each in those of the formats that fit it:
STL is for printed parts. A part given by name is written as STL whatever its kind. `cadder stl` and
`cadder step` do one format each, into `stl/` and `step/`.

An assembly's STEP file includes reference geometry by default. For example, `cadder step stack` writes
`stack.step` with the floor. `cadder step stack --no-reference` writes `stack-no-reference.step` without it.
This leaves out sub-assemblies made up entirely of reference geometry. It does not change individual part files.
If a part or assembly already has the name `stack-no-reference`, cadder adds `-assembly` until the name is free.
To write both at once, use `cadder export stack --format step,step-no-reference`. Without names, `cadder export`
writes the second version only for assemblies with both reference geometry and parts to make or buy.

### Pictures

`cadder render [NAMES]` draws parts and assemblies as PNG into `renders/`; `--inspect` draws them from every side.

| Option | Does |
|---|---|
| `--transparent` | Leaves out the background |
| `--crop` | Cuts the picture down to what it shows, with a small margin |
| `--scale 2` | Twice the resolution (0.1 to 4) |

The [studio](studio.md#details) makes a PNG of any view, with parts hidden or a section.

### The studio

To see it in 3D, build the studio's page once and start it:

```bash
make -C ../cadder studio
```

```bash
cadder studio
```

## Next

Change a value in `params.py`, run `cadder check` and look again. Then replace the example by your own
parts: [Setting up a project](project-setup.md) explains what they are made of, and the
[working process](working-process.md) how to go from an idea to a part worth making.
