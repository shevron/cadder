# RFC: Judge strength beside a weld at a fixed distance

| | |
|---|---|
| **State** | **IMPLEMENTED** |
| **Version** | 1.0 |
| **Created** | 2026-12-26 |
| **Updated** | 2026-12-26 |
| **Decisions** | C23 ([`decisions.md`](../../decisions.md)) |
| **Design** | [`design/fem.md`](../../design/fem.md#bonds) |

## Problem

Where a member ends on another, the model has a sharp corner that the real joint doesn't have (a weld has a
fillet). The stress there has no limit: it grows as the mesh gets finer. cadder leaves out a strip of 1.5 element
sizes beside each bond's outline, so the strip shrinks with the mesh and the judged stress can keep growing. The
verdict then depends on the element size.

**Seen on** a steel tube, 80 × 80 mm with a 6.3 mm wall, with a 20 mm plate welded round three of its sides, one weld
ending on the tube's edge. With elements of 3.0 mm the check gave 84 % of the allowable, with 2.7 mm it gave 114 %.
Those sizes were the ones near the loads: cadder made nothing finer beside a bond, so nobody chose the size there.

## Proposal

A `Bond` may say how far from its outline strength is judged:

```python
Bond("tube", "plate", Box(...), "welded", judged_from_mm=0.5 * WALL)
```

| | Rule |
|---|---|
| Strip left out beside that bond | `judged_from_mm`, whatever the element size, from the true edge of the shared faces |
| Default (`None`) | The usual 1.5 element sizes. The field is left out of the hashed data, so no recorded verdict goes stale |
| Mesh | Elements beside the bond at most `judged_from_mm` / 1.5, in a quick run too |
| Sanity check | INCONCLUSIVE if the elements beside the bond are over 0.8 × `judged_from_mm` (0.4 of the wall) |
| Report | Names the distance, and gives the utilization with the usual strip beside the judged one |
| Members | A printed member or one with a grain is an error. Ductility is the author's and the analyst's to judge |

- **Recommended value: half the thickness of the thinnest wall at the weld,** for ductile metal under static load. Such a
  metal yields a little at the corner and passes the load on.
- **Not for** glue, wood, prints or other brittle materials, nor for fatigue: a corner's peak can start a crack there.
- **The weld itself stays unjudged:** check its throat by hand.

**This is a convention of cadder, not a rule of a standard.** The nearest guidance is the IIW's for fatigue
(IIW-1823-07, December 2008): the notch of the weld itself has practically no influence from 0.4 t (2.2.3.3, p. 22), and a
fine mesh has elements up to 0.4 t (2.2.3.4, p. 23). It then extrapolates to the weld's toe, which this does not.

## What it costs

It **relaxes the criterion**: on fine meshes, stress that is judged by default is left out. That is why it is set per
bond, is part of the spec that is hashed, and why the report shows the usual figure too. An author could still raise the
distance until a part passes; the guide and the analyst's instructions name t/2 as the most to accept
without a reason in the check's `source`.

## Trial

A later version of the same joint, with t/2 = 3.15 mm at every weld and the element size beside the welds set by hand.
Largest von Mises stress (MPa) in the tube near the plate:

| Elements beside the welds (mm) | From 3.15 mm of the welds, inner corners left out | At the tube's inner corners |
|---|---|---|
| 2.9 (refused as too coarse) | 98 | 106 |
| 2.1 (what the rule asks for) | 89 | 114 |
| 1.6 | 95 | 123 |

- Beside the welds the stress stays within 7 % on the two meshes that are fine enough, and doesn't grow steadily.
- **The rule doesn't cover other sharp corners.** The tube's inner corners, modeled without their radius, govern this
  check and grow with the mesh. Model such a radius.

## Alternatives

| Option | For | Against |
|---|---|---|
| **Fixed distance** (chosen) | Small change, settles with the mesh | Says less than the stress at the weld's toe |
| Extrapolate to the toe | An established way to read stress at a weld; higher, so safer | Made for fatigue; needs a path on the surface away from the toe, which a bond that ends on an edge doesn't give |
| Model the weld's fillet | Closest to the real part | More geometry and finer meshes in every weldment; its own toe is sharp too |
| A wider strip for every bond | No new field | Relaxes checks that don't need it, glued ones included |

Contacts and fastenings keep the usual strip until a check needs more.
