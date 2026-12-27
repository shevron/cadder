# RFC: a B-rep geometry backend (STEP export), beside or instead of PythonSCAD

| | |
|---|---|
| **State** | **IMPLEMENTED** |
| **Version** | 1.0 |
| **Created** | 2026-12-11 |
| **Updated** | 2026-12-22 |
| **Decisions** | C15 ([`decisions.md`](../../decisions.md)) |
| **Issues** | [#41](https://github.com/shevron/cadder/issues/41), [#42](https://github.com/shevron/cadder/issues/42), [#44](https://github.com/shevron/cadder/issues/44), [#46](https://github.com/shevron/cadder/issues/46), [#47](https://github.com/shevron/cadder/issues/47), [#48](https://github.com/shevron/cadder/issues/48) |
| **Design** | [`design/geometry.md`](../../design/geometry.md) |
| **Split** | Phase 6 (FEM from the B-rep) is its own RFC: [`fem-from-brep.md`](../fem-from-brep.md) |

> An archived record: it says what was proposed and learned, not how cadder works now. Phases 0–5 are
> done. Not built from decision 2: the `.native` escape hatch (decided against, C21).

**Decisions so far** (all but the build-time budget, §8)

1. **PythonSCAD is replaced.** Both backends coexist only while projects migrate; then the
   PythonSCAD backend, the app-based renders, `cadder csg` and `preview.py` go.
2. **Projects use the `cadder.cad` facade** (§4.1), with `.native` as an escape hatch to
   build123d. New parts may use it once the migration is done.
3. **STEP covers parts and assemblies** (names, colours, placements, shared shapes).
4. **FEM from the B-rep is in this plan** (phase 6): gmsh meshes the exact geometry, bonded
   checks get conforming meshes. Results change for every project, so it is scheduled after
   the backend is the default, in steps that can be reviewed separately.
5. **`fn=` warns immediately** (a `DeprecationWarning` on every use that the OCCT backend ignores,
   i.e. above 8 sides; the PythonSCAD backend does not warn, see §11) so projects clean it up
   during migration; it is still accepted, and ignored on OCCT. Removed once projects have
   migrated.
6. **The studio is the only preview.** `cadder csg` and `preview.py` go with PythonSCAD; no
   viewer launcher.
7. **Parity tolerances are per part class**, documented with the tests: tight for flat and
   boxy parts (volume ±0.1 %), looser for round-heavy hardware, where exact circles differ
   from 64-gons by design.
8. **Migration order:** the fixture project proves the backend; the first project built on
   cadder migrates first; the owner accepts its FEM re-baseline.

## 1. Goal

cadder builds every solid with PythonSCAD (OpenSCAD's CSG engine: meshes, no exact surfaces).
We want a backend built on another existing library that:

- supports everything cadder and its projects use today (§2), and
- **exports STEP**, which a mesh kernel can't do properly: STEP needs a B-rep (exact faces,
  edges, cylinders), so the realistic candidates are OpenCASCADE-based.

## 2. What cadder uses PythonSCAD for today

The surface is small, and `src/pythonscad-stubs/__init__.pyi` already lists it.

| Use | API | Where |
|-----|-----|-------|
| 3D primitives | `cube(size, center)`, `cylinder(h, d/r, d1/d2, center, fn)`, `sphere` | everywhere (hardware, regions, geometry, projects) |
| 2D primitives | `square`, `circle`, `polygon` | geometry (teardrops), hardware |
| 2D → 3D | `linear_extrude(height, center)` | teardrops, hardware, sketches |
| 2D import | `osimport(svg, fn)` | `geometry.load_sketch` (SVG and solved CPSK) |
| Booleans | `\|`, `-`, `&`, `union` | everywhere |
| Hull | `hull(...)` | 2D in `hardware/electrical.py`; 3D, but prismatic, in `motors.py`, `linear_motion.py` |
| 2D offset | `.offset(delta, chamfer)` | `hardware/motors.py` |
| Transforms | `.translate`, `.rotate` (OpenSCAD XYZ Euler), `.mirror`, `.align(4×4)` | everywhere; `.align` carries handles, print poses and mirror images (det −1 matrices) |
| Colour | `.color(...)`, per-face colours that survive booleans | assemblies, studio, FreeCAD export |
| Tessellation | `.mesh()`, `.mesh(color=True, triangulate=True)` | studio, diff, cut list, FreeCAD export |
| Export | `export(solid, "x.stl")` | STL export, FEM, diff snapshots, FreeCAD export |
| CSG text | `str(solid)` → OpenSCAD CSG | `cadder render` and `cadder csg` (the PythonSCAD app renders it) |
| Facets | `fn=` on every round thing; `CADDER_FN` lowers it for FEM | geometry, hardware, projects |

Things built *around* the mesh kernel that a B-rep backend changes:

- **Renders** go through the signed PythonSCAD app via a CSG file (it can't load numpy/planegcs).
- **FEM** starts from STLs, then fights them: sliver cleaning and needle collapse
  (`fem/stl.py`, manifold3d), tetwild fallback; and C12 ties bonded parts with `*TIE` *because*
  "cadder has only STLs, not the B-rep geometry a conforming mesh across parts would need".
- **FreeCAD assemblies** are built from STL meshes, not solids.
- **Projects** call `pythonscad` directly in their part builders (CODING_STANDARDS §5), so any
  backend change reaches every project.

## 3. Candidate libraries

| Library | Kernel | STEP | Python 3.14 | Fit |
|---------|--------|------|-------------|-----|
| **build123d** 0.14 | OpenCASCADE (OCP 8.0) | read/write, with names, colours, assemblies | yes: `cadquery-ocp-novtk` 8.0 has cp314 macOS arm64 wheels; the `novtk` build doesn't clash with cadder's own `vtk` | **Recommended.** Pip-installable, Apache-2.0, Pythonic algebra API (`+ - &`, `Pos`, `Rot`, `Location`), SVG import (`import_svg`), 2D offset, 2D hull, fillets and chamfers |
| CadQuery 2.8 | OpenCASCADE (OCP 7.9) | yes | doubtful: pins `cadquery-ocp<8.0` | Same kernel; fluent/selector API is further from cadder's style |
| Raw OCP | OpenCASCADE | yes | yes | Everything by hand; use it only under build123d where build123d lacks something (XCAF colours, boolean history) |
| FreeCAD `Part` | OpenCASCADE | yes | n/a (FreeCAD's own Python) | Not pip-installable; cadder already only shells out to `freecadcmd` |
| manifold3d, trimesh | mesh | no | yes | Fails the STEP requirement (manifold3d stays for mesh repair) |

**Stopgap, not a backend:** keep PythonSCAD and write a *faceted* STEP (sew the STL triangles into
a shell with OCP). Formally STEP, but every face is triangles: fine for viewing and
printing, useless for anyone editing it in CAD. Worth doing only if STEP is needed before
the real backend is ready.

## 4. Shape of the change

### 4.1 A cadder-owned geometry API in front of the backend (recommended)

`cadder.cad`: the functions and `Solid` class of today's stub file, with today's OpenSCAD
semantics (names, `center=`, `d=`/`r=`, XYZ Euler `rotate`, `.align(matrix)`), implemented by a
backend chosen per project (`[tool.cadder] backend = "pythonscad" | "occt"`, overridable by
`CADDER_BACKEND`).

- A project migrates by changing `from pythonscad import …` to `from cadder.cad import …`;
  its geometry code stays as it is.
- Both backends run the same test suite during the migration, so parity is measured, not assumed.
- `Solid.native` is the escape hatch to the backend's own object (build123d fillets and edge
  selectors). Code that uses it is OCCT-only; that is acceptable once OCCT is the default.
- ruff `TID251` bans `pythonscad`/`build123d` imports outside `cadder.cad._backends`, as it
  already bans project imports (C1).

**Alternative:** no facade; projects write build123d directly. More power (fillets, selectors,
sketches with constraints), but a big-bang rewrite of every project's parts, and no side-by-side
comparison. It could still be the long-term direction *after* the facade migration.

### 4.2 Mapping and the semantic gaps

| Today | OCCT backend | Gap / decision |
|-------|--------------|----------------|
| `cube`, `cylinder` (incl. cones), `sphere` | `Box`, `Cylinder`, `Cone`, `Sphere` + alignment | `center=` → `Align`; easy |
| `square`, `circle`, `polygon`, `linear_extrude` | `Rectangle`, `Circle`, `Polygon`, `extrude` | check that `twist`/`scale` are unused |
| `fn=` | **ignored for geometry**: circles are exact | Holes change size slightly (no inscribed polygon): renders, diff and FEM results shift once. `fn` stays accepted. Tessellation is set by a tolerance (`CADDER_MESH_TOL`), which replaces `CADDER_FN` |
| `hull` | 2D: `make_hull`; 3D: none in OCCT | Support 2D exactly; rewrite the two prismatic 3D hulls as 2D hull + extrude; 3D hull of arbitrary solids is unsupported (or a faceted fallback) |
| `.offset(delta, chamfer / r)` | `offset` 2D (`Kind.ARC`/`INTERSECTION`) | `chamfer=True` needs its own implementation |
| `.translate/.rotate/.mirror/.scale` | `Location`, `mirror`, `scale` | rotate order must match OpenSCAD (X then Y then Z, extrinsic) |
| `.align(refmat, objmat)` | `Location` from a 4×4 | det −1 (mirror images): an OCCT `gp_Trsf` mirror, not a `Location`; test it |
| booleans | `fuse` / `cut` / `common` | OCCT is stricter on coplanar/tangent faces; keep the `EPS` overlap habit; fuzzy booleans as a fallback |
| `.color()`, per-face colours after booleans | shape colour; faces' colours through boolean **history** (`Modified`/`Generated`) | **Biggest unknown.** PythonSCAD tracks face colours through CSG; build123d doesn't. Needed by studio and FreeCAD export |
| `.mesh(color=…)` | `tessellate(tolerance)` | deterministic output needed for the diff |
| `osimport(svg)` | `import_svg` | SVG conventions (y flip, evenodd holes, units) must match `load_sketch`; CPSK could later go to exact wires directly instead of through SVG |
| `export(stl)` | `export_stl` | — |
| *(new)* | `export_step` | parts: one solid; assemblies: XCAF tree with names, colours, placements, shared shapes for repeated hardware |
| `str(solid)` (CSG) | none | renders move off the PythonSCAD app (§5) |
| `.size`, `.position` | bounding box | — |

## 5. What changes downstream

- **`cadder step [NAMES]`** (new): STEP of parts (`print_solid()` or the model frame) and of
  assemblies (the tree from `AssemblyModel`, one shape per distinct part, placed by location).
- **Renders:** with VTK offscreen on the tessellation (`fem/viz_render.py` already renders with
  VTK; VTK moves from the `fem` extra to a `render` extra or core). This also removes the
  dependency on the PythonSCAD app and the CSG round trip. `cadder csg` and the project's
  `preview.py` are PythonSCAD-only; the OCCT equivalent is the studio, or `ocp_vscode` as an
  option.
- **Studio, diff, cut list:** unchanged in principle (they use `.mesh()`); check that
  tessellation is deterministic and fast enough.
- **FreeCAD export:** components as STEP solids instead of STL meshes: real B-rep in the FCStd.
- **FEM (separate phase, own decision):** gmsh meshes the B-rep directly (its OCC kernel), so
  no STL cleaning or slivers, exact curved surfaces, and **conforming meshes for bonded checks**
  (revisit C12's `*TIE`). Verdict hashes and results change; every project re-checks its parts.
- **Docs and decisions:** C2 ("PythonSCAD stays the only 3D source") changes; a new decision for
  the backend; CODING_STANDARDS §5 and §6, README, the `cadder-project` skill.

## 6. Phases

0. **Spike (a few days, throw-away branch).** build123d in cadder's 3.14 venv; port the fixture
   project and a few hardware classes (a screw, the NEMA17 with its chamfered offset, a V-slot
   profile from SVG); measure build time against PythonSCAD on a large assembly; write STEP and
   open it in FreeCAD; try face colours through a boolean. **Go / no-go** on performance and
   colours.
1. **Facade on PythonSCAD, no behaviour change (done).** `cadder.cad` wraps `pythonscad`; cadder's own
   code imports only from it; the stub file becomes real types; the lint ban. Projects can
   switch imports at their own pace.
2. **OCCT backend** behind the facade (done). Parity tests run on both backends: volume, bounding
   box, and a mesh distance between the two results for each fixture part and hardware class.
3. **STEP export** (`cadder step`), parts then assemblies (done); tests read the file back with OCP
   (valid solids, names, colours, instance count).
4. **Consumers on the OCCT backend:** VTK renders, studio, diff, cut list, FreeCAD export (done: §13, §16).
5. **Switch the default** to OCCT; migrate projects (imports, any 3D hull, `fn` assumptions);
   deprecate, then remove the PythonSCAD backend.
6. **FEM from B-rep.** In steps, each with its own tests and a before/after table of verdicts:
   a. Export the analysis geometry as STEP/BREP; mesh it with gmsh's OCC kernel (tet mesh,
      size fields, no STL cleaning); keep the STL path behind a switch until verdicts agree.
   b. Re-baseline: run every project's FEM checks on both paths, explain each verdict that
      moves (exact circles, finer curved surfaces), and let the owner accept the new
      baselines (C6: no limit or load changes to make a part pass).
   c. Bonded checks: mesh the members in one gmsh model with shared interface faces
      (conforming mesh) instead of `*TIE`; revisit C12.
   d. Remove `fem/stl.py` cleaning, the tetwild fallback and `CADDER_FN` for FEM once unused.

## 7. Risks

- **Performance:** OCCT booleans are much slower than Manifold (which PythonSCAD uses). Parts
  with many holes and the studio's rebuild-on-parameter-change are where this hurts. Mitigations:
  parts already cache their solid; hardware is built once and *instanced* (OCCT shares shapes
  between locations); no booleans between parts (C4). Measure in phase 0.
- **Boolean robustness** on coplanar and tangent faces differs from Manifold's.
- **Colour tracking** through booleans (§4.2).
- **FEM scope:** phase 6 changes verdicts for every project at once; hence the dual path and
  the explicit re-baseline step. Meshing exact geometry can also fail differently (tangent or
  tiny faces), so allow time for gmsh settings.
- **Exact circles change results:** a one-time shift in hole sizes, diff, FEM; it should be
  called out, not hidden.
- **Dependency weight:** OCP wheels are around 100 MB; they track Python releases with some
  delay (3.14 is covered today).

## 8. Open questions

1. What build-time budget is acceptable (a part, an assembly, a studio rebuild)? Set after the
   phase 0 measurement.

## 9. Phase 0 spike results (2026-12-11)

Code: `docs/rfc/geometry-backend-spike/` in commit `d9538b2` (removed since: a throw-away
~200-line facade on build123d 0.14 / OCP 8.0 on Python 3.14, macOS arm64, with its benchmarks and
checks; `cadder.cad` replaced it).

**Verdict: go.** No blocker found; the unknowns that worried most turned out workable.

| Check | Result |
|-------|--------|
| Install on 3.14 | `build123d` + `cadquery-ocp-novtk` wheels install and run |
| OpenSCAD semantics | `rotate([90,0,0])`, `rotate([0,90,0])`, `center=`, mirror (`align` with a det −1 matrix: valid, volume kept) match PythonSCAD |
| 2D `offset(delta, chamfer=True)` | Area matches OpenSCAD's to 1e-8 (offset `INTERSECTION` + `chamfer_2d` by `delta·(2−√2)`; right-angle corners only so far) |
| 2D hull | not exercised (the 3D hulls are prismatic; `make_hull` exists) |
| SVG import (`vslot_2020.svg`) | `import_svg` gives one face with one hole, 20×20 mm, origin at the bottom-left, as `load_sketch` promises. Extruded 100 mm: volume 16 101.6 vs PythonSCAD's 16 113.2 mm³ (0.07 %: the polygon approximation of the arcs) |
| Face colours through booleans | **Works** with the boolean's history (`Modified`/`IsDeleted`): a red box cut by a blue cylinder keeps 6 red faces and a blue bore; unions keep each side's colours. Costs a hash lookup per face per boolean |
| STEP, parts | valid, colours per face: build123d's own `color` is a Python attribute on a wrapper and is **not** exported per face; writing through OCP's XCAF (`ColorTool.SetColor` on each face, `STEPCAFControl_Writer`) gives one `STYLED_ITEM` per face with the right colours |
| STEP, assemblies | labels, per-solid colours and the volume survive a round trip; a shape placed five times is **one** `MANIFOLD_SOLID_BREP` with five placements (instancing kept); cylinders are real `CYLINDRICAL_SURFACE`s |
| gmsh on the STEP | gmsh's OCC kernel meshes the exported file directly (plate with a bore: 1080 tets in 0.03 s): no STL, no cleaning step |

**Speed** (build + tessellate; PythonSCAD at `fn=64`, OCCT exact, tolerance 0.05 mm, so OCCT
makes more triangles: 151 k vs 47 k for the same assembly):

| Workload | PythonSCAD | OCCT (facade) |
|----------|-----------|---------------|
| NEMA17 body, holes, boss, shaft, colours | 0.012 s | 0.14 s |
| 100 mm plate, 64 holes | 0.10 s | 0.18 s |
| 200 mm plate, 256 holes | 0.42 s | 1.5 s |
| 20 teardrop holes | 0.02 s | 0.20 s |
| 300 screws + motor, every instance rebuilt | 0.03 s | 0.66 s |
| the same, a shape meshed once and instanced | n/a | 0.004 s |

Typically 2–10× slower, all well under 2 s; instancing removes the assembly cost. The
first facade version was 50–400× slower (64 holes: 8.7 s; 256: 159 s) from two mistakes the
final version avoids, and they go into the design rules:

1. **Boolean with all tools at once** (`cut(*holes)` as one operation, with the history of the
   whole operation), never one boolean per tool: sequential cuts are quadratic.
2. **Tessellate the whole shape once** (`BRepMesh_IncrementalMesh`, then read each face's
   triangulation), not face by face through build123d's `Face.tessellate` (10–40× slower).

**Not covered by the spike:** a real project's assembly; the studio, diff and FreeCAD export on
the new meshes; CPSK sketches; a `hull` of 2D shapes; boolean failures on coplanar and
tangent faces in real parts (the `EPS` overlap habit should carry over, unmeasured);
conforming bonded meshes; reading colours back from STEP in FreeCAD.

**Notes for the implementation:**
- OCP 8 renamed collection types (`OCP.collections.List_TopoDS_Shape`) and some methods
  (no `HasErrors`); pin `cadquery-ocp-novtk` and wrap the boolean in one module.
- Face identity for colours is `hash(face.wrapped)` (changes with a face's location, so
  transforms must remap it); production should keep colours on the wrapper, keyed by
  `TShape` + location, and drop entries for deleted faces.
- Build-time budget (§8, question 1): proposed **under 2 s for a part, under 10 s for an
  assembly, and a studio rebuild no slower than today's feel**; to be confirmed on a real
  project in phase 2.

## 10. Phase 1: done

`cadder.cad` (`src/cadder/cad/`) re-exports the geometry API; `cadder.cad._pythonscad` is the one
module that imports `pythonscad` (plus `diff/snapshot.py`, which runs old revisions of a project
in a subprocess). cadder's modules, tests and the project template import from `cadder.cad`;
ruff's TID251 bans `pythonscad` elsewhere (the project template gets the same ban, except
`preview.py`, which runs inside the PythonSCAD app). `$CADDER_BACKEND` selects the backend;
`pythonscad` is the only value. `Solid` is a real class at run time now (`type(cube(...))`),
so it can be imported without `TYPE_CHECKING`. `tests/test_cad.py` checks the import rule, the
API and the backend switch. Left for phase 2: the facade's API is still exactly PythonSCAD's;
the stub file moves into `cadder.cad` as its real typing when the second backend lands.

## 11. Phase 2: done

`cadder.cad._occt` (`CADDER_BACKEND=occt`; its packages, build123d, `cadquery-ocp-novtk` and
manifold3d for 3D hulls, were an `occt` extra then and are dependencies of cadder since §14) implements the whole facade: primitives, 2D shapes, `linear_extrude`,
booleans with colors kept through the operation's history, transforms, `align` (mirror images
included), `offset` (including OpenSCAD's `chamfer=True`), `hull` (exact in 2D, faceted in 3D),
SVG import, `mesh()` (welded, outward triangles, palette) and ASCII STL export.
`tests/test_cad_backends.py` builds 43 cases on both backends and compares volume, extent, area
and colors; the whole existing suite also runs on it:

| Backend | Result | Time |
|---------|--------|------|
| `pythonscad` | 843 passed | 2.5 min |
| `occt` | 838 passed, 5 skipped | 3.9 min |

Skipped on `occt`, because they test PythonSCAD itself: the three `csg` tests (OpenSCAD CSG text),
the gmsh needle-collapse test (exact geometry has no needle triangles), and `fn=` setting
the facets of an imported curve.

What the port taught us (decisions for the later phases):

- **`fn` is geometry when small.** Four nut and hex shapes use `fn=6`. On `occt`, `fn` up to 8
  builds the regular polygon (corner on +x, as OpenSCAD does); larger values are facet counts:
  ignored, with a `DeprecationWarning`. The warning of RFC decision 5 is therefore on the
  `occt` backend only for now: warning on `pythonscad` would flag all ~70 uses in cadder's own
  hardware, which is the clean-up of phase 5.
- **`align(M)` applies `M`** (it does not use the solid's own origin): same on both backends,
  `align(objmat=…)` is not supported.
- **The SVG importer's millimeter is off by 5·10⁻⁷** (a 40 mm sketch comes out 40.00002 mm); `osimport`
  calibrates once against a 1000 mm square and rescales.
- **Mesh tolerance** is `CADDER_MESH_TOL` (0.01 mm) and sketch outlines 0.0005 mm; assertions
  on bounding boxes of curved parts need a tolerance of that order (one test loosened).
- **Typing** follows the PythonSCAD stubs: `cadder.cad` declares its names from the PythonSCAD
  module under `TYPE_CHECKING`, and the OCCT backend matches that contract.
- The `diff` snapshot subprocess exports with whichever backend built the solid.
- Not supported yet (`rotate_extrude` was added after phase 5; a turn over 360° is one full turn,
  where PythonSCAD overlaps the solid with itself): `linear_extrude` with `twist`/`scale`, `polygon(paths=)`,
  non-uniform `scale`, a polygonal cone, `align(objmat=)`; `str(solid)` (CSG text) has no
  equivalent, so `cadder render` and `cadder csg` need PythonSCAD until phase 4.

## 12. Phase 3: done

`cadder step [NAMES] [--out DIR] [--print-frame]` (`cadder.step`) writes `step/<name>.step` for
the assemblies and the parts the project makes (or the names given), on `CADDER_BACKEND=occt`; the
PythonSCAD backend says what it needs. `cadder.cad` gains `StepNode` (a part or an assembly with
placement, color, name and product) and `export_step`; `export(solid, "x.step")` writes one part.

- **Writer** (`cadder.cad._occt_step`): an XCAF document written by OpenCASCADE's STEP writer:
  every face's color is a style, parts and instances are named (instance paths:
  `gantry/carriage/wheel_0`), and instances of equal parts share one B-rep (the placements are
  `NEXT_ASSEMBLY_USAGE_OCCURRENCE`s). A mirror image is its own shape (a placement can't mirror);
  an instance repainted (`color=`) gets a copy of its own, because XCAF colors belong to the shape.
- **Reader** (`read_step`): the same document read back as a tree (names, placements, solids,
  volume, face colors), for the tests and for checking a file.
- **Checked in a FreeCAD 1.x** (the exact version was not recorded; only 26.3 is known to work, §16): the fixture's `slide` and `stack` assemblies open with every
  solid valid, the instance and part names as labels.
- Not done: assembly joints and motion (the FreeCAD export keeps them), STEP of a sub-assembly
  by path from the command line (the studio has it: [§5.4](studio.md)), units other than mm, colors by face on repeated-and-repainted instances beyond one color.

## 13. Phase 4: done

- **Renders without the app.** `cadder render [NAMES] [--inspect]` on `CADDER_BACKEND=occt`
  draws the meshes with VTK (`cadder.render_vtk`, offscreen, 1600×1200, perspective, the
  app's background and the yellow it gives uncolored faces), from the camera angles of
  `INSPECT_VIEWS`. The app's rotation convention, found by comparing silhouettes with the app's
  own renders of the fixture's `slide` assembly: `(rx, 0, rz)` looks from `rx` degrees off the
  vertical, the camera turned `rz` degrees counterclockwise about z from the front (-y), so the
  app's "left" view looks from +x. Silhouette overlap (IoU) with the app: iso 0.96, iso_rear 0.97,
  front, rear 0.96, top 0.97, left 0.91, right 0.93. VTK joined the OCCT packages (a dependency of cadder since §14).
- **`cadder csg` and `preview.py`** stay PythonSCAD's: on `occt` the command says so. (RFC
  decision 6: they go with PythonSCAD, in phase 5.)
- **Studio, diff, cut list** needed no change: they use `mesh()` and `export()`, and the whole
  suite passes on `occt`. Meshes are deterministic: three processes gave identical vertex
  sets for a plate with 256 holes. The diff's snapshot subprocess exports with the backend that
  built the solid (phase 3).
- **Build time** (build and mesh, this machine): cadder's hardware gallery (40 solids: motors,
  bearings, screws, profiles) takes 1.1 s on `occt` (0.9 s building, 0.2 s meshing; 27 k
  triangles) against 0.06 s on PythonSCAD (10 k triangles); the fixture's assemblies 0.06 s
  against 0.01 s. Within the proposed budget (§9); a real project's assemblies remain to be
  measured in phase 5.
- **FreeCAD export** first stayed on STL meshes; it exports the B-rep now (§16).

**A finding on the way: an FEM test is mesh-sensitive.** On `occt`,
`tests/test_fem.py::test_a_part_sinks_into_an_elastic_seat_by_its_load_over_the_seat_stiffness[0.5]`
(push-only seat with a 0.5 mm clearance) fails in most runs ("reactions … unbalance"), while it
passes every time on PythonSCAD. It is not the backend's geometry: both write the same 8-vertex,
12-triangle box, differing only in the diagonals of the faces and the vertex order. Feeding the
`occt` STL to the analysis while PythonSCAD runs the rest reproduces it, and *the same file
gives different reactions in each run* (2.4, 3.6, 24.7 N), so the contact solution is not
repeatable on that mesh; the 0 mm clearance case always passes. A solver or meshing question
for its own session (CLAUDE.md: start from a written problem statement), not something to work
around here.

**Fixed since** (`9f11185`, shevron/cadder#37): the first contact pass left the part unheld, so
CalculiX solved a singular system and round-off decided the outcome. With the fix the whole suite
passes on both backends.

## 14. Phase 5: occt is the default; PythonSCAD is deprecated

- **Default.** `CADDER_BACKEND` defaults to `occt`; `build123d`, its OCCT wheels, `manifold3d` and
  `vtk` are dependencies of cadder; `pythonscad` moved to the `pythonscad` extra, and choosing it
  warns (`DeprecationWarning`). CI runs the suite on both while it is shipped.
- **`fn=` removed from cadder's code** (75 uses in hardware, helpers and the project template).
  Only polygons (`fn=6` nuts) keep it. On the PythonSCAD backend a shape without `fn` gets 64
  facets (`CADDER_FN`), so it stays as smooth; `FN` / `FN_HOLE` remain, deprecated, for projects.
- **FEM meshes.** The FEM export now asks the OCCT tessellation for a coarse tessellation
  (`CADDER_MESH_ANGLE`, `CADDER_MESH_TOL`), in the spirit of `CADDER_FN=20`: without this the STLs
  would be far finer than the mesher was used to. OpenCASCADE's tolerance makes the facets finer on
  large circles, so measured, a circle has 41 to 100 rim vertices (radius 2 to 100 mm), not 20. A 3D
  hull does not use these settings: its points come from a fixed fine tessellation
  (`HULL_TOLERANCE`, `HULL_ANGLE`), else the hull of two spheres was 8 % too large in the B-rep.
- **New projects** depend on cadder alone (no `pythonscad`, no `preview.py`: the studio is the
  preview), and their ruff config bans `build123d` too.
- **Left of phase 5:** the first project has migrated (imports, `fn=`; its FEM re-baseline is the owner's to
  accept); more projects follow, then remove the PythonSCAD backend: `cadder.cad._pythonscad`, the stubs,
  the CSG renders and
  `cadder csg`, the `pythonscad` extra and the CI job. The facade's types still come from the
  PythonSCAD stubs; they move into `cadder.cad` then.
- **Done (2026-12-18, #41):** once the projects had moved to `cadder.cad`, the
  PythonSCAD backend, its stubs, the CSG renders, `cadder csg`, the `pythonscad` extra, `PYTHONSCAD`,
  `CADDER_BACKEND`, `CADDER_FN` and `FN` / `FN_HOLE` went, and so did the CI job. `cadder.cad` exports the
  OCCT backend's names and types. The parity tests now compare with the numbers PythonSCAD gave
  (`tests/data/cad_reference.json`). `cadder diff` can't build revisions from before a project's migration.

## 15. Meshes first, the B-rep for STEP (2026-12-14)

**Problem.** With every 3D boolean done in OpenCASCADE and verified, the first project's test
suite took 24 minutes (1 on PythonSCAD), and building the parts of its largest assembly for the
studio 41 s. The suite ran 38 000 booleans; OpenCASCADE itself was about a ninth of their time,
the rest meshing and checking. A 3D hull of two spheres became a B-rep of 4 000 faces.

**Change.** A 3D `Solid` from a boolean or hull is a manifold3d mesh plus the recipe of its
B-rep (`cadder.cad._mesh`). The B-rep is built, with the checks and retries of §11, only for
STEP export. Primitives, extrusions and all of 2D stay B-rep. Face colors ride on the meshes'
original ids.

**Consequences.**

| Measured on the first project | Before | After |
|---|---|---|
| Test suite | 24 min | 1.7 min |
| Build the parts of the largest assembly | 41 s | 7 s |

- A `BooleanError` shows up where the B-rep of a boolean is built (STEP export, `cadder freecad`,
  the FEM export) and, rarely, at the first mesh use of a solid whose tessellation is not a
  closed surface (`_mesh.from_triangles`). A solid that cannot be meshed without holes (degenerate
  faces) is a plain `RuntimeError`, as no boolean is involved.
- Booleans drop separate pieces and cavities thinner on average than `CADDER_MESH_TOL`: the
  slivers between the facets of surfaces that coincide in the exact solids (a pin in its bore).
- Moved meshes are snapped to 1e-9 mm, or faces that rounding leaves apart would not unite.
- `volume` of a boolean is its mesh's; `solid.exact()` gives the B-rep.
- Print STL comes from the mesh boolean. The FEM STL comes from the B-rep, as before: at the FEM
  export's coarse facets the mesh boolean left needles, which moved results (one part's
  utilization from 0.82 to 1.16, another from MARGINAL to INCONCLUSIVE). A `BooleanError` can
  therefore also come from `cadder fem` (and `cadder freecad`, §16).
- **Known limit: sliver triangles in boolean meshes.** manifold3d's booleans leave a few
  needle-thin triangles where surfaces cross at shallow angles, with edges far below the facet
  size. Measured on 60 random booleans (a cube minus four tilted cylinders, united with a sphere):
  42 had at least one triangle of area < 1e-9 mm², the shortest edge was 1.1e-5 mm, and none was
  shorter than 1e-6 mm; the fixture parts and the hardware gallery have none under 4e-3 mm
  (the shortest, 5e-4 mm, is the levelling foot's ball and stud). A downstream project reported
  edges under 1e-6 mm in two parts' STL; they are the same needles at their smallest. The STL
  writes nine significant digits, so the export adds nothing. They are not removed, because the
  mesh is closed only with them: dropping or collapsing them (or welding at 1e-5 mm, which does
  exactly that) opens the mesh, and a tolerance that merges them moves volumes (the vertex weld is
  1e-7 mm and the snap 1e-9 mm). A tool that needs a clean mesh should remesh, not weld.

## 16. FreeCAD export from B-rep solids (2026-12-15)

- **What:** on `occt`, `cadder freecad` writes one BREP file per shared shape and the builder makes
  `Part::Feature` solids (a placement for every component, found congruent ones included); on
  PythonSCAD it still writes STL meshes. Manifest version 3. Colors are per component.
- **Checked by FreeCAD's own GUI**, which runs without a window (`QT_QPA_PLATFORM=offscreen
  freecad script.py`; results through a file, as its stdout is not captured): the tests open the
  built file in it. Components land where cadder has them (box within 0.05 mm, volume exact), the
  shapes show in their colors, joints and origins are hidden, the assembly solves.
- **Found on the way:** FreeCAD 26.3 rejected the whole `GuiDocument.xml` ("Reading failed from
  embedded file"), mesh files included: its origin and datum view providers have more properties
  than the one-property stub the prototypes had. All origins and joints showed, and no component
  had its color. The prototypes for them now come from a file 26.3 saved; those for shapes too.
  Only 26.3 was tried; the prototypes still mix files saved by 1.1.3 and 26.3. The FreeCAD tests
  are skipped in the regular CI (it installs no FreeCAD); a FreeCAD-free test checks the built
  GuiDocument (placeholders, `file=` entries, `Count`), and `freecad.yml` runs the FreeCAD tests
  on demand (conda-forge's FreeCAD 26.3).
- **First project:** its 275-component assembly (38 shared shapes, 65 files, 1.7 MB) builds in 48 s
  and opens in the GUI in 1.6 s.
