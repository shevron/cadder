# Overview

cadder is a Python framework for mechanical design as code. A **project** is a Python package that
describes parts and assemblies; cadder turns that one description into STL and STEP files, renders,
drawings, bills of materials, cut plans, strength checks, FreeCAD assemblies and instructions.

## One model, many outputs

```
                 project (Python): parameters, parts, assemblies, FEM specs, stock
                                         │
                        object model: parts · handles · assemblies
                                         │
        ┌──────────────┬─────────────────┼──────────────────┬───────────────────┐
   geometry        placements       bill of materials    FEM spec         connections
   STL, STEP       renders          BOM, cut list        verdicts         FreeCAD joints
   print plates    fit checks       cut plan             pictures         booklet steps
        └──────────────┴─────────────────┴──────────────────┴───────────────────┘
                         command line · studio · tests · booklets
```

Nothing is entered twice. A size is a parameter; a hole pattern is a set of handles; how many screws
to buy follows from the assembly.

## The project

A project defines one `cadder.project.Project` and names it in its `pyproject.toml`
(`[tool.cadder] project = "mypackage.project:PROJECT"`). It holds **registries**: parts, assemblies,
checks, stock, drilled boards, FreeCAD assemblies.

- **Registries are functions or `"module:ATTRIBUTE"` strings, imported on first use.** Help and
  listings import no geometry, and a subprocess (a FEM export, an old revision in a diff) can load the
  project from its `spec` alone.
- **cadder never imports a project** (C1). The dependency goes one way, enforced by ruff and
  `tests/test_boundary.py`.
- **Generated tests.** cadder's pytest plugin adds the checks every project wants (prints are one
  piece and fit the bed, handles sit on faces, FEM joints fit and regions touch the part, assemblies build) from the
  registries, so a project gets them for each new part (`cadder.testing.project_tests`).

## Layers

A module uses those above it or beside it, not those below (type hints aside).

| Layer | Modules |
|---|---|
| Geometry | `cadder.cad`, `geometry`, `regions` |
| Object model | `handles`, `component`, `materials`, `naming`, `joints`, `part`, `hardware`, `assembly` |
| Derived data | `bom`, `ledger`, `cutlist`, `cutplan`, `layout`, `loads` |
| Project | `project`, `checks` |
| Outputs | `render`, `step`, `formats`, `drilling`, `fem`, `freecad`, `diff`, `illustrate`, `docs`, `testing` |
| Front ends | `cli`, `studio` |

Beside them, `cpsk_core` stands alone (standard library only) with `cadder.cpsk` on top of it, and
`cadder.photo` measures parts from photos.

- **The logic is in the library, not in a front end.** `cadder.bom`, `cadder.layout` and
  `cadder.cutplan` return data; the command line writes files from it and the studio sends it to the
  page. Both show the same numbers because neither computes any.
- **Import cycles are errors** (`tests/test_import_cycles.py`), and so is slow start-up:
  build123d is imported when the first solid is built (`tests/test_import_cost.py`).

## Subprocesses

Three kinds of work run in processes of their own:

| Work | Why |
|---|---|
| The studio's build worker, its diffs and FEM checks | A crash or hang in project code must not take the server down; new code needs a new interpreter |
| Each revision of a design diff | Two versions of one package can't be imported together |
| The FEM geometry export, meshers, solver and VTK pictures | Tessellation settings are read at import; meshers and solvers crash and hang |

## What is committed

Outputs are generated and git-ignored (`Project.outputs`), with two exceptions that are records, not
outputs: `fem/verdicts.toml` (which geometry and spec passed, [`fem.md`](fem.md)) and the optional IPN
ledger ([`bom.md`](bom.md)).
