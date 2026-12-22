# FreeCAD assemblies

`cadder freecad` builds an assembly as a FreeCAD file whose parts can be dragged along their joints. The
guide is [`docs/guide/freecad.md`](../guide/freecad.md). Code: `cadder.freecad`.

```
Assembly ─► from_assembly ─► FreeCadAssembly ─► export: shapes + manifest ─► freecadcmd ─► .FCStd
```

- **Two processes with a manifest between them.** cadder doesn't import FreeCAD, whose Python is its
  own. It writes the shapes and a JSON manifest; a script run by `freecadcmd` builds the file. The
  manifest has a version number.
- **The assembly is derived, not written twice.** Each connection that moves becomes a FreeCAD joint
  about the target handle's axis, with its limits; parts held by the others form rigid bodies. A
  `Slider` without limits only sets a position, so it stays fixed. A definition by hand
  (`FreeCadAssembly`) is possible too.
- **One FreeCAD part per rigid body,** not per component. FreeCAD solves one placement per body, and a
  drag stays fast with hundreds of components.
- **No closed loops.** The model's connections form a tree, so FreeCAD's solver is never
  over-constrained.
- **Shapes are exact** (one BREP file per distinct shape) and shared by all their instances. Parts from
  an assembly model share by identity; for others, equal shapes are found by trying the rotations that
  map the axes onto themselves. A component has one color.
- **cadder writes `GuiDocument.xml` itself.** FreeCAD only saves view settings from its GUI, and without
  them the file opens with everything hidden. The entries are copied from files FreeCAD saved
  (`gui_document.xml`), which ties them to its version: 26.3 is the one tested.

FreeCAD's tests are skipped where it isn't installed, which includes the regular CI; the workflow
`freecad.yml` runs them on demand.
