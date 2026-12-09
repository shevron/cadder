# RFC: fewer tokens per FEM design iteration

Status: **accepted, partially implemented** (2026-12-09; §3 implemented 2026-12-09).

| § | Change | Status |
|---|---|---|
| 5 | Keep solver work out of design sessions | implemented (instructions, PR #21) |
| 6 | Don't poll long jobs | implemented (instructions, PR #21) |
| 7 | Design for the FEM check, don't iterate on it | implemented (instructions, PR #21) |
| 3 | `cadder fem-summary` and a short run output | implemented ([#23](https://github.com/shevron/cadder/issues/23)) |
| 2 | `cadder fem --quick` | accepted, [#24](https://github.com/shevron/cadder/issues/24) |
| 1 | Memory pool, `cadder fem --stale`, multi-part analyst | accepted, [#25](https://github.com/shevron/cadder/issues/25) |
| 4 | Converge in the same run (automatic third mesh) | deferred, no work planned |

Origin: an analysis of the Claude Code session logs of cadder, plotzker and attic-door for
2026-12-02 to 12-09 (about 171 M input-equivalent token units: cache reads ×0.1, cache writes
×1.25, output ×5; relative, not dollars).

## What the logs showed

- About 70 % of the cost is **cache reads**: sessions of 150-1,100 turns re-read a 200-350 k token
  context on every call. Output is about 14 %, cache writes about 15 %.
- FEM runs are about 5 % of turns, and the `cadder:fem-analyst` sub-agents are cheap (111
  dispatches, 0.2-0.3 M each, about 12 M in all). The cost is the **main agent's long
  conversation around the check**: reading reports with grep/sed, polling background jobs,
  re-dispatching analysts for small changes, and fixing cadder's solver from inside a project
  session.
- Parts were dispatched repeatedly (`x_motor_mount` 16 times, `door_climb` 10, `door_cable` 7),
  many times after a small spec change or a solver change that only made the verdict stale.
- Two long project sessions (motor mounts, attic-door door) interleaved **design changes** and
  **solver features** (rigid seats, push-only supports, preload, wood strength) in one context,
  and had to coordinate uncommitted cadder edits with another session.

## Principles

- Fewer, better-chosen rounds matter more than faster ones: every turn re-reads the whole session.
- **Expose weak modeling; don't work around it.** Where the model or the mesh is not good enough
  (a mesh that doesn't converge, a flagged peak, a crude support), the tool says so (INCONCLUSIVE,
  a flag) and the modeling or mesher is improved. No mechanism may hide it (§4).
- The author never judges their own design (C6): the analyst stays independent, and loads, limits
  and safety factors are never changed to pass.

---

## 1. Batch verification, on a memory pool

**Problem.** After a change that touches several parts, the main agent starts one analyst per part
(4-8), each with its own prompt, report and read-back; mount sessions did this 3-4 times in a row.
Running parts in parallel needs a hand-made `xargs -P` and a hand-divided `CADDER_FEM_MEMORY_GB`.

**Design.** Three parts, in this order (each is useful alone). Tracked in
[#25](https://github.com/shevron/cadder/issues/25).

**A. A machine-wide memory pool** (`src/cadder/fem/pool.py`). Parts differ a lot (one run takes
about 5 GB at 1.1 M unknowns, 30 GB at 3.7 M), so neither "budget / N" nor a fixed process count
fits, and today's budget is per process (three processes each assume 60 % of the machine). Instead,
memory is a shared resource and a job asks for what it needs:

```python
with pool.acquire(min_gb=need, want_gb=need * cases, label="x_motor_mount fine mesh") as lease:
    at_once = int(lease.gb // need)  # solves it may run together
```

- **Grant:** all that is wanted if free; else what is free if at least `min_gb` (in whole
  multiples of one run); else wait. More than the whole budget fails at once with
  `SolverMemoryError`, as now. `solve.parallel_solves` becomes "how much did the pool grant".
- **Queue:** first come, first served, with **backfill**: a later, smaller job that fits in the free
  memory and doesn't delay the head goes first, so a 30 GB job isn't starved by 5 GB ones. A waiting
  job logs who holds the memory and how many are ahead.
- **Lease:** a reservation sized by the job's own estimate, held for one mesh's solves and
  **released after them**; a check requeues for its next mesh (it may wait behind other jobs; the
  log says so). A job holds nothing while it meshes, writes or waits, so jobs cannot deadlock.
- **State, no daemon:** `~/.cache/cadder/pool/` (`CADDER_POOL_DIR`) with an `fcntl.flock` lock, a
  lease file per holder (pid, GB, label, heartbeat) and a ticket per waiter. A dead pid or a stale
  heartbeat (over a minute) is reclaimed; Ctrl-C, SIGTERM and SIGHUP release the lease or remove
  the ticket.
- **Time limits:** only a running CalculiX has a CPU limit and hung-run detector; queue time counts
  toward neither.
- **Budget:** the same number as today (60 % of RAM, or `CADDER_FEM_MEMORY_GB`), but now the
  machine-wide total, not each process's share (a decision entry and `docs/fem.md` say so). The
  pool does **not** watch the machine's real free memory (first version; the 60 % leaves room).
- **Calibration:** a release logs the peak RSS next to the estimate, so `SOLVE_MEMORY` can be refit.
- **Optional second step:** threads in the lease (`min(wanted, free cores)`, at least one), since
  `cores // at_once` per process oversubscribes the CPU with several processes. It changes speed,
  never whether a job runs.

**B. `cadder fem --stale` and `--changed-since REV`:** check every part and bonded check whose
verdict is stale or missing (or changed since REV): one process per part, all started at once, gated
by the pool, each recording its verdict under the existing lock on `verdicts.toml`. Replaces the
`xargs` incantation.

**C. One analyst per design iteration, not per part.** The analyst accepts several names (about 6
at most, to keep its context small) and returns one report with a short section per part (about 150
words). It runs `cadder fem --stale` once, reads `fem-summary` (§3), and opens pictures only for
failing, marginal or inconclusive parts. C6 holds: it is independent of the author and never edits.
The "one sub-agent per part" text in the skill, `CONTRIBUTING.md` §3 and the agent description
changes accordingly.

**Tests.** Pool (temporary dir, a 10 GB budget, no CalculiX): two 6 GB leases serialize; FIFO with
backfill (an 8 GB head waits, a 1 GB request that fits is granted); partial grant (want 12, min 4,
7 free gives 4); dead-pid and stale-heartbeat leases are reclaimed, a live one is not; `min_gb`
above the budget raises without queueing; two real processes never hold more than the budget
together; an interrupted waiter leaves no ticket. `--stale`: a fixture project with three parts,
one stale, runs exactly that one and records all verdicts without lock errors.

**Saving.** One analyst instead of N (about 0.25 M each plus N read-backs), and fewer rounds when
only one of several parts changed.

---

## 2. `cadder fem --quick`

**Problem.** Agents iterate with coarse diagnostic runs by hand (`--size 3 --refine never
--no-record`, a scratch folder), but it is not a defined mode, so it is rediscovered each session.
Official runs (with `--viz`, a second mesh, an analyst round) are then used to test an idea,
including specs that don't converge or whose contact loop doesn't settle (seen: 17-20 solves per
mesh). Tracked in [#24](https://github.com/shevron/cadder/issues/24).

**Design.**
- `--quick`: coarse mesh (default size ×1.5 to 2), `--refine never`, no recording, no pictures,
  output under `fem/results/_quick`. Prints the summary of §3. Marked **not a verdict** in the output
  and in `result.json` (`"official": false`); never touches `verdicts.toml`.
- An official `cadder fem NAME` is **refused** when the stored quick run for the part's current
  hashes has a failed sanity check or a solver error; the message names the flag
  `--bypass-quick-run`, which runs it anyway. An official run with no stored quick run, or a passing
  one, is not affected. (A refusal, not a warning, on purpose: it stops an analyst round on a spec
  that cannot work.)
- Design sweeps (§7) run `--quick` per variant.

**Tests.** `--quick` writes only under `_quick` and never changes `verdicts.toml`; the official run
is refused after a failed quick run and allowed with `--bypass-quick-run`; no stored quick run:
unaffected.

**Saving.** A quick run takes seconds instead of 30-60 s and needs no analyst and no image reads
(150-290 k characters each).

---

## 3. Compact, machine-readable results

**Problem.** The main agent spends many turns on `grep` and `sed` over `report.md`, and on viewing
sheets, to find the verdict, the governing criterion and what changed; shell exploration was about
38 % of turn cost. Tracked in [#23](https://github.com/shevron/cadder/issues/23).

**Design.**
- `cadder fem-summary [NAMES|--stale|--all] [--json]`: one line per part: verdict, fresh/stale and
  why, governing criterion (name, value, limit, utilization), number of passing criteria, change
  since the previous run, peak-stress change between meshes, convergence delta, failed sanity
  checks, mesher, `official` flag, path of the sheet picture. A passing part costs about 25 tokens.
- `cadder fem NAME` ends by printing the same summary (about 10 lines) instead of the solver log;
  the log goes to `fem/results/NAME/run.log`; `--verbose` restores it.
- The report starts with the summary and `result.json` has the same keys, so no consumer parses
  markdown. The analyst's step 3 becomes "run `fem-summary`; open `report.md` only for a named
  criterion".

**Tests.** Summary of a canned `result.json` (golden text); passing parts collapse to one line;
`--json` round-trips.

**Implemented** ([#23](https://github.com/shevron/cadder/issues/23)) as designed, with these
details: the summary is the `summary` key of `result.json` (computed from the result's data, so
results written earlier get one on the fly) and the report starts with it; quiet items are left
out of the line (a peak-stress change under 10 %, a convergence delta under 2 %, gmsh, the sheet
path of a passing part; `--json` has everything); `fem-summary` without names covers every
checkable part and bonded check, and `--stale` includes checks with no result. Assembly checks are
not covered yet (`fem-status` shows them). The analyst's step 3, `docs/fem.md` and the
`cadder-project` skill are updated; the skill's text on `--quick` stays planned until §2.

---

## 4. Converge in the same run (deferred)

**Deferred, no work planned** (2026-12-09). The idea: when two meshes miss the compliance check by a
few percent or a peak stress changes by over 25 %, solve a third, finer mesh in the same run, and
report a peak that still doesn't converge as a "singularity" status, so no analyst has to rerun a
finer mesh. It would save about 0.5-1 M per INCONCLUSIVE round.

Not now, because it hides what we want to see: it changes what recorded verdicts mean, a third mesh
can chase mesher noise (fTetWild varies a few percent per run) or cost a lot on large parts, and
"singularity" is a judgment, not a measurement. Where convergence or meshing is not good enough, we
improve the modeling and the mesher instead (see Principles). Revisit only if §1-§3 and §5-§7 leave
the cost of these rounds high.

---

## 5-7. Instructions (implemented)

These need no code and are in the repository since PR #21:

| § | Rule | Where |
|---|---|---|
| 5 | When cadder's model is the problem, not the design: write the problem down, work around it in the design or mark the part blocked, and do the solver change in its own session in the cadder repository (own tests, own commit); don't start a project session with uncommitted cadder edits | `cadder-project` skill ("When the model is the problem, not the design"), `CONTRIBUTING.md` §3, the `cadder init` template's `CLAUDE.md`, cadder's `CLAUDE.md` |
| 6 | Run jobs over a minute in the background and end the turn or do independent work; never loop with `sleep` or write "still running" turns; dispatch several parts together and wait once | skill ("Long jobs: don't poll"), `CONTRIBUTING.md` §3, template |
| 7 | Hand-check the load path first; change what the governing criterion names; compare 3-5 variants of a dimension in one coarse sweep, then one official check; group related edits; after two official rounds with the same governing criterion and no improvement, report the options to the owner; edit with the edit tool; one part per session with a short handoff | skill ("Designing a part that must pass FEM, without trial and error"), `CONTRIBUTING.md` §3, template |

The skill and template text names `--quick` as planned until §2 lands (`fem-summary` is in since
§3; the text currently describes the existing `--size`, `--refine never`, `--no-record`); update it then, and
make §6's "several parts" rule use `cadder fem --stale` once §1 lands. Existing projects keep their
old `CLAUDE.md` until it is edited by hand; the plugin text reaches them with
`claude plugin marketplace update cadder` and a new session.

**Saving.** §7 and §5 are the biggest levers: fewer rounds per decision, and sessions at about
100-150 k context instead of 300 k+ (which about halves their per-turn cost). §6 saves up to 2-8 %
of a session (waiting was 2.4 % of turns overall, 7.7 % in the cadder sessions).

---

## Not yet decided

- Stale verdicts after a solver change: `cadder fem-status` flags untouched parts as stale after a
  solver change, and the agent spends turns finding out why. It could say why, and a change that
  does not alter results could keep the verdict (`verdicts.toml` would store the solver's "model
  version"). No issue yet.

## Rollout and measuring

1. §5-§7: done.
2. §3 ([#23](https://github.com/shevron/cadder/issues/23), done) and §2
   ([#24](https://github.com/shevron/cadder/issues/24)): small and independent; they make §6-§7
   practical.
3. §1 ([#25](https://github.com/shevron/cadder/issues/25)): the pool first (useful alone: it also
   fixes parallel analysts and the studio's runs), then `--stale`, then the multi-part analyst
   (needs §3).

Measure again two weeks after the instructions with the same method (tokens per session, analyst
dispatches per part, turns between a FEM verdict and the next design edit).
