# RFCs

An RFC proposes a change that needs agreement before it is built: a new subsystem, a file format, a
change to how cadder models or checks things. Small features and fixes don't need one; an issue is
enough.

An RFC is a proposal and then a record of it. It is **not** the documentation of what exists: how
cadder works now is in [`docs/design/`](../design/README.md), and the decisions are in
[`docs/decisions.md`](../decisions.md).

## Open RFCs

| RFC | State | About |
|---|---|---|
| [`fem-from-brep.md`](fem-from-brep.md) | ACCEPTED | Mesh the exact geometry for FEM checks, not an STL |
| [`fem-permanent-bending.md`](fem-permanent-bending.md) | ACCEPTED | FEM load cases where permanent bending is accepted |
| [`compute-offloading.md`](compute-offloading.md) | DRAFT | Run heavy computation on remote or cloud machines; first the FEM solve, on Google Cloud |
| [`cutplan-studio.md`](cutplan-studio.md) | DRAFT | The cut plan in cadder studio |
| [`fem-contact-factorization.md`](fem-contact-factorization.md) | DRAFT | Search for contact in cadder with the matrix CalculiX built, or in CalculiX by choice |
| [`export-formats.md`](export-formats.md) | ACCEPTED | 3MF, DXF and technical drawings, offered by the kind of part |
| [`fem-third-mesh.md`](fem-third-mesh.md) | DEFERRED | Solve a third mesh when two don't converge |

## Archive

| RFC | State | Now described in |
|---|---|---|
| [`bom.md`](archive/bom.md) | IMPLEMENTED | [`design/bom.md`](../design/bom.md) |
| [`cutplan.md`](archive/cutplan.md) | IMPLEMENTED | [`design/cutplan.md`](../design/cutplan.md) |
| [`cutplan-requests.md`](archive/cutplan-requests.md) | IMPLEMENTED | [`design/cutplan.md`](../design/cutplan.md) |
| [`fem-bond-edge.md`](archive/fem-bond-edge.md) | IMPLEMENTED | [`design/fem.md`](../design/fem.md) |
| [`fem-sliding-contact.md`](archive/fem-sliding-contact.md) | IMPLEMENTED | [`design/fem.md`](../design/fem.md) |
| [`freecad-plugin-plan.md`](archive/freecad-plugin-plan.md) | IMPLEMENTED | [`design/cpsk.md`](../design/cpsk.md) |
| [`geometry-backend.md`](archive/geometry-backend.md) | IMPLEMENTED | [`design/geometry.md`](../design/geometry.md) |
| [`parametric-sketch-format.md`](archive/parametric-sketch-format.md) | IMPLEMENTED | [`design/cpsk.md`](../design/cpsk.md) |
| [`sketch-formats.md`](archive/sketch-formats.md) | SUPERSEDED | [`design/cpsk.md`](../design/cpsk.md) |
| [`studio.md`](archive/studio.md) | IMPLEMENTED | [`design/object-model.md`](../design/object-model.md), [`design/studio.md`](../design/studio.md) |
| [`token-efficiency.md`](archive/token-efficiency.md) | IMPLEMENTED | [`design/fem.md`](../design/fem.md) |

## States

| State | Meaning | Folder |
|---|---|---|
| **DRAFT** | Being written or discussed. Nothing is agreed | `docs/rfc/` |
| **ACCEPTED** | The owner agreed to it; it is not built, or not all of it | `docs/rfc/` |
| **DEFERRED** | Worth keeping, but no work is planned. It says what would bring it back | `docs/rfc/` |
| **IMPLEMENTED** | Built, and described in `docs/design/` | `docs/rfc/archive/` |
| **REJECTED** | Decided against. It says why | `docs/rfc/archive/` |
| **SUPERSEDED** | Replaced by another RFC, which it links to | `docs/rfc/archive/` |

```
DRAFT ──► ACCEPTED ──► IMPLEMENTED
  │  ▲        │
  │  └── DEFERRED ◄── (from DRAFT or ACCEPTED)
  │
  └──► REJECTED        SUPERSEDED (from any state)
```

- **Only the project's owner accepts, defers or rejects an RFC.** An agent may write a draft and
  recommend a state.
- **An RFC is accepted before it is built.** A spike that answers a question of the draft is fine.
- A deferred RFC goes back to DRAFT when it is taken up: what it assumed may have changed.
- IMPLEMENTED, REJECTED and SUPERSEDED are final. To change an archived proposal, write a new RFC.

## Header

Every RFC starts with its title and this table:

```markdown
# RFC: <title>

| | |
|---|---|
| **State** | **DRAFT** |
| **Version** | 0.1 |
| **Created** | 2026-01-31 |
| **Updated** | 2026-01-31 |
```

Add the rows that apply: **Decisions** (IDs in the decision log), **Issues**, **Design** (required
when IMPLEMENTED), **Supersedes**, **Superseded by** (required when SUPERSEDED), **Split** (what
moved to another RFC), **Reason** (required when REJECTED or DEFERRED).

- **Version** is `major.minor`. A draft is `0.x`; acceptance makes it `1.0`. After that a change to
  what is proposed raises the major number and needs the owner's agreement again; a clarification
  raises the minor one.
- **Updated** is the date of the last change to the content or the state, not of a fixed typo or link.

`tests/test_documentation.py` checks the header, the folder, the tables above and the links.

## From proposal to design

When the last part of an RFC is built, in the same pull request:

1. Write or update its document in [`docs/design/`](../design/README.md): what exists now and why, in
   the present tense, without phases or history.
2. Add or update the decision in [`docs/decisions.md`](../decisions.md).
3. Set the state to IMPLEMENTED and move the file to `archive/`, with the tables above updated.
4. Point comments in the code at the design document, not at the RFC.
5. If an issue links to the moved file, comment there with the new place.

**A partly built RFC is split,** so that no RFC has two states. It may stay ACCEPTED while work goes on;
when the work stops, or the rest turns out to be a project of its own, the built part becomes
IMPLEMENTED and each other part a new RFC with its own state. The two link to each other (**Split**).
