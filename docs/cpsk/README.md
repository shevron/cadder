# CPSK

CPSK is a draft file format for 2D sketches with parameters and constraints. How cadder reads and solves the
files is in the [design](../design/cpsk.md).

| Document | About |
|---|---|
| [`spec-0.1.md`](spec-0.1.md) | The specification of the format, version 0.1 |
| [`freecad-mapping.md`](freecad-mapping.md) | How CPSK's elements map to FreeCAD's sketcher |
| [`freecad-conventions.md`](freecad-conventions.md) | How FreeCAD's sketcher behaves where its documentation does not say |

Beside them are the [XML schema](cpsk-0.1.xsd) and an [example](examples/plate-with-hole.cpsk). The
[FreeCAD addon](../../freecad-addon/CPSK/README.md) edits the files.
