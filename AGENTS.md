# Instructions for AI agents working on cadder

Read [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`CODING_STANDARDS.md`](CODING_STANDARDS.md) before changing
anything: they hold for people and agents alike. This file adds only what is for agents.

- **Read what the task needs.** The [design](docs/design/README.md) has a document per subsystem, and says
  why things are as they are. Don't undo a choice that is explained there or in
  [`docs/decisions.md`](docs/decisions.md) without asking.
- **Ask before you decide for the owner.** You may write a draft RFC or propose a decision; only the owner
  accepts, defers or rejects one.
- **Solver and modeling changes get a session of their own.** If a project session hands you one, work from
  its written problem statement, not from that session's context, commit it, and leave the project's design
  work to the project.
- **Don't start with another session's uncommitted edits in the tree.**
- **Run long jobs in the background** (a full `make test`, a FEM run) and wait for the notification instead
  of polling.
