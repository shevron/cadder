# RFC: running work in the cloud (first use: FEM checks on Google Cloud Run)

| | |
|---|---|
| **State** | **DRAFT** |
| **Version** | 0.3 |
| **Created** | 2026-12-07 |
| **Updated** | 2026-12-22 |
| **Decisions** | Would add one (§12) to the [decision log](../decisions.md) |

## 1. Goal

An **optional** way to run heavy computation on Google Cloud instead of on the local machine: first
the FEM check (`cadder fem NAME`), later other analyses. Requirements, from the owner:

1. Entirely optional: no cloud dependency unless the `cloud` extra is installed, no cloud action
   unless a command asks for it.
2. The user sets **time limits**; a job is launched only if no limit would be crossed.
3. Cloud Run (or similar), single-run container, public base image, nothing to maintain: cadder's
   own code is pushed with each run.
4. Data goes to temporary storage, results come back, **everything is cleaned up** afterwards.
5. Many runs in parallel (several parts, or one part again).
6. Runs in the user's own Google Cloud project, after checking credentials and setup.
7. Hardware suited to CalculiX. The **cost is estimated before** launching and the user chooses
   local or cloud.
8. The "launch something in the cloud" layer is generic (`cadder.cloud`); FEM is its first client.

## 2. Why, and when it pays off

Models get more complex and analyses longer, and some should not run on one's own computer:

- **They don't fit, or take too long there:** fine meshes, bonded checks, many load cases with push-only
  supports, which iterate up to 40 solves.
- **Many can run at once** on more hardware than one computer has: a material or profile change
  re-checks every part.
- **The computer stays free** for the design work.

**It costs nothing until it is used.** Cloud Run bills a job only while it runs, so the infrastructure can
stay set up for the occasional heavy run. The user chooses for each run whether to send it (§8).

**It doesn't depend on other work on the checks.** A faster solver or contact search moves the size from
which a job is worth sending. It doesn't remove the reasons above, so neither waits for the other.

**Small jobs stay local (decided).** A small part takes about 10 s locally and a large bracket
30-40 s with pictures ([`guide/fem.md`](../guide/fem.md)). A cloud job adds a cold start (image pull,
Python packages, CalculiX) plus upload and download. The first guess for the cold start was 30-60 s; it
is probably longer, because the solver's imports now include OpenCASCADE (§4). So for a typical check
the cloud is slower than a laptop, and it is offered only for jobs whose estimated local time exceeds
a threshold (`min_local_seconds`, default 120 s; §8). Below it the cloud code is never touched, unless
the user insists (`--force-cloud`). The estimate says *"local about 12 min, cloud about 4 min, about
$0.05"* and also *"local is faster"* when it is.

**Phase 0 is a spike** (§13) that measures the cold start, and how CalculiX scales over 1/2/4/8 vCPU on
the largest real parts, before any design below is built. It settles the threshold, the machine classes
and whether Cloud Run is the right first backend, not whether offloading is worth having: a job that
is no faster in the cloud still frees the computer.

**Hardware.** The stock CalculiX (conda-forge's, with the SPOOLES solver) has no GPU support, and
SPOOLES scales only to a few threads; what a big model runs out of first is memory. Cloud Run
jobs go up to **8 vCPU and 32 GiB**, for up to 7 days
([limits](https://docs.cloud.google.com/run/quotas)), enough to start with. For a long analysis the
user raises `max_job_seconds` (§6). By cadder's own estimate (`cadder.fem.solve.SOLVE_MEMORY`) one run
takes about 1 GB at 120k nodes and 30 GB at 1.2M. Larger models need the Cloud Batch backend (§10).

**GPU: deferred, not excluded.** CalculiX can use the PaStiX solver, optionally with CUDA, but only
in a custom build. The claims are up to 8× on the solver and 4× overall, measured against MKL
Pardiso, not SPOOLES ([CalculiX](https://www.dhondt.de/)); a TUM thesis measured a 4.4× average
with some decks gaining nothing ([thesis](https://mediatum.ub.tum.de/doc/1575696/1575696.pdf));
users report no noticeable CUDA gain below about 300k nodes and a need for strong double
precision ([forum](https://calculix.discourse.group/t/calculix-with-pastix-and-cuda/2502)). Our
meshes (84k tets, about 120k nodes) are below that. Cloud Run jobs
[offer](https://docs.cloud.google.com/run/docs/configuring/jobs/gpu) the L4 (from 4 vCPU / 16 GiB) and
the RTX PRO 6000 (from 20 vCPU / 80 GiB; half of one, in preview, from 10 vCPU / 40 GiB), in few
regions. Both have weak double precision, and a suitable GPU (A100, H100) means Batch, quota and a high
hourly price; and the build means a CUDA image to maintain. So: **no GPU now**,
but the design keeps the door open (§4, "CalculiX binary"), and the spike measures a CPU-only
PaStiX build against SPOOLES, since part of the reported gain does not need a GPU. GPU is
revisited only if PaStiX-CPU scales much better, or models above roughly 500k nodes appear. Any
other solver must reproduce the recorded verdicts on the fixture and one real part before use.

## 3. Architecture

Three layers, each usable without the one above it.

```
cadder.cloud            generic: config, limits and ledger, cost model, bundles, Backend interface
  ├─ CloudRunBackend    Google Cloud Run jobs + Cloud Storage (REST, google-auth)
  └─ LocalBackend       the same bundle run in a subprocess: tests, dry runs, "no cloud" fallback
cadder.fem.remote       FEM client: what is shipped, how big a machine, how to estimate
worker (in container)   one stdlib-only script: fetch, install, run, upload, clean up
```

A **job** is: a *bundle* (files to put in the container), a *command* to run there, *resources*,
a *timeout*, and the *output files* to bring back. `Backend` has `submit(job) -> Handle`,
`Handle.poll()/wait()/cancel()/fetch(dir)/cleanup()`. Everything FEM-specific lives above the
interface, so a later client (renders, diffs, photo measurement) reuses all the rest.

### 3.1 Where the FEM run is split

`analyze()` is: export STL (project code, OpenCASCADE) → clean → with push-only supports, mesh and
solve a **rough** mesh to find the contact → **mesh** (gmsh) → **solve** (`solve_cases`: CalculiX, plus
up to 40 contact iterations) → judge → maybe refine (mesh and solve again, only the load cases near
a limit) → pictures. Offloading everything would need the project's source, the whole geometry
stack, gmsh and VTK in the container. Offloading only `ccx` would need a round trip per contact iteration.

**Proposal: ship `solve_cases` and nothing else.** Export, cleaning, meshing, judging and pictures
stay local (seconds each, and they need the project, gmsh and VTK); the solve of the coarse and fine meshes, which dominates,
runs remotely. Consequences:

- `solve_cases(spec, mesh, bodies, work, tag, log, solver, bonds, seed, limit_s, cases)` is already a
  function of plain data. The worker needs `cadder` and what `cadder.fem.solve` imports (§4), not the
  project, gmsh or VTK.
- The mesh exists *before* launch, so the estimate (§8) is made from the real node and element
  count, not a guess.
- Refinement stays a local decision: coarse mesh → remote solve → judge → fine mesh → remote
  solve. That is two sequential round trips, plus one for each time CalculiX rejects a mesh and
  the runner meshes again another way.
- **The rough mesh is solved locally.** It has about a quarter of the coarse mesh's elements, so a cold
  start would cost more than it saves. The contact it finds goes with the coarse solve as its `seed`.
- **CPU limits don't cross machines.** `ccx_limit` predicts a run's limit from the slowest run on the
  mesh before, which only holds on the same kind of machine. A `Solved` therefore says where it was
  solved, and after a change of machine the limit comes from the mesh size alone (`size_limit`).
- **The verdict should be the same, but the numbers won't be bit for bit.** The cadder code and the
  CalculiX version are the same (`CALCULIX_SPEC`, installed as `cadder fem-setup` does), but a Mac and
  the container run different builds of it. Round-off then differs, and a contact search can turn on it.
  Phase 0 measures the difference on one input file, phase 3 on whole contact searches.

The seam: `RunOptions` gets a `solve` callable (default: the local `solve_cases`);
`_mesh_and_solve` calls `options.solve(...)`. `cadder.fem.remote.RemoteSolve` is the other
implementation. [Meshing the exact geometry](fem-from-brep.md) changes the steps before this seam, not
the seam.

**Errors keep their types.** The runner reacts to them: `SolverTimeoutError` and `SolverMemoryError` on
the fine mesh keep the coarse results, `DeckError` and `SolverMissingError` stop at once, and a
`RuntimeError` that says "CalculiX failed" makes it mesh again. So the worker returns the type and
fields of a solver error, and `RemoteSolve` raises the same one. A failure of the cloud itself (no
quota, a failed install, a lost connection) gets a type of its own that is never taken for a bad mesh.

## 4. The bundle and the worker

Each run uploads, under `gs://BUCKET/runs/RUNID/in/`:

| file | what |
|---|---|
| `cadder-X.Y.Z-py3-none-any.whl` | cadder itself, built from the user's checkout (`uv build --wheel`, cached by source hash; an installed non-editable cadder is re-packed). The container never needs updating |
| `worker.py` | the bootstrap, uploaded verbatim from `cadder.cloud.worker` |
| `manifest.json` | command, the Python packages to install (below), CalculiX spec, output globs, run id, expected sizes, HMAC |
| `request.pkl.gz` | the FEM payload: `SolveRequest(spec, mesh, bodies, tag, solver, bonds, seed, limit_s, cases)`. Of the `seed` only what the contact search reads: its mesh, regions and contact, not its stresses |

The Cloud Run job's container command is fixed: it downloads `worker.py` from
`$CADDER_RUN_PREFIX` and executes it (a one-liner in the job definition). The worker, using only
the standard library:

1. gets a token from the metadata server and downloads the rest of the bundle with the Cloud
   Storage JSON API (no `gcloud`, no extra packages);
2. `pip install`s the wheel without its dependencies, then the manifest's packages (`uv` if present),
   and runs the equivalent of `cadder fem-setup` for CalculiX;
3. **deletes the input objects** (they are in the container now), runs the manifest's command
   (`python -m cadder.fem.remote_worker`), which writes `out/response.pkl.gz`, the
   files of CalculiX that the runner reads or keeps, and `stats.json` (wall time, peak RSS, threads, solves);
4. uploads `out/`, exits 0. Any failure uploads `error.json` (the error's type and fields, and the tail
   of the log) and exits 1. At the task timeout Cloud Run sends SIGTERM and kills the container about
   10 s later, enough to upload `error.json`.

**Python packages.** cadder's full dependencies would bring VTK (a 140 MB wheel), build123d and the PDF
writers, which the solve doesn't use. The worker installs only what importing `cadder.fem.solve` needs:
numpy, manifold3d, ocpsvg, svgelements and OpenCASCADE (`cadquery-ocp-novtk`, a 67 MB wheel, about
240 MB installed), and py-rattler for CalculiX. All have Linux x86-64 wheels for Python 3.14. The
versions are those installed locally, so that both ends run the same code. A test imports the worker's
entry point and fails if it loads a package that isn't on the list. OpenCASCADE is there only because
`cadder.part` and `cadder.regions` import `cadder.cad`; if phase 0 shows that it matters, the solver is
made importable without it.

**Files are memory.** The container's file system is
[in memory](https://docs.cloud.google.com/run/docs/container-contract), so the installed packages, the
request and CalculiX's files count toward the job's GiB, beside the solver. The worker deletes what
it no longer needs (wheels, the packed request), and §7 leaves room for the rest.

**CalculiX binary.** The manifest names where the worker gets CalculiX: by default conda-forge's
build (`CALCULIX_SPEC`, the same as local); alternatively a tarball in the user's bucket or a
custom image, for a PaStiX or CUDA build. The worker only needs `ccx` on its path, and the result
records which build solved. This is the whole GPU hook; nothing else assumes a solver.

**Base image:** a public Python image. Cloud Run pulls Docker Hub images slowly and rate-limited; use
Google's mirror, `mirror.gcr.io/library/python:3.14-slim` (x86-64). Configurable. An optional
`cadder cloud build-image` (Cloud Build into the user's Artifact Registry) bakes Python packages and CalculiX
in, cutting the cold start to a few seconds; it is an optimization, never required, and unlikely to be
needed since only jobs of minutes go to the cloud (phase 5), unless phase 0 finds a cold start of
minutes.

**Serialization.** `SolveRequest` carries `Region` objects and numpy arrays; JSON codecs for all
of it are a lot of code for little gain while both ends run the same cadder. Proposal: pickle +
gzip, with an HMAC (key generated per run, passed to the job as an env var, never stored in the
bucket) so that neither side loads a payload anyone but the other end wrote, and a version stamp
(cadder version + wheel hash) checked before unpickling. The codec sits behind one function
pair, so JSON can replace it later (Q1).

## 5. Setup and credentials

Credentials are **Application Default Credentials** (`gcloud auth application-default login`, or
a service-account key in `GOOGLE_APPLICATION_CREDENTIALS`); cadder stores no secrets. Settings, in
order of precedence: environment (`CADDER_GCP_PROJECT`, …), the project's `pyproject.toml`
(`[tool.cadder.cloud]`, committed, no secrets), the user's `~/.config/cadder/cloud.toml`.

```toml
[tool.cadder.cloud]
project = "my-gcp-project"
region  = "us-central1"          # also the bucket's location: no egress charges
bucket  = "my-gcp-project-cadder-tmp"
image   = "mirror.gcr.io/library/python:3.14-slim"
where   = "local"                # local | ask | auto: see §8; "local" unless the user opts in
min_local_seconds = 120          # a job estimated to run locally less than this never goes to the cloud

[tool.cadder.cloud.limits]       # see §6
max_job_seconds = 900
max_seconds_per_day = 3600
max_seconds_per_month = 36000
max_parallel_jobs = 8
```

`cadder cloud setup` is idempotent and **prints what it will create and asks before doing it**
(`--dry-run` prints the equivalent `gcloud` commands; `--yes` for scripts). It creates:

- the **bucket**: uniform access, no public access, `--soft-delete-duration=0` (otherwise deleted
  objects are kept, and billed, for 7 days) and a **lifecycle rule deleting objects after 1 day**
  (the safety net for runs that die);
- a **service account** `cadder-worker`, with object access on that bucket only (nothing else:
  the container runs only code the user's own cadder uploaded);
- **jobs** `cadder-worker-<N>c<M>g` per resource class (§7): a job *definition* costs nothing when
  idle; code, data and the per-run timeout come with each execution as overrides. `max-retries=0`.

`cadder cloud doctor` (also run before the first launch of a session) checks and explains each
failure with the exact fix: the extra installed, credentials found, project and region set,
required APIs enabled (`run`, `storage`), the user's permissions (run the jobs, act as the worker
service account, use the bucket), bucket and jobs present, quota for the chosen class. The
minimum roles are listed in the output.

## 6. Limits: only launch if none would be crossed

Limits are in **time** (what the owner asked for), with optional cost caps from the estimate.

| setting | meaning |
|---|---|
| `max_job_seconds` | one job's wall-time cap; becomes the Cloud Run **task timeout**, so Google kills the job at that time whatever cadder does |
| `max_seconds_per_day`, `_per_month` | total job wall time (summed over jobs) |
| `max_vcpu_seconds_per_month` | optional: the same weighted by CPU count, which is what is billed |
| `max_cost_usd_per_job`, `_per_day`, `_per_month` | optional, from the price table (§8), so only as good as it |
| `max_parallel_jobs` | executions at once; a job over it waits its turn instead of being refused |

**The guard** (`cadder.cloud.guard`) runs before every launch and refuses, with the reason and the
setting to raise, unless `spent + reserved + this job's worst case ≤ limit` for every time or cost limit:

- *spent* is read from **Cloud Run's own execution records** (start and completion time of each
  execution of the `cadder-worker-*` jobs), so it is true across machines and sessions, not a
  local counter that can drift. **So cleanup keeps these records** (§9): deleting one would hand its
  time back to the budget. Cloud Run keeps the last 1 000 completed executions of a job, and no fewer
  than those of the last seven days ([source](https://docs.cloud.google.com/run/docs/execute/jobs)); if
  the oldest record it still has is younger than the start of the month, the guard uses the larger of the
  records' sum and the ledger's. A local ledger (`~/.cache/cadder/cloud/ledger.jsonl`, locked like
  `fem/verdicts.toml`) is the fallback when the API is unreachable, and records what cadder
  launched with its estimate for the usage report;
- *reserved* is, for every execution still running, its full timeout minus the time it has run;
- *this job's worst case* is its **timeout**, not its estimate. Because the timeout is enforced by
  Google, a launched job can never push the total past a limit, which makes "only launch if the
  limits are not crossed" a guarantee and not a forecast.

Two processes launching at the same instant (the recommended one-process-per-part way) take the
ledger lock for check-and-reserve, so both see each other. Two *machines* can still race; the
limit then overshoots by at most one job's timeout, and the docs say so.

A project's limits can be set by the user's file only (a project file must not raise its own
limits above the user's): the user's `cloud.toml` wins for limits. `cadder cloud usage` shows
spent, reserved and remaining against each limit. Billing alerts and budgets in the Google Cloud
console are the user's own complement; they alert, they do not stop jobs, which is why cadder
enforces its own.

## 7. Hardware choice

`cadder.fem.remote.pick_resources(mesh_stats, cases)` picks the smallest class that fits, from
what the mesh says (nodes → degrees of freedom, load cases, whether push-only supports iterate).
Only jobs above the local threshold get here, so there is no small class:

| class | vCPU / GiB | for |
|---|---|---|
| `4c16g` | 4 / 16 | typical bracket |
| `8c32g` | 8 / 32 | fine meshes, bonded checks, many cases |

CPU count follows the load-case parallelism (the local solver already runs proportional cases
once and the others in parallel threads, `MAX_THREADS = 8`) and the solver's scaling.

**Memory** starts from the estimate that the local memory pool uses (C14, `solve_memory_gb`), with a
quarter of the container kept for its files, Python and the mesh. One run then fits up to about 2 M
unknowns (3 per node) in `4c16g` and 3.2 M in `8c32g`. The estimate can be off
([#45](https://github.com/shevron/cadder/issues/45)). The pool itself also works in the container: the
worker sets `CADDER_FEM_MEMORY_GB` to the other three quarters, because the default is a share of the
memory that the operating system reports, which need not be the container's. The pool then decides how
many load cases are solved at once, as it does locally. A remote solve leases nothing from the local pool.

Both rules are **calibrated from data**:
every remote run returns `stats.json` (peak RSS, wall time, threads) and the ledger stores it next
to the mesh size, and local runs record the same from `result.json`. After a few runs the
estimate uses a fit to the user's own history. Out-of-memory is the one failure mode to design
for: it is reported as such (with the next class suggested, or a Batch memory-optimized machine
once that backend exists), never retried silently. `Resources` already carries `cpu`,
`memory_gib`, and optional `gpu` and `spot`, which Cloud Run ignores or rejects clearly, so a
second backend needs no change above it.

## 8. Estimates and the user's choice

```
cadder fem NAME --where local|cloud|ask      (default: cloud.where, which defaults to local)
cadder fem NAME --estimate                   mesh, estimate, print, stop
cadder cloud estimate NAME...
```

After meshing, `--estimate` (and `ask`) prints:

```
x_motor_mount   mesh 84 000 tets, 3 load cases, push-only supports (about 12 solves)
  local   about 4 min  (this machine's history: 29 s per 10 000 tets)
  cloud   4c16g, cold start 60 s + solve about 90 s + transfer 10 s: about 2.7 min, $0.02
          worst case 15 min (timeout), $0.09;  limits: day 14 of 60 min used, OK
  → run in the cloud? [y/N]
```

(The times are made up; the costs follow from them and the rates below.)

- **Time:** local from the machine's own history, cloud from §7's calibration. Shown as a range.
- **Cost:** `vCPU-s × rate + GiB-s × rate` over the wall time, from a **price table** in
  `cadder.cloud.cost`: $0.000018 per vCPU-second and $0.000002 per GiB-second in Tier 1 regions, at
  least one minute per job, with 240 000 vCPU-seconds and 450 000 GiB-seconds free per month
  ([source](https://cloud.google.com/run/pricing), read 2026-12-22). The table is dated, overridable
  in the settings, and the output says "estimate"; the Cloud Billing API is *not* queried
  (it needs more permissions, and the number would still be a forecast). Network and storage cost
  for a few MB for under a day is rounded to zero and said so.
- **Threshold.** Below `min_local_seconds` (estimated local time) the cloud is not offered:
  `--where cloud` refuses with the estimate and the reason; `--force-cloud` overrides it (for
  trying the cloud out, and for the selftest). Before there is history, the estimate comes from
  the tet count and load cases with a conservative default, and local runs calibrate it
  (`result.json` already holds tets, solves and seconds).
- **`ask`** prompts only on a terminal, and only above the threshold; without a terminal it runs
  locally. **`auto`** (opt-in) goes to the cloud when the local estimate exceeds the threshold
  *and* the guard allows it, otherwise local. Nothing ever goes to the cloud implicitly: with
  `where = "local"` (the default) the cloud code is not even imported.

**Parallel use.** `cadder fem A B C` checks its parts one after another, in the cloud too. Many at once
is what `cadder fem --stale` and `--changed-since REV` are for: they start one `cadder fem NAME` per
check and pass their options on, so with `--where cloud` every check meshes locally and sends its own
solve. Each is its own execution with its own run id and prefix, so runs of the same part are
independent too.

- **Limits.** Each check asks the guard when its mesh is ready, under the ledger's lock (§6), so together
  they can't cross a limit. A refused check ends with the reason, the others go on, and the summary
  at the end names the refused ones.
- **`ask`** can't prompt from checks that run side by side with their output in log files. With
  `--stale` or `--changed-since` it runs them locally, as without a terminal, and says so once.
- Cloud Run's per-region CPU quota applies too and doctor reports it.

## 9. Cleanup, failure and cancellation

- **After a successful fetch:** the client deletes `runs/RUNID/` (inputs were already deleted by
  the worker); the container is gone when the task exits (Cloud Run bills only while it runs). What
  remains costs nothing: the idle job definitions, the empty bucket and the execution records, which
  hold times and settings but no model data, and which the guard needs (§6).
- **Ctrl-C or a crash of the client:** `try/finally` cancels the execution and cleans up. If the
  client is killed outright, the timeout stops the job and the bucket lifecycle rule removes the
  data within a day. `cadder cloud clean` sweeps stale runs, and execution records from before the
  current month, and lists what it removed; `cloud status` lists what is running.
- **Failure of the job.** A solver error is handled as it is locally (§3.1). After a timeout or running out
  of memory on the fine mesh the coarse results are kept and the verdict is INCONCLUSIVE. Any other
  failure, that of the cloud itself included, means that the check could not be run: INCONCLUSIVE
  with the reason and the log tail, and no verdict recorded. `--fallback-local`
  re-runs locally. No silent fallback.
- **Records:** the report says where the solve ran (cloud class, seconds, cadder and CalculiX
  versions); `fem/verdicts.toml` is unchanged in format, because the same check was done.

## 10. What is generic, and what comes later

Generic (`cadder.cloud`, no FEM): config and doctor, limits and ledger, price table, bundle
building, `Backend`/`Handle`, storage helper, worker bootstrap. A new client writes its own
`pick_resources`, request/response and `-m` entry point, nothing else.

A second backend (the interface is built for it, not implemented): **Cloud Batch**, for jobs beyond 8
vCPU / 32 GiB (memory-optimized machines), for a GPU, or for Spot pricing; same bundle, same worker, and
the guard reads Batch job records instead. Why Cloud Run first and Batch second: cost does not separate
them (an 8 vCPU / 32 GiB job of 5 minutes is about $0.06 on Cloud Run, and Spot saves cents on minutes
of compute); extra cores do not help SPOOLES; the only thing Cloud Run cannot do is more than 32 GiB
without a GPU, or a GPU with strong double precision, and Batch adds VM provisioning time (tens of
seconds to minutes), network and quota setup. A bare Compute Engine VM does what Batch does, plus the
risk of a leaked, still-billed VM, so it is not planned. The spike's memory-per-DOF number says
from what model size on Batch is needed.

## 11. Open questions

1. **Pickle with an HMAC, or JSON codecs?** Pickle is cheap now and safe enough with the HMAC;
   JSON is slower to write, easier to audit and version. *Recommend pickle, behind a seam.*
2. **Limits in time or cost?** Time is what was asked, cost needs a price table that goes stale.
   *Recommend time as the enforced limit, cost as optional.*
3. **Persistent jobs per class** (cheap, parallel via overrides, setup creates two) **or a job
   per run** (create and delete each time: more API calls, slower, no leftover definitions)?
   *Recommend persistent.*
4. **Baked image: skip?** Small jobs stay local, so a cold start of about a minute is minor. *Recommend
   skipping unless the spike shows it matters.*
5. **Names:** `where`/`--where` vs `--cloud`; `cadder cloud …` subcommand group. Acceptable?
6. ~~**Threshold default**~~ — *decided: 120 s of estimated local time (the owner, 2026-12-06).*
7. **Where do the user's limits live** if the user has several cadder projects: one user-level
   `cloud.toml` (shared, strict) as proposed, or per project?

## 12. Proposed decision

It gets the next free ID in the [decision log](../decisions.md) when it is accepted.

> **Cloud runs are optional and bounded.** `cadder.cloud` (the `cloud` extra) runs a job in
> the user's own Google Cloud project: cadder's wheel and the data go to a temporary bucket, a
> Cloud Run job pulls them into a public Python image, results come back and everything is
> deleted. Nothing runs in the cloud unless a command asks for it; the user's time limits are
> enforced before launch, against Google's own execution records and every job's worst-case
> timeout, which Google enforces. FEM ships only the solve (`solve_cases`); meshing, judging and
> pictures stay local. The solve is the same code and CalculiX version, and the same
> verdict is expected.

## 13. Plan

| phase | what | done when |
|---|---|---|
| 0 | **Spike, by hand** (no cadder code): a Cloud Run job on `python:3.14-slim` that installs the worker's packages (§4) and CalculiX with rattler, and solves a saved `.inp` of the largest real part on 1/2/4/8 vCPU; also a PaStiX-CPU build of CalculiX against SPOOLES on the same deck | cold start, scaling, memory per DOF (solver and files), price, the PaStiX gain and the difference from the local results measured; the local threshold, the machine classes and the first backend (Cloud Run or Batch) settled |
| 1 | `cadder.cloud` core: config, limits, ledger, price table, bundle, `Backend`, `LocalBackend`; `[cloud]` extra and deptry/mypy config | tests with `LocalBackend` and a fake bucket: guard arithmetic (spent, reserved, worst case, races), bundle round trip, HMAC and version refusal |
| 2 | `CloudRunBackend`, storage, `cloud setup/doctor/status/clean/usage`, `cloud selftest` (a trivial job, pennies) | REST layer tested against a fake HTTP server; selftest passes on the owner's project |
| 3 | `cadder.fem.remote` (+ `remote_worker`), `RunOptions.solve`, `--where`, `--estimate`, calibration | remote `Solved` equals local on the fixture part through `LocalBackend`; real parts checked in the cloud, one of them with push-only supports: same verdicts, and criteria as close as phase 0 says to expect |
| 4 | `docs/design/cloud.md` and its row in the design index, [`design/fem.md`](../design/fem.md), [`guide/fem.md`](../guide/fem.md) (Running a check), the reference (`make cli-reference`, environment variables, API pages), `cadder-project` skill and `fem-analyst` text, the decision (§12) in [`decisions.md`](../decisions.md) | docs and `make check test` green |
| 5 | optional: Cloud Batch backend (memory, GPU, Spot), pluggable custom CalculiX build, baked image | when phase 0 or real use shows the need; Batch once models outgrow 32 GiB |

When phase 4 is done this RFC becomes IMPLEMENTED and moves to `archive/`
([From proposal to design](README.md#from-proposal-to-design)); what is still wanted of phase 5 is
split into a new RFC.

Tests never touch Google: the REST layer is exercised against a local fake, and the only live
test is the manual `cadder cloud selftest`.
