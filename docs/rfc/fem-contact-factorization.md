# RFC: find contact with one factorization per mesh

| | |
|---|---|
| **State** | **DRAFT** |
| **Version** | 0.1 |
| **Created** | 2026-12-22 |
| **Updated** | 2026-12-22 |
| **Decisions** | Touches C14 ([`decisions.md`](../decisions.md)); would add one |
| **Issues** | Related: [#8](https://github.com/shevron/cadder/issues/8), [#45](https://github.com/shevron/cadder/issues/45) |

## Problem

A push-only support makes a check nonlinear, and cadder finds its contact by repeated solves
([`design/fem.md`](../design/fem.md), Contact). Each pass is a new CalculiX process that assembles and
factors the whole stiffness matrix. Between the passes and load cases of one mesh only the contact and
the loads change; the part's own stiffness doesn't.

Measured on the logs of nine official checks of one project, mostly glued timber parts with push-only
supports, run 2026-12-19 to 12-21 with the FEM code as it is now:

| CalculiX runs counted | Runs | CPU s |
|---|---|---|
| All | 323 | 6 142 |
| The first pass of each load case on each mesh | | 1 588 |
| The slowest one on each mesh | 20 | 748 |

So about three quarters of the solver's time goes to contact passes after the first. `--quick` has the
same problem: one quick run took 512 CPU s, of which one run per mesh would be 21. Checks without
push-only supports don't have it.

## What CalculiX offers

Checked with CalculiX 2.24, the version `cadder fem-setup` installs.

| Feature | Use |
|---|---|
| Several `*STEP`s in one run | None: the same step twice factored twice (3.7 s, one step 2.0 s) |
| `*SUBSTRUCTURE GENERATE`, `*GREEN` | They factor once, but solve once for every possible contact direction, which is too many (below) |
| `*FREQUENCY, SOLVER=MATRIXSTORAGE` | **Writes the assembled stiffness matrix** (`.sti`, `.dof`) and stops |

It has no way to keep a factorization from one run to the next.

## Proposal

**cadder finds the contact with a factorization it keeps. CalculiX still gives every result that is
judged.** For each mesh of a check with push-only supports:

1. **Export once.** CalculiX writes the stiffness matrix of the part without its push-only supports.
2. **Factor once,** in cadder's process, with the fixed supports applied.
3. **Search.** Each pass of each load case solves for the forces at the points in contact, with
   conjugate gradients: one solve with the kept factorization per iteration. The rules that release
   and take back faces stay as they are (`update_contact`, `hold_part`).
4. **Confirm.** CalculiX solves each load case on the contact found, as today. If `update_contact`
   changes nothing, the case is done. Otherwise today's loop goes on from there.

Step 4 keeps what a verdict rests on: the same solver, the same test that the contact has settled, and
the same stresses, reactions, input files and pictures. A poor search costs time; it can't pass a
contact state that today's test would refuse.

The rough mesh only gives the finer ones a start, so it may need no CalculiX run after the export.

### Evidence

A spike on a stored model: one printed bracket, 12 681 tets, 68 892 unknowns, two load cases with
about 535 contact nodes each. The matrix was factored with SciPy's `splu`, without the contact.

| Step | Time |
|---|---|
| CalculiX: one full run | 2.0 s |
| CalculiX: write the matrix | 2.4 s |
| Read and factor it, once per mesh | 7.2 s |
| One contact pass with the kept factorization (25 iterations) | 0.7 s |
| Responses of all 4 221 possible contact points, computed beforehand | 70 s |

- The displacements agree with CalculiX's to 2.4 × 10⁻⁶ of the largest one, for both load cases.
- A pass is about 3 times faster than a run. On so small a mesh the export and the factorization
  only pay off after 7-8 passes, counted over all load cases.
- Solving on demand is what makes it work. Computing all responses beforehand, as a substructure
  does, costs more than it saves.

The gain should grow with the mesh, since factoring grows faster than solving. That isn't measured.

### Expected saving

With one CalculiX run per load case and mesh, the nine checks above would take about 1 590 CPU s
instead of 6 140: **at most 74 % less**, before the cost of the export, the factorization and the
search.

## What must be solved

The spike had none of these.

- **Parts held only by contact.** Without its push-only supports such a part is free to move, and its
  matrix can't be factored. It needs a temporary hold whose effect is then removed exactly.
- **Loads on glued nodes and rigid bodies.** CalculiX eliminates tied nodes from the matrix it writes:
  in a stored bonded model all 2 012 of them were missing. A load on one, self-weight for example,
  must be moved to the nodes it is tied to, and the files don't say how. cadder would compute the ties
  itself, or [a conforming mesh](fem-from-brep.md) would remove those of the bonds.
- **Elastic push-only supports.** Their springs must stay out of the exported matrix and enter the
  contact equations, or they are part of every state.
- **Play and preload.** Both prescribe a displacement at the contact instead of zero.
- **Radial supports.** Their contact direction differs from node to node.

A check with something the search doesn't support yet uses today's loop, and the log says so.

## Steps

1. **Spike: is it worth it?** The whole search, from its usual start, on a project's two slowest
   contact checks, bonded ones included, and on one mesh of over 250 000 tets. Measure the time, the
   memory and the number of passes.
   **Go on only if** both checks end in the same contact state with the same criteria, and the solving
   takes at most a third of today's time, everything included. Otherwise reject this RFC and record
   the numbers here.
2. **Single parts** with rigid push-only supports. Tests on the fixture project compare the contact,
   the displacements and the criteria with today's loop.
3. **The rest,** one at a time and each with its test: parts held only by contact, elastic supports,
   play, preload, radial supports, rigid bodies, bonds.
4. **Memory.** The pool (C14) leases the factorization too, with an estimate fitted to measurements.
5. **Clean up.** Today's loop stays as the confirmation and the fallback.

## Risks

- **Memory.** The factorization stays in memory during the search. SciPy's may need more than
  CalculiX's on a large mesh, and the pool's estimates are already off
  ([#45](https://github.com/shevron/cadder/issues/45)).
- **A second solver to maintain.** It has to agree with CalculiX on supports, ties and springs. Step 4
  of the proposal shows a disagreement as extra passes, which the log counts.
- **Contact that cycles.** Where the search ends between several states, it may choose another one
  than today, and results near a limit may move. Step 1 must look for this.
- **CalculiX's file format.** The matrix is a text file (83 MB in the spike, 184 MB for a bonded model
  of 47 320 nodes), and a new version may change it.

## Alternatives

| Alternative | Why not |
|---|---|
| A faster solver in CalculiX (PaStiX, PARDISO) | Makes each run faster, not fewer. It needs a `ccx` of one's own (`--solver`), and would still help here |
| CalculiX's own contact (`*CONTACT PAIR`) | It iterates inside one run, but the matrix changes with the contact there too. Not measured |
| A better start from the coarse mesh ([#8](https://github.com/shevron/cadder/issues/8)) | Saves perhaps one pass per case on the fine mesh. Works with this proposal, and matters less after it |
| Trained reduced-order models (POD, surrogates) | They need many FEM runs per part, and a changed hole or rib can invalidate them. They are weakest at local peak stress, and an approximate answer hides weak modeling |
| Solving everything in cadder | It would replace the solver that verdicts rest on, for the last run per load case |

## Open questions

1. Which factorization? SciPy already comes with build123d (cadder would declare it), but `splu` uses
   one core and doesn't exploit symmetry. A sparse Cholesky would be faster, but is a new package whose
   license and wheels need a look.
2. How is a part held that only contact holds: by temporary springs, or by a few contact points?
3. From how many expected passes is it worth it? Small meshes with few passes should keep today's loop.
4. Do recorded verdicts become stale? The hashes don't cover the solver
   ([`design/fem.md`](../design/fem.md), Verdicts), so they would not. Is that right for this change?
