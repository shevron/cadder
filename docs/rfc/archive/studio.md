# RFC: assemblies by connected handles, and cadder studio (a web GUI for cadder projects)

| | |
|---|---|
| **State** | **IMPLEMENTED** |
| **Version** | 1.0 |
| **Created** | 2026-12-01 |
| **Updated** | 2026-12-22 |
| **Decisions** | C4 ([`decisions.md`](../../decisions.md)); G1–G18 below |
| **Design** | [`design/object-model.md`](../../design/object-model.md), [`design/studio.md`](../../design/studio.md), [`design/freecad.md`](../../design/freecad.md) |

> An archived record: it says what was proposed and learned, not how cadder works now. Phases 1–8 were
> done on 2026-12-02. The ideas of §9 are not planned; one that is taken up gets its own RFC.
> Written while cadder was developed inside the [plotzker](https://github.com/shevron/plotzker)
> repository, whose gantry and carriage are the running examples.

## 1. Goal

Two connected pieces of work in `cadder` (generic, tested on the fixture project; `plotzker` is
migrated as a consequence):

**A. A formal object model.** cadder's porcelain becomes **parts, assemblies and handles**:
a part is its geometry plus a name, metadata and typed handles; hardware is parts too; an
assembly says *which handles connect*, not where each solid sits in space: "the screw's seat
sits on the carriage's axle counterbore", "the wheel turns on the axle", "the gantry slides
along the Y rails". PythonSCAD solids become the plumbing underneath. From the model cadder
derives the concrete forms: PythonSCAD solids (renders, fit checks, the diff), a FreeCAD
assembly with joints, a bill of materials, and checks (screw lengths, hole alignment, joint
limits).

**B. cadder studio**, a local web GUI (`cadder studio`), to:

1. Browse the project as a tree: top assemblies → sub-assemblies → part instances (printed
   parts and hardware alike), plus a flat list of parts.
2. Show any node in 3D (orbit, pan, zoom, section plane), highlighted in its parent's context.
3. Click a solid (or a tree row) for its information: name, class, description, instance path,
   material, profile, volume, bounding box, mass estimate, FEM status, source module, its
   **handles** (listed and drawn in 3D) and its **connections** (which handles mate with what,
   with which freedom).
4. The same for assemblies: description, bill of materials, sub-assemblies, parameters.
5. Change an assembly's parameters (joint positions such as the gantry and carriage travel, the
   pen up or down, build options) with sliders and see the result.
6. Download a part's STL in print orientation, and an assembly's printable parts laid out on
   print beds.
7. Hold the design diff (a second main tab), replacing the separate viewer.

## 2. Decisions so far

| # | Decision |
|---|---|
| G1 | Assemblies are an explicit **named tree** (not flat lists of tagged solids). |
| G2 | Parts and sub-assemblies are placed by **connecting handles** (mates with degrees of freedom), not by coordinates. Coordinates remain an escape hatch (§4.9). |
| G3 | **Reuse libraries over maintaining our own code**, also in the front end. A JS build step (npm, wrapped in a Make target) is fine. |
| G4 | Assemblies have **parameters the GUI can change** (joint values and build options). |
| G5 | The **print bed size** is set in the GUI (a settings tab) and kept in the browser (`localStorage`); its default comes from the project. |
| G6 | **Front end: Lit + Web Awesome + plain three.js** (option A in §5.2), built with Vite and TypeScript. No React; Vue only if the panels outgrow hand-written components. |
| G7 | **Placement by a tree of joints**, no general constraint solver: one grounded instance, placements multiplied along the connections; redundant connections are alignment checks (§4.6). Closed loops with free motion are left to FreeCAD. |
| G8 | **Handle direction convention:** z is the contact face's outward normal; a connection puts the faces together (origins coincide, z axes opposite). A connection can override it (`aligned=True`: z axes the same way) (§4.2). |
| G9 | A part's geometry and handles are in one **model frame**; its **`print_pose`** turns it onto the print bed. This replaces `MaterialPart.analysis` and the separate `*_installed()` functions (§4.3). *(Revised: was an `installed` handle on the print geometry.)* |
| G10 | **Server: FastAPI**, served by uvicorn on 127.0.0.1, in a `studio` extra (§5.1). |
| G11 | **Source changes:** the page says the sources changed and offers a reload button. Automatic reload may come later as an option. |
| G12 | **Built front-end files are not committed.** `make studio` builds them; wheels include them (§5.2). |
| G13 | **Print plates are packed on the server**, in `cadder.layout`, shared with the `cadder plates` command so projects can use it from Make (§5.4). |
| G14 | The command and package are called **`cadder studio`** / `cadder.studio`. |
| G15 | **The object model is `Component` (`Part`, `Assembly`), `Handle` and `Instance`.** A `Part` composes its geometry (a PythonSCAD `Solid` today) and adds a name, metadata and handles; cadder's own code works with parts and assemblies, and reaches solids through them. PythonSCAD is the geometry layer, not the model (§4.1). |
| G16 | **Handles are data on the component**, in its model frame, not attributes on solids (§4.2). |
| G17 | **Hardware is parts:** `cadder.hardware` provides `Part` subclasses (`SocketHeadScrew`, `Bearing`, `Nema17`...); what a part is comes from its class and fields, not from tags on a solid (§4.4). |
| G18 | **Geometry is combined last:** no booleans between parts; an assembly is instances with placements, and solids are combined only where an output needs it (§4.8). |

## 3. What exists today, and the gap

| Piece | Today | Gap |
|---|---|---|
| `Part` | a registry entry: name, description, `build() -> Solid` (print orientation), FEM data (`MaterialPart`, `PrintedPart`) | No handles; an installed geometry only through a second callable (`analysis`) |
| Hardware | functions returning solids (`shcs(5, 42)`); since phase 1 with handles and an identity stored as solid attributes | Not parts: no common type with printed parts, so the tree, BOM and info panel would need two paths |
| Handles | 4×4 matrices stored as solid attributes (`set_handles`), following transforms; used with `.align(handle)`; 13 plotzker parts set them | Only reachable by building the geometry; metadata squeezed into string attributes; no place for them on a `Part` |
| `Assembly` | `build() -> list[Solid]`: anonymous colored solids | No names, no nesting, no connections |
| Sub-assemblies | functions (`carriage_assembly(ecc_rot)`) spliced into the parent's list | Nesting and parameters lost |
| Parts in assemblies | `x_carriage_installed()` (designed frame) vs `x_carriage()` (print orientation) are separate functions | No link between an instance in an assembly and its print-oriented STL |
| FreeCAD assembly | `plotzker/freecad_assembly.py` (480 lines) re-cuts the machine into components, bodies and joints by hand | Duplicates the assemblies |
| Diff | matches assembly instances by geometry, labels them by volume | Would be exact with names |
| Diff viewer | one self-contained HTML file, hand-written WebGL2 | Our own code to maintain (G3) |

**PythonSCAD findings** (1.1.2 in this venv; phase 1): matrix attributes follow `rotate`,
`translate`, `mirror` and `align`; string attributes survive transforms; **booleans merge the
attributes of all their operands** (the first operand wins on equal names); **`multmatrix`
fails** (a `SystemError`) on a solid with any non-matrix attribute, while `solid.align(matrix)`
does the same transform and works (cadder's `place_in_frame` uses it; worth reporting upstream).
These quirks are why the model keeps nothing on solids (G16): handles and identity are fields of
the part, and solids are only geometry.

## 4. The object model

Prior art: Onshape's *mate connectors* and mates, FreeCAD 1.x Assembly's *joint coordinate
systems* (JCS) and joints, URDF's links and joints. All three describe an assembly as frames on
parts plus typed connections between them, which is the model proposed here.

### 4.1 Components, parts and instances

```
Component                 name, description, handles, to_dict()
├── Part                  + solid() (cached) from build(), print_pose, stl
│   ├── PurchasedPart     bought, not made: kind=PURCHASED (C9)
│   │   └── Hardware      fields = spec; name = designation; standard handles   (cadder.hardware)
│   │       └── SocketHeadScrew, HexNut, Bearing, Nema17, VWheel, ...
│   └── MaterialPart      + material, FEM spec
│       └── PrintedPart   + print profile, build direction
└── Assembly              + parameters, build(AssemblyBuilder); its handles are the ones it exposes

Instance                  a component used in an assembly: a name (unique among siblings),
                          the component, its connections and its solved placement
```

- **A part is what something is; an instance is where it is.** A `Part` holds its geometry and
  handles in its own model frame and never a placement. An assembly holds instances: twenty
  identical screws are one `SocketHeadScrew(5, 42)` and twenty instances. That gives one mesh
  for all of them (instanced in the GUI), one BOM line, one FreeCAD component reused.
- **One way to get geometry, for every part:** `part.solid()`, the same method on a printed
  part, a screw or a project's PSU. It builds lazily and caches: building a printed part takes
  seconds, and listing, solving, the BOM and most checks never need it. Subclasses provide the
  geometry by overriding `build(self) -> Solid` (all hardware classes do); the base `build()`
  calls the part's `builder` callable, which is how a project registers a part without a
  subclass (`PrintedPart(name="x_carriage", builder=x_carriage, ...)`; today's `build` field,
  renamed so it doesn't clash with the method). No free functions return a part's solid.
- **Equality comes from the part's fields**, not its geometry: two `SocketHeadScrew(5, 42)` are
  equal. That's the key for the mesh cache and the BOM.
- **Solids stay behind the part.** Code that consumes geometry (renders, STL export,
  `cadder.testing`, the studio's meshes, FEM) gets it from parts and assemblies. Inside a
  part's `build`, PythonSCAD is used freely, as today. A second geometry backend would need
  only the part's geometry methods (a mesh, a bounding box, an STL); no backend protocol is
  added until one exists.
- **Subclasses add behavior where it pays:** a screw knows its length and the thread engagement
  it needs (§4.7, `fasten`); a printed part knows its material and FEM spec (as today).

### 4.2 Handles

A handle is a named frame (origin + x, y, z axes) **declared on a component** (G16), in its
model frame, with what may connect to it:

```python
@dataclass(frozen=True)
class Handle:
    matrix: Matrix
    kind: str = ""  # empty: connects to anything (a reference frame)
    size: float | None = None  # nominal size of what fits: the screw's thread, the shaft's diameter
    symmetric: bool = False  # round: the clocking about z is free
    extra: Mapping[str, float] = field(default_factory=dict)  # a hole's depth, a clamped thickness
```

`component.handles` maps a name to a `Handle` or a tuple of them (a pattern: `axle_top`, addressed
as `axle_top[0]`, `axle_top[1]`...). Handles are computed from the same specs as the geometry,
**without building it**, so the tree, the solver, the BOM and the connection checks run before
(or without) any meshing.

- **Direction convention (G8):** a handle sits on a contact face, its **z axis is the face's
  outward normal** (pointing away from the material), and its x axis sets the clocking. A
  hole's handle is at the hole's entrance with z pointing out of the part; a screw's `seat`
  handle is at the underside of its head with z pointing down the shank (the outward normal of
  that face). **Mating puts two faces together: origins coincide, z axes opposite, x axes
  aligned** (or free, for a symmetric handle). Physical, and the same rule for screws in holes,
  shafts in bores, a plate on a plate. A connection can override it where a handle's natural
  frame points the other way (`aligned=True`: z axes the same way), and it can turn the clocking
  (`angle`); FreeCAD and Onshape have the same per-joint flip, so both export.
- **`kind` and `size`:** what may connect to the handle. *Axial* kinds (`screw_seat`,
  `countersunk_seat`, `screw_tip`, `hole`, `countersink`, `threaded_hole`, `nut`, `nut_trap`,
  `washer`, `bearing_face`, `bore`, `shaft`, `shaft_end`, `spring`, `eccentric_boss`) connect to
  each other when their sizes match; any other kind (`face`, `nema17_face`, `servo_horn`,
  `belt_end`, `vslot_end`, or a project's own such as `tool_plate`) connects only to the same
  kind; a handle without a kind connects to anything. So cadder rejects an M3 screw in an M5
  hole, and the GUI can list what fits a handle.
- **Handles and geometry are declared separately**, so they could drift apart.
  `cadder.testing.handle_problems(part)` catches that: material just behind each handle's face,
  none just beyond it. cadder's tests run it on every hardware class; a project runs it on its
  registered parts.

Standard handles of the hardware classes (§4.4), positions and directions as implemented in
phase 1:

| Hardware | Handles |
|---|---|
| `SocketHeadScrew` | `seat` (under the head), `tip` |
| `CountersunkScrew` | `head` (top of the head, z up: mates **flush** with a countersink, `aligned=True`), `tip` |
| `HexNut`, `Washer`, `Spring`, `Bearing`, `Gt2Pulley`, `Gt2Idler` | `bottom`, `top` |
| `TNut` | `top` (against the slot's lips), `bottom` |
| `Gt2Belt` | `start`, `end` |
| `Shaft` | `start`, `end` |
| `VSlot` | `start`, `end`, `top` (the top face at the start) |
| `Sk10` | `base`, `holes` (2, on the flange), `base_holes` (2, under the base), `bore_front`, `bore_back` |
| `Scs10uu` | `base`, `top` (the top face's center, x along the shaft), `top_holes` (4, threaded), `bore_front`, `bore_back` |
| `Nema17` | `face`, `holes` (4, threaded), `boss`, `shaft_tip` |
| `ServoFt90m` / `ServoHorn` | `bottom`, `tabs` (2), `tab_tops` (2, on a mounting wall), `horn` / `servo` (the fitted horn), `holes` (the arm's) |
| `VWheel` | `front`, `back` |
| `EccentricSpacer` | `plate` (hex face on the boss axis), `wheel` (wheel-side boss end on the bore axis), `bore` (plate-side boss end on the bore axis, where the axle bolt enters) |

### 4.3 A part's frames and print orientation

A part's geometry and handles are in one **model frame**, the one its author builds it in.
`print_pose` (a matrix, identity by default) turns the model frame onto the print bed (G9):

- **STL and plates:** the geometry placed by `print_pose`.
- **Assemblies:** the geometry and handles as they are; the solver places them.
- **FEM:** `frame="installed"` is the model frame, `frame="output"` the print pose.
  `MaterialPart.analysis` (13 plotzker parts) and the separate `*_installed()` functions go away.
- A part designed in print orientation, as most are today, keeps `print_pose` at identity and
  its handles in the print frame; that works the same in assemblies.

`part.mirrored(normal, name=...)` gives the mirror image: geometry and handles mirrored together
(the handles become left-handed, which mating supports), `mirror_of` set for the FEM.

The geometry is the same, so FEM verdicts should stay valid. If their hashes change with the
serialized spec, the parts are re-checked as for any spec change ([CONTRIBUTING §FEM checks](../../guide/working-process.md#fem-checks)).

### 4.4 Hardware is parts

`cadder.hardware` provides `Hardware` classes (a `PurchasedPart`): frozen dataclasses whose
fields are the spec, whose `build()` makes the geometry from them, with the standard handles of
§4.2 (`standard_handles()`) and the name from `designation()`. They replaced the functions
(`bearing(spec) -> Solid` and the others), which are gone (phase 2):

| Today | Class |
|---|---|
| `shcs(size, length)`, `countersunk_screw(...)` | `SocketHeadScrew(size, length)`, `CountersunkScrew(size, length, head_dia)` |
| `hex_nut`, `washer`, `t_nut`, `spring` | `HexNut(size)`, `Washer(size)`, `TNut(size, thickness)`, `Spring(outer_dia, inner_dia, length)` |
| `bearing(B608)` | `B608` itself: `Bearing(bore, outer_dia, width, code)` is the part, and `B608`... are instances |
| `gt2_pulley`, `gt2_idler`, `gt2_belt(length)` | `Gt2Pulley()`, `Gt2Idler()`, `Gt2Belt(length)` |
| `shaft(spec, length)`, `sk10`, `scs10uu` | `Shaft(length, dia)` (the spec class became the part), `Sk10()`, `Scs10uu()` |
| `nema17(length)`, `servo_ft90m`, `servo_horn` | `Nema17(length)`, `ServoFt90m()`, `ServoHorn()` |
| `vslot_x`/`vslot_y(length, size)`, `vwheel`, `eccentric_spacer(rot)` | `VSlot(length, size)` (along +X), `VWheel()`, `EccentricSpacer(rot)` |

- The **name** is the designation, made from the fields ("SHCS M5×42 (ISO 4762)"). It is the
  BOM line and the info panel title. Nothing is attached to the solid.
- A project's own bought parts (a PSU, a controller board) subclass `PurchasedPart` the same way,
  or use it directly with a `builder` and handles. (plotzker's endstop board and PSU are still
  functions; they move over in phase 4.)
- `VSlot` is modeled along +X, as `vslot_x` was; `vslot_y` (unused) is a placement now.
- `EccentricSpacer(rot)` keeps its turn as a field for now: the turn moves the bore inside an
  unturned hex, which a connection's `angle` (turning the whole spacer) doesn't reproduce
  exactly. Phase 4 decides when the carriage assembly moves over.

### 4.5 Connections (mates)

An assembly is a list of **instances** (parts and sub-assemblies) and **connections** between
their handles:

| Joint | Free motion (in the target handle's frame) | Value |
|---|---|---|
| `Fixed` ✅ | none | — (an offset along z and an angle about z may be given: a gap, a washer, a clocking) |
| `Revolute` ✅ | rotation about z | angle (degrees, right-handed) |
| `Slider` ✅ | translation along −z: **into the target**, from a shaft's or rail's end face (whose z points out of it) along the shaft or rail; usually `aligned` | distance |
| `Cylindrical` | both | angle, distance |
| `Planar` | translation in x, y and rotation about z | x, y, angle |
| `Ball` | rotation about the origin | three angles |

Each moving joint has **limits** and a **current value**. The definition gets the assembly's
parameters (§4.7) and puts them into its joints (`Slider(position, limits=(0, 80))`); the value
is what the GUI's sliders change. A connection checks its handles' kinds and sizes (§4.2) when
it is made. Phase 3 implemented `Fixed`, `Revolute` and `Slider` (§8: add the others when an
assembly needs them).

Mating is always a rigid motion: handles are matched by origin, z and x, with y taken as z × x
(`cadder.handles.right_handed`). A mirrored part's left-handed handle mates without the part
being mirrored back.

**Right-hand parts modeled in the left-hand frame** (phase 4). A part whose print pose mirrors
it (`Part.model_mirrored`: its model, FEM spec and handles are in its left-hand twin's frame,
and the real part is the mirror image) mates through the one reflection that matches the
handles, and is grounded with a mirroring `at`. Everything connected to it mates rigidly, so
hardware is never mirrored: a machine's right side is built in the machine frame with its real
hardware, not as a mirror image of the left side. `handedness_problems` (in `cadder check`)
reports any part placed as its mirror image, and any mirror-image model placed unmirrored.
Handles that a part on the mirrored side mates with keep their x axis in the mirror plane where
the clocking matters (the slider's slot: x up; a belt clamp's: along the belt). A part modeled
in a mirrored frame of its own is the same case: plotzker's pen-holder parts are modeled in a
head frame with d = −y, so they too are mirror-image models, grounded with a mirroring `at`.
`AssemblyBuilder.check_group(own, targets)` checks a hole pattern whatever its numbering (a
mirrored part's pattern is numbered the other way).

### 4.6 Solving: a tree of joints, plus checks

No general constraint solver (G7). Grounded instances (`ground`, `place`) are placed in the
assembly's frame; every other instance has exactly one placing connection, and these must form
a **tree** from the grounded ones (an instance placed twice, one never placed, or a loop is an
error that names the instances). Each instance's placement is
then a product of matrices along its path:

```
placement(B) = placement(A) · H_A · J(value) · flip · H_B⁻¹
```

where `H_A`, `H_B` are the handles, `J` is the joint's motion at its current value (with a
connection's `offset` and `angle`), and `flip` turns z around (faces together; identity for an
`aligned` connection). This is `cadder.handles.mate_placement`. It is exact, fast (only handles are needed, no
geometry) and easy to explain in an error message. A sub-assembly is solved in its own frame;
its exposed handles are where its parent connects it.

**Redundant connections are checks, not constraints.** A plate held by four screws is placed by
one connection; the other three are declared `check=True`: cadder verifies that the handles
already line up (origins within 0.02 mm, axes and clocking within 0.1°; a check slider may be
anywhere along its axis, a check revolute at any angle) and reports the ones that don't
(`fixture: cover.holes_bottom[1] doesn't line up with sled.holes[1]: 2.00 mm off`).
This turns today's implicit "the holes should line up" into an explicit check: hole patterns
that don't match between two parts are found by `cadder check`, not at assembly.

Closed loops with free motion (a four-bar linkage, a belt) are out of scope for the Python
solver; they still export to FreeCAD, whose solver handles them.

### 4.7 Assemblies, sub-assemblies and parameters

```python
# the API as built in phase 3 (cadder/tests/fixture/src/demo/slide.py is a working example)
CARRIAGE = Assembly(
    name="carriage",
    description="X carriage with wheels, eccentric spacers, axle bolts and belt clamps",
    parameters=(Parameter("ecc_rot", default=0, unit="deg", range=(0, 360)),),
    define=_carriage,
)


def _carriage(asm: AssemblyBuilder, ecc_rot: float) -> None:
    plate = asm.ground(X_CARRIAGE)  # its model frame at the assembly's origin
    for i, axle in enumerate(plate.handles("axle_top")):
        spacer = asm.add(EccentricSpacer(), name=f"spacer_top_{i}")
        spacer.connect("plate", axle, Fixed(angle=ecc_rot))
        wheel = asm.add(VWheel(), name=f"wheel_top_{i}")
        wheel.connect("back", spacer.handle("wheel"), Revolute())  # turns freely
        bolt = asm.add(SocketHeadScrew(5, 42), name=f"axle_bolt_top_{i}")
        bolt.connect("seat", wheel.handle("front"), Fixed())
    for i, mount in enumerate(plate.handles("belt_clamps")):
        asm.add(BELT_CLAMP, name=f"belt_clamp_{i}").connect("mount", mount, Fixed())
    asm.expose("tool_plate", plate.handle("tool_plate"))  # the assembly's own handles
    asm.expose("beam_rail", plate.handle("rail_axis"))
```

- `asm.add(component, name=..., color=...)` returns an instance (named after the component
  when no name is given: `shcs_m3_8_iso_4762`, then `..._1`); `instance.handle(name)` (or
  `handle(name, i)`, `handles(group)`) refers to one of the component's handles, wherever the
  instance ends up. `asm.ground(component, handle_name, at=matrix)` puts a handle (or the
  origin) at fixed coordinates; `asm.place(component, at=matrix)` is the escape hatch (§4.9).
- **Sub-assemblies are instances too**, connected by the handles they `expose`:
  `asm.add(CARRIAGE, ecc_rot=0).connect("beam_rail", beam.handle("rail"), Slider(x))`.
  The tree keeps them as nodes, so the GUI can open, isolate and download them.
- **Parameters** (G4) are of two kinds, and the GUI treats them differently:
  - *joint values* (gantry and carriage position, pen up/down, a wheel's turn, `ecc_rot`
    above): only the placements change, recomputed in milliseconds without rebuilding any
    geometry;
  - *build options* (a beam stub's length, which tool head): the assembly is built again
    (seconds); meshes of unchanged parts come from the cache (parts compare by their fields,
    §4.1).
- **Patterns:** a handle group (`axle_top`) connects element by element.
- **Screws** (phase 4): `asm.fasten(screw, seat, thread=..., joint=, engage=)` adds a screw with
  its head on `seat` and **checks its length** after solving: its tip must reach `engage` past
  `thread` (a nut's face toward the head, a threaded hole's entrance; of a group, the handle on
  the screw's axis), and no further than the thread handle's `extra["depth"]`. `engage`
  defaults to the handle's `extra["engage"]`, else the nut's height (its `top` to `bottom`),
  else the screw's diameter. Nuts and washers are added and connected as usual, before it;
  the clamped stack is whatever the solved placements put between the seat and the thread.
  A printed part's nut trap is a `nut_trap` handle on the wall the nut bears on (z into the
  pocket); a nut's face is pressed onto it. A screw that joins two units (the beam bolts, a
  bracket's wood screws) is fastened where both are: the units expose the seat and the
  thread, and the model remembers which instance handle an exposed one is
  (`exposed_refs`), so a nut inside a sub-assembly still sets the engagement.
- Unique names among siblings; a node's **path** (`machine/gantry/carriage/wheel_top_0`) is its
  identity everywhere: GUI URLs, the diff, tests, FreeCAD component names.

### 4.8 Geometry is combined last

Composition is logical; solids are combined only at the output, and only where the output needs
it (G18):

- **Inside a part,** CSG is how its geometry is made. That stays code, as today.
- **Between parts, no booleans.** An assembly's outputs are its instances: each part's solid
  placed by its instance's placement, with its color. Renders and fit checks
  (`cadder.testing.touching`, `connected_groups`) take that list. A print plate's STL holds
  several separate bodies, with no union.
- **Parts don't cut each other.** Holes come from the specs, not from cutting with a hardware
  part. Cutting a part's holes from the hardware connected to it is a possible later step
  (§9).

### 4.9 Escape hatches and migration

- `asm.place(component, at=matrix, name=...)`: an instance at fixed coordinates (a Fixed
  connection to the assembly frame). Lets plotzker's assemblies move over gradually and covers
  geometry that has no natural handles (a belt run, a cable).
- `Part(name=..., description=..., builder=lambda: some_solid)` wraps an ad-hoc solid, so
  anything an assembly shows is a part (with a name, for the tree).
- `Assembly.build` returning `list[Solid]` kept working (a flat, unnamed assembly) until every
  plotzker assembly was migrated; it was removed at the end of phase 4 (the design diff still
  reads it from old revisions).
- The hardware functions went in phase 2, with no wrappers: plotzker's calls (about 80) became
  `SocketHeadScrew(5, 42).solid()` and the like in the same change, checked by the design diff
  (no part or assembly changed). Its assemblies move to instances of those parts in phase 4.
- Handles set on solids (`set_handles`, 13 plotzker parts) were read into the part's handles
  while its part was migrated; cadder's solid-attribute helpers went at the end of phase 4.
- Existing handles are reviewed against the direction convention when their part is migrated.

### 4.10 Keep the model plain data

Components, handles, instances, connections, joints and parameters are frozen dataclasses with
a plain-data form (`to_dict` / `from_dict`), like `Part.to_dict` today. A hardware part
serializes as its class and fields. Phase 3 has `to_dict` (`AssemblyModel.to_dict`: the tree,
placements, connections, exposed handles, problems); `from_dict` waits for the editor. The GUI and the diff need this now. A future rule-based
assembly editor (§9) needs it to read and write assemblies without running or rewriting Python.

### 4.11 What is derived from the model

| Output | How |
|---|---|
| PythonSCAD solids (renders, `cadder.testing` fit checks, diff snapshots) | Each instance's part solid × its placement, with its color (§4.8) |
| FreeCAD assembly (`.FCStd`) | Parts → components (one per distinct part); instances → their links; handles → JCS; connections → FreeCAD joints of the same kind and limits; rigid groups → bodies. Replaces most of `plotzker/freecad_assembly.py` and could replace `cadder.freecad.model`'s hand-written components and joints |
| Bill of materials | Instances counted by part (equal parts are one line) and by subtree |
| Checks (`cadder check`, and before every export) | Kind compatibility (when connecting), redundant connections line up, joint values and parameters within limits, every printed instance is the registered part of its name (phase 3); screw lengths (with `fasten`, phase 4) |
| Motion sweeps (later) | Interference at the joints' limits (the gantry at both ends of its travel) |
| Other formats (later) | glTF with node names (the GUI could load it directly), URDF |

## 5. The GUI

### 5.1 Architecture

```
browser app (built with Vite, served as static files by cadder)
        │ JSON + binary meshes
cadder studio server (FastAPI on uvicorn, 127.0.0.1)
        │
build worker subprocess (imports the project, builds assemblies, solves placements, meshes; cached under build/studio/)
```

- **Server:** `cadder studio [--port] [--open]`, a FastAPI app (G10) in the `studio` extra.
  FastAPI is an ASGI application and has no server of its own: something has to listen on the
  port. `fastapi run` / `fastapi dev` start uvicorn too, so uvicorn is what runs it either way;
  it is a small pure-Python dependency and fine for one local user. `cadder studio` calls
  `uvicorn.run(app, host="127.0.0.1", port=...)` directly, so there's no separate command to
  learn. Request and response models give the OpenAPI schema the front end's types come from.
- **Build worker:** a subprocess imports the project, so a crash or a hang in project code
  never takes the server down, and a source change is picked up by restarting it. The tree and
  placements come from handles alone and are ready at once; meshes follow per part, cached by
  part (its fields, §4.1), keyed by a hash of the project's sources.
- **Reload (G11):** the server watches the source folders (`watchfiles`, the library uvicorn's
  own `--reload` uses) and tells the page; the page shows "sources changed" with a **Reload**
  button, which restarts the worker and reloads the current view, keeping the selection and
  parameters. Automatic reload can be added later as a setting.
- **API (sketch):**

| Endpoint | Returns |
|---|---|
| `GET /api/project` | name, parts, assemblies (with parameters), settings defaults (bed size) |
| `GET /api/assembly/{name}?params` | the tree: nodes (path, name, part id, placement, color), handles, connections, BOM |
| `POST /api/assembly/{name}/solve` | new placements for changed joint values (no geometry) |
| `GET /api/part/{id}` | the part's `to_dict()` (as `cadder part --json`) plus volume, bbox, mass, handles, source module |
| `GET /api/part/{id}/mesh` | its mesh in its model frame (binary, or glTF/GLB) |
| `GET /api/part/{id}/download/{format}`, `GET /api/assembly/{name}/download/{format}`, `GET /api/assembly/{name}/plates.zip?bed=...` | downloads (§5.4) |
| `/api/diff/...` | §5.5 |

A part is meshed once and drawn as many times as it has instances (the machine has dozens of
identical screws and wheels).

**As built (phase 5):**

- `GET /api/assembly/{name}?values={"gantry_position": 0.3}` (a JSON object) builds the
  assembly with those parameter values; a slider sends a new request (the page coalesces a
  drag into the latest value), so there is no separate `solve` endpoint yet. The scene has the
  nodes with world placements, the connections with both handles' frames, the BOM, the
  problems and a label (name, class, kind, description, fields) per part.
- Part ids are slugs of the part's name (`x-carriage`), with `-2`, `-3`… for different parts of
  the same name (a pressed endstop board, a belt of another length); the BOM shows the fields
  that tell them apart.
- Meshes are binary `CDM1`: counts, float32 positions, uint32 indices, an RGBA palette and a
  palette index per triangle (PythonSCAD's colors; a part without its own colors is drawn in
  its kind's color: printed, purchased, made, other). Cached under
  `build/studio/meshes/<sources hash>/`.
- Reload: `GET /api/status` (worker generation, `changed`) is polled every 2 s rather than
  pushed; `changed` compares the sources' hash with the one the worker loaded, so a save just
  before a reload isn't reported again. `POST /api/reload` restarts the worker.
- `server.py` (routes, watching), `worker.py` (the subprocess and its pipe), `handlers.py` (the
  requests, run in the worker), `scene.py` (JSON and mesh encoding).
- The page: tree (assemblies expanded into their nodes, parts, search), three.js view (click
  picks the deepest node, again or alt-click its parent; fit, sections, edges, ghost,
  isolate, and an eye on each tree row that hides its parts; "List hardware" keeps purchased
  parts out of the tree but in the view; the selection's handle triads and connection markers), information panel,
  parameter sliders; view and selection in the URL hash, settings in `localStorage`.

### 5.2 Front-end stack (G3, G6)

The app is mostly a 3D viewer whose scene comes from data (the tree and placements), plus a few
panels. A framework's main gain, declarative UI, matters for the panels, much less for the 3D
view; three.js's own add-ons already cover what react-three-fiber/drei or TresJS would wrap.

| Option | UI | 3D | Weight | For | Against |
|---|---|---|---|---|---|
| **A. Lit + Web Awesome (chosen)** | Lit (~5 KB) for our few components; **Web Awesome** (successor of Shoelace, MIT core) for the ready-made ones: tree, tabs, split panels, sliders, inputs, dialogs | three.js directly, with its add-ons | smallest | Standard web components, no framework to learn; the UI library has a tree and split panels built in; nothing ties the 3D code to a framework | Tree isn't virtualized (fine for hundreds of nodes, with lazy expansion); a smaller ecosystem than Vue's |
| B. Svelte 5 + Threlte | Svelte, plus a component library (or Web Awesome) | Threlte (three.js for Svelte) | small (compiled away) | Light, pleasant reactivity | Fewer ready-made components; Threlte adds a layer over three.js |
| C. Vue 3 + TresJS + PrimeVue | Vue; PrimeVue has Tree, TreeTable, Splitter, Slider, Tabs, DataTable | TresJS (three.js for Vue), Cientos helpers | medium | Largest set of ready-made components after React; virtualized tree | A framework to keep current; TresJS is one more layer |

**Decided: A** (G6). The 3D view uses three.js directly:

| Need | From |
|---|---|
| Orbit, pan, zoom | `OrbitControls` (three.js add-on) |
| Axis gizmo in the corner | `ViewHelper` (add-on) |
| Picking | `Raycaster` |
| Many identical screws and wheels | `InstancedMesh` / `BatchedMesh` |
| Section planes | renderer clipping planes |
| Edges, handle triads, connection lines | `EdgesGeometry`, `AxesHelper`/`ArrowHelper`, `Line2` (add-on) |
| Labels on handles | `CSS2DRenderer` (add-on) |
| Selection outline | `OutlinePass` (add-on) |
| Meshes from the server | `GLTFLoader` (add-on), if shapes are served as GLB |
| Fit to selection | a few lines on `Box3` (or `camera-controls`, MIT, if we want animated fits) |

Around it:

| Need | Library |
|---|---|
| Build, dev server with API proxy, single-file export for the diff report | **Vite** (+ `vite-plugin-singlefile`), **TypeScript** |
| Shared state (selection, parameters), settings in `localStorage` | a small store: Lit's `@lit/context` with signals, or `nanostores` + `@nanostores/persistent` |
| Routing (selection in the URL) | the hash, read and written by the store (no router needed) |
| API types | generated from the server's OpenAPI schema (`openapi-typescript`) if the server is FastAPI |

- Sources in `cadder/studio-app/` (npm project). `make studio` builds them into
  `cadder/src/cadder/studio/static/`, which is git-ignored (G12) and included in wheels by the
  build. Development needs Node.js: `make studio` once, or `npm run dev` (Vite with the API
  proxied to `cadder studio`). Without built files, `cadder studio` stops with a message that
  says to run `make studio`, and `cadder diff` prints its text summary and skips the HTML report
  with the same hint.
- **Layout:** top bar (project, tabs **Browse** / **Changes** / **Settings**, build state);
  left: tree with search; center: 3D view with toolbar (fit, section X/Y/Z, edges, show handles,
  show connections, isolate, ghost the rest); right: info panel; bottom or side: the assembly's
  parameters as sliders and fields.
- **Selection:** a click in 3D selects the deepest node; a modifier or repeated click climbs to
  the parent; the selection is in the URL (`#/assembly/machine/gantry/carriage/x_carriage`).
- **Handles and connections in 3D:** the selected instance's handles as small RGB axis triads
  with labels; its connections as lines between the paired handles, colored by joint type,
  with the free axis drawn (an arc for revolute, an arrow for slider).

### 5.3 Information panel

One panel for every part; what it shows follows the part's class (its `to_dict()`):

| Selection | Shows |
|---|---|
| Any part instance | path; part name, class, description; volume, bbox; source module; handles (kind, size, position); connections (to which handle of which node, joint, value, limits); quantity in the current assembly |
| … a printed part | + material, profile, build direction, mass estimate, STL and STEP downloads; its FEM check: verdict, fresh or stale, the latest result's criteria and pictures, a button that runs it ([FEM](../../guide/fem.md#running-a-check)) |
| … a purchased part | + its fields (size, length, standard) |
| Assembly | description, parameters, BOM (click a row to highlight those instances), exposed handles, check results, STEP, BOM and plates downloads |

### 5.4 Downloads and the print layout

- **Part:** its STL in print orientation (its geometry placed by `print_pose`, §4.3), or its STEP
  file in its model frame (as `cadder step`).
- **Assembly or sub-assembly:** one STEP file with every part in place, at the parameter values
  shown (purchased and reference parts included, as `cadder step`), or its BOM as CSV.
- **Print plates:** the printed parts of the subtree (`kind=PRINTED`, C9) counted by part, laid out on beds
  of the size from the settings tab (G5; default `Project.print_bed_mm`) with a gap between
  them, packed on the server (G13) by `cadder.layout` with a packing library (`rectpack`),
  turned 90° where that fits better. A zip with one STL per plate (separate bodies, §4.8) and a
  parts list. The same code is the CLI command `cadder plates ASSEMBLY [--bed 220x220]
  [--gap 5] [--out DIR]`, which a project can call from its Makefile. 3MF with plates later.

**As built (phase 6):** a part's footprint is the bounding rectangle of its print geometry;
`pack` tries a few of rectpack's algorithms and orders (MaxRects, Guillotine, Skyline; by
area, perimeter, longer or shorter side) and keeps the first with the fewest plates (the
plotter's 30 printed parts: two 220 × 220 beds, where rectpack's default needs three). Parts
printed differently (`print_setup`: material and print profile) are packed on plates of their
own. Parts may touch the bed's edges; a part that fits no bed, or is taller than
`Project.print_height_mm`, is listed and left out (`cadder plates` then exits with 1). A plate's STL is the parts' meshes side by side (one body each), written
by cadder, not PythonSCAD. `cadder plates` writes into `plates/<assembly>/` (replacing older
plates there). The studio lays out the shown assembly's plates on request (with its parameter
values, and the bed and gap from the settings), draws them from above (hovering a part
highlights it in 3D) and links the zip. Endpoints:
`GET /api/assembly/{name}/plates?values=&bed=220x220&height=200&gap=5` (JSON)
and `.../plates.zip`.

**Download menu:** the Details panel has one Download button with a menu of formats. They are the
tables `PART_FORMATS` and `ASSEMBLY_FORMATS` of `cadder.studio.downloads` (key, label, hint, file
suffix, media type, a function that returns the bytes): `GET /api/project` lists them for the menu,
`GET /api/part/{id}/download/{format}` and
`GET /api/assembly/{name}/download/{format}?values=&path=` serve them. A new format (3MF) is a
writer and an entry in a table. An assembly's STEP file is `<name>_assembly.step` where a part has
the same name. The file is made in the build worker, which answers one request at a time: the page
waits for a large assembly's first exact build.

### 5.5 The diff in the same app

- **Changes** tab: choose revisions A and B (recent commits, branches, `WORKTREE`); the diff
  runs in the background with progress; the views of today's report (changes, overlay, swipe,
  before, after, section) are rebuilt on the shared 3D components; changed nodes are badged in
  the tree, unchanged ones ghosted.
- Instances match by node path when both revisions have the model, by geometry otherwise.
- `cadder diff --open` keeps producing one self-contained, shareable HTML file: the same app
  built with `vite-plugin-singlefile` and the diff data embedded. The hand-written
  `diff/viewer/viewer.html` is retired.

**As built (phase 7):** `cadder.diff.run.run_diff` runs a whole diff for both `cadder diff` and
the studio. The studio runs it in a subprocess of its own (`cadder.studio.diffjob`):
`GET /api/revisions`, `POST /api/diff?a=&b=` (starts it, replacing any running one),
`GET /api/diff` (state and step, polled), `GET /api/diff/data` (`report_data`, meshes included).
Assembly snapshots store each item's node path and part (from `Assembly.model().walk()`), and
instances match by path when every item has one; a path's shape counts as moved only if it is
the old shape shifted (or turned), so a hole moved inside a part is a modification. The page's
`<cadder-changes>` element (`changes.ts`, its 3D view `diffviewer.ts`) is the Changes tab and,
built alone from `report.html` with `vite-plugin-singlefile`, the report: `write_report` puts the
data in its `<script type="application/json" id="cadder-diff">`. The 3D view draws each mode in
passes (three.js layers) with the depth cleared between them; translucent meshes get a depth
pre-pass so only their nearest surface shows. The Browse tree marks changed parts, assemblies
and nodes of the shown assembly once a diff is loaded. Not carried over from the old viewer:
the list's thumbnails and the dark theme.

## 6. Module layout (cadder)

```
cadder/src/cadder/
  component.py         # Component (name, description, handles, to_dict)
  part.py              # Part (solid(), build(), print_pose, mirrored), PurchasedPart, MaterialPart, PrintedPart
  handles.py           # Handle, kind compatibility, mate_placement; frame helpers (solid-attribute helpers until plotzker is migrated)
  assembly/            # was assembly.py
    model.py           # Assembly, Parameter, joints, Connection, Instance, AssemblyModel (placed solids, BOM, walk, to_dict)
    builder.py         # AssemblyBuilder (define), solving along the joint tree, check connections, registration_problems
    fasten.py          # screw/nut/washer stacks and screw-length checks (phase 4)
    checks.py          # AssemblyCheck (FEM budgets across parts; unchanged)
  freecad/             # + from_assembly(): FreeCadAssembly from the model
  hardware/*.py        # PurchasedPart classes with standard handles
  layout.py            # print-bed packing (studio and `cadder plates`)
  studio/
    server.py, worker.py, handlers.py, scene.py   # FastAPI app, build subprocess, its requests, tree/mesh encoding
    static/            # built front end (git-ignored, G12)
cadder/studio-app/     # front-end sources (Vite, TypeScript, Lit, Web Awesome, three.js)
```

## 7. Phases

Each phase ends with `make check`, `make test`, cadder tests on the fixture project, and
cadder's README and docs updated.

| # | Phase | Done when |
|---|---|---|
| 1 ✅ | **Handles with kinds** (`Handle`, kind compatibility, `mate_placement`, the convention) and standard handles on all `cadder.hardware` models, checked by `handle_problems`. Its storage on solids (metadata attributes, `identify`, `hardware_info`) is replaced in phase 2 | Tests check every hardware model's handles against the convention, and a screw mated to a plate's hole sits flush |
| 2 ✅ | **Object model**: `Component`, `Part` with handles as data, `solid()` / `build()` on every part, `print_pose`, `mirrored`; `PurchasedPart` and the hardware classes (§4.4) replacing the hardware functions; `handle_problems(part)`; plotzker moved over mechanically (`build` → `builder`, `analysis` → `print_pose` on 13 parts, about 80 hardware calls → classes). Fixture project parts get handles | Tests run `handle_problems` on every hardware class and fixture part; hardware parts compare by fields; plotzker's design diff shows no change and FEM verdicts are still valid (or re-checked) |
| 3 ✅ | **Assembly model and solver**: instances, connections, joints, parameters, sub-assemblies, tree solving, redundant-connection checks, placed solids/BOM derivation, legacy list assemblies still accepted. Fixture project gets a nested assembly with a sliding joint, screws, a hole pattern and a mirrored pair | Tests cover placement math, flips, joint values and limits, a misaligned hole reported, BOM counts |
| 4 ✅ | **Migrate plotzker**: parts' handles onto their `Part`s, then assemblies module by module (carriage → gantry → y_drive → pen_holder → psu_mount → baseboard/loom → skeleton/machine), `place()` where handles don't exist yet; solid-attribute handles removed | Renders and plotzker tests unchanged; hole-alignment checks pass (or real misalignments fixed with the user) |
| 5 ✅ | **Studio, read-only**: server, worker, scene API, reload notice, Vite app with tree, 3D view, picking, info panel, handles and connections, parameter sliders | `cadder studio` browses the fixture project and plotzker; the gantry slides with its slider |
| 6 ✅ | **Downloads**: part STL, assembly plates, `cadder plates` | `carriage` and `machine` plates fit the bed with the right quantities |
| 7 ✅ | **Diff tab** and single-file report from the same app; diff matches by node path | `cadder diff --open` and the Changes tab show the same results; old viewer removed |
| 8 ✅ | **FreeCAD from the model** | `plotzker/freecad_assembly.py` reduced to what the model can't express; the `.FCStd` builds and moves as before |

Phase 5 can start against phase 3's fixture project while phase 4 is in progress.

**As built (phase 8):** `cadder.freecad.from_model.from_assembly(assembly, name=..., values=...,
transparency=..., metadata=...)` returns a `FreeCadAssembly` whose components, bodies and joints
are found when it is exported. Every part of the tree is a component named after its path
(`carriage__wheel_top_0`, labeled `carriage/wheel_top_0`) with its placement; equal parts share
one mesh (a mirroring placement shares the mirrored mesh). A `Revolute`, and a `Slider` with
limits, is a FreeCAD joint about the target handle's axis with its limits relative to the
modeled value; a slider without limits only sets a position. The other placing connections,
and each assembly's grounded instances with its frame, join parts into rigid bodies (union by
connection); the body with the top frame is grounded. The model's placing connections are a
tree, so no loop is closed. The manifest (version 2) gives such components a `placement` and a
`label`. plotzker's machine model gained the gantry's and carriage's slides (they were
grounded at their positions); the carriage connects to the beam through a reference handle
(no kind: a frame off the material, which `handle_problems` doesn't check).

## 8. Risks

- **API churn for projects:** hardware functions become classes (about 80 calls in plotzker),
  `build` becomes `builder` and `analysis` becomes `print_pose` (13 parts), handles move from
  solids to parts (13 parts). The first three are mechanical and done together in phase 2,
  checked by the design diff; the handles move one module at a time in phase 4.
- **Handles drifting from geometry**, now that they are declared next to it rather than carried
  by it: `handle_problems` on every registered part in the project's tests.
- **FEM verdict hashes** may change with the serialized spec (`analysis` → `print_pose`): the
  parts are re-checked ([CONTRIBUTING §FEM checks](../../guide/working-process.md#fem-checks)); the geometry itself doesn't change.
- **Handle convention migration:** plotzker's existing handles have their own conventions, and
  ~50 `.align()` calls rely on them. Mitigated by `place()` and by migrating one assembly at a
  time with the renders compared (the diff tool shows any moved instance).
- **Over-design of the model:** keep the first version to Fixed/Revolute/Slider plus `place()`,
  add joint kinds when an assembly needs them, and add no geometry-backend abstraction until a
  second backend exists.
- **Front-end dependency churn:** pin versions with the lockfile; the libraries are mainstream.

## 9. Roadmap beyond this RFC, and non-goals

Possible later growth (not planned yet; the design above shouldn't block them):

- **2D sketch editing** of CPSK files (`cadder.cpsk`): draw and constrain a sketch, solved by the
  same PlaneGCS solver, saved as `.cpsk` next to the module that extrudes it.
- **Rule-based assembly editing:** add instances, connect handles, set joints, limits and
  parameters in the GUI, written back as assembly data (hence §4.10). The kind table and
  "what fits this handle" (§4.2) are the first pieces of it.
- **Holes from connections:** cut a part's clearance holes and nut traps from the hardware
  connected to its handles, at the output stage (§4.8).
- **Other geometry backends** behind `Part` (§4.1).
- Automatic reload on source changes (G11), motion sweeps, glTF/3MF exports.

Non-goals: **3D geometry editing** (3D geometry stays code), a general constraint solver (G7),
multi-user or remote serving.

## 10. Open questions

None at the moment. New ones go here as **Q** items until decided.
