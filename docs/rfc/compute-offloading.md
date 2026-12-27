# RFC: offloading computation to remote and cloud machines

| | |
|---|---|
| **State** | **DRAFT** |
| **Version** | 0.11 |
| **Created** | 2026-12-07 |
| **Updated** | 2026-12-27 |
| **Decisions** | Would add one (§13) to the [decision log](../decisions.md) |

## 1. Goal

An **optional** way to run a heavy computation on another machine than the one cadder runs on. The design
is generic: what is computed, where it runs and which provider's machines are used are separate layers.
The first computation is the FEM solve; the first place to offload it to is Google Cloud (§9).

Requirements, from the owner:

1. Entirely optional: nothing more to install and nothing leaves the computer unless the user sets it
   up and a command asks for it.
2. **Layers:** a *task* describes the work, a *node* runs tasks, and a cloud node leaves what is specific
   to a provider to a *backend*. A new kind of task or a new provider doesn't change the others.
3. The user sets **time limits**; a run on paid hardware is launched only if no limit would be crossed.
   Nodes, limits and the other settings can differ per project and per task.
4. Paid hardware is **billed only while it computes**. cadder starts it and cleans up after it.
5. Nothing to maintain: cadder's own code goes with each run, into a public base image.
6. Many runs in parallel (several parts, or one part again).
7. Cloud runs happen in the user's own account, after checking credentials and setup.
8. The **time and cost are estimated before** launching, and the user chooses where to run, or by which
   rule cadder chooses: local until the time saved is worth the price.

**Not goals:** a workflow engine, a scheduling service (a daemon with a queue of its own), a service that
cadder's users share, or a machine that stays up between runs.

## 2. Why, and when it pays off

Models get more complex and analyses longer, and some should not run on one's own computer:

- **They don't fit, or take too long there:** fine meshes, bonded checks, many load cases with push-only
  supports, which iterate up to 40 solves.
- **Many can run at once** on more hardware than one computer has: a material or profile change
  re-checks every part.
- **The computer stays free** for the design work.

**It doesn't depend on other work on the checks.** A faster solver or contact search moves the size from
which a task is worth sending. It doesn't remove the reasons above, so neither waits for the other.

**Small tasks stay local (decided).** A small part takes about 10 s locally and a large bracket 30-40 s with
pictures ([`guide/fem.md`](../guide/fem.md)). Offloading adds the start of a machine, the installation of
the solver and two transfers: probably more than a minute on a cloud node. So a node that isn't local is
offered only for tasks that would take longer than a threshold locally, the wait in the local queue included
(`min_local_seconds`, default 120 s; §8), unless the user insists. The estimate says *"local about 12 min,
gcp about 4 min, about $0.05"* and also *"local is faster"* when it is.

## 3. The layers

```
ComputationTask              what to compute: inputs, needs, result
  └─ SolveTask                 FEM: the load cases of one mesh (cadder.fem)
  └─ later                     renders, design diffs, photo measurement

Dispatcher                   which node: asks the nodes for offers, picks one by the user's rule

ComputationNode              where: makes an offer for a task or refuses it, and runs it
  ├─ LocalNode                 this computer
  ├─ CloudNode                 machines cadder starts and cleans up: limits, cost, cleanup
  │    └─ CloudBackend           one provider's service
  │         ├─ CloudRunBackend     Google Cloud Run jobs: the first
  │         ├─ CloudBatchBackend   Google Cloud Batch: later, shares most of the code
  │         └─ later               AWS, Kubernetes
  └─ later: RemoteNode         a machine that is already there (SSH, HTTP): no start, no cleanup of machines
```

The generic part is a new package, `cadder.compute`. It knows nothing of FEM, and only its Google module
knows of Google. `cadder.fem` knows tasks and nodes, never a provider.

### 3.1 ComputationTask

A task is **plain data**: it holds everything the computation reads, and refers to no project, open file
or global state. That makes it the unit that can be sent away.

```python
class ComputationTask[R](Protocol):
    kind: ClassVar[str]  # "fem.solve"
    environment: ClassVar[Environment]  # Python packages and tools it runs with (§4.2)
    name: str  # what it is about, such as the part's name: for settings (§8.1), limits and logs

    def needs(self) -> Needs: ...  # memory, disk, useful cores, work (§7)
    def run(self, work: Path, log: Log) -> R: ...  # compute here, in this process

    def pack(self, folder: Path) -> None: ...  # write the inputs as files
    @classmethod
    def unpack(cls, folder: Path) -> Self: ...
    def pack_result(self, result: R, folder: Path) -> None: ...
    def unpack_result(self, folder: Path) -> R: ...
```

`run` is the whole computation, and the same method runs on every node. The four others matter only when a
task leaves the process (§4).

### 3.2 ComputationNode

```python
class ComputationNode(Protocol):
    name: str

    def offer(self, task: ComputationTask) -> Offer | Refusal: ...  # §3.3
    def submit[R](self, task: ComputationTask[R]) -> Run[R]: ...


class Run[R](Protocol):  # a context manager: leaving it cleans up
    def wait(self) -> R: ...
    def cancel(self) -> None: ...
```

- **`LocalNode`** calls `task.run()` in the same process: today's behavior, with nothing packed and no
  overhead. For tests and dry runs it can also send the task through the package and a worker process
  (`packed=True`), which is the same path a cloud node takes, without the cloud.
- **`CloudNode`** is written once for all providers. It does what follows from *paying for a machine that
  cadder starts*: the limits (§6), the choice of a machine size, the price, and the cleanup when a run
  ends, fails or is interrupted (§10). Its backend does the rest (§5).
- **`RemoteNode`** (later) would be for a machine that somebody else runs: a workstation over SSH, or an
  HTTP service. It uses the same package and worker, but has no limits, price, start or cleanup of a
  machine. It is why those are in `CloudNode` and not in every node.

### 3.3 The dispatcher

**Is a layer that chooses the node needed?** Yes, but a small one. As soon as there are two nodes, something
has to decide between them: the threshold of §2, `ask` and `auto` (§8) are such decisions, and without a
place of their own they would end up in the FEM runner or in a node. It is also what spreads many checks
over the nodes. What is *not* needed is a scheduling service: cadder has a few long tasks, started by one
user, and no process that outlives a command.

So the `Dispatcher` is a class, used inside each cadder process. It has the `submit` of a node, so the code
that makes a task doesn't know whether it talks to a node or to the dispatcher. When the user names a node,
it is the only one that the dispatcher asks. It also decides what follows when a run fails (§10).

**How it learns what a node can do: it asks, for each task.**

```python
@dataclass(frozen=True)
class Offer:
    machine: str  # "4 vCPU / 16 GiB"
    wait_s: float  # until the task can start: what is queued or running there
    overhead_s: float  # start of the machine, installation, transfers
    run_s: Range  # the computation, on that machine
    cost_usd: float  # expected; 0 for a node that isn't paid by use
    worst_cost_usd: float  # if it runs until its timeout


@dataclass(frozen=True)
class Refusal:
    reason: str  # shown to the user
```

- **A node refuses what it can't run, and says why:** a kind it doesn't know, an environment it can't
  provide, more memory than its largest machine has, or a limit that would be crossed (§6).
- **An offer and not a list of capabilities.** A node could instead publish its cores, memory and price, and
  the dispatcher work out the rest. But the time depends on the task and the machine together (memory,
  useful cores, history), and the overhead and price on how a provider works. The dispatcher would have to
  know all of them. With offers it compares seconds and dollars, and a new kind of node changes nothing in it.
- **An offer is cheap and changes nothing.** It is made from the task's `needs()`, the node's history and the
  state of its queue. A node that doesn't answer within some seconds counts as refusing.

Others do the same in two steps: Kubernetes'
[scheduler](https://kubernetes.io/docs/concepts/scheduling-eviction/kube-scheduler/) first filters the
nodes that can run a pod and then scores them; SkyPilot's
[optimizer](https://github.com/skypilot-org/skypilot/blob/master/sky/optimizer.py) estimates the time and
price on each machine, and minimizes one of the two. The rule here (§8.3) weighs both.

**Load balancing without a daemon.** Many checks at once are many processes (§8.2), each with a dispatcher
of its own. They see each other through what the nodes already share: the local memory pool's queue (C14)
and the ledger of cloud runs (§6). As the local queue grows, so does the `wait_s` of the local offer, and at
some point another node's offer is better. Two things are needed for it:

- **Choosing and claiming are one step,** under one lock: the dispatcher collects the offers, picks one and
  takes its place there (a ticket in the pool, or a reservation in the ledger) before the next process looks.
  Otherwise checks that start together would all see an empty queue.
- **The pool's files say how long each job is expected to take,** and not only its memory, and the local
  offer counts the cores that running solves already use. The pool limits memory only.

**What it doesn't do.** It decides when a task is submitted, and again only if the run is lost (§10.2): a
running task isn't moved, split over nodes or run twice at once. A place where many users share machines has
a scheduler of its own (Slurm, Kubernetes); that whole cluster is then *one* node here, and its queue shows
as `wait_s`.

## 4. Packaging

How a task travels is the part that is easiest to get wrong: a task has models, meshes, metadata and code,
and one backend wants a single blob, another a set of files, a third the URL of something in its storage.

**What others do.** Systems that run tasks on many backends have met this question, and agree on much:

| system | what the task declares | what the backend decides |
|---|---|---|
| [Bazel remote execution](https://github.com/bazelbuild/remote-apis/blob/main/build/bazel/remote/execution/v2/remote_execution.proto) | a command and the digest of a directory of inputs | how the directory gets to the machine |
| [GA4GH TES](https://github.com/ga4gh/task-execution-schemas) | input and output files as (URL, path in the container) pairs | which URL schemes it can read |
| [HTCondor](https://htcondor.readthedocs.io/en/latest/users-manual/file-transfer.html) | a list of files: the "sandbox" | a transfer plug-in per URL scheme |
| [Nextflow](https://github.com/nextflow-io/nextflow/blob/master/modules/nextflow/src/main/groovy/nextflow/executor/ScriptFileCopyStrategy.groovy) | named input and output files in a work directory | a "file copy strategy" that brings them in and out |
| [Snakemake](https://snakemake.github.io/snakemake-plugin-catalog/) | input and output files | separate plug-ins for execution and for storage |

In all of them **the computation sees ordinary files in a directory**, and never learns where they came
from. The unit that both sides agree on is a set of files, not a blob and not a URL. TES is the exception
that shows the cost of the alternative: its tasks contain URLs, so a task is tied to the storage its URLs
name.

### 4.1 Proposal: the task fills a folder, the node moves it

Packaging is split in two, with a **folder** between the halves:

1. **The task decides what is in the folder** (`pack`): which files, in which format. Only it knows what a
   mesh is. It doesn't know which node it is packed for.
2. **The node decides how the folder travels:**

| node | how the folder gets there |
|---|---|
| `LocalNode`, packed | it is there: the worker gets its path |
| Google Cloud (Run and Batch) | uploaded to a bucket, which the service mounts in the container as a directory (§9) |
| a backend that takes a single blob | the node makes an archive of it |
| a backend that takes a "task URL" | the node uploads it and passes the URL |
| SSH | `rsync` |

So no task has code for a backend, and no backend has code for a task. The result comes back the same way:
a folder that the worker fills and the node brings home.

```
manifest.json     format version, kind, run id, environment, each file's size and SHA-256; signed
input/            what the task packed
output/           what the worker packed: the result, or error.json; stats.json; a signed manifest of its own
```

The manifest belongs to `cadder.compute`, not to the task. It is **signed** with a key (HMAC) made for each
run, which travels with the launch and not with the folder, so that neither side loads files that anyone
but the other end wrote.

**What is left out on purpose:**

- *Streaming, partial downloads, outputs while the task runs.* A FEM package is some megabytes.
- *Skipping files that a node already has.* The SHA-256 of each file makes that possible later, as Bazel
  does, without changing the format.
- *A format shared by all tasks.* Each kind picks its own (§7).

### 4.2 Three things travel, not one

The inputs are only one of the things a remote machine needs. They change at different rates, so they are
kept apart:

| what | changes | who describes it | who provides it |
|---|---|---|---|
| **data:** the folder | every run | the task (`pack`) | the node moves it |
| **software:** cadder itself, Python packages, tools such as CalculiX | with a version | the task's `Environment` | the node: installs it, finds it installed, or has it in an image |
| **launch:** run id, signing key, machine size, timeout | every run | the node | the node's service, in its own form |

`Environment` is a description (package names, and tools by the name `cadder` installs them with), not a
script or an image name. A local node has it already. A cloud node installs it at the start of each run; an
SSH node would keep it between runs. A backend with a prepared image skips the step.

- **cadder** is sent as a wheel built from the user's checkout (`uv build --wheel`, cached by source hash;
  an installed cadder that isn't editable is packed again), so both ends run the same code.
- **The Python packages** have the versions installed locally.

### 4.3 The worker

`cadder.compute.worker` is the same on every node that isn't in-process, and gets one argument: the path
of the folder. It doesn't know which node it runs on.

1. A first script that uses only the standard library checks the manifest's signature and the files'
   digests, copies the inputs to a local disk and makes the environment, if it isn't there.
2. It starts `python -m cadder.compute.worker FOLDER`, which looks up the class of the manifest's `kind` in
   a fixed table (never an import path taken from the manifest), and calls `unpack`, `run` and
   `pack_result`.
3. It writes `stats.json` (wall time, peak memory, threads) and signs `output/`. After a failure it writes
   `error.json` instead: the error's type and fields, and the tail of the log.

**Errors keep their types.** A task kind lists the errors its caller reacts to, and `wait()` raises the
same one. Anything that goes wrong with the node itself (no quota, a failed installation, a lost
machine) is a `NodeError`, so that it is never taken for a result of the computation (§10).

**The signed manifest of `output/` is written last.** With it the output is complete; without it there is no
output, whatever else is in the folder.

## 5. What a cloud backend provides

`CloudBackend` is the whole of what a new provider has to implement:

| operation | for |
|---|---|
| `setup`, `doctor` | make the resources that stay (they must cost nothing when idle); check credentials, permissions and quota, and explain each failure with its fix |
| `machines` | the sizes it offers (vCPU, memory, disk), with their prices |
| `upload`, `download`, `delete` | the folder of a run |
| `launch`, `poll`, `cancel` | one run, on one of `machines`, with a timeout; `poll` says whether it waits, runs or has ended, and how it ended (§10.1) |
| `used(since)` | cadder's runs since then with their machine time, project and task, from the provider's own records |

A service is fit to be a backend if it also keeps four promises, on which §6 and §10 rely:

1. **It stops a run at its timeout by itself,** whatever happens to cadder or the user's computer.
2. **It bills nothing between runs.**
3. **It records each run's start and end, and whether somebody stopped it,** and cadder can read that.
4. **Data left behind goes away by itself** (a bucket's lifecycle rule or the like).

A virtual machine that cadder starts and has to stop itself breaks the first one: a crash at the wrong
moment leaves it running, and billed. A batch service on top of such machines does fit.

The interface is made for one service and checked on paper against a second (Batch, §9). It is not claimed
to fit all: the next provider may change it, and that is cheaper than guessing now.

## 6. Limits: only launch if none would be crossed

For cloud nodes only. Limits are in **time** (what the owner asked for), with optional cost caps from the
estimate.

| limit | meaning |
|---|---|
| `max_job_seconds` | the longest timeout a run may have. The timeout is the service's own, so the provider stops the run at that time whatever cadder does |
| `max_seconds_per_day`, `_per_month` | total wall time (summed over runs) |
| `max_vcpu_seconds_per_month` | optional: the same weighted by CPU count, which is closer to what is billed |
| `max_cost_usd_per_job`, `_per_day`, `_per_month` | optional, from the price table (§8), so only as good as it |
| `max_parallel_jobs` | runs at once; one over it waits its turn instead of being refused, and the offer says how long (§3.3) |

**Limits can be set at several levels, and all of them hold.** Each `limits` table counts the runs of what it
is written for:

| where the table is | what it counts |
|---|---|
| the user's file | all of the user's runs, in every project |
| a project, in either file (§8.1) | the runs of that project |
| a kind of task, or one named task | the runs of that kind or task, within its file's or project's scope |
| a node, at any of these levels | the same, on that node only |

So a limit further in can only make things tighter. A project gets a budget of its own, and one heavy part can
be kept from using it up, but **a project's file can't raise what the user allows in total:** it comes with a
repository, perhaps somebody else's, and the money is the user's. To give a project more, the user raises the
limit in their own file. A cloud node refuses to run as long as the user's file has no `max_job_seconds` and
no limit per day or month for it; `cadder compute setup` asks for them.

**The guard** runs before every launch and refuses, with the reason, the limit and the file it is in, unless
`spent + reserved + this run's worst case ≤ limit` for every time or cost limit that counts this run:

- *spent* is what the **provider's own records** say (`used`), so it is true across machines and sessions,
  not a local counter that can drift. A local ledger (`~/.cache/cadder/compute/ledger.jsonl`, locked like
  `fem/verdicts.toml`) is the fallback when the provider can't be reached or no longer has records back to
  the start of the month; then the larger of the two sums counts. The ledger also holds each run's estimate,
  for the usage report.
- *reserved* is, for every run still going, its full timeout minus the time it has run.
- *this run's worst case* is its **timeout**, not its estimate. Because the provider enforces the timeout, a
  launched run can't push the total past a limit, which makes "only launch if the limits are not crossed" a
  guarantee and not a forecast.

Two processes launching at the same instant take the ledger's lock for check-and-reserve, so both see each
other. Two *machines* can still race; the limit then overshoots by at most one run's timeout, and the docs
say so.

Billing alerts in the provider's console are the user's own complement; they alert, they do not stop runs,
which is why cadder enforces its own.

## 7. The first task: the FEM solve

### 7.1 Where a check is split

`cadder fem NAME` is: export STL (project code, OpenCASCADE) → clean → with push-only supports, mesh and
solve a **rough** mesh to find the contact → **mesh** (gmsh) → **solve** (`solve_cases`: CalculiX, plus
up to 40 contact iterations) → judge → maybe refine (mesh and solve again, only the load cases near
a limit) → pictures.

**The task is one call of `solve_cases`, not the whole check (decided by the owner, 2026-12-22).** The whole
check would need the project's source, the geometry stack, gmsh and VTK on the node. A single CalculiX run
would need a round trip per contact iteration. The solve is what dominates, and the other steps take seconds
each. So `SolveTask` holds the arguments of `solve_cases`, its result is `Solved`, and one check makes one
or two tasks (the coarse and the fine mesh). Consequences:

- `solve_cases(spec, mesh, bodies, work, tag, log, solver, bonds, seed, limit_s, cases, joints)` is already a
  function of plain data, so the task needs no new structure.
- The mesh exists *before* the launch, so the estimate (§8) is made from the real node and element count.
- Refinement stays a local decision: coarse mesh → solve → judge → fine mesh → solve. That is two
  sequential round trips, plus one for each time CalculiX rejects a mesh and the runner meshes again
  another way.
- **The rough mesh is solved locally.** It has about a quarter of the coarse mesh's elements, so starting a
  machine would cost more than it saves. The contact it finds goes with the coarse solve as its `seed`.
- **CPU limits don't cross machines.** `ccx_limit` predicts a run's limit from the slowest run on the
  mesh before, which only holds on the same kind of machine. A `Solved` therefore says where it was
  solved, and after a change of machine the limit comes from the mesh size alone (`size_limit`).
- **The verdict should be the same, but the numbers won't be bit for bit.** The cadder code and the
  CalculiX version are the same (`CALCULIX_SPEC`, installed as `cadder fem-setup` does), but a Mac and
  a Linux container run different builds of it. Round-off then differs, and a contact search can turn on
  it. Phase 0 measures the difference on one input file, phase 4 on whole contact searches.

The seam: `RunOptions` gets a `node` (default: `LocalNode`), and `_mesh_and_solve` submits a `SolveTask` to
it instead of calling `solve_cases`. [Meshing the exact geometry](fem-from-brep.md) changes the steps before
this seam, not the seam.

**Errors.** The runner reacts to their types: `SolverTimeoutError` and `SolverMemoryError` on the fine mesh
keep the coarse results, `DeckError` and `SolverMissingError` stop at once, and a `RuntimeError` that says
"CalculiX failed" makes it mesh again. `SolveTask` lists these (§4.3).

### 7.2 What it packs

`input/request.pkl.gz` is the task itself, and `output/response.pkl.gz` the `Solved`, with the files of
CalculiX that the runner reads or keeps. Of the `seed` only what the contact search reads is packed: its
mesh, regions and contact, not its stresses.

**Format:** a task carries `Region` objects and numpy arrays; JSON codecs for all of it are a lot of code
for little gain while both ends run the same cadder. Proposal: pickle and gzip, loaded only after the
signature and cadder's version (with the wheel's hash) are checked. It is private to `SolveTask`, so
another format can replace it, and another task needn't use it (Q1).

### 7.3 What it needs

**Environment.** cadder's full dependencies would bring VTK (a 140 MB wheel), build123d and the PDF
writers, which the solve doesn't use. The task lists only what importing `cadder.fem.solve` needs:
numpy, manifold3d, ocpsvg, svgelements and OpenCASCADE (`cadquery-ocp-novtk`, a 67 MB wheel, about
240 MB installed), and py-rattler for CalculiX. All have Linux x86-64 wheels for Python 3.14. A test
imports the worker's entry point and fails if it loads a package that isn't on the list. OpenCASCADE is
there only because `cadder.part` and `cadder.regions` import `cadder.cad`; if phase 0 shows that it matters,
the solver is made importable without it.

**Memory** starts from the estimate that the local memory pool uses (C14, `solve_memory_gb`), which follows
the mesh's shape and joints and not only its size: about 3 GB for a part of 100k nodes, and 14 to 31 GB for
bonded checks of 800k ([measured](../design/fem.md#several-checks-at-once)). A quarter of the machine is
kept for Python, the mesh and the files. The estimate can be off
([#45](https://github.com/shevron/cadder/issues/45)). The pool also works on the node: the worker sets
`CADDER_FEM_MEMORY_GB` to the other three quarters, because the default is a share of the memory that the
operating system reports, which need not be the container's. The pool then decides how many load cases are
solved at once, as it does locally. A solve on another machine leases nothing from the local pool.

**Cores** follow the load cases that can run in parallel (`MAX_THREADS = 8`) and the solver's scaling: the
stock CalculiX (conda-forge's, with the SPOOLES solver) scales only to a few threads. What a big model runs
out of first is memory.

**Both are calibrated from data.** Every run returns `stats.json` and the ledger stores it next to the mesh
size; local runs record the same in `result.json`. After a few runs the estimate uses a fit to the user's
own history. Running out of memory is reported as such, with the next larger machine suggested, and never
retried silently.

**GPU: deferred, not excluded.** CalculiX can use the PaStiX solver, optionally with CUDA, but only
in a custom build. The claims are up to 8× on the solver and 4× overall, measured against MKL
Pardiso, not SPOOLES ([CalculiX](https://www.dhondt.de/)); a TUM thesis measured a 4.4× average
with some decks gaining nothing ([thesis](https://mediatum.ub.tum.de/doc/1575696/1575696.pdf));
users report no noticeable CUDA gain below about 300k nodes and a need for strong double
precision ([forum](https://calculix.discourse.group/t/calculix-with-pastix-and-cuda/2502)). Our
meshes (84k tets, about 120k nodes) are below that, and it means a CUDA image to maintain. So: **no GPU
now**, but the environment names where CalculiX comes from (conda-forge by default, else an archive or
image of the user's), and the result records which build solved. Phase 0 measures a CPU-only PaStiX build
against SPOOLES, since part of the reported gain does not need a GPU. GPU is revisited only if that scales
much better, or models above roughly 500k nodes appear. Any other solver must reproduce the recorded
verdicts on the fixture and one real part before use.

## 8. Choosing a node

### 8.1 Settings

Settings can be made for the user, for a project, and for a task. There are two files of the same form: the
user's `~/.config/cadder/compute.toml`, and `[tool.cadder.compute]` in the project's `pyproject.toml`, which is
committed and has no secrets.

```toml
# ~/.config/cadder/compute.toml: the user's, for every project
node = "local"                   # a node's name, "ask" or "auto"; "local" unless the user opts in
min_local_seconds = 120          # a task estimated to be done locally sooner than this stays local
usd_per_hour_saved = 5           # "auto": what it is worth to have a result an hour earlier (§8.3)
max_attempts = 2                 # runs of a task whose machine is lost: 1 for no retry (§10.2)

[nodes.gcp]                      # "gcp" is the user's name for it; "local" always exists
backend = "google-cloud-run"
project = "my-gcp-project"       # this and the rest: the backend's own settings
region  = "us-central1"
bucket  = "my-gcp-project-cadder-tmp"

[limits]                         # §6: all runs together
max_job_seconds = 3600
max_seconds_per_month = 36000
max_parallel_jobs = 8

[projects.gearbox]               # the user's own settings for one project, not committed
node = "auto"
```

```toml
# pyproject.toml of the project "gearbox"
[tool.cadder.compute]
timeout_seconds = 900            # the timeout of a run

[tool.cadder.compute.limits]     # this project's runs
max_seconds_per_month = 10000

[tool.cadder.compute.tasks."fem.solve:housing"]   # one check; "fem.solve" alone: all solves
timeout_seconds = 3600           # it is a large one
memory_gb = 20                   # instead of the estimate, which is too low for it
nodes = ["gcp"]                  # the only nodes it may run on
```

**For a setting, the closest one wins.** From the weakest to the strongest: cadder's default, the user's file,
the project's file, `[projects.NAME]` in the user's file, the environment (`CADDER_COMPUTE_NODE`, …), the
command line. Within a file, a named task goes before its kind, and that before the general value.

**Two things are not settings in this sense: they restrict, and all of them hold.**

- **Limits** (§6).
- **`nodes`**, the nodes a task may run on; without it, all. A project whose data must not leave the computer
  says `nodes = ["local"]`, and then neither `auto` nor `--node gcp` sends it away: a node that isn't in the
  list is refused, with the file that says so.

| can be set for a task | |
|---|---|
| where | `node`, `nodes`, `min_local_seconds`, `usd_per_hour_saved` |
| how | `timeout_seconds` (without it, the smallest `max_job_seconds` that applies), `max_attempts`, `memory_gb`, and `machine` for a node (`nodes.gcp.machine = "8c32g"`) |
| how much | `limits` |

**These settings aren't in the FEM spec.** A `FemSpec` says what is checked, and its hash decides whether a
verdict is out of date. Where and how long a solve runs doesn't change what it finds, so moving a check to
another node must not make its verdict stale.

**Many levels need a way to see the result.** `cadder compute config` prints every value that applies, for the
project or for one task, with the file and table it comes from, and every limit with what is left of it. A
setting that cadder doesn't know is an error, not ignored, and so is a task's table whose kind doesn't exist.

### 8.2 Commands

```
cadder fem NAME --node local|<name>|ask|auto   (default: compute.node, which defaults to local)
cadder fem NAME --estimate                     mesh, print every node's offer and the choice, stop
cadder compute setup|doctor|selftest <name>    prepare a node; check it; run a trivial task on it
cadder compute status|usage|clean [<name>]     what is running; spent and left of each limit; remove leftovers
cadder compute config [<task>]                 the settings and limits that apply, and where each comes from
```

After meshing, `--estimate` (and `ask`) prints:

```
x_motor_mount   mesh 84 000 tets, 3 load cases, push-only supports (about 12 solves)
  local   about 4 min, starts now  (this machine's history: 29 s per 10 000 tets)
  gcp     4 vCPU / 16 GiB, start 60 s + solve about 90 s + transfer 10 s: about 2.7 min, $0.02
          worst case 15 min (timeout), $0.09;  limits: this project's month 14 of 167 min used, OK
  → run on gcp? [y/N]
```

(The times are made up; the costs follow from them and the rates in §9.)

- **Time:** local from the machine's own history, elsewhere from §7.3's calibration. Shown as a range.
  Before there is history, it comes from the tet count and load cases with a conservative default.
- **Cost:** from the backend's **price table**, which is dated and can be overridden in the settings. The
  output says "estimate". The provider's billing API is *not* queried: it needs more permissions, and the
  number would still be a forecast.
- **Threshold.** Below `min_local_seconds` the other nodes are not asked: `--node gcp` refuses with the
  estimate and the reason; `--force-node` overrides it (to try a node out).
- **`ask`** shows the offers and recommends the one that `auto` would take. It prompts only on a terminal,
  and only above the threshold; without a terminal it runs locally.
- **`auto`** (opt-in) takes the best offer (§8.3), and prints the offers and the reason.
- With `node = "local"` the code of the other nodes is not even imported.

**Parallel use.** `cadder fem A B C` checks its parts one after another, on any node. Many at once
is what `cadder fem --stale` and `--changed-since REV` are for: they start one `cadder fem NAME` per
check and pass their options on, so with `--node gcp` every check meshes locally and sends its own
solve. Runs of the same part are independent too.

- **Limits.** Each check asks the guard when its mesh is ready, under the ledger's lock (§6), so together
  they can't cross a limit. A refused check ends with the reason, the others go on, and the summary
  at the end names the refused ones.
- **`auto`** spreads the checks: the first ones fill the local machine, and the others go where they are done
  sooner, as long as that is worth its price.
- **`ask`** can't prompt from checks that run side by side with their output in log files. With
  `--stale` or `--changed-since` it runs them locally, as without a terminal, and says so once.

### 8.3 How the dispatcher decides

1. **Local first.** It asks the local node. If the task would be done within `min_local_seconds`, waiting
   included, it stays there, and no other node is asked.
2. **Filter.** It asks the others that the task may run on (`nodes`, §8.1), and drops those that refuse.
   If all refuse, the check can't be run, and the message has every reason.
3. **Score.** Each offer's score is its price plus what the wait is worth, and the lowest one wins:

   `score = cost_usd + usd_per_hour_saved × (wait_s + overhead_s + run_s) / 3600`

   With equal scores the task stays local.

So one number, in terms a user can judge, says when paying is justified: `usd_per_hour_saved`. At 0 a task
leaves the computer only if it can't run there; the higher it is, the more speed counts. With 5:

| task | local | gcp | choice |
|---|---|---|---|
| takes 90 s, nothing queued | 90 s | not asked | local: under the threshold |
| takes 3 min, nothing queued | 3 min: **0.25** | 2.9 min, $0.02: 0.26 | local: 6 seconds aren't worth 2 cents |
| the same, behind 9 min of other checks | 12 min: 1.00 | 2.9 min, $0.02: **0.26** | gcp |
| needs more memory than the computer has | refuses | 10 min on 8 vCPU / 32 GiB, $0.12: **0.96** | gcp: the only one that can |

- **The limits stand above the rule.** A run that would cross one is refused (§6), however good its score.
- **A named node stands above it too:** `--node gcp` is for keeping the computer free, which the score
  doesn't count.
- **Estimates are wrong at first.** The score uses the middle of the range. An error costs some waiting or
  some cents, never more than the limits allow, and each run improves the next estimate (§7.3).
- **After a failed run** the dispatcher decides again only in the cases of §10.2.

## 9. The first cloud backend: Google Cloud

Everything specific to Google is in this section, and in one module, `cadder.compute.google`, with an extra
of its own (`gcp`: `google-auth`; the services are called over REST). Its two backends share credentials,
the bucket, the service account, the upload and the mount. They differ in how a run is launched and read.

**Cloud Run first, Batch second.** Both keep the promises of §5. Cost does not separate them (an 8 vCPU / 32
GiB run of 5 minutes is about $0.06 on Cloud Run, and Spot saves cents on minutes of compute), and extra
cores do not help SPOOLES. Cloud Run has less to set up and starts faster: Batch adds the start of a VM
(tens of seconds to minutes), network and quota. What Cloud Run can't do is more than 32 GiB without a GPU,
or a GPU with strong double precision. So Batch is for the models that outgrow it, and the memory estimate
says which ones, and phase 0 checks it.

| | Cloud Run jobs | Batch (later) |
|---|---|---|
| machine | up to 8 vCPU / 32 GiB, up to 7 days ([limits](https://docs.cloud.google.com/run/quotas)) | any machine type |
| launch | an execution of a job made by `setup`, with overrides ([docs](https://docs.cloud.google.com/run/docs/execute/jobs)) | a new job |
| the folder | the bucket as a [volume](https://docs.cloud.google.com/run/docs/configuring/jobs/cloud-storage-volume-mounts) | the bucket as a [volume](https://docs.cloud.google.com/batch/docs/create-run-job-storage) |
| timeout | the task timeout | `maxRunDuration` |
| `used` | execution records | job records |

**The folder is a mounted bucket.** `upload` puts it under `gs://BUCKET/runs/RUNID/`, and the container
sees the bucket as a directory, so the worker needs no code for Cloud Storage and no token. What to watch:

- The mount is not a full file system, and a file written to it is held in memory until it is uploaded. So
  the worker computes on a local disk and only copies whole files from and to the mount.
- A job mounts the whole bucket, so a run can read the folders of others. All are the same user's, and the
  worker runs only code that the user's cadder sent. The bucket is used for nothing else.

If phase 0 finds the mount too slow or unreliable, the first script downloads the folder with the Cloud
Storage API instead. Nothing above the backend changes.

**Local disk.** The container's own file system is
[in memory](https://docs.cloud.google.com/run/docs/container-contract), so installed packages and
CalculiX's files would take memory from the solver. Cloud Run jobs can have an
[ephemeral disk](https://docs.cloud.google.com/run/docs/configuring/jobs/ephemeral-disk) instead: 10 GiB per
run and 100 GiB per region without asking for quota, for about $0.0001 per GiB and hour. The worker uses
it for both. The price is reliability: Cloud Run
[moves](https://docs.cloud.google.com/run/docs/configuring/task-timeout) a running job to another host during
maintenance, but not one with such a disk. So a long run can lose its machine (§10).

**How a run ended.** An execution's record says whether it was `CANCELLED` or `DELETED`, or ended with an error
([reasons](https://docs.cloud.google.com/run/docs/reference/rest/v2/Condition)). Batch has
[exit codes](https://docs.cloud.google.com/batch/docs/troubleshooting) for a preempted, silent or rebooted
machine (50001 to 50003) and for the timeout (50005). What Cloud Run reports for a timeout, a lost machine and
exhausted memory is less clear from its documentation, so phase 0 provokes each and writes it down.

**Setup.** Credentials are **Application Default Credentials** (`gcloud auth application-default login`, or
a service-account key in `GOOGLE_APPLICATION_CREDENTIALS`); cadder stores no secrets. `cadder compute setup`
is idempotent and **prints what it will create and asks before doing it** (`--dry-run` prints the
equivalent `gcloud` commands; `--yes` for scripts):

- the **bucket**, in the run's region (no egress charges): uniform access, no public access, no soft delete
  (otherwise deleted objects are kept, and billed, for 7 days) and a **lifecycle rule deleting objects after
  1 day**;
- a **service account** `cadder-worker`, with object access on that bucket only;
- one **job** per machine size, `cadder-worker-4c16g` (a typical bracket) and `cadder-worker-8c32g` (fine
  meshes, bonded checks, many cases). With a quarter kept free (§7.3), a CalculiX run may take 12 GB in the first
  and 24 GB in the second: by the measured meshes, about 300k nodes of a solid part, and most bonded checks up to
  900k. A job *definition* costs nothing when idle;
  the run id, key and timeout come with each execution. Cloud Run's own retries (3 by default) are off (§10.2).

`doctor` checks the extra, credentials, project and region, enabled APIs (`run`, `storage`), the user's
permissions (run the jobs with overrides, act as the service account, use the bucket), bucket and jobs, and
the CPU and disk quota, and lists the minimum roles.

**Image:** a public Python image, from Google's mirror (`mirror.gcr.io/library/python:3.14-slim`, x86-64),
because Cloud Run pulls Docker Hub's slowly and rate-limited. It can be changed. An image with the
environment baked in would cut the start to a few seconds; it is an optimization, never required, and
unlikely to be needed since only runs of minutes leave the computer (phase 6), unless phase 0 finds a start
of minutes.

**Records.** `used` reads the start and end of each execution of the `cadder-worker-*` jobs. The names of
cadder's project and task go with each execution as environment variables, so its record has them, and the
limits of a project or task (§6) hold on every computer the user works on. **So the cleanup keeps them**
(§10): deleting one would hand its time back to the budget. Cloud Run keeps the last 1 000 completed
executions of a job, and no fewer than those of the last seven days
([source](https://docs.cloud.google.com/run/docs/execute/jobs)); beyond that the ledger counts (§6).

**Prices:** $0.000018 per vCPU-second and $0.000002 per GiB-second in Tier 1 regions, at least one minute
per run, with 240 000 vCPU-seconds and 450 000 GiB-seconds free per month
([source](https://cloud.google.com/run/pricing), read 2026-12-22). Storage and network for a few MB for
under a day are rounded to zero, and the output says so.

## 10. Failures, retries and cleanup

Three parts, each with its own question:

- **The node finds out what happened.** Only it knows its provider or connection. It returns the result, or
  raises the computation's own error or a `NodeError` with the cause.
- **The dispatcher decides whether to try again, and where.** It is the only place that does: not the node, not
  the provider, not the FEM runner.
- **The caller** (the FEM runner) reacts to the computation's errors as it does today (§7.1), and sees a
  `NodeError` only when the dispatcher has given up.

### 10.1 What can happen, and how it is noticed

Two sources say how a run went: the **folder** and the **provider's record**. The folder comes first: a
complete, signed output is a result, even if the machine was stopped a moment later. Without one, the record
says why.

| what happened | how it is noticed | what follows |
|---|---|---|
| the computation failed (a solver error) | a signed `error.json` | raised with its type. Never retried: the same input gives the same error |
| **the machine was lost:** maintenance, a crash, a reboot, a preempted Spot machine | the run has ended before its timeout, with no signed output, and nobody stopped it | **tried once more** (§10.2) |
| **somebody stopped or deleted it,** in the provider's console or with its tools | the record says so | not retried: it was meant. The message says that it was stopped from outside |
| it reached its timeout | the record, or the time it ran | not retried: it would take as long again. The message names the setting |
| it ran out of memory | the record, or the worker's `stats.json` | not retried: the message suggests the next larger machine. If the provider doesn't tell this from a lost machine, it counts as lost, and the message after the second time names both |
| it couldn't start: no quota or permission, no image, a failed installation | `launch` fails, or an `error.json` of the first script | not retried there. The node refuses tasks for 10 minutes, with that reason, so that 20 checks don't each pay to find it out |
| the output is damaged | its signature or a digest is wrong | downloaded once more, then an error |
| **the provider can't be reached:** the network is down, or the computer was asleep | `poll` fails | **not a failure:** see below |

**A run that can't be reached is not a run that failed.** It goes on without us, and its result waits in the
folder. So the node keeps asking, less and less often, and says so in the log. It gives up only when the run
must have ended: at its launch plus its timeout plus some margin. Closing the laptop's lid during a run is
therefore harmless. A second run is never started while the first one's state is unknown: both would be paid.

**The same holds for a launch without an answer.** Before trying again, the node looks for the run's id among
the provider's runs.

**A machine that is told to stop** gets a signal first (10 seconds before, on Cloud Run). The worker then stops
the solver and writes an `error.json` that says so. That is a hint for the log; it can't know the reason, and a
crash gives no signal, so nothing depends on it.

### 10.2 Retries

**Only a lost machine is worth a retry (decided):** it is the one failure that says nothing about the task and is
unlikely to happen again. A task is plain data and changes nothing outside its folder, so running it twice is
safe.

- **Once** (`max_attempts = 2`). A second loss in a row is more likely a cause we don't see, such as memory.
- **A retry is a new run:** its own id, folder and key, so that a late first run can't touch the second's
  output. It passes the guard (§6) like any other, and the first one's time stays counted. If a limit is in
  the way, the error says both.
- **The dispatcher asks for offers again.** With `auto` the retry can go to another node, the local one
  included, since the user left the choice to cadder. So can a task whose node couldn't start it: nothing has
  run yet. With a named node it stays there, and only `--fallback-local` allows the local one.
- **The provider's own retries are off.** The guard counts a run's timeout once, and a provider would apply it
  to each attempt.
- **It starts from the beginning.** Continuing a contact search from its last pass is possible in principle, but
  not worth its complexity for runs of minutes. It would be the next step if runs of hours get lost.

**Nothing is silent.** The log has a line for each attempt, and the report lists them with their node, time and
end. What the check then says depends on whether the failure tells something about the part:

- **Out of time or memory:** as after the same failure locally. On the fine mesh the coarse results are kept
  and the verdict is INCONCLUSIVE.
- **Anything else** (lost, stopped, not started): the check could not be run. It is INCONCLUSIVE with the reason
  and the tail of the log, but **no verdict is recorded**, so `--stale` takes it up again. Coarse results stay in
  the check's folder to look at.

### 10.3 Machines that cadder doesn't manage

A `RemoteNode` (later) has no provider that keeps the promises of §5, so its worker has to:

- it runs detached from the connection, so a dropped one doesn't end it, and a new one finds its folder;
- it gets the deadline with the launch and stops itself;
- it touches a file in the folder every half minute. That is how the node tells a slow run from a dead one, once
  it can reach the machine again.

A machine that stays unreachable until the deadline counts as lost. The rules above are the same.

### 10.4 Cleanup

- **After a run,** however it ended: the worker deletes the inputs once it has copied them, and the node deletes
  the run's folder once it has the result or has given up. The machine is gone when the worker exits. What
  `setup` made remains and costs nothing. So do the provider's records, which hold times and settings but no
  model data.
- **Ctrl-C or a crash of cadder:** leaving the `Run` cancels it and cleans up. If the provider can't be reached
  then, or cadder is killed outright, the run stops at its timeout and its data is removed within a day (§5);
  its time stays reserved in the ledger until then. `cadder compute clean` sweeps what is left, and records from
  before the current month, and lists what it removed.
- **Records:** the report says where the solve ran (node, machine, seconds, cadder and CalculiX
  versions); `fem/verdicts.toml` is unchanged in format, because the same check was done.

## 11. Build or reuse

**Is there an open source system that already does this?** Many run tasks on other machines. These were
compared on 2026-12-22, from their documentation, source and package metadata; none was tried out.

| system | what it is | why not as cadder's base |
|---|---|---|
| [SmartJob](https://github.com/fabien-marty/smartjob) | the closest: a thin Python library with Cloud Run jobs, Batch, Vertex AI and local Docker behind one interface, with the bucket mounted as a folder | essentially one person's project, at version 0.0.34; it pins `google-cloud-batch` below 0.18 (now 0.22) and needs the Vertex AI, Compute and Docker packages; no cleanup of runs; Google only |
| [dsub](https://github.com/DataBiosphere/dsub) | command-line batch runs on Google Batch or local Docker; files in and out by path; active | no Cloud Run; needs Docker for local runs; 19 dependencies |
| [Lithops](https://github.com/lithops-cloud/lithops) | Python functions on many clouds' serverless services, and locally; active | uses Cloud Run *services*, at most 60 minutes per call; builds an image and stores it in the user's registry |
| [SkyPilot](https://github.com/skypilot-org/skypilot), [dstack](https://github.com/dstackai/dstack) | one interface to VMs of many clouds and Kubernetes; large and active; made for GPU and AI work | no Cloud Run; a server process on the user's side; idle machines are stopped by a timer; 42 and 21 dependencies |
| [Prefect](https://github.com/PrefectHQ/prefect), [Covalent](https://github.com/AgnostiqHQ/covalent) | workflow systems with cloud executors; Prefect's runs Cloud Run jobs | a server and a worker to run; 57 dependencies for Prefect; Covalent's Batch plug-in was last released in January 2024 |
| [Snakemake](https://github.com/snakemake/snakemake), [Nextflow](https://github.com/nextflow-io/nextflow) | workflow engines with Batch executors | the check would become a workflow in their language |
| [Dask](https://github.com/dask/dask), [Ray](https://github.com/ray-project/ray), [Parsl](https://github.com/Parsl/parsl) | many small Python calls on a cluster of workers | the opposite shape: cadder has a few long runs; the cluster has to be started, kept and stopped |
| [Funnel](https://github.com/calypr/funnel) (GA4GH TES) | a server that runs tasks given in a standard format | a server to run; but the standard is a candidate for `RemoteNode` |

**Recommendation: build the thin layer, and reuse ideas and libraries, not a system.**

- **What cadder needs most, none of them has:** limits that are checked before a launch against the
  worst case (§6). The estimate, the errors' types and the cleanup would be cadder's own code on top of any
  of them.
- **What they would save is small:** upload a folder, start a run, poll it, download a folder. For one
  provider that is a few REST calls.
- **What they would cost is not:** a server or a pile of dependencies in an optional extra, or a small
  project that cadder would end up maintaining.

What is taken over: the folder as the unit (§4), the bucket as a mount (SmartJob), and a file's digest in
the manifest (Bazel).

**This isn't final for later providers.** The layers let a system become a *backend* or a *node* without a
change to tasks: dsub for Batch, SkyPilot for VMs of many clouds, a TES client for a shared server.
Before phase 6 or a second provider, that is weighed again.

## 12. Open questions

1. **Pickle for `SolveTask`, or JSON codecs?** Pickle is cheap now and safe enough behind the signature;
   JSON is slower to write, easier to audit and version. *Recommend pickle, private to the task.*
2. **Is a folder the right unit of packaging?** *Recommend yes (§4): it is what the systems compared there
   agree on, and a blob or a URL can be made from it, but not the reverse without knowing the task.*
3. **Limits in time or cost?** Time is what was asked, cost needs a price table that goes stale.
   *Recommend time as the enforced limit, cost as optional.*
4. **One Cloud Run job per machine size** (cheap, parallel, `setup` creates two) **or a job
   per run** (create and delete each time: more calls, slower, no leftover definitions)?
   *Recommend one per size.*
5. **Names:** `cadder.compute`, `--node`, `cadder compute …`. Acceptable?
6. ~~**Threshold default**~~ — *decided: 120 s of estimated local time (the owner, 2026-12-06).*
7. ~~**Where do the user's limits live?**~~ — *decided: nodes, limits and the other settings can be set for the
   user, a project and a task, and a project's limits can only tighten the user's, never raise them (the
   owner, 2026-12-22).*
8. ~~**Does the 120 s threshold count the wait** in the local queue?~~ — *decided: yes (the owner,
   2026-12-22).*
9. **What is an hour worth** by default (`usd_per_hour_saved`)? It only matters with `auto`. For comparison,
   an hour on 8 vCPU / 32 GiB costs about $0.75. *Recommend 5.*
10. ~~**One retry after a lost machine, and none after anything else** (§10.2)?~~ — *decided: yes (the owner,
    2026-12-22).*

Left for later on purpose: `RemoteNode`'s protocol, and any choice of node beyond §8.3 (labels, priorities).

## 13. Proposed decision

It gets the next free ID in the [decision log](../decisions.md) when it is accepted.

> **Heavy computation can be offloaded, optionally and within limits.** A `ComputationTask` is plain data
> that says what to compute; a `ComputationNode` runs it: this computer, or machines in the user's own
> cloud account that cadder starts and cleans up. With several nodes a dispatcher in the same process asks
> each for an offer (time and price) and weighs them by the user's rule; there is no scheduling service. A
> task packs itself into a folder and the node decides how the folder travels, so neither knows the other.
> Nothing leaves the computer unless a command asks for it. Time limits are checked before a launch
> against the provider's own records and the run's worst-case timeout, which the provider enforces.
> Settings and limits can be made for the user, a project and a task: the closest setting wins, but all
> limits hold. A run whose machine was lost is tried once more, as a new run under the same limits; no
> other failure is retried, and a run that can't be reached isn't taken for a failed one. The first task
> is the FEM solve (`solve_cases`); meshing, judging and pictures stay local. The first cloud backend is
> Google Cloud Run.

## 14. Plan

| phase | what | done when |
|---|---|---|
| 0 | **Spike, by hand** (no cadder code; it also cancels, deletes, starves and times out a run, §9): a Cloud Run job on `python:3.14-slim`, with the bucket mounted and an ephemeral disk, that installs the environment (§7.3) and solves a saved `.inp` of the largest real part on 1/2/4/8 vCPU; also a PaStiX-CPU build of CalculiX against SPOOLES on the same deck | the start's time, scaling, memory against the estimate, price, the speed of mount and disk, the PaStiX gain and the difference from the local results are measured; the machine sizes, the first backend (Cloud Run or Batch) and mount or download are settled, and the threshold is confirmed or brought back to the owner |
| 1 | **Tasks and the local node:** `ComputationTask`, `ComputationNode` with its offers, `LocalNode`, the package, the worker; `SolveTask` and `RunOptions.node` | FEM checks run through `LocalNode` with unchanged results and time; the fixture part gives an equal `Solved` through the package and a worker process; a changed file, a wrong signature and another version are refused |
| 2 | **The cloud node and the dispatcher, without a cloud:** `CloudNode`, `CloudBackend`, limits, ledger, the settings at their levels and `cadder compute config`; `Dispatcher`, the expected times in the memory pool; a fake backend for tests | tests of the settings (which one wins, limits of several levels at once), of the guard (spent, reserved, worst case, races), of each row of §10.1 (the fake backend can fail in all these ways), of the retry and the cleanup, with Ctrl-C and a killed client, and of the choice: the table of §8.3, and many processes that start at once spread over two nodes |
| 3 | **Google Cloud Run:** `cadder.compute.google`, the `gcp` extra, `cadder compute …` | the REST layer is tested against a fake HTTP server; `selftest` passes on the owner's account |
| 4 | **FEM on it:** `--node` with `ask` and `auto`, `--estimate`, calibration | `--stale` with `auto` on a real project uses both nodes and is done sooner than locally; real parts checked in the cloud, one of them with push-only supports: same verdicts, and criteria as close as phase 0 says to expect |
| 5 | `docs/design/compute.md` and its row in the design index, [`design/fem.md`](../design/fem.md), [`guide/fem.md`](../guide/fem.md) (Running a check), the reference (`make cli-reference`, environment variables, API pages), `cadder-project` skill and `fem-analyst` text, the decision (§13) in [`decisions.md`](../decisions.md) | docs and `make check test` green |
| 6 | optional: the Batch backend (memory, GPU, Spot), a custom CalculiX build, a baked image; other providers; `RemoteNode` | when phase 0 or real use shows the need; Batch once models outgrow 32 GiB |

Phase 1 is worth having by itself: it needs no cloud, and shows whether the task and the package are right
before anything is built on them.

When phase 5 is done this RFC becomes IMPLEMENTED and moves to `archive/`
([From proposal to design](README.md#from-proposal-to-design)); what is still wanted of phase 6 is
split into new RFCs.

Tests never touch a cloud: the only live test is the manual `cadder compute selftest`.
