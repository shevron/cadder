# Guide

How to use cadder in a project. Start with the first three; the others are for when you need them.

| Guide | About |
|---|---|
| [`getting-started.md`](getting-started.md) | Installing cadder, a new project, the first commands |
| [`project-setup.md`](project-setup.md) | What a project declares, the building blocks it is made of, its tests, extras and the Claude Code plugin |
| [`working-process.md`](working-process.md) | How work on a project is done: hand-over checks, design reviews, FEM checks, measuring |
| [`studio.md`](studio.md) | Looking at the project in the browser |
| [`fem.md`](fem.md) | Strength checks: writing a specification, running a check, reading the result |
| [`diff.md`](diff.md) | What changed in the design between two revisions |
| [`bom-and-cut-plans.md`](bom-and-cut-plans.md) | What to buy, cut, print and drill: bills of materials, cut lists, cut plans, print plates, drilling templates |
| [`booklet.md`](booklet.md) | Assembly instructions with pictures and numbers from the model |
| [`photo.md`](photo.md) | Measuring a part from photos |
| [`freecad.md`](freecad.md) | FreeCAD assemblies whose parts can be dragged along their joints |

`cadder help` prints this guide in the terminal, by topic and section (`cadder help fem supports`), without a project.

Look things up in the reference: the [command line](../reference/cli.md), the
[Python API](../reference/api/README.md) and the [environment variables](../reference/environment.md). How code is written is in the
[coding standards](../../CODING_STANDARDS.md); how cadder works inside, and why, in the
[design](../design/README.md).

For sketches with constraints there are the [CPSK format](../cpsk/README.md) (a draft) and its
[FreeCAD addon](../../freecad-addon/CPSK/README.md).
