# RFC: load cases that accept permanent bending

| | |
|---|---|
| **State** | **ACCEPTED** |
| **Version** | 1.0 |
| **Created** | 2026-12-24 |
| **Updated** | 2026-12-26 |
| **Decisions** | Builds on C10 (materials) and would change the estimate of C14 (memory pool) ([`decisions.md`](../decisions.md)) |

**Contents:** [Problem](#problem) · [Proposal](#proposal) · [Specification API](#specification-api) ·
[Solving](#solving) · [Verdict](#verdict) · [Validation](#validation) · [Cost](#cost) ·
[Not covered](#not-covered) · [Order of work](#order-of-work) · [Settled questions](#settled-questions)

## Problem

Some loads are survived, not withstood. A sheet steel bracket in a crash may stay bent, as long as it doesn't
break and keeps holding what it carries. The same bracket must not yield in normal use.

cadder can neither say nor show this:

| Where | What it does today |
|---|---|
| `fem/ccx.py` | One linear `*STATIC` step, elastic material only; proportional load cases are scaled |
| `fem/evaluate.py` | An isotropic part is judged by its von Mises stress against an allowable |
| `FemSpec`, `LoadCase` | Stress and displacement limits only |

So a part whose linear stress is somewhat over yield FAILs, although the real part would yield locally,
spread the load and hold. A linear result past yield also can't say how far the part stays bent, or whether
it holds at all, during the crash or after it. Raising the allowable or lowering the load would hide both.

**What the fixed check shows:** a cantilever bent past its yield moment and unloaded keeps the permanent
deflection that beam theory gives ([Validation](#validation)). Today no such result exists.

## Proposal

A load case may say that the part **may yield** under it, with a limit on the plastic strain. Such a case is
solved with plasticity, loaded, unloaded and loaded again with what the bent part must still carry. It is
judged by plastic strain and permanent displacement. Every other case is checked exactly as today.

| Option | For | Against |
|---|---|---|
| **A. CalculiX `*PLASTIC`, load and unload (recommended)** | Real permanent shape, load redistribution, collapse shows | 20 to 30 times the solve time, a material curve, more solver code |
| B. Split the linear stress into membrane and bending through the wall, allow bending up to 1.5 × yield | Cheap, no new solve | No permanent displacement; needs wall sections from a tet mesh; wrong for multiaxial spots |
| C. Correct local peaks from the linear result (Neuber) | Cheap | Small notches only, not a strip that bends through |
| D. A higher allowable for the case | Nothing to build | Says nothing about the part; the thing that must not be done |

## Specification API

```python
LoadCase(
    "crash",
    "20 g forwards on the carried mass",
    loads,
    source="...",
    safety_factor=1.25,  # required with `yielding`; multiplies the loads
    yielding=Yielding(
        max_plastic_strain=0.02,
        source="...",
        assumed=True,
        load_basis="half-sine pulse, 20 g, 30 ms; the part's period is about 5 ms",
        then=("hang",),  # load cases that the bent part must still carry
        local_limits=(StrainLimit("bend", region, 0.01, source="..."),),
    ),
)

DisplacementLimit("retains", region, limit_mm=4.0, load_cases=("crash",), permanent=True)
RigidTiltLimit("stays_put", "box", 5.0, axis, load_cases=("crash",), permanent=True)
```

- **`LoadCase.yielding`** (`None`: elastic, as today).
- **`permanent`** on the displacement and rigid limits: judged after unloading. Without it a limit is judged
  under load.
- **A yielding case is judged only by limits that name it.** Limits with empty `load_cases` and
  `default_displacement_limit_mm` are stiffness limits for normal use.
- **A permanent limit is optional.** What "still works" means is the part's to say. Without one, the report and the
  summary say that the shape the part keeps was not judged. Near collapse the strain limit guards little
  ([below](#the-strain-limit)), so a case should have one wherever the shape matters.
- **`load_basis` is required:** why a static load stands for the real one ([below](#a-crash-is-not-a-static-load)).
- **`then` is required, but may be empty.** It names load cases of the same spec. When it is empty, the report
  says that nothing shows the bent part still holds.
- **`local_limits`** give a region its own, lower strain limit. Bends and welds need one
  ([below](#the-strain-limit)).
- **No default factor or strain limit.** The part's factor on strength (default 3) was chosen for stress; on
  a load that may yield the part it means something else, so the case states its own.

The material states its plastic behavior, with where the numbers come from:

```toml
[steel_s235.plasticity]
curve = [[235.0, 0.0], [236.05, 0.05]]  # true stress (MPa), plastic strain
source = "..."
assumed = true
```

- The first point is the yield point: plastic strain 0, stress equal to the material's strength.
- Isotropic materials only. A yielding case on a print, wood or a `BondedCheck` is a spec error.
- cadder ships no values (as for every material). For structural steel, EN 1993-1-5 C.6 (Figure C.2) allows a
  flat plateau, a nominal plateau slope of E/10000 (the example above), linear hardening of E/100, or a true
  stress-strain curve from tests.

New fields are omitted from the serialized spec when unset, so no existing verdict goes stale.

### A crash is not a static load

The check is static. A real crash is a pulse, and the part's response depends on how long the pulse is compared
with the natural period of the part and what it carries. For one undamped mass on an elastic, perfectly plastic
spring:

| Load | Peak displacement |
|---|---|
| Elastic, applied suddenly and kept | 2 × static |
| Elastic, half-sine pulse, at the worst duration | 1.77 × static |
| 70 % of the collapse load, applied suddenly and kept | 1.67 × the yield displacement |
| 80 % of the collapse load, applied suddenly and kept | 2.5 × the yield displacement |
| 80 % of the collapse load, half-sine, of 0.1, 0.8 and 8 periods | 0.32, 1.61 and 0.85 × the yield displacement |

So a safety factor of 1.25 doesn't cover the dynamics by itself: at 70 % of collapse the static check, factor
included, shows no yielding at all. A pulse much shorter than the period does less than its static peak, so a fixed
dynamic factor would be wrong too. The case therefore states its basis: the pulse (shape, peak, duration) and the
part's period, or why the load is already an equivalent static one. The loads given include any amplification;
cadder doesn't compute it. The report repeats the basis next to the verdict.

### The strain limit

- **EN 1993-1-5 C.8 recommends 5 %, but for the principal membrane strain** of regions in tension. That doesn't
  support 5 % peak strain at the surface of a bent wall.
- **In bending the limit guards little by itself.** With a flat curve, going from 0.65 % to 5 % plastic strain
  raises the moment by 0.7 %: between the two the part is close to collapse, and a little more load bends it a lot.
  There the permanent limits, if the case has any, and reaching the full load decide, and the assumed hardening
  matters more than the strain limit.
- **Formed bends have used up part of their ductility.** Bending a sheet to an inner radius equal to its thickness
  strains the outer fiber by about 33 % (t/2 over the mid-surface radius 1.5 t). Cold work raises the yield
  strength and lowers the elongation left. Welds and their heat-affected zones differ from the sheet as well. A case
  whose part has either gives it a `local_limits` entry, or says in `source` why the general limit holds there.

## Solving

Elastic cases are solved first, as today. A yielding case whose factored linear stress stays below yield
everywhere (raw peak) is judged from that solve: nothing would yield, and the part is as good as new. Otherwise it gets
its own CalculiX run:

| Step | Loads |
|---|---|
| 0 | Screw preloads, if any |
| 1 | The case's loads × its safety factor, in automatic increments |
| 2 | Loads removed (preloads stay) |
| 3, 4, … | For each case of `then`: its loads × the yielding case's safety factor, then removed |

- **`NLGEOM` is required,** because of rigid bodies and springs, not because of plasticity. In a step without it that
  CalculiX iterates (as `*PLASTIC` makes it), `*RIGID BODY` still turns by finite rotations while the elements stay
  geometrically linear ([CalculiX issue 310](https://github.com/Dhondtguido/CalculiX/issues/310)). On the
  [validation](#validation) cantilever (0.07 rad), four elements through the thickness:

  | Couple applied through | `NLGEOM` | Under load | Permanent |
  |---|---|---|---|
  | Rigid body | yes | −0.8 % | −4.5 % |
  | Rigid body | no | **−12.7 %** | **−45.5 %** |
  | Nodal forces on an elastic end block | yes | −1.6 % | −7.2 % |
  | Nodal forces on an elastic end block | no | −0.8 % | −4.4 % |

  The size of the error varies with the mesh and the clamp: other runs gave 52 to 78 % on the permanent deflection.
- **Yielding cases are never scaled** from one another.
- **A yielding case writes plain isotropic `*ELASTIC`,** not cadder's `ENGINEERING CONSTANTS`. For orthotropic
  elastic data the CalculiX 2.24 manual (`*PLASTIC`) names an infinitesimal strain model whose hardening "can be at
  most linear". With a four-point curve the two cards agreed to 0.01 % up to 1.9 % plastic strain, but
  that is not documented behavior. Elastic cases keep their card.
- **The `.frd` is read per step**, keeping the last increment of each.

### Push-only supports

cadder finds their contact by solving again with a changed set of held nodes
([design](../design/fem.md#contact)). Plasticity depends on the path, and contact may differ between loading
and unloading, so one final set of held nodes is wrong.

| Option | Verdict |
|---|---|
| cadder's search, per load increment, restarting CalculiX | Much code, many restarts, releasing a moved node is awkward |
| CalculiX `*CONTACT PAIR` | Needs a meshed body behind every support; a spec has regions only |
| **Compression-only nonlinear springs (recommended)**: `SPRINGA` from each mid-edge node to a fixed node far away | Contact is part of the solve; no new geometry |

A spike on a propped cantilever gave a prop force of 88.20 N against 88.12 N by hand, and released it when
the load was reversed or removed (needs `NLGEOM`). It was 100 × 10 × 3 mm, held at its root in x and z, propped
across its width at mid-length by springs of 1e5 N/mm in total, with 35.25 N down at its end (elastic) and 40 × 2 × 2
cells of six C3D10. The spring forces give the reactions. Play is an offset
in the spring's table, an elastic support a finite slope, a radial support a spring along the radius.

- **Springs on the mid-edge nodes only,** as in cadder's [contacts](../design/fem.md#contact): an even pressure on a
  quadratic face loads only those. A 10 mm block pressed evenly on such springs converged, with 16.7 to 18.6 N on
  each. With springs on every node, the corners included, the same run didn't converge.
- **The fixed node is far away,** because `SPRINGA` acts along the line between its nodes and leans as the part
  slides. With the block slid by 1 mm, 1,000 N of pressure gave 10 N of false sideways force at a distance of 100 mm,
  and 0.1 N at 10 m.

Elastic cases keep today's search. The draft on
[searching for contact with CalculiX's matrix](https://github.com/shevron/cadder/pull/65) would speed that search up,
but not yielding cases: it reuses the matrix that CalculiX built once, and with plasticity the matrix changes in
each iteration.

**Not tested yet,** and settled by a spike before this part is built: the spring stiffness of a rigid support, a
part held by push-only supports alone once unloaded (a very weak tension branch keeps the system
solvable), play, radial springs, and preload followed by unloading. Until it is built, a yielding case of a part with
push-only supports or preload is a spec error.

## Verdict

For a yielding case, per criterion PASS, MARGINAL (from 85 %), FAIL as today:

| Criterion | Judged |
|---|---|
| `plastic_strain/<case>` | Largest equivalent plastic strain (CalculiX `PEEQ`) over its limit, or over the region's own, at the end of the last step. Away from load and support edges, as stress is, except at a hinge (below) |
| Each permanent limit | After the first unloading, and again after each case of `then` |
| Each other limit naming the case | Under load |

**A hinge at a support is not an artifact.** A bracket often bends right where it is held, inside the zone that is
excluded for stress. If the material that yielded there reaches through the wall, nothing is excluded and the raw peak
is judged. At a sharp support edge that peak may grow with each mesh; then the meshes disagree and the case is
INCONCLUSIVE until the support is modeled better (an elastic one, or the real radius). If the yielded spot doesn't
reach through the wall, a raw peak over the limit is at least MARGINAL.

It is **INCONCLUSIVE** when a sanity check fails:

- **The full load is not reached,** in the case itself or in one of `then`. The report says at what share
  CalculiX stopped. That can be collapse or a numerical failure, which the solver doesn't tell apart.
- **Balance of forces** in each loaded step.
- **Two meshes disagree.** Always two, without the 0.6 to 1.6 band: a coarse mesh can miss yielding
  altogether. They disagree when a permanent displacement changes by more than 10 % of its limit, or the plastic
  strain by more than 20 % of its limit. In a case without a permanent limit, the part's largest permanent
  displacement may change by 10 % of its largest displacement under load.
- **A spot whose factored *linear* stress exceeds yield has fewer than two elements across the wall.** The linear
  stress decides, not the plastic result: a coarse mesh may show no yielding to check. A C3D10's
  integration points lie 0.138 of its height below the surface, so in bending one element through the wall sees no
  yielding up to 1.38 × the yield moment, and two up to 1.16 ×. The reruns agree: no plastic strain at all
  at 1.36 × with one element and at 1.1 × with two.

Two elements are the least, not enough: at 1.2 × the yield moment they gave 46 % too little permanent deflection. The
comparison of the two meshes is there for that.

**Buckling:** the report of every yielding case warns that the geometry is perfect. EN 1993-1-5 Table C.1 asks for
imperfections in an analysis with nonlinear material and geometry, and without them a thin part in compression may
look stronger than it is.

`fem/verdicts.toml` keeps its four verdicts. An entry gains `yields = "crash"`, and every summary shows it
(`PASS, bends: crash, 0.8 mm`), so a passing part that stays bent is not mistaken for one that doesn't. The
report adds the permanent shape and a plastic strain picture. `--quick` solves yielding cases elastically
and says they are not judged.

## Validation

A test in `tests/test_fem.py`: a cantilever of square section 3 × 3 mm, 60 mm long, yield 235 MPa,
perfectly plastic, with a couple of 1.3 × its yield moment on a rigid body at the free end, then unloaded.
In pure bending the moment is the same all along. The root is held along the beam (x) on its whole face, across
its thickness (z) only on the middle line, and sideways (y) only on the middle line, so that the section is free to
change its shape as beam theory assumes:

| Quantity | Formula | Value |
|---|---|---|
| Yield moment | M_y = f_y b h² / 6 | 1057.5 N·mm |
| Curvature at yield | κ_y = 2 f_y / (E h) | 7.46e-4 /mm |
| Curvature at M | κ = κ_y / √(3 − 2 M/M_y) | 1.180e-3 /mm |
| Deflection under load | κ L² / 2 | 2.123 mm |
| Springback | M L² / (2 E I) | 1.745 mm |
| Permanent deflection | difference | 0.378 mm |
| Plastic strain, outer fiber | κ h / 2 − f_y / E | 6.5e-4 |

Spike results (CalculiX 2.24, C3D10, `NLGEOM`):

| Elements (thickness) | Tets | Under load | Permanent | Plastic strain at mid-length |
|---|---|---|---|---|
| 2 | 240 | +0.7 % | +4.7 % | 6.0e-4 |
| 4 | 1,440 | −0.9 % | −4.6 % | 6.3e-4 |
| 6 | 6,480 | −0.9 % | −4.6 % | 6.4e-4 |

The test asks for ±2 % under load, ±8 % permanent and ±10 % plastic strain.

- **The clamp matters.** With the root held in all directions the same beam gave −1.5 % and −6.4 % (another
  mesh and loading: −2.2 % and −8.9 %), close to or over these tolerances. Hence the clamp above.
- **The section is narrow on purpose.** At 10 × 3 mm the FEM converged 4 to 10 % below beam theory under
  load and about 20 % below in permanent deflection, as a wide section is partly restrained across its width, which
  beam theory ignores.
- **The load must not yield the loaded face,** hence the rigid body: a traction over yield on the face
  itself gave mesh-dependent nonsense.
- **Near collapse (1.5 M_y) everything gets sensitive:** at 1.4 M_y two elements across were 18 % off under
  load on one mesh.

**Wide sections** get their own test, as brackets are mostly wide. The same beam in plane strain (both sides held
in y), against an integration of the stress through the thickness (von Mises, no stress across the thickness). The
spike used four elements through the thickness, with the couple on an elastic end block:

| Moment | Quantity | By hand | FEM |
|---|---|---|---|
| 1.3 M_y | Under load | 1.651 mm | −0.2 % |
| 1.3 M_y | Permanent | 0.062 mm | −1 % |
| 1.5 M_y | Under load | 2.297 mm | −1.3 % |
| 1.5 M_y | Permanent | 0.464 mm | −4.8 % |

The test uses 1.5 M_y, where the permanent part is large enough to judge.

**Strains near the limit** get one too: the test above reaches 0.065 %, far below any limit. The narrow beam with the
curve (235, 0), (300, 0.01), (340, 0.03), (360, 0.1) at 1.9 M_y, against an integration over the
section and a circular arc. It also covers a curve of several points:

| Quantity | By hand | FEM, 4 elements |
|---|---|---|
| Under load | 22.48 mm | −0.9 % |
| Permanent | 20.28 mm | −1.0 % |
| Plastic strain, outer fiber | 1.82 % | 1.86 % |

**The load after:** the narrow beam at 1.3 M_y, unloaded and loaded again to 0.6 of that moment, moved 1.047 mm from
its bent shape, as elastic theory gives, with no more plastic strain.

Further tests: the propped cantilever against its hand value; a yielding case below yield equals the linear
result; a spec without a curve or a factor is refused; a body acceleration that is
applied, removed and applied again gives the right reactions in each step; a one-element wall is INCONCLUSIVE.

## Cost

Measured on an Apple M1 Max, 8 threads, SPOOLES, a cantilever of 100 × 10 × 3 mm loaded to 1.3 × its yield force
(45.8 N at its end) and unloaded (25 to 27 solver iterations). Yield 235 MPa, hardening of 210 MPa per unit of
strain, `NLGEOM` with automatic increments, 3 and 4 elements through the thickness:

| Tets (nodes) | Linear | Load and unload | Memory, linear → plastic |
|---|---|---|---|
| 14,400 (23,919) | 2.0 s | 46 s | 0.66 → 0.90 GB |
| 38,400 (60,669) | 7.5 s | 194 s (722 CPU s) | 1.50 → 2.14 GB |

- **Time** is about the number of iterations times a linear solve: 23 to 26 times here. Contact will add
  iterations.
- **Each case of `then`** adds two steps. They are mostly elastic, so they need few iterations; one reload without
  its unloading took 29 s where load and unload took 20 s (small cantilever, on a busy machine).
- **The second mesh dominates.** 1.6 times finer is about 4 times the tets, so a part of 40,000 tets means
  minutes on the first mesh and, as a rough extrapolation, the better part of an hour on the second, per
  yielding case.
- **Memory** is about 1.4 times a linear run's; the pool's estimate (C14) needs that factor.
- **The CPU time limit** of a run (900 s at least, else from the mesh size) is set for linear runs: the
  38,400-tet run came close. Plastic runs need their own.

## Not covered

- **That the object stays retained** beyond what the part and the permanent limits show: screws, nuts, the
  wall and the carried object are not checked.
- **The dynamics of the crash.** The load is static, and `load_basis` says why that will do.
- **Fracture** (only as far as the strain limit stands for it) and fatigue.
- **Strain rate.** Steel yields later when loaded fast, so the part bends less than calculated. But it also passes on
  more force: what the check says of the reactions on screws and walls is then too low.
- **Buckling** that an imperfection would start (the report warns of it).
- **Another crash, and long use after one.** The cases of `then` show that the bent part still carries them. Every
  other case starts from the undamaged part, and a bent part is taken to be replaced.
- **Prints, wood, bonded checks.** `AssemblyCheck` leaves yielding cases out.

## Order of work

1. Material curve, specification, the plastic run (load, unload, the cases of `then`) with rigid supports and rigid
   bodies, criteria, report, the validation tests. Push-only supports and preload are refused.
2. A spike on what is [not tested yet](#push-only-supports) of push-only supports. Then those supports as springs, and
   preload.

Part 1 alone doesn't cover a part resting on a base. If the spike fails or part 2 slips, the RFC is split.

## Settled questions

Answered by the owner on 2026-12-26; the text above follows the answers.

| Question | Answer |
|---|---|
| What does a yielding case's safety factor act on? | The loads, as in EN 1993-1-5 C.7 and C.9. No default |
| A default plastic strain limit? | None; each case states its own, with its source, and lower ones for bends and welds |
| May a material without a curve be taken as perfectly plastic? | No: the curve is stated, however flat |
| Full load not reached: INCONCLUSIVE or FAIL? | INCONCLUSIVE, with the share reached |
| How closely must the two meshes agree? | 10 % of the permanent limit and 20 % of the strain limit; revisit after real parts |
| Is bending shown by a `yields` field, or by a new verdict? | The field |
| Must a yielding case have a permanent limit? | No. Without one, the report says that the final shape wasn't judged |
| Is the cost acceptable? | Yes, for now. Refine only where the part yielded if real parts are too slow |
| Must a yielding case name the load cases that the bent part still carries (`then`)? | It must say; an empty list is allowed, and the report points it out |
| Which factor do the cases of `then` get? | The yielding case's, not their own, which is meant for stress |
| Is stating the pulse in words (`load_basis`) enough? | Yes. cadder computes no dynamic factor: that needs the part's period, which it doesn't calculate |
| How is plastic strain near a support judged? | As a hinge, with nothing excluded, if the yielding reaches through the wall |
| Are the untested push-only supports part of this RFC? | Yes, as part 2, after a spike |
