# FEM checks

How cadder checks that a part (or several parts joined together) withstands its loads: how to write
a part's FEM specification, how to run a check, and how to read a result. Code: `cadder.fem` (the
runner), `cadder.part` (the specification), `cadder.regions` (where loads, supports and limits act).
A project keeps its own list of which parts need a check, its materials and print profiles, and its
shared load values.

## When a check is needed

After a **new structural part**, or a **significant change** to one, and after changing its FEM
spec. Significant means anything that affects the load path: thickness, ribs, holes, fillets,
material, print profile, print orientation. Clearance tweaks and cosmetic changes don't count.

The `structural` flag on a `MaterialPart` is what counts; `cadder fem-status` lists every part
with its state: no material or FEM data yet, no spec yet, never checked, the last verdict, or
**STALE** when the part's properties or its geometry changed since that verdict.

## Defining a part's FEM spec

Any `MaterialPart` (a plate, a tube cut to length, a purchased part; its `kind` says which) can
be checked; a `PrintedPart` adds the print profile and its knockdowns. The part is registered in the project's `parts` registry, and
`cadder part NAME [--json]` prints it.

A bracket that one M4 screw clamps to a plate, with 50 N on top of its wall. `foot` and `screw` are the part's own
handles:

```python
from cadder.joints import Screwed
from cadder.part import DisplacementLimit, FemSpec, Force, LoadCase
from cadder.regions import Box

TOP = Box((-1, -1, 34.5), (6, 31, 35.5), facing=(0, 0, 1))  # the top face of the wall

fem = FemSpec(
    load_cases=(LoadCase("push", "5 kg on top of the wall", (Force(TOP, (0, 0, -50)),), "assumed"),),
    joints=(Screwed(face="foot", screws=("screw",), preload_n=300, friction=0.2, source="assumed"),),
    displacement_limits=(DisplacementLimit("top", TOP, 0.2),),
)
```

Say how the part is held with [joints](#joints). Write [supports](#supports) yourself only for what no joint describes.

### Frame

`frame="installed"` (the part's assembly frame, easiest for loads; the part then
gives that geometry as `analysis`) or the default `"output"` frame of its `build` (shown as
`"print"` for a printed part). `build_direction` is the layer normal pointing up from the bed,
in that frame: layers are perpendicular to it. Printed parts are transversely isotropic about
it (`material_axis`).

### Material

A `Material` (C10) is transversely isotropic about its axis, the part's
`material_axis` (a print's build direction, wood's grain, a profile's extrusion direction, a
panel's normal): `e_axial_mpa` / `e_transverse_mpa`, `nu_axial` (contraction along the axis
under a stress across it, CalculiX's ν13: for wood ν_TL ≈ ν_LT · E_T / E_L, about 0.02; a value
the moduli can't have is rejected) / `nu_transverse`, `g_axial_mpa` (shear in planes containing the axis),
`strength_axial_mpa` (tension along the axis: a print's interlayer strength),
`strength_transverse_mpa` (in tension, and in compression unless
`strength_transverse_compression_mpa` is given: wood's f_c,90 is several times its f_t,90),
`strength_bending_mpa` (optional: bending along the axis, wood's f_m, well above its f_t,0),
`shear_strength_mpa` (shear in planes containing the axis: between
a print's layers), `sustained_factor`. `Material.isotropic(e_mpa=, nu=, strength_mpa=, ...)`
(in TOML: a table with `e_mpa`, `nu`, `strength_mpa`) makes a metal; its shear strength
defaults to `strength_mpa / √3` and its sustained factor to 1.

**Units.** mm, N, MPa, degrees, mm/s².

### Regions

`cadder.regions` has `Box` and `Cylinder` (axis x, y or z; `inner_radius`
makes a ring). Loads and supports act on the **surface** that a region covers; a region may cover
part of a face (the covered area is sampled, so it doesn't depend on the mesh). `facing` keeps
only faces whose **outward normal** points that way (within `facing_tol_deg`), so to push on a
hole wall in +x use `facing=(-1, 0, 0)`. Displacement limits look at the **mesh nodes** inside
the region. Keep regions to a real contact area; a project's tests can check that each one
touches its part (`cadder.testing`).

### Loads

A `LoadCase` holds loads: `Force` (total vector, spread over the covered area; `bearing=True` for
an axle in a bore: the share of each face falls off with the cosine of its angle to the force), `Moment` (a pure
couple as linearly varying forces), `Acceleration` (inertia of the whole part). Give each case a
`source`; keep `assumed=True` until a number is measured. `sustained=True` for loads that act
continuously (belt tension, a spring): they are judged against the material's creep-reduced
strength. Keep magnitudes shared between parts in one project module, not repeated per part.

### Joints

A joint says what holds the part, by the names of the part's handles. The check makes the
supports from it and from the part's geometry. They are in `cadder.joints`, and go into `FemSpec.joints`:

| Joint | Use it for | What the check makes of it |
|---|---|---|
| `Screwed(face=, screws=, preload_n=, friction=, source=)` | A face screwed to something stiffer | A base that only pushes, each screw's head pressing with the preload, friction round each screw |
| `Resting(face)` | A face that only lies on something | A base that only pushes, without friction |
| `Pinned(at)` | A hole on a pin, or a pin in a hole | The wall is pushed along its radius only. The part turns on the pin and slides along it |
| `Glued(face)` | A face glued or welded down | The whole face is held in every direction |

```python
joints = (
    Screwed(
        face="foot", screws=("screw_left", "screw_right"), preload_n=2000, friction=0.15, source="M5 at 2 N·m, dry"
    ),
)
joints = (Pinned("pivot", shoulder_dia=14), Resting("stop"))
```

- **Handles:** a face's lies on it. A screw's is of kind `"hole"`, lies where the head sits and has the screw's `size`.
  A pin's lies at the mouth of its hole (or at the pin's end, kind `"shaft_end"`), with its diameter as `size`. A group
  of handles is one name. In a bonded check a handle is `"<member>/<handle>"`.
- **The face** is all of the part's surface in the handle's plane that faces the same way. Where the neighbor covers
  only a piece of it, give that piece as a box: `within=Box(...)`.
- **`preload_n` and `friction` have no default.** They count as assumed until you set `assumed=False`, with a `source`
  that is a measurement or a data sheet. A screw tightened with the torque T pulls with about T / (0.2 × d).
- **`head_dia`** is the diameter that presses on the part: give a washer's, or that of a head that isn't a socket head
  (ISO 4762). The pressure is taken to spread at 30° from there through the part, and friction acts
  where it reaches the base.
- **`Pinned`** holds the part along the pin, both ways, if you give the `shoulder_dia` of a washer, a collar or a
  shoulder at the handle. Otherwise something else must.
- **Not enough on its own:** `Resting` and `Pinned` leave the part free to slide or turn. The check says so before it
  meshes, and how.
- **Names:** results name a joint after its first handle (`foot`), or its `name`. Its supports are `foot/base`,
  `foot/screw head`, `foot/screw friction`. The report lists the joints, with the size of the face and of each head that
  was found: read that once.
- **A joint that doesn't fit is an error** before the part is meshed: a handle that doesn't exist, no face there, a hole that isn't in
  the face, no room for a head. `pytest` finds it too (`test_fem_joints_fit_the_part`).
- **Only along x, y and z** of the spec's frame, like the supports.
- **Not covered,** to be written as supports: countersunk heads, a base that gives, play, a pin that reaches only part
  of its hole, a screw held by something that moves.

#### Slip of a screwed joint

A screwed face is held sideways by friction only. Each load case gets a criterion `slip/<joint>` for each `Screwed`:
the force along the face at the screw that carries most, in N, against what friction holds there.

- **The force at a screw** comes from the reactions of the whole joint, shared as in a bolt group: the force evenly,
  the moment about the middle of the screws by their distance from it and by the friction round each.
- **What holds** is friction × preload at each screw. Where the load lifts some of the face off its base, it is
  friction × the force that is left there, shared evenly. A load that presses the face on its base adds nothing.
- **PASS** up to 85 %, **MARGINAL** up to 100 %, **FAIL** beyond (reason `slip`). No safety factor is added:
  choose the friction and the preload low instead.
- **One screw hardly holds a turn.** Friction acts only a few mm from its axis, so a force 30 mm beside an M4
  counts about seven times. Two screws, a pin or an edge to lie against hold it.
- **After a slip** a screw's shank would come to bear on its hole. That isn't modeled: the other results of that
  load case are for a joint that holds.

Example: 80 N pulls along the face, through the middle of two screws of 300 N each, friction 0.2. Each
carries 40 N, and friction holds 0.2 × 300 = 60 N: 67 %, PASS. Beside the middle by 50 mm it would FAIL.

### Supports

A `Support` is a region held fixed in the directions marked in `constrain`. Make the set
statically determinate (no rigid-body motion) and say in the description what it stands for.
The check makes sure they hold the part before meshing: a spec whose supports and held rigid
bodies leave it free to slide or turn (a mechanism, which CalculiX would only report as a
singular system) fails with an error naming the motion, e.g. *it can turn about the axis along
(1, 0, 0) through pin and roller*. Elastic, push-only and radial supports count as holding
(push-only ones once in contact); a screw's preloaded seat counts along its screw only after the
preload, so the part must be held along the screw by something else while it is applied. A
bonded check is one body.

For a screwed, resting, pinned or glued face, use a [joint](#joints) instead. A face held in every direction is glued, not screwed (see
[Pull at the supports](#pull-at-the-supports)).

#### Push-only supports: a part resting on a base

A support with `pushes` (an axis
direction, e.g. `(0, 0, 1)` for a foot resting on a base) is a **push-only** resting contact:
it can push the part that way but never pull it. Each load case is solved again until it is
known which faces stay in contact. The faces the support pulls are let go, and the faces the
part presses into its base are taken back. Contact is judged per face, because a quadratic
face's corner and mid-edge nodes carry forces of opposite sign. When the fixed supports hold
the part on their own, the search starts out of contact. A lifted part then lets go in one
solve instead of peeling off a row of faces per solve. The search can take many passes, so it
is done first on a rough mesh (1.6 times coarser than the coarse one, a fraction of the cost per
pass), and each finer mesh starts from the contact the one before ended with (each face takes
the state of the nearest face of the rougher mesh): it then usually settles in a few passes.
The answer is the same either way, up to faces at the contact's edge that carry next to nothing. The log shows, per pass, how many nodes changed and how many
are in contact. The report notes how much of each
push-only support stayed in contact. Its stress peaks at the edge of that contact, not at the edge of the
region, so strength is judged away from the contact's outline (as from any patch edge).

No solve is run with the part free to move. A state can leave it so: a support with play starts
off the part, and the search can let go of every face that holds one direction. CalculiX does
not reliably notice such a singular system. It may return movements of 1e11 mm whose sign
depends on round-off and on the mesh, so the same input then gives a different contact each
run. Before every solve, the faces that the load drives into their base are therefore taken into
contact (where the load drives the free motion neither way, one side's faces). If no push-only
support resists the motion, the check stops with a spec error: the load lifts the part off, and
something else must hold it in that direction.

#### Play and elastic supports

With `clearance_mm` a push-only support has play: its base is that far from the part, which touches it only
after moving that far toward it (a tread in a housing, a slide in its guide). A rigid base's
sharp edge puts a stress peak in the part that grows as the mesh gets finer; where the base is
wood, a printed part or anything else that gives, set `stiffness_n_mm3` to make it an elastic
seat. It pushes back with that pressure (MPa) per mm the part sinks into it, as a spring on each
node in contact. A seat of thickness `t` (or, for a large block, about the bearing's width) and
modulus `E` across its face has a stiffness of about `E / t`: 370 MPa across the grain of C24
timber over a 25 mm bearing is ~15 N/mm³. Any support takes a stiffness, which makes it hold
through springs along each axis it constrains: a screw held as a small rigid patch also stops
the face under it from turning or stretching, and puts a peak there; give it its slip modulus
(N/mm, e.g. EN 1995's K_ser) over the patch's area. On a coarse mesh
the contact can cycle (a face pulls when held and sinks into the base when let go); the check
then keeps the cycle's state that its own solve contradicts least (the fewest nodes it would
change).

#### A foot clamped to its base by screws

`Screwed` ([Joints](#joints)) makes these supports, and also checks slip. Write them yourself only where it
doesn't fit:

- its underside is a push-only support;
- each screw's head seat is a support with `preload` (the screw's pull on it, e.g.
  `(0, 0, -150)`), held across the screw;
- friction is a zone round the screw (`regions.clamp_zone`, or `bond_zone` with a radius of 8 mm),
  held only in the plane of the base.

The check first solves the preloads alone, with the seats free along the screws, so they
squeeze the foot onto its base. In every load case each seat then stays where the preload left
it: a steel screw is far stiffer than a printed part. The foot stays down until a load lifts
it off the base round the screws, and the report notes the contact under the preload alone.
Displacements (and so the limits) count from the clamped part, not the unloaded one. The head
is not checked for lifting off its seat. The preload is in every case's stress, so
sustained cases judge it against the creep-reduced strength. Where a stiff part holds a seat, the seat is a
support in that direction, not a load.

#### Radial supports: a pin in a hole

`Pinned` ([Joints](#joints)) makes this support for a whole hole.

`radial="outward"` on a support with a `Cylinder` region makes it a pin in a hole. The hole's
wall is held only along the radius through each node, and only pushed, as a push-only support
is: the pin pushes the wall away from its axis, never pulls it, and the contact search lets go
of the faces it would pull (about half the hole stays in contact). It is frictionless: the part
slides along the pin and turns about it freely, so the pin carries no moment about its axis,
and the part's other supports (a stop, a spring's seat) take what statics gives them. A part
of its own with a pin in a fixed bore takes `radial="inward"`. It holds nothing along the axis:
another support must (a washer or shoulder, fixed along the axis only). Give the region the
hole's wall all round (`inner_radius` and `radius` a little either side of it, no `facing`),
its `half_length` a little short of the hole's ends so that it takes no face of the part's flat
sides; `constrain`, `pushes`, `preload`, `clearance_mm` and `stiffness_n_mm3` stay unset. A node
another support holds (the washer's, on the hole's rim) is left to that one, and a face with such
a node bears on the pin through its others, so a wall one element high is held too. CalculiX
holds the nodes in cylindrical axes (`*TRANSFORM, TYPE=C`); a load on one of them is written in
those axes. The report's *Support reactions* give the force each support puts on the part.

**Switching a fixed half-pin to it.** A pin held as a fixed `Support` on the half of the hole
the load presses on (`Cylinder(..., facing=...)`) also stops the part turning on it, so it takes
part of the moment that should go to the part's stop, and it puts a stress peak at the edge of
the patch. Drop the `facing` (the whole wall: the search finds the half in contact) and add
`radial="outward"`; if the fixed patch was what held the part along the pin, add a support
along the axis only. Then compare the stop's reaction in *Support reactions* with statics.

### Rigid bodies

A `RigidBody` is a stiff body fastened to the part, such as a motor screwed to its
plate. The mesh nodes on its `seats` (the clamped areas) move with it as one rigid body, so the
part can't deform where the body holds it, as in the real joint; the body has a `reference`
point, such as a pulley's belt center. `regions.clamp_zone` gives a screw's clamped area: a ring
on the face out to where the pressure cone under the head (`CLAMP_CONE_DEG`, 30°, *assumed*)
meets it. Seating a bolted, preloaded joint this way is bonded, which holds while the loads stay
well below the screws' preload. `RigidLoad` puts a force (at its `point`, default the
reference) and a couple on the body; `cadder.loads.motor_rigid_loads` gives a belt-driving
motor's loads this way. Loading the body instead of spreading the loads over the face it sits
on puts each force where it really acts and leaves the face as stiff as the body makes it.
**A held rigid body** (`held=(x, y, z)`) is held at its reference along the marked axes and
free to turn about it: a pin or a ball joint, whose reaction is on the reference (the
equilibrium check counts it). A hinge's leaf seated on its screws and held at its pin, or a
cable's eye held along the cable, holds the part where the real joint does, without the
couples a support on the part's faces carries: a support patch resists turning (and a narrow
strip turns that couple into a sharp peak at its edge), which a pin can't. A part may be held by
held rigid bodies alone. A support region that reaches a rigid body's seats (a screw's bore
beside its nut's seat) leaves the nodes on them to the body, which moves them.

### Displacement limits

A `DisplacementLimit` is per region and direction; the default when a part
states none is 0.1 mm magnitude. Several limits on one region give directional budgets. A rigid
body's motion is judged at its reference: `RigidShiftLimit` (mm, a point carried by the body,
along a direction or as a magnitude) and `RigidTiltLimit` (degrees, how far the body turns a
given axis, such as a motor shaft: turning about the axis itself doesn't count). They say what
matters for the body (where a pulley goes, how far its shaft tilts) instead of the largest
movement over a face, which a tilt turns into a number that grows with the face's size.

### Mesh size

cadder's default suits printed parts (about 2 mm near loads and supports, at
most 6 mm elsewhere). A large part (a beam, a panel) sets `FemSpec.mesh_size_mm`, about a third
of its thinnest load-carrying wall; elsewhere elements grow to `GRADING` (2.5) times that. It is
part of the spec, so the official check uses it and a change makes the verdict stale. A load
spread over a whole part (its weight) is better an `Acceleration` than a `Force` on a face:
only load and support regions are meshed finely.

### Safety factor

`FemSpec.safety_factor` (default 3), which a load case can override.

### Parts that share a design

They build their spec from one description placed in each part's
frame with a `Placement` (`cadder.regions`); an exact mirror image is a part with `mirror_of`
set, covered by the original's check.

### Where materials and print profiles come from

They are the project's (a materials TOML and a profiles folder, read with
`cadder.materials.MaterialLibrary`). A profile's stiffness and strength factors stand in for
infill; a material's `sustained_factor` is the creep allowance. Treat them as assumptions until
measured.

## Running a check

```
cadder fem NAME... [--viz] [--refine auto|always|never] [--size MM] [--uniform]
                   [--ccx-timeout CPU_S] [--no-record] [--out DIR]
                   [--quick | --bypass-quick-run]
```

It needs cadder's `fem` extra (the gmsh, pytetwild and VTK Python packages, and
py-rattler) and CalculiX:
`cadder fem-setup` installs conda-forge's build (about 26 MB, no conda needed) into
`~/.cache/cadder/tools` (`CADDER_TOOLS_DIR`) and lists the tools a check would use. CalculiX is
looked for in this order: `CADDER_CCX` (a `ccx` binary of your own), the one `fem-setup`
installed, `ccx` or `ccx_2.xx` (Homebrew's name) on `PATH`, and FreeCAD's bundled copy
(`CADDER_FREECAD_BIN_DIR`); gmsh and VTK fall back to FreeCAD's too. FreeCAD's `ccx` gives the
same results but solves on one core, about half as fast. Both builds have only the SPOOLES solver. A
`ccx` you built with PaStiX or PARDISO is used with `CADDER_CCX=/path/to/ccx cadder fem NAME
--solver PASTIX`; if that `ccx` lacks the solver, the check stops at once and says so. The part is
exported in its analysis frame with 20-facet holes (`CADDER_MESH_ANGLE`, in a subprocess), cleaned,
meshed (quadratic tetrahedra, fine near loads and supports; see *Meshing* below) and solved per
load case. A second,
finer mesh is solved only for the load cases with a criterion between **0.6 and 1.6** of its limit
(all of them with `--refine always`), and then the two are compared for those cases. A case
further from its limits can't change the verdict: it is judged on the first mesh, with no
convergence check, and a note says so (`mesh.judged_on` in `result.json` names each case's mesh;
the case's result files and pictures come from that mesh, and the first mesh is kept as
`coarse.msh`). Fewer cases on the fine mesh means more threads for each. Load cases that are multiples of each other
are solved once, in parallel. With a push-only support, only a positive multiple is scaled, and
not when the support has play: a larger load closes more of the gap. A small part takes about 10 s, a large bracket about 30-40 s with
pictures.

### Meshing

gmsh meshes the cleaned STL, retrying with other settings (3D algorithm, sizes 10 %
larger) when it fails, hangs (120 s) or leaves a mesh CalculiX rejects. A **long round tube or rod**
is meshed on a second try: gmsh can remesh its wall only after cadder splits it into strips
(without that it fails, or leaves elements as long as the part). Every mesh is checked before it is
used: one whose volume is over 25 % off the part's, or with over 25 % of its volume in elements more
than 5 times the size asked for, counts as failed. If every setting fails,
gmsh tries again on the STL with its *needle triangles* collapsed: edges are collapsed wherever
that moves the surface by less than 0.001 mm (manifold3d's `simplify`). Last comes **fTetWild**
(the `pytetwild` package), which meshes any closed surface (it may move sharp edges by up to
0.1 % of the part's diagonal) but never makes the same mesh twice, so its results vary by a few
percent from run to run. A part gmsh meshes as it always did keeps its mesh and results. The log
line of each mesh names the mesher when it isn't plain gmsh, `result.json` records it
(`mesh.mesher`), and the report adds a note. Tangent geometry causes the needles: where a fillet
or cove meets a flat face, the face's outline has an almost straight corner, and the triangles
across it are millimeters long and nanometers high; gmsh cannot rebuild a surface containing them
("wrong topology of boundary mesh for parametrization", "overlapping facets", or a hang). Whether
a fillet has one depends erratically on its radius and facet count.

### Time limits

Each CalculiX run (one load case, one contact pass) has a limit in **CPU
seconds**, counted over all its threads, so another check running beside it slows it without
using up its limit (macOS and Linux: it is the process's CPU limit, `ulimit -t`). Each mesh takes
its limit from the one solved before it: how long that mesh's slowest run took, scaled by the
number of tets squared, five times over (the fine mesh from the coarse one, the coarse
mesh from the rough one when push-only contact is found on a rough mesh first). The first mesh
solved has a limit from its size alone (at least 900 CPU s, else 0.1 CPU s times the thousands of
tets squared). Every run logs its wall and CPU seconds. A run with a limit
that uses no CPU time for 10 minutes is taken as hung and stopped (its CPU time is read while it
runs, from `/proc` on Linux and `ps` on macOS), however long its limit; a run that keeps working
on a busy machine is never stopped for being slow in wall time. `--ccx-timeout CPU_S` sets the limit of every run (`0`: no limit).
When a run is stopped, or the check is interrupted (Ctrl-C, or SIGTERM/SIGHUP: `kill`, a closed
terminal), the load cases solved beside it are stopped too, and no CalculiX is left running. If that
happens on the fine mesh, the
report keeps the coarse mesh's criteria, marked "coarse mesh", with the verdict INCONCLUSIVE and a
failed check *fine mesh solved* that names the input file, the contact pass and the time it ran;
the verdict is recorded.

### Memory

CalculiX's direct solver (SPOOLES) factors the whole stiffness matrix. Its memory depends on
the shape as well as the size of the mesh: a solid block takes several times that of a long tube with as many
nodes, and joints between members add to it. cadder estimates it from the mesh and its joints, with a margin of
10 % and 0.2 GB (`cadder.fem.memory`; [how it works](../design/fem.md#several-checks-at-once)).

The memory of the solves is one **machine-wide pool** (C14): the budget, **60 % of the machine's memory**
(`CADDER_FEM_MEMORY_GB` sets it in GB), is the total that all CalculiX runs of *all* cadder processes may take together.
Before solving a mesh, a check leases what it needs (one run's estimate per load case that must be
solved, as many as are free, at least one run) and solves only as many load cases at once as the lease
allows, one at a time if need be (the log says so); it releases the lease after that mesh, and asks
again for the next one. If the memory is not free it waits its turn (first come, first served; a
smaller job that fits goes first when the one ahead can't start, unless that one has been passed for
ten minutes); the log says who holds the memory and how many are ahead, and the wait counts toward
neither the CPU limit nor the hung-run detection. A mesh whose one run won't fit even the whole
budget is not solved: on the fine mesh the check keeps the coarse mesh's results as above
(INCONCLUSIVE, *fine mesh solved* says how much it would need); on the first mesh the check can't be
run. A run that doesn't fit swaps rather than failing, and swapping uses so little CPU that no time
limit would stop it for hours.

The pool is a directory (`~/.cache/cadder/pool/`, or `CADDER_POOL_DIR`) of one lease file per holder
and one ticket per waiter under a lock; there is no daemon. A lease or ticket of a process that died,
or with no heartbeat for a minute, is reclaimed by the next one; Ctrl-C, SIGTERM and SIGHUP release it.
The pool trusts the estimate and doesn't watch the machine's real free memory, so other programs
using a lot of memory are not accounted for: lower the budget for them. When a lease is released the
log shows the largest resident size of a CalculiX run next to the estimate. It is only a rough check: a machine
short of memory compresses or swaps part of a run, which then shows less than it needs. To measure a run on
macOS, solve its `.inp` file again under `/usr/bin/time -l` and read the *peak memory footprint*.

### Several parts

`cadder fem A B C` checks the parts one after another.
`cadder fem --stale` instead checks every part and bonded check whose verdict is stale or missing (the
ones `cadder fem-summary --stale` lists): one `cadder fem NAME` process each, **all started at once**,
and the memory pool (above) holds back the ones that don't fit, so large and small parts mix without
dividing the budget by hand. `--changed-since REV` does the same for the parts whose geometry changed
since git revision REV (and the bonded checks with such a member); with both, the union. Other options
(`--viz`, `--refine`, `--size`, ...) go to every run. Each run stays independent (one failure doesn't
stop the others; a long one can be rerun alone) and records its verdict safely, because it locks
`fem/verdicts.toml` while it updates its own entry. The command prints one summary line per check at
the end (the solver output of each is in a temporary folder it names, and in each `run.log`), exits 1
unless all pass or are marginal, and takes no names; assembly checks whose
members were all checked are judged afterwards. `--no-record` and `--out DIR` go to every run as
for one part: no verdict is recorded, and each check's results go to `DIR/NAME/` (one folder per
check); which checks are stale is still judged on the official results, so a stale re-run without
recording is `cadder fem --stale --no-record`. Leave a core or two per run: CalculiX solves the load
cases of one part in parallel too. To run named parts in parallel, start one `cadder fem NAME` each
(for example with `xargs -P`); the pool keeps them within the budget too.

### Official and diagnostic runs

A plain run is the official check: it writes
`fem/results/NAME/` (git-ignored: `report.md`, `result.json`, `part.json`, `final.msh`,
`final_<case>.inp/.frd`, `viz/` with `--viz`) and updates `fem/verdicts.toml` (committed: last
verdict, date, a hash of the cleaned STL and a hash of the part properties; if either hash
changes the verdict is stale and the check must be repeated; how a number is written, `484` or `484.0`,
doesn't count). The STL is OpenCASCADE's tessellation written with 9 significant
digits: identical on every run and in every process on one machine (tested), but not verified
across operating systems or OpenCASCADE builds, where a recorded verdict may read as stale and the
check must be repeated. **Diagnostic runs** (a finer mesh,
a different size) use `--no-record --out DIR` so they overwrite neither the official result nor
the verdict. The official verdict is always the one from the default settings.

### Quick runs

`cadder fem NAME --quick` is for iterating on a design, not a verdict: one
coarse mesh (element sizes 1.75 times the official ones, or `--size`), never refined, no
pictures, nothing recorded; the results go to `fem/results/_quick/NAME/` and never touch
`verdicts.toml` or the official result. The summary says `QUICK RUN, NOT A VERDICT` and
`result.json` has `"official": false`. It takes seconds instead of a minute, so use it to find out
whether a spec runs at all and which criterion governs before spending an official run. It checks
parts and bonded checks, not assembly checks. An official `cadder fem NAME` is **refused** when
the stored quick run made from the part's current spec and geometry has a failed sanity check or
a solver error (the message says why): fix that, or run the official check anyway with
`--bypass-quick-run`. With no stored quick run, one made from other inputs, or one that passed,
the official run is not affected.

### Comparison

Each run keeps the result before it (`previous_result.json`), and the report
gives the change of every criterion's utilization since then; a diagnostic run (`--out`
elsewhere) is compared with the official result instead. The report also names the governing
criterion and its overview picture.

### In cadder studio

The information panel of a part with a material has an FEM section: the
recorded verdict and whether it is fresh (its spec and geometry are those that were checked) or
stale (which of them changed), and the latest official result in `fem/results/NAME/` with its
criteria, the change since the run before, failed sanity checks, the `<case>_sheet.png` overview
pictures (click for every picture of the run) and the full report. The spec is compared at once;
comparing the geometry exports the part (a few seconds, cached until the sources change). A mirror
image shows its original's check. **Run the check** runs the official check, `cadder fem NAME
--viz`, in a subprocess (one at a time) and shows its progress: it writes the results and updates
`fem/verdicts.toml` as the command does. The spec is compared with the sources the studio loaded:
after editing them, Reload.

## Reading a result

### The summary

`cadder fem NAME` ends each part with a short summary instead of the solver
log (the log is in `NAME/run.log`; `--verbose` prints it too), and `cadder fem-summary
[NAMES|--stale|--all] [--json]` prints one line per check from its recorded result without
running anything: verdict, fresh or `STALE(spec+geometry)`, the governing criterion with its
utilization, how many criteria pass, the largest change since the previous (or official) run,
the peak-stress change between the two meshes and the convergence delta when they are not
small, why it is no plain PASS ([the reasons](#the-verdict-and-its-reasons)), failed sanity checks, a support that pulls too hard on the part, the mesher when it is not gmsh, and `not official` for a
diagnostic (`--out`) result. The same data is the `summary` key of `result.json`, and the
report starts with it; open the rest of `report.md` only for a criterion the summary names.

### Criteria

Strength: **utilization** = failure index × safety factor, 1.0 at the allowable.
The failure index is the larger of a `transverse` mode (principal stresses across the
material axis: tension over the transverse strength, compression over the transverse compression
strength) and an `axial` mode
(tension along the axis over the axial strength and shear in planes containing it over the
shear strength, combined quadratically: a print's delamination). With a bending strength the
stress along the axis is split, as EN 1995 does for tension and bending: its section's mean
tension over the axial strength plus the rest over the bending strength. The section's mean is
the volume average over a slice across the axis, one element size thick: right for a member
along its axis (a beam, a board, a plate), not for a part whose slice cuts through several
members carrying different loads (the mean then hides one member's tension). Compression along the axis is
not a failure mode there (it isn't for a print's layers; for wood along the grain, check it by
hand). An isotropic material is judged by its von Mises stress over its strength (mode
`von Mises`). The report's detail line for strength gives the
governing point, the stress components there in MPa with their allowables, and the distance to
the nearest load or support patch. Displacements are the largest absolute value along the
stated direction over the nodes of the region. A screwed joint is also judged for
[slip](#slip-of-a-screwed-joint).

### Thresholds

Status: PASS up to 85 % of a limit, MARGINAL up to 100 %, FAIL beyond. A load case
is solved on a second mesh when one of its criteria is between 0.6 and 1.6. The report flags a possible
sharp-corner singularity when the peak stress changes by more than 25 % between meshes.

### Sanity checks

They look at the analysis itself: reactions balance the loads within 1 %, their forces and their moments (a body load
included, as the nodal forces CalculiX applies for it; the moments' share is of the loads at half the
mesh's diagonal), compliance (external work) agrees
between the two meshes within 5 %, mesh volume within 2 % of the STL.

### Support reactions

The report lists the force each support and each held rigid body puts on the
part per load case (N, x y z; `reactions` in `result.json`): the reactions on the nodes it holds,
along the axes it holds them, or on the body's reference. The load that acts on those nodes themselves
is in it. Where supports share nodes, the reaction there along each axis is given to the first of them
that holds that axis. A support's couple about the middle of the
faces in its region is given too (N·mm; `couples`). The balance of moments counts that couple as a
reaction, so it can't tell that a support should not carry one (a pin, a patch that only steadies
the part): look at it here. Compare a stop's or a pin's with a hand calculation of the part's statics; a
patch held in every direction carries couples too, so its share can differ from statics.

### Pull at the supports

A plain `Support` holds a face as if it were glued: it also pulls. A screw, a pin or a base
can only push, so where they would let go, the part is less stiff than computed. For each support that is neither
push-only nor radial, the report and `pulls` in `result.json` give, per load case:

| Figure | Key | Means |
|---|---|---|
| Pull (N) | `force_n` | The force with which it pulls on the part, summed over the faces that pull |
| Times the load | `load_share` | That force over the size of the load |
| Share of its area | `area_share` | How much of the area that it covers pulls |

- **Over 0.5 times the load** the summary, and the line that `cadder fem` prints, name the support: *support foot
  pulls 416 N on the part, 6.9 times the load (side); a screw or a base can only push*. The threshold is assumed
  (`cadder.fem.reasons.PULL_NAMED_FROM`).
- **It changes no verdict.** It says that a support does what the real one can't, not how much that changes the
  result. A long lever makes a large pull. If the support stands for a screw or a base, use the [joint](#joints)
  `Screwed` or `Resting` and compare. If the face really is glued or welded, use `Glued`: its pull is reported, and not
  remarked on.
- **A pin or a rod held all round** pulls on its far side, and takes couples that a loose fit doesn't, with a large
  push and pull at the two ends of the hole. `Pinned` is the better model, and can change the result a lot.
- **A patch can stand in for a fastener on the other side,** such as the underside of a plate that an anchor's nut holds
  down from above. The net force is then real. What the patch gets wrong is that it also stops the plate from
  bending there: hold the nut's seat and let the underside only push.
- **The load** is the sum of the magnitudes of the case's forces, so two that cancel out both count. A body load
  counts as its resultant. Couples count only in a case without any force, as the forces that would make them at half
  the diagonal of the part (`load_share` is then only a rough scale). A preload doesn't count. A case with no load has
  no share (`null`).
- **Only what the support holds counts.** A friction zone, held in the plane of its face, shows no pull. A preloaded
  seat normally pushes; if it pulls, the load lifts the screw's head off. An elastic support pulls like a rigid one.
- **Not covered:** held rigid bodies, which are pins, and sliding: a support that holds a face sideways does so with
  any force. Only a `Screwed` joint is checked for [slip](#slip-of-a-screwed-joint).
- **In a bonded check** the supports of all members are listed. What a bond or a fastening pulls is not.

### Failed attempts

When CalculiX fails on a mesh, cadder mostly makes another one in another way and solves again, and the verdict rests
on that one. A crash stops the check instead. The result says what failed: the line that `cadder fem` prints counts
the failures (*2 failed attempts: 2 bad elements (fine mesh, half)*), and the report and `failed_attempts` in
`result.json` have each one's mesh, load case, kind, time and message. They change no verdict.

| Kind | Means | Then |
|---|---|---|
| `crashed` | CalculiX ended by a fault of its own (a signal such as SIGSEGV) | The check stops, without a verdict |
| `refused_deck` | CalculiX can't read its input file | The check stops, or another mesh if CalculiX doesn't say which card it was |
| `bad_elements` | Elements without a volume, or inside out | Another mesh |
| `not_converged` | CalculiX's iterations, or cadder's search for what stays in contact, found no solution | Another mesh for the first; the check stops for the second |
| `killed` | Another program ended it, as the system does when memory runs out | Another mesh |
| `out_of_memory` | It would need more than the [memory](#memory) allowed, or got none | The check stops, or keeps the coarse mesh's results if it was the fine one; another mesh if CalculiX itself got none |
| `out_of_time` | It reached its [time limit](#time-limits), or hung | The check stops, or keeps the coarse mesh's results if it was the fine one |
| `other` | None of these; the message has what CalculiX printed | Another mesh, or the check stops if the results can't be read |

- **A crash or a refused input file is not the mesh's fault,** even if another mesh would get through. Report it, with
  `run.log`. The next run replaces that file, so copy it first.
- **The input file of a crash is kept** in the check's results folder, as `crashed_<mesh>_<case>.inp`, and the message and
  the report name it. Later runs leave it there, until CalculiX crashes on that check again: only the latest is
  kept, as it can take tens of MB. Delete it when you no longer need it. A quick run keeps its own, in its own folder.
- **A crash can be random.** Running the check again may then give a verdict, but the fault is still there.
- **On the rough mesh,** where the contact is first looked for, any failure but a crash only makes the coarse mesh
  search from scratch.
- **A failed attempt costs time:** the meshing and all solves up to the failure.

### The verdict and its reasons

The verdict of a part is the worst criterion; **INCONCLUSIVE** if a sanity check failed.

Every result that is no plain PASS says why: `reasons` in `result.json`, and in words in the report, in the summary that
`cadder fem` ends with, and in `cadder fem-summary`, whose `--json` has them in full. The verdict is computed from them.

| Code | Verdict | Means | More |
|---|---|---|---|
| `over_limit` | FAIL | A criterion is over its limit | [Criteria](#criteria) |
| `near_limit` | MARGINAL | A criterion is over 85 % of its limit | [Thresholds](#thresholds) |
| `slip` | FAIL, MARGINAL | A screwed joint slips, or nearly | [Slip](#slip-of-a-screwed-joint) |
| `raw_peak` | MARGINAL | The stress right beside a load, a support or a bond is over the limit, where strength isn't judged | [Raw peaks](#raw-peaks-and-hot-spots) |
| `not_converged` | INCONCLUSIVE | The two meshes disagree on how stiff the part is | [Sanity checks](#sanity-checks) |
| `unbalanced` | INCONCLUSIVE | The reactions don't balance the loads | [Sanity checks](#sanity-checks) |
| `volume_differs` | INCONCLUSIVE | The mesh doesn't have the part's volume | [Sanity checks](#sanity-checks) |
| `coarse_beside_weld` | INCONCLUSIVE | The elements beside a weld are too large for its `judged_from_mm` | [Beside a weld](#strength-beside-a-weld) |
| `fine_mesh_not_solved` | INCONCLUSIVE | A criterion is near its limit, and the second mesh ran out of time or memory | [Time limits](#time-limits), [Memory](#memory) |
| `sanity_check` | INCONCLUSIVE | Another check of the model failed, which the reason names | [Sanity checks](#sanity-checks) |
| `not_run` | INCONCLUSIVE | The check stopped with an error, which the reason gives | [Supports](#supports), if nothing holds the part |
| `member_not_checked`, `member_inconclusive`, `term_missing`, `nothing_judged` | INCONCLUSIVE | An assembly check lacks a member's result, a sound one, a term's value or any limit | [Assembly checks](#assembly-checks-deflections-and-play-that-add-up) |
| `support_pulls` | None: a remark | A support pulls on the part, which a screw or a base can't | [Pull at the supports](#pull-at-the-supports) |
| `solver_fault` | None: a remark | CalculiX crashed on a mesh or refused its input file | [Failed attempts](#failed-attempts) |
| `solve_failed` | None: a remark | The solve of a mesh failed in another way | [Failed attempts](#failed-attempts) |

- **A reason has** its `code`, the `status` that it causes (`null` for a remark), a sentence on `why`, one on what would
  `settle` it, and the command that prints the section of this guide on it (`guide`). Where they are known, it also has the
  `criterion` and load `case`, the `value` and its `limit`, and the point (`at`, in mm) with the load or support nearest to
  it (`near`).
- **The summary has the worst of each code,** and names the criteria that the `others` are about. All of them are in
  `reasons` of `result.json`.
- **A MARGINAL with every criterion far from its limit** has the reason `raw_peak`.
- **A result stored before there were reasons** gets them from what it does say. It can't say where a raw peak is, and the
  code `unknown` means that it doesn't say why at all. A new run does.

**Which load case matters.** Every case is judged; the one with the highest utilization governs
the verdict, and it is not always the larger load (a sustained case can govern because of the
creep factor). Look at the pictures of that case.

### Raw peaks and hot spots

**A raw peak over the limit makes a PASS a MARGINAL** (`raw_peak`), however low the utilization is. It is the largest
stress in the strip where strength is not judged, and the report says where. That doesn't make it harmless: under a
screw's head it is mostly the preload over the area of the ring, a real bearing pressure. Compare that pressure with the
material's strength by hand.

Strength is judged away from the edges of loaded and supported patches (within
1.5 element sizes), where stresses can be artifacts of the model. The report states that distance, for each member of a bonded
check where their element sizes differ; it also states the raw peak when it
exceeds the limit, and how much the peak changed between meshes. A `Cylinder` that holds the
part rigidly (a rigid body's seat, a support that is neither push-only nor elastic) holds a
hole or a pin all round, so nothing within 1.5 element sizes of it is judged, inside it
included: the distance is to its whole surface, curved and flat ends, not to the patch's
outline (the hole's rims). A push-only, radial or elastic support, and a load, on a `Cylinder`
(a bearing) are judged as any patch, away from their outline (a push-only one's: of its
contact).

### Pictures

The pictures (`viz/`) show the deformed shape over a ghost, colored by utilization (blue fine, orange at
the allowable, red over) or displacement; a magenta ball marks the governing point.
`<case>_sheet.png` has the front utilization, the hot spot from the front and the rear, and the
displacement on one image: look at it first, and at the single pictures only when needed.

## Assembly checks: deflections and play that add up

A part's check holds its neighbors rigid, so each part can pass while the pair does not: a part
that tilts in a sliding fit by its clearance has no stiffness there, so the FEM cannot find it,
while its neighbor bends at the same time.

An `AssemblyCheck` (`cadder.assembly`, the project's `assembly_checks` registry) lists member parts
and, per limit, the terms that add up: a member's displacement limit from its recorded result, or
a rigid term computed from geometry by the project (play in a fit). The total is judged against
the sum of the members' own limits, with the same PASS/MARGINAL/FAIL bands. `cadder fem` runs it
from the recorded member results, and also after a `fem` of all its members. It writes
`fem/results/<assembly>/report.md` and `result.json` and records the verdict in
`fem/verdicts.toml`; `fem-status` flags it stale when a member's recorded verdict changed.

## Bonded checks: parts joined together

A part's own check holds what it is fastened to as supports. That is wrong where parts are glued
over whole faces, such as a plywood skin on timber stringers: each stiffens the other, and a part
checked alone either pulls on a support where the glue line really is, or bends as the other part
never lets it. A `BondedCheck` (`cadder.assembly`, the project's `bonded_checks` registry; C12)
checks them in one model:

```python
BondedCheck(
    name="panel",
    description="skin glued on both rails",
    members=(
        Member.placed(model, "skin"),  # where the assembly places it
        Member.placed(model, "rail_left"),
        Member("rail_right", RAIL, handle([400, -12, 0]), mesh_size_mm=6),  # or placed by hand
    ),
    bonds=(Bond("skin", "rail_left", Box(...), "glue line"), Bond("skin", "rail_right", Box(...), "glue line")),
    fem=FemSpec(load_cases=..., supports=..., displacement_limits=..., mesh_size_mm=4),
)
```

- **Members** are registered `MaterialPart`s, each in its analysis frame, placed into the check's
  frame by `placement` (a 4 × 4 matrix); `Member.placed(model, path)` takes it from a solved
  assembly model. The same part may be placed twice under two member names. Each keeps its own
  material, and its material axis turns with its placement. `mesh_size_mm` is a member's own
  element size near loads and supports (default: the spec's).
- **Bonds** glue two members where both have faces inside the bond's region that face each other
  (opposite outward normals): give a thin box around the glued face. They are tied there: no
  slip and no gap, as a glue line or a weld that holds (the nodes of one member that lie on
  the other follow its faces; the report says how many). A node a support holds is not tied as well. Two
  members may have several bonds (a plate welded on three sides); the report numbers them in order
  (`plate-tube #1`, `#2`), as `cadder part NAME` does with their descriptions.
- **How close:** flat faces within 0.2 mm. Round faces that fit each other may be further apart, by the gap their
  facets leave. The joint passes on forces and moments in full across such a gap. If less than half of the nodes
  where the members lie over each other are that close, the check stops with an error, as the joint would be softer
  than it is: use a finer mesh, or close the gap in the model.
- **Loads, supports and limits** are an ordinary `FemSpec` in the check's frame; a region acts on
  the faces of every member it covers, and a rigid body's seats may span members. A spec
  has one set of supports, so load cases that need other supports are another check.
- **Judging:** strength per member and load case (`strength/<member>/<case>`, by that member's
  material), away from the edges of loaded and supported patches and from each bond's outline
  (where a glued part ends on the other: a re-entrant corner, whose peak grows as the mesh gets
  finer). Displacement limits look at the nodes of every member in their region.
- **On the bonded faces** stress is judged too, beyond that strip. The mesh is only made fine near loads and supports:
  beside a bond far from them, elements may be larger than the wall is thick, and the stress on the bonded face far
  too high (three times, in a round hole through a tube's wall). The report warns of it. If such a point governs, repeat
  the check with a finer mesh at that bond before changing the part (next).
- **A finer mesh beside one bond:** `Bond(..., mesh_size_mm=2)` gives both members elements of that size there, and only
  there, on the first mesh; the second mesh and a quick run scale it like every other size. A size larger than the
  member's own does nothing.
    - **It doesn't change where strength is judged:** the strip left out stays 1.5 of the size the elements would have
      without it, on both meshes. So a finer mesh shows the stress better without moving toward the corner. The report
      names each member that this holds further from the bond than the elements there would allow, with both distances.
    - **A coarser member is judged from further away.** If you make a member's own size coarser, compare its
      utilization with an earlier run only if the distances are the same: it can drop with no change to the part.
    - **With `judged_from_mm`,** that distance stays, and the finer of the two sizes is used.
    - **Start with** the wall's thickness, or less. It costs elements, so memory: if the check no longer fits, make the
      member's own size coarser, but that widens the strip everywhere.
- **The warning** `coarse mesh` lists each member whose elements on the edge of a bond are larger than the wall there is
  thick, with both figures. The size is the mean edge length of the surface faces that touch the bond's edge. The wall is
  measured straight through the part from each of them, and is what the thinnest tenth of these give. It doesn't
  change a verdict, and no warning doesn't prove that the mesh is fine enough.
- **Beside a weld:** see [below](#strength-beside-a-weld).
- **Running:** `cadder fem NAME` and `cadder part NAME --json` take a check's name; results go to
  `fem/results/NAME/` (`member_<member>.stl` placed, `part_<part>.stl` as exported, one mesh per
  member), the verdict to `fem/verdicts.toml` under the check's name. Its spec hash covers the
  check with its members' part data, its geometry hash the parts' STLs; `cadder fem-status`
  lists it after the parts. A structural part with no spec of its own that a bonded check covers
  is listed as checked there.

### Strength beside a weld

Where one member ends on another, the model has a sharp corner that the real weld doesn't have, and the stress there
grows without limit as the mesh gets finer. The usual strip of 1.5 element sizes shrinks with the mesh, so the verdict
can depend on the element size. For a weld, give the bond a distance instead:

```python
Bond("tube", "plate", Box(...), "plate welded to the tube", judged_from_mm=0.5 * WALL)
```

- **The distance:** half the thickness of the thinnest wall at the weld. A larger one needs its reason in the check's
  `source`. This is a **convention of cadder, not a rule of a standard**: the nearest guidance is for fatigue, where the
  notch of a weld is taken to act up to 0.4 of the wall's thickness (IIW-1823-07, 2.2.3.3).
- **Only for ductile metal under static load,** which yields a little at the corner and passes the load on. A print, or a
  material with a grain, is an error; cadder can't tell a brittle isotropic material, a glue or a load that repeats, so
  don't use it for those.
- **The mesh follows:** elements beside that bond, and only there, are made at most 2/3 of the distance (a third of the
  wall), in a quick run too, whatever `mesh_size_mm` is. The rest of the member keeps its size. For elements finer still, add the bond's
  `mesh_size_mm`.
- **The sanity check** `mesh beside bond ...` measures the elements that were made. If their mean edge is over 0.8 of the
  distance (0.4 of the wall), the check is INCONCLUSIVE.
- **The report** also gives the utilization with the usual strip left out instead, and where. Much higher, on a
  fine mesh, it shows how much stress the distance leaves out. It can be a little lower: the usual strip starts at the
  edge of the mesh's faces, which may lie up to an element past the weld's. A raw peak over the limit still makes a PASS a MARGINAL.
- **The weld itself is not checked.** Check its throat by hand.
- **Other sharp corners are not covered,** such as a tube's inner corners modeled without their radius: their stress grows
  with the mesh too, and can govern instead. Model the radius.

### Members that slide and lift: contacts

A `Bond` is glue. Where members only lie on each other, or are screwed in slots so that wood can swell, a bond
makes them bend as one deep section and **overstates their strength**. Use a `Contact` there: the faces push on
each other but never pull, without friction, so the members slide along them and lift off.

```python
BondedCheck(
    ...,
    bonds=(),
    contacts=(
        Contact(
            "board",
            "batten",
            Box(...),  # a thin box around the touching faces, as for a Bond
            "batten under the board, screwed in slots",
            fastenings=(
                Fastening("front", Cylinder(...)),
                Fastening("middle", Cylinder(...), slip_n_mm=1500),  # a round hole: holds along the faces too
                Fastening("back", Cylinder(...)),
            ),
        ),
    ),
)
```

| Field | Means | Default |
|---|---|---|
| `Contact.stiffness_n_mm3` | The faces give: pressure (MPa) per mm they sink into each other, as for an elastic support | 0: rigid |
| `Fastening.pull_n_mm` | The screw's stiffness against parting the faces, over its region | 0: rigid |
| `Fastening.slip_n_mm` | The screw's stiffness along the faces, in every direction, such as its slip modulus (EN 1995's K_ser) | 0: free, a slot |

- **To switch a `Bond` to a `Contact`,** move it from `bonds` to `contacts` with the same members, region and
  description, add a `Fastening` for each screw, and make sure that something holds each member along the faces.
  The check's verdict goes stale, as its spec changed. Checks without contacts keep theirs.
- **Every member must be held.** Without friction a board that only lies on battens can slide off them, and the
  check stops with an error that names the member and its motion: *board can slide in any direction across
  (0, 0, 1)*. Hold it as in reality: a support, or a fastening with `slip_n_mm` where the screw's hole is round. A
  fastening in a slot holds only across the faces. Where the load lifts a member off and nothing holds it down, the
  error says that too.
- **Fastening regions** reach over the screw's place on the contact: its clamped area rather than its hole. The mesh is
  fine there, as at a support; a region that holds no node of the contact is an error.
- **The search** for what is in contact is the one of push-only supports, and starts on a rough mesh too, so a check
  with contacts takes several solves.
- **In the report,** a note per load case says how much of each contact touches and what each fastening carries across
  and along the faces, for checking the screws by hand. Strength is judged away from the outline of each contact and
  fastening.
- **Not modeled:** friction, the screws' tightening force, a gap between the faces at the start (they must touch, within
  0.2 mm) and the strength of the screws.

## Limits of the method

- FDM parts are not solid: the infill knockdown is a guess, and layer adhesion and under-extrusion
  vary. Expect ±30-50 % on stress and stiffness; hence the large safety factors.
- No sliding or nonlinear material. Friction holds a face round its screws without giving way, and only
  `Screwed` compares it with what it can hold. Bolted joints are preloads on a push-only base, or rigid bodies bonded on
  their seats. Contact is only the push-only supports, against a rigid base, and the contacts
  between the members of a bonded check: frictionless, with no gap at the start.
- Loads are uniform traction over the covered area unless `bearing=True` (axle bores); a flat
  patch can put a stress step at its edge.
- Thin features loaded on small patches, sharp inside corners and couples applied on thin
  surfaces can give mesh-dependent local stresses. Read the pictures, not only the numbers.
- Meshes are straight-sided quadratic tetrahedra on a faceted STL (20 facets per circle): curved
  surfaces are polygons, and a fillet's stress concentration is only as accurate as its facets
  and the elements across it. A part fTetWild meshed (see *Meshing*) gives slightly different
  results on each run; read a verdict near a threshold with that in mind.
- One part at a time, or joined parts in one bonded check: effects across a machine (shaft sag,
  beam bending) need hand calculations or an assembly check. A bond is a glue line that holds:
  the glue itself is not checked. Screws between members are modeled only as the fastenings of a contact, and
  are not checked either.
