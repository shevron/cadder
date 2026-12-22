# RFC: solve a third mesh in the same run

| | |
|---|---|
| **State** | **DEFERRED** |
| **Version** | 0.1 |
| **Created** | 2026-12-22 |
| **Updated** | 2026-12-22 |
| **Split** | §4 of [`token-efficiency.md`](archive/token-efficiency.md), deferred there on 2026-12-09 |
| **Reason** | It hides weak modeling instead of showing it |

## Idea

When two meshes miss the compliance check by a few percent, or a peak stress changes by more than
25 % between them, `cadder fem` would solve a third, finer mesh in the same run. A peak that still
doesn't converge would be reported with a "singularity" status, so that no analyst has to rerun the
part on a finer mesh. By the estimate of 2026-12-09 this saves 0.5–1 M token units for each
INCONCLUSIVE round.

## Why not now

- It changes what recorded verdicts mean.
- A third mesh can chase the mesher's noise (fTetWild varies by a few percent from run to run), or
  cost a lot on a large part.
- "Singularity" is a judgment, not a measurement.

Where convergence or meshing is not good enough, the modeling and the mesher are improved instead
([`design/fem.md`](../design/fem.md), Principles).

## What would bring it back

INCONCLUSIVE rounds that stay a large part of a design session's cost now that `--quick`,
`--stale` and `fem-summary` exist, and after [`fem-from-brep.md`](fem-from-brep.md).
