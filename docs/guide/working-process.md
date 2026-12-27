# Working process

How work is done on a CAD project built on cadder, by people and AI agents alike. A project's own README
adds its hard rules, design constraints and documentation layout, and may tighten anything here; it does
not repeat it. How code is written is in the [coding standards](../../CODING_STANDARDS.md). Work on cadder
itself is described in [`CONTRIBUTING.md`](../../CONTRIBUTING.md).

## Principles

- Do **one task at a time** and check its "done when" criterion. A project keeps its tasks in its own
  status file.
- Before designing around an unknown dimension or fact, **measure or check it** instead of guessing
  ([Measuring parts](#measuring-parts)). Mark any assumed value clearly as `ASSUMED` in code and as
  *assumed* in docs.
- **Don't silently change a decision** in the project's decision log. To change one, propose it, explain
  the trade-off, and update the log once it is agreed.
- When comparing options, give a short table of trade-offs and a recommendation.
- When the work needs a change to cadder, make it generic first, commit it in the cadder repository with
  its test, then use it in the project.

## Before handing over a change

- `make check` and `make test` pass; `cadder stl` regenerates the STLs and `cadder render` the renders.
- If geometry changed on purpose, review the STLs and renders, and **look at the change from all sides**:
  `cadder render --inspect NAMES` (rear, side and top views as well as the normal one) and open the PNGs.
  Passing tests don't catch features that look wrong. For a detail that is small on the whole part (a slot, a
  gap, the end of a bend), `cadder render NAME --at X,Y,Z --size 20` cuts out the 20 mm cube round that point of
  the model frame and draws it from every side.
- [`cadder diff`](diff.md) shows what changed between revisions; changes you didn't intend show up there.
- Structural parts have their [FEM check](#fem-checks).

## Design for making

A part that isn't there costs nothing to make, so before adding one, and in this order:

1. **Leave it out** if something beside it can do its job.
2. **Buy it** rather than make it, or make it from a bought part with one cut or hole. Check that the
   size is sold: a hardware class draws any size.
3. **Use the simplest process** the project's owner has or can order cheaply: a block machined from
   solid is the last resort.
4. **Use stock sizes,** and few of them: an odd thickness has to be milled.
5. **Make parts identical** where nothing is lost: one symmetric part instead of a left and a right one,
   one part instead of two that nearly match.
6. **Use few kinds of fasteners,** in standard lengths.

Safety, strength and the project's requirements come first. What is cheap depends on the owner, so
a project says it in a **design brief** (`docs/design-brief.md`, registered as `Project.notes["design"]`):
how many are made, the tools at hand, what can be ordered, the sources, and the priorities.

## Design review

The **`cadder:design-reviewer`** sub-agent (from cadder's [Claude Code plugin](project-setup.md#claude-code))
looks at a design with these principles and the brief, and returns at most five ranked suggestions (C16).
It is advice, not a gate.

- **When:** on a proposed design (a new mechanism or group of parts) **before it is modeled and
  FEM-checked**, when a change is cheap; and on the whole assembly at a milestone, at the latest
  before parts are made or ordered. Not after every change.
- **Then:** check its claims, and bring the ones worth it to the project's owner with a
  recommendation. Don't apply them unasked: a changed part needs its FEM check again.
- **Record a rejected suggestion** and its reason in the project's decision log, so the next review
  doesn't raise it again.

## Sheet metal parts

A part cut from sheet and bent is reviewed by the **`cadder:sheet-metal-expert`** sub-agent (C22): every new
or changed one, before its official FEM check and before it is handed over or made. Unlike the design review
it is a gate: it answers accept, changes required, reject, or needs input (a value is missing).

- **State the values once,** in the project's sheet-metal rules (`docs/sheet-metal.md`, registered as
  `Project.notes["sheet_metal"]`): material, thickness, inside bend radius, and what differs from the defaults
  and rules of thumb in the plugin's `claude/reference/sheet-metal.md`.
- **Iterate:** fix what it requires and send the changes to the same sub-agent. A disagreement left after three
  rounds goes to the project's owner.
- **The owner can overrule it;** record the exception and its reason in the decision log.

## FEM checks

Structural parts are checked by FEM against their planned loads and allowed deflections (method:
[FEM checks](fem.md); a project describes its own modeling choices in its notes, `Project.notes["fem"]`).

- **When:** a new structural part, or a significant change to one: anything that affects the load
  path (thickness, ribs, holes, fillets, material, print profile or orientation), or its FEM spec.
- **Define the part as a `PrintedPart`** (registered in the project's parts registry; a part that isn't
  printed is a `MaterialPart`): print profile and material, build direction, the geometry in its model
  frame (`builder`) and the `print_pose` that turns it onto the bed, the analysis frame
  (`frame="installed"` for loads stated in the model frame), load cases, supports and displacement limits.
  Mark every assumed number `assumed` and give its `source`. New assumed values and changed limits are
  decisions: propose them to the project's owner.
- **The author doesn't judge their own design (C6):** ask the **`cadder:fem-analyst`** sub-agent
  with the part names and what changed. It runs `cadder fem NAME --viz` (or `cadder fem --stale` for
  several), looks at the pictures of the parts that need it and returns a verdict, an interpretation and
  suggested changes. It never edits CAD or specs, and the answer is never adjusted to make a part
  pass: loads, limits and safety factors change only with the owner's agreement. Start a fresh
  sub-agent for each design iteration; the report already compares with the previous run.
- **Several parts: one analyst per change, not one per part.** Give `cadder:fem-analyst` all the parts
  the change touched (about 6 at most) in one prompt: it returns one report with a short section per
  part, instead of N prompts, reports and read-backs. It runs `cadder fem --stale` (or `--changed-since
  REV`), which checks every part that needs it in parallel, one process each, gated by the
  machine-wide memory pool; not one `cadder fem A B C` that runs them in turn. The runs stay independent
  and each records its verdict safely ([Running a check](fem.md#running-a-check), "Several parts").
- **Design for the check, don't iterate on it.** Hand-check the load path first; change what the
  governing criterion names; compare 3-5 variants of a dimension in one coarse sweep and make
  one official check; after two official rounds with the same governing criterion and no
  improvement, report the options to the owner instead of a third round; finish one part per
  session. The `cadder-project` skill has the detail ("Designing a part that must pass FEM").
- **A modeling limit is not a design task.** When cadder's model is too crude for a part (a
  support, a contact, a material, a mesh), write the problem down, work around it in the design
  or mark the part blocked, and do the solver change in its own session in the cadder repository,
  with its own tests and commit. Never mix it into a design session, and never start one with
  uncommitted cadder edits.
- **Long jobs run in the background and are waited for, not polled** (no `sleep` loops, no
  "still running" turns); several parts are dispatched together and waited for once.
- **After the check:** record the verdict with the task; `fem/verdicts.toml` is updated by the
  tool and committed. A FAIL is reported with the sub-agent's interpretation and the options
  (design change, different orientation or profile, changed assumption); it is not silently
  worked around. `cadder fem-status` lists stale verdicts.

## Measuring parts

Ask for **caliper readings** (C7). Photos are only for flat hole patterns and positions on one
flat face ([Measuring parts from photos](photo.md)): one top-down photo on the printed target, measured
with `cadder photo`. Photo estimates are *assumed* until checked with a caliper. Record measured
values with where and when they were measured.

## Documentation

- A README holds what rarely changes; anything tied to the progress of the work goes in a status
  file or issues. Prefer tables for comparisons and decisions.
- Guides, procedures and results go in `docs/<topic>.md`, linked from the README.
- Don't store vendor datasheets or drawings in a repository (copyright); record the values for
  the specific parts used and note where they came from.
