# RFC (draft): fewer tokens per FEM design iteration

Status: **draft for discussion**, nothing here is implemented. Origin: an analysis of the Claude
Code session logs of cadder, plotzker and attic-door for 2026-12-02 to 12-09 (about 171 M
input-equivalent token units; cache reads ×0.1, cache writes ×1.25, output ×5).

## What the logs showed

- About 70 % of the cost is **cache reads**: sessions of 150-1,100 turns re-read a 200-350 k token
  context on every call. Output is about 14 %, cache writes about 15 %.
- FEM runs themselves are about 5 % of turns. The `cadder:fem-analyst` sub-agents are cheap
  (111 dispatches, 0.2-0.3 M each, about 12 M in all). The cost is the **main agent's long
  conversation around the check**: reading reports with grep/sed, polling background jobs,
  re-dispatching analysts for small changes, and fixing cadder's solver from inside a project
  session.
- Parts were dispatched repeatedly: `x_motor_mount` 16 times, `door_climb` 10, `door_cable` 7,
  `pulley_bracket_*` 5 each, many after a small spec change or a solver change that only made the
  verdict stale.
- Two long project sessions (motor mounts, attic-door door) each interleaved **design changes**
  and **solver features** (rigid seats, push-only supports, preload, wood strength) in one
  context, and had to coordinate uncommitted cadder edits with another session.

Each proposal below names its evidence, the change, where it goes, a test, and the expected
saving. 1-4 are cadder code; 5-7 are instructions (§5-§7 give draft text).

---

## 1. Batch verification: one analyst per change, not per part

**Evidence.** The skill, CONTRIBUTING §3 and the sub-agent description all say "one sub-agent per
part". After a change that touches several parts (a shared helper, a solver change, a material)
the main agent starts 4-8 analysts, each with its own prompt, setup, report and a verdict the main
agent must read back. Mount sessions did this 3-4 times in a row.

**Proposal.**
1. `cadder fem --stale` (and `cadder fem --changed-since REV`): check every part and bonded check
   whose recorded verdict is stale or missing, one process per part, all started at once. What
   limits them is not a count but the **machine-wide memory pool** of §1a: each process asks the
   pool for the memory its solves need and waits in a queue when it isn't there. Replaces the
   user's `printf | xargs -P` incantation, and its manual `CADDER_FEM_MEMORY_GB` / N arithmetic.
2. `cadder fem-summary [NAMES|--stale]`: one table, one line per part (verdict, governing
   criterion, utilization, change since previous, convergence delta, fresh/stale), from the
   existing `result.json` files. See §3.
3. The analyst accepts **several names** and returns one report with a section per part (shorter
   per part, about 150 words), still never editing anything. It runs `cadder fem --stale`
   once, reads `fem-summary`, and opens pictures only for parts that fail, are marginal or
   inconclusive. Passing parts get one line.
4. Guidance: one analyst per **design iteration**, not per part. Parallelism moves from the agent
   layer into the CLI.

**Where.** `src/cadder/cli.py` (`_fem_command`: `--stale`, `--changed-since`),
`src/cadder/fem/status.py` or the module behind `fem-status`; `claude/agents/fem-analyst.md`;
`claude/skills/cadder-project/SKILL.md` ("FEM"); `CONTRIBUTING.md` §3; `docs/fem.md`; and the
pool of §1a (`src/cadder/fem/pool.py`, `solve.py`, `ccx.py`).

**Tests.** A fixture project with three parts, one stale: `--stale` runs exactly that one and
records all verdicts without lock errors; the pool's tests are in §1a.

**Saving.** One analyst instead of N (about 0.25 M each plus the main agent's N reads), and about
a third fewer rounds when only one part of several actually changed.

**Decided:** C6 (independent judge) holds with one analyst for several parts: the analyst is still
independent of the author. At most about 6 parts per analyst, so its context stays small.

### 1a. A memory pool instead of a process count or a split budget

**Why not "budget / N".** Parts differ a lot: one run takes about 5 GB at 1.1 M unknowns and 30 GB
at 3.7 M (`SOLVE_MEMORY`), so an equal share starves the large part and wastes memory beside the
small ones. A fixed `-P N` has the same problem, and today's budget (`memory_budget_gb`,
`parallel_solves`) is per **process**: three processes each assume they have 60 % of the machine.

**Proposal.** One pool per machine, shared by every `cadder fem` process (from `--stale`, from
several analysts, from the studio's "Run the check"). Memory is the resource; a job asks for what
it needs and the pool grants it or makes the job wait.

- **API** (`cadder/fem/pool.py`):
  ```python
  with pool.acquire(min_gb=need, want_gb=need * cases, label="x_motor_mount fine mesh") as lease:
      at_once = int(lease.gb // need)  # solves it may run together
  ```
  `min_gb` is one run (`solve_memory_gb(unknowns)`), `want_gb` is as many load cases as would
  run together. The job gets between the two: all it wants if free, else whatever is free if that
  is at least `min_gb`, else it waits. `parallel_solves` becomes "how much did the pool grant".
- **Reservation, not measurement.** The lease is a claim sized by the job's own estimate, held for
  the solves of one mesh and released after them (a job holds nothing while it meshes, writes
  reports or waits, so jobs cannot deadlock). A job wanting more than the whole pool fails at
  once with `SolverMemoryError`, as now.
- **State.** A small directory (`~/.cache/cadder/pool/`, next to the tools; `CADDER_POOL_DIR`)
  with a lock file (`fcntl.flock`) and one lease file per holder (pid, GB, label, start time, heartbeat
  touched every few seconds), and a ticket file per waiter. A lease whose pid is gone or whose
  heartbeat is older than a minute is reclaimed, so a killed job (SIGKILL, closed terminal)
  never blocks the queue. No daemon.
- **Queue.** First come, first served: a waiter is granted only when no earlier ticket is
  waiting, so a 30 GB job is not starved by a stream of 5 GB ones. A later, smaller job may jump
  ahead only if it fits in what is free and doesn't delay the head (simple backfill; the head's
  need is known). Waiting logs one line when it starts and when the picture changes: "waiting
  for 22 GB: 18 of 36 GB held by y_idler_mount_left (5 GB), door_cable (13 GB); 1 ahead".
- **Budget.** Same number as today (60 % of RAM, or `CADDER_FEM_MEMORY_GB`), but it now means
  the machine-wide total, not each process's share. This also fixes the documented caveat
  that N processes need `CADDER_FEM_MEMORY_GB` divided by N by hand.
- **Time limits.** Only a *running* CalculiX has a CPU limit and a hung-detector (`docs/fem.md`,
  Time limits). Time spent in the queue counts for neither. `--ccx-timeout` is unchanged.
- **Interrupts.** Ctrl-C, SIGTERM and SIGHUP release the lease (the existing cleanup that stops
  CalculiX runs does it); a waiting job's ticket is removed.
- **Cores (optional, second step).** Threads per run are now `cores // at_once` per process, so
  several processes oversubscribe the CPU. The same lease can carry `threads`, and the pool grants
  `min(wanted, free cores)` with at least one. Memory remains the primary resource; the thread
  grant only changes a job's speed, never whether it runs.
- **Calibration.** At release the job logs the peak RSS it actually reached next to its estimate
  (the hung-detector already reads the process each interval), so `SOLVE_MEMORY` can be refit and a
  consistently wrong estimate shows up in the log, not as a swap storm.

**Tests** (a temporary pool dir, a budget of 10 GB, no CalculiX):
- two leases of 6 GB: the second waits until the first is released, then is granted;
- FIFO: with a 8 GB head waiting, a later 6 GB request waits too (it doesn't fit beside the
  holder), but a 1 GB one that fits and doesn't delay the head is granted at once;
- partial grant: want 12, min 4, 7 free: gets 4 (whole multiples of `min_gb` only), not 7;
- a lease of a dead pid and one with an old heartbeat are reclaimed; a live one is not;
- `min_gb` above the budget raises `SolverMemoryError` without queueing;
- two real processes (subprocess) sharing the pool never hold more than the budget together;
- an interrupted waiter leaves no ticket behind.

**Where.** New `src/cadder/fem/pool.py`; `solve.py` (`parallel_solves`, the `at_once` log line,
`memory_budget_gb`); `ccx.py` (`SolverMemoryError` text); `runner.py` (acquire around each mesh's
solves); `docs/fem.md` "Memory" and "Several parts"; a decision entry (C-number) because the
budget changes meaning.

**Decided:** a check releases its lease after each mesh's solves and requeues for the next (no
deadlock; the fine mesh may wait behind other jobs, and the log says so).

**Decided:** backfill stays (a later, smaller job that fits in the free memory and doesn't delay the
head of the queue goes first).

**Decided:** the pool does not watch the machine's actual free memory in its first version (the
60 % share leaves room for other applications); it can be added later.

No open questions remain on §1a.

---

## 2. Cheap checks first, enforced

**Evidence.** Agents already do this by hand (`--size 3 --refine never --no-record`, a temporary
`fem3` scratch folder), but it is not a defined mode, so it is rediscovered each session, and
official runs (with `--viz`, a second mesh, 4 analysts) are used as the test of an idea.

**Proposal.**
1. `cadder fem NAME --quick`: coarse mesh (default size ×1.5 to 2), `--refine never`,
   `--no-record`, no pictures, output to a scratch dir (`fem/results/_quick`). Prints the compact
   summary of §3. Marked **not a verdict** in the output and in the JSON (`"official": false`).
2. `cadder fem NAME --compare A=B ...` not needed; instead §7's sweep runs `--quick` per variant.
3. `cadder fem NAME --viz` (official) refuses, with a one-line hint, when the part's stored
   `--quick` run for the **current hashes** shows a failed sanity check or a solver error
   (override: `--bypass-quick-run`; an official run with no stored quick run, or a passing one,
   is not affected). This prevents spending an analyst round on a spec that does not even
   converge or whose contact loop does not settle (seen: 17-20 solves per mesh).
4. Instruction: iterate with `--quick` until the idea works, then one official run.

**Where.** `cli.py`, `cadder/fem/runner.py` (`RunOptions`), `docs/fem.md` "Running a check",
the `fem-analyst` facts section.

**Tests.** `--quick` writes only under `_quick`, never touches `verdicts.toml`; the official run
is refused after a quick run with a failed sanity check and allowed with `--bypass-quick-run`.

**Saving.** Quick runs take seconds instead of 30-60 s and need no analyst, no image reads
(image reads are 150-290 k characters each).

**Decided:** the refusal in (3) is a refusal, not a warning; only `--bypass-quick-run` runs the
official check anyway (the refusal message names the flag).

---

## 3. Machine-readable, compact results

**Evidence.** The main agent spends many turns on `grep -A12 "^Details" report.md`,
`grep -i "convergence\|singular"`, `sed -n 1,60p report.md`, and viewing sheets. Shell
exploration of results and sources is about 38 % of turn cost.

**Proposal.**
1. `cadder fem-summary [NAMES|--stale|--all] [--json]`: per part: verdict, fresh/stale and why,
   governing criterion (name, value, limit, utilization), count of passing criteria, change since
   previous run (criterion and delta), peak-stress change between meshes, convergence delta,
   failed sanity checks, mesher, `official` flag, path of the sheet picture. One line per part by
   default, at most about 25 tokens per passing part.
2. `cadder fem NAME` ends by printing this same summary (about 10 lines), not the solver log.
   The log goes to `fem/results/NAME/run.log`; `--verbose` restores it.
3. The report's first lines are the summary, and `result.json` has the same keys, so no consumer
   has to parse markdown.

**Where.** `cadder/fem/report.py`, `cli.py`, `docs/fem.md` "Reading a result", analyst prompt
(step 3: "run `cadder fem-summary`; open `report.md` only for a named criterion").

**Tests.** Summary of a canned `result.json` (golden text); passing parts collapse to one line;
`--json` round-trips.

**Saving.** Removes most grep/sed turns after a run and makes the analyst's step 3 one call.

---

## 4. Converge in the same run (deferred)

**Status: deferred, not planned.** Decided 2026-12-09: implement §1-§3 and §5-§7 first and measure.
The principle behind it: where convergence or meshing is not good enough, expose it (an
INCONCLUSIVE verdict, a flagged peak) and improve the modeling or the mesher, rather than add a
mechanism that works around it (a third mesh, a "singularity" status). Revisit only if the other
changes leave the token cost of these rounds high. The proposal is kept below for reference.

**Evidence.** Several official rounds ended INCONCLUSIVE only because two meshes differed by
about 6 % (limit 5 %), or a peak stress changed more than 25 % between meshes, which then needed
the analyst's diagnostic rerun (`--refine always --size ...`) and another round.

**Proposal.**
1. When the compliance check fails by a small margin (say below 15 %) or the peak stress change
   is flagged, `cadder fem` solves **one automatic third mesh** (size ×2/3 of the finer) in the
   same run, within the memory/time budget, and judges on the two finest. The report states it:
   "converged on 3 meshes: 6.2 % → 1.8 %".
2. Strength near a patch edge or a sharp inside corner that does **not** converge between meshes
   is reported as a **singularity** (own status, not INCONCLUSIVE), with the utilization
   at 1.5 element sizes from the corner and the stress-vs-mesh-size trend. A reviewer can then
   decide "needs a fillet" without another run.
3. The analyst no longer runs diagnostic reruns for convergence; only when the report says the
   third mesh did not fit.

**Where.** `cadder/fem/runner.py` (refinement loop), `report.py`, `docs/fem.md`, analyst step 5.

**Tests.** A canned plate with a sharp inside corner: report marks a singularity; a plate whose
second mesh differs by 6 % gets a third mesh and converges.

**Saving.** Removes the "INCONCLUSIVE, rerun finer" round (an analyst dispatch plus the main
agent's follow-up), about 0.5-1 M per occurrence.

**Open question.** Cost of the third mesh on large parts (memory about 30 GB at 3.7 M unknowns):
it asks the pool (§1a) like any other solve, and is skipped, with a line in the report, when its
need is over the whole budget.

---

## 5. Keep solver work out of design sessions (instruction)

**Evidence.** The motor-mount and attic-door door sessions each added 3-4 solver features while
designing, at 200-360 k context, with commits mixed with other sessions' uncommitted cadder
files.

**Draft text.** For `claude/skills/cadder-project/SKILL.md` ("Where code goes") and the
`cadder init` template `CLAUDE.md.tmpl`:

```markdown
## When the model is the problem, not the design

If a FEM result is wrong or too crude because of how cadder models something (a support, a
contact, a material, a mesh), do not build the fix in this session:

1. Write down what the model gets wrong, in a few lines: the part, the result, the physical
   behavior that is missing, and the check that would show it is fixed.
2. Fix the **design** with what cadder can do now, or record the part as "blocked on model
   limit" in STATUS.md. Do not tune loads, limits or factors to pass (C6).
3. Start a separate session **in the cadder repository** for the solver change (own tests,
   own commit). Come back to the project with that commit.

Keep one thing per session: a design session ends when its parts are checked; a solver
session ends when its tests pass and it is committed. Do not leave uncommitted cadder edits
when a project session starts.
```

For cadder's own `CLAUDE.md` ("Working on cadder"): *"A solver or modeling change comes from a
written problem statement and a failing or missing test, not from a design session's context. If a
project session hands you one, work from that statement, in a fresh session."*

**Saving.** Each session stays at about 100-150 k context instead of 300 k+, which halves its
per-turn cost, and removes the cross-session commit coordination turns.

---

## 6. Do not wait by polling (instruction)

**Evidence.** Waiting on background jobs was 2.4 % of turns overall and 7.7 % in the cadder
sessions: "still running" turns, and `until grep ...; sleep 15` loops, each re-reading the whole
context. The analyst prompt itself already says "foreground, do not poll", but the main agent
polls analysts and background `cadder fem` runs.

**Draft text** (skill "FEM" and `CLAUDE.md.tmpl`):

```markdown
## Long jobs

- Run a job that takes more than a minute with `run_in_background` and then **end the turn or
  do independent work**. The completion notification wakes you; do not poll the output, do not
  loop with sleep, do not write status turns ("still running").
- Several parts: one `cadder fem --stale --jobs N` (or one analyst for the whole change), not
  N background processes you have to watch.
- Sub-agents: dispatch them together with run_in_background and use the time for work that does
  not depend on their result (docs, commit of unrelated files). If nothing is independent, wait
  with a single call, not repeated checks.
- A job that is silent for 10+ minutes is a tool problem: read its log once, then decide.
```

Plus a one-line note in `docs/fem.md`: a check writes `fem/results/NAME/run.log`, so a reader
that wants progress reads that file once.

**Saving.** Up to 2-8 % of a session's cost.

---

## 7. Optimize at design time, not by trial and error (instruction)

**Evidence.** A failing part is fixed by a loop: edit by heredoc, run FEM, read, edit. The
`x_motor_mount` check ran 16 times; `door_climb` 10. Each turn re-reads 200 k+ tokens. A
parametric comparison in one call replaces 3-6 such rounds.

**Draft text** (skill "FEM", `CLAUDE.md.tmpl`, and CONTRIBUTING §3):

```markdown
## Designing a part that must pass FEM

Before the first run, estimate. After the first run, vary on purpose.

1. **Hand-check the load path first.** Write the governing equation and the numbers (beam
   bending, plate twist, bolt bearing, buckling, tension across layers) in the part's FEM notes.
   If the estimate says a fraction of the allowable is impossible, change the design before
   running anything. State which check governed in the report so the next change targets it.
2. **Change the thing the governing criterion names.** The report names the governing criterion
   and picture. A change that does not touch it (a fillet when the failure is twist) will not
   change the verdict.
3. **Sweep, don't walk.** To choose a dimension (a wall, a rib, a fillet, a gusset), define 3-5
   variants as parameters in one Python/CLI call and run `cadder fem NAME --quick` for each
   (§2), writing one table: variant, utilization per criterion, mass. Pick from the table; then
   one official run. A sweep script goes in the scratchpad, not the project.
4. **Judge several changes at once.** Group related edits (a rib, a bigger fillet and a wider
   foot) into one candidate, then drop what the table shows is not needed; do not test one edit
   per round.
5. **Stop rules.** After two official rounds with the same governing criterion and no
   improvement, stop and report options (design, orientation, profile, assumption) to the owner
   instead of a third round. After a FAIL on an assumption (preload, friction, strength) ask
   whether it is measured before redesigning.
6. **Edit with the edit tool, not a heredoc script,** and read only the lines you change; do not
   `cat` whole modules or reports.
7. **Keep sessions short.** Finish one part per session (checked, recorded, committed); start a
   new session for the next part with a short handoff (part, last verdict, open question).
```

**Saving.** The biggest single lever: fewer rounds per decision, and shorter sessions (see §5).

---

## What to do about the other findings

Not FEM-specific, but from the same analysis: `cadder diff`/`cadder fem-status` flagging
untouched parts as stale after a solver change should say *why* (a hash of the solver version
vs. the part). If the verdict is unaffected by the change, cadder could keep it; proposed as
a follow-up (`verdicts.toml` stores the solver "model version" and a change that does not alter
results does not bump it).

## Rollout

1. §5-§7 instructions first (no code; skill, template, CONTRIBUTING, cadder CLAUDE.md).
2. §3 (`fem-summary`, short run output) and §2 (`--quick`): small, independent, and they make
   the instructions in §6-§7 practical.
3. §1a (memory pool; useful alone, since it also fixes parallel analysts and the studio's runs),
   then §1 (`--stale`, multi-name analyst) on top of it and §3.
4. §4 (auto third mesh) is deferred (see its status): no work planned.

Measure again after two weeks with the same method (tokens per session, analyst dispatches per
part, turns between a FEM verdict and the next design edit).
