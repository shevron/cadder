# Geometry

All geometry goes through `cadder.cad` (C15). Projects, hardware and cadder itself import shapes from
there and never from a geometry library; ruff enforces it. The functions have OpenSCAD's names and
semantics (mm, degrees, `center=`, `d=`/`r=`, rotation about X, then Y, then Z). Behind them are
build123d (OpenCASCADE) for exact solids and manifold3d for meshes.

**Why a facade:** a project's parts outlive the library behind them. The geometry library has been
replaced once without rewriting any part.

For the same reason there is **no documented way through it** to the build123d object, such as a `.native`
property (C21): a part that used one would depend on an API that cadder doesn't control. What a part needs and
the facade lacks is added to the facade.

## Meshes first, the B-rep when needed

A `Solid` has two forms:

| Form | Made | Used for |
|---|---|---|
| Triangle mesh (`cad._mesh`, manifold3d) | When first asked for | Booleans, hulls, measuring, print STL, renders, studio, diff |
| Exact B-rep (`cad._occt`, OpenCASCADE) | From a recorded recipe, by `solid.exact()` | STEP, FreeCAD, the FEM export, exact cut sizes |

Primitives and extrusions are B-reps from the start, and 2D sketches are B-rep faces throughout. A 3D
boolean or hull is done on meshes, and the solid remembers how it was made.

**Why:** mesh booleans take milliseconds and don't fail on tangent or coincident surfaces.
OpenCASCADE's need checking, and checking costs far more than the boolean. Doing every boolean exactly
made a real project's test suite 14 times slower.

### Checked B-rep booleans

OpenCASCADE can return a wrong solid without saying so: invalid, impossible to mesh, or with a piece
missing. So each B-rep boolean is compared with the same boolean of the meshes. If it is wrong it is
tried again: in another arrangement, with a small fuzzy tolerance, then one tool at a time. If nothing
works it is a `BooleanError`. A wrong solid is never written.

That error appears where the B-rep is first built (`cadder step`, `freecad` or `fem`), not where the
boolean is written in the code.

Two rules keep it fast: a boolean takes **all its tools at once** (one by one is quadratic), and a
shape is tessellated whole, not face by face.

### Colors

Colors belong to faces and survive booleans: a split face keeps its color and a cut face takes the
tool's. On meshes they ride on manifold3d's *original ids*; on B-reps, on OpenCASCADE's history of the
operation.

## Tolerances

| Setting | Default | Sets |
|---|---|---|
| `CADDER_MESH_TOL` | 0.01 mm | Distance of the facets from the surface; pieces thinner than this are dropped after a boolean |
| `CADDER_MESH_ANGLE` | 0.2 rad | Angle between neighboring facets |

Both are read at import; the FEM export sets coarser ones in a subprocess. A 3D hull takes its points
from a fixed fine tessellation instead, or coarse settings would change its size. Moved meshes are
snapped to 1e-9 mm, so that faces which rounding would separate still unite.

Meshing is deterministic: the same solid gives the same triangles in every process on one machine. The
diff and the FEM geometry hashes rely on it.

## Differences from OpenSCAD

- Circles are exact, so there is no `fn=`. A regular polygon is asked for by name: `sides=` of `circle` and
  `cylinder`, 3 or more (`sides=6` for a nut), inscribed in the circle with a corner on +x.
- `linear_extrude` has no `twist` or `scale`, `polygon` no `paths`, and `scale` is uniform.
- A 3D hull is faceted in the B-rep too; a 2D one is exact.

## Known limits

- Mesh booleans leave a few needle triangles where surfaces cross at shallow angles, with edges down
  to about 1e-5 mm. They are kept, because the mesh is only closed with them: a tool that needs a clean
  mesh should remesh, not weld.
- `volume` and `size` of a boolean are the mesh's. `exact_size` gives the B-rep's extent.

## Outputs

- **STL** (`cad.export`, `cadder stl`): the mesh; a part's is in its output frame.
- **STEP** (`cadder.step`, `cad._occt_step`): a part is one solid, an assembly a tree with names, face
  colors and placements. Equal parts share one shape. Two things can't share: a mirror image, since a
  STEP placement can't mirror, and a repainted instance, since a color belongs to the shape.
  `read_step` reads a file back, for the tests.
- **Renders** (`cadder.render_vtk`): meshes drawn off screen with VTK. One function, `draw`, does it for
  `cadder render` (from OpenSCAD's camera angles), the pictures of instructions and the studio's PNG of its view.
  It always draws on a transparent background; `cadder.pixels` then crops, or puts a background behind.
  cadder shades the faces itself, so that a color looks the same from every side. A close-up
  (`cadder render --at`) is the solid's intersection with a cube, not a clipped surface: a cut face is
  closed, so sheet doesn't look hollow and no gap shows that isn't there.
- **2D sketches** come from SVG files (`geometry.load_sketch`, C2) or CPSK files
  ([`cpsk.md`](cpsk.md)). One user unit is 1 mm and the view box's bottom-left corner is the origin.
