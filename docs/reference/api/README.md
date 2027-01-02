# Python API

The modules a project imports. The pages are built from the docstrings when the documentation site is built
(`make docs-site`): on GitHub, read the module itself, in [`src/cadder/`](../../../src/cadder). Modules that
are not listed are for cadder's own use.

## Geometry

| Module | About |
|---|---|
| [`cadder.cad`](cad.rst) | Solids, 2D shapes, booleans and exports |
| [`cadder.geometry`](geometry.rst) | Loading sketches, rendering settings and small helpers |
| [`cadder.regions`](regions.rst) | Regions of a part, where loads and supports act |

## Parts and assemblies

| Module | About |
|---|---|
| [`cadder.part`](part.rst) | Parts, printed, cut and bought, and what a FEM check needs to know about them |
| [`cadder.joints`](joints.rst) | How a part is held in a FEM check: screwed, resting, pinned or glued |
| [`cadder.handles`](handles.rst) | The places where parts connect, and how two of them mate |
| [`cadder.component`](component.rst) | What parts and assemblies have in common |
| [`cadder.assembly`](assembly.rst) | Assemblies by connected handles, and checks of several parts together |
| [`cadder.hardware`](hardware.rst) | Models of bought hardware: fasteners, bearings, profiles, motors and more |
| [`cadder.materials`](materials.rst) | Materials and print profiles |
| [`cadder.printing`](printing.rst) | Print tolerances and features of printed parts |
| [`cadder.naming`](naming.rst) | Names and part numbers in a bill of materials |
| [`cadder.loads`](loads.rst) | FEM loads of belt drives |

## The project

| Module | About |
|---|---|
| [`cadder.project`](project.rst) | The project: its registries, files and settings |
| [`cadder.checks`](checks.rst) | Design rules |
| [`cadder.testing`](testing.rst) | Measurements on solids, for a project's tests |

## Buying and making

| Module | About |
|---|---|
| [`cadder.bom`](bom.rst) | Bills of materials |
| [`cadder.ledger`](ledger.rst) | Sequential part numbers, kept in a file |
| [`cadder.cutlist`](cutlist.rst) | Parts cut from stock and sheet |
| [`cadder.cutplan`](cutplan.rst) | How to cut them, and what to buy |
| [`cadder.layout`](layout.rst) | Print plates |
| [`cadder.drilling`](drilling.rst) | Drilling templates |
| [`cadder.drawing`](drawing.rst) | 2D drawings as SVG and PDF |

## Pictures and other programs

| Module | About |
|---|---|
| [`cadder.render`](render.rst) | STL files and renders |
| [`cadder.illustrate`](illustrate.rst) | Pictures for instructions |
| [`cadder.step`](step.rst) | STEP files |
| [`cadder.formats`](formats.rst) | The export formats of parts, assemblies and print plates |
| [`cadder.freecad`](freecad.rst) | FreeCAD assemblies |
| [`cadder.cpsk`](cpsk.rst) | Sketches with constraints |
