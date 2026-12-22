# CPSK sketches

CPSK is an open XML format for 2D sketches with constraints, variables and formulas. A designer draws
in FreeCAD, and Python loads the same file with other values. The format itself is specified in
[`cpsk/spec-0.1.md`](../cpsk/spec-0.1.md), a draft; this is how cadder implements it.

**Why a format:** SVG and DXF hold solved outlines without their constraints, and the CAD programs'
own files are tied to them. Constraints written in Python were tried and rejected: they can't be drawn,
and gain little over plain code (C3).

```
.cpsk file ─► cpsk_core: document ─► compiled sketch ─► cadder.cpsk: solve ─► SVG ─► cadder.cad
                 ▲
                 └── FreeCAD addon: export and import
```

## `cpsk_core`: the format without a solver

- **Standard library only, Python 3.11 syntax,** because FreeCAD's Python runs it too. There is one
  parser, not one for each side.
- **The document is lossless** (`document`): formulas as written, comments, order, metadata and unknown
  content. A file can be read, changed and written back.
- **Compiling is a separate step** (`reader`): references, nesting and formulas are checked and
  evaluated into a `Sketch`. Problems are `Diagnostic`s with a code and a line.

## `cadder.cpsk`: solving and export

The solver is PlaneGCS (`planegcs`), the one FreeCAD's Sketcher uses, so both give the same geometry from
the same start. Solving starts from the stored coordinates, which pick the solution when there are
several. Remaining degrees of freedom and redundant or conflicting constraints are diagnostics, and `strict`
makes them errors. The result is exported as an SVG profile, which `load_sketch` reads like any drawn one.

## The FreeCAD addon

`freecad-addon/CPSK/` adds `.cpsk` to FreeCAD's File menu ([its README](../../freecad-addon/CPSK/README.md)).
Its package `cpsk_freecad` runs in FreeCAD's Python and is not in cadder's wheel.

- **It doesn't solve.** FreeCAD solves after an import, and an export takes FreeCAD's coordinates.
- **The mapping never touches FreeCAD:** it works on a plain-data snapshot of the sketch, so both
  directions are tested without FreeCAD.
- **What can't be expressed is refused,** all problems listed together. An export is compiled before it
  is written, so a broken file is never saved.

The rules its code refers to by number:

| | Rule |
|---|---|
| D1 | The addon uses `cpsk_core`, not a parser of its own |
| D2 | Variables are the properties of one FreeCAD `VarSet` per sketch |
| D3 | The addon lives in this repository while the format is a draft |
| D4 | What FreeCAD has no place for (ids, metadata, limits, formulas as written) is kept in a hidden property, so an unchanged file exports unchanged |
| D5 | Constraint names that are not CPSK identifiers are refused, not renamed |
| D6 | Deactivated constraints are kept in an extension element that other readers skip |
| D7 | Expressions CPSK can't express are refused, not frozen into numbers |
| D8 | Only documents in millimeters and degrees are imported |
| D9 | Ids that FreeCAD reads as units (`t`, `h`) are renamed on import and restored on export |

How FreeCAD's geometry, constraints and expressions map to CPSK is in
[`cpsk/freecad-mapping.md`](../cpsk/freecad-mapping.md); how FreeCAD behaves, as measured, in the
[conventions](../cpsk/freecad-conventions.md).

## Not covered

Ellipses and B-splines, tangency at a point on a curve, and documents in other units. The addon isn't
published in FreeCAD's Addon Manager: `make freecad-addon` links it into a local FreeCAD.
