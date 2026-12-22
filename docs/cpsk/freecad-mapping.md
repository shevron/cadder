# How FreeCAD sketches map to CPSK

What the [FreeCAD addon](../../freecad-addon/CPSK/README.md) writes on export; an import reads the same
tables backwards. "Spec" is the [CPSK specification](spec-0.1.md); D1–D9 are the addon's rules in
[`design/cpsk.md`](../design/cpsk.md#the-freecad-addon). Anything not listed is refused.

## Geometry

| FreeCAD | CPSK | Notes |
|---|---|---|
| `Part.Point` | `point` | |
| `Part.LineSegment` | `line` | |
| `Part.Circle` | `circle` | |
| `Part.ArcOfCircle` | `arc` | FreeCAD arcs are counterclockwise, as in CPSK; angles converted from radians to the document angle unit |
| Construction flag (`getConstruction`) | `construction="true"` | |
| External geometry (GeoId ≤ -3) | Construction primitive with a nested `<block/>` | Fixed in FreeCAD, so fixed in CPSK; constraints on it are remapped to the new primitive |
| Ellipse, arc of ellipse, hyperbola, parabola, B-spline | — | Unsupported |

**Primitive ids:** CPSK constraints reference primitives by id, FreeCAD by index. Export generates
`edge1`, `edge2`, … from the GeoId (FreeCAD's own `Edge<n>` naming) and `point<n>` for points,
unless an id was kept from an earlier import (D4).

## Constraints

*P*: (GeoId, PosId 1–3); *E*: (GeoId, PosId 0). All other combinations are unsupported.

| FreeCAD type and operands | CPSK |
|---|---|
| `Coincident` (P, P) | `coincident a b` |
| `PointOnObject` (P, E: line, circle, arc, axis) | `point-on point object` |
| `Horizontal` / `Vertical` (E: line) | `horizontal` / `vertical` with `of` |
| `Horizontal` / `Vertical` (P, P) | `horizontal` / `vertical` with `a`, `b` |
| `Parallel`, `Perpendicular` (E: line, E: line) | `parallel`, `perpendicular` |
| `Perpendicular` (E: line, E: circle or arc, either order) | `perpendicular a b`: the line through the center |
| `Perpendicular` (P end point of a line, P end point of an arc, either order) | `perpendicular a b` (end points) |
| `Tangent` (E, E) | `tangent` (curves) |
| `Tangent` (P end point, P end point) | `tangent` (end points) |
| `Equal` (two lines, or circles/arcs) | `equal` |
| `Symmetric` (P, P, E: line) / (P, P, P) | `symmetric` with `about` |
| `Block` (E) | `block` |
| `Distance` (E: line) | `distance of` |
| `Distance` (P, P) / (P, E: line) | `distance a b` |
| `DistanceX` / `DistanceY` (E: line) | `distance-x a=<l>.start b=<l>.end` |
| `DistanceX` / `DistanceY` (P) | `distance-x a=origin b=<p>` |
| `DistanceX` / `DistanceY` (P, P) | `distance-x a b` |
| `Radius`, `Diameter` (E: circle, arc) | `radius`, `diameter` |
| `Angle` (E: line) | `angle a=x_axis b=<l>` |
| `Angle` (E: arc) | `angle of` (sweep) |
| `Angle` (E: line, E: line) | `angle a b` |
| `Driving = False` | `driving="false"` |
| `Name` | `id` (D5 for names that are not valid identifiers) |
| `IsActive = False` | Kept in an extension element (D6) |
| `Tangent` / `Perpendicular` via a point (P, E) or (E, E, P), `Perpendicular` between two curves or at the end points of two lines or two arcs, `Angle` via a point or with PosIds, `Distance` with circles or arcs (FreeCAD 1.x), arc length, `InternalAlignment`, `SnellsLaw`, `Weight` | Unsupported in 0.1 (spec Appendix A, A12) |

FreeCAD 1.1.3 and `cadder.cpsk` solve the test cases of every row to the same geometry
([conventions](freecad-conventions.md)).

## Expressions

| FreeCAD | CPSK | Notes |
|---|---|---|
| `2 * 5 mm`, `30 °`, `30 deg` | `2 * 5mm`, `30deg` | Units: `mm`, `cm`, `m`, `in`, `°`/`deg`, `rad` |
| Unitless numbers: mm and degrees | Unitless numbers: the document units | Direct translation for `mm`/`deg` documents only (D8) |
| `-2^2` = 4, `2^3^2` = 64 (unary minus binds tighter than `^`; `^` is left-associative) | `-2^2` = −4, `2^3^2` = 512 | Translation adds parentheses in both directions (spec A14) |
| `Constraints.w` | `w` | Driving constraint values only (spec §10.5) |
| `<VarSet>.width` | `width` | D2 |
| `+ - * / ^`, `abs sqrt min max sin cos tan asin acos atan atan2`, `pi` | same | Unitless trigonometric arguments and results are degrees in FreeCAD, as in CPSK documents with `unit-angle="deg"` |
| Reference to a non-driving constraint of the same sketch | — | Refused by FreeCAD too ("Reference constraint from this sketch cannot be used"), as spec §10.5 does |
| Other functions, conditionals (`? :`), spreadsheet or other-object references, units such as `mm^2` | — | Unsupported |

FreeCAD expressions carry units, CPSK 0.1 formulas don't (spec A6). FreeCAD is
lenient here: a length × length value is accepted for a length constraint.

VarSet property types: `length` variables become `App::PropertyDistance` (signed;
`App::PropertyLength` rejects negative values), `angle` → `App::PropertyAngle`,
`number` → `App::PropertyFloat`.
