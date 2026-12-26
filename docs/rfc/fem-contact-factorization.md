# RFC: search for contact in cadder, with CalculiX's matrix

| | |
|---|---|
| **State** | **DRAFT** |
| **Version** | 0.3 |
| **Created** | 2026-12-22 |
| **Updated** | 2026-12-26 |
| **Decisions** | Touches C12 and C14 ([`decisions.md`](../decisions.md)); would add one |
| **Issues** | Related: [#8](https://github.com/shevron/cadder/issues/8), [#45](https://github.com/shevron/cadder/issues/45) |

## Problem

A push-only support pushes the part but can't pull it. Members of a bonded check that press on each other
(a `Contact`) behave the same way. Which spots touch depends on the solution, so cadder guesses, solves,
corrects the guess and solves again until nothing changes ([`design/fem.md`](../design/fem.md#contact)). Each
pass is a new CalculiX process that builds and factors the whole stiffness matrix, computes stresses and writes
files. Of all that, the search needs only the movements and the contact forces.

Counted on 2026-12-26 in the logs of the 31 official checks with push-only supports in four projects:

| | CPU s | Share |
|---|---|---|
| All CalculiX runs (1 313) | 47 979 | 100 % |
| Passes after the first of each load case and mesh | 33 462 | 70 % |
| Of those, on each check's last mesh | 23 235 | 48 % |

The runs include those on meshes that CalculiX then rejected. None of these checks has contacts between members,
so what those cost in a real check is not known.

Checks with neither push-only supports nor contacts between members don't have the problem: nothing is searched.

**Most of a run is its solver.** In a run on a glued part (353 000 unknowns), profiled on 2026-12-22, SPOOLES took 74 % of
the elapsed time. A sparse Cholesky factorization, which uses the matrix's symmetry, does the same work many
times faster and in less memory (Evidence).

## Proposal

**cadder solves the passes of the search itself, with the matrix CalculiX built. CalculiX still gives every
result that is judged.**

| Step | Today | Proposed |
|---|---|---|
| Build the stiffness matrix | CalculiX, every pass | CalculiX, once per mesh |
| Decide which spots touch | cadder | cadder, by the same rules |
| Solve during the search | CalculiX | cadder, with a Cholesky library |
| Last solve: stresses, reactions, files | CalculiX | CalculiX, unchanged |

For each mesh of a check with a contact to search:

1. **Export.** CalculiX writes the matrix of the model without any of its supports, with every gap between
   members open and without springs, and stops (`*FREQUENCY, SOLVER=MATRIXSTORAGE`). It writes the mass matrix
   beside it, which gives the self-weight ([below](#what-must-be-solved)).
2. **Order.** The library finds a good order of elimination, once: the matrix's pattern stays the same. This
   also tells how much memory the factorization takes, before any of it is used.
3. **Search.** For each pass, cadder holds the fixed supports and the points in contact, factors the matrix and
   solves. The contact forces follow from the movements. `update_contact`, `update_joints` and `hold_part` stay
   as they are.
4. **Confirm.** CalculiX solves each load case on the contact found, as today. If the update changes nothing,
   the case is done. Otherwise today's loop goes on from there. A state kept from contact that cycles is solved
   once and kept, as today: checked like the others, it would start the cycle again.

cadder gets no element formulas, materials, stress calculation or factorization of its own.

**Contacts between members fit the same scheme.** Each gap is an unknown of its own in the exported matrix
(cadder's `*EQUATION`s put it there), so closing it holds one unknown at zero, as for a support, and an elastic
contact or a fastening is a spring on it. cadder writes these equations itself, so it can also move the loads on
the nodes in them. Whether they are part of this proposal is an [open question](#open-questions); until the search
supports them, their checks keep today's loop.

**Load cases that accept permanent bending are not covered.** The RFC on
[those load cases](fem-permanent-bending.md) is accepted, but not built yet. It solves the ones that yield with
plasticity, where the matrix changes in each iteration, and is to model their push-only supports as springs inside
the CalculiX run. Elastic load cases keep the search described here.

The rough mesh only gives the finer ones a start, so it may need no CalculiX run after the export.

**The matrix is factored again in every pass.** Version 0.1 kept one factorization per mesh and added the
contact to it with conjugate gradients. With Cholesky a factorization is so cheap that this isn't needed, and
two of its problems go away: a part held only by contact needs no temporary hold, because `hold_part` already
makes sure that every state solved is held, and an elastic support is a change to the matrix's diagonal.

### Using only CalculiX

The search can also stay in CalculiX: that is today's loop, which is kept anyway as the confirmation and the
fallback. An option makes it the user's choice.

| Search | For whom |
|---|---|
| In cadder (default, once it has proved itself) | Everyone with the CalculiX that `cadder fem-setup` installs |
| In CalculiX | Who wants nothing solved outside CalculiX, or has a `ccx` with a faster solver |

A `ccx` of one's own already works (`CADDER_CCX`, and `--solver PASTIX` for example). With a fast solver in
it, today's loop may be fast enough, and it also speeds up the confirmation and the checks without contact.
**cadder doesn't build or ship such a CalculiX.** Which one a cloud worker runs is a matter of the
[cloud RFC](https://github.com/shevron/cadder/pull/16); neither proposal needs the other. Its task is one call of
`solve_cases`, which contains the search, so a worker without the Cholesky library would use today's loop.

- The option is explicit: setting `CADDER_CCX` or `--solver` doesn't change where the search runs.
- The log, the report and `result.json` say which search was used.
- Without the Cholesky library, or for a check the search doesn't support yet, cadder uses today's loop and
  the log says so.

## Evidence

### Whole searches on small models

Measured on 2026-12-26. A spike ran cadder's own search code on the exported matrix (solved with SciPy's `splu`)
beside today's loop, on the checks in cadder's FEM tests and two of its own: 66 searches on 2 400 to 80 000
unknowns. Of these, 34 needed more than one pass, up to 26. They cover rigid, elastic and radial push-only
supports, play, preload, contacts between members with and without fastenings, a held rigid body, and glued members
under self-weight.

| | Result |
|---|---|
| Same contact as today's loop | All 66 |
| Same number of passes | 65; the other took 3 instead of 26 ¹ |
| Confirmed by one CalculiX run | 62; the other 4 are contact that cycles |
| Largest difference in displacement from CalculiX, as a share of the largest one | 9 × 10⁻⁶ (glued and rigid bodies' nodes not compared) |

¹ CalculiX leaves a load that acts directly on a held node out of that node's reaction, so today's loop judges the
contact there without it. The spike counted it. When it left the load out too, it also took 26 passes.

These models are too small to say anything about time or memory.

### Cost of a pass on stored models

Measured on 2026-12-22 and not again since. The bond ties, the meshing of long round tubes and the supported gmsh
versions have changed, so the same checks may now give somewhat different meshes and matrices.

Copies of stored models, on a laptop with an M1 Max and 32 GB, other programs running. Cholesky is the one in
Apple's Accelerate, with METIS ordering, in double precision; CalculiX ran with 8 threads. The times are for one
state: factor and solve, without cadder's `update_contact`.

| Model | Unknowns | A CalculiX run | A pass with Cholesky | Setup, once per mesh |
|---|---|---|---|---|
| Printed bracket | 68 000 | 1.5 s | 0.1 s | 3 s |
| Glued rail | 353 000 | 14 s | 0.8 s | 23 s |
| Glued frame | 602 000 | 22 s | 1.5 s | 34 s |
| Glued panel | 860 000 | 21 s | 0.9 s | 41 s |
| Solid bracket | 1 170 000 | 275-499 s ² | 25 s | 69 s |

² From its log: four threads, two load cases at a time.

- **It agrees with CalculiX.** On the final contact state of the printed and the solid bracket, the largest
  difference in displacement is 1.5 × 10⁻⁶ and 7 × 10⁻⁷ of the largest one.
- **The setup is mostly text.** Writing and reading the matrix takes longer than ordering it. It costs about
  two CalculiX runs on small and medium meshes, and a quarter of one or less on the solid bracket.
- **Not tested:** a whole search on a large model or on a stored one, any library that runs on Linux, and what
  the gaps of contacts between members add to the cost.

### Expected gain

- **CPU:** one CalculiX run per load case and mesh is 30 % of today's CPU time in the 31 checks. That is the
  floor, before the exports and the search itself. It differs a lot: 9-40 % in most checks, 57-92 % in four that
  need few passes.
- **Elapsed time** (estimated on 2026-12-22 from the 28 checks there were then, not again since): with the costs
  above, the 28 checks together would take 31 % of today's time if every pass cost what it does on the glued
  models (for their size), and 57 % if it cost what it does on the solid bracket. **So whole checks become about
  2-3 times faster**, much less than a single pass, because the confirmation stays.

## Memory

Measured on 2026-12-22, like the cost of a pass.

| Peak of one process | CalculiX | SciPy's `splu` | Cholesky, double | Cholesky, single |
|---|---|---|---|---|
| Printed bracket | 0.6 GB | 1.05 GB ³ | 0.3 GB | 0.3 GB |
| Glued rail | 3.1 GB | 4.5-5.0 GB ⁴ | 2.3 GB | 1.7 GB |
| Glued frame | 5.0 GB | | 3.6 GB | 2.6 GB |
| Glued panel | 4.5 GB | | 3.8 GB | 3.0 GB |
| Solid bracket | 12-15 GB ⁵ | | 10.6 GB | 6.7 GB |

³ Default ordering. ⁴ METIS and minimum degree ordering. ⁵ From the logs of two mirrored parts.

`splu`, which version 0.1 used, needs more memory than CalculiX and is ruled out. The rules for the search:

1. **One factorization at a time per mesh.** Its load cases take turns. Today each load case solved in
   parallel holds a factorization of its own.
2. **A process of its own,** which ends before CalculiX confirms. The two peaks never add up, and the system
   gets all the memory back.
3. **An exact lease.** The pool (C14) leases what the ordering step reports, plus the matrix. The number of
   unknowns alone predicts it badly: the solid bracket has 1.4 times the panel's, and its factor takes 5
   times the memory (10.0 and 1.9 GB). The logs show today's estimate up to 5 times too low
   ([#45](https://github.com/shevron/cadder/issues/45)).
4. **Single precision where memory is short.** It halves the factor. A few corrections with the full matrix
   (3-7 in these models) bring the solution to a residual of 10⁻¹⁰.
5. **Today's loop when it still doesn't fit.**

The export needs a lease too (6.3 GB for the solid bracket). **The confirmation still needs what a CalculiX run
needs today,** so a part too large for CalculiX stays too large.

## What must be solved

Tried in the spike, on small models only:

- **Self-weight on glued nodes.** CalculiX eliminates tied nodes from the matrix it writes, so a load on one must
  be moved to the nodes it is tied to, and the files don't say how. For self-weight and other accelerations the
  exported mass matrix does it: multiplied by the acceleration of every unknown, it gives the load. This only works
  if the export holds no supports, because the rows of held nodes are missing.
- **Elastic push-only supports.** Their springs stay out of the exported matrix, and are added for the points in
  contact.
- **Play and preload.** Both prescribe a displacement at the contact instead of zero. A screw's seat is free along
  the screw while the preload settles and held after it; one exported matrix serves both.
- **Radial supports.** Their contact direction differs from node to node, and the exported matrix is in global
  axes. cadder turns the rows and columns of those nodes itself.

Still open:

- **Other loads on glued nodes and on a rigid body's seat.** A force on a face whose nodes are partly tied, for
  example. For a rigid body the rule is known. For a bond, cadder already chooses the tied nodes, and
  `contact.project` finds the point of the other face that a node lies on, as it does for gaps; CalculiX's own
  weights must turn out the same. [A conforming mesh](fem-from-brep.md) would remove the bonds' ties. Until then such
  checks keep today's loop.
- **The force on a loaded node in contact.** Both searches must count the load on it the same way (note ¹ in
  Evidence), or the confirmation may reject what the search found.
- **The library.** Accelerate is on macOS only and its C interface needs a wrapper. Linux needs another one.
  CHOLMOD and MUMPS are candidates; their licenses must fit cadder's (LGPL-3.0-or-later, C8), and they need
  packages for Python 3.14. On 2026-12-26 their Python packages on PyPI (`scikit-sparse` 0.5.1, `python-mumps`
  0.0.6) came as source only, so installing them needs a compiler and the library itself. CHOLMOD's basic
  factorization is LGPL-2.1-or-later, but its fast one (the Supernodal module) is GPL-2.0-or-later. MUMPS is
  CeCILL-C, a license like the LGPL.

## Steps

1. **Spike: is it worth it?** The small models show that the search finds the same contact, not that it is
   faster. Replace only the solver inside today's loop and run the whole search, from its usual start, on a
   fixed set chosen beforehand: a heavy solid bracket, the check with the largest mesh, one with elastic supports
   whose contact cycles, and two glued parts. If contacts between members are covered, one with those too: no
   project has one yet, so it has to be made. It answers:
   - Is the contact the same on these as well, with the same criteria and about as many passes?
   - Which library works on Linux and macOS, and how fast is it there?
   - Can the other loads on glued nodes be moved correctly?
   - From how many expected passes does the setup pay off?

   **Go on only if,** on that set and with everything included:
   - every check ends in the same contact state with the same criteria, or a difference is explained by contact
     that cycles;
   - the elapsed time is at most half of today's in total, and no check is more than 10 % slower;
   - the peak memory of a check is not higher than today's.

   Otherwise reject this RFC and record the numbers here.
2. **Single parts** with rigid push-only supports, with the option to search in CalculiX. Tests on the fixture
   project compare the contact, the displacements and the criteria of both searches.
3. **Memory.** The leases, the separate process and single precision.
4. **The rest,** one at a time and each with its test: elastic supports, play, preload, radial supports, rigid
   bodies, bonds and, if they are covered, contacts between members.

## Risks

- **cadder is no longer only a layer around CalculiX.** It has to agree with it on supports, ties, gaps
  and springs. A disagreement shows as extra passes in the confirmation, which the log counts.
- **Contact with more than one answer.** Where the search ends between several states, or more than one passes
  the test, it may choose another one than today, and results near a limit may move. The confirmation doesn't
  notice this. Step 1 must look for it.
- **A new dependency,** perhaps a different one per system, with small differences in the results.
- **CalculiX's file format.** The matrix is a text file (81 MB for the printed bracket, 1.6 GB for the solid
  one, and the mass matrix is written beside it), and a new version may change it.

## Alternatives

| Alternative | Why not |
|---|---|
| Ship a CalculiX with a faster solver (PaStiX, PARDISO) | Not cadder's to build and maintain. Who has one can use it, with the search in CalculiX |
| Keep one factorization, add the contact with conjugate gradients (version 0.1) | More to build, and hardly faster: at the 25 iterations of its spike, a pass on the solid bracket takes over 30 s, factoring again 25 s |
| CalculiX's iterative solver (`SOLVER=ITERATIVE CHOLESKY`) | 1.3 GB instead of 3.1 GB on the glued rail, but 114 s instead of 14 s, and stresses differ by up to about 0.1 %. Perhaps a last resort when memory is short |
| Several `*STEP`s in one run | The same step twice factored twice |
| `*SUBSTRUCTURE GENERATE`, `*GREEN` | They solve once for every possible contact direction: 70 s on the printed bracket |
| CalculiX's own contact (`*CONTACT PAIR`) | It iterates inside one run, but the matrix changes with the contact there too. On two stacked beams it took 21 iterations and about 14 s, where cadder's search took 12 solves and about 11 s, and it did not converge where one beam lifts off ([archived RFC](archive/fem-sliding-contact.md#alternatives)) |
| A better start from the coarse mesh ([#8](https://github.com/shevron/cadder/issues/8)) | Saves perhaps one pass per case on the fine mesh. Works with this proposal, and matters less after it |
| Trained reduced-order models (POD, surrogates) | They need many FEM runs per part, and are weakest at local peak stress |
| Solving everything in cadder | It would replace the solver that verdicts rest on, for the last run per load case |

## Open questions

1. Which library on Linux, and the same one on macOS or Accelerate there? The licenses and packages
   [above](#what-must-be-solved) narrow the choice.
2. What is the option called, and does it also need an environment variable, as `CADDER_CCX` has? A `ccx` of
   one's own belongs to a machine, not to one command.
3. Do recorded verdicts become stale? The hashes don't cover the solver
   ([`design/fem.md`](../design/fem.md), Verdicts), so they would not. Is that right for this change?
4. Should small meshes with few expected passes keep today's loop? The spike gives the numbers.
5. Are contacts between members part of this proposal? **Recommended: yes, in step 4.** They need no new idea, and
   in the small models they took up to 22 passes. The alternative is to leave them on today's loop until a real
   check shows that they are slow.
6. Should today's loop first count the load on a node in contact? **Recommended: yes, as a change of its own before
   step 1.** It would judge contact by the real force, and both searches would then use the same rule. The
   alternative is to copy today's rule into the new search.
