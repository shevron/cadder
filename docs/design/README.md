# Design

How cadder works now, and why it is built that way. These documents are the definitive source on the
design: where an RFC or an old issue says something else, they win; where the code does something else,
one of the two has a bug.

| Document | About |
|---|---|
| [`overview.md`](overview.md) | The layers, the project, where code goes, what is derived from what |
| [`object-model.md`](object-model.md) | Parts, handles, assemblies, and how placements are solved |
| [`geometry.md`](geometry.md) | `cadder.cad`: meshes first, the exact B-rep when it is needed; STL, STEP, renders |
| [`fem.md`](fem.md) | From a part to a verdict: meshing, solving, judging, recording |
| [`studio.md`](studio.md) | The web app: server, build worker, front end, print plates, the design diff |
| [`bom.md`](bom.md) | Part numbers, names and the bill of materials |
| [`cutplan.md`](cutplan.md) | Planning cuts from bars and sheets |
| [`cpsk.md`](cpsk.md) | The CPSK sketch format's reader, solver and FreeCAD addon |
| [`freecad.md`](freecad.md) | Building FreeCAD assemblies |
| [`booklets.md`](booklets.md) | Instruction pictures and booklets |

How to *use* these features is in the [guide](../guide/README.md); which choices were made, in
[`decisions.md`](../decisions.md); what is proposed, in [`rfc/`](../rfc/README.md).

## Writing them

- **Present tense, no history.** No phases, dates or "as built". The history is in git and in the
  archived RFCs.
- **Say why** where a reader would otherwise change it back: the reason, the alternative that fails,
  the measurement.
- **Don't repeat the code.** Name the module; its docstring has the details. Don't list every
  function, field or option.
- **A change that makes a document wrong updates it in the same pull request.**
- Generic, as all of cadder's docs (C1): no project's parts or numbers.
