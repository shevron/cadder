# RFC: assembly checks from condensed parts

| | |
|---|---|
| **State** | **DRAFT** |
| **Version** | 0.1 |
| **Created** | 2026-12-22 |
| **Updated** | 2026-12-22 |
| **Decisions** | Would add one ([`decisions.md`](../decisions.md)) |

## Problem

A part's check holds its neighbours rigid. How parts move together is left to `AssemblyCheck`, which
adds up displacements the parts' own checks recorded, and to calculations by hand
([`guide/fem.md`](../guide/fem.md#assembly-checks-deflections-and-play-that-add-up)). That leaves three gaps:

- **Rotation at a joint is lost.** When a part turns a little where the next one is fastened, the far
  end of the next one moves by that turn times its length. The sum has no such term. It is then **too
  small**, not a worst case, unless the author thought of a limit at the right point
  (`RigidShiftLimit`).
- **How parts share a load is assumed.** Each part's loads are what its author worked out. Where a load
  has more than one path, the split depends on the parts' stiffness, which no check knows.
- **Play is a fixed number.** It is added as a length, without the lever it acts on.

`BondedCheck` solves parts together, but as glued: no screws that give, no pins, no play. Its one model
grows with every part and is solved again when any of them changes.

### How large the first gap can be

Two plastic parts joined on a face: an arm of 80 × 20 × 8 mm held at one end, and a post of
12 × 20 × 60 mm on the other, with 100 N at the post's top (21 471 unknowns). The arm's own check was
given the post's force and couple, as a careful author would. Movement of the post's top, along the load:

| Load | Both parts in one model | Sum of the parts' own deflections | Condensed, rigid joint | Condensed, even joint |
|---|---|---|---|---|
| Along the arm | 18.32 mm | 2.34 mm (−87 %) | 18.01 mm (−1.7 %) | 18.89 mm (+3.1 %) |
| Across the arm | 15.89 mm | 2.72 mm (−83 %) | 15.57 mm (−2.0 %) | 16.70 mm (+5.1 %) |
| Down | 7.78 mm | 7.78 mm | 7.78 mm | 7.78 mm |

The case was chosen to show the gap: a tall part on a flexible one. Short, stiff parts lose less, and
a load without a lever loses nothing.

## Proposal

**Replace each part by its stiffness at its joints, and solve the assembly with those.** This is static
condensation, a reduced-order model that is exact for a linear part: nothing is trained or fitted.

1. **Interfaces.** A part names the places where others are fastened: a region and a reference point, as
   a `RigidBody` has now. Each interface moves as a rigid body, with 6 motions.
2. **Condense.** One CalculiX run per part gives the stiffness between its interfaces, a small matrix
   (12 × 12 for two). It is kept with the hashes of the geometry, the material and the interfaces, and
   computed again only when they change.
3. **Assemble.** The assembly model places the parts. A joint says what two interfaces share: all
   motions (screwed), some (a pin, a slide), with a stiffness, or with play.
4. **Solve** the small system for each load case. Play and joints that only push are searched for as in a
   part's check, on a handful of unknowns.
5. **Report** the movement at the points that matter, judged against `AssemblyLimit`s, and the **forces
   at each joint**.

A moving machine is checked at several positions without condensing again: only the placements change.

**Strength stays with the parts' own checks.** The assembly gives the forces at the joints, to compare
with the parts' load cases. A part whose joint carries more than its load case assumes is reported. No
load is changed by itself (C6).

### Evidence that CalculiX can do it

`*SUBSTRUCTURE GENERATE` with the reference and rotation nodes of two `*RIGID BODY`s as the retained
nodes, CalculiX 2.24 as `cadder fem-setup` installs it, on a stored printed bracket (12 681 tets, 68 892
unknowns):

- one factorization, 2.9 s in all;
- the 12 × 12 matrix agrees with one computed separately from the exported stiffness matrix to
  2 × 10⁻¹⁰ of its largest entry;
- it has exactly six motions without stiffness, as a free body must.

## What it is not

- **Not a faster part check.** Most of the time there goes to finding contact, which
  [another proposal](https://github.com/shevron/cadder/pull/65) addresses without a reduced model.
  Neither proposal needs the other.
- **Not a screen before FEM.** `--quick` does that with the full model.
- **Not a surrogate.** A model trained on many runs of a part (POD, a neural network) would need new
  runs when a hole or a rib changes, and its error is hard to know.

## Limits

- **An interface that stays rigid is too stiff,** so movements come out a little small: up to 2 % in the
  test above. Spreading the joint's force evenly instead gives a little too much, up to 5 %. In all three
  load cases the true value was between the two or equal to both, so the report could give both. How far
  apart they are says whether the interface is well chosen.
- **Long glued faces don't fit.** They don't move as a rigid body. `BondedCheck` stays for them.
- **Linear parts only.** A part with push-only supports of its own must have them as joints.
- **Loads act at interfaces.** Self-weight needs one more run per part and direction.
- **Small movements.** A mechanism that moves far is a new position, not a load case.

## Steps

1. **Trial: does it matter?** On two assemblies of real projects, one of them with play, compare
   the condensed result with the parts solved in one model and with what is checked today.
   **Go on only if** the movements are within 10 % of the one model's, and for at least one assembly the
   answer differs from today's enough to change a verdict or a part's load. Otherwise reject this RFC and
   say why here.
2. **Condensed parts:** interfaces on a part, the CalculiX run, the stored matrix. The two-part test
   above becomes a test on the fixture project.
3. **Assemblies** with fixed joints, pins and slides, in place of the sum in `AssemblyCheck`.
4. **Play, push-only joints and elastic joints.**
5. **Joint forces** compared with the parts' load cases, in the summary and for the `fem-analyst`.

## Risks

- **Little demand so far.** Only one of the three projects looked at uses `AssemblyCheck`. Another
  computes the forces between its sliding sections by hand. Step 1 decides whether that is enough.
- **Joint stiffness is a guess.** A screwed joint gives by an amount nobody measured. The report must say
  which joints were assumed rigid.
- **More for an author to describe,** and to get wrong. Interfaces should come from handles where
  possible.
- **False confidence.** A result for a whole machine looks more certain than its joints are.

## Alternatives

| Alternative | Why not |
|---|---|
| Keep the sum, and add a rotation term | Fixes the first gap when the author enters the lever. Not the sharing of loads, nor play. **The fallback if step 1 fails** |
| `BondedCheck` for everything | Right for glue. Without pins, slides or play, and every change solves the whole model again |
| One model with contact between all parts | The most complete, and the slowest. Contact between two flexible parts is new modeling for cadder |
| Beam and spring models | Good for shafts and profiles, and could join as ready-made matrices. A printed bracket is no beam |

## Open questions

1. Are interfaces fields of a part, or of the assembly check that uses them?
2. Can they be derived from the handles that place the parts, with their regions?
3. Does a purchased shaft or profile get a formula's matrix, or is it meshed like any part?
4. Should the assembly's verdict use the rigid or the even joint, or the worse of the two?
5. Until this is built, should the guide warn that the sum can be too small?
