---
name: cadder-project
description: How to work in a CAD project built on cadder (parts, assemblies by handles, FEM checks, the cadder CLI). Use when changing parts, assemblies, hardware or FEM specs in a repository whose pyproject.toml has a [tool.cadder] section, or when starting a new cadder project.
---

# Working in a cadder project

A cadder project is a Python package built on cadder (geometry from `cadder.cad`) whose `pyproject.toml` names its
`cadder.project.Project` under `[tool.cadder] project`. cadder is the framework; the rules for
code and process are cadder's, and the project adds only its own.

## Read first

- The project's `AGENTS.md` (`CLAUDE.md` in an older one), `README.md` and `CODING_STANDARDS.md` (its additions).
- cadder's `CODING_STANDARDS.md` (how code is written) and `docs/guide/working-process.md`
  (hand-over checks, design for making, FEM checks, measuring). In a project developed beside cadder they are at
  `../cadder/`; otherwise at <https://github.com/shevron/cadder>.
- cadder's guide, a section at a time: `cadder help` lists the topics, `cadder help fem` the sections of one, and
  `cadder help fem joints` prints one. It is the guide of the installed cadder. Part of a name is enough.

## Where code goes

Generic (another project could use it as is: a helper, a vendor part, a check, a test) → cadder,
with a cadder test, committed in the cadder repository first. About this design (dimensions,
parts, loads, layout) → the project. cadder never imports a project.

## Commands (run with `uv run`, from the project's root)

| Command | Use |
|---|---|
| `cadder check` | Design rules, assembly problems, key numbers |
| `cadder stl [NAMES]` | Export the parts' STLs |
| `cadder export [NAMES] --format stl,step,bom` | Parts and assemblies in the formats named, into `export/` |
| `cadder render [NAMES] --inspect` | Every view of what you changed; look at the PNGs |
| `cadder render NAME --at X,Y,Z [--size MM]` | Close-ups of a small detail, cut out round a point of the model frame (`--at` can be repeated) |
| `cadder part [--list] [NAME] [--json]` | A part's print profile, material and FEM spec |
| `cadder help [TOPIC [SECTION]]` | cadder's guide, by topic and section |
| `cadder fem-summary [--stale]` | One line per check: verdict and why, fresh/stale, governing criterion, what changed (read this, not `report.md`) |
| `cadder fem-status` | Which FEM verdicts are missing or stale |
| `cadder diff [A [B]]` | What changed between revisions |
| `cadder plates ASSEMBLY` | Printed parts laid out on print beds |
| `cadder bom [ASSEMBLY]` | Every listed part with its count |
| `cadder cutlist ASSEMBLY` | Parts cut from stock and sheet, grouped by stock |
| `cadder cutplan ASSEMBLY` | How many bars and sheets to buy and how to cut them (`--json` for data; stock sizes in `Project.stock`). Only some parts: `--part IPN=2`, or `--done IPN=3` for those cut already. Stock to use up first: `--stock "STOCK=900x800"`, `--no-buy` for only what is on hand. A saw that can't make long cuts: `--max-cut 1400`; halve large stock first: `--order middle-out`; or `Project.cutting` for both. `--request -` reads all of it as JSON from stdin (cadder's `docs/guide/bom-and-cut-plans.md`) |
| `cadder studio` | The project in the browser |
| `cadder drilling [NAMES]` | Drilling templates of the project's boards |

A project may wrap them in `make` targets; `cadder` is its only command line.

## Conventions in brief

- Parameters in frozen dataclasses with derived values as properties; no magic numbers in part
  modules; design rules in `design_checks()`.
- Parts are `Part` / `MaterialPart` / `PrintedPart` objects with a `builder` in their model frame
  and a `print_pose`; hardware is `cadder.hardware` classes, never bare solids. A part's `kind`
  (`cadder.part.PartKind`) says how it is made, which decides its outputs and tests: `PRINTED`
  (default), `CUT` (stock cut to length, e.g. `cadder.hardware.RectTube`) and `SHEET` (both on
  the cut list; `stock=` names what it is cut from), `PURCHASED`, `REFERENCE` (existing walls,
  floors: shown, never listed).
- Materials (`materials.toml`) are transversely isotropic about an axis: `e_axial_mpa`,
  `e_transverse_mpa`, ..., `shear_strength_mpa`; an isotropic table gives `e_mpa`, `nu`,
  `strength_mpa`.
- Assemblies connect handles (z = the contact face's outward normal); screws into modeled
  threads go in with `fasten`.
- Mark assumed values `ASSUMED`; measure with a caliper before designing around a dimension.

## Design for making

Before adding a part: can it be left out, bought, made by a simpler process, cut from a stock size, or
made identical to one that exists? The principles are in cadder's
`docs/guide/working-process.md` ("Design for making"), and what is
cheap for this project is in its design brief (`Project.notes["design"]`, usually
`docs/design-brief.md`). If it has none, ask the owner what tools and sources they have.

Ask the **`cadder:design-reviewer`** sub-agent for an independent, advisory review:

- **Before modeling** a new mechanism or group of parts: scope "proposal", with the proposal's text
  (what it does, the parts, the process and stock of each).
- **At a milestone,** at the latest before parts are made or ordered: scope "assembly", with the
  assembly's name.

Not after every change: a review of a whole assembly took about 200,000 tokens in its trial, and
each suggestion taken up late costs new FEM checks. Check its claims, then bring the suggestions worth it to the owner
with a recommendation; don't apply them unasked. Record rejected ones with their reason in the
decision log, so the next review doesn't raise them again.

## Sheet metal

Before designing or changing a part cut from sheet and bent, read `${CLAUDE_PLUGIN_ROOT}/reference/sheet-metal.md`
(the default rules, and which value wins) and the project's own rules, `docs/sheet-metal.md`
(`Project.notes["sheet_metal"]`).

For every new or changed part cut from sheet and bent, ask the **`cadder:sheet-metal-expert`** sub-agent
with the part's name, what changed and any values the project's rules lack. It answers ACCEPT, CHANGES REQUIRED,
REJECT or NEEDS INPUT. Fix and send it the changes until it accepts, before the official FEM check. Take a REJECT,
and missing values you don't have, to the owner.

## FEM

For a structural part that is new or whose load path changed: define or update its
`PrintedPart` or `MaterialPart` FEM spec, then ask the **`cadder:fem-analyst`** sub-agent with the part names and what changed.
Say how the part is held with **joints** from `cadder.joints`, by its handles: `Screwed`, `Resting`, `Pinned` or `Glued`
(`cadder help fem joints`). Write a `Support` only for what they don't cover: a plain one holds its region as if glued, so a
screwed foot would look stiffer than it is. Give a screw's preload and friction with their source. A joint that slips
fails the check: more screws, or something to lie against, not a higher friction.
Parts glued together over whole faces (`Bond`), or lying on each other and screwed (`Contact`), are
checked together as a `BondedCheck` (`cadder help fem bonded checks`); the sub-agent takes its name like a part's.
Several parts: **one sub-agent for all the parts the change touched** (about 6 at most), not one per
part: it runs `cadder fem --stale` once (one process per part, all at once, within the machine-wide
memory pool; `cadder fem A B C` would run them one after another) and returns one report with a short
section per part. Report each verdict. Never change loads, limits or safety factors to make a part pass without the
owner's agreement.

### Designing a part that must pass FEM, without trial and error

Each turn of a long session re-reads the whole conversation, so rounds are what cost; fewer,
better-chosen rounds matter more than faster ones.

1. **Hand-check the load path first.** Write the governing equation and numbers (beam bending,
   plate twist, bolt bearing, buckling, tension across layers) in the part's FEM notes. If the
   estimate says it cannot pass, change the design before running anything.
2. **Change what the verdict's reasons name.** Each says where, what would settle it, and which section of the guide
   explains it (`cadder help fem verdict` lists their codes). The report names the governing criterion's picture; a change
   that doesn't touch it (a fillet when the failure is twist) will not move the verdict.
3. **Sweep, don't walk.** To choose a dimension (wall, rib, fillet, gusset), define 3-5 variants
   as parameters and run them in one script, writing one table: variant, utilization per
   criterion, mass. Use coarse diagnostic runs for the variants (`--size`, `--refine never`,
   `--no-record`, outputs in the scratchpad; or simply `cadder fem NAME --quick`, a coarse
   single mesh that records nothing and is not a verdict), pick from the table, then make one
   official check. An official run is refused after a `--quick` run of the same part and inputs
   failed a sanity check or the solver; fix that, don't use `--bypass-quick-run`. Keep the sweep script out of the project.
4. **Group related edits** (a rib, a bigger fillet, a wider foot) into one candidate and drop what
   the table shows is not needed, instead of one edit per round.
5. **Stop rules.** After two official rounds with the same governing criterion and no
   improvement, stop and report the options (design, orientation, profile, assumption) to the
   owner. When a failure hinges on an assumed value (preload, friction, strength), ask whether it
   is measured before redesigning.
6. **Edit with the edit tool**, read only the lines you change, and read results through the
   report's summary, not whole modules or reports.
7. **One part per session.** Finish it (checked, recorded, committed), then start a new session
   for the next with a short handoff: part, last verdict, open question.

### When the model is the problem, not the design

If a result is wrong or too crude because of how cadder models something (a support, a contact,
a material, a mesh), do not build the fix in the design session:

1. Write down what the model gets wrong: the part, the result, the physical behavior that is
   missing, and the check that would show it is fixed.
2. Fix the design with what cadder can do now, or record the part as "blocked on model limit"
   in the project's status notes. Never tune loads, limits or factors to pass.
3. Start a separate session in the cadder repository for the solver change (own tests, own
   commit), and come back to the project with that commit.

A design session ends when its parts are checked; a solver session ends when its tests pass and
it is committed. Do not start a project session with uncommitted cadder edits in the tree.

### Long jobs: don't poll

- Run anything over a minute in the background (`run_in_background`), then end the turn or do
  independent work. The completion notification wakes you. Do not loop with `sleep`, poll the
  output, or write "still running" turns: each one re-reads the whole context.
- Several parts: dispatch them together and wait once, not by checking each. If nothing else is
  independent, wait with a single call.
- A job silent for 10+ minutes is a tool problem: read its log once, then decide.

## Starting a new project

`cadder init PATH --name PACKAGE` writes a complete small project (package, tests, Makefile,
AGENTS.md, the plugin enabled in `.claude/settings.json`); see cadder's
`docs/guide/getting-started.md`.
