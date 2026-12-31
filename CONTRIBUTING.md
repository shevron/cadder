# Contributing to cadder

How to work on cadder itself, for people and AI agents alike. Work on a project built *with* cadder is
described in the [working process](docs/guide/working-process.md); how code is written, in both, is in
[`CODING_STANDARDS.md`](CODING_STANDARDS.md).

**Contents:** [Setup](#setup) · [Workflow](#workflow) · [Tests](#tests) ·
[Solver and modeling changes](#solver-and-modeling-changes) · [The Claude Code plugin](#the-claude-code-plugin) ·
[Documentation](#documentation) · [RFCs and decisions](#rfcs-and-decisions) · [Licensing](#licensing)

## Setup

You need [pyenv](https://github.com/pyenv/pyenv), [uv](https://docs.astral.sh/uv/) and, for the studio's page,
Node.js. On macOS, `brew install eigen boost pango`: `planegcs` (the CPSK solver) has no macOS wheels and is
built from source with Eigen and Boost, and WeasyPrint prints booklets with Pango.

```bash
make develop                         # .venv on pyenv's Python 3.14, all extras, CalculiX
make docs-site                       # the documentation as a site, in build/docs-site
make check test                      # strict types, lint, dependencies (deptry), tests (on the fixture project)
make test-docs                       # only the tests of the documentation, the RFCs and the Claude Code plugin
make test-cpsk-core                  # cpsk_core's tests on FreeCAD's Python 3.11
make test-new-project                # a new project's checks and tests, on the newest packages it can install
make freecad-addon                   # link the CPSK addon into FreeCAD's Mod folder
make studio                          # build the studio's page (needs Node.js)
make studio-check                    # the front end's checks: formatting, lint, types
make studio-format                   # re-format the studio's front end (Prettier)
make studio-run                      # the studio on the fixture project
cd studio-app && npm run dev         # the page with hot reload, its API proxied to a running `cadder studio`
```

| Folder | Holds |
|---|---|
| `src/cadder/` | The framework; its layers are in the [design overview](docs/design/overview.md#layers) |
| `src/cpsk_core/` | The CPSK format, standard library only |
| `studio-app/` | The page of cadder studio and of the diff report |
| `freecad-addon/` | The CPSK addon for FreeCAD |
| `claude/` | The Claude Code plugin |
| `tests/` | Tests, and the fixture project (`tests/fixture`, package `demo`) |
| `docs/` | Guide, reference, design, decisions, RFCs |

## Workflow

- **Tasks are GitHub issues.** Do one at a time and check its "done when" criterion.
- **cadder is generic: never import a project or write about one** in code, tests or docs (C1). A change that
  a project needs is made generic here first, committed with its test, and then used in the project.
- **Every change gets a test.** `make check` and `make test` pass before it is handed over.
- **A change that a user sees** updates its [guide](docs/guide/README.md) and the
  [reference](docs/reference/README.md); a new building block goes in
  [Setting up a project](docs/guide/project-setup.md#building-blocks).
- **Check the projects you develop with.** They install cadder editable: run `make check test` there too.
- **A change to `studio-app/`** follows the [client-side standards](CODING_STANDARDS.md#8-client-side-code). Run
  `make studio-format studio-check` before committing it.
- **Formatting commits** are listed in `.git-blame-ignore-revs`. GitHub's blame skips them; for yours, run
  `git config blame.ignoreRevsFile .git-blame-ignore-revs` once.
- When comparing options, give a short table of trade-offs and a recommendation.

## Tests

The tests run on the fixture project, never on a real one; extend it when a feature needs it. What is worth
testing is in the [coding standards](CODING_STANDARDS.md#7-testing).

The tests that need FreeCAD (`tests/test_freecad.py`, `tests/test_cpsk_freecad.py`) are skipped where it is
not installed, in the regular CI included. After changing `cadder.freecad` or the CPSK addon run them here
(`CADDER_FREECAD_BIN_DIR=.../FreeCAD.app/Contents/Resources/bin`) or start the `FreeCAD tests` workflow
(Actions, on demand).

### CI

CI runs the checks that a change needs, chosen from all the files of the pull request (or of the push to
`master`) by [`.github/ci_scope.py`](.github/ci_scope.py):

| Changed files | `make test-docs docs-site` | `make check`, `make test` | `make studio-check studio` |
|---|---|---|---|
| Markdown and `.rst` in `docs/` (RFCs too), `*.md` in the root, `claude/`, `.claude-plugin/` | ✅ | – | – |
| `studio-app/` | ✅ | – | ✅ |
| `src/`, `tests/`, `freecad-addon/`, the other files of `docs/` | ✅ | ✅ | – |
| Anything else (`pyproject.toml`, `uv.lock`, `Makefile`, `.github/`, …) | ✅ | ✅ | ✅ |

- **A test that reads a new kind of file** outside `src/` and `tests/` may need a change to these rules: without it,
  a change to that file alone may not run the test.
- **`CI result`** sums up the run, and is the one check to require of a pull request: the others may be skipped.
- **A new project doesn't use `uv.lock`:** it installs the newest packages that `pyproject.toml` allows. The
  `New project` workflow runs `make test-new-project` every week, on demand, and for a change to the dependencies or
  to the template of `cadder init`. It is not part of `CI result`, as a package's release can break it. If one does,
  support the new version or give the package an upper bound, with the reason in a comment.

## Solver and modeling changes

A change to the FEM solver or model (supports, contacts, materials, meshing) starts from a **written problem
statement** and a **failing or missing test**. The statement says what the model gets wrong: the part, the
result, the physical behavior that is missing, and the check that would show it is fixed. Expose the limit
and fix its cause; don't work around it. The design work of the project that met it stays in that project.

The reasoning is in the [design of the FEM checks](docs/design/fem.md#principles).

## The Claude Code plugin

`claude/` is cadder's [Claude Code plugin](docs/guide/project-setup.md#claude-code), listed by
`.claude-plugin/marketplace.json`: the `cadder:fem-analyst`, `cadder:design-reviewer` and
`cadder:sheet-metal-expert` sub-agents and the `cadder-project` skill, shared by every project built on cadder.

- **Keep them generic.** A project's specifics reach them through `cadder part NAME --json` (including the
  project's `notes`), never through text in the plugin.
- **To try a change,** use your checkout as the marketplace, so edits load in place at the next session (or
  `/reload-plugins`): put
  `{"extraKnownMarketplaces": {"cadder": {"source": {"source": "directory", "path": "/absolute/path/to/cadder"}}}}`
  in a project's `.claude/settings.local.json`.
- **Otherwise** a changed agent definition only loads in a new session, after the plugin is updated
  (`claude plugin marketplace update cadder`).
- `claude plugin validate .` checks it.

`AGENTS.md` holds what is for AI agents only; anything that people need too belongs here. Claude Code reads it
from version 2.1.277, or 2.1.281 on Amazon Bedrock or with telemetry disabled, and skips it when there is a
`CLAUDE.md` or `CLAUDE.local.md` in the folder or above it.

## Documentation

| Where | Holds |
|---|---|
| `README.md` | A short overview: what rarely changes |
| [`docs/guide/`](docs/guide/README.md) | How to use cadder, a file per topic |
| [`docs/reference/`](docs/reference/README.md) | The command line, the Python API and the environment variables |
| [`docs/design/`](docs/design/README.md) | How cadder works, and why: the definitive source on the design |
| [`docs/decisions.md`](docs/decisions.md) | Which choices were made |
| [`docs/rfc/`](docs/rfc/README.md) | What is proposed, and the archive |

- **The guide is also in the installed package,** and `cadder help` prints it by topic and section. A heading is the
  name of a section there, so give a rule that is looked up on its own a heading of its own.
- **A change that makes a document wrong updates it in the same pull request.**
- cadder's docs are generic: a project's examples, decisions and data belong in the project.
  cadder's docs may name a project as an example user, never depend on it.
- US English, metric units. Prefer tables for comparisons.
- Anything tied to the progress of the work goes in issues.
- Don't store vendor datasheets or drawings in the repository (copyright); record the values for
  the specific parts used and note where they came from.

`tests/test_documentation.py` checks links, indexes, and that the reference is complete and current.

### The documentation site

`make docs-site` builds `docs/` as a site with Sphinx and MyST into `build/docs-site/index.html`. Warnings are
errors, and CI builds it for every change: the API reference comes from the code. It is not published yet. It has
nothing to do with `cadder docs`, which builds the booklet of a project.

- **Write for GitHub.** The files are plain Markdown with relative links, no Sphinx directives. What only the site
  needs is in `docs/conf.py`: it turns links that leave `docs/` into links to GitHub.
- **The navigation is the index tables.** A new document gets a row in the `README.md` of its folder, with
  the link in the first column.
- **The command line reference is generated** from the commands' help. After changing a command, run
  `make cli-reference` and commit `docs/reference/cli.md`; don't edit that file.
- **The API reference is built from the docstrings,** which are reStructuredText. A new public module gets a page in
  `docs/reference/api/` and a row in its [index](docs/reference/api/README.md).

## RFCs and decisions

- A change that needs agreement before it is built starts as an RFC; states, versions and the
  archive are described in [`docs/rfc/README.md`](docs/rfc/README.md).
- **Don't silently change a decision** in [`docs/decisions.md`](docs/decisions.md). Propose the change,
  explain the trade-off, and update the log once it is agreed.

## Licensing

Contributions are accepted under the license that covers the files they change (all of cadder:
LGPL-3.0-or-later, C8). Don't add third-party code or models without checking that their license
is compatible. No license headers in source files.
