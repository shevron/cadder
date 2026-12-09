# Contributing

How work is done on cadder and on CAD projects built on it, by humans and AI agents alike. A
project's own README adds its hard rules, design constraints and documentation layout, and may
tighten anything here; it does not repeat it. How code is written is in
[`CODING_STANDARDS.md`](CODING_STANDARDS.md).

**Contents:** 1 Working process · 2 Code and CAD changes · 3 FEM checks · 4 Measuring parts ·
5 Documentation · 6 Licensing

---

## 1. Working process

- Do **one task at a time** and check its "done when" criterion (a project keeps its tasks in
  its own status file; cadder in its GitHub issues).
- Before designing around an unknown dimension or fact, **measure or check it** instead of
  guessing (§4). Mark any assumed value clearly as `ASSUMED` in code and as *assumed* in docs.
- **Don't silently change a decision.** cadder's decisions are in
  [`docs/decisions.md`](docs/decisions.md), a project's in its own log. To change one, propose
  it, explain the trade-off, and update the log once it is agreed.
- When comparing options, give a short table of trade-offs and a recommendation.
- When a change to cadder comes out of work on a project, make it generic first (§2), commit
  it in the cadder repository with its test, then use it in the project.

## 2. Code and CAD changes

Follow [`CODING_STANDARDS.md`](CODING_STANDARDS.md) for every change.

**cadder itself:** `make check` and `make test` pass (they run on the fixture project). A new
building block gets a test and a line in the README's table. Check that the projects you
develop with still pass (`make check test` there; they install cadder editable).

**Before handing over a CAD change in a project:**
- `make check` and `make test` pass; `cadder stl` regenerates the STLs and `cadder render` the
  renders (needs the PythonSCAD app).
- If geometry changed on purpose, review the STLs and renders, and **look at the change from all
  sides**: `cadder render --inspect NAMES` (rear, side and top views as well as the normal one)
  and open the PNGs. Passing tests don't catch features that look wrong.
- `cadder diff` shows what changed between revisions; changes you didn't intend show up there.
- **FEM check** for structural parts (§3).

## 3. FEM checks

Structural printed parts are checked by FEM against their planned loads and allowed deflections
(method: [`docs/fem.md`](docs/fem.md); a project describes its own modeling choices in its notes,
`Project.notes["fem"]`).

- **When:** a new structural part, or a significant change to one: anything that affects the load
  path (thickness, ribs, holes, fillets, material, print profile or orientation), or its FEM spec.
- **Define the part as a `PrintedPart`** (registered in the project's parts registry): print
  profile and material, build direction, the geometry in its model frame (`builder`) and the
  `print_pose` that turns it onto the bed, the analysis frame (`frame="installed"` for loads stated
  in the model frame), load cases, supports and displacement limits. Mark every assumed number
  `assumed` and give its `source`. New assumed values and changed limits are decisions: propose
  them to the project's owner (§1).
- **The author doesn't judge their own design (C6):** ask the **`cadder:fem-analyst`** sub-agent
  (from cadder's Claude Code plugin, see the README) with the part names and what changed. It runs
  `cadder fem NAME --viz` (or `cadder fem --stale` for several), looks at the pictures of the parts
  that need it and returns a verdict, an interpretation and suggested changes. It never edits CAD or specs, and the answer is never adjusted to make a part
  pass: loads, limits and safety factors change only with the owner's agreement. Start a fresh
  sub-agent for each design iteration; the report already compares with the previous run.
- **Several parts: one analyst per change, not one per part.** Give `cadder:fem-analyst` all the parts
  the change touched (about 6 at most) in one prompt: it returns one report with a short section per
  part, instead of N prompts, reports and read-backs. It runs `cadder fem --stale` (or `--changed-since
  REV`), which checks every part that needs it in parallel, one process each, gated by the
  machine-wide memory pool; not one `cadder fem A B C` that runs them in turn. The runs stay independent and each records its verdict safely (`docs/fem.md`,
  Several parts).
- **Design for the check, don't iterate on it.** Hand-check the load path first; change what the
  governing criterion names; compare 3-5 variants of a dimension in one coarse sweep and make
  one official check; after two official rounds with the same governing criterion and no
  improvement, report the options to the owner instead of a third round; finish one part per
  session. The `cadder-project` skill has the detail ("Designing a part that must pass FEM").
- **A modeling limit is not a design task.** When cadder's model is too crude for a part (a
  support, a contact, a material, a mesh), write the problem down, work around it in the design
  or mark the part blocked, and do the solver change in its own session in this repository,
  with its own tests and commit. Never mix it into a design session, and never start one with
  uncommitted cadder edits.
- **Long jobs run in the background and are waited for, not polled** (no `sleep` loops, no
  "still running" turns); several parts are dispatched together and waited for once.
- **After the check:** record the verdict with the task; `fem/verdicts.toml` is updated by the
  tool and committed. A FAIL is reported with the sub-agent's interpretation and the options
  (design change, different orientation or profile, changed assumption); it is not silently
  worked around. `cadder fem-status` lists stale verdicts.

## 4. Measuring parts

Ask for **caliper readings** (C7). Photos are only for flat hole patterns and positions on one
flat face ([`docs/photo.md`](docs/photo.md)): one top-down photo on the printed target, measured
with `cadder photo`. Photo estimates are *assumed* until checked with a caliper. Record measured
values with where and when they were measured.

## 5. Documentation

- A README holds what rarely changes; anything tied to the progress of the work goes in a status
  file or issues. Prefer tables for comparisons and decisions.
- Longer research, procedures and results go in `docs/<topic>.md`, linked from the README.
- Don't store vendor datasheets or drawings in a repository (copyright); record the values for
  the specific parts used and note where they came from.
- cadder's docs are generic: a project's examples, decisions and data belong in the project.
  cadder's docs may name a project as an example user, never depend on it.

## 6. Licensing

Contributions are accepted under the license that covers the files they change (all of cadder:
LGPL-3.0-or-later, C8). Don't add third-party code or models without checking that their license
is compatible. No license headers in source files.
