# FEM checks

`cadder fem` decides whether a part withstands its loads. This is how it does so; the guide is
[`docs/guide/fem.md`](../guide/fem.md). Code: `cadder.fem`; the specification is `cadder.part.FemSpec`, with regions
from `cadder.regions`.

## Principles

- **Expose weak modeling; don't work around it.** When a mesh doesn't converge or a sanity check fails,
  the verdict is INCONCLUSIVE and the report says why. Then the model or the mesher is improved. No
  mechanism may hide it.
- **The author doesn't judge the design** (C6). Results are read by an independent analyst, and loads,
  limits and safety factors are never changed to make a part pass.
- **The specification is data on the part:** load cases, joints or supports, limits and rigid bodies, given by
  the part's handles and as regions in space, not as mesh faces. It survives a change of geometry and is part of what a
  verdict is recorded for.

## From part to verdict

```
B-rep → coarse STL → cleaned STL → joints become supports → supports hold it? → tet10 mesh → CalculiX per load case
      → failure index and displacements → second mesh if near a limit → verdict, report, pictures
```

| Step | Module | Notes |
|---|---|---|
| Export | `export`, `cadder.report` | The exact solid, tessellated coarsely in a subprocess. Not the mesh boolean: its needles moved results |
| Clean | `stl` | Welds vertices and removes slivers |
| Joints | `joints` | Finds each joint's face, holes and seats on the cleaned STL, and makes its supports |
| Mobility | `mobility` | Finds a part that can still move before meshing, and says how. CalculiX need not notice a singular system |
| Mesh | `mesh`, `tetwild` | gmsh with several settings, then with needles collapsed, then fTetWild |
| Loads and supports | `applied` | Regions become nodal forces and held nodes, by the area they cover |
| Solve | `solve`, `ccx`, `memory` | Proportional load cases are scaled, not solved again. Push-only supports are found by repeated solves |
| Look at the supports | `pull` | How hard each one pulls on the part, which only glue can do |
| Slip | `slip` | The force across each screw of a screwed joint, against what friction holds |
| Judge | `evaluate` | Transversely isotropic materials (C10): transverse and axial modes, or von Mises |
| Say why | `reasons` | What each verdict rests on. The verdict is computed from it |
| Record | `report`, `summary`, `verdicts` | |

### Meshing

gmsh is preferred because it gives the same mesh each time. fTetWild meshes anything closed, but
differently on each run, so results near a limit may vary; the report says when it was used.

gmsh remeshes a surface on a flat map of it. A closed wall much longer than it is round (a tube, a
rod) has no usable map, so cadder splits it into strips and gives gmsh those as its surfaces. gmsh can
split such walls itself (`ClassifySurfaces` with `forReparametrization`), but version 5.0 no longer does,
and with it 4.15 fails on some brackets that it meshes otherwise. The split is the second attempt, and
only for an STL whose curved walls have facets over 5 times the element size, so that the other parts
keep their meshes and results.

A mesher that reports success may still have lost the part: fTetWild may move the surface by 0.1 % of
the diagonal, which on a 3.3 m tube is more than its 2.6 mm wall, and it returned 1 % of the tube. So
`check_mesh` compares each mesh with the STL's volume and the size field.

### When a solve fails

If CalculiX fails on a mesh, cadder meshes again the next way, because most often the mesh is to blame. Each failure
is in the result (`FemResult.failed_attempts`), with a remark.

**A crash stops the check at once** (C26), on any mesh. It is a fault of CalculiX or of the deck, and another mesh would
only hide it: in one check CalculiX crashed on four fine meshes, and the fifth's result was recorded, after 102 minutes
instead of 17, with no word of it. The price is that a random crash leaves the check without a new verdict until it is run
again. It ends as a check that could not be run, also on the fine mesh: the coarse mesh's results are no verdict there.

The deck that crashed is moved to `crashed_<mesh>_<case>.inp`, which later runs don't clear. Only the latest is kept, as it
can take tens of MB. Like any official check that could not be run, one that crashed leaves a report but no `result.json`:
with one, `--stale` would take the check for done. If load cases solved in parallel fail together, the crash is what is
reported.

`ccx.failure_kind` tells the failures apart:

| Sign | Kind |
|---|---|
| Ended by a signal that only another program sends (SIGKILL, SIGTERM, ...) | Killed. It may have been the system, out of memory; that can't be told |
| Ended by any other signal | Crashed. What it printed last is lost with it |
| A message about the Jacobian, memory, convergence or reading the deck | That kind. CalculiX exits with 201 for nearly all of them, so the code doesn't tell |
| Its CPU limit's signal, or no progress | Out of time |

What happens next depends on the exception's class: a `CalculixError` leads to another mesh, the other `SolveError`s
(`SolverCrashError` among them) don't. A run that was killed from outside is a `CalculixError`: it is no fault of CalculiX.

### Two meshes

A load case with a criterion between 0.6 and 1.6 of its limit is solved again on a mesh 1.6 times
finer, and the two are compared. Cases further from their limits can't change the verdict and are
judged on the first mesh. If the two disagree by more than 5 % in compliance the check is
INCONCLUSIVE.

### Contact

A support may only push (a part resting on a base), have play, be elastic, or be a screw's preload.
Push-only supports make the problem nonlinear, and cadder solves it itself: faces that would pull are
released, faces that press are added, and it repeats until nothing changes. A state that leaves the
part free to move is never solved. The contact found on a coarse mesh starts the search on the finer
one.

A face in contact is judged by the force its base puts on it: the reactions on its nodes along the push, each node's
shared among its faces in contact. **That force includes the load that acts on those nodes themselves**, such as
a force on a face that shares an edge with the base, or their share of a body load. CalculiX leaves such a load out
of the reaction of a node held rigidly. `applied.with_held_loads` puts it back after each solve, for every support and
held rigid body. So the search, the report's support reactions and the balance checks use the same whole reactions,
and the balance is against all of the load. Judged without it, a pressed face seems to pull: it was let go, sank in
and was taken back, for 26 solves instead of 3 on one rough mesh. An elastic support's reactions are its springs'
forces (`ccx.with_spring_reactions`), which are whole already.

Members of a bonded check that press on each other (a `Contact`, module `contact`) join the same search. Each
mid-edge node of the finer mesh's face gets an extra node whose displacement is its gap to the other member's face
(CalculiX's `*EQUATION`):

| The gap is | Which means |
|---|---|
| Held at zero | In contact, or a rigid fastening |
| On a spring | An elastic contact, or a fastening with a stiffness |
| Free | Open |

- **Only mid-edge nodes,** because an even pressure on a quadratic face acts on them alone. So every gap in contact
  carries a force of the same sign, and each is judged alone.
- **Not CalculiX's `*CONTACT PAIR`.** It gave the same result for two beams pressed together, but did not converge
  where one lifts off, it would be a search inside the one for the supports, and it does not notice a member that is
  free to move.
- **Members that contacts join are bodies of their own:** `mobility` looks at the rigid motions of all of them
  together, before meshing and before each solve.
- **Reactions are corrected.** CalculiX leaves an equation's forces out of the reactions of the nodes in it, and counts
  the load on a node into the force of its gap. `ccx.with_gap_forces` puts both right.

### Joints

An author who writes supports has to know which ones stand for a screwed foot, and a wrong set looks as good in the
results as a right one. So a spec says what the joint is (`cadder.joints`), and `fem.joints` makes the supports. The
solver knows nothing of joints.

| Choice | Because |
|---|---|
| Joints name handles | The part's handles already hold the face, each hole's place and direction, and the screw's size |
| Supports are made on the cleaned STL, before meshing | Only there is it known how large the face is and whether a head has room. A wrong joint costs no mesh |
| Where a joint's handles are is part of the spec's hash | A moved handle moves a support, and the handles are in no other recorded data. A spec without joints has the hash it had |
| The friction zone follows the pressure cone under the head (`clamp_zone`) | The fixed 8 mm of `bond_zone` doesn't know the head or the part's thickness |
| The head's seat is held across the screw too | As in the supports that projects write. Free, the plate's hole would move under a clamped head |
| `Glued` is the only joint that may pull | It says aloud what a plain fixed `Support` only implies |

**Slip** is judged after the solve, because friction is a fixed constraint in the model and holds any force:

- **The joint's force and moment are shared as in a bolt group,** not read at each screw. Rigid supports at two screws
  strain the part between them, and those forces cancel out; real friction would give way a little instead.
- **A screw's own turning counts,** at the mean radius of the friction round it. Without it, a single screw would seem to hold any
  moment.
- **Friction holds the smaller of the preload and the base's push.** Screws are held where the preload left them, so a
  load that lifts the face takes from the push. A load that presses it isn't credited: it may not press at the
  screw that needs it.
- **It fails the check.** The force is carried by nothing in the model once friction is used up, so the other results no
  longer hold. Bearing of the shank on the hole would need contact with play.

### Pull at the supports

A support that isn't push-only holds a face as if glued. Under a screwed foot that is wrong, and nothing else in a result
shows it: the balance and the convergence are perfect. So each solve is followed by a look at the reactions
(`pull`): how hard does each such support pull on the part? It needs no other solve.

| Choice | Because |
|---|---|
| Judged per face, like contact | Under an even pressure the nodes of a quadratic face carry forces of opposite sign |
| On the faces that the region covers, with all the nodes held there | The edge of a patch crosses faces, and has the largest forces. Left out, the pull depends on the mesh: for a pin held in a short guide it grew by 60 % when the elements were made 1.7 times finer, against 3 % with them |
| Along the outward normal, from the held axes only | Friction in the plane of a face is not a pull |
| A node that a push-only support holds too counts for the one that can pull | Which support is listed first must not hide a pull |
| Compared with the forces of the load, not with their moments | A force at a long lever is a load that a glued face carries too easily, and is what should show |
| Couples count only without any force, at half the diagonal of the mesh | A couple alone has no net force, and the comparison needs some scale |
| Nothing said of a `Glued` joint's pull | The author has said that the face is glued |
| Reported, without effect on the verdict | It says that a support is unreal, not how much that matters, and the threshold (0.5 of the load, assumed) rests on few parts |

It is not a sanity check, because a failed one makes a check INCONCLUSIVE.

### Bonds

A `Bond` ties the nodes of one member to the faces of the other. cadder decides what is tied to what, and gives
CalculiX the equations (`*EQUATION`):

| Rule | Because |
|---|---|
| Only nodes that lie on the other member's face | A node beyond the face's edge has nothing under it: one inside the bore of a tube is 18 mm from its wall |
| Of the member that has more such nodes | A tube's end on a plate: all of the tube's nodes lie on the plate, few of the plate's on the thin wall |
| Only faces in each other's planes | A wall nearly square to another crosses its plane somewhere |
| No node is moved onto its face | Closing the gaps turned sound elements inside out ("nonpositive jacobian") |
| A node moves as if a stiff arm joined it to its face | See below |
| A node in several bonds is tied by the first | CalculiX can't set a displacement twice |
| A round face's tolerance grows with its facets | The facets of a coarse mesh leave gaps of up to 1 mm between round faces that fit |
| Fewer than half of the nodes close enough: an error | A joint held at a few nodes is softer than the real one, and nothing else in the report shows it |

**The arm across the gap.** A node that is tied across a gap keeps it, and the gap turns with the face. The node moves
with the point under it, less the gap times the slope of the face's displacement there (`contact.tied_nodes`). So a joint
that moves as a rigid body has no stress, and passes on forces and moments exactly.

CalculiX's own `*TIE` leaves the arm out: the node only moves with the point under it. Where a joint turns as a whole, its
nodes are then forced out of place by the turn times the gap. A gap of 0.1 mm at a turn of 0.2° is 0.3 µm: over a steel
element of 3 mm that is some 20 MPa of false stress. In a 20 mm arm welded round a tube of 48.3 × 4 mm, 490 N·m from
the arm to a lever on the same tube:

| Tie | Facets round the tube | Torque lost | Largest judged stress in the arm |
|---|---|---|---|
| `*TIE` | 49 | 2.1 % | 98 MPa |
| `*TIE` | 96 | 2.3 % | 115 MPa |
| With the arm | 49 | 0.0 % | 39 MPa |
| With the arm | 96 | 0.0 % | 39 MPa |

So more facets are no cure, and the FEM export keeps its coarse ones. The arm costs up to about a quarter more solver
time where round faces are tied, as a node then depends on all three displacements of its face's nodes. Gaps under
0.001 mm (flat faces) get none.

**Stress on a bonded face is judged like any other** (C24). It is real: in a pin and a plate tied together it follows that
of the same shape meshed as one body: peaks within about a third, or up to twice as high where one member's mesh is far
too coarse for the round face. One thing made it meaningless: on a round face the mesher may leave an element with two of
its faces in the surface. Tied, it is stretched across next to no thickness (578 MPa where one body has 48 at most), and
the stress round it is wrong too, at times too low. So cadder takes such elements off the bonded faces before solving,
and the report says how many.

Not done, because they hide real stress: leaving out the nodes on a bonded face, or smoothing the stress there. A linear
fit over the elements round each node read up to 40 % too low at the peaks, and was further from one body overall.

A member that ends on another makes a sharp corner whose stress has no limit, so strength is not judged in a strip
beside a bond. Its width is 1.5 element sizes, or a fixed distance that the bond gives (`Bond.judged_from_mm`, C23):

| Choice | Because |
|---|---|
| A distance, not a number of elements | The strip would shrink with the mesh, and the judged stress grow with it |
| Per bond, off by default | It relaxes the criterion. Ductile metal evens out such a peak under static load; glue, wood and prints don't |
| Measured from the edge of the faces that the members share | The bonded faces of a mesh reach up to an element past that edge where it crosses them |
| The mesh beside the bond follows from the distance, and is measured | With elements as large as the distance, the stress read there is too low |
| The plain stress there, not extrapolated to the weld | Extrapolation is made for fatigue, and needs a path along the surface that a weld ending on an edge doesn't give |

**The mesh beside a bond can be finer without changing the strip** (`Bond.mesh_size_mm`, C25). Elements are made fine near
loads and supports only, so beside a bond far from them they can be larger than the wall. One size for the whole member
costs too much memory. The strip is still measured in the size that the elements would have without the setting: if it
followed the finer elements, it would shrink toward the sharp corner, and refining would raise the stress by itself.

The report warns where the elements on a bond's edge are larger than the wall there. One element through the wall is the
least that can follow bending in it; it is a floor, not a sign of a good mesh. It is a warning and not a sanity check
because most such bonds carry little, and an INCONCLUSIVE there would ask for memory that changes no verdict.

## Verdicts

PASS up to 85 % of a limit, MARGINAL up to 100 %, FAIL beyond, INCONCLUSIVE when a sanity check fails
(balance of forces and moments, agreement of the meshes, volume, the mesh beside a weld).

**A verdict is computed from its reasons** (`reasons.status_of`), so the two can't disagree. Code that judges
something makes a reason instead of setting a status: with the numbers, the place, and a sentence on why. What would
settle it and the section of the guide are in one table (`reasons.KINDS`), which a test holds against the guide. A remark is
a reason without a status, such as a support that pulls. A result stored without reasons gets them from its text
(`reasons.rebuilt`), and says so where the text doesn't tell.

`fem/verdicts.toml` is committed. Each entry has the verdict and two hashes: the cleaned STL, and
everything else the check depends on. If either differs from the part as it is now, the verdict is
**stale**. Results themselves (`fem/results/`) are git-ignored.

The second hash is of the values, not of how they are written (`verdicts.data_hash`): every number counts as a
float rounded to 1e-9, and `-0.0` as `0.0`. So a member of a bonded check that is placed another way, at the
same place, keeps its verdict. Verdicts recorded before this have the hash of the text, which is accepted too
(`verdicts.is_current`) while the spec's text is unchanged; the next official run records the new one.

| Run | Result goes to | Records a verdict |
|---|---|---|
| `cadder fem NAME` | `fem/results/NAME/` | Yes |
| `--quick`: one coarse mesh | `fem/results/_quick/NAME/` | No |
| `--no-record --out DIR`: a diagnosis | `DIR/NAME/` | No |

An official run is refused while the quick run of the same spec and geometry failed a sanity check or
the solver (`quick`): it would fail the same way, at a higher price.

**Known gap:** the hashes don't include the solver's own version. A change to cadder's FEM model
doesn't mark verdicts stale, and a change to what is hashed marks them all stale without saying why.

## A limit of CalculiX's deck reader

CalculiX splits a deck into blocks of cards that it reads in the same turn (`*NODE`, `*ELEMENT`, `*NSET`, … and
"everything else"), and links the blocks of each kind. Version 2.24 doesn't initialize the link of a new block. The
first 100,000 blocks are in zeroed memory, where that does no harm. With more, it may follow a stray link: the same
valid deck is then mostly read well, and now and then crashes it or is refused (`element 0 is already defined`).

So **the number of blocks must not grow with the mesh**. Cards of one kind in a row are one block; cards that
alternate are a block each. `ccx.write_input` therefore writes the `*ELEMENT` cards of all springs before their
`*SPRING` cards. CalculiX reads all elements first anyway, so the order changes no result.

## Several checks at once

CalculiX's direct solver needs memory that grows faster than the mesh, and a run that doesn't fit swaps
for hours. So memory is **one pool for the whole machine** (C14, `pool`): a check leases what its solves
are estimated to need, waits its turn, and returns it after each mesh. There is no daemon, only lease
files under a lock; the lease of a dead process is reclaimed. The pool trusts the estimate and doesn't
watch the machine's free memory.

The estimate (`memory`) follows how the solver works. SPOOLES cuts the mesh in two again and again, and its
factor holds a dense block for each cut. cadder makes such cuts itself, across the axis and at the place with the
fewest nodes, and adds up the blocks. A bond or a contact makes the cuts larger: CalculiX replaces a tied node by the
nodes of the other member that it follows. The result is scaled by 1.15, as SPOOLES's cuts are not as good, and gets
a margin of 10 % and 0.2 GB. It takes seconds on a large mesh, whose solve takes minutes.

A rule on the number of nodes alone won't do: the bonded frame and the solid bracket below take the same memory,
and the frame has twice the nodes. Measured by solving stored meshes again, one at a time (peak memory footprint,
macOS arm64, 2026-12); *by nodes* is the rule used before:

| Mesh | Nodes | Measured (GB) | By nodes (GB) | Estimate (GB) |
|---|---|---|---|---|
| Bonded frame of tubes | 820,000 | 12.5 | 16.4 | 13.5 |
| Bonded plate on a tube, fine at the welds | 817,000 | 23.2 | 16.4 | 31.3 |
| Bonded panel of slats | 947,000 | 15.7 | 20.2 | 17.2 |
| Bonded post, plate and brackets | 497,000 | 13.3 | 8.0 | 17.3 |
| Bonded cable anchorage | 572,000 | 13.8 | 9.8 | 15.4 |
| Solid bracket | 392,000 | 12.7 | 5.7 | 15.5 |
| Bonded rail | 464,000 | 12.3 | 7.3 | 14.9 |
| Bonded box | 318,000 | 7.8 | 4.2 | 9.0 |
| Bonded post, second one | 235,000 | 4.8 | 2.8 | 5.3 |
| Bonded headrest | 208,000 | 3.8 | 2.3 | 4.1 |
| Long bar | 274,000 | 3.6 | 3.4 | 4.1 |
| Tread | 100,000 | 2.6 | 0.8 | 2.8 |
| Bonded arm | 150,000 | 2.3 | 1.4 | 2.6 |

With the pool, scheduling is simple: `--stale` and `--changed-since` (`batch`) start every check at once
as an ordinary `cadder fem NAME`, and the pool holds back what doesn't fit. One failure doesn't stop the
others.

Each solver run has a limit in **CPU seconds**, so a busy machine doesn't end it early, and a run that
uses no CPU for ten minutes is stopped as hung.

## Summaries

The solver's log goes to a file. What is printed is a short summary, which is also in `result.json` and
heads the report. `cadder fem-summary` prints one line per check without running anything. Most readers
are agents, for whom each line read is a cost; they open the full report only for what the summary
names.

## Beyond one part

- **`AssemblyCheck`** adds the recorded displacements of several parts and the play between them. It
  solves nothing.
- **`BondedCheck`** (C12) solves joined parts in one model. Each member has its own mesh and material.
  Glued faces are [tied](#bonds) by equations, because an STL doesn't tell which faces two parts
  share; members that slide and lift are joined by [contacts](#contact).

## Tools

gmsh, VTK and fTetWild are Python packages (the `fem` extra). `cadder fem-setup` installs CalculiX from
conda-forge, without conda (C5). FreeCAD's copies are the last resort.

## Open proposals

Accepted, but not built yet: [meshing the exact geometry](../rfc/fem-from-brep.md), which would remove the STL
steps and the ties, and [load cases that accept permanent bending](../rfc/fem-permanent-bending.md). A draft
proposes [searching for contact in cadder](../rfc/fem-contact-factorization.md), which would make checks with
push-only supports faster; another, [solving on another machine](../rfc/compute-offloading.md), such as a
cloud one. [A third mesh](../rfc/fem-third-mesh.md) is deferred.
