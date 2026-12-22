# cadder

A framework for **mechanical design as code**, in plain Python. A project describes its parts, how they
connect and what they must withstand. From that one description cadder makes exact solids, STL and STEP
files, renders, bills of materials, cut plans, print plates, strength checks, FreeCAD assemblies and
illustrated assembly instructions, and shows what changed between two revisions.

## Goals

- **One model, many outputs.** Nothing is entered twice: a size is a parameter, and how many screws to buy
  follows from the assembly.
- **Assemblies by connection.** A part has handles, the places where others attach. An assembly says which
  handles meet, and cadder places the parts and reports holes that don't line up and screws that are too
  short.
- **Exact geometry.** Solids are B-reps on OpenCASCADE (through build123d), behind a small API that keeps
  projects independent of the library.
- **Checked before it is made.** Design rules, generated tests and finite-element checks say whether a part
  fits, prints and holds, and whether that is still true after a change.
- **Made for real workshops.** Printed, cut, sheet and bought parts, with the lists, plans and drawings to
  make or order them.
- **Work like software.** Text files in git, tests, reviews, a visual diff of the design; for people and AI
  agents alike.

cadder is generic and never imports a project. [plotzker](https://github.com/shevron/plotzker), a DIY pen
plotter, was the first one built on it.

## Getting started

You need Python ≥ 3.14 and [uv](https://docs.astral.sh/uv/); on macOS also `brew install eigen boost`.

```bash
git clone https://github.com/shevron/cadder.git
uvx --from git+https://github.com/shevron/cadder cadder init my-thing --cadder-path cadder
cd my-thing && git init && make develop && make check test
```

This writes a small working project: a printed bracket with a strength check, on a base plate. Try it, with
`uv run` or in the activated `.venv`:

```bash
cadder check                        # design rules and assembly problems
cadder render --inspect bracket     # pictures from every side
cadder fem bracket --viz            # does it hold its load?
cadder step                         # STEP files for other CAD programs
cadder diff                         # what changed since the last commit
```

`cadder studio` shows the project in the browser, once `make studio` in the cadder checkout has built its
page (needs Node.js). [Getting started](docs/guide/getting-started.md) goes on from here.

## Documentation

| | |
|---|---|
| [Guide](docs/guide/README.md) | Using cadder: [setting up a project](docs/guide/project-setup.md), the [working process](docs/guide/working-process.md), [FEM checks](docs/guide/fem.md), [studio](docs/guide/studio.md), [buying and cutting](docs/guide/bom-and-cut-plans.md), [booklets](docs/guide/booklet.md) and more |
| [Reference](docs/reference/README.md) | The [command line](docs/reference/cli.md), the [Python API](docs/reference/api/README.md) and the [environment variables](docs/reference/environment.md) |
| [Coding standards](CODING_STANDARDS.md) | How code is written, in cadder and in the projects built on it |
| [Design](docs/design/README.md) | How cadder works, and why |
| [Decisions](docs/decisions.md), [RFCs](docs/rfc/README.md) | What was decided, and what is proposed |
| [CPSK](docs/cpsk/spec-0.1.md) | A draft format for sketches with constraints, and its [FreeCAD addon](freecad-addon/CPSK/README.md) |

## AI agents

cadder has a [Claude Code plugin](docs/guide/project-setup.md#claude-code) with an independent FEM analyst,
a design reviewer and a guide to working in a cadder project. New projects have it enabled. Instructions for
agents are in `AGENTS.md`, which Claude Code reads from version 2.1.277 (2.1.281 in some setups).

## Contributing

[`CONTRIBUTING.md`](CONTRIBUTING.md) describes the setup, the workflow and the tests.

## License

Copyright © 2026 Shahar Evron and the cadder contributors.
[LGPL-3.0-or-later](LICENSES/LGPL-3.0-or-later.txt), for all of cadder: code, hardware models,
documentation, the CPSK format and the FreeCAD addon. See [`LICENSE`](LICENSE).
