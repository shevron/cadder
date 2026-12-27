# RFC: Members that press on each other but slide and lift

| | |
|---|---|
| **State** | **IMPLEMENTED** |
| **Version** | 1.0 |
| **Created** | 2026-12-25 |
| **Updated** | 2026-12-25 |
| **Decisions** | Extends C12 ([`decisions.md`](../../decisions.md)) |
| **Design** | [`design/fem.md`](../../design/fem.md) |

## Problem

A `BondedCheck` can only join its members with a `Bond`: the faces are tied fully, as by glue
([`design/fem.md`](../../design/fem.md)). Many joints are not glue. An example is a wide solid-wood board with
battens across its grain, screwed in slots so that the wood can swell. Tied, board and batten bend as one deep
section, and the check **overstates the strength**: 48 % of the limit in one such case, where a separate
calculation with battens that only press on the board, held at three screws each, gives 72 %.

Three behaviors are missing:

- no shear along the face;
- contact that only pushes, so that a member can lift off;
- places where a screw holds the members together across the face, rigidly or with a stiffness, while they may
  still slide.

## Proposal

### What a project writes

A new `Contact` beside `Bond`, in a new field `contacts` of `BondedCheck`:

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
            fastenings=(Fastening("front", Cylinder(...)), Fastening("back", Cylinder(...))),
        ),
    ),
)
```

| Field | Means | Default |
|---|---|---|
| `Contact.stiffness_n_mm3` | The faces give under pressure, as an elastic support does | 0: rigid |
| `Fastening.pull_n_mm` | The screw's stiffness across the face, in both directions, over its region | 0: rigid |
| `Fastening.slip_n_mm` | The screw's stiffness along the face, such as its slip modulus | 0: free, a slot |

`contacts` is left out of the hashed data while it is empty, so **existing verdicts stay fresh**.

### How it is solved

cadder finds the contact itself, as it does for push-only supports. Each mid-edge node of the finer mesh's face
gets an extra node that stands for its gap to the other member's face (CalculiX's `*EQUATION`). Holding the gap
at zero is contact, leaving it free is an open joint, and a spring on it is a stiffness. The search closes gaps
that would overlap and opens those that would pull.

- **Every member must be held.** Sliding members are separate bodies, so the check for a free part (`mobility`)
  looks at each member's motions. A board that only lies on battens can slide off: a support or a fastening
  with `slip_n_mm` must hold it, and the error names the member and its motion.
- **Reactions** include the contact forces on nodes that a support holds. CalculiX leaves those out.
- **Judging:** strength is judged away from the outline of the contact and of each fastening, as for a bond.

## Alternatives

A spike solved two equal steel layers, 100 × 10 × 2.5 mm each, as a cantilever (3 156 tetrahedra). Simple beam
theory gives 0.064 mm at the tip for two layers that slide, 0.016 mm for one solid beam and 0.128 mm for one
layer alone. The load is spread over the last 3 mm, so slightly smaller values are expected.

| | cadder's own search (proposed) | CalculiX's `*CONTACT PAIR`, surface to surface |
|---|---|---|
| Layers pressed together | 0.0620 mm, 12 solves, about 11 s | 0.0620 mm, 21 iterations, about 14 s |
| Upper layer lifted | 0.1240 mm, 1 solve, about 1 s | Not solved in 60 CPU s |
| A member free to move | Found before solving | Up to the project to notice |
| Together with push-only supports | One search | A search inside a search |

Tied, the same model gives 0.0156 mm.

A `kind` on `Bond` instead of a new class was considered. The fastenings and the stiffness mean nothing on a glue
line, and a joint that slides is not a bond.

## Limits

- No friction, and no tightening force of the screws. Leaving out friction is the safe side for the strength of
  the members bending together.
- Faces that touch at the start only, within the tolerance of a bond (0.2 mm). An initial gap is not modeled.
- The screws themselves are not checked.
- More solves than a tied model, one after another. The search starts from a rougher mesh, as for supports.

## Done when

- Two stacked beams that slide have the sum of their stiffnesses, and the full composite stiffness when tied.
- A lifted member comes off, and a fastening holds it.
- A member that nothing holds is reported by name.
- The guide and the design describe it, and C12 is updated.
