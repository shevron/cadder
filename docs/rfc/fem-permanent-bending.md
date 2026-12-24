# RFC: load cases that accept permanent bending

| | |
|---|---|
| **State** | **DRAFT** |
| **Version** | 0.1 |
| **Created** | 2026-12-24 |
| **Updated** | 2026-12-24 |

**Contents:** [Problem](#problem) · [Proposal](#proposal) · [Specification API](#specification-api) ·
[Solving](#solving) · [Verdict](#verdict) · [Validation](#validation) · [Cost](#cost) ·
[Not covered](#not-covered) · [Order of work](#order-of-work) · [Open questions](#open-questions)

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
it holds at all. Raising the allowable or lowering the load would hide both.

**What the fixed check shows:** a cantilever bent past its yield moment and unloaded keeps the permanent
deflection that beam theory gives ([Validation](#validation)). Today no such result exists.

## Proposal

A load case may say that the part **may yield** under it, with a limit on the plastic strain. Such a case is
solved with plasticity, loaded and unloaded, and judged by plastic strain and permanent displacement. Every
other case is checked exactly as today.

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
    yielding=Yielding(max_plastic_strain=0.05, source="...", assumed=True),
)

DisplacementLimit("retains", region, limit_mm=4.0, load_cases=("crash",), permanent=True)
RigidTiltLimit("stays_put", "box", 5.0, axis, load_cases=("crash",), permanent=True)
```

- **`LoadCase.yielding`** (`None`: elastic, as today).
- **`permanent`** on the displacement and rigid limits: judged after unloading. Without it a limit is judged
  under load.
- **A yielding case is judged only by limits that name it.** Limits with empty `load_cases` and
  `default_displacement_limit_mm` are stiffness limits for normal use. It needs at least one permanent limit:
  what "still works" means is the part's to say.
- **No default factor or strain limit.** The part's factor on strength (default 3) was chosen for stress; on
  a load that may yield the part it means something else, so the case states its own.

The material states its plastic behavior, with where the numbers come from:

```toml
[steel_s235.plasticity]
curve = [[235.0, 0.0], [238.0, 0.02]]  # true stress (MPa), plastic strain
source = "..."
assumed = true
```

- The first point is the yield point: plastic strain 0, stress equal to the material's strength.
- Isotropic materials only. A yielding case on a print, wood or a `BondedCheck` is a spec error.
- cadder ships no values (as for every material). EN 1993-1-5 Annex C gives models for structural steel: a
  nearly flat yield plateau, or linear hardening. Check the values in the standard before using them; this
  RFC doesn't verify them.

New fields are omitted from the serialized spec when unset, so no existing verdict goes stale.

## Solving

Elastic cases are solved first, as today. A yielding case whose factored linear stress stays below yield
everywhere (raw peak) is judged from that solve: nothing would yield. Otherwise it gets its own CalculiX run:

| Step | Loads |
|---|---|
| 0 | Screw preloads, if any |
| 1 | The case's loads × its safety factor, in automatic increments |
| 2 | Loads removed (preloads stay) |

- **`NLGEOM` is required.** Without it, CalculiX 2.24's plasticity is badly off as soon as the part turns:
  on the [validation](#validation) cantilever (0.07 rad) the permanent deflection came out 52 to 78 % under
  the hand calculation, depending on the mesh, and on one 150 mm long it didn't converge.
- **Yielding cases are never scaled** from one another.
- **The material card stays.** `*PLASTIC` with cadder's `ENGINEERING CONSTANTS` set to isotropic values gave
  the same result as with isotropic `*ELASTIC`.
- **The `.frd` is read per step**, keeping the last increment of each.

### Push-only supports

cadder finds their contact by solving again with a changed set of held nodes
([design](../design/fem.md#contact)). Plasticity depends on the path, and contact may differ between loading
and unloading, so one final set of held nodes is wrong.

| Option | Verdict |
|---|---|
| cadder's search, per load increment, restarting CalculiX | Much code, many restarts, releasing a moved node is awkward |
| CalculiX `*CONTACT PAIR` | Needs a meshed body behind every support; a spec has regions only |
| **Compression-only nonlinear springs (recommended)**: `SPRINGA` from each node to a fixed node | Contact is part of the solve; no new geometry |

A spike on a propped cantilever gave a prop force of 88.20 N against 88.12 N by hand, and released it when
the load was reversed or removed (needs `NLGEOM`). The spring forces give the reactions. Play is an offset
in the spring's table, an elastic support a finite slope, a radial support a spring along the radius.

Elastic cases keep today's search. Still to be settled by tests: the spring stiffness of a rigid support, a
part held by push-only supports alone once unloaded (a very weak tension branch keeps the system
solvable), play, radial springs, preload followed by unloading, and body accelerations across steps.

## Verdict

For a yielding case, per criterion PASS, MARGINAL (from 85 %), FAIL as today:

| Criterion | Judged |
|---|---|
| `plastic_strain/<case>` | Largest equivalent plastic strain (CalculiX `PEEQ`) over its limit, away from load and support edges, as stress is. A raw peak over the limit is at least MARGINAL |
| Each permanent limit | After unloading |
| Each other limit naming the case | Under load |

It is **INCONCLUSIVE** when a sanity check fails:

- **The full load is not reached.** The report says at what share CalculiX stopped. That can be collapse or
  a numerical failure, which the solver doesn't tell apart.
- **Balance of forces** under load.
- **Two meshes disagree.** Always two, without the 0.6 to 1.6 band: a coarse mesh can miss yielding
  altogether. Proposed: the permanent displacement changes by more than 10 % of its limit, or the plastic
  strain by more than 20 % of its limit.
- **A yielded spot has fewer than two elements across the wall.** With one quadratic element through the
  thickness the spike's cantilever kept no permanent deflection at all, a false pass.

`fem/verdicts.toml` keeps its four verdicts. An entry gains `yields = "crash"`, and every summary shows it
(`PASS, bends: crash, 0.8 mm`), so a passing part that stays bent is not mistaken for one that doesn't. The
report adds the permanent shape and a plastic strain picture. `--quick` solves yielding cases elastically
and says they are not judged.

## Validation

A test in `tests/test_fem.py`: a cantilever of square section 3 × 3 mm, 60 mm long, yield 235 MPa,
perfectly plastic, with a couple of 1.3 × its yield moment on a rigid body at the free end, then unloaded.
In pure bending the moment is the same all along:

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

- **The section is narrow on purpose.** At 10 × 3 mm the FEM converged 4 to 10 % below beam theory under
  load and about 20 % below in permanent deflection, consistent with a wide section being partly restrained
  across its width, which beam theory ignores.
- **The load must not yield the loaded face,** hence the rigid body: a traction over yield on the face
  itself gave mesh-dependent nonsense.
- **Near collapse (1.5 M_y) everything gets sensitive:** at 1.4 M_y two elements across were 18 % off under
  load on one mesh.

Further tests: the propped cantilever against its hand value; a yielding case below yield equals the linear
result; a spec without a curve or a factor is refused; a one-element wall is INCONCLUSIVE.

## Cost

Measured on an Apple M1 Max, 8 threads, SPOOLES, a cantilever loaded to 1.3 × its yield force and unloaded
(25 to 27 solver iterations), `NLGEOM` with automatic increments:

| Tets (nodes) | Linear | Load and unload | Memory, linear → plastic |
|---|---|---|---|
| 14,400 (23,919) | 2.0 s | 46 s | 0.66 → 0.90 GB |
| 38,400 (60,669) | 7.5 s | 194 s (722 CPU s) | 1.50 → 2.14 GB |

- **Time** is about the number of iterations times a linear solve: 23 to 26 times here. Contact will add
  iterations.
- **The second mesh dominates.** 1.6 times finer is about 4 times the tets, so a part of 40,000 tets means
  minutes on the first mesh and, as a rough extrapolation, the better part of an hour on the second, per
  yielding case.
- **Memory** is about 1.4 times a linear run's; the pool's estimate (C14) needs that factor.
- **The CPU time limit** of a run (900 s at least, else from the mesh size) is set for linear runs: the
  38,400-tet run came close. Plastic runs need their own.

## Not covered

- **That the object stays retained** beyond what the part and the permanent limits show: screws, nuts, the
  wall and the carried object are not checked.
- **Fracture** (only as far as the strain limit stands for it), fatigue, and strain-rate effects.
- **Buckling** that an imperfection would start.
- **The bent part's next load.** Each case starts from the undamaged part; a bent part is taken to be
  replaced.
- **Prints, wood, bonded checks.** `AssemblyCheck` leaves yielding cases out.

## Order of work

1. Material curve, specification, the plastic run with rigid supports and rigid bodies, criteria, report,
   the validation test.
2. Push-only supports as springs, then preload.

Part 1 alone doesn't cover a part resting on a base; if part 2 slips, the RFC is split.

## Open questions

For the owner; the recommendation is what the text above assumes.

| # | Question | Recommendation |
|---|---|---|
| 1 | Does a yielding case's safety factor multiply the loads, with no default? | Yes |
| 2 | A default plastic strain limit? EN 1993-1-5 C.8 recommends 5 % principal membrane strain, another measure than a peak equivalent strain | None; each part states its own, with its source |
| 3 | May a material without a curve be taken as perfectly plastic? | No: the curve is stated, however flat |
| 4 | Full load not reached: INCONCLUSIVE or FAIL? | INCONCLUSIVE, with the share reached |
| 5 | Are the mesh agreement tolerances (10 % and 20 % of the limits) acceptable? | Yes, revisit after real parts |
| 6 | Is bending shown by a `yields` field, or a new verdict such as `PASS_BENT`? | The field |
| 7 | Must a yielding case have a permanent limit? | Yes |
| 8 | Is the cost acceptable, or should the second mesh refine only where the part yielded? | Accept at first; refine locally if real parts are too slow |
