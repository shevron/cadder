# Decision log

cadder's own decisions. Each has an ID that is referenced from code and docs; to change one, see
[`CONTRIBUTING.md`](../CONTRIBUTING.md). Most were first made in the
[plotzker](https://github.com/shevron/plotzker) repository while cadder lived there; its old
decision number is given for reference.

Status: ✅ decided · 🔬 on trial · 🟡 provisional.

| ID | Decision | Status | Where |
|----|----------|--------|-------|
| C1 | **cadder is a framework, separate from its projects.** It never imports a project (ruff TID251 and `tests/test_boundary.py` enforce it); its tests use their own fixture project. Since 2026-12-04 it has its own repository; a project depends on it as a package, editable from a sibling checkout during development. cadder owns the generic coding standards, the contribution process and the shared Claude sub-agents; projects reference them and add only what is their own (plotzker D36, D47) | ✅ | `README.md`, `CODING_STANDARDS.md` §5 |
| C2 | **2D sketches as SVG files** next to the module that extrudes them, loaded with `cadder.geometry.load_sketch()`; PythonSCAD stays the only 3D source (plotzker D23) | 🔬 | `CODING_STANDARDS.md` §6 |
| C3 | **Parametric sketches:** no open interchange format carries constraints, and a Python constraint module was tried and rejected; draw and constrain in a CAD tool and export the solved outline. Followed by the CPSK format and its FreeCAD addon (plotzker D24) | ✅ | [`sketch-formats.md`](sketch-formats.md), [CPSK RFC](rfc/parametric-sketch-format.md) |
| C4 | **Assemblies by connected handles, and cadder studio:** parts, assemblies and handles as the model (a part composes its geometry and carries its handles as data; hardware is `Part` subclasses; no booleans between parts); assemblies are a named tree; parts are placed by mating handles (z = the contact face's outward normal, mated faces opposite), solved as a tree of joints with redundant connections as alignment checks; parameters changeable in a local web GUI, `cadder studio`, which also holds the design diff and print plates (plotzker D28, D45) | ✅ | [`rfc/studio.md`](rfc/studio.md) |
| C5 | **FEM tools without FreeCAD:** gmsh and VTK are Python packages (the `fem` extra); CalculiX is conda-forge's build, installed by `cadder fem-setup` with py-rattler (no conda). A `ccx` of one's own (`CADDER_CCX`, `PATH`) takes precedence; FreeCAD's bundled tools are the last resort (plotzker D44) | ✅ | [`fem.md`](fem.md) |
| C6 | **The author doesn't judge their own design:** FEM checks are interpreted by an independent sub-agent (`cadder:fem-analyst`) that never edits CAD or specs; loads, limits and safety factors are never changed to make a part pass without the owner's agreement | ✅ | `CONTRIBUTING.md` |
| C7 | **Measure with the caliper, not from photos;** photos only for flat hole patterns on one face, and their results are *assumed* until checked (plotzker D39) | ✅ | [`photo.md`](photo.md), `CONTRIBUTING.md` |
| C8 | **Licensing:** all of cadder (code, hardware models, docs, the CPSK format and the FreeCAD addon) is LGPL-3.0-or-later; no headers in source files (plotzker D40) | ✅ | [`LICENSE`](../LICENSE) |
