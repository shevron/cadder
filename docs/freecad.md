# FreeCAD assemblies

`cadder freecad [NAMES] [--export-only]` builds each of the project's FreeCAD assemblies
(`Project.freecad_assemblies`) into `freecad/<name>.FCStd`, a FreeCAD 1.x Assembly whose parts
can be dragged along their joints. The project derives an assembly from an assembly model, or
defines one by hand in plain Python (`cadder.freecad.model`); cadder exports and builds it. Needs FreeCAD 1.x for the build
(`freecadcmd`, found in `CADDER_FREECAD_BIN_DIR`); the export needs only PythonSCAD.

## From an assembly model

```python
from cadder.freecad.from_model import from_assembly

MACHINE_FC = from_assembly(
    MACHINE,  # a cadder.assembly.Assembly
    name="Machine",  # freecad/Machine.FCStd
    label="My machine",
    values={"position": 0.5},  # its parameters at the reference pose
    transparency={"base_plate": 60},  # percent, by part name
    metadata=metadata,  # () -> {...}, kept in the manifest
)
```

- Every part of the model's tree is a component, named after its path (`frame__beam`) and
  labeled with it (`frame/beam`), placed where the model puts it. Equal parts share one mesh.
  Its color is the instance's, else the color most of the part's faces have, else its kind's.
- The connections that move become joints of the same kind, about the target handle's axis, with
  the limits relative to the modeled value: every `Revolute`, and every `Slider` **with limits**.
  A slider without limits only sets a position (a shaft pushed into its supports): it is fixed.
- The other connections hold parts together: those parts, with the grounded instances of each
  (sub-)assembly, are the rigid bodies. The body that holds the top assembly's frame is grounded.
- A model with problems (`AssemblyModel.problems()`) is not exported.

A motion the assembly should have is a moving joint in the model, within its travel: the model
and the FreeCAD assembly can't disagree.

## Defining an assembly by hand

```python
from cadder.freecad import Body, Component, FreeCadAssembly, Joint

MACHINE = FreeCadAssembly(
    name="Machine",  # freecad/Machine.FCStd
    label="My machine",
    description="...",
    components=components,  # () -> [Component(name, solid, body, color, shape=None)]
    bodies=(Body("base", root="base_plate", grounded=True), Body("slide", root="slide")),
    joints=joints,  # () -> [Joint(kind, a, b, origin, direction, label, limits)]
    metadata=metadata,  # () -> {...}: the reference pose etc., kept in the manifest
)
```

- **Components** are the objects of the assembly: a part, a purchased part, or a group of
  fasteners (a list of solids is united), placed in the assembly frame, each in one rigid
  **body**.
- **Bodies:** each rigid body is built as one `App::Part` in the assembly holding its components,
  so the solver moves one part per body (no joint per component: a drag stays fast with hundreds
  of components); one body is grounded.
- **Joints** give the motion: `Slider`, `Revolute`, `Cylindrical`, `Ball` or `Fixed`, between two
  components, with a frame (`origin`, `direction` = the joint's z axis) in the assembly frame and
  optional `limits` (length or angle from the modeled pose). A joint between bodies carries one
  body on another; a joint inside a body (a wheel on its axle) takes its second end (`b`) out of
  the body, as a part of the assembly by itself (a `Fixed` joint inside a body is left out: the
  body holds both ends already). Don't close loops (two sliders on parallel shafts): the solver
  over-constrains.
- `Components` is a list with an `add(name, solid, body, color, ...)` shorthand.
- `assembly.check()` (run by the export) catches duplicate component names, a ground count other
  than one, unknown bodies, roots and joint ends.

## Export and build

1. **Export** (`cadder.freecad.export`): a component with a `placement` (from a model) shares the
   STL of its `shape` (the part, in its own frame). Any other component is exported to an STL. Components that
   are the same shape in another place or orientation share one STL: only proper rotations that
   map the axes onto themselves are tried (a mirror image is a different shape). The shared file
   is named after `Component.shape`, or the first component's name without a side, position or
   number suffix (`_L`, `_top`, `_2`). Output: `freecad/<name>/stl/*.stl` and
   `freecad/<name>/manifest.json`.
2. **Build** (`cadder.freecad.build`, run by `freecadcmd` with the manifest path in
   `CADDER_FREECAD_MANIFEST`; no GUI or display needed, so it runs in CI): one `App::Part` (mesh)
   per distinct shape (shared ones are hidden masters in a hidden "Parts" group, the assembly
   holds an `App::Link` per use), an `App::Part` per rigid body holding its components, the
   grounded body, the explicit joints, then `solve()`. It writes `GuiDocument.xml` into the file itself (visibility, colors and the
   joints' Python view providers, from the prototypes in `gui_document.xml`), which FreeCAD
   otherwise only stores when saving from the GUI: without it the file opens with everything
   hidden and the joints fail to recompute.

`--export-only` stops after step 1.

## The manifest (version 2)

```
{"version", "name", "label", "description", "output": "<out>/<name>.FCStd",
 "components": [{"name", "label", "body", "color", "transparency", "stl",
                 "center", "rotation" | "placement"}],
 "bodies": [{"name", "root", "grounded"}],
 "joints": [{"kind", "a", "b", "origin", "direction", "label", "limits"}],
 "metadata": {...}}
```

A component's `placement` (12 numbers: the rows of a 3×4 rotation and translation) takes the
shared mesh, in its own frame, to the component's place. Otherwise its `rotation` (a 3×3
integer matrix, row by row) about its bounding-box `center` takes the shared mesh (centered on
its bounding box) there.

## Limitations

- Parts are meshes: no faces to pick, so extra joints go on the part origins or by script.
- Travel limits are stored on the joints, but `Assembly.solve()` from a script does not enforce
  them.
- No coupled motion: no belt, gear or rack-and-pinion joints.
