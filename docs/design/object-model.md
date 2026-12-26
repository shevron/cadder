# The object model

A project is made of **parts** and **assemblies**. Both are *components*: a name, a description and
**handles**, the places where other components connect. An assembly says which handles connect, not
where each solid sits. Decision C4; code: `cadder.component`, `part`, `handles`, `hardware`, `assembly`.

```
Component                 name, description, handles
├── Part                  geometry (build, solid), print_pose, kind
│   ├── PurchasedPart     bought, not made
│   │   └── Hardware      the fields are the spec; standard handles
│   └── MaterialPart      material, optional FEM spec
│       └── PrintedPart   print profile, build direction
└── Assembly              parameters, a function that defines it; its handles are those it exposes

Instance                  a component used in an assembly: its name there and its placement
```

## Parts

- **A part is what something is; an instance is where it is.** A part holds geometry and handles in
  its own *model frame* and never a placement. Twenty equal screws are one part and twenty instances:
  one mesh, one line in the bill of materials, one shape in a STEP file.
- **`part.solid()` is the only way to its geometry,** for a print and for a screw alike. It builds on
  first use and is cached. Subclasses override `build()`; a plain `Part` takes a `builder` function.
  Listing, solving, the BOM and most checks build nothing.
- **Parts are equal when their fields are,** not their geometry. That is the key of every cache.
- **`kind` says how it is made** (C9): `PRINTED`, `CUT`, `SHEET`, `PURCHASED` or `REFERENCE` (existing
  geometry, shown but never listed, C11). It is a field, not a class, because it is independent of
  whether a part has a material and a FEM spec. What is exported, laid out, listed and tested follows
  from it.

### Frames

| Frame | Used by |
|---|---|
| Model frame: as the author builds it | Handles, assemblies, STEP, FEM with `frame="installed"` |
| Output frame: the model turned by `print_pose` onto the bed or cutting sheet | STL, print plates, cut list, FEM with `frame="output"` |

`part.mirrored(...)` mirrors geometry and handles together.

### Hardware

`cadder.hardware` classes are frozen dataclasses whose fields are the spec
(`SocketHeadScrew.iso4762(5, 20)`). Their geometry, handles and BOM identity all come from the fields. No
function returns a bare solid of a bought part.

A fastener's fields are its actual dimensions, so any can be made; a class method per standard
(`HexNut.iso4032(4)`) reads them from that standard's table. `standard` is a field too: a fastener that
follows one is named by it on the bill of materials, any other by its dimensions.

## Handles

A handle is a named frame on a component with what may connect to it: `matrix`, `kind`, `size`,
`symmetric` and `extra` values such as a hole's depth. A name may stand for a group (a hole pattern).

**Convention.** A handle sits on a contact face. Its **z axis is the face's outward normal**, pointing
away from the material; its x axis sets the clocking. A hole's handle points out of the hole; a
screw's `seat` points down its shank. **Mating puts two faces together:** origins coincide, z axes are
opposite, x axes aligned. It is one rule for a screw in a hole, a shaft in a bore and a plate on a
plate.

- **`kind` and `size` say what fits.** *Axial* kinds (`hole`, `screw_seat`, `bore`, ... in
  `handles.AXIAL_KINDS`) connect to each other when their sizes match; other kinds only to the same
  kind; a handle without a kind to anything. An M3 screw in an M5 hole is an error when it is
  connected.
- **Handles are computed from the same parameters as the geometry, without building it.** They could
  drift apart, so `cadder.testing.handle_problems` checks that there is material just behind each
  handle's face and none just in front.

## Assemblies

An `Assembly` has a `define` function that receives a builder and the assembly's parameters:

```python
def _slide(asm: AssemblyBuilder, position: float) -> None:
    rail = asm.ground(RAIL)
    sled = asm.add(SLED)
    sled.connect("bore", rail.handle("end"), Slider(position, limits=(0, 80), aligned=True))
    asm.expose("top", sled.handle("top"))
```

- **Sub-assemblies are instances too,** connected by the handles they expose.
- **An instance's path** (`gantry/carriage/wheel_0`) is its identity everywhere: the studio's URLs,
  the diff, STEP and FreeCAD names, booklet patterns.
- **Parameters** are joint positions or build options. Changing a joint position only recomputes
  placements; unchanged parts keep their meshes either way.

### Solving is a walk along a tree

There is no constraint solver. Grounded instances are fixed; every other instance has exactly one
placing connection, and these form a tree. A placement is a product of matrices:

```
placement(B) = placement(A) · handle_A · joint(value) · flip · handle_B⁻¹
```

This is exact, takes milliseconds, needs no geometry, and an error can name the instances: placed
twice, never placed, or in a loop.

**Redundant connections are checks, not constraints.** A plate on four screws is placed by one; the
other three are connected with `check=True`, and cadder reports those that don't line up (0.02 mm,
0.1°). `check_group` compares a whole pattern whatever its numbering. Hole patterns that don't match
are found by `cadder check`, not at the bench.

Joints are `Fixed`, `Revolute` and `Slider`. A closed loop with free motion (a linkage, a belt) can't
be expressed.

### Screws

`asm.fasten(screw, seat, thread=...)` places a screw and checks its length after solving: the tip must
reach far enough past the thread, and no deeper than the hole. The clamped stack is whatever the
placements put between the seat and the thread, so a thicker plate makes a short screw an error.

### Mirrored parts

Mating is always a rigid motion, so hardware is never mirrored. A right-hand part may be modeled in its
left-hand twin's frame, with a mirroring `print_pose` (`Part.model_mirrored`): it is then placed by the
one reflection that matches the handles. `handedness_problems` reports a part placed as its mirror
image, which doesn't exist, and a mirrored model placed unmirrored.

## Geometry is combined last

Booleans are how one part is made. **Between parts there are none:** an assembly's output is its
instances, each solid placed. Parts don't cut each other either; a hole comes from its parameters. A
union would lose names, colors and counts, and cost time at every change.

## Plain data

Handles, joints, connections, parameters and instances are frozen dataclasses with a `to_dict()`.
The studio, the diff, `cadder part --json` and FEM spec hashes read that form. There is no way back
from data to an assembly: Python is the only source.

## What is derived from the model

| Output | From |
|---|---|
| Renders, fit checks, diff snapshots | Each instance's solid at its placement |
| BOM, cut list, print plates | Instances counted by part |
| STEP | The tree, with one shape per distinct part ([`geometry.md`](geometry.md)) |
| FreeCAD assembly | Moving connections as joints, the rest as rigid bodies ([`freecad.md`](freecad.md)) |
| Exploded pictures and booklet steps | Which faces are in contact, and their normals ([`booklets.md`](booklets.md)) |
| `cadder check` | Alignment, limits, screw lengths, handedness, unregistered prints |

## Checks across parts

A part's FEM check holds its neighbors rigid. Two things in `cadder.assembly` cover what that misses:
`AssemblyCheck` adds up the deflections of several parts and the play between them, and `BondedCheck`
solves joined parts (glued, or pressing on each other) in one model ([`fem.md`](fem.md)).
