# CLAUDE.md — instructions for AI agents working on cadder

Everything that applies to humans and agents alike lives in these files. Read them; don't
duplicate their content here.

- [`README.md`](README.md): what cadder is, its building blocks, the command line, starting a
  project, development setup.
- [`CODING_STANDARDS.md`](CODING_STANDARDS.md): **how code is written**, in cadder and in every
  project built on it.
- [`CONTRIBUTING.md`](CONTRIBUTING.md): the working process, the hand-over checklist, FEM checks,
  measuring, documentation.
- [`docs/decisions.md`](docs/decisions.md): cadder's decisions (C1, C2, …).

## Working on cadder

- cadder is generic: **never import a project or write about one** in code, tests or docs (C1).
  Tests run on the fixture project in `tests/fixture` (package `demo`); extend it when a feature
  needs it.
- Every change gets a test; `make check` and `make test` pass before handing over.
- A change that a project needs is made generic here first. If you develop with a project
  checked out beside cadder (it installs cadder editable), run its `make check test` too.

## Solver and modeling changes

A change to the FEM solver or model (supports, contacts, materials, meshing) starts from a
written problem statement and a failing or missing test, not from a project session's context.
If a project session hands you one, work from the statement in a fresh session, commit it, and
leave the project's design work to the project. Don't start with another session's uncommitted
edits in the tree. Run long jobs (a full `make test`, a FEM run) in the background and wait for
the notification instead of polling. The reasoning and the planned tools are in
[`docs/rfc/token-efficiency.md`](docs/rfc/token-efficiency.md).

## The Claude Code plugin

`claude/` is cadder's Claude Code plugin (listed by `.claude-plugin/marketplace.json`): the
`fem-analyst` sub-agent and the `cadder-project` skill, shared by every project built on cadder.
Keep them generic: a project's specifics reach them through `cadder part --json` (including the
project's `notes`), never through text in the plugin. A changed agent definition only loads in a
new session, after the plugin is updated (`claude plugin marketplace update cadder`).
