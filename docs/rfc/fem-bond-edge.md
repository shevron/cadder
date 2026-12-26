# RFC: judge strength beside a bond at a fixed distance

| | |
|---|---|
| **State** | **DRAFT** |
| **Version** | 0.1 |
| **Created** | 2026-12-26 |
| **Updated** | 2026-12-26 |

## Problem

Where a member ends on another, the model has a sharp corner that the real joint doesn't have (a weld has a
fillet). The stress there has no limit: it grows as the mesh gets finer. cadder leaves out a strip of 1.5 element
sizes beside each bond's outline, so the strip shrinks with the mesh and the judged stress keeps growing. The
verdict then depends on the element size.

**Seen on** a steel tube, 80 × 80 mm with a 6.3 mm wall, with a 20 mm plate welded round three of its sides, one weld
ending on the tube's edge. The allowable is 157 MPa (235 MPa over 1.5). Largest von Mises stress (MPa) in the tube
near the plate, at nodes at least that far from the bonds' outlines:

| Element size (mm) | 1.5 elements (today) | t/2 = 3.15 mm | t = 6.3 mm | 1.5 t = 9.45 mm |
|---|---|---|---|---|
| 3.0 | 105 | 115 | 93 | 93 |
| 2.7 | 108 | 109 | 99 | 91 |
| 2.3 | 124 | 124 | 107 | 92 |
| 1.9 | 132 | 132 | 117 | 93 |
| 1.7 | **179** | 133 | 114 | 95 |

- Today's rule has not settled at the finest mesh, and turns the verdict from 84 % to 114 % between the last two.
- At t/2 those two agree within 1 %, but the meshes coarser than about t/3 read up to 17 % too low.

**Shown fixed by** the same check giving the same verdict on both of the finest meshes, and by a new test: two
members with such a corner, whose judged stress changes by less than 5 % between two fine meshes.

## Proposal

A `Bond` may say how far from its outline strength is judged:

```python
Bond("tube", "plate", Box(...), "welded", judged_from_mm=0.5 * WALL)
```

| | Rule |
|---|---|
| Strip left out beside that bond | The larger of `judged_from_mm` and 1.5 element sizes |
| Default (`None`) | Today's rule. The field is left out of the hashed data, so no recorded verdict goes stale |
| Mesh | Fine elements beside the bond, at most `judged_from_mm` / 1.5, so that the fixed distance sets the strip |
| Report | Names the distance, and gives the utilization by today's rule beside the judged one |

- **Recommended value: half the thickness of the thinnest wall at the weld,** for ductile metal under static load. Such a
  metal yields a little at the corner and passes the load on.
- **Not for** glue, wood, prints or other brittle materials, nor for fatigue: a corner's peak can start a crack there.
- **The weld itself stays unjudged,** as now: check its throat by hand.

## What it costs

It **relaxes the criterion**: on fine meshes, stress that is judged today is left out. That is why it is set per
bond, is part of the spec that is hashed, and why the report shows today's figure too. An author could still raise the
distance until a part passes; the guide and the analyst's instructions would name t/2 as the most to accept
without a reason in the check's `source`.

## Alternatives

| Option | For | Against |
|---|---|---|
| **Fixed distance** (proposed) | Small change, settles with the mesh | Says less than the stress at the weld's toe |
| Extrapolate to the toe from t/2 and 3t/2 | An established way to read stress at a weld; higher, so safer | Made for fatigue; needs a path on the surface away from the toe, which a bond that ends on an edge doesn't give |
| Model the weld's fillet | Closest to the real part | More geometry and finer meshes in every weldment; its own toe is sharp too |
| A wider strip for every bond | No new field | Relaxes checks that don't need it, glued ones included |

The extrapolation matters here. Applied roughly, to the largest stresses in the table (1.5 × the one at t/2 − 0.5 ×
the one at 1.5 t), it gives 151 to 152 MPa on the two finest meshes: **97 % instead of 84 %**. Reading at 0.4 t and
1.0 t gave 191 and 222 MPa, as 0.4 t is only 1.3 to 1.5 of their elements.

The read-out points are those attributed to DNV-RP-C203 (t/2, 3t/2) and to the IIW's fatigue recommendations (0.4 t,
1.0 t) in secondary sources. *Not checked against the documents themselves.*

## Questions for the owner

1. Plain stress at t/2 (84 % here), or extrapolated to the toe (about 97 %)? Recommended: plain, for static loads on
   ductile metal only.
2. Should cadder refuse `judged_from_mm` on a bond with a member that isn't a ductile metal? A material
   only says whether it is isotropic. Recommended: refuse the others, and leave ductility to the author and the analyst.
3. Contacts and fastenings have the same strip. Recommended: leave them until a check needs it.

## Work

Depends on each bond having its own outline: several bonds between the same two members must not hide each other.
Then the field, the strip, the mesh size beside the bond, the report's second figure, the test above, the guide and the
analyst's instructions.
